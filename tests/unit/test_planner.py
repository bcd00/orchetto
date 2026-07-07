"""Unit tests for the execution planner (Phase 8)."""

from __future__ import annotations

import json

import pytest

from orchetto.errors import ExecutionError
from orchetto.graph.builder import build_graphs
from orchetto.model.defs import ExternalAssetDef, PipelineDef, StepDef
from orchetto.runtime.planner import (
    STATUS_BLOCKED,
    STATUS_CACHED,
    STATUS_PENDING,
    STATUS_SKIPPED,
    PlannedStep,
    plan_execution,
    plan_from_dict,
    plan_to_json,
)

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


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


def _pipeline_with_external() -> PipelineDef:
    return PipelineDef(
        name="ext",
        external_assets=(ExternalAssetDef(name="raw.x", uri="r.parquet"),),
        steps=(
            _step("a", inputs={"raw": "raw.x"}, outputs={"o": "x.a"}),
            _step("b", inputs={"i": "x.a"}, outputs={"o": "x.b"}),
        ),
    )


# ---------------------------------------------------------------------------
# Normal build mode
# ---------------------------------------------------------------------------


def test_build_mode_full_closure() -> None:
    p = _diamond_pipeline()
    sg, _ = build_graphs(p)
    plan = plan_execution(sg, run_id="run1", mode="build", targets="d")
    assert plan.step_names == ["a", "b", "c", "d"]
    assert all(s.status == STATUS_PENDING for s in plan.steps)


def test_build_mode_partial_closure() -> None:
    p = _diamond_pipeline()
    sg, _ = build_graphs(p)
    plan = plan_execution(sg, run_id="run1", mode="build", targets="b")
    assert plan.step_names == ["a", "b"]


def test_build_mode_multiple_targets() -> None:
    p = _diamond_pipeline()
    sg, _ = build_graphs(p)
    plan = plan_execution(sg, run_id="run1", mode="build", targets=["b", "c"])
    assert set(plan.step_names) == {"a", "b", "c"}
    assert plan.step_names[0] == "a"


def test_build_mode_no_targets_plans_all() -> None:
    p = _diamond_pipeline()
    sg, _ = build_graphs(p)
    plan = plan_execution(sg, run_id="run1", mode="build")
    assert plan.step_names == ["a", "b", "c", "d"]


def test_build_mode_topological_order() -> None:
    p = _diamond_pipeline()
    sg, _ = build_graphs(p)
    plan = plan_execution(sg, run_id="run1", mode="build", targets="d")
    names = plan.step_names
    assert names.index("a") < names.index("b")
    assert names.index("a") < names.index("c")
    assert names.index("b") < names.index("d")
    assert names.index("c") < names.index("d")


def test_build_mode_with_external_input() -> None:
    p = _pipeline_with_external()
    sg, _ = build_graphs(p)
    plan = plan_execution(sg, run_id="run1", mode="build", targets="b")
    assert plan.step_names == ["a", "b"]


# ---------------------------------------------------------------------------
# Exclusive mode
# ---------------------------------------------------------------------------


def test_exclusive_mode_only_target() -> None:
    p = _diamond_pipeline()
    sg, _ = build_graphs(p)
    plan = plan_execution(sg, run_id="run1", mode="exclusive", targets="d")
    assert plan.step_names == ["d"]
    assert plan.steps[0].status == STATUS_PENDING


def test_exclusive_mode_multiple_targets() -> None:
    p = _diamond_pipeline()
    sg, _ = build_graphs(p)
    plan = plan_execution(sg, run_id="run1", mode="exclusive", targets=["b", "d"])
    assert plan.step_names == ["b", "d"]


def test_exclusive_mode_no_upstream() -> None:
    p = _diamond_pipeline()
    sg, _ = build_graphs(p)
    plan = plan_execution(sg, run_id="run1", mode="exclusive", targets="d")
    # d depends on a, b, c but exclusive mode excludes them.
    assert "a" not in plan.step_names
    assert "b" not in plan.step_names
    assert "c" not in plan.step_names


def test_exclusive_mode_no_targets_plans_all() -> None:
    p = _diamond_pipeline()
    sg, _ = build_graphs(p)
    plan = plan_execution(sg, run_id="run1", mode="exclusive")
    assert plan.step_names == ["a", "b", "c", "d"]


# ---------------------------------------------------------------------------
# Cache check
# ---------------------------------------------------------------------------


def test_cache_check_marks_cached() -> None:
    p = _diamond_pipeline()
    sg, _ = build_graphs(p)
    plan = plan_execution(
        sg,
        run_id="run1",
        mode="build",
        targets="d",
        cache_check=lambda step: step in ("a", "b"),
    )
    statuses = {s.step_name: s.status for s in plan.steps}
    assert statuses["a"] == STATUS_CACHED
    assert statuses["b"] == STATUS_CACHED
    assert statuses["c"] == STATUS_PENDING
    assert statuses["d"] == STATUS_PENDING


def test_cache_check_all_hits() -> None:
    p = _diamond_pipeline()
    sg, _ = build_graphs(p)
    plan = plan_execution(
        sg,
        run_id="run1",
        mode="build",
        targets="d",
        cache_check=lambda step: True,
    )
    assert all(s.status == STATUS_CACHED for s in plan.steps)


def test_cache_check_exclusive_mode() -> None:
    p = _diamond_pipeline()
    sg, _ = build_graphs(p)
    plan = plan_execution(
        sg,
        run_id="run1",
        mode="exclusive",
        targets="d",
        cache_check=lambda step: True,
    )
    assert plan.steps[0].status == STATUS_CACHED


# ---------------------------------------------------------------------------
# Input check (exclusive mode blocking)
# ---------------------------------------------------------------------------


def test_input_check_marks_blocked() -> None:
    p = _diamond_pipeline()
    sg, _ = build_graphs(p)
    plan = plan_execution(
        sg,
        run_id="run1",
        mode="exclusive",
        targets="d",
        input_check=lambda step: False,
    )
    assert plan.steps[0].status == STATUS_BLOCKED
    assert "unavailable" in plan.steps[0].reason.lower()


def test_input_check_passes() -> None:
    p = _diamond_pipeline()
    sg, _ = build_graphs(p)
    plan = plan_execution(
        sg,
        run_id="run1",
        mode="exclusive",
        targets="d",
        input_check=lambda step: True,
    )
    assert plan.steps[0].status == STATUS_PENDING


def test_input_check_ignored_in_build_mode() -> None:
    p = _diamond_pipeline()
    sg, _ = build_graphs(p)
    plan = plan_execution(
        sg,
        run_id="run1",
        mode="build",
        targets="d",
        input_check=lambda step: False,
    )
    # input_check only applies in exclusive mode.
    assert all(s.status == STATUS_PENDING for s in plan.steps)


# ---------------------------------------------------------------------------
# Include skipped
# ---------------------------------------------------------------------------


def test_include_skipped_build_mode() -> None:
    p = _diamond_pipeline()
    sg, _ = build_graphs(p)
    plan = plan_execution(
        sg,
        run_id="run1",
        mode="build",
        targets="b",
        include_skipped=True,
    )
    names = plan.step_names
    assert "a" in names and "b" in names
    assert "c" in names and "d" in names
    # Skipped steps come after planned steps.
    skipped = [s for s in plan.steps if s.status == STATUS_SKIPPED]
    assert {s.step_name for s in skipped} == {"c", "d"}
    planned = [s for s in plan.steps if s.status == STATUS_PENDING]
    assert {s.step_name for s in planned} == {"a", "b"}


def test_include_skipped_exclusive_mode() -> None:
    p = _diamond_pipeline()
    sg, _ = build_graphs(p)
    plan = plan_execution(
        sg,
        run_id="run1",
        mode="exclusive",
        targets="d",
        include_skipped=True,
    )
    skipped = {s.step_name for s in plan.steps if s.status == STATUS_SKIPPED}
    assert skipped == {"a", "b", "c"}
    pending = {s.step_name for s in plan.steps if s.status == STATUS_PENDING}
    assert pending == {"d"}


# ---------------------------------------------------------------------------
# Serialization
# ---------------------------------------------------------------------------


def test_plan_to_dict() -> None:
    p = _diamond_pipeline()
    sg, _ = build_graphs(p)
    plan = plan_execution(sg, run_id="r1", mode="build", targets="d")
    d = plan.to_dict()
    assert d["run_id"] == "r1"
    assert d["mode"] == "build"
    assert d["targets"] == ["d"]
    assert len(d["steps"]) == 4
    assert d["steps"][0]["step_name"] == "a"
    assert d["steps"][0]["status"] == STATUS_PENDING


def test_plan_to_json() -> None:
    p = _diamond_pipeline()
    sg, _ = build_graphs(p)
    plan = plan_execution(sg, run_id="r1", mode="exclusive", targets="d")
    s = plan_to_json(plan)
    data = json.loads(s)
    assert data["run_id"] == "r1"
    assert data["mode"] == "exclusive"
    assert data["steps"][0]["step_name"] == "d"


def test_plan_from_dict_roundtrip() -> None:
    p = _diamond_pipeline()
    sg, _ = build_graphs(p)
    original = plan_execution(
        sg,
        run_id="r1",
        mode="build",
        targets="d",
        cache_check=lambda step: step == "a",
    )
    d = original.to_dict()
    restored = plan_from_dict(d)
    assert restored.run_id == original.run_id
    assert restored.mode == original.mode
    assert restored.targets == original.targets
    assert restored.step_names == original.step_names
    assert [s.status for s in restored.steps] == [s.status for s in original.steps]


def test_plan_from_dict_ignores_unknown_keys() -> None:
    data = {
        "run_id": "r1",
        "mode": "build",
        "targets": ["d"],
        "steps": [{"step_name": "a", "reason": "test", "status": "pending"}],
        "unknown_key": "ignored",
    }
    plan = plan_from_dict(data)
    assert plan.run_id == "r1"
    assert len(plan.steps) == 1


def test_planned_step_to_dict() -> None:
    ps = PlannedStep(step_name="x", reason="test", status=STATUS_PENDING)
    d = ps.to_dict()
    assert d == {"step_name": "x", "reason": "test", "status": "pending"}


# ---------------------------------------------------------------------------
# ExecutionPlan convenience methods
# ---------------------------------------------------------------------------


def test_plan_get_returns_step() -> None:
    p = _diamond_pipeline()
    sg, _ = build_graphs(p)
    plan = plan_execution(sg, run_id="r1", mode="build", targets="d")
    ps = plan.get("b")
    assert ps is not None
    assert ps.step_name == "b"


def test_plan_get_returns_none_for_unknown() -> None:
    p = _diamond_pipeline()
    sg, _ = build_graphs(p)
    plan = plan_execution(sg, run_id="r1", mode="build", targets="d")
    assert plan.get("zzz") is None


def test_plan_step_names_property() -> None:
    p = _diamond_pipeline()
    sg, _ = build_graphs(p)
    plan = plan_execution(sg, run_id="r1", mode="build", targets="b")
    assert plan.step_names == ["a", "b"]


# ---------------------------------------------------------------------------
# Error handling
# ---------------------------------------------------------------------------


def test_unsupported_mode_raises() -> None:
    p = _diamond_pipeline()
    sg, _ = build_graphs(p)
    with pytest.raises(ExecutionError, match="Unsupported execution mode"):
        plan_execution(sg, run_id="r1", mode="bogus", targets="d")


def test_known_but_unimplemented_mode_raises() -> None:
    p = _diamond_pipeline()
    sg, _ = build_graphs(p)
    with pytest.raises(ExecutionError, match="Unsupported execution mode"):
        plan_execution(sg, run_id="r1", mode="missing_only", targets="d")


# ---------------------------------------------------------------------------
# Default mode is build
# ---------------------------------------------------------------------------


def test_default_mode_is_build() -> None:
    p = _diamond_pipeline()
    sg, _ = build_graphs(p)
    plan = plan_execution(sg, run_id="r1", targets="d")
    assert plan.mode == "build"
    assert plan.step_names == ["a", "b", "c", "d"]


# ---------------------------------------------------------------------------
# Empty pipeline
# ---------------------------------------------------------------------------


def test_empty_pipeline() -> None:
    p = PipelineDef(name="empty")
    sg, _ = build_graphs(p)
    plan = plan_execution(sg, run_id="r1", mode="build")
    assert plan.steps == []
    assert plan.step_names == []


# ---------------------------------------------------------------------------
# Target deduplication
# ---------------------------------------------------------------------------


def test_duplicate_targets_deduplicated() -> None:
    p = _diamond_pipeline()
    sg, _ = build_graphs(p)
    plan = plan_execution(sg, run_id="r1", mode="build", targets=["b", "b", "a"])
    assert plan.targets == ["b", "a"]


def test_duplicate_targets_exclusive_mode() -> None:
    p = _diamond_pipeline()
    sg, _ = build_graphs(p)
    plan = plan_execution(sg, run_id="r1", mode="exclusive", targets=["d", "d"])
    assert plan.targets == ["d"]
    assert plan.step_names == ["d"]


# ---------------------------------------------------------------------------
# plan_from_dict error handling
# ---------------------------------------------------------------------------


def test_plan_from_dict_missing_run_id_raises() -> None:
    with pytest.raises(KeyError, match="run_id"):
        plan_from_dict({"mode": "build", "steps": []})


def test_plan_from_dict_missing_step_name_raises() -> None:
    with pytest.raises(KeyError, match="step_name"):
        plan_from_dict({"run_id": "r1", "steps": [{"reason": "no name", "status": "pending"}]})


def test_plan_from_dict_missing_step_name_clear_message() -> None:
    try:
        plan_from_dict({"run_id": "r1", "steps": [{"reason": "x"}, {"reason": "y"}]})
    except KeyError as exc:
        assert "index 0" in str(exc)
    else:
        pytest.fail("Expected KeyError")


def test_plan_from_dict_empty_steps_ok() -> None:
    plan = plan_from_dict({"run_id": "r1"})
    assert plan.run_id == "r1"
    assert plan.steps == []
    assert plan.mode == "build"
    assert plan.targets == []


# ---------------------------------------------------------------------------
# Phase 23: MODE_FORCE and MODE_CHANGED_ONLY
# ---------------------------------------------------------------------------


def test_force_mode_selects_upstream_closure() -> None:
    """MODE_FORCE selects the full upstream closure, same as build mode."""
    p = _diamond_pipeline()
    sg, _ = build_graphs(p)
    plan = plan_execution(sg, run_id="r1", mode="force", targets="d")
    assert plan.mode == "force"
    assert plan.step_names == ["a", "b", "c", "d"]


def test_force_mode_all_steps_pending() -> None:
    """MODE_FORCE ignores cache_check – all steps are pending."""
    p = _diamond_pipeline()
    sg, _ = build_graphs(p)

    def always_cache(step_name: str) -> bool:
        return True

    plan = plan_execution(sg, run_id="r1", mode="force", targets="d", cache_check=always_cache)
    for ps in plan.steps:
        assert ps.status == STATUS_PENDING


def test_changed_only_mode_selects_upstream_closure() -> None:
    """MODE_CHANGED_ONLY selects the full upstream closure."""
    p = _diamond_pipeline()
    sg, _ = build_graphs(p)
    plan = plan_execution(sg, run_id="r1", mode="changed_only", targets="d")
    assert plan.mode == "changed_only"
    assert plan.step_names == ["a", "b", "c", "d"]


def test_changed_only_mode_cache_hit_marks_skipped() -> None:
    """In changed_only mode, cache hits are marked as skipped (not cached)."""
    p = _diamond_pipeline()
    sg, _ = build_graphs(p)

    def always_cache(step_name: str) -> bool:
        return True

    plan = plan_execution(sg, run_id="r1", mode="changed_only", cache_check=always_cache)
    for ps in plan.steps:
        assert ps.status == STATUS_SKIPPED


def test_changed_only_mode_cache_miss_marks_pending() -> None:
    """In changed_only mode, cache misses are marked as pending."""
    p = _diamond_pipeline()
    sg, _ = build_graphs(p)

    def never_cache(step_name: str) -> bool:
        return False

    plan = plan_execution(sg, run_id="r1", mode="changed_only", cache_check=never_cache)
    for ps in plan.steps:
        assert ps.status == STATUS_PENDING


def test_build_mode_cache_hit_marks_cached() -> None:
    """In build mode, cache hits are marked as cached (not skipped)."""
    p = _diamond_pipeline()
    sg, _ = build_graphs(p)

    def always_cache(step_name: str) -> bool:
        return True

    plan = plan_execution(sg, run_id="r1", mode="build", cache_check=always_cache)
    for ps in plan.steps:
        assert ps.status == STATUS_CACHED


def test_force_mode_no_targets_selects_all() -> None:
    """MODE_FORCE with no targets selects all steps."""
    p = _diamond_pipeline()
    sg, _ = build_graphs(p)
    plan = plan_execution(sg, run_id="r1", mode="force")
    assert plan.step_names == ["a", "b", "c", "d"]


def test_changed_only_mode_no_targets_selects_all() -> None:
    """MODE_CHANGED_ONLY with no targets selects all steps."""
    p = _diamond_pipeline()
    sg, _ = build_graphs(p)
    plan = plan_execution(sg, run_id="r1", mode="changed_only")
    assert plan.step_names == ["a", "b", "c", "d"]
