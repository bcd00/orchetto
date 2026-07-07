"""Text and DOT rendering for step and asset graphs.

This module provides rendering functions that turn the
:class:`~orchetto.graph.builder.StepGraph` and
:class:`~orchetto.graph.builder.AssetGraph` structures into either
human-readable text or Graphviz DOT output.

Text rendering
--------------

* :func:`render_step_graph` – adjacency list + topological order.
* :func:`render_asset_graph` – per-asset producer/consumer listing, including
  external assets.

DOT export
----------

* :func:`render_step_graph_dot` – ``digraph`` with step nodes and dependency
  edges (upstream -> downstream).
* :func:`render_asset_graph_dot` – bipartite ``digraph`` with step nodes
  (boxes) and asset nodes (ellipses).  External assets are styled
  differently from produced assets.  Edges show data flow: ``asset ->
  step`` (consumed) and ``step -> asset`` (produced).

The DOT output is valid Graphviz and can be rendered with ``dot -Tpng`` or
similar tools.
"""

from __future__ import annotations

from orchetto.graph.builder import AssetGraph, StepGraph

__all__ = [
    "render_asset_graph",
    "render_asset_graph_dot",
    "render_step_graph",
    "render_step_graph_dot",
]


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _dot_escape(value: str) -> str:
    """Escape a string for use as a quoted DOT identifier or label.

    Escapes backslashes, double quotes, and literal newline characters.
    Newlines are turned into the DOT escape sequence ``\\n`` so that
    names containing raw newlines don't break the quoted string.
    """
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def _dot_id(prefix: str, name: str) -> str:
    """Return a unique DOT node identifier combining *prefix* and *name*.

    A prefix is used to avoid collisions between step names and asset names
    that happen to be identical.
    """
    return f'"{_dot_escape(prefix)}_{_dot_escape(name)}"'


# ---------------------------------------------------------------------------
# Text rendering
# ---------------------------------------------------------------------------


def render_step_graph(pipeline_name: str, step_graph: StepGraph) -> str:
    """Render the step dependency graph as human-readable text.

    The output includes an adjacency list (``step <- deps``) and the
    topological execution order.

    Args:
        pipeline_name: Name of the pipeline (used in the header).
        step_graph: A validated :class:`~orchetto.graph.builder.StepGraph`.

    Returns:
        A multi-line string suitable for printing to the terminal.
    """
    lines: list[str] = []
    lines.append(f"Step graph: {pipeline_name} ({len(step_graph.deps)} steps)")
    lines.append("")
    lines.append("Dependencies (adjacency list):")
    for step_name in step_graph.order:
        deps = sorted(step_graph.deps.get(step_name, set()))
        if deps:
            lines.append(f"  {step_name} <- {', '.join(deps)}")
        else:
            lines.append(f"  {step_name} <- (none)")
    lines.append("")
    lines.append("Topological order:")
    lines.append("  " + " -> ".join(step_graph.order))
    return "\n".join(lines)


def render_asset_graph(pipeline_name: str, asset_graph: AssetGraph) -> str:
    """Render the asset graph as human-readable text.

    Lists every asset (external and produced) with its producer and
    consumers.

    Args:
        pipeline_name: Name of the pipeline (used in the header).
        asset_graph: A validated :class:`~orchetto.graph.builder.AssetGraph`.

    Returns:
        A multi-line string suitable for printing to the terminal.
    """
    all_assets = sorted(asset_graph.all_assets)
    lines: list[str] = []
    lines.append(f"Asset graph: {pipeline_name} ({len(all_assets)} assets)")
    lines.append("")
    for name in all_assets:
        if name in asset_graph.external:
            kind = "external"
            producer = "(external)"
        else:
            kind = "produced"
            producer = asset_graph.produced_by.get(name, "?")
        consumers = sorted(asset_graph.consumed_by.get(name, set()))
        consumers_str = ", ".join(consumers) if consumers else "(none)"
        lines.append(f"  [{kind}] {name}")
        lines.append(f"      produced by: {producer}")
        lines.append(f"      consumed by: {consumers_str}")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# DOT export
# ---------------------------------------------------------------------------


def render_step_graph_dot(pipeline_name: str, step_graph: StepGraph) -> str:
    """Render the step dependency graph in Graphviz DOT format.

    Nodes are step names (drawn as boxes).  Edges point from upstream
    dependencies to downstream dependents, matching execution order.

    Args:
        pipeline_name: Name of the pipeline (used as the graph label).
        step_graph: A validated :class:`~orchetto.graph.builder.StepGraph`.

    Returns:
        A DOT string that can be piped to ``dot`` (e.g.
        ``dot -Tpng -o graph.png``).
    """
    lines: list[str] = []
    lines.append(f'digraph "{_dot_escape(pipeline_name)}_steps" {{')
    lines.append("  rankdir=LR;")
    lines.append('  label="Step graph: ' + _dot_escape(pipeline_name) + '";')
    lines.append("  labelloc=t;")
    lines.append("  node [shape=box];")
    lines.append("")

    # Declare all step nodes.
    for step_name in step_graph.order:
        lines.append(f'  {_dot_id("step", step_name)} [label="{_dot_escape(step_name)}"];')

    lines.append("")

    # Edges: upstream -> downstream.
    for step_name in step_graph.order:
        for upstream in sorted(step_graph.deps.get(step_name, set())):
            lines.append(f"  {_dot_id('step', upstream)} -> {_dot_id('step', step_name)};")

    lines.append("}")
    return "\n".join(lines)


def render_asset_graph_dot(pipeline_name: str, asset_graph: AssetGraph) -> str:
    """Render the asset graph in Graphviz DOT format.

    Produces a bipartite digraph with step nodes (boxes) and asset nodes
    (ellipses).  External assets are filled with a light grey background;
    produced assets are white.  Edges show data flow:

    * ``asset -> step`` when a step *consumes* an asset.
    * ``step -> asset`` when a step *produces* an asset.

    This gives a left-to-right flow: external asset -> step -> produced
    asset -> step -> produced asset.

    Args:
        pipeline_name: Name of the pipeline (used as the graph label).
        asset_graph: A validated :class:`~orchetto.graph.builder.AssetGraph`.

    Returns:
        A DOT string renderable by Graphviz.
    """
    lines: list[str] = []
    lines.append(f'digraph "{_dot_escape(pipeline_name)}_assets" {{')
    lines.append("  rankdir=LR;")
    lines.append('  label="Asset graph: ' + _dot_escape(pipeline_name) + '";')
    lines.append("  labelloc=t;")
    lines.append("")

    # Collect all step names that appear as producers or consumers.
    step_names: set[str] = set(asset_graph.produced_by.values())
    for consumers in asset_graph.consumed_by.values():
        step_names.update(consumers)

    # Declare step nodes (boxes).
    lines.append("  // Steps")
    lines.append("  node [shape=box, style=filled, fillcolor=lightblue];")
    for step_name in sorted(step_names):
        lines.append(f'  {_dot_id("step", step_name)} [label="{_dot_escape(step_name)}"];')
    lines.append("")

    # Declare asset nodes (ellipses).
    #
    # MVP limitation: asset nodes are declared only from `external` and
    # `produced_by`.  The consumes-edges section below references
    # `_dot_id('asset', asset_name)` for every key in `consumed_by`.  If an
    # `AssetGraph` were constructed with a `consumed_by` key that is neither
    # in `produced_by` nor `external`, the edge would reference an undeclared
    # node (Graphviz would auto-declare it with default attributes, missing
    # the ellipse styling).  In practice, `build_graphs` validates this
    # invariant via `_build_step_deps` before returning, so this cannot
    # occur with graphs from the normal pipeline.  This is an implicit
    # assumption rather than a bug.
    lines.append("  // Assets")
    lines.append("  node [shape=ellipse, style=filled, fillcolor=white];")
    for asset_name in sorted(asset_graph.external):
        label = f"{_dot_escape(asset_name)}\\n(external)"
        lines.append(f'  {_dot_id("asset", asset_name)} [label="{label}", fillcolor=lightgrey];')
    for asset_name in sorted(asset_graph.produced_by):
        lines.append(f'  {_dot_id("asset", asset_name)} [label="{_dot_escape(asset_name)}"];')
    lines.append("")

    # Edges: step -> produced asset.
    lines.append("  // Produces edges (step -> asset)")
    for asset_name, step_name in sorted(asset_graph.produced_by.items()):
        lines.append(f"  {_dot_id('step', step_name)} -> {_dot_id('asset', asset_name)};")
    lines.append("")

    # Edges: consumed asset -> step.
    # See the MVP-limitation comment above the asset node declarations:
    # every asset_name here is assumed to be in produced_by | external.
    lines.append("  // Consumes edges (asset -> step)")
    for asset_name, consumers in sorted(asset_graph.consumed_by.items()):
        for step_name in sorted(consumers):
            lines.append(f"  {_dot_id('asset', asset_name)} -> {_dot_id('step', step_name)};")

    lines.append("}")
    return "\n".join(lines)
