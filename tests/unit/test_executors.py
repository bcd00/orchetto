"""Unit tests for Phase 11: Python step executor and execution engine.

Covers the acceptance criteria:

* a Python step can print output visible in console
* the step can use ``load()``/``save()``
* logs are persisted under ``.orchetto/runs/<run_id>/logs/``
"""

from __future__ import annotations

import json
import textwrap
from pathlib import Path

import pytest

from orchetto.errors import ExecutionError
from orchetto.executors.base import ExecutorResult, StepExecutor
from orchetto.executors.python_step import PythonStepExecutor
from orchetto.executors.sql import SqlStepExecutor
from orchetto.model.defs import ExternalAssetDef, PipelineDef, StepDef
from orchetto.runtime.context import (
    ORCHETTO_CONTEXT_PATH_ENV,
    StepContext,
    write_step_context,
)
from orchetto.runtime.engine import execute_plan, get_executor
from orchetto.runtime.env import (
    ORCHETTO_RUN_ID_ENV,
    ORCHETTO_STEP_NAME_ENV,
    ORCHETTO_WORKSPACE_ROOT_ENV,
    build_step_env,
)
from orchetto.runtime.planner import plan_execution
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

    ctx = create_run(paths, "test_pipeline", targets=["step_a"])
    return ctx.record.run_id


def _write_source(tmp_path: Path, name: str, content: str) -> Path:
    """Write a Python source file under tmp_path/scripts/ and return its path."""
    scripts = tmp_path / "scripts"
    scripts.mkdir(exist_ok=True)
    path = scripts / f"{name}.py"
    path.write_text(textwrap.dedent(content))
    return path


def _make_step_context(
    paths: StoragePaths,
    run_id: str,
    step_name: str = "step_a",
    inputs: dict[str, str] | None = None,
    outputs: dict[str, str] | None = None,
) -> StepContext:
    return StepContext(
        run_id=run_id,
        step_name=step_name,
        params={},
        inputs=inputs or {},
        outputs=outputs or {},
        orchetto_dir=str(paths.pipeline_root),
        workspace_root=str(paths.workspace_root),
    )


# ---------------------------------------------------------------------------
# ExecutorResult dataclass
# ---------------------------------------------------------------------------


def test_executor_result_success() -> None:
    r = ExecutorResult(success=True, returncode=0, stdout="hello\n")
    assert r.success is True
    assert r.returncode == 0
    assert r.stdout == "hello\n"
    assert r.error is None


def test_executor_result_failure() -> None:
    r = ExecutorResult(success=False, returncode=1, error="boom")
    assert r.success is False
    assert r.returncode == 1
    assert r.error == "boom"


# ---------------------------------------------------------------------------
# StepExecutor abstract base
# ---------------------------------------------------------------------------


def test_step_executor_is_abstract() -> None:
    with pytest.raises(TypeError):
        StepExecutor()  # type: ignore[abstract]


# ---------------------------------------------------------------------------
# build_step_env
# ---------------------------------------------------------------------------


def test_build_step_env_sets_orchetto_vars(paths: StoragePaths, run_id: str) -> None:
    ctx = _make_step_context(paths, run_id, step_name="my_step")
    ctx_path = "/tmp/context.json"
    env = build_step_env(ctx, ctx_path, base_env={"PATH": "/usr/bin"})
    assert env[ORCHETTO_CONTEXT_PATH_ENV] == ctx_path
    assert env[ORCHETTO_RUN_ID_ENV] == run_id
    assert env[ORCHETTO_STEP_NAME_ENV] == "my_step"
    assert env[ORCHETTO_WORKSPACE_ROOT_ENV] == str(paths.workspace_root)
    assert env["PATH"] == "/usr/bin"


def test_build_step_env_defaults_to_os_environ(paths: StoragePaths, run_id: str) -> None:
    ctx = _make_step_context(paths, run_id)
    env = build_step_env(ctx, "/tmp/ctx.json")
    assert "PATH" in env or "Path" in env


# ---------------------------------------------------------------------------
# PythonStepExecutor – source mode
# ---------------------------------------------------------------------------


def test_python_executor_prints_output(
    paths: StoragePaths,
    run_id: str,
    tmp_path: Path,
) -> None:
    """A Python step can print output visible in console."""
    src = _write_source(
        tmp_path,
        "print_step",
        """
        print("hello from step")
        print("second line")
        """,
    )
    step = StepDef(name="step_a", kind="python", source=str(src))
    ctx = _make_step_context(paths, run_id, step_name="step_a")
    write_step_context(paths, ctx)

    log_file = paths.logs_dir(run_id) / "step_a.log"
    executor = PythonStepExecutor()
    result = executor.execute(step, ctx, log_file=log_file, stream_to_console=False)

    assert result.success is True
    assert result.returncode == 0
    assert "hello from step" in result.stdout
    assert "second line" in result.stdout
    assert log_file.exists()
    log_content = log_file.read_text()
    assert "hello from step" in log_content


def test_python_executor_captures_stderr(
    paths: StoragePaths,
    run_id: str,
    tmp_path: Path,
) -> None:
    src = _write_source(
        tmp_path,
        "stderr_step",
        """
        import sys
        print("normal output")
        print("warning message", file=sys.stderr)
        """,
    )
    step = StepDef(name="step_a", kind="python", source=str(src))
    ctx = _make_step_context(paths, run_id, step_name="step_a")
    write_step_context(paths, ctx)

    log_file = paths.logs_dir(run_id) / "step_a.log"
    executor = PythonStepExecutor()
    result = executor.execute(step, ctx, log_file=log_file, stream_to_console=False)

    assert result.success is True
    assert "normal output" in result.stdout
    assert "warning message" in result.stderr


def test_python_executor_failure_returns_nonzero(
    paths: StoragePaths,
    run_id: str,
    tmp_path: Path,
) -> None:
    src = _write_source(
        tmp_path,
        "fail_step",
        """
        import sys
        print("about to fail")
        sys.exit(3)
        """,
    )
    step = StepDef(name="step_a", kind="python", source=str(src))
    ctx = _make_step_context(paths, run_id, step_name="step_a")
    write_step_context(paths, ctx)

    log_file = paths.logs_dir(run_id) / "step_a.log"
    executor = PythonStepExecutor()
    result = executor.execute(step, ctx, log_file=log_file, stream_to_console=False)

    assert result.success is False
    assert result.returncode == 3
    assert "about to fail" in result.stdout
    assert result.error is not None
    assert "code 3" in result.error


def test_python_executor_missing_source_raises(
    paths: StoragePaths,
    run_id: str,
) -> None:
    step = StepDef(name="step_a", kind="python", source="nonexistent.py")
    ctx = _make_step_context(paths, run_id, step_name="step_a")
    write_step_context(paths, ctx)

    log_file = paths.logs_dir(run_id) / "step_a.log"
    executor = PythonStepExecutor()
    with pytest.raises(ExecutionError, match="does not exist"):
        executor.execute(step, ctx, log_file=log_file, stream_to_console=False)


def test_python_executor_wrong_kind_raises(
    paths: StoragePaths,
    run_id: str,
    tmp_path: Path,
) -> None:
    src = _write_source(tmp_path, "bash_step", 'echo "hello"')
    step = StepDef(name="step_a", kind="bash", source=str(src))
    ctx = _make_step_context(paths, run_id, step_name="step_a")
    write_step_context(paths, ctx)

    log_file = paths.logs_dir(run_id) / "step_a.log"
    executor = PythonStepExecutor()
    with pytest.raises(ExecutionError, match="cannot execute"):
        executor.execute(step, ctx, log_file=log_file, stream_to_console=False)


def test_python_executor_callable_mode_not_yet_supported(
    paths: StoragePaths,
    run_id: str,
) -> None:
    step = StepDef(name="step_a", kind="python", callable="mymod.myfunc")
    ctx = _make_step_context(paths, run_id, step_name="step_a")
    write_step_context(paths, ctx)

    log_file = paths.logs_dir(run_id) / "step_a.log"
    executor = PythonStepExecutor()
    with pytest.raises(ExecutionError, match="source-mode"):
        executor.execute(step, ctx, log_file=log_file, stream_to_console=False)


def test_python_executor_log_file_persisted(
    paths: StoragePaths,
    run_id: str,
    tmp_path: Path,
) -> None:
    """Logs are persisted under .orchetto/runs/<run_id>/logs/."""
    src = _write_source(
        tmp_path,
        "log_step",
        """
        print("log line 1")
        print("log line 2")
        """,
    )
    step = StepDef(name="step_a", kind="python", source=str(src))
    ctx = _make_step_context(paths, run_id, step_name="step_a")
    write_step_context(paths, ctx)

    log_file = paths.logs_dir(run_id) / "step_a.log"
    executor = PythonStepExecutor()
    executor.execute(step, ctx, log_file=log_file, stream_to_console=False)

    assert log_file.exists()
    content = log_file.read_text()
    assert "log line 1" in content
    assert "log line 2" in content
    assert "Exit code: 0" in content
    # Verify the log is under the correct directory.
    assert log_file.parent == paths.logs_dir(run_id)


def test_python_executor_can_use_save(
    paths: StoragePaths,
    run_id: str,
    tmp_path: Path,
) -> None:
    """The step can use save() to write an artefact."""
    # Allocate output directory for the asset.
    asset_name = "result.data"
    version_dir = paths.artefact_version_dir(asset_name, run_id)
    version_dir.mkdir(parents=True, exist_ok=True)

    src = _write_source(
        tmp_path,
        "save_step",
        f"""
        from orchetto.runtime_api import save
        save("{asset_name}", {{"value": 42}})
        print("saved artefact")
        """,
    )
    step = StepDef(
        name="step_a",
        kind="python",
        source=str(src),
        outputs={"o": asset_name},
    )
    ctx = _make_step_context(
        paths,
        run_id,
        step_name="step_a",
        outputs={asset_name: str(version_dir)},
    )
    write_step_context(paths, ctx)

    log_file = paths.logs_dir(run_id) / "step_a.log"
    executor = PythonStepExecutor()
    result = executor.execute(step, ctx, log_file=log_file, stream_to_console=False)

    assert result.success is True
    assert "saved artefact" in result.stdout
    # Verify the artefact was written.
    data_file = version_dir / "data.json"
    assert data_file.exists()
    data = json.loads(data_file.read_text())
    assert data == {"value": 42}
    # Verify metadata was registered.
    metadata_file = paths.artefact_metadata_file(asset_name, run_id)
    assert metadata_file.exists()


def test_python_executor_can_use_load(
    paths: StoragePaths,
    run_id: str,
    tmp_path: Path,
) -> None:
    """The step can use load() to read an upstream artefact."""
    # First, write an upstream artefact.
    upstream_asset = "upstream.data"
    upstream_dir = paths.artefact_version_dir(upstream_asset, run_id)
    upstream_dir.mkdir(parents=True, exist_ok=True)
    upstream_file = upstream_dir / "data.json"
    upstream_file.write_text(json.dumps({"message": "hello upstream"}) + "\n")

    # Register the upstream artefact so get_latest_artefact can find it.
    from orchetto.model.artefact import ArtefactRecord
    from orchetto.storage import register_artefact

    register_artefact(
        paths,
        ArtefactRecord(
            asset_name=upstream_asset,
            run_id=run_id,
            producer_step="upstream_step",
            path=str(upstream_file),
            format="json",
            created_at="2026-07-05T00:00:00.000000+00:00",
        ),
    )

    src = _write_source(
        tmp_path,
        "load_step",
        f"""
        from orchetto.runtime_api import load
        data = load("{upstream_asset}")
        print("loaded:", data["message"])
        """,
    )
    step = StepDef(
        name="step_a",
        kind="python",
        source=str(src),
        inputs={"i": upstream_asset},
    )
    ctx = _make_step_context(
        paths,
        run_id,
        step_name="step_a",
        inputs={upstream_asset: str(upstream_file)},
    )
    write_step_context(paths, ctx)

    log_file = paths.logs_dir(run_id) / "step_a.log"
    executor = PythonStepExecutor()
    result = executor.execute(step, ctx, log_file=log_file, stream_to_console=False)

    assert result.success is True
    assert "loaded: hello upstream" in result.stdout


def test_python_executor_env_vars_available(
    paths: StoragePaths,
    run_id: str,
    tmp_path: Path,
) -> None:
    """Runtime context env vars are injected into the subprocess."""
    src = _write_source(
        tmp_path,
        "env_step",
        """
        import os
        print("RUN_ID:", os.environ["ORCHETTO_RUN_ID"])
        print("STEP:", os.environ["ORCHETTO_STEP_NAME"])
        print("CTX:", os.environ["ORCHETTO_CONTEXT_PATH"])
        """,
    )
    step = StepDef(name="step_a", kind="python", source=str(src))
    ctx = _make_step_context(paths, run_id, step_name="step_a")
    write_step_context(paths, ctx)

    log_file = paths.logs_dir(run_id) / "step_a.log"
    executor = PythonStepExecutor()
    result = executor.execute(step, ctx, log_file=log_file, stream_to_console=False)

    assert result.success is True
    assert f"RUN_ID: {run_id}" in result.stdout
    assert "STEP: step_a" in result.stdout
    assert "CTX:" in result.stdout


def test_python_executor_timeout(
    paths: StoragePaths,
    run_id: str,
    tmp_path: Path,
) -> None:
    """A timeout kills the subprocess and returns a failure result."""
    src = _write_source(
        tmp_path,
        "slow_step",
        """
        import time
        print("starting", flush=True)
        time.sleep(30)
        print("should not reach here")
        """,
    )
    step = StepDef(name="step_a", kind="python", source=str(src))
    ctx = _make_step_context(paths, run_id, step_name="step_a")
    write_step_context(paths, ctx)

    log_file = paths.logs_dir(run_id) / "step_a.log"
    executor = PythonStepExecutor()
    result = executor.execute(step, ctx, log_file=log_file, stream_to_console=False, timeout=1)

    assert result.success is False
    assert "timed out" in (result.error or "")
    assert "starting" in result.stdout
    assert "should not reach here" not in result.stdout


# ---------------------------------------------------------------------------
# get_executor
# ---------------------------------------------------------------------------


def test_get_executor_python() -> None:
    step = StepDef(name="s", kind="python", source="s.py")
    executor = get_executor(step)
    assert isinstance(executor, PythonStepExecutor)


def test_get_executor_sql() -> None:
    step = StepDef(name="s", kind="sql", source="s.sql", connection="sqlite:")
    executor = get_executor(step)
    assert isinstance(executor, SqlStepExecutor)


def test_get_executor_unknown_kind_raises() -> None:
    step = StepDef(name="s", kind="cobol", source="s.cbl")
    with pytest.raises(ExecutionError, match="No executor"):
        get_executor(step)


# ---------------------------------------------------------------------------
# execute_plan – end-to-end
# ---------------------------------------------------------------------------


def test_execute_plan_single_python_step(
    paths: StoragePaths,
    run_id: str,
    tmp_path: Path,
) -> None:
    """End-to-end: a Python step prints output visible in console."""
    src = _write_source(
        tmp_path,
        "hello",
        """
        print("hello world")
        """,
    )
    step = StepDef(name="hello", kind="python", source=str(src))
    pipeline = PipelineDef(name="test", steps=(step,))

    plan = plan_execution(
        step_graph=__build_graph(pipeline),
        run_id=run_id,
        targets=["hello"],
    )

    record = execute_plan(
        pipeline_def=pipeline,
        plan=plan,
        workspace_root=paths.workspace_root,
        stream_to_console=False,
        paths=paths,
    )

    assert record.status == "success"
    assert record.steps.get("hello") == "success"

    # Check events were emitted.
    events = read_events(paths, run_id)
    types = [e["type"] for e in events]
    assert "step_started" in types
    assert "step_finished" in types
    assert "step_stdout" in types

    # Check log file exists (engine appends a short hash to the name).
    log_files = list(paths.logs_dir(run_id).glob("hello_*.log"))
    assert len(log_files) == 1
    assert "hello world" in log_files[0].read_text()


def test_execute_plan_step_failure_stops(
    paths: StoragePaths,
    run_id: str,
    tmp_path: Path,
) -> None:
    """A failing step stops downstream execution."""
    fail_src = _write_source(
        tmp_path,
        "fail",
        """
        import sys
        print("failing now")
        sys.exit(1)
        """,
    )
    ok_src = _write_source(
        tmp_path,
        "after",
        """
        print("should not run")
        """,
    )
    steps = (
        StepDef(name="fail", kind="python", source=str(fail_src), outputs={"o": "x.fail"}),
        StepDef(
            name="after",
            kind="python",
            source=str(ok_src),
            inputs={"i": "x.fail"},
            outputs={"o": "x.after"},
        ),
    )
    pipeline = PipelineDef(name="test", steps=steps)

    plan = plan_execution(
        step_graph=__build_graph(pipeline),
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
    # "after" should not have been executed — engine stops on first failure.
    assert "after" not in record.steps

    events = read_events(paths, run_id)
    types = [e["type"] for e in events]
    assert "step_failed" in types


def test_execute_plan_with_save_and_load(
    paths: StoragePaths,
    run_id: str,
    tmp_path: Path,
) -> None:
    """A pipeline where one step saves and another loads."""
    producer_src = _write_source(
        tmp_path,
        "producer",
        """
        from orchetto.runtime_api import save
        save("x.produced", {"count": 10})
        print("produced")
        """,
    )
    consumer_src = _write_source(
        tmp_path,
        "consumer",
        """
        from orchetto.runtime_api import load
        data = load("x.produced")
        print("consumed:", data["count"])
        """,
    )
    steps = (
        StepDef(
            name="producer",
            kind="python",
            source=str(producer_src),
            outputs={"o": "x.produced"},
        ),
        StepDef(
            name="consumer",
            kind="python",
            source=str(consumer_src),
            inputs={"i": "x.produced"},
        ),
    )
    pipeline = PipelineDef(name="test", steps=steps)

    plan = plan_execution(
        step_graph=__build_graph(pipeline),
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

    assert record.status == "success"
    assert record.steps.get("producer") == "success"
    assert record.steps.get("consumer") == "success"

    # Verify produced_artifacts is populated.
    assert "x.produced" in record.produced_artifacts

    events = read_events(paths, run_id)
    # Should have step_started, step_stdout, step_finished for both steps.
    types = [e["type"] for e in events]
    assert types.count("step_started") == 2
    assert types.count("step_finished") == 2

    # Verify the consumer saw the producer's output.
    stdout_events = [e for e in events if e["type"] == "step_stdout"]
    consumer_lines = [e["line"] for e in stdout_events if e.get("step") == "consumer"]
    assert any("consumed: 10" in line for line in consumer_lines)


def test_execute_plan_with_external_input(
    paths: StoragePaths,
    run_id: str,
    tmp_path: Path,
) -> None:
    """A step with an external asset input can read it."""
    # Create the external file.
    ext_file = tmp_path / "data.json"
    ext_file.write_text(json.dumps({"value": 99}))

    consumer_src = _write_source(
        tmp_path,
        "ext_consumer",
        """
        import json
        from orchetto.runtime_api import input_path
        p = input_path("raw.data")
        with open(p) as f:
            data = json.load(f)
        print("ext value:", data["value"])
        """,
    )
    steps = (
        StepDef(
            name="consumer",
            kind="python",
            source=str(consumer_src),
            inputs={"raw": "raw.data"},
        ),
    )
    pipeline = PipelineDef(
        name="test",
        steps=steps,
        external_assets=(ExternalAssetDef(name="raw.data", uri="data.json"),),
    )

    plan = plan_execution(
        step_graph=__build_graph(pipeline),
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

    assert record.status == "success"
    events = read_events(paths, run_id)
    stdout_events = [e for e in events if e["type"] == "step_stdout"]
    assert any("ext value: 99" in e["line"] for e in stdout_events)


def test_execute_plan_skips_non_pending_steps(
    paths: StoragePaths,
    run_id: str,
    tmp_path: Path,
) -> None:
    """Steps with non-pending status are skipped."""
    src = _write_source(tmp_path, "skip", 'print("should not run")')
    step = StepDef(name="skip", kind="python", source=str(src))
    pipeline = PipelineDef(name="test", steps=(step,))

    # Build a plan with a cached status.
    from orchetto.runtime.planner import STATUS_CACHED, ExecutionPlan, PlannedStep

    plan = ExecutionPlan(
        run_id=run_id,
        mode="build",
        targets=["skip"],
        steps=[PlannedStep(step_name="skip", reason="cached", status=STATUS_CACHED)],
    )

    record = execute_plan(
        pipeline_def=pipeline,
        plan=plan,
        workspace_root=paths.workspace_root,
        stream_to_console=False,
        paths=paths,
    )

    assert record.status == "success"
    assert record.steps.get("skip") == "cached"
    # No step_started event should be emitted.
    events = read_events(paths, run_id)
    assert not any(e["type"] == "step_started" for e in events)
    # A step_cached event should be emitted.
    assert any(e["type"] == "step_cached" for e in events)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def __build_graph(pipeline: PipelineDef):
    from orchetto.graph.builder import build_graphs

    step_graph, _ = build_graphs(pipeline)
    return step_graph
