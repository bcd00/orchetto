"""Runtime package – execution bookkeeping and orchestration.

Public API:

* :func:`generate_run_id` – create a timestamped run identifier.
* :func:`detect_git_commit` – best-effort current git commit hash.
* :func:`create_run` – create a run directory, persist a
  :class:`~orchetto.model.run.RunRecord`, and update the runs index.
* :class:`RunContext` – lightweight handle bundling a
  :class:`~orchetto.storage.paths.StoragePaths` with a
  :class:`~orchetto.model.run.RunRecord`.
* :func:`plan_execution` – build an :class:`ExecutionPlan` from a
  validated step graph.
* :class:`ExecutionPlan` / :class:`PlannedStep` – planned execution
  data structures.
* :func:`execute_plan` – run an :class:`ExecutionPlan` end-to-end.
* :func:`build_step_env` – build the environment dict for a step
  subprocess.
"""

from __future__ import annotations

from orchetto.runtime.cache import (
    StepCacheRecord,
    compute_step_fingerprint,
    load_cache_record,
    make_cache_check,
    make_input_check,
    save_cache_record,
)
from orchetto.runtime.context import (
    ORCHETTO_CONTEXT_PATH_ENV,
    RunContext,
    StepContext,
    create_run,
    detect_git_commit,
    generate_run_id,
    load_step_context_from_env,
    load_step_context_from_file,
    step_context_file,
    step_context_from_dict,
    step_context_to_dict,
    write_step_context,
)
from orchetto.runtime.engine import execute_plan, get_executor
from orchetto.runtime.env import (
    ORCHETTO_RUN_ID_ENV,
    ORCHETTO_STEP_NAME_ENV,
    ORCHETTO_WORKSPACE_ROOT_ENV,
    build_step_env,
)
from orchetto.runtime.planner import (
    ExecutionPlan,
    PlannedStep,
    plan_execution,
    plan_from_dict,
    plan_to_json,
)

__all__ = [
    "ExecutionPlan",
    "ORCHETTO_CONTEXT_PATH_ENV",
    "ORCHETTO_RUN_ID_ENV",
    "ORCHETTO_STEP_NAME_ENV",
    "ORCHETTO_WORKSPACE_ROOT_ENV",
    "PlannedStep",
    "RunContext",
    "StepCacheRecord",
    "StepContext",
    "build_step_env",
    "compute_step_fingerprint",
    "create_run",
    "detect_git_commit",
    "execute_plan",
    "generate_run_id",
    "get_executor",
    "load_cache_record",
    "load_step_context_from_env",
    "load_step_context_from_file",
    "make_cache_check",
    "make_input_check",
    "plan_execution",
    "plan_from_dict",
    "plan_to_json",
    "save_cache_record",
    "step_context_file",
    "step_context_from_dict",
    "step_context_to_dict",
    "write_step_context",
]
