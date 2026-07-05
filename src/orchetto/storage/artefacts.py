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
from pathlib import Path
from typing import Any

from orchetto.errors import StorageError
from orchetto.model.artefact import ArtefactRecord
from orchetto.storage.paths import StoragePaths, _ensure_dirs
from orchetto.storage.runs import read_json, write_json_atomic

__all__ = [
    "allocate_output_path",
    "artefact_metadata_file",
    "create_artefact_version_dir",
    "load_artefact_record",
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


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _record_to_dict(record: ArtefactRecord) -> dict[str, Any]:
    """Serialize an :class:`ArtefactRecord` to a plain dict."""
    return dataclasses.asdict(record)


def _record_from_dict(data: dict[str, Any]) -> ArtefactRecord:
    """Construct an :class:`ArtefactRecord` from a dict, ignoring unknown keys."""
    field_names = {f.name for f in dataclasses.fields(ArtefactRecord)}
    filtered = {k: v for k, v in data.items() if k in field_names}
    return ArtefactRecord(**filtered)
