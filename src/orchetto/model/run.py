"""Run record model.

A :class:`RunRecord` captures the bookkeeping for a single pipeline execution
instance.  Unlike the definition models in :mod:`orchetto.model.defs`, this
dataclass is **not** frozen – the ``status`` field is updated as execution
progresses.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

# Run lifecycle statuses.
RUN_PENDING = "pending"
RUN_RUNNING = "running"
RUN_SUCCESS = "success"
RUN_FAILED = "failed"
RUN_PARTIAL = "partial"
RUN_CANCELLED = "cancelled"

# Execution modes.
MODE_BUILD = "build"
MODE_EXCLUSIVE = "exclusive"
MODE_MISSING_ONLY = "missing_only"
MODE_CHANGED_ONLY = "changed_only"
MODE_FORCE = "force"


@dataclass
class RunRecord:
    """Bookkeeping for a single pipeline execution.

    Attributes:
        run_id: Stable run identifier (timestamp & suffix).
        pipeline_name: Name of the pipeline that was executed.
        status: Current lifecycle status.
        mode: Execution mode (``build``, ``exclusive``, ...).
        targets: List of selected target step names.
        created_at: ISO-8601 timestamp when the run was created.
        started_at: ISO-8601 timestamp when execution started.
        finished_at: ISO-8601 timestamp when execution finished.
        git_commit: Git commit hash if available.
        params: Resolved parameter overrides for this run.
        steps: Per-step outcome mapping (step name -> status string).
        produced_artifacts: List of artefact names produced by this run.
    """

    run_id: str
    pipeline_name: str
    status: str = RUN_PENDING
    mode: str = MODE_BUILD
    targets: list[str] = field(default_factory=list)
    created_at: str = ""
    started_at: str | None = None
    finished_at: str | None = None
    git_commit: str | None = None
    params: dict[str, Any] = field(default_factory=dict)
    steps: dict[str, str] = field(default_factory=dict)
    produced_artifacts: list[str] = field(default_factory=list)
