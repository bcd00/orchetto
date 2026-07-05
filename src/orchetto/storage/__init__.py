"""Local filesystem-backed storage layer.

This package manages all on-disk state under the ``.orchetto/`` directory.

Public API:

* :func:`detect_workspace_root` – find the project root.
* :func:`setup_storage` – create ``.orchetto/`` and return
  :class:`StoragePaths`.
* :class:`StoragePaths` – path helpers for every well-known location.
* :func:`create_run_dir` – create a per-run directory structure.
* :func:`save_run_record` / :func:`load_run_record` – run record persistence.
* :func:`write_json_atomic` / :func:`read_json` – atomic JSON helpers.
* :func:`append_event` / :func:`read_events` – JSONL event stream.
* :func:`create_artefact_version_dir` / :func:`allocate_output_path` –
  artefact directory helpers.
* :func:`save_artefact_record` / :func:`load_artefact_record` – artefact
  record persistence.
* :func:`update_runs_index` / :func:`update_assets_index` – index updates.
* :func:`load_runs_index` / :func:`load_assets_index` – index reads.
* :func:`index_lock` – cross-platform file lock for index updates.
"""

from __future__ import annotations

from orchetto.storage.artefacts import (
    allocate_output_path,
    create_artefact_version_dir,
    get_latest_artefact,
    list_artefact_versions,
    load_artefact_record,
    register_artefact,
    save_artefact_record,
)
from orchetto.storage.events import append_event, read_events
from orchetto.storage.indexes import (
    load_assets_index,
    load_runs_index,
    update_assets_index,
    update_runs_index,
)
from orchetto.storage.locking import index_lock
from orchetto.storage.paths import (
    StoragePaths,
    detect_workspace_root,
    normalize_asset_name,
    setup_storage,
)
from orchetto.storage.runs import (
    create_run_dir,
    load_run_record,
    read_json,
    save_run_record,
    write_json_atomic,
)

__all__ = [
    "StoragePaths",
    "allocate_output_path",
    "append_event",
    "create_artefact_version_dir",
    "create_run_dir",
    "detect_workspace_root",
    "get_latest_artefact",
    "index_lock",
    "list_artefact_versions",
    "load_artefact_record",
    "load_assets_index",
    "load_run_record",
    "load_runs_index",
    "normalize_asset_name",
    "read_events",
    "read_json",
    "register_artefact",
    "save_artefact_record",
    "save_run_record",
    "setup_storage",
    "update_assets_index",
    "update_runs_index",
    "write_json_atomic",
]
