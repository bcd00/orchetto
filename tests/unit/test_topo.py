"""Unit tests for topological sort and cycle detection (Phase 4)."""

from __future__ import annotations

import pytest

from orchetto.errors import GraphError
from orchetto.graph.topo import detect_cycle, topological_sort


def test_topo_sort_empty() -> None:
    assert topological_sort({}) == []


def test_topo_sort_single_node() -> None:
    assert topological_sort({"a": set()}) == ["a"]


def test_topo_sort_linear_chain() -> None:
    # a -> b -> c  (c depends on b depends on a)
    deps = {"a": set(), "b": {"a"}, "c": {"b"}}
    order = topological_sort(deps)
    assert order == ["a", "b", "c"]


def test_topo_sort_diamond() -> None:
    # a -> b, a -> c, b -> d, c -> d
    deps = {"a": set(), "b": {"a"}, "c": {"a"}, "d": {"b", "c"}}
    order = topological_sort(deps)
    assert order[0] == "a"
    assert order[-1] == "d"
    assert set(order[:3]) == {"a", "b", "c"}
    # d must come after both b and c.
    assert order.index("d") > order.index("b")
    assert order.index("d") > order.index("c")


def test_topo_sort_respects_dependencies() -> None:
    deps = {"a": set(), "b": {"a"}, "c": {"a"}, "d": {"b", "c"}, "e": {"d"}}
    order = topological_sort(deps)
    for step, parents in deps.items():
        for p in parents:
            assert order.index(p) < order.index(step)


def test_topo_sort_cycle_raises() -> None:
    deps = {"a": {"b"}, "b": {"a"}}
    with pytest.raises(GraphError, match="Cycle detected"):
        topological_sort(deps)


def test_topo_sort_self_cycle_raises() -> None:
    deps = {"a": {"a"}}
    with pytest.raises(GraphError, match="Cycle detected"):
        topological_sort(deps)


def test_topo_sort_three_node_cycle_raises() -> None:
    deps = {"a": {"c"}, "b": {"a"}, "c": {"b"}}
    with pytest.raises(GraphError, match="Cycle detected"):
        topological_sort(deps)


def test_detect_cycle_none_on_dag() -> None:
    deps = {"a": set(), "b": {"a"}, "c": {"a", "b"}}
    assert detect_cycle(deps) is None


def test_detect_cycle_returns_path() -> None:
    deps = {"a": {"c"}, "b": {"a"}, "c": {"b"}}
    cycle = detect_cycle(deps)
    assert cycle is not None
    # The cycle closes: first == last element.
    assert cycle[0] == cycle[-1]
    # All three nodes are in the cycle.
    assert set(cycle) == {"a", "b", "c"}


def test_detect_cycle_self_edge() -> None:
    assert detect_cycle({"a": {"a"}}) is not None
