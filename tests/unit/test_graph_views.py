"""Unit tests for inspect.graph_views – text and DOT rendering of graphs."""

from __future__ import annotations

from orchetto.graph.builder import AssetGraph, StepGraph
from orchetto.inspect.graph_views import (
    render_asset_graph,
    render_asset_graph_dot,
    render_step_graph,
    render_step_graph_dot,
)

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


def _sample_step_graph() -> StepGraph:
    return StepGraph(
        deps={"clean": set(), "publish": {"clean"}},
        order=("clean", "publish"),
    )


def _sample_asset_graph() -> AssetGraph:
    return AssetGraph(
        produced_by={"data.cleaned": "clean", "data.published": "publish"},
        consumed_by={"raw.data": {"clean"}, "data.cleaned": {"publish"}},
        external=frozenset({"raw.data"}),
    )


# ---------------------------------------------------------------------------
# Text rendering: step graph
# ---------------------------------------------------------------------------


def test_render_step_graph_text_basic() -> None:
    sg = _sample_step_graph()
    out = render_step_graph("my_pipeline", sg)
    assert "Step graph: my_pipeline" in out
    assert "(2 steps)" in out
    assert "clean <- (none)" in out
    assert "publish <- clean" in out
    assert "Topological order:" in out
    assert "clean -> publish" in out


def test_render_step_graph_text_empty() -> None:
    sg = StepGraph(deps={}, order=())
    out = render_step_graph("empty", sg)
    assert "Step graph: empty" in out
    assert "(0 steps)" in out


# ---------------------------------------------------------------------------
# Text rendering: asset graph
# ---------------------------------------------------------------------------


def test_render_asset_graph_text_includes_external_and_produced() -> None:
    ag = _sample_asset_graph()
    out = render_asset_graph("my_pipeline", ag)
    assert "Asset graph: my_pipeline" in out
    assert "[external] raw.data" in out
    assert "[produced] data.cleaned" in out
    assert "[produced] data.published" in out
    assert "produced by: clean" in out
    assert "produced by: publish" in out
    assert "consumed by: clean" in out
    assert "consumed by: publish" in out
    assert "(external)" in out


def test_render_asset_graph_text_no_consumers() -> None:
    ag = AssetGraph(
        produced_by={"data.out": "step_a"},
        consumed_by={},
        external=frozenset(),
    )
    out = render_asset_graph("p", ag)
    assert "[produced] data.out" in out
    assert "consumed by: (none)" in out


# ---------------------------------------------------------------------------
# DOT export: step graph
# ---------------------------------------------------------------------------


def test_render_step_graph_dot_basic() -> None:
    sg = _sample_step_graph()
    dot = render_step_graph_dot("my_pipeline", sg)
    assert dot.startswith("digraph ")
    assert "rankdir=LR;" in dot
    assert "shape=box" in dot
    # Both step nodes declared.
    assert 'label="clean"' in dot
    assert 'label="publish"' in dot
    # Edge from clean to publish.
    assert "->" in dot


def test_render_step_graph_dot_empty() -> None:
    sg = StepGraph(deps={}, order=())
    dot = render_step_graph_dot("empty", sg)
    assert dot.startswith("digraph ")
    assert dot.rstrip().endswith("}")


def test_render_step_graph_dot_escapes_quotes() -> None:
    sg = StepGraph(deps={'step"q': set()}, order=('step"q',))
    dot = render_step_graph_dot("p", sg)
    assert '\\"' in dot


def test_render_step_graph_dot_escapes_newlines() -> None:
    sg = StepGraph(deps={"step\nq": set()}, order=("step\nq",))
    dot = render_step_graph_dot("p", sg)
    # Literal newline must not appear inside the DOT quoted strings.
    assert "step\nq" not in dot
    assert "\\n" in dot


# ---------------------------------------------------------------------------
# DOT export: asset graph
# ---------------------------------------------------------------------------


def test_render_asset_graph_dot_basic() -> None:
    ag = _sample_asset_graph()
    dot = render_asset_graph_dot("my_pipeline", ag)
    assert dot.startswith("digraph ")
    assert "rankdir=LR;" in dot
    # Step nodes as boxes.
    assert "shape=box" in dot
    # Asset nodes as ellipses.
    assert "shape=ellipse" in dot
    # External asset styled with lightgrey.
    assert "fillcolor=lightgrey" in dot
    # Produced asset nodes present.
    assert "data.cleaned" in dot
    assert "data.published" in dot
    assert "raw.data" in dot
    # Produces edge: step -> asset.
    assert "->" in dot


def test_render_asset_graph_dot_external_label() -> None:
    ag = AssetGraph(
        produced_by={},
        consumed_by={"ext.data": {"step_a"}},
        external=frozenset({"ext.data"}),
    )
    dot = render_asset_graph_dot("p", ag)
    assert "(external)" in dot
    assert "fillcolor=lightgrey" in dot


def test_render_asset_graph_dot_no_external() -> None:
    ag = AssetGraph(
        produced_by={"data.out": "step_a"},
        consumed_by={},
        external=frozenset(),
    )
    dot = render_asset_graph_dot("p", ag)
    assert "fillcolor=lightgrey" not in dot
    assert "data.out" in dot


def test_render_asset_graph_dot_escapes_quotes() -> None:
    ag = AssetGraph(
        produced_by={'asset"q': 'step"s'},
        consumed_by={},
        external=frozenset(),
    )
    dot = render_asset_graph_dot("p", ag)
    assert '\\"' in dot


def test_render_asset_graph_dot_escapes_newlines() -> None:
    ag = AssetGraph(
        produced_by={"asset\nq": "step\ns"},
        consumed_by={},
        external=frozenset(),
    )
    dot = render_asset_graph_dot("p", ag)
    # Literal newlines must not appear inside DOT quoted strings.
    assert "asset\nq" not in dot
    assert "step\ns" not in dot
    assert "\\n" in dot


# ---------------------------------------------------------------------------
# DOT structural validity
# ---------------------------------------------------------------------------


def test_step_graph_dot_has_balanced_braces() -> None:
    sg = _sample_step_graph()
    dot = render_step_graph_dot("p", sg)
    assert dot.count("{") == dot.count("}")
    assert dot.rstrip().endswith("}")


def test_asset_graph_dot_has_balanced_braces() -> None:
    ag = _sample_asset_graph()
    dot = render_asset_graph_dot("p", ag)
    assert dot.count("{") == dot.count("}")
    assert dot.rstrip().endswith("}")
