"""Execution planning – turn selected targets into an ordered execution plan.

This module implements Phase 8 of the plan.  It is a *pure* module: it does
not touch the filesystem or execute anything.  Given a validated
:class:`~orchetto.graph.builder.StepGraph`, a run id, a mode, and optional
target names, it produces an :class:`ExecutionPlan` – an ordered list of
:class:`PlannedStep` entries with a planned status for each step.

Two selection modes are supported (matching
:mod:`orchetto.graph.selection`):

* **Normal build** (``MODE_BUILD``) – the plan includes the full upstream
  closure of the selected targets, topologically sorted.

* **Exclusive** (``MODE_EXCLUSIVE``) – the plan includes *only* the selected
  target step(s) themselves.  Upstream artefacts are assumed to already
  exist; the caller (engine) is responsible for verifying this.

Per-step planned statuses:

* ``pending`` – the step will be executed.
* ``cached_candidate`` – a cache check indicated the step may be skipped
  (the engine makes the final decision).
* ``skipped`` – the step is included in the plan for visibility but will
  not be executed (e.g. it is outside the selected closure when
  ``include_skipped=True``).
* ``blocked`` – the step cannot run because a required input is
  unavailable.  In exclusive mode, if an ``input_check`` callback reports
  that a step's inputs are missing, the step is marked blocked.

The plan is serializable via :meth:`ExecutionPlan.to_dict` and the
:func:`plan_to_json` / :func:`plan_from_dict` helpers so it can be logged
or persisted alongside the run record.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from typing import Any

from orchetto.errors import ExecutionError
from orchetto.graph.builder import StepGraph
from orchetto.graph.selection import select_exclusive, select_targets
from orchetto.model.run import MODE_BUILD, MODE_CHANGED_ONLY, MODE_EXCLUSIVE, MODE_FORCE

__all__ = [
    "ExecutionPlan",
    "PlannedStep",
    "plan_execution",
    "plan_from_dict",
    "plan_to_json",
    "STATUS_BLOCKED",
    "STATUS_CACHED",
    "STATUS_PENDING",
    "STATUS_SKIPPED",
]

# ---------------------------------------------------------------------------
# Planned status constants
# ---------------------------------------------------------------------------

STATUS_PENDING = "pending"
STATUS_CACHED = "cached_candidate"
STATUS_SKIPPED = "skipped"
STATUS_BLOCKED = "blocked"


# ---------------------------------------------------------------------------
# Dataclasses
# ---------------------------------------------------------------------------


@dataclass
class PlannedStep:
    """A single step within an :class:`ExecutionPlan`.

    Attributes:
        step_name: Name of the pipeline step.
        reason: Human-readable explanation for the planned status.
        status: One of :data:`STATUS_PENDING`, :data:`STATUS_CACHED`,
            :data:`STATUS_SKIPPED`, :data:`STATUS_BLOCKED`.
    """

    step_name: str
    reason: str
    status: str = STATUS_PENDING

    def to_dict(self) -> dict[str, Any]:
        """Serialize to a plain dict suitable for JSON."""
        return asdict(self)


@dataclass
class ExecutionPlan:
    """An ordered execution plan for a set of selected targets.

    Attributes:
        run_id: The run identifier this plan belongs to.
        mode: Execution mode (``build``, ``exclusive``, …).
        targets: Selected target step names.
        steps: Ordered list of :class:`PlannedStep` entries.
    """

    run_id: str
    mode: str
    targets: list[str] = field(default_factory=list)
    steps: list[PlannedStep] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        """Serialize to a plain dict suitable for JSON."""
        return {
            "run_id": self.run_id,
            "mode": self.mode,
            "targets": list(self.targets),
            "steps": [s.to_dict() for s in self.steps],
        }

    @property
    def step_names(self) -> list[str]:
        """Convenience: ordered list of just the step names."""
        return [s.step_name for s in self.steps]

    def get(self, step_name: str) -> PlannedStep | None:
        """Return the :class:`PlannedStep` for *step_name*, or ``None``."""
        for s in self.steps:
            if s.step_name == step_name:
                return s
        return None


# ---------------------------------------------------------------------------
# Planning
# ---------------------------------------------------------------------------

# Type aliases for optional callback parameters.
CacheCheck = Callable[[str], bool]
InputCheck = Callable[[str], bool]


def plan_execution(
    step_graph: StepGraph,
    *,
    run_id: str,
    mode: str = MODE_BUILD,
    targets: list[str] | tuple[str, ...] | str | None = None,
    cache_check: CacheCheck | None = None,
    input_check: InputCheck | None = None,
    include_skipped: bool = False,
) -> ExecutionPlan:
    """Build an :class:`ExecutionPlan` from a validated step graph.

    Args:
        step_graph: A validated :class:`~orchetto.graph.builder.StepGraph`
            (as returned by :func:`~orchetto.graph.build_graphs`).
        run_id: Run identifier for this plan.
        mode: Execution mode.  ``MODE_BUILD`` includes the full upstream
            closure; ``MODE_EXCLUSIVE`` includes only the target(s).
        targets: One or more target step names.  A single string is
            treated as a one-element list.  If ``None`` or empty, *all*
            steps are planned (in topological order).
        cache_check: Optional callback ``(step_name) -> bool``.  If
            provided and returns ``True`` for a step, that step's status
            is set to :data:`STATUS_CACHED` instead of
            :data:`STATUS_PENDING`.
        input_check: Optional callback ``(step_name) -> bool`` that
            reports whether all of a step's *non-external* inputs are
            available.  Used in exclusive mode to mark steps as
            :data:`STATUS_BLOCKED` when required inputs are missing.
            If ``None``, no blocking check is performed.
        include_skipped: If ``True``, steps that are *not* part of the
            selected set are included in the plan with status
            :data:`STATUS_SKIPPED` (for visibility).  They appear after
            all planned steps.

    Returns:
        An :class:`ExecutionPlan` with ordered :class:`PlannedStep` entries.

    Raises:
        ExecutionError: If *mode* is not supported.
    """
    target_list = _normalize_targets(targets)

    # Select steps based on mode.
    if mode in (MODE_BUILD, MODE_FORCE, MODE_CHANGED_ONLY):
        selected = _select_for_build(step_graph, target_list)
    elif mode == MODE_EXCLUSIVE:
        selected = (
            select_exclusive(step_graph, target_list) if target_list else list(step_graph.order)
        )
    else:
        raise ExecutionError(f"Unsupported execution mode: {mode!r}")

    selected_set = set(selected)

    # Build planned steps.
    planned: list[PlannedStep] = []
    for step_name in selected:
        status, reason = _determine_status(
            step_name,
            mode=mode,
            cache_check=cache_check,
            input_check=input_check,
        )
        planned.append(PlannedStep(step_name=step_name, reason=reason, status=status))

    # Optionally include non-selected steps as skipped.
    if include_skipped:
        for step_name in step_graph.order:
            if step_name not in selected_set:
                planned.append(
                    PlannedStep(
                        step_name=step_name,
                        reason="Not part of selected closure",
                        status=STATUS_SKIPPED,
                    )
                )

    return ExecutionPlan(
        run_id=run_id,
        mode=mode,
        targets=target_list,
        steps=planned,
    )


# ---------------------------------------------------------------------------
# Serialization helpers
# ---------------------------------------------------------------------------


def plan_to_json(plan: ExecutionPlan, *, indent: int = 2) -> str:
    """Serialize an :class:`ExecutionPlan` to a JSON string."""
    return json.dumps(plan.to_dict(), indent=indent, ensure_ascii=False)


def plan_from_dict(data: dict[str, Any]) -> ExecutionPlan:
    """Construct an :class:`ExecutionPlan` from a plain dict.

    Required keys:
        ``run_id`` – the run identifier (accessed directly; raises
        ``KeyError`` if absent).

    Each entry in ``steps`` requires a ``step_name`` key.  A missing
    ``step_name`` raises ``KeyError`` with a clear message.

    Optional keys (with defaults):
        ``mode`` (defaults to ``MODE_BUILD``), ``targets`` (defaults to
        ``[]``), ``steps`` (defaults to ``[]``).

    Unknown top-level keys and unknown step-level keys are ignored.
    Step entries with unknown statuses are accepted as-is (forward
    compatibility – a plan written by a newer version may use status
    values this version does not know about).
    """
    if "run_id" not in data:
        raise KeyError("plan_from_dict: missing required key 'run_id'")

    steps_data = data.get("steps", [])
    steps: list[PlannedStep] = []
    for i, s in enumerate(steps_data):
        if "step_name" not in s:
            raise KeyError(
                f"plan_from_dict: step entry at index {i} is missing required key 'step_name'"
            )
        steps.append(
            PlannedStep(
                step_name=s["step_name"],
                reason=s.get("reason", ""),
                status=s.get("status", STATUS_PENDING),
            )
        )
    return ExecutionPlan(
        run_id=data["run_id"],
        mode=data.get("mode", MODE_BUILD),
        targets=list(data.get("targets", [])),
        steps=steps,
    )


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _normalize_targets(
    targets: list[str] | tuple[str, ...] | str | None,
) -> list[str]:
    """Normalize *targets* to a list, treating ``None`` as empty (all).

    Duplicate target names are removed while preserving first-seen order.
    """
    if targets is None:
        return []
    if isinstance(targets, str):
        return [targets]
    seen: set[str] = set()
    result: list[str] = []
    for t in targets:
        if t not in seen:
            seen.add(t)
            result.append(t)
    return result


def _select_for_build(step_graph: StepGraph, targets: list[str]) -> list[str]:
    """Select steps for normal build mode.

    If *targets* is empty, return all steps in topological order.
    Otherwise, return the upstream closure in topological order.
    """
    if not targets:
        return list(step_graph.order)
    return select_targets(step_graph, targets)


def _determine_status(
    step_name: str,
    *,
    mode: str,
    cache_check: CacheCheck | None,
    input_check: InputCheck | None,
) -> tuple[str, str]:
    """Determine the planned status and reason for a single step.

    Returns:
        A ``(status, reason)`` tuple.
    """
    # Cache check takes priority (a cache hit means we don't need to run).
    # MODE_FORCE ignores cache entirely – all steps are re-executed.
    if mode != MODE_FORCE and cache_check is not None and cache_check(step_name):
        if mode == MODE_CHANGED_ONLY:
            return STATUS_SKIPPED, "Cache hit – step unchanged (changed-only mode)"
        return STATUS_CACHED, "Cache hit – step may be skipped"

    # In exclusive mode, check whether inputs are available.
    if mode == MODE_EXCLUSIVE and input_check is not None:
        if not input_check(step_name):
            return STATUS_BLOCKED, "Required input artefact(s) unavailable"

    return STATUS_PENDING, "Scheduled for execution"
