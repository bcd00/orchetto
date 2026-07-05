"""Run directory creation, JSON read/write helpers, and run record persistence.

This module provides:

* :func:`create_run_dir` – create the per-run directory structure.
* :func:`save_run_record` / :func:`load_run_record` – persist and load
  :class:`~orchetto.model.run.RunRecord` instances as UTF-8 JSON.
* :func:`write_json_atomic` / :func:`read_json` – general-purpose atomic
  JSON helpers used across the storage layer.
"""

from __future__ import annotations

import dataclasses
import json
import os
import tempfile
from pathlib import Path
from typing import Any

from orchetto.errors import StorageError
from orchetto.model.run import RunRecord
from orchetto.storage.paths import StoragePaths, _ensure_dirs

__all__ = [
    "create_run_dir",
    "load_run_record",
    "read_json",
    "save_run_record",
    "write_json_atomic",
]


# ---------------------------------------------------------------------------
# Run directory creation
# ---------------------------------------------------------------------------


def create_run_dir(paths: StoragePaths, run_id: str) -> Path:
    """Create the directory structure for a new run.

    Creates ``.orchetto/runs/<run_id>/`` with subdirectories for logs,
    executed notebooks, renders, validations, and per-run artefacts.

    Args:
        paths: :class:`StoragePaths` instance.
        run_id: Unique run identifier.

    Returns:
        The run directory :class:`Path`.

    Raises:
        StorageError: If the run directory already exists.
    """
    run_dir = paths.run_dir(run_id)
    if run_dir.exists():
        raise StorageError(f"Run directory already exists: {run_dir}")
    _ensure_dirs(
        run_dir,
        paths.logs_dir(run_id),
        paths.executed_dir(run_id),
        paths.render_dir(run_id),
        paths.validations_dir(run_id),
        paths.run_artefacts_dir(run_id),
        paths.context_dir(run_id),
    )
    return run_dir


# ---------------------------------------------------------------------------
# Atomic JSON helpers
# ---------------------------------------------------------------------------


def write_json_atomic(path: Path, data: Any) -> None:
    """Write *data* as UTF-8 JSON to *path* atomically.

    The data is serialized to a temporary file in the same directory and
    then atomically renamed into place via :func:`os.replace`.  This
    ensures that readers never see a partially-written file.

    Args:
        path: Destination file path.
        data: Any JSON-serializable object.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, suffix=".tmp", prefix=path.name + ".")
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
            f.write("\n")
        os.replace(str(tmp), str(path))
    except Exception:
        tmp.unlink(missing_ok=True)
        raise


def read_json(path: Path) -> Any:
    """Read a UTF-8 JSON file and return the deserialized object.

    Args:
        path: File to read.

    Returns:
        The parsed JSON value.

    Raises:
        StorageError: If the file does not exist or contains invalid JSON.
    """
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        raise StorageError(f"File not found: {path}") from None
    except json.JSONDecodeError as exc:
        raise StorageError(f"Invalid JSON in {path}: {exc}") from exc


# ---------------------------------------------------------------------------
# Run record persistence
# ---------------------------------------------------------------------------


def save_run_record(paths: StoragePaths, record: RunRecord) -> Path:
    """Persist a :class:`RunRecord` to ``.orchetto/runs/<run_id>/run.json``.

    Args:
        paths: :class:`StoragePaths` instance.
        record: The run record to persist.

    Returns:
        The path to the written ``run.json`` file.
    """
    path = paths.run_record_file(record.run_id)
    write_json_atomic(path, _record_to_dict(record))
    return path


def load_run_record(paths: StoragePaths, run_id: str) -> RunRecord:
    """Load a :class:`RunRecord` from disk.

    Args:
        paths: :class:`StoragePaths` instance.
        run_id: Run identifier to load.

    Returns:
        The reconstructed :class:`RunRecord`.

    Raises:
        StorageError: If the run record file does not exist or is invalid.
    """
    path = paths.run_record_file(run_id)
    data = read_json(path)
    if not isinstance(data, dict):
        raise StorageError(f"Run record in {path} is not a JSON object")
    return _record_from_dict(data)


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _record_to_dict(record: RunRecord) -> dict[str, Any]:
    """Serialize a :class:`RunRecord` to a plain dict."""
    return dataclasses.asdict(record)


def _record_from_dict(data: dict[str, Any]) -> RunRecord:
    """Construct a :class:`RunRecord` from a dict, ignoring unknown keys."""
    field_names = {f.name for f in dataclasses.fields(RunRecord)}
    filtered = {k: v for k, v in data.items() if k in field_names}
    return RunRecord(**filtered)
