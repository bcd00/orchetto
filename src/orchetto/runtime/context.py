"""Run context – minimum execution bookkeeping.

This module implements Phase 6 of the plan: run id generation, run record
creation, metadata capture, and persistence to
``.orchetto/runs/<run_id>/run.json`` with a corresponding update to the
global runs index.

Public API:

* :func:`generate_run_id` – build a run id of the form
  ``2026-07-05T13-40-12Z_ab12cd`` (UTC timestamp + short random suffix).
* :func:`detect_git_commit` – best-effort detection of the current git
  commit hash for the workspace root.
* :func:`create_run` – create the run directory, build a
  :class:`~orchetto.model.run.RunRecord` with captured metadata, persist
  it, and update the runs index.
* :class:`RunContext` – a small handle that bundles a
  :class:`~orchetto.storage.paths.StoragePaths` with the
  :class:`~orchetto.model.run.RunRecord` it created.
"""

from __future__ import annotations

import secrets
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from orchetto.model.run import MODE_BUILD, RunRecord
from orchetto.storage.indexes import update_runs_index
from orchetto.storage.paths import StoragePaths, utc_now_iso
from orchetto.storage.runs import create_run_dir, save_run_record

__all__ = [
    "RunContext",
    "create_run",
    "detect_git_commit",
    "generate_run_id",
]


# Length of the random suffix appended to the timestamp.
_SUFFIX_LEN = 6


def generate_run_id(now: datetime | None = None) -> str:
    """Generate a run id of the form ``2026-07-05T13-40-12Z_ab12cd``.

    The id is composed of a UTC timestamp (with ``:`` replaced by ``-`` so
    the value is filesystem-safe) and a short random hexadecimal suffix
    joined by an underscore.

    Args:
        now: Optional explicit :class:`datetime` to use for the timestamp
            component.  Defaults to the current UTC time.

    Returns:
        A filesystem-safe run id string.
    """
    if now is None:
        now = datetime.now(timezone.utc)
    ts = now.strftime("%Y-%m-%dT%H-%M-%SZ")
    suffix = secrets.token_hex(_SUFFIX_LEN // 2)
    if len(suffix) < _SUFFIX_LEN:
        suffix = suffix.ljust(_SUFFIX_LEN, "0")
    return f"{ts}_{suffix}"


def detect_git_commit(workspace_root: Path | None = None) -> str | None:
    """Best-effort detection of the current git commit hash.

    Runs ``git rev-parse HEAD`` in *workspace_root* (or the current
    working directory if not provided) and returns the trimmed commit
    hash.  Any failure – no git binary, not a git repo, non-zero exit –
    results in ``None`` being returned.  This helper never raises.

    Args:
        workspace_root: Directory to run git in.  Defaults to ``Path.cwd()``.

    Returns:
        The commit hash string, or ``None`` if it cannot be determined.
    """
    import subprocess

    cwd = Path(workspace_root) if workspace_root is not None else Path.cwd()
    try:
        result = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=str(cwd),
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode != 0:
        return None
    commit = result.stdout.strip()
    return commit or None


@dataclass
class RunContext:
    """Handle bundling a :class:`StoragePaths` with its :class:`RunRecord`.

    Attributes:
        paths: The storage paths for the workspace.
        record: The run record for this run.
    """

    paths: StoragePaths
    record: RunRecord


def create_run(
    paths: StoragePaths,
    pipeline_name: str,
    *,
    mode: str = MODE_BUILD,
    targets: list[str] | None = None,
    params: dict[str, Any] | None = None,
    git_commit: str | None | bool = True,
    run_id: str | None = None,
    created_at: str | None = None,
) -> RunContext:
    """Create a run directory, persist a run record, and update the runs index.

    This is the primary entry point for starting execution bookkeeping.
    It performs the following steps:

    1. Generate (or accept) a ``run_id``.
    2. Capture ``created_at`` (defaults to now).
    3. Optionally detect the current git commit.
    4. Create the per-run directory structure under
       ``.orchetto/runs/<run_id>/``.
    5. Build a :class:`RunRecord` with the captured metadata.
    6. Persist the record to ``run.json``.
    7. Update the global runs index.

    Args:
        paths: :class:`StoragePaths` for the workspace.
        pipeline_name: Name of the pipeline being run.
        mode: Execution mode (``build``, ``exclusive``, …).
        targets: Selected target step names.
        params: Resolved parameter overrides.
        git_commit: Git commit hash to record.  If ``True`` (default),
            :func:`detect_git_commit` is invoked against the workspace
            root.  If ``False`` or ``None``, no commit is recorded.  A
            string value is recorded as-is.
        run_id: Optional explicit run id.  Generated via
            :func:`generate_run_id` if omitted.
        created_at: Optional explicit ISO-8601 timestamp.  Defaults to
            :func:`~orchetto.storage.paths.utc_now_iso`.

    Returns:
        A :class:`RunContext` holding the storage paths and the persisted
        :class:`RunRecord`.
    """
    if run_id is None:
        run_id = generate_run_id()
    if created_at is None:
        created_at = utc_now_iso()

    if git_commit is True:
        git_commit = detect_git_commit(paths.workspace_root)
    elif git_commit is False:
        git_commit = None

    create_run_dir(paths, run_id)

    record = RunRecord(
        run_id=run_id,
        pipeline_name=pipeline_name,
        status="pending",
        mode=mode,
        targets=list(targets) if targets else [],
        created_at=created_at,
        git_commit=git_commit,
        params=dict(params) if params else {},
    )
    save_run_record(paths, record)
    update_runs_index(paths, record)
    return RunContext(paths=paths, record=record)
