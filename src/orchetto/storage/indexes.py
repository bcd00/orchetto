"""Runs and assets indexes.

Two index files are maintained under ``.orchetto/indexes/``:

* ``runs.json`` – a quick-lookup summary of every recorded run.
* ``assets.json`` – per-asset version tracking with latest-version pointers.

Both indexes use a read-modify-write pattern with atomic writes.  The
format is versioned to allow future schema evolution.

Concurrency: the read-modify-write transaction is serialised with an
exclusive file lock (see :func:`~orchetto.storage.locking.index_lock`)
so that concurrent processes cannot lose each other's updates.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from orchetto.model.artefact import ArtefactRecord
from orchetto.model.run import RunRecord
from orchetto.storage.locking import index_lock
from orchetto.storage.paths import StoragePaths
from orchetto.storage.runs import read_json, write_json_atomic

__all__ = [
    "load_assets_index",
    "load_runs_index",
    "update_assets_index",
    "update_runs_index",
]

_INDEX_VERSION = 1


# ---------------------------------------------------------------------------
# Runs index
# ---------------------------------------------------------------------------


def load_runs_index(paths: StoragePaths) -> dict[str, Any]:
    """Load the runs index, returning an empty structure if absent.

    Returns:
        A dict with ``"version"`` and ``"runs"`` keys.
    """
    path = paths.runs_index_file
    if not path.exists():
        return {"version": _INDEX_VERSION, "runs": {}}
    data = read_json(path)
    if not isinstance(data, dict) or "runs" not in data:
        return {"version": _INDEX_VERSION, "runs": {}}
    return data


def update_runs_index(paths: StoragePaths, record: RunRecord) -> Path:
    """Add or update a run entry in the runs index.

    A summary of the :class:`RunRecord` (key fields only) is stored under
    ``runs[run_id]``.

    Args:
        paths: :class:`StoragePaths` instance.
        record: The run record to index.

    Returns:
        The path to the written ``runs.json`` file.
    """
    path = paths.runs_index_file
    with index_lock(path):
        index = load_runs_index(paths)
        index.setdefault("runs", {})[record.run_id] = {
            "run_id": record.run_id,
            "pipeline_name": record.pipeline_name,
            "status": record.status,
            "mode": record.mode,
            "targets": list(record.targets),
            "created_at": record.created_at,
        }
        write_json_atomic(path, index)
    return path


# ---------------------------------------------------------------------------
# Assets index
# ---------------------------------------------------------------------------


def load_assets_index(paths: StoragePaths) -> dict[str, Any]:
    """Load the assets index, returning an empty structure if absent.

    Returns:
        A dict with ``"version"`` and ``"assets"`` keys.
    """
    path = paths.assets_index_file
    if not path.exists():
        return {"version": _INDEX_VERSION, "assets": {}}
    data = read_json(path)
    if not isinstance(data, dict) or "assets" not in data:
        return {"version": _INDEX_VERSION, "assets": {}}
    return data


def update_assets_index(paths: StoragePaths, record: ArtefactRecord) -> Path:
    """Add or update an artefact version in the assets index.

    The index tracks, per asset name:
    * ``producer_step`` – the step that produces the asset.
    * ``latest_run_id`` / ``latest_created_at`` – pointers to the version
      with the newest ``created_at`` (recomputed on every update).
    * ``versions`` – a list of per-run version entries.

    If a version with the same ``run_id`` already exists, it is replaced.

    Args:
        paths: :class:`StoragePaths` instance.
        record: The artefact record to index.

    Returns:
        The path to the written ``assets.json`` file.
    """
    path = paths.assets_index_file
    with index_lock(path):
        index = load_assets_index(paths)
        assets: dict[str, Any] = index.setdefault("assets", {})

        entry = assets.setdefault(
            record.asset_name,
            {
                "producer_step": record.producer_step,
                "latest_run_id": None,
                "latest_created_at": None,
                "versions": [],
            },
        )
        entry["producer_step"] = record.producer_step

        version_entry: dict[str, Any] = {
            "run_id": record.run_id,
            "path": record.path,
            "format": record.format,
            "hash": record.hash,
            "size_bytes": record.size_bytes,
            "created_at": record.created_at,
        }

        versions: list[dict[str, Any]] = entry["versions"]
        for i, v in enumerate(versions):
            if v.get("run_id") == record.run_id:
                versions[i] = version_entry
                break
        else:
            versions.append(version_entry)

        # Recompute the latest pointer from all versions so it always
        # reflects the newest created_at, not registration order.
        if versions:
            latest_version = max(
                versions, key=lambda v: (v.get("created_at") or "", v.get("run_id") or "")
            )
            entry["latest_run_id"] = latest_version.get("run_id")
            entry["latest_created_at"] = latest_version.get("created_at")
        else:
            entry["latest_run_id"] = None
            entry["latest_created_at"] = None

        write_json_atomic(path, index)
    return path
