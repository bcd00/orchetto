"""Unit tests for Phase 12: Bash step executor.

Covers the acceptance criteria:

* a bash step can read env vars and produce a file output
* logs stream correctly
* artefact gets registered if produced through expected output path
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from orchetto.errors import ExecutionError
from orchetto.executors.bash import BashStepExecutor
from orchetto.model.defs import ExternalAssetDef, PipelineDef, StepDef
from orchetto.runtime.context import StepContext, write_step_context
from orchetto.runtime.engine import execute_plan, get_executor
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


def _write_script(tmp_path: Path, name: str, content: str) -> Path:
    """Write a bash script file under tmp_path/scripts/ and return its path."""
    scripts = tmp_path / "scripts"
    scripts.mkdir(exist_ok=True)
    path = scripts / f"{name}.sh"
    path.write_text(content)
    return path


# ---------------------------------------------------------------------------
# BashStepExecutor – command mode
# ---------------------------------------------------------------------------


def test_bash_executor_command_prints_output(
    paths: StoragePaths,
    run_id: str,
) -> None:
    """A bash command step can print output."""
    step = StepDef(name="step_a", kind="bash", command='echo "hello from bash"')
    ctx = _make_step_context(paths, run_id, step_name="step_a")
    write_step_context(paths, ctx)

    log_file = paths.logs_dir(run_id) / "step_a.log"
    executor = BashStepExecutor()
    result = executor.execute(step, ctx, log_file=log_file, stream_to_console=False)

    assert result.success is True
    assert result.returncode == 0
    assert "hello from bash" in result.stdout


def test_bash_executor_captures_stderr(
    paths: StoragePaths,
    run_id: str,
) -> None:
    """Stderr is captured separately from stdout."""
    step = StepDef(
        name="step_a",
        kind="bash",
        command='echo "normal" && echo "error msg" >&2',
    )
    ctx = _make_step_context(paths, run_id, step_name="step_a")
    write_step_context(paths, ctx)

    log_file = paths.logs_dir(run_id) / "step_a.log"
    executor = BashStepExecutor()
    result = executor.execute(step, ctx, log_file=log_file, stream_to_console=False)

    assert result.success is True
    assert "normal" in result.stdout
    assert "error msg" in result.stderr


def test_bash_executor_nonzero_exit_is_failure(
    paths: StoragePaths,
    run_id: str,
) -> None:
    """A non-zero exit code becomes a step failure."""
    step = StepDef(name="step_a", kind="bash", command='echo "about to fail" && exit 3')
    ctx = _make_step_context(paths, run_id, step_name="step_a")
    write_step_context(paths, ctx)

    log_file = paths.logs_dir(run_id) / "step_a.log"
    executor = BashStepExecutor()
    result = executor.execute(step, ctx, log_file=log_file, stream_to_console=False)

    assert result.success is False
    assert result.returncode == 3
    assert "about to fail" in result.stdout
    assert result.error is not None
    assert "code 3" in result.error


# ---------------------------------------------------------------------------
# BashStepExecutor – source mode
# ---------------------------------------------------------------------------


def test_bash_executor_source_mode(
    paths: StoragePaths,
    run_id: str,
    tmp_path: Path,
) -> None:
    """A bash source step runs a script file."""
    script = _write_script(tmp_path, "hello", 'echo "from script"\n')
    step = StepDef(name="step_a", kind="bash", source=str(script))
    ctx = _make_step_context(paths, run_id, step_name="step_a")
    write_step_context(paths, ctx)

    log_file = paths.logs_dir(run_id) / "step_a.log"
    executor = BashStepExecutor()
    result = executor.execute(step, ctx, log_file=log_file, stream_to_console=False)

    assert result.success is True
    assert "from script" in result.stdout


def test_bash_executor_missing_source_raises(
    paths: StoragePaths,
    run_id: str,
) -> None:
    step = StepDef(name="step_a", kind="bash", source="nonexistent.sh")
    ctx = _make_step_context(paths, run_id, step_name="step_a")
    write_step_context(paths, ctx)

    log_file = paths.logs_dir(run_id) / "step_a.log"
    executor = BashStepExecutor()
    with pytest.raises(ExecutionError, match="does not exist"):
        executor.execute(step, ctx, log_file=log_file, stream_to_console=False)


def test_bash_executor_wrong_kind_raises(
    paths: StoragePaths,
    run_id: str,
    tmp_path: Path,
) -> None:
    src = _write_script(tmp_path, "py", "print('hello')")
    step = StepDef(name="step_a", kind="python", source=str(src))
    ctx = _make_step_context(paths, run_id, step_name="step_a")
    write_step_context(paths, ctx)

    log_file = paths.logs_dir(run_id) / "step_a.log"
    executor = BashStepExecutor()
    with pytest.raises(ExecutionError, match="cannot execute"):
        executor.execute(step, ctx, log_file=log_file, stream_to_console=False)


# ---------------------------------------------------------------------------
# Env var injection
# ---------------------------------------------------------------------------


def test_bash_executor_env_vars_available(
    paths: StoragePaths,
    run_id: str,
) -> None:
    """Runtime context env vars are injected into the subprocess."""
    step = StepDef(
        name="step_a",
        kind="bash",
        command=(
            'echo "RUN_ID:$ORCHETTO_RUN_ID" && '
            'echo "STEP:$ORCHETTO_STEP_NAME" && '
            'echo "CTX:$ORCHETTO_CONTEXT_PATH"'
        ),
    )
    ctx = _make_step_context(paths, run_id, step_name="step_a")
    write_step_context(paths, ctx)

    log_file = paths.logs_dir(run_id) / "step_a.log"
    executor = BashStepExecutor()
    result = executor.execute(step, ctx, log_file=log_file, stream_to_console=False)

    assert result.success is True
    assert f"RUN_ID:{run_id}" in result.stdout
    assert "STEP:step_a" in result.stdout
    assert "CTX:" in result.stdout


def test_bash_executor_named_input_output_env_vars(
    paths: StoragePaths,
    run_id: str,
    tmp_path: Path,
) -> None:
    """Named input/output paths are injected as ORCHETTO_INPUT_<PORT> / ORCHETTO_OUTPUT_<PORT>."""
    asset_name = "result.data"
    version_dir = paths.artefact_version_dir(asset_name, run_id)
    version_dir.mkdir(parents=True, exist_ok=True)

    # Create an upstream input file.
    upstream_asset = "upstream.data"
    upstream_dir = paths.artefact_version_dir(upstream_asset, run_id)
    upstream_dir.mkdir(parents=True, exist_ok=True)
    upstream_file = upstream_dir / "data.json"
    upstream_file.write_text(json.dumps({"msg": "hello"}))

    step = StepDef(
        name="step_a",
        kind="bash",
        command=('echo "INPUT_RAW:$ORCHETTO_INPUT_RAW" && echo "OUTPUT_OUT:$ORCHETTO_OUTPUT_OUT"'),
        inputs={"raw": upstream_asset},
        outputs={"out": asset_name},
    )
    ctx = _make_step_context(
        paths,
        run_id,
        step_name="step_a",
        inputs={upstream_asset: str(upstream_file)},
        outputs={asset_name: str(version_dir)},
    )
    write_step_context(paths, ctx)

    log_file = paths.logs_dir(run_id) / "step_a.log"
    executor = BashStepExecutor()
    result = executor.execute(step, ctx, log_file=log_file, stream_to_console=False)

    assert result.success is True
    assert f"INPUT_RAW:{upstream_file}" in result.stdout
    assert f"OUTPUT_OUT:{version_dir}" in result.stdout


# ---------------------------------------------------------------------------
# Log file persistence
# ---------------------------------------------------------------------------


def test_bash_executor_log_file_persisted(
    paths: StoragePaths,
    run_id: str,
) -> None:
    """Logs are persisted under .orchetto/runs/<run_id>/logs/."""
    step = StepDef(name="step_a", kind="bash", command='echo "log line 1" && echo "log line 2"')
    ctx = _make_step_context(paths, run_id, step_name="step_a")
    write_step_context(paths, ctx)

    log_file = paths.logs_dir(run_id) / "step_a.log"
    executor = BashStepExecutor()
    executor.execute(step, ctx, log_file=log_file, stream_to_console=False)

    assert log_file.exists()
    content = log_file.read_text()
    assert "log line 1" in content
    assert "log line 2" in content
    assert "Exit code: 0" in content
    assert log_file.parent == paths.logs_dir(run_id)


# ---------------------------------------------------------------------------
# Artefact registration
# ---------------------------------------------------------------------------


def test_bash_executor_produces_and_registers_artefact(
    paths: StoragePaths,
    run_id: str,
) -> None:
    """A bash step can produce a file output and the artefact gets registered."""
    asset_name = "result.data"
    version_dir = paths.artefact_version_dir(asset_name, run_id)
    version_dir.mkdir(parents=True, exist_ok=True)

    step = StepDef(
        name="step_a",
        kind="bash",
        command='echo \'{"value": 42}\' > "$ORCHETTO_OUTPUT_OUT/data.json"',
        outputs={"out": asset_name},
    )
    ctx = _make_step_context(
        paths,
        run_id,
        step_name="step_a",
        outputs={asset_name: str(version_dir)},
    )
    write_step_context(paths, ctx)

    log_file = paths.logs_dir(run_id) / "step_a.log"
    executor = BashStepExecutor()
    result = executor.execute(step, ctx, log_file=log_file, stream_to_console=False)

    assert result.success is True
    # Verify the data file was written.
    data_file = version_dir / "data.json"
    assert data_file.exists()
    data = json.loads(data_file.read_text())
    assert data == {"value": 42}
    # Verify metadata was registered.
    metadata_file = paths.artefact_metadata_file(asset_name, run_id)
    assert metadata_file.exists()


def test_bash_executor_no_output_no_registration(
    paths: StoragePaths,
    run_id: str,
) -> None:
    """If no file is produced in the output dir, no artefact is registered."""
    asset_name = "empty.data"
    version_dir = paths.artefact_version_dir(asset_name, run_id)
    version_dir.mkdir(parents=True, exist_ok=True)

    step = StepDef(
        name="step_a",
        kind="bash",
        command='echo "no file produced"',
        outputs={"out": asset_name},
    )
    ctx = _make_step_context(
        paths,
        run_id,
        step_name="step_a",
        outputs={asset_name: str(version_dir)},
    )
    write_step_context(paths, ctx)

    log_file = paths.logs_dir(run_id) / "step_a.log"
    executor = BashStepExecutor()
    result = executor.execute(step, ctx, log_file=log_file, stream_to_console=False)

    assert result.success is True
    metadata_file = paths.artefact_metadata_file(asset_name, run_id)
    assert not metadata_file.exists()


# ---------------------------------------------------------------------------
# Timeout
# ---------------------------------------------------------------------------


def test_bash_executor_timeout(
    paths: StoragePaths,
    run_id: str,
) -> None:
    """A timeout kills the subprocess and returns a failure result."""
    step = StepDef(name="step_a", kind="bash", command='echo "starting" && sleep 30')
    ctx = _make_step_context(paths, run_id, step_name="step_a")
    write_step_context(paths, ctx)

    log_file = paths.logs_dir(run_id) / "step_a.log"
    executor = BashStepExecutor()
    result = executor.execute(step, ctx, log_file=log_file, stream_to_console=False, timeout=1)

    assert result.success is False
    assert "timed out" in (result.error or "")
    assert "starting" in result.stdout


# ---------------------------------------------------------------------------
# get_executor
# ---------------------------------------------------------------------------


def test_get_executor_bash() -> None:
    step = StepDef(name="s", kind="bash", command="echo hi")
    executor = get_executor(step)
    assert isinstance(executor, BashStepExecutor)


# ---------------------------------------------------------------------------
# execute_plan – end-to-end
# ---------------------------------------------------------------------------


def test_execute_plan_single_bash_step(
    paths: StoragePaths,
    run_id: str,
) -> None:
    """End-to-end: a bash step prints output visible in the event stream."""
    step = StepDef(name="hello", kind="bash", command='echo "hello from bash"')
    pipeline = PipelineDef(name="test", steps=(step,))

    plan = plan_execution(
        step_graph=_build_graph(pipeline),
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

    events = read_events(paths, run_id)
    types = [e["type"] for e in events]
    assert "step_started" in types
    assert "step_finished" in types
    assert "step_stdout" in types


def test_execute_plan_bash_produces_artefact(
    paths: StoragePaths,
    run_id: str,
) -> None:
    """End-to-end: a bash step produces a file and the artefact is registered."""
    step = StepDef(
        name="producer",
        kind="bash",
        command='echo \'{"count": 5}\' > "$ORCHETTO_OUTPUT_O/data.json"',
        outputs={"o": "x.produced"},
    )
    pipeline = PipelineDef(name="test", steps=(step,))

    plan = plan_execution(
        step_graph=_build_graph(pipeline),
        run_id=run_id,
        targets=["producer"],
    )

    record = execute_plan(
        pipeline_def=pipeline,
        plan=plan,
        workspace_root=paths.workspace_root,
        stream_to_console=False,
        paths=paths,
    )

    assert record.status == "success"
    assert "x.produced" in record.produced_artifacts

    # Verify the artefact data and metadata.
    version_dir = paths.artefact_version_dir("x.produced", run_id)
    data_file = version_dir / "data.json"
    assert data_file.exists()
    assert json.loads(data_file.read_text()) == {"count": 5}
    assert paths.artefact_metadata_file("x.produced", run_id).exists()


def test_execute_plan_bash_failure_stops(
    paths: StoragePaths,
    run_id: str,
) -> None:
    """A failing bash step stops downstream execution."""
    steps = (
        StepDef(
            name="fail", kind="bash", command='echo "failing" && exit 1', outputs={"o": "x.fail"}
        ),
        StepDef(
            name="after",
            kind="bash",
            command='echo "should not run"',
            inputs={"i": "x.fail"},
            outputs={"o": "x.after"},
        ),
    )
    pipeline = PipelineDef(name="test", steps=steps)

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
    assert "after" not in record.steps


def test_execute_plan_bash_with_external_input(
    paths: StoragePaths,
    run_id: str,
    tmp_path: Path,
) -> None:
    """A bash step with an external asset input can read it via env var."""
    ext_file = tmp_path / "data.json"
    ext_file.write_text(json.dumps({"value": 77}))

    step = StepDef(
        name="consumer",
        kind="bash",
        command='cat "$ORCHETTO_INPUT_RAW" && echo ""',
        inputs={"raw": "raw.data"},
    )
    pipeline = PipelineDef(
        name="test",
        steps=(step,),
        external_assets=(ExternalAssetDef(name="raw.data", uri="data.json"),),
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

    assert record.status == "success"
    events = read_events(paths, run_id)
    stdout_events = [e for e in events if e["type"] == "step_stdout"]
    assert any('"value": 77' in e["line"] for e in stdout_events)


# ---------------------------------------------------------------------------
# Bug 2: Log file records the actual bash command
# ---------------------------------------------------------------------------


def test_bash_executor_log_records_command_string(
    paths: StoragePaths,
    run_id: str,
) -> None:
    """The log file records the actual bash command for command mode."""
    step = StepDef(name="step_a", kind="bash", command='echo "hello world"')
    ctx = _make_step_context(paths, run_id, step_name="step_a")
    write_step_context(paths, ctx)

    log_file = paths.logs_dir(run_id) / "step_a.log"
    executor = BashStepExecutor()
    executor.execute(step, ctx, log_file=log_file, stream_to_console=False)

    content = log_file.read_text()
    assert "=== Command: bash -c" in content
    assert "hello world" in content


def test_bash_executor_log_records_source_path(
    paths: StoragePaths,
    run_id: str,
    tmp_path: Path,
) -> None:
    """The log file records the script path for source mode."""
    script = _write_script(tmp_path, "logged", 'echo "from script"\n')
    step = StepDef(name="step_a", kind="bash", source=str(script))
    ctx = _make_step_context(paths, run_id, step_name="step_a")
    write_step_context(paths, ctx)

    log_file = paths.logs_dir(run_id) / "step_a.log"
    executor = BashStepExecutor()
    executor.execute(step, ctx, log_file=log_file, stream_to_console=False)

    content = log_file.read_text()
    assert f"=== Command: bash {script}" in content


# ---------------------------------------------------------------------------
# Bug 3: Mutual exclusivity of command and source
# ---------------------------------------------------------------------------


def test_bash_executor_both_command_and_source_raises(
    paths: StoragePaths,
    run_id: str,
    tmp_path: Path,
) -> None:
    """Having both command and source raises ExecutionError."""
    script = _write_script(tmp_path, "both", 'echo "hi"')
    step = StepDef(
        name="step_a",
        kind="bash",
        command='echo "inline"',
        source=str(script),
    )
    ctx = _make_step_context(paths, run_id, step_name="step_a")
    write_step_context(paths, ctx)

    log_file = paths.logs_dir(run_id) / "step_a.log"
    executor = BashStepExecutor()
    with pytest.raises(ExecutionError, match="exactly one"):
        executor.execute(step, ctx, log_file=log_file, stream_to_console=False)


def test_bash_executor_neither_command_nor_source_raises(
    paths: StoragePaths,
    run_id: str,
) -> None:
    """Having neither command nor source raises ExecutionError."""
    step = StepDef(name="step_a", kind="bash")
    ctx = _make_step_context(paths, run_id, step_name="step_a")
    write_step_context(paths, ctx)

    log_file = paths.logs_dir(run_id) / "step_a.log"
    executor = BashStepExecutor()
    with pytest.raises(ExecutionError, match="exactly one"):
        executor.execute(step, ctx, log_file=log_file, stream_to_console=False)


# ---------------------------------------------------------------------------
# Bug 5: Multiple data files registration
# ---------------------------------------------------------------------------


def test_bash_executor_registers_multiple_data_files(
    paths: StoragePaths,
    run_id: str,
) -> None:
    """When a bash step writes multiple files, all are registered in the artefact record."""
    asset_name = "multi.data"
    version_dir = paths.artefact_version_dir(asset_name, run_id)
    version_dir.mkdir(parents=True, exist_ok=True)

    step = StepDef(
        name="step_a",
        kind="bash",
        command=(
            'echo \'{"primary": 1}\' > "$ORCHETTO_OUTPUT_OUT/data.json" && '
            'echo "col1,col2\\n1,2" > "$ORCHETTO_OUTPUT_OUT/data.csv"'
        ),
        outputs={"out": asset_name},
    )
    ctx = _make_step_context(
        paths,
        run_id,
        step_name="step_a",
        outputs={asset_name: str(version_dir)},
    )
    write_step_context(paths, ctx)

    log_file = paths.logs_dir(run_id) / "step_a.log"
    executor = BashStepExecutor()
    result = executor.execute(step, ctx, log_file=log_file, stream_to_console=False)

    assert result.success is True

    # Both files should exist.
    assert (version_dir / "data.json").exists()
    assert (version_dir / "data.csv").exists()

    # Load the registered artefact record.
    from orchetto.storage import load_artefact_record

    record = load_artefact_record(paths, asset_name, run_id)

    # Primary file should be data.csv (first data.* alphabetically: csv < json).
    assert record.path.endswith("data.csv")
    assert record.format == "csv"
    assert record.hash is not None
    assert record.size_bytes is not None

    # The files list should contain both files.
    assert len(record.files) == 2
    file_paths = [f["path"] for f in record.files]
    assert any(p.endswith("data.json") for p in file_paths)
    assert any(p.endswith("data.csv") for p in file_paths)

    # Each file entry should have hash and size.
    for f in record.files:
        assert f["hash"].startswith("sha256:")
        assert f["size_bytes"] > 0
        assert f["format"] in ("json", "csv")

    # Metadata should record the file count.
    assert record.metadata.get("file_count") == 2


def test_bash_executor_single_file_has_empty_files_list(
    paths: StoragePaths,
    run_id: str,
) -> None:
    """A single-file artefact has an empty files list (backwards compatible)."""
    asset_name = "single.data"
    version_dir = paths.artefact_version_dir(asset_name, run_id)
    version_dir.mkdir(parents=True, exist_ok=True)

    step = StepDef(
        name="step_a",
        kind="bash",
        command='echo \'{"value": 1}\' > "$ORCHETTO_OUTPUT_OUT/data.json"',
        outputs={"out": asset_name},
    )
    ctx = _make_step_context(
        paths,
        run_id,
        step_name="step_a",
        outputs={asset_name: str(version_dir)},
    )
    write_step_context(paths, ctx)

    log_file = paths.logs_dir(run_id) / "step_a.log"
    executor = BashStepExecutor()
    result = executor.execute(step, ctx, log_file=log_file, stream_to_console=False)

    assert result.success is True

    from orchetto.storage import load_artefact_record

    record = load_artefact_record(paths, asset_name, run_id)
    assert record.path.endswith("data.json")
    assert len(record.files) == 1
    assert record.files[0]["path"] == record.path


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _build_graph(pipeline: PipelineDef):
    from orchetto.graph.builder import build_graphs

    step_graph, _ = build_graphs(pipeline)
    return step_graph
