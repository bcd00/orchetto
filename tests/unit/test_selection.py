"""Unit tests for target selection (Phase 4)."""

from __future__ import annotations

import pytest

from orchetto.errors import GraphError
from orchetto.graph.builder import build_graphs
from orchetto.graph.selection import select_exclusive, select_targets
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


def _diamond_pipeline() -> PipelineDef:
    return PipelineDef(
        name="diamond",
        steps=(
            _step("a", outputs={"o": "x.a"}),
            _step("b", inputs={"i": "x.a"}, outputs={"o": "x.b"}),
            _step("c", inputs={"i": "x.a"}, outputs={"o": "x.c"}),
            _step("d", inputs={"b": "x.b", "c": "x.c"}, outputs={"o": "x.d"}),
        ),
    )


def test_select_targets_full_closure() -> None:
    p = _diamond_pipeline()
    sg, _ = build_graphs(p)
    selected = select_targets(sg, "d")
    assert set(selected) == {"a", "b", "c", "d"}
    # In dependency order.
    assert selected.index("a") < selected.index("b")
    assert selected.index("a") < selected.index("c")
    assert selected.index("b") < selected.index("d")
    assert selected.index("c") < selected.index("d")


def test_select_targets_partial_closure() -> None:
    p = _diamond_pipeline()
    sg, _ = build_graphs(p)
    selected = select_targets(sg, "b")
    assert set(selected) == {"a", "b"}
    assert selected == ["a", "b"]


def test_select_targets_multiple_targets() -> None:
    p = _diamond_pipeline()
    sg, _ = build_graphs(p)
    selected = select_targets(sg, ["b", "c"])
    assert set(selected) == {"a", "b", "c"}
    assert selected[0] == "a"


def test_select_targets_single_string_arg() -> None:
    p = _diamond_pipeline()
    sg, _ = build_graphs(p)
    assert select_targets(sg, "a") == ["a"]


def test_select_targets_unknown_target_raises() -> None:
    p = _diamond_pipeline()
    sg, _ = build_graphs(p)
    with pytest.raises(GraphError, match="Unknown target step"):
        select_targets(sg, "zzz")


def test_select_exclusive_returns_only_target() -> None:
    p = _diamond_pipeline()
    sg, _ = build_graphs(p)
    assert select_exclusive(sg, "d") == ["d"]


def test_select_exclusive_multiple_targets() -> None:
    p = _diamond_pipeline()
    sg, _ = build_graphs(p)
    assert select_exclusive(sg, ["b", "d"]) == ["b", "d"]


def test_select_exclusive_no_upstream() -> None:
    p = _diamond_pipeline()
    sg, _ = build_graphs(p)
    # Even though 'd' depends on a, b, c, exclusive mode returns only d.
    selected = select_exclusive(sg, "d")
    assert selected == ["d"]


def test_select_exclusive_unknown_target_raises() -> None:
    p = _diamond_pipeline()
    sg, _ = build_graphs(p)
    with pytest.raises(GraphError, match="Unknown target step"):
        select_exclusive(sg, "nope")


def test_select_targets_with_external_input() -> None:
    p = PipelineDef(
        name="ext",
        external_assets=(ExternalAssetDef(name="raw.x", uri="r.parquet"),),
        steps=(
            _step("a", inputs={"raw": "raw.x"}, outputs={"o": "x.a"}),
            _step("b", inputs={"i": "x.a"}, outputs={"o": "x.b"}),
        ),
    )
    sg, _ = build_graphs(p)
    # Selecting b should include a (its producer) but not the external asset.
    selected = select_targets(sg, "b")
    assert selected == ["a", "b"]
