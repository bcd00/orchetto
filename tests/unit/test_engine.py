"""Unit tests for Phase 13: execution engine.

Covers the acceptance criteria:

* end-to-end execution works for a pipeline with:
  - external input
  - Python step
  - Bash step
* run status is correct
* failed step stops downstream execution
"""

from __future__ import annotations

import json
import textwrap
from pathlib import Path
from typing import Any

import pytest

from orchetto.model.defs import ExternalAssetDef, PipelineDef, StepDef
from orchetto.runtime.engine import execute_plan
from orchetto.runtime.planner import STATUS_BLOCKED, plan_execution
from orchetto.storage import StoragePaths, read_events, setup_storage

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def paths(tmp_path: Path) -> StoragePaths:
    (tmp_path / "pyproject.toml").write_text("")
    return setup_storage(tmp_path)


@pytest.fixture
def run_id(paths: StoragePaths) -> str:
    from orchetto.runtime import create_run

    ctx = create_run(paths, "test_pipeline")
    return ctx.record.run_id


def _write_source(tmp_path: Path, name: str, content: str) -> Path:
    scripts = tmp_path / "scripts"
    scripts.mkdir(exist_ok=True)
    path = scripts / f"{name}.py"
    path.write_text(textwrap.dedent(content))
    return path


def _build_graph(pipeline: PipelineDef):
    from orchetto.graph.builder import build_graphs

    step_graph, _ = build_graphs(pipeline)
    return step_graph


# ---------------------------------------------------------------------------
# Combined pipeline: external input → Python step → Bash step
# ---------------------------------------------------------------------------


def test_execute_plan_combined_external_python_bash(
    paths: StoragePaths,
    run_id: str,
    tmp_path: Path,
) -> None:
    """End-to-end: a pipeline with external input, a Python step, and a Bash step.

    Pipeline:
        raw.data (external) → python_step → x.transformed → bash_step → x.final
    """
    # Create the external file.
    ext_file = tmp_path / "data.json"
    ext_file.write_text(json.dumps({"value": 99}))

    # Python step: reads external input via runtime API, saves transformed output.
    py_src = _write_source(
        tmp_path,
        "transform",
        """
        import json
        from orchetto.runtime_api import input_path, save

        p = input_path("raw.data")
        with open(p) as f:
            data = json.load(f)

        save("x.transformed", {"value": data["value"] * 2})
        print("python step done")
        """,
    )

    steps = (
        StepDef(
            name="python_step",
            kind="python",
            source=str(py_src),
            inputs={"raw": "raw.data"},
            outputs={"o": "x.transformed"},
        ),
        StepDef(
            name="bash_step",
            kind="bash",
            command=(
                'cat "$ORCHETTO_INPUT_T" > "$ORCHETTO_OUTPUT_O/data.json" && echo "bash step done"'
            ),
            inputs={"t": "x.transformed"},
            outputs={"o": "x.final"},
        ),
    )
    pipeline = PipelineDef(
        name="combined",
        steps=steps,
        external_assets=(ExternalAssetDef(name="raw.data", uri="data.json"),),
    )

    plan = plan_execution(
        step_graph=_build_graph(pipeline),
        run_id=run_id,
        targets=["bash_step"],
    )

    record = execute_plan(
        pipeline_def=pipeline,
        plan=plan,
        workspace_root=paths.workspace_root,
        stream_to_console=False,
        paths=paths,
    )

    # Run status is correct.
    assert record.status == "success"
    assert record.steps.get("python_step") == "success"
    assert record.steps.get("bash_step") == "success"

    # Both artefacts should be registered.
    assert "x.transformed" in record.produced_artifacts
    assert "x.final" in record.produced_artifacts

    # Verify the bash step read the Python step's output correctly.
    final_data = paths.artefact_version_dir("x.final", run_id) / "data.json"
    assert final_data.exists()
    final = json.loads(final_data.read_text())
    assert final == {"value": 198}

    # Verify events.
    events = read_events(paths, run_id)
    types = [e["type"] for e in events]
    assert "run_started" in types
    assert "run_finished" in types
    assert types.count("step_started") == 2
    assert types.count("step_finished") == 2
    assert types.count("artefact_registered") == 2
    stdout_lines = [e["line"] for e in events if e["type"] == "step_stdout"]
    assert any("python step done" in line for line in stdout_lines)
    assert any("bash step done" in line for line in stdout_lines)


# ---------------------------------------------------------------------------
# Failed step stops downstream execution (mixed Python/Bash)
# ---------------------------------------------------------------------------


def test_execute_plan_failure_stops_downstream_mixed(
    paths: StoragePaths,
    run_id: str,
    tmp_path: Path,
) -> None:
    """A failing Python step stops a downstream Bash step from running."""
    fail_src = _write_source(
        tmp_path,
        "fail",
        """
        import sys
        print("failing now")
        sys.exit(1)
        """,
    )

    steps = (
        StepDef(
            name="fail",
            kind="python",
            source=str(fail_src),
            outputs={"o": "x.fail"},
        ),
        StepDef(
            name="after",
            kind="bash",
            command='echo "should not run"',
            inputs={"i": "x.fail"},
            outputs={"o": "x.after"},
        ),
    )
    pipeline = PipelineDef(name="mixed_fail", steps=steps)

    plan = plan_execution(
        step_graph=_build_graph(pipeline),
        run_id=run_id,
        targets=["after"],
    )

    record = execute_plan(
        pipeline_def=pipeline,
        plan=plan,
        workspace_root=paths.workspace_root,
        stream_to_console=False,
        paths=paths,
    )

    assert record.status == "failed"
    assert record.steps.get("fail") == "failed"
    # Downstream bash step should not have been executed.
    assert "after" not in record.steps

    events = read_events(paths, run_id)
    types = [e["type"] for e in events]
    assert "step_failed" in types
    assert "run_finished" in types
    assert types.count("step_started") == 1


# ---------------------------------------------------------------------------
# Missing external asset causes clean failure before execution
# ---------------------------------------------------------------------------


def test_execute_plan_missing_external_asset_fails_before_execution(
    paths: StoragePaths,
    run_id: str,
    tmp_path: Path,
) -> None:
    """A missing external asset file causes the step to fail before execution.

    The step body never executes – the engine detects the missing file
    after emitting step_started and fails cleanly before invoking the executor.
    """
    py_src = _write_source(
        tmp_path,
        "consumer",
        """
        from orchetto.runtime_api import load
        load("raw.data")
        """,
    )

    steps = (
        StepDef(
            name="consumer",
            kind="python",
            source=str(py_src),
            inputs={"raw": "raw.data"},
            outputs={"o": "x.out"},
        ),
    )
    pipeline = PipelineDef(
        name="missing_ext",
        steps=steps,
        external_assets=(ExternalAssetDef(name="raw.data", uri="nonexistent.json"),),
    )

    plan = plan_execution(
        step_graph=_build_graph(pipeline),
        run_id=run_id,
        targets=["consumer"],
    )

    record = execute_plan(
        pipeline_def=pipeline,
        plan=plan,
        workspace_root=paths.workspace_root,
        stream_to_console=False,
        paths=paths,
    )

    assert record.status == "failed"
    assert record.steps.get("consumer") == "failed"

    events = read_events(paths, run_id)
    types = [e["type"] for e in events]
    assert "step_started" in types
    assert "step_failed" in types
    # The step should not have finished – it failed before execution.
    assert "step_finished" not in types
    # The error message should mention the missing external asset.
    fail_events = [e for e in events if e["type"] == "step_failed"]
    assert any("not found" in e.get("error", "") for e in fail_events)
    # No stdout/stderr lines – the step body never ran.
    assert "step_stdout" not in types
    assert "step_stderr" not in types


# ---------------------------------------------------------------------------
# Missing produced artefact causes clean failure (not unhandled exception)
# ---------------------------------------------------------------------------


def test_execute_plan_missing_produced_artefact_fails_cleanly(
    paths: StoragePaths,
    run_id: str,
    tmp_path: Path,
) -> None:
    """A step whose input asset has no registered version fails cleanly.

    The producing step was never run, so _resolve_input_path raises
    ExecutionError.  The engine should catch it, emit step_failed, and
    return a failed RunRecord – not propagate an unhandled exception.
    """
    py_src = _write_source(
        tmp_path,
        "downstream",
        """
        from orchetto.runtime_api import load
        load("x.upstream")
        """,
    )

    steps = (
        StepDef(
            name="upstream",
            kind="python",
            source=str(_write_source(tmp_path, "upstream", "print('up')")),
            outputs={"o": "x.upstream"},
        ),
        StepDef(
            name="downstream",
            kind="python",
            source=str(py_src),
            inputs={"u": "x.upstream"},
            outputs={"o": "x.downstream"},
        ),
    )
    pipeline = PipelineDef(name="missing_produced", steps=steps)

    # Plan only the downstream step in exclusive mode – upstream never
    # runs, so x.upstream has no registered artefact version.
    plan = plan_execution(
        step_graph=_build_graph(pipeline),
        run_id=run_id,
        mode="exclusive",
        targets=["downstream"],
    )

    record = execute_plan(
        pipeline_def=pipeline,
        plan=plan,
        workspace_root=paths.workspace_root,
        stream_to_console=False,
        paths=paths,
    )

    assert record.status == "failed"
    assert record.steps.get("downstream") == "failed"

    events = read_events(paths, run_id)
    types = [e["type"] for e in events]
    assert "step_failed" in types
    assert "step_finished" not in types
    # No stdout/stderr lines – the step body never ran.
    assert "step_stdout" not in types


# ---------------------------------------------------------------------------
# Phase 23: Caching behaviour
# ---------------------------------------------------------------------------


def test_execute_plan_cached_step_skipped(
    paths: StoragePaths,
    run_id: str,
    tmp_path: Path,
) -> None:
    """A step marked STATUS_CACHED is skipped and recorded as 'cached'."""
    ext_file = tmp_path / "data.json"
    ext_file.write_text(json.dumps({"value": 1}))

    py_src = _write_source(
        tmp_path,
        "producer",
        """
        from orchetto.runtime_api import load, save
        data = load("raw.data")
        save("x.out", {"doubled": data["value"] * 2})
        """,
    )

    pipeline = PipelineDef(
        name="cache_test",
        external_assets=(ExternalAssetDef(name="raw.data", uri="data.json"),),
        steps=(
            StepDef(
                name="producer",
                kind="python",
                source=str(py_src),
                inputs={"raw": "raw.data"},
                outputs={"o": "x.out"},
            ),
        ),
    )

    from orchetto.runtime.planner import STATUS_CACHED, PlannedStep

    plan = plan_execution(
        step_graph=_build_graph(pipeline),
        run_id=run_id,
        mode="build",
    )
    plan.steps = [
        PlannedStep(step_name="producer", status=STATUS_CACHED, reason="Cache hit"),
    ]

    record = execute_plan(
        pipeline_def=pipeline,
        plan=plan,
        workspace_root=paths.workspace_root,
        stream_to_console=False,
        paths=paths,
    )

    assert record.status == "success"
    assert record.steps.get("producer") == "cached"

    events = read_events(paths, run_id)
    types = [e["type"] for e in events]
    assert "step_cached" in types
    assert "step_started" not in types


def test_execute_plan_saves_cache_record(
    paths: StoragePaths,
    run_id: str,
    tmp_path: Path,
) -> None:
    """After a successful step, a cache record is persisted."""
    from orchetto.runtime.cache import load_cache_record

    ext_file = tmp_path / "data.json"
    ext_file.write_text(json.dumps({"value": 42}))

    py_src = _write_source(
        tmp_path,
        "producer",
        """
        from orchetto.runtime_api import load, save
        data = load("raw.data")
        save("x.out", {"result": data["value"]})
        """,
    )

    pipeline = PipelineDef(
        name="cache_save",
        external_assets=(ExternalAssetDef(name="raw.data", uri="data.json"),),
        steps=(
            StepDef(
                name="producer",
                kind="python",
                source=str(py_src),
                inputs={"raw": "raw.data"},
                outputs={"o": "x.out"},
            ),
        ),
    )

    plan = plan_execution(
        step_graph=_build_graph(pipeline),
        run_id=run_id,
        mode="build",
    )

    record = execute_plan(
        pipeline_def=pipeline,
        plan=plan,
        workspace_root=paths.workspace_root,
        stream_to_console=False,
        paths=paths,
    )

    assert record.status == "success"
    cache_record = load_cache_record(paths, "producer")
    assert cache_record is not None
    assert cache_record.step_name == "producer"
    assert cache_record.run_id == run_id
    assert len(cache_record.fingerprint) == 64


def test_execute_plan_second_run_uses_cache(
    paths: StoragePaths,
    tmp_path: Path,
) -> None:
    """Running the same pipeline twice: second run should cache-hit."""
    from orchetto.runtime import create_run
    from orchetto.runtime.cache import make_cache_check

    ext_file = tmp_path / "data.json"
    ext_file.write_text(json.dumps({"value": 7}))

    py_src = _write_source(
        tmp_path,
        "producer",
        """
        from orchetto.runtime_api import load, save
        data = load("raw.data")
        save("x.out", {"result": data["value"]})
        """,
    )

    pipeline = PipelineDef(
        name="cache_second",
        external_assets=(ExternalAssetDef(name="raw.data", uri="data.json"),),
        steps=(
            StepDef(
                name="producer",
                kind="python",
                source=str(py_src),
                inputs={"raw": "raw.data"},
                outputs={"o": "x.out"},
            ),
        ),
    )

    step_graph = _build_graph(pipeline)

    # First run.
    ctx1 = create_run(paths, "cache_second")
    plan1 = plan_execution(step_graph, run_id=ctx1.record.run_id, mode="build")
    record1 = execute_plan(
        pipeline_def=pipeline,
        plan=plan1,
        workspace_root=paths.workspace_root,
        stream_to_console=False,
        paths=paths,
    )
    assert record1.status == "success"
    assert record1.steps.get("producer") == "success"

    # Second run with cache check.
    ctx2 = create_run(paths, "cache_second")
    cache_check = make_cache_check(paths, pipeline, step_graph, {})
    plan2 = plan_execution(
        step_graph,
        run_id=ctx2.record.run_id,
        mode="build",
        cache_check=cache_check,
    )
    record2 = execute_plan(
        pipeline_def=pipeline,
        plan=plan2,
        workspace_root=paths.workspace_root,
        stream_to_console=False,
        paths=paths,
    )
    assert record2.status == "success"
    assert record2.steps.get("producer") == "cached"


def test_execute_plan_changed_only_emits_cached_event(
    paths: StoragePaths,
    tmp_path: Path,
) -> None:
    """Bug 4: changed_only mode emits step_cached event for cache-hit steps."""
    from orchetto.runtime import create_run
    from orchetto.runtime.cache import make_cache_check
    from orchetto.runtime.planner import STATUS_SKIPPED

    ext_file = tmp_path / "data.json"
    ext_file.write_text(json.dumps({"value": 7}))

    py_src = _write_source(
        tmp_path,
        "producer",
        """
        from orchetto.runtime_api import load, save
        data = load("raw.data")
        save("x.out", {"result": data["value"]})
        """,
    )

    pipeline = PipelineDef(
        name="changed_only_events",
        external_assets=(ExternalAssetDef(name="raw.data", uri="data.json"),),
        steps=(
            StepDef(
                name="producer",
                kind="python",
                source=str(py_src),
                inputs={"raw": "raw.data"},
                outputs={"o": "x.out"},
            ),
        ),
    )

    step_graph = _build_graph(pipeline)

    # First run – executes the step.
    ctx1 = create_run(paths, "changed_only_events")
    plan1 = plan_execution(step_graph, run_id=ctx1.record.run_id, mode="build")
    execute_plan(
        pipeline_def=pipeline,
        plan=plan1,
        workspace_root=paths.workspace_root,
        stream_to_console=False,
        paths=paths,
    )

    # Second run in changed_only mode – step should be cache-hit (skipped).
    ctx2 = create_run(paths, "changed_only_events")
    cache_check = make_cache_check(paths, pipeline, step_graph, {})
    plan2 = plan_execution(
        step_graph,
        run_id=ctx2.record.run_id,
        mode="changed_only",
        cache_check=cache_check,
    )

    # Verify the planner marked it as STATUS_SKIPPED with a "Cache hit" reason.
    assert plan2.steps[0].status == STATUS_SKIPPED
    assert plan2.steps[0].reason.startswith("Cache hit")

    record2 = execute_plan(
        pipeline_def=pipeline,
        plan=plan2,
        workspace_root=paths.workspace_root,
        stream_to_console=False,
        paths=paths,
    )

    assert record2.status == "success"
    assert record2.steps.get("producer") == "cached"

    events = read_events(paths, ctx2.record.run_id)
    types = [e["type"] for e in events]
    assert "step_cached" in types


# ---------------------------------------------------------------------------
# Phase 24: Exclusive mode – blocked step handling
# ---------------------------------------------------------------------------


def test_execute_plan_blocked_step_fails_clearly(
    paths: StoragePaths,
    run_id: str,
    tmp_path: Path,
) -> None:
    """A step marked STATUS_BLOCKED fails the run with a clear error.

    In exclusive mode with input_check, if a required input artefact is
    unavailable the planner marks the step as blocked.  The engine should
    fail the run and emit a step_failed event with the blocking reason.
    """
    py_src = _write_source(
        tmp_path,
        "downstream",
        """
        from orchetto.runtime_api import load
        load("x.upstream")
        """,
    )

    steps = (
        StepDef(
            name="upstream",
            kind="python",
            source=str(_write_source(tmp_path, "upstream", "print('up')")),
            outputs={"o": "x.upstream"},
        ),
        StepDef(
            name="downstream",
            kind="python",
            source=str(py_src),
            inputs={"u": "x.upstream"},
            outputs={"o": "x.downstream"},
        ),
    )
    pipeline = PipelineDef(name="blocked_test", steps=steps)

    # Plan in exclusive mode with input_check – upstream never ran so
    # x.upstream has no registered version, making downstream blocked.
    plan = plan_execution(
        step_graph=_build_graph(pipeline),
        run_id=run_id,
        mode="exclusive",
        targets=["downstream"],
        input_check=lambda step: False,
    )

    assert plan.steps[0].status == STATUS_BLOCKED

    record = execute_plan(
        pipeline_def=pipeline,
        plan=plan,
        workspace_root=paths.workspace_root,
        stream_to_console=False,
        paths=paths,
    )

    assert record.status == "failed"
    assert record.steps.get("downstream") == "failed"

    events = read_events(paths, run_id)
    types = [e["type"] for e in events]
    assert "step_failed" in types
    assert "step_finished" not in types
    assert "step_stdout" not in types

    # The error message should mention unavailable inputs.
    fail_events = [e for e in events if e["type"] == "step_failed"]
    assert any("unavailable" in e.get("error", "").lower() for e in fail_events)


# ---------------------------------------------------------------------------
# Phase 28: cancellation and crash protection
# ---------------------------------------------------------------------------


def test_execute_plan_cancellation_between_steps(
    paths: StoragePaths,
    run_id: str,
    tmp_path: Path,
) -> None:
    """When cancel_check returns True, the run is marked cancelled."""
    src_a = _write_source(tmp_path, "step_a", "print('a done')")
    src_b = _write_source(tmp_path, "step_b", "print('b done')")

    steps = (
        StepDef(
            name="step_a",
            kind="python",
            source=str(src_a),
            outputs={"o": "x.a"},
        ),
        StepDef(
            name="step_b",
            kind="python",
            source=str(src_b),
            outputs={"o": "x.b"},
        ),
    )
    pipeline = PipelineDef(name="cancel_test", steps=steps)
    plan = plan_execution(
        step_graph=_build_graph(pipeline),
        run_id=run_id,
    )

    # Cancel after the first step.
    call_count = [0]

    def cancel_check() -> bool:
        call_count[0] += 1
        return call_count[0] > 1  # Cancel on the second check (before step_b).

    record = execute_plan(
        pipeline_def=pipeline,
        plan=plan,
        workspace_root=paths.workspace_root,
        stream_to_console=False,
        paths=paths,
        cancel_check=cancel_check,
    )

    assert record.status == "cancelled"
    assert record.steps.get("step_a") == "success"
    assert "step_b" not in record.steps

    events = read_events(paths, run_id)
    types = [e["type"] for e in events]
    assert "run_finished" in types
    finished_event = [e for e in events if e["type"] == "run_finished"][0]
    assert finished_event["status"] == "cancelled"


def test_execute_plan_crash_protection(
    paths: StoragePaths,
    run_id: str,
    tmp_path: Path,
) -> None:
    """When an unexpected exception occurs, the run is marked failed and logs are preserved."""
    src_a = _write_source(tmp_path, "crash_a", "print('a done')")
    steps = (
        StepDef(
            name="step_a",
            kind="python",
            source=str(src_a),
            outputs={"o": "x.a"},
        ),
        StepDef(
            name="step_b",
            kind="bash",
            command="echo b",
            outputs={"o": "x.b"},
        ),
    )
    pipeline = PipelineDef(name="crash_test", steps=steps)
    plan = plan_execution(
        step_graph=_build_graph(pipeline),
        run_id=run_id,
    )

    # Patch _update_produced_artifacts to raise after the first step.
    # This function is called outside _execute_single_step's internal
    # try/except, so the exception propagates to execute_plan's crash
    # protection handler.
    import orchetto.runtime.engine as engine_mod

    original_update = engine_mod._update_produced_artifacts

    call_count = [0]

    def crashing_update(*args: Any, **kwargs: Any) -> None:
        call_count[0] += 1
        if call_count[0] > 1:
            raise RuntimeError("Simulated crash in artefact tracking")
        original_update(*args, **kwargs)

    patched_mod: Any = engine_mod
    patched_mod._update_produced_artifacts = crashing_update
    try:
        with pytest.raises(RuntimeError, match="Simulated crash"):
            execute_plan(
                pipeline_def=pipeline,
                plan=plan,
                workspace_root=paths.workspace_root,
                stream_to_console=False,
                paths=paths,
            )
    finally:
        patched_mod._update_produced_artifacts = original_update

    # The run record should be persisted as failed.
    from orchetto.storage import load_run_record

    record = load_run_record(paths, run_id)
    assert record.status == "failed"
    assert record.finished_at is not None
    # step_a completed before the crash.
    assert record.steps.get("step_a") == "success"

    # Events should include a run_finished with the error.
    events = read_events(paths, run_id)
    finished = [e for e in events if e["type"] == "run_finished"]
    assert len(finished) == 1
    assert finished[0]["status"] == "failed"
    assert "Simulated crash" in finished[0].get("error", "")
