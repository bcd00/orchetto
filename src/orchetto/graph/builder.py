"""Graph construction and validation for orchetto pipelines.

Two graphs are derived from a :class:`~orchetto.model.defs.PipelineDef`:

* **Step graph** – nodes are step names; edges are execution dependencies
  inferred from asset flow (a step depends on every step that produces one of
  its input assets, or on an external asset).

* **Asset graph** – nodes are asset names (produced *and* external); edges
  capture ``consumes`` / ``produces`` relationships via the ``produced_by`` and
  ``consumed_by`` mappings.

Validation performed by :func:`build_graphs`:

* unique step names
* unique produced asset names
* all non-external inputs are resolvable to a producing step or an external
  asset
* no cycles in the step dependency graph

The structures follow the ADR's suggested internal representation::

    step_deps: dict[str, set[str]]
    produced_by: dict[str, str]
    consumed_by: dict[str, set[str]]

No heavy graph library is used – plain dicts and sets only.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from orchetto.errors import GraphError
from orchetto.graph.topo import topological_sort
from orchetto.model.defs import PipelineDef

__all__ = ["StepGraph", "AssetGraph", "build_graphs", "validate_graph"]


# ---------------------------------------------------------------------------
# Graph containers
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class StepGraph:
    """Step dependency graph.

    Attributes:
        deps: ``{step_name: {upstream_step_name, ...}}``.  External-only
            dependencies are *not* represented here (external assets are not
            steps), so a step whose inputs all come from external assets has
            an empty dependency set.
        order: Steps in topological (dependency-first) order.  Populated by
            :func:`build_graphs`; ``()`` until validated.
    """

    deps: dict[str, set[str]] = field(default_factory=dict)
    order: tuple[str, ...] = ()


@dataclass(frozen=True)
class AssetGraph:
    """Asset-level graph.

    Attributes:
        produced_by: ``{asset_name: step_name}`` for every asset a step
            declares as an output.
        consumed_by: ``{asset_name: {step_name, ...}}`` for every asset used
            as an input by at least one step.
        external: Set of external asset names.
    """

    produced_by: dict[str, str] = field(default_factory=dict)
    consumed_by: dict[str, set[str]] = field(default_factory=dict)
    external: frozenset[str] = field(default_factory=frozenset)

    @property
    def all_assets(self) -> frozenset[str]:
        """Every known asset name (produced or external)."""
        return frozenset(self.produced_by) | self.external


# ---------------------------------------------------------------------------
# Construction
# ---------------------------------------------------------------------------


def build_graphs(pipeline: PipelineDef) -> tuple[StepGraph, AssetGraph]:
    """Build and validate the step and asset graphs for *pipeline*.

    Performs all Phase 4 validations and returns the validated graphs.  The
    step graph's ``order`` field is populated with the topological ordering.

    Args:
        pipeline: A :class:`~orchetto.model.defs.PipelineDef`.

    Returns:
        A ``(StepGraph, AssetGraph)`` pair.

    Raises:
        GraphError: On duplicate step names, duplicate produced asset names,
            unresolvable non-external inputs, or cycles.
    """
    produced_by, consumed_by, external = _build_asset_index(pipeline)
    step_deps = _build_step_deps(pipeline, produced_by, external)
    order = topological_sort(step_deps)
    asset_graph = AssetGraph(
        produced_by=produced_by,
        consumed_by=consumed_by,
        external=external,
    )
    step_graph = StepGraph(deps=step_deps, order=tuple(order))
    return step_graph, asset_graph


def validate_graph(pipeline: PipelineDef) -> tuple[StepGraph, AssetGraph]:
    """Alias for :func:`build_graphs` – explicit validation entry point."""
    return build_graphs(pipeline)


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _build_asset_index(
    pipeline: PipelineDef,
) -> tuple[dict[str, str], dict[str, set[str]], frozenset[str]]:
    """Build ``produced_by`` / ``consumed_by`` / external sets and validate
    uniqueness of produced asset names."""
    produced_by: dict[str, str] = {}
    consumed_by: dict[str, set[str]] = {}
    external = frozenset(a.name for a in pipeline.external_assets)

    # Produced assets: must be unique across steps.
    for step in pipeline.steps:
        for asset_name in step.outputs.values():
            if asset_name in produced_by:
                raise GraphError(
                    f"Duplicate produced asset name {asset_name!r}: "
                    f"declared by both step {produced_by[asset_name]!r} "
                    f"and step {step.name!r}."
                )
            produced_by[asset_name] = step.name

    # Consumed assets: record which steps consume each.
    for step in pipeline.steps:
        for asset_name in step.inputs.values():
            consumed_by.setdefault(asset_name, set()).add(step.name)

    return produced_by, consumed_by, external


def _build_step_deps(
    pipeline: PipelineDef,
    produced_by: dict[str, str],
    external: frozenset[str],
) -> dict[str, set[str]]:
    """Build the step dependency graph and validate input resolvability.

    A step depends on the producing step of each of its non-external inputs.
    Inputs that are neither produced nor external raise ``GraphError``.
    """
    # Ensure every step has an entry (even dependency-free ones).
    deps: dict[str, set[str]] = {step.name: set() for step in pipeline.steps}

    # Detect duplicate step names up front for a clearer error.
    seen: set[str] = set()
    for step in pipeline.steps:
        if step.name in seen:
            raise GraphError(f"Duplicate step name {step.name!r}.")
        seen.add(step.name)

    resolvable = frozenset(produced_by) | external

    for step in pipeline.steps:
        for asset_name in step.inputs.values():
            if asset_name in external:
                # External assets are not steps; no step dependency added.
                continue
            producer = produced_by.get(asset_name)
            if producer is None:
                raise GraphError(
                    f"Step {step.name!r} consumes asset {asset_name!r} which is "
                    f"neither produced by a step nor declared as external."
                )
            # A step never depends on itself via produced assets (that would
            # be a self-cycle, caught later by cycle detection), but guard
            # against accidental self-edges from mis-declared inputs.
            if producer != step.name:
                deps[step.name].add(producer)
            else:
                raise GraphError(
                    f"Step {step.name!r} consumes asset {asset_name!r} that it "
                    f"itself produces (self-cycle)."
                )

    # Also flag any consumed asset that is neither produced nor external.
    for asset_name in (a for step in pipeline.steps for a in step.inputs.values()):
        if asset_name not in resolvable:
            # Already raised above, but keep as a defensive no-op.
            pass

    return deps
