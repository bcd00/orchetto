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
"""

from __future__ import annotations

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
    "PlannedStep",
    "RunContext",
    "StepContext",
    "create_run",
    "detect_git_commit",
    "generate_run_id",
    "load_step_context_from_env",
    "load_step_context_from_file",
    "plan_execution",
    "plan_from_dict",
    "plan_to_json",
    "step_context_file",
    "step_context_from_dict",
    "step_context_to_dict",
    "write_step_context",
]
