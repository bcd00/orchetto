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

import dataclasses
import os
import secrets
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from orchetto.errors import ExecutionError
from orchetto.model.run import MODE_BUILD, RunRecord
from orchetto.storage.indexes import update_runs_index
from orchetto.storage.paths import StoragePaths, normalize_asset_name, utc_now_iso
from orchetto.storage.runs import create_run_dir, read_json, save_run_record, write_json_atomic

__all__ = [
    "ORCHETTO_CONTEXT_PATH_ENV",
    "RunContext",
    "StepContext",
    "create_run",
    "detect_git_commit",
    "generate_run_id",
    "load_step_context_from_env",
    "load_step_context_from_file",
    "step_context_file",
    "step_context_from_dict",
    "step_context_to_dict",
    "write_step_context",
]

ORCHETTO_CONTEXT_PATH_ENV = "ORCHETTO_CONTEXT_PATH"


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


# ---------------------------------------------------------------------------
# Step-level runtime context (Phase 10)
# ---------------------------------------------------------------------------


@dataclass
class StepContext:
    """Serialized runtime context for a single executing step.

    The parent process builds a :class:`StepContext`, writes it to a JSON
    file (see :func:`write_step_context`), and passes the file path to the
    subprocess via the :data:`ORCHETTO_CONTEXT_PATH_ENV` environment
    variable.  The subprocess lazily reads it back (see
    :func:`load_step_context_from_env`) to resolve inputs, outputs, and
    run metadata.

    Attributes:
        run_id: The run identifier this step belongs to.
        step_name: Name of the step being executed.
        params: Resolved parameter values for this run.
        inputs: Mapping of input asset name to physical path.
        outputs: Mapping of output asset name to allocated physical path.
        orchetto_dir: Absolute path to the ``.orchetto/`` directory.
        workspace_root: Absolute path to the workspace root.
    """

    run_id: str
    step_name: str
    params: dict[str, Any] = field(default_factory=dict)
    inputs: dict[str, str] = field(default_factory=dict)
    outputs: dict[str, str] = field(default_factory=dict)
    orchetto_dir: str = ""
    workspace_root: str = ""


def step_context_file(paths: StoragePaths, run_id: str, step_name: str) -> Path:
    """Return the path to the serialized context file for a step.

    The file lives at ``.orchetto/runs/<run_id>/context/<step_name>.json``.
    The *step_name* is normalized to be filesystem-safe.
    """
    return paths.context_dir(run_id) / f"{normalize_asset_name(step_name)}.json"


def step_context_to_dict(ctx: StepContext) -> dict[str, Any]:
    """Serialize a :class:`StepContext` to a plain dict."""
    return dataclasses.asdict(ctx)


def step_context_from_dict(data: dict[str, Any]) -> StepContext:
    """Construct a :class:`StepContext` from a dict, ignoring unknown keys."""
    field_names = {f.name for f in dataclasses.fields(StepContext)}
    filtered = {k: v for k, v in data.items() if k in field_names}
    return StepContext(**filtered)


def write_step_context(paths: StoragePaths, ctx: StepContext) -> Path:
    """Serialize *ctx* to the step context file and return its path.

    The file is written atomically to
    ``.orchetto/runs/<run_id>/context/<step_name>.json``.
    """
    path = step_context_file(paths, ctx.run_id, ctx.step_name)
    write_json_atomic(path, step_context_to_dict(ctx))
    return path


def load_step_context_from_file(path: str | Path) -> StepContext:
    """Load a :class:`StepContext` from a JSON file on disk.

    Args:
        path: Path to the serialized context JSON file.

    Returns:
        The reconstructed :class:`StepContext`.

    Raises:
        ExecutionError: If the file cannot be read or is not a JSON object.
    """
    try:
        data = read_json(Path(path))
    except Exception as exc:
        raise ExecutionError(f"Failed to load step context from {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise ExecutionError(f"Step context in {path} is not a JSON object")
    return step_context_from_dict(data)


def load_step_context_from_env(env: dict[str, str] | None = None) -> StepContext:
    """Load a :class:`StepContext` from the :data:`ORCHETTO_CONTEXT_PATH_ENV` env var.

    This is the function used by executing subprocesses to lazily read
    their runtime context.

    Args:
        env: Optional environment mapping.  Defaults to :func:`os.environ`.

    Returns:
        The reconstructed :class:`StepContext`.

    Raises:
        ExecutionError: If the env var is not set or the context file
            cannot be loaded.
    """
    source = env if env is not None else os.environ
    path = source.get(ORCHETTO_CONTEXT_PATH_ENV)
    if not path:
        raise ExecutionError(
            f"Environment variable {ORCHETTO_CONTEXT_PATH_ENV} is not set; "
            "runtime API can only be used inside an orchetto step execution"
        )
    return load_step_context_from_file(path)
