"""Artefact directory helpers and artefact record persistence.

Each logical asset gets a directory under ``.orchetto/artefacts/<asset_name>/``
with a ``versions/`` sub-directory containing one folder per run that
materialized the asset::

    .orchetto/artefacts/<asset_name>/
      versions/
        <run_id>/
          data.<format>      # physical payload
          metadata.json      # :class:`ArtefactRecord` serialized
      aliases/
        latest               # symlink or pointer to a version (future)
"""

from __future__ import annotations

import dataclasses
import logging
from pathlib import Path
from typing import Any

from orchetto.errors import StorageError
from orchetto.model.artefact import ArtefactRecord
from orchetto.storage.indexes import load_assets_index, update_assets_index
from orchetto.storage.locking import index_lock
from orchetto.storage.paths import StoragePaths, _ensure_dirs, normalize_asset_name
from orchetto.storage.runs import read_json, write_json_atomic

logger = logging.getLogger(__name__)

__all__ = [
    "allocate_output_path",
    "artefact_metadata_file",
    "create_artefact_version_dir",
    "get_latest_artefact",
    "list_artefact_versions",
    "load_artefact_record",
    "register_artefact",
    "save_artefact_record",
]


def create_artefact_version_dir(
    paths: StoragePaths,
    asset_name: str,
    run_id: str,
) -> Path:
    """Create the version directory for an artefact.

    Creates ``.orchetto/artefacts/<asset_name>/versions/<run_id>/`` and
    any missing parent directories.

    Args:
        paths: :class:`StoragePaths` instance.
        asset_name: Logical asset name (e.g. ``customers.cleaned``).
        run_id: Run that produced this version.

    Returns:
        The version directory :class:`Path`.
    """
    version_dir = paths.artefact_version_dir(asset_name, run_id)
    _ensure_dirs(
        paths.artefact_dir(asset_name),
        paths.artefact_versions_dir(asset_name),
        version_dir,
    )
    return version_dir


def allocate_output_path(
    paths: StoragePaths,
    asset_name: str,
    run_id: str,
    fmt: str | None = None,
) -> Path:
    """Compute and create the output path for an artefact payload.

    The path follows the convention
    ``.orchetto/artefacts/<asset_name>/versions/<run_id>/data.<format>``.
    The version directory is created if it does not already exist.

    Args:
        paths: :class:`StoragePaths` instance.
        asset_name: Logical asset name.
        run_id: Run that will produce this artefact.
        fmt: Format/extension hint (e.g. ``"parquet"``, ``"ipynb"``).
            Defaults to ``"bin"``.

    Returns:
        The output file :class:`Path` (not yet written).
    """
    version_dir = create_artefact_version_dir(paths, asset_name, run_id)
    ext = fmt or "bin"
    return version_dir / f"data.{ext}"


def save_artefact_record(paths: StoragePaths, record: ArtefactRecord) -> Path:
    """Persist an :class:`ArtefactRecord` to the version directory.

    The record is written to
    ``.orchetto/artefacts/<asset_name>/versions/<run_id>/metadata.json``.

    Args:
        paths: :class:`StoragePaths` instance.
        record: The artefact record to persist.

    Returns:
        The path to the written ``metadata.json`` file.
    """
    path = paths.artefact_metadata_file(record.asset_name, record.run_id)
    write_json_atomic(path, _record_to_dict(record))
    return path


def load_artefact_record(
    paths: StoragePaths,
    asset_name: str,
    run_id: str,
) -> ArtefactRecord:
    """Load an :class:`ArtefactRecord` from a version directory.

    Args:
        paths: :class:`StoragePaths` instance.
        asset_name: Logical asset name.
        run_id: Run that produced the version.

    Returns:
        The reconstructed :class:`ArtefactRecord`.

    Raises:
        StorageError: If the metadata file does not exist or is invalid.
    """
    path = paths.artefact_metadata_file(asset_name, run_id)
    data = read_json(path)
    if not isinstance(data, dict):
        raise StorageError(f"Artefact metadata in {path} is not a JSON object")
    return _record_from_dict(data)


def artefact_metadata_file(paths: StoragePaths, asset_name: str, run_id: str) -> Path:
    """Return the path to the artefact metadata file (alias for testing)."""
    return paths.artefact_metadata_file(asset_name, run_id)


def register_artefact(paths: StoragePaths, record: ArtefactRecord) -> Path:
    """Persist an artefact record and update the assets index.

    This is the primary registration entry point.  It:

    1. Validates that the asset name does not collide with an existing
       asset whose name normalizes to the same filesystem component.
    2. Ensures the version directory exists.
    3. Writes ``metadata.json`` via :func:`save_artefact_record`.
    4. Updates ``.orchetto/indexes/assets.json`` with the new version and
       latest-version pointer via :func:`update_assets_index`.

    Args:
        paths: :class:`StoragePaths` instance.
        record: The artefact record to register.

    Returns:
        The path to the written ``metadata.json`` file.

    Raises:
        StorageError: If the asset name collides with an existing asset
            after normalization.
    """
    with index_lock(paths.assets_index_file):
        _check_name_collision(paths, record.asset_name)
        create_artefact_version_dir(paths, record.asset_name, record.run_id)
        metadata_path = save_artefact_record(paths, record)
        update_assets_index(paths, record)
    return metadata_path


def get_latest_artefact(paths: StoragePaths, asset_name: str) -> ArtefactRecord | None:
    """Return the newest artefact version for an asset by ``created_at``.

    Looks up the assets index for *asset_name*, resolves the
    ``latest_run_id``, and loads the corresponding
    :class:`ArtefactRecord` from disk.

    If the latest version's metadata is missing or corrupt, ``None`` is
    returned (consistent with :func:`list_artefact_versions`).

    Args:
        paths: :class:`StoragePaths` instance.
        asset_name: Logical asset name.

    Returns:
        The latest :class:`ArtefactRecord`, or ``None`` if the asset has
        no registered versions or its metadata is unreadable.
    """
    index = load_assets_index(paths)
    entry = index.get("assets", {}).get(asset_name)
    if entry is None:
        return None
    latest_run_id = entry.get("latest_run_id")
    if not latest_run_id:
        return None
    try:
        return load_artefact_record(paths, asset_name, latest_run_id)
    except StorageError:
        logger.warning(
            "Latest artefact metadata for %s (run %s) is unreadable",
            asset_name,
            latest_run_id,
        )
        return None


def list_artefact_versions(paths: StoragePaths, asset_name: str) -> list[ArtefactRecord]:
    """List all registered artefact versions for an asset, oldest first.

    Reads the assets index and loads each version's
    :class:`ArtefactRecord` from disk.  Versions are returned sorted by
    ``created_at`` (ascending), with ties broken by ``run_id``.

    Args:
        paths: :class:`StoragePaths` instance.
        asset_name: Logical asset name.

    Returns:
        A list of :class:`ArtefactRecord` instances.  Empty if the asset
        is unknown or has no versions.
    """
    index = load_assets_index(paths)
    entry = index.get("assets", {}).get(asset_name)
    if entry is None:
        return []
    versions = entry.get("versions", [])
    records: list[ArtefactRecord] = []
    for v in versions:
        run_id = v.get("run_id")
        if not run_id:
            continue
        try:
            records.append(load_artefact_record(paths, asset_name, run_id))
        except StorageError:
            logger.warning(
                "Skipping unreadable artefact metadata for %s run %s",
                asset_name,
                run_id,
            )
            continue
    records.sort(key=lambda r: (r.created_at, r.run_id))
    return records


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _check_name_collision(paths: StoragePaths, asset_name: str) -> None:
    """Check that *asset_name* does not collide with an existing asset.

    The assets index is keyed by the raw logical name, while the on-disk
    directory uses :func:`normalize_asset_name`.  Two distinct names that
    normalize to the same component would silently overwrite each other's
    version directories.  This helper detects such collisions.

    Args:
        paths: :class:`StoragePaths` instance.
        asset_name: Logical asset name about to be registered.

    Raises:
        StorageError: If an existing asset with a different name normalizes
            to the same filesystem component.
    """
    index = load_assets_index(paths)
    normalized = normalize_asset_name(asset_name)
    for existing_name in index.get("assets", {}):
        if existing_name != asset_name and normalize_asset_name(existing_name) == normalized:
            raise StorageError(
                f"Asset name {asset_name!r} normalizes to {normalized!r} "
                f"which collides with existing asset {existing_name!r}"
            )


def _record_to_dict(record: ArtefactRecord) -> dict[str, Any]:
    """Serialize an :class:`ArtefactRecord` to a plain dict."""
    return dataclasses.asdict(record)


def _record_from_dict(data: dict[str, Any]) -> ArtefactRecord:
    """Construct an :class:`ArtefactRecord` from a dict, ignoring unknown keys."""
    field_names = {f.name for f in dataclasses.fields(ArtefactRecord)}
    filtered = {k: v for k, v in data.items() if k in field_names}
    return ArtefactRecord(**filtered)
