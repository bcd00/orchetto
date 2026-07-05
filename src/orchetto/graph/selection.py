"""Target selection over a validated step graph.

Two selection modes are supported (per Phase 4 / Phase 24 of the plan):

* **Normal (upstream closure)** – given one or more target steps, return the
  full set of steps that must run, i.e. the targets plus all of their
  transitive upstream dependencies, in topological order.

* **Exclusive** – return *only* the selected target step(s) themselves, with
  no upstream traversal.  The caller (planner / runtime) is responsible for
  verifying that required input artefacts already exist.

Both functions operate on a :class:`~orchetto.graph.builder.StepGraph` so they
stay pure and side-effect free.
"""

from __future__ import annotations

from orchetto.errors import GraphError
from orchetto.graph.builder import StepGraph

__all__ = ["select_targets", "select_exclusive"]


def select_targets(step_graph: StepGraph, targets: list[str] | tuple[str, ...] | str) -> list[str]:
    """Return the upstream closure of *targets* in topological order.

    Args:
        step_graph: A validated :class:`~orchetto.graph.builder.StepGraph`.
        targets: One or more target step names.  A single string is treated as
            a one-element list.

    Returns:
        Steps (targets + all transitive upstream dependencies) in dependency
        order.

    Raises:
        GraphError: If any target is not a known step.
    """
    target_list = _normalize_targets(targets)
    _check_known(step_graph, target_list)

    closure = _upstream_closure(step_graph.deps, target_list)
    # Preserve the graph's topological order, filtered to the closure.
    return [s for s in step_graph.order if s in closure]


def select_exclusive(
    step_graph: StepGraph, targets: list[str] | tuple[str, ...] | str
) -> list[str]:
    """Return *only* the selected target step(s), in topological order.

    No upstream dependencies are included.  Use this for the ``--exclusively``
    run mode where upstream artefacts are assumed to be already materialized.

    Args:
        step_graph: A validated :class:`~orchetto.graph.builder.StepGraph`.
        targets: One or more target step names.

    Returns:
        The target step names in topological order.

    Raises:
        GraphError: If any target is not a known step.
    """
    target_list = _normalize_targets(targets)
    _check_known(step_graph, target_list)
    target_set = set(target_list)
    return [s for s in step_graph.order if s in target_set]


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _normalize_targets(targets: list[str] | tuple[str, ...] | str) -> list[str]:
    if isinstance(targets, str):
        return [targets]
    return list(targets)


def _check_known(step_graph: StepGraph, targets: list[str]) -> None:
    known = set(step_graph.deps)
    unknown = [t for t in targets if t not in known]
    if unknown:
        raise GraphError(f"Unknown target step(s): {unknown}. Known steps: {sorted(known)}.")


def _upstream_closure(deps: dict[str, set[str]], roots: list[str]) -> set[str]:
    """Return ``roots`` plus all transitive upstream dependencies."""
    closure: set[str] = set()
    stack = list(roots)
    while stack:
        step = stack.pop()
        if step in closure:
            continue
        closure.add(step)
        for parent in deps.get(step, set()):
            if parent not in closure:
                stack.append(parent)
    return closure
