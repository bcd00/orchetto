"""Inspection and rendering utilities for orchetto pipelines.

Public API:

* :func:`render_step_graph` – text rendering of the step dependency graph.
* :func:`render_asset_graph` – text rendering of the asset graph.
* :func:`render_step_graph_dot` – DOT (Graphviz) export of the step graph.
* :func:`render_asset_graph_dot` – DOT (Graphviz) export of the asset graph.
* :func:`diff_runs` – structured diff between two runs.
* :func:`render_run_diff` – text rendering of a run diff.
"""

from __future__ import annotations

from orchetto.inspect.diff import RunDiff, diff_runs, render_run_diff
from orchetto.inspect.graph_views import (
    render_asset_graph,
    render_asset_graph_dot,
    render_step_graph,
    render_step_graph_dot,
)

__all__ = [
    "RunDiff",
    "diff_runs",
    "render_asset_graph",
    "render_asset_graph_dot",
    "render_run_diff",
    "render_step_graph",
    "render_step_graph_dot",
]
