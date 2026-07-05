"""Unit tests for graph builder and validation (Phase 4)."""

from __future__ import annotations

import pytest

from orchetto.errors import GraphError
from orchetto.graph.builder import StepGraph, build_graphs
from orchetto.model.defs import ExternalAssetDef, PipelineDef, StepDef


def _step(
    name: str,
    inputs: dict[str, str] | None = None,
    outputs: dict[str, str] | None = None,
) -> StepDef:
    return StepDef(
        name=name,
        kind="python",
        source=f"scripts/{name}.py",
        inputs=inputs or {},
        outputs=outputs or {},
    )


def _pipeline(
    steps: list[StepDef] | tuple[StepDef, ...],
    external_assets: list[ExternalAssetDef] | tuple[ExternalAssetDef, ...] = (),
) -> PipelineDef:
    return PipelineDef(
        name="test",
        steps=tuple(steps),
        external_assets=tuple(external_assets),
    )


# ---------------------------------------------------------------------------
# Happy path
# ---------------------------------------------------------------------------


def test_build_graphs_basic_linear() -> None:
    p = _pipeline(
        [
            _step("a", outputs={"out": "data.a"}),
            _step("b", inputs={"in": "data.a"}, outputs={"out": "data.b"}),
            _step("c", inputs={"in": "data.b"}, outputs={"out": "data.c"}),
        ]
    )
    step_graph, asset_graph = build_graphs(p)
    assert isinstance(step_graph, StepGraph)
    assert step_graph.order == ("a", "b", "c")
    assert step_graph.deps == {"a": set(), "b": {"a"}, "c": {"b"}}


def test_build_graphs_asset_graph_produced_by() -> None:
    p = _pipeline(
        [
            _step("a", outputs={"out": "data.a"}),
            _step("b", inputs={"in": "data.a"}, outputs={"out": "data.b"}),
        ]
    )
    _, asset_graph = build_graphs(p)
    assert asset_graph.produced_by == {"data.a": "a", "data.b": "b"}
    assert asset_graph.consumed_by == {"data.a": {"b"}}
    assert asset_graph.external == frozenset()


def test_build_graphs_external_assets_not_step_deps() -> None:
    p = _pipeline(
        [
            _step("a", inputs={"raw": "raw.x"}, outputs={"out": "data.a"}),
            _step("b", inputs={"in": "data.a"}, outputs={"out": "data.b"}),
        ],
        external_assets=[ExternalAssetDef(name="raw.x", uri="data/raw.parquet")],
    )
    step_graph, asset_graph = build_graphs(p)
    # External asset is not a step, so 'a' has no step dependencies.
    assert step_graph.deps == {"a": set(), "b": {"a"}}
    assert step_graph.order == ("a", "b")
    assert asset_graph.external == frozenset({"raw.x"})
    assert "raw.x" in asset_graph.consumed_by
    assert asset_graph.consumed_by["raw.x"] == {"a"}


def test_build_graphs_diamond_order() -> None:
    p = _pipeline(
        [
            _step("a", outputs={"o": "x.a"}),
            _step("b", inputs={"i": "x.a"}, outputs={"o": "x.b"}),
            _step("c", inputs={"i": "x.a"}, outputs={"o": "x.c"}),
            _step("d", inputs={"b": "x.b", "c": "x.c"}, outputs={"o": "x.d"}),
        ]
    )
    step_graph, _ = build_graphs(p)
    assert step_graph.order[0] == "a"
    assert step_graph.order[-1] == "d"
    assert step_graph.deps["d"] == {"b", "c"}


def test_build_graphs_empty_pipeline() -> None:
    step_graph, asset_graph = build_graphs(PipelineDef(name="empty"))
    assert step_graph.deps == {}
    assert step_graph.order == ()
    assert asset_graph.produced_by == {}
    assert asset_graph.external == frozenset()


# ---------------------------------------------------------------------------
# Validation errors
# ---------------------------------------------------------------------------


def test_build_graphs_duplicate_step_names() -> None:
    p = _pipeline([_step("a"), _step("a")])
    with pytest.raises(GraphError, match="Duplicate step name"):
        build_graphs(p)


def test_build_graphs_duplicate_produced_asset() -> None:
    p = _pipeline(
        [
            _step("a", outputs={"o": "shared.x"}),
            _step("b", outputs={"o": "shared.x"}),
        ]
    )
    with pytest.raises(GraphError, match="Duplicate produced asset name"):
        build_graphs(p)


def test_build_graphs_missing_input_raises() -> None:
    p = _pipeline([_step("a", inputs={"i": "no.such.asset"})])
    with pytest.raises(GraphError, match="neither produced by a step nor declared as external"):
        build_graphs(p)


def test_build_graphs_cycle_raises() -> None:
    # a produces x.a and consumes x.b; b produces x.b and consumes x.a.
    p = _pipeline(
        [
            _step("a", inputs={"i": "x.b"}, outputs={"o": "x.a"}),
            _step("b", inputs={"i": "x.a"}, outputs={"o": "x.b"}),
        ]
    )
    with pytest.raises(GraphError, match="Cycle detected"):
        build_graphs(p)


def test_build_graphs_self_cycle_raises() -> None:
    p = _pipeline([_step("a", inputs={"i": "x.a"}, outputs={"o": "x.a"})])
    with pytest.raises(GraphError, match="self-cycle"):
        build_graphs(p)


def test_build_graphs_external_resolves_input() -> None:
    p = _pipeline(
        [_step("a", inputs={"raw": "raw.x"}, outputs={"o": "data.a"})],
        external_assets=[ExternalAssetDef(name="raw.x", uri="r.parquet")],
    )
    # Should not raise – external asset resolves the input.
    step_graph, asset_graph = build_graphs(p)
    assert step_graph.deps == {"a": set()}
    assert asset_graph.external == frozenset({"raw.x"})
