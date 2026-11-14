"""Unit tests for the Phase 7 CLI non-execution commands.

Covers:

* ``orchetto --module path graph --steps``
* ``orchetto --module path graph --assets``
* ``orchetto --module path validate``
* ``orchetto runs``
* ``orchetto inspect run <run_id>``
* non-zero exit on failures
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

import orchetto
from orchetto.cli import app

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def runner() -> CliRunner:
    return CliRunner()


@pytest.fixture
def pipeline_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Write a small pipeline definition file and chdir into *tmp_path*."""
    (tmp_path / "pyproject.toml").write_text("")
    pf = tmp_path / "pipeline_def.py"
    pf.write_text(
        "from orchetto import Pipeline, external, python_step, bash\n"
        "pipeline = Pipeline(\n"
        "    name='test_pipeline',\n"
        "    external_assets=[external('raw.data', 'data/raw.parquet')],\n"
        "    steps=[\n"
        "        python_step('clean', source='clean.py',\n"
        "                    inputs={'raw': 'raw.data'},\n"
        "                    outputs={'out': 'data.cleaned'}),\n"
        "        bash('publish', command='cp x y',\n"
        "             inputs={'in': 'data.cleaned'},\n"
        "             outputs={'out': 'data.published'}),\n"
        "    ],\n"
        ")\n"
    )
    monkeypatch.chdir(tmp_path)
    return pf


# ---------------------------------------------------------------------------
# graph --steps
# ---------------------------------------------------------------------------


def test_graph_steps(runner: CliRunner, pipeline_file: Path) -> None:
    result = runner.invoke(app, ["--module", str(pipeline_file), "graph", "--steps"])
    assert result.exit_code == 0, result.output
    assert "Step graph" in result.output
    assert "test_pipeline" in result.output
    assert "clean" in result.output
    assert "publish" in result.output
    assert "Topological order" in result.output
    # publish depends on clean
    assert "publish <- clean" in result.output


def test_graph_steps_shows_no_deps(runner: CliRunner, pipeline_file: Path) -> None:
    result = runner.invoke(app, ["--module", str(pipeline_file), "graph", "--steps"])
    assert result.exit_code == 0, result.output
    assert "clean <- (none)" in result.output


# ---------------------------------------------------------------------------
# graph --assets
# ---------------------------------------------------------------------------


def test_graph_assets(runner: CliRunner, pipeline_file: Path) -> None:
    result = runner.invoke(app, ["--module", str(pipeline_file), "graph", "--assets"])
    assert result.exit_code == 0, result.output
    assert "Asset graph" in result.output
    assert "[external] raw.data" in result.output
    assert "[produced] data.cleaned" in result.output
    assert "[produced] data.published" in result.output
    assert "produced by: clean" in result.output
    assert "consumed by: publish" in result.output


# ---------------------------------------------------------------------------
# graph requires --steps or --assets
# ---------------------------------------------------------------------------


def test_graph_without_flags_errors(runner: CliRunner, pipeline_file: Path) -> None:
    result = runner.invoke(app, ["--module", str(pipeline_file), "graph"])
    assert result.exit_code == 2
    assert "--steps" in result.output or "--assets" in result.output


# ---------------------------------------------------------------------------
# graph --dot
# ---------------------------------------------------------------------------


def test_graph_steps_dot(runner: CliRunner, pipeline_file: Path) -> None:
    result = runner.invoke(app, ["--module", str(pipeline_file), "graph", "--steps", "--dot"])
    assert result.exit_code == 0, result.output
    assert "digraph" in result.output
    assert "rankdir=LR" in result.output
    assert "shape=box" in result.output
    assert "clean" in result.output
    assert "publish" in result.output


def test_graph_assets_dot(runner: CliRunner, pipeline_file: Path) -> None:
    result = runner.invoke(app, ["--module", str(pipeline_file), "graph", "--assets", "--dot"])
    assert result.exit_code == 0, result.output
    assert "digraph" in result.output
    assert "rankdir=LR" in result.output
    assert "shape=ellipse" in result.output
    assert "raw.data" in result.output
    assert "data.cleaned" in result.output
    assert "data.published" in result.output
    assert "fillcolor=lightgrey" in result.output


def test_graph_dot_both(runner: CliRunner, pipeline_file: Path) -> None:
    result = runner.invoke(
        app, ["--module", str(pipeline_file), "graph", "--steps", "--assets", "--dot"]
    )
    assert result.exit_code == 0, result.output
    # Two digraphs should be present.
    assert result.output.count("digraph") == 2


# ---------------------------------------------------------------------------
# graph requires --module
# ---------------------------------------------------------------------------


def test_graph_without_module_errors(
    runner: CliRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "pyproject.toml").write_text("")
    monkeypatch.chdir(tmp_path)
    result = runner.invoke(app, ["graph", "--steps"])
    assert result.exit_code == 2
    assert "--module" in result.output


# ---------------------------------------------------------------------------
# graph with bad module exits non-zero
# ---------------------------------------------------------------------------


def test_graph_bad_module(
    runner: CliRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "pyproject.toml").write_text("")
    monkeypatch.chdir(tmp_path)
    result = runner.invoke(app, ["--module", str(tmp_path / "nope.py"), "graph", "--steps"])
    assert result.exit_code == 1
    assert "Error" in result.output


# ---------------------------------------------------------------------------
# validate
# ---------------------------------------------------------------------------


def test_validate_success(runner: CliRunner, pipeline_file: Path) -> None:
    result = runner.invoke(app, ["--module", str(pipeline_file), "validate"])
    assert result.exit_code == 0, result.output
    assert "Validation passed" in result.output
    assert "test_pipeline" in result.output
    assert "steps:" in result.output
    assert "order:" in result.output


def test_validate_without_module_errors(
    runner: CliRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "pyproject.toml").write_text("")
    monkeypatch.chdir(tmp_path)
    result = runner.invoke(app, ["validate"])
    assert result.exit_code == 2
    assert "--module" in result.output


def test_validate_bad_pipeline(
    runner: CliRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A pipeline with an unresolvable input should fail validation."""
    (tmp_path / "pyproject.toml").write_text("")
    pf = tmp_path / "bad_pipeline.py"
    pf.write_text(
        "from orchetto import Pipeline, python_step\n"
        "pipeline = Pipeline('bad', steps=[\n"
        "    python_step('s', source='s.py', inputs={'x': 'missing.asset'},\n"
        "                outputs={'o': 'data.out'}),\n"
        "])\n"
    )
    monkeypatch.chdir(tmp_path)
    result = runner.invoke(app, ["--module", str(pf), "validate"])
    assert result.exit_code == 1
    assert "Validation failed" in result.output


# ---------------------------------------------------------------------------
# inspect run
# ---------------------------------------------------------------------------


def test_inspect_run(runner: CliRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "pyproject.toml").write_text("")
    monkeypatch.chdir(tmp_path)

    # Create a run record directly via the runtime API.
    from orchetto.runtime import create_run
    from orchetto.storage import setup_storage

    paths = setup_storage()
    run_ctx = create_run(paths, "test_pipeline", targets=["my_target"])
    run_id = run_ctx.record.run_id

    result = runner.invoke(app, ["inspect", "run", run_id])
    assert result.exit_code == 0, result.output
    assert run_id in result.output
    assert "my_target" in result.output
    assert "pipeline:" in result.output
    assert "status:" in result.output


def test_inspect_run_not_found(
    runner: CliRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "pyproject.toml").write_text("")
    monkeypatch.chdir(tmp_path)
    result = runner.invoke(app, ["inspect", "run", "nonexistent_run"])
    assert result.exit_code == 1
    assert "Error" in result.output


# ---------------------------------------------------------------------------
# Phase 18: run command (execution)
# ---------------------------------------------------------------------------


@pytest.fixture
def exec_pipeline_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Write a pipeline with an external asset and a bash step that can run."""
    (tmp_path / "pyproject.toml").write_text("")
    # Create the external asset file.
    (tmp_path / "data.json").write_text('{"value": 42}')
    pf = tmp_path / "exec_pipeline.py"
    pf.write_text(
        "from orchetto import Pipeline, bash, external\n"
        "pipeline = Pipeline(\n"
        "    name='exec_pipeline',\n"
        "    external_assets=[external('raw.data', 'data.json')],\n"
        "    steps=[\n"
        "        bash('copy',\n"
        '             command=\'cat "$ORCHETTO_INPUT_RAW" > "$ORCHETTO_OUTPUT_O/data.json"\',\n'
        "             inputs={'raw': 'raw.data'},\n"
        "             outputs={'o': 'data.copied'}),\n"
        "    ],\n"
        ")\n"
    )
    monkeypatch.chdir(tmp_path)
    return pf


def test_run_executes_pipeline(runner: CliRunner, exec_pipeline_file: Path) -> None:
    """A successful run prints the run id, step counts, and artefact locations."""
    result = runner.invoke(app, ["--module", str(exec_pipeline_file), "run", "copy"])
    assert result.exit_code == 0, result.output
    assert "Run:" in result.output
    assert "status:" in result.output
    assert "success" in result.output
    assert "1 run" in result.output
    assert "data.copied" in result.output


def test_run_all_steps(runner: CliRunner, exec_pipeline_file: Path) -> None:
    """Running without a target executes all steps."""
    result = runner.invoke(app, ["--module", str(exec_pipeline_file), "run"])
    assert result.exit_code == 0, result.output
    assert "Run:" in result.output
    assert "success" in result.output


def test_run_per_command_module(runner: CliRunner, exec_pipeline_file: Path) -> None:
    """--module can be passed per-command to run."""
    result = runner.invoke(app, ["run", "copy", "--module", str(exec_pipeline_file)])
    assert result.exit_code == 0, result.output
    assert "Run:" in result.output
    assert "success" in result.output


def test_run_without_module_errors(
    runner: CliRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Running without --module exits with code 2."""
    (tmp_path / "pyproject.toml").write_text("")
    monkeypatch.chdir(tmp_path)
    result = runner.invoke(app, ["run", "some_target"])
    assert result.exit_code == 2
    assert "--module" in result.output


def test_run_failed_step_non_zero_exit(
    runner: CliRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failing step produces a non-zero exit code."""
    (tmp_path / "pyproject.toml").write_text("")
    pf = tmp_path / "fail_pipeline.py"
    pf.write_text(
        "from orchetto import Pipeline, bash\n"
        "pipeline = Pipeline(\n"
        "    name='fail_pipeline',\n"
        "    steps=[\n"
        "        bash('boom', command='exit 1', outputs={'o': 'x.failed'}),\n"
        "    ],\n"
        ")\n"
    )
    monkeypatch.chdir(tmp_path)
    result = runner.invoke(app, ["--module", str(pf), "run", "boom"])
    assert result.exit_code == 1, result.output
    assert "failed" in result.output


def test_run_persists_run_state(
    runner: CliRunner, exec_pipeline_file: Path, tmp_path: Path
) -> None:
    """After a run, run.json and events.jsonl persist on disk."""
    result = runner.invoke(app, ["--module", str(exec_pipeline_file), "run", "copy"])
    assert result.exit_code == 0, result.output

    # Find the run directory.
    runs_dir = tmp_path / ".orchetto" / "runs"
    run_dirs = [d for d in runs_dir.iterdir() if d.is_dir()]
    assert len(run_dirs) == 1
    run_dir = run_dirs[0]

    # run.json should exist and contain the correct status.
    run_json = json.loads((run_dir / "run.json").read_text())
    assert run_json["status"] == "success"
    assert run_json["pipeline_name"] == "exec_pipeline"

    # events.jsonl should exist and contain step events.
    events_file = run_dir / "events.jsonl"
    assert events_file.exists()
    events = [json.loads(line) for line in events_file.read_text().splitlines() if line]
    event_types = [e["type"] for e in events]
    assert "step_started" in event_types
    assert "step_finished" in event_types


def test_run_exclusively_mode(runner: CliRunner, exec_pipeline_file: Path) -> None:
    """--exclusively sets the run mode to 'exclusive' and prints it."""
    result = runner.invoke(
        app, ["--module", str(exec_pipeline_file), "run", "copy", "--exclusively"]
    )
    assert result.exit_code == 0, result.output
    assert "mode:" in result.output
    assert "exclusive" in result.output


def test_run_invalid_param_exits_nonzero(runner: CliRunner, exec_pipeline_file: Path) -> None:
    """An invalid --param value (missing '=') exits with code 2."""
    result = runner.invoke(
        app, ["--module", str(exec_pipeline_file), "run", "copy", "--param", "no_equals"]
    )
    assert result.exit_code == 2
    assert "--param" in result.output or "key=value" in result.output


def test_run_bad_module_exits_nonzero(
    runner: CliRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A non-existent module file exits with code 1."""
    (tmp_path / "pyproject.toml").write_text("")
    monkeypatch.chdir(tmp_path)
    result = runner.invoke(app, ["--module", str(tmp_path / "nope.py"), "run", "target"])
    assert result.exit_code == 1
    assert "Error" in result.output


# ---------------------------------------------------------------------------
# Phase 20: detached mode, status, logs
# ---------------------------------------------------------------------------


def test_run_detach_starts_background_run(
    runner: CliRunner, exec_pipeline_file: Path, tmp_path: Path
) -> None:
    """--detach spawns a child, writes a PID file, and returns immediately."""
    result = runner.invoke(app, ["--module", str(exec_pipeline_file), "run", "copy", "--detach"])
    assert result.exit_code == 0, result.output
    assert "Detached run started:" in result.output

    # Extract the run_id from the output.
    run_id = result.output.strip().split("Detached run started:")[1].strip().split()[0]

    # PID file should exist (at least briefly — the child may finish fast).
    pid_file = tmp_path / ".orchetto" / "pids" / f"{run_id}.pid"
    # The child process should have been spawned.  Wait for it to finish.
    import time as _time

    deadline = _time.time() + 10
    while _time.time() < deadline:
        # Wait for run.json to show a terminal status.
        run_json = tmp_path / ".orchetto" / "runs" / run_id / "run.json"
        if run_json.exists():
            data = json.loads(run_json.read_text())
            if data.get("status") in ("success", "failed"):
                break
        _time.sleep(0.2)

    # Verify the run completed successfully.
    run_json = tmp_path / ".orchetto" / "runs" / run_id / "run.json"
    assert run_json.exists()
    data = json.loads(run_json.read_text())
    assert data["status"] == "success"

    # PID file should be cleaned up after the child finishes.
    assert not pid_file.exists()

    # detached.log should exist.
    detached_log = tmp_path / ".orchetto" / "runs" / run_id / "detached.log"
    assert detached_log.exists()


def test_run_detach_no_warning(runner: CliRunner, exec_pipeline_file: Path) -> None:
    """--detach no longer prints the 'not yet implemented' warning."""
    result = runner.invoke(app, ["--module", str(exec_pipeline_file), "run", "copy", "--detach"])
    assert result.exit_code == 0, result.output
    assert "not yet implemented" not in result.output


def test_status_command_shows_run_info(
    runner: CliRunner, exec_pipeline_file: Path, tmp_path: Path
) -> None:
    """`orchetto status <run_id>` prints the run's status."""
    # First, run a pipeline to create a run record.
    result = runner.invoke(app, ["--module", str(exec_pipeline_file), "run", "copy"])
    assert result.exit_code == 0, result.output

    # Find the run_id.
    runs_dir = tmp_path / ".orchetto" / "runs"
    run_dirs = [d for d in runs_dir.iterdir() if d.is_dir()]
    assert len(run_dirs) == 1
    run_id = run_dirs[0].name

    # Check status.
    result = runner.invoke(app, ["status", run_id])
    assert result.exit_code == 0, result.output
    assert run_id in result.output
    assert "status:" in result.output
    assert "success" in result.output
    assert "pipeline:" in result.output


def test_status_command_not_found(
    runner: CliRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`orchetto status` with an unknown run_id exits non-zero."""
    (tmp_path / "pyproject.toml").write_text("")
    monkeypatch.chdir(tmp_path)
    result = runner.invoke(app, ["status", "nonexistent_run"])
    assert result.exit_code == 1
    assert "Error" in result.output


def test_status_shows_running_state(
    runner: CliRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`orchetto status` reflects a running state from a manually created record."""
    (tmp_path / "pyproject.toml").write_text("")
    monkeypatch.chdir(tmp_path)

    from orchetto.model.run import RUN_RUNNING
    from orchetto.storage import save_run_record, setup_storage

    paths = setup_storage()
    from orchetto.runtime import create_run

    run_ctx = create_run(paths, "test_pipeline", targets=["my_target"])
    record = run_ctx.record
    record.status = RUN_RUNNING
    record.started_at = "2026-07-05T13-00-00.000000+00:00"
    save_run_record(paths, record)

    result = runner.invoke(app, ["status", record.run_id])
    assert result.exit_code == 0, result.output
    assert "running" in result.output
    assert "my_target" in result.output


def test_logs_command_replays_events(
    runner: CliRunner, exec_pipeline_file: Path, tmp_path: Path
) -> None:
    """`orchetto logs <run_id>` replays the event stream."""
    result = runner.invoke(app, ["--module", str(exec_pipeline_file), "run", "copy"])
    assert result.exit_code == 0, result.output

    runs_dir = tmp_path / ".orchetto" / "runs"
    run_dirs = [d for d in runs_dir.iterdir() if d.is_dir()]
    assert len(run_dirs) == 1
    run_id = run_dirs[0].name

    result = runner.invoke(app, ["logs", run_id])
    assert result.exit_code == 0, result.output
    # The replayed events should include step lifecycle events.
    assert "Started" in result.output or "started" in result.output.lower()
    assert "Finished" in result.output or "finished" in result.output.lower()


def test_logs_command_not_found(
    runner: CliRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`orchetto logs` with an unknown run_id exits non-zero."""
    (tmp_path / "pyproject.toml").write_text("")
    monkeypatch.chdir(tmp_path)
    result = runner.invoke(app, ["logs", "nonexistent_run"])
    assert result.exit_code == 1
    assert "No logs found" in result.output


def test_runs_index_updated_after_foreground_run(
    runner: CliRunner, exec_pipeline_file: Path, tmp_path: Path
) -> None:
    """After a foreground run, the runs index reflects the final status."""
    result = runner.invoke(app, ["--module", str(exec_pipeline_file), "run", "copy"])
    assert result.exit_code == 0, result.output

    index_file = tmp_path / ".orchetto" / "indexes" / "runs.json"
    assert index_file.exists()
    index = json.loads(index_file.read_text())
    runs = index.get("runs", {})
    assert len(runs) == 1
    entry = list(runs.values())[0]
    assert entry["status"] == "success"


def test_internal_run_id_child_mode(
    runner: CliRunner, exec_pipeline_file: Path, tmp_path: Path
) -> None:
    """--internal-run-id executes as a child without creating a new run record."""
    # First, create a run record manually.
    from orchetto.runtime import create_run
    from orchetto.storage import setup_storage

    paths = setup_storage()
    run_ctx = create_run(paths, "exec_pipeline", targets=["copy"])
    run_id = run_ctx.record.run_id

    # Now invoke the CLI in child mode with --internal-run-id.
    result = runner.invoke(
        app,
        [
            "run",
            "copy",
            "--module",
            str(exec_pipeline_file),
            "--internal-run-id",
            run_id,
        ],
    )
    assert result.exit_code == 0, result.output
    assert "success" in result.output

    # The run record should be updated (not duplicated).
    run_json = json.loads((tmp_path / ".orchetto" / "runs" / run_id / "run.json").read_text())
    assert run_json["status"] == "success"

    # PID file should not exist (child cleans up).
    pid_file = tmp_path / ".orchetto" / "pids" / f"{run_id}.pid"
    assert not pid_file.exists()


# ---------------------------------------------------------------------------
# Phase 21: inspect commands (enhanced)
# ---------------------------------------------------------------------------


def test_inspect_run_shows_artefact_details(
    runner: CliRunner, exec_pipeline_file: Path, tmp_path: Path
) -> None:
    """`inspect run` after execution shows artefact path, format, and producer step."""
    result = runner.invoke(app, ["--module", str(exec_pipeline_file), "run", "copy"])
    assert result.exit_code == 0, result.output

    runs_dir = tmp_path / ".orchetto" / "runs"
    run_id = [d for d in runs_dir.iterdir() if d.is_dir()][0].name

    result = runner.invoke(app, ["inspect", "run", run_id])
    assert result.exit_code == 0, result.output
    assert run_id in result.output
    assert "artefacts:" in result.output
    assert "data.copied" in result.output
    assert "path:" in result.output
    assert "step:" in result.output
    assert "copy" in result.output


def test_inspect_run_shows_step_outcome_summary(
    runner: CliRunner, exec_pipeline_file: Path, tmp_path: Path
) -> None:
    """`inspect run` shows a step outcome summary with counts."""
    result = runner.invoke(app, ["--module", str(exec_pipeline_file), "run", "copy"])
    assert result.exit_code == 0, result.output

    runs_dir = tmp_path / ".orchetto" / "runs"
    run_id = [d for d in runs_dir.iterdir() if d.is_dir()][0].name

    result = runner.invoke(app, ["inspect", "run", run_id])
    assert result.exit_code == 0, result.output
    assert "step outcomes:" in result.output
    assert "1 success" in result.output


def test_inspect_run_shows_validations(
    runner: CliRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`inspect run` shows validation results when present."""
    (tmp_path / "pyproject.toml").write_text("")
    monkeypatch.chdir(tmp_path)

    from orchetto.model.validation import PASS, ValidationResult
    from orchetto.runtime import create_run
    from orchetto.storage import setup_storage
    from orchetto.validation.core import ValidationBatch, persist_validation_results

    paths = setup_storage()
    run_ctx = create_run(paths, "test_pipeline", targets=["my_target"])
    run_id = run_ctx.record.run_id

    batch = ValidationBatch(
        target_name="data.out",
        target_path="/tmp/data.out",
        source="my_step",
        results=[ValidationResult(status=PASS, validator_name="non_empty", summary="ok")],
    )
    persist_validation_results(paths, run_id, batch)

    result = runner.invoke(app, ["inspect", "run", run_id])
    assert result.exit_code == 0, result.output
    assert "validations:" in result.output
    assert "non_empty" in result.output


def test_inspect_asset_shows_versions_and_producer(
    runner: CliRunner, exec_pipeline_file: Path, tmp_path: Path
) -> None:
    """`inspect asset` shows producer step, version count, and version table."""
    result = runner.invoke(app, ["--module", str(exec_pipeline_file), "run", "copy"])
    assert result.exit_code == 0, result.output

    result = runner.invoke(app, ["inspect", "asset", "data.copied"])
    assert result.exit_code == 0, result.output
    assert "Asset: data.copied" in result.output
    assert "produced by:" in result.output
    assert "copy" in result.output
    assert "versions:" in result.output
    assert "1" in result.output
    assert "FORMAT" in result.output
    assert "Validation history:" in result.output


def test_inspect_asset_not_found(
    runner: CliRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`inspect asset` with an unknown asset exits non-zero."""
    (tmp_path / "pyproject.toml").write_text("")
    monkeypatch.chdir(tmp_path)
    result = runner.invoke(app, ["inspect", "asset", "nonexistent.asset"])
    assert result.exit_code == 1
    assert "No versions found" in result.output


def test_inspect_asset_validation_history(
    runner: CliRunner, exec_pipeline_file: Path, tmp_path: Path
) -> None:
    """`inspect asset` shows validation history for versions that have results."""
    # Run the pipeline to produce an artefact.
    result = runner.invoke(app, ["--module", str(exec_pipeline_file), "run", "copy"])
    assert result.exit_code == 0, result.output

    runs_dir = tmp_path / ".orchetto" / "runs"
    run_id = [d for d in runs_dir.iterdir() if d.is_dir()][0].name

    # Manually persist a validation result for the produced asset.
    from orchetto.model.validation import PASS, ValidationResult
    from orchetto.storage import setup_storage
    from orchetto.validation.core import ValidationBatch, persist_validation_results

    paths = setup_storage()
    batch = ValidationBatch(
        target_name="data.copied",
        target_path="/tmp/data.copied",
        source="copy",
        results=[ValidationResult(status=PASS, validator_name="non_empty", summary="ok")],
    )
    persist_validation_results(paths, run_id, batch)

    result = runner.invoke(app, ["inspect", "asset", "data.copied"])
    assert result.exit_code == 0, result.output
    assert "Validation history:" in result.output
    assert "non_empty" in result.output
    assert "[PASS]" in result.output


def test_runs_shows_pipeline_column(
    runner: CliRunner, exec_pipeline_file: Path, tmp_path: Path
) -> None:
    """`orchetto runs` includes a pipeline name column."""
    result = runner.invoke(app, ["--module", str(exec_pipeline_file), "run", "copy"])
    assert result.exit_code == 0, result.output

    result = runner.invoke(app, ["runs"])
    assert result.exit_code == 0, result.output
    assert "PIPELINE" in result.output
    assert "exec_pipeline" in result.output
    assert "success" in result.output


def test_runs_empty_message(
    runner: CliRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`orchetto runs` with no runs prints a friendly message."""
    (tmp_path / "pyproject.toml").write_text("")
    monkeypatch.chdir(tmp_path)
    result = runner.invoke(app, ["runs"])
    assert result.exit_code == 0, result.output
    assert "No runs recorded." in result.output


# ---------------------------------------------------------------------------
# Phase 28: clean cache, clean runs, doctor
# ---------------------------------------------------------------------------


def test_clean_cache_empty(
    runner: CliRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`orchetto clean cache` on an empty cache reports nothing to clean."""
    (tmp_path / "pyproject.toml").write_text("")
    monkeypatch.chdir(tmp_path)
    # Set up storage so .orchetto/cache exists.
    from orchetto.storage import setup_storage

    setup_storage()
    result = runner.invoke(app, ["clean", "cache"])
    assert result.exit_code == 0, result.output
    assert "Nothing to clean" in result.output


def test_clean_cache_with_records(
    runner: CliRunner, exec_pipeline_file: Path, tmp_path: Path
) -> None:
    """`orchetto clean cache` removes cache records after a run."""
    # Run a pipeline to generate cache records.
    result = runner.invoke(app, ["--module", str(exec_pipeline_file), "run", "copy"])
    assert result.exit_code == 0, result.output

    # Verify cache files exist.
    cache_dir = tmp_path / ".orchetto" / "cache"
    assert cache_dir.exists()
    assert len(list(cache_dir.glob("*.json"))) > 0

    # Clean cache.
    result = runner.invoke(app, ["clean", "cache"])
    assert result.exit_code == 0, result.output
    assert "Cache cleared" in result.output
    # Cache dir should be empty now.
    assert len(list(cache_dir.glob("*.json"))) == 0


def test_clean_cache_dry_run(runner: CliRunner, exec_pipeline_file: Path, tmp_path: Path) -> None:
    """`orchetto clean cache --dry-run` shows records but doesn't delete."""
    result = runner.invoke(app, ["--module", str(exec_pipeline_file), "run", "copy"])
    assert result.exit_code == 0, result.output

    cache_dir = tmp_path / ".orchetto" / "cache"
    files_before = list(cache_dir.glob("*.json"))
    assert len(files_before) > 0

    result = runner.invoke(app, ["clean", "cache", "--dry-run"])
    assert result.exit_code == 0, result.output
    assert "dry-run" in result.output
    # Files should still exist.
    assert len(list(cache_dir.glob("*.json"))) == len(files_before)


def test_clean_runs_removes_old_runs(
    runner: CliRunner, exec_pipeline_file: Path, tmp_path: Path
) -> None:
    """`orchetto clean runs` removes run directories."""
    # Create two runs.
    for _ in range(2):
        result = runner.invoke(app, ["--module", str(exec_pipeline_file), "run", "copy"])
        assert result.exit_code == 0, result.output

    runs_dir = tmp_path / ".orchetto" / "runs"
    run_dirs = [d for d in runs_dir.iterdir() if d.is_dir()]
    assert len(run_dirs) == 2

    # Clean all runs.
    result = runner.invoke(app, ["clean", "runs"])
    assert result.exit_code == 0, result.output
    assert "Removed" in result.output
    remaining = [d for d in runs_dir.iterdir() if d.is_dir()]
    assert len(remaining) == 0


def test_clean_runs_keep_recent(
    runner: CliRunner, exec_pipeline_file: Path, tmp_path: Path
) -> None:
    """`orchetto clean runs --keep 1` preserves the most recent run."""
    for _ in range(3):
        result = runner.invoke(app, ["--module", str(exec_pipeline_file), "run", "copy"])
        assert result.exit_code == 0, result.output

    runs_dir = tmp_path / ".orchetto" / "runs"
    assert len([d for d in runs_dir.iterdir() if d.is_dir()]) == 3

    result = runner.invoke(app, ["clean", "runs", "--keep", "1"])
    assert result.exit_code == 0, result.output
    remaining = [d for d in runs_dir.iterdir() if d.is_dir()]
    assert len(remaining) == 1


def test_clean_runs_dry_run(runner: CliRunner, exec_pipeline_file: Path, tmp_path: Path) -> None:
    """`orchetto clean runs --dry-run` shows runs but doesn't delete."""
    result = runner.invoke(app, ["--module", str(exec_pipeline_file), "run", "copy"])
    assert result.exit_code == 0, result.output

    runs_dir = tmp_path / ".orchetto" / "runs"
    run_dirs_before = [d for d in runs_dir.iterdir() if d.is_dir()]
    assert len(run_dirs_before) == 1

    result = runner.invoke(app, ["clean", "runs", "--dry-run"])
    assert result.exit_code == 0, result.output
    assert "dry-run" in result.output
    # Run dir should still exist.
    assert len([d for d in runs_dir.iterdir() if d.is_dir()]) == 1


def test_clean_runs_no_runs(
    runner: CliRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`orchetto clean runs` with no runs reports nothing to clean."""
    (tmp_path / "pyproject.toml").write_text("")
    monkeypatch.chdir(tmp_path)
    from orchetto.storage import setup_storage

    setup_storage()
    result = runner.invoke(app, ["clean", "runs"])
    assert result.exit_code == 0, result.output
    assert "Nothing to clean" in result.output


def test_doctor_healthy_workspace(
    runner: CliRunner, exec_pipeline_file: Path, tmp_path: Path
) -> None:
    """`orchetto doctor` passes on a healthy workspace after a run."""
    result = runner.invoke(app, ["--module", str(exec_pipeline_file), "run", "copy"])
    assert result.exit_code == 0, result.output

    result = runner.invoke(app, ["doctor"])
    assert result.exit_code == 0, result.output
    assert "checks passed" in result.output
    assert "All checks passed" in result.output


def test_doctor_empty_workspace(
    runner: CliRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`orchetto doctor` on a fresh workspace passes (directories created by setup)."""
    (tmp_path / "pyproject.toml").write_text("")
    monkeypatch.chdir(tmp_path)
    result = runner.invoke(app, ["doctor"])
    assert result.exit_code == 0, result.output
    assert "checks passed" in result.output


def test_doctor_finds_orphaned_run_dir(
    runner: CliRunner, exec_pipeline_file: Path, tmp_path: Path
) -> None:
    """`orchetto doctor` detects orphaned run directories not in the index."""
    # Run a pipeline.
    result = runner.invoke(app, ["--module", str(exec_pipeline_file), "run", "copy"])
    assert result.exit_code == 0, result.output

    # Create an orphaned run directory.
    runs_dir = tmp_path / ".orchetto" / "runs"
    orphan = runs_dir / "orphan-run-20260101"
    orphan.mkdir(parents=True, exist_ok=True)

    result = runner.invoke(app, ["doctor"])
    assert result.exit_code == 1, result.output
    assert "Orphaned run directory" in result.output
    assert "orphan-run-20260101" in result.output


def test_doctor_finds_stale_pid(
    runner: CliRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`orchetto doctor` detects stale PID files."""
    (tmp_path / "pyproject.toml").write_text("")
    monkeypatch.chdir(tmp_path)
    from orchetto.storage import setup_storage

    paths = setup_storage()
    # Write a PID file pointing to a non-existent process.
    pid_file = paths.pids_dir / "fake-run-20260101.pid"
    pid_file.write_text("999999")

    result = runner.invoke(app, ["doctor"])
    assert result.exit_code == 1, result.output
    assert "Stale PID file" in result.output
    assert "fake-run-20260101.pid" in result.output


# ---------------------------------------------------------------------------
# Run parameter validation and coercion
# ---------------------------------------------------------------------------


@pytest.fixture
def param_pipeline(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A pipeline with a real Python step that asserts a typed int param."""
    (tmp_path / "pyproject.toml").write_text("")
    (tmp_path / "data.json").write_text('{"value": 42}')
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    (scripts / "check.py").write_text(
        "import sys\n"
        "from orchetto.runtime_api import ctx, save\n"
        "n = ctx.params['n']\n"
        "if not isinstance(n, int) or isinstance(n, bool):\n"
        "    print(f'BAD-TYPE {n!r}', file=sys.stderr)\n"
        "    sys.exit(3)\n"
        "save('params.checked', {'n': n})\n"
    )
    pf = tmp_path / "param_pipeline.py"
    pf.write_text(
        "from orchetto import Pipeline, external, param, python_step\n"
        "pipeline = Pipeline(\n"
        "    name='param_pipeline',\n"
        "    external_assets=[external('raw.data', 'data.json')],\n"
        "    steps=[\n"
        "        python_step('check',\n"
        "                    source='scripts/check.py',\n"
        "                    inputs={'raw': 'raw.data'},\n"
        "                    outputs={'out': 'params.checked'},\n"
        "                    params={'n': param.int(default=1)}),\n"
        "    ],\n"
        ")\n"
    )
    monkeypatch.chdir(tmp_path)
    return pf


def test_run_param_override_reaches_script_typed(runner: CliRunner, param_pipeline: Path) -> None:
    """Overrides reach the step script coerced to the declared ParamDef type.

    Regression for ``--param min_orders=5`` crashing with ``int >= str``:
    the CLI passes raw strings, the engine must coerce to ``param.int()``.
    """
    result = runner.invoke(app, ["--module", str(param_pipeline), "run", "check", "--param", "n=2"])
    assert result.exit_code == 0, result.output
    assert "BAD-TYPE" not in result.output
    assert "success" in result.output


def test_run_param_mistype_rejected_before_run(runner: CliRunner, param_pipeline: Path) -> None:
    """A value that cannot be coerced exits with code 2 before a run starts."""
    result = runner.invoke(
        app, ["--module", str(param_pipeline), "run", "check", "--param", "n=abc"]
    )
    assert result.exit_code == 2, result.output
    assert "expects int" in result.output

    # The pipeline also coerces fine when the value is valid for the type.
    ok = runner.invoke(app, ["--module", str(param_pipeline), "run", "check", "--param", "n=10"])
    assert ok.exit_code == 0, ok.output


def test_run_unknown_param_rejected(runner: CliRunner, exec_pipeline_file: Path) -> None:
    """An unknown --param key exits with code 2 instead of silently no-oping."""
    result = runner.invoke(
        app, ["--module", str(exec_pipeline_file), "run", "copy", "--param", "bogus=1"]
    )
    assert result.exit_code == 2, result.output
    assert "Unknown parameter 'bogus'" in result.output


# ---------------------------------------------------------------------------
# Error-message polish
# ---------------------------------------------------------------------------


def test_failed_run_has_no_bare_error_line(
    runner: CliRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failed run does not print a bare ``Error: `` with an empty message."""
    (tmp_path / "pyproject.toml").write_text("")
    pf = tmp_path / "fail_pipeline.py"
    pf.write_text(
        "from orchetto import Pipeline, bash\n"
        "pipeline = Pipeline(\n"
        "    name='fail_pipeline',\n"
        "    steps=[\n"
        "        bash('boom', command='exit 1', outputs={'o': 'x.failed'}),\n"
        "    ],\n"
        ")\n"
    )
    monkeypatch.chdir(tmp_path)
    result = runner.invoke(app, ["--module", str(pf), "run", "boom"])
    assert result.exit_code == 1, result.output
    # The generic exception handler must not swallow the deliberate
    # typer.Exit and print ``Error: `` with nothing after it.
    assert "Error: \n" not in result.output, result.output


def test_invalid_module_has_no_duplicate_error_lines(
    runner: CliRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A module-load failure inside a child run reports the error once."""
    (tmp_path / "pyproject.toml").write_text("")
    monkeypatch.chdir(tmp_path)
    result = runner.invoke(app, ["--module", str(tmp_path / "nope.py"), "run", "target"])
    assert result.exit_code == 1
    assert "Error: " in result.output
    # One meaningful message, no empty follow-up line.
    assert "Error: \n" not in result.output, result.output


# ---------------------------------------------------------------------------
# Detached child process wiring
# ---------------------------------------------------------------------------


def test_detached_child_gets_absolute_module_path(
    runner: CliRunner, exec_pipeline_file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """--detach passes an absolute module path to the spawned child.

    Regression: the child runs with ``cwd=workspace_root``, so a relative
    module path resolved against the wrong directory and every run crashed
    before starting.
    """
    import subprocess

    captured: dict[str, list[str]] = {}

    class _FakeProc:
        """Minimal Popen stand-in usable by the spawn and by `git rev-parse`."""

        pid = 999999
        args = ["fake"]

        def __enter__(self) -> _FakeProc:
            return self

        def __exit__(self, *args: object) -> None:
            return None

        def communicate(self, input: object = None, timeout: object = None) -> tuple[str, str]:
            return ("", "")

        def poll(self) -> int:
            return 1

        def wait(self, timeout: object = None) -> int:
            return 1

        def kill(self) -> None:
            return None

    def _fake_popen(cmd: list[str], **kwargs: object) -> _FakeProc:
        captured["cmd"] = list(cmd)
        return _FakeProc()

    monkeypatch.setattr(subprocess, "Popen", _fake_popen)

    # Pass the module path exactly as the playground README does: relative.
    result = runner.invoke(app, ["--module", "exec_pipeline.py", "run", "copy", "--detach"])
    assert result.exit_code == 0, result.output

    cmd = captured["cmd"]
    module_arg = cmd[cmd.index("--module") + 1]
    assert Path(module_arg).is_absolute(), cmd
    assert Path(module_arg).exists(), cmd
    # The child must also receive the target and internal run id.
    assert "copy" in cmd
    assert "--internal-run-id" in cmd


def test_logs_surfaces_detached_log_for_crashed_child(
    runner: CliRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`orchetto logs` shows detached.log when a child died before any step.

    Regression: a detached run that crashed during startup left `orchetto
    logs` with nothing but a bare status, the real cause buried on disk.
    """
    (tmp_path / "pyproject.toml").write_text("")
    monkeypatch.chdir(tmp_path)

    from orchetto.cli import _mark_child_failed
    from orchetto.runtime import create_run
    from orchetto.storage import setup_storage

    paths = setup_storage()
    run_ctx = create_run(paths, "detached_demo", targets=[])
    run_id = run_ctx.record.run_id
    (paths.run_dir(run_id) / "detached.log").write_text(
        "Error: Pipeline module not found: 'pipeline.py'.\nError:\n"
    )
    _mark_child_failed(paths, run_id, "Pipeline module not found: 'pipeline.py'.")

    result = runner.invoke(app, ["logs", run_id])
    assert result.exit_code == 0, result.output
    assert "Detached child output" in result.output
    assert "Pipeline module not found" in result.output


def test_logs_does_not_surface_detached_log_for_ran_steps(
    runner: CliRunner, exec_pipeline_file: Path, tmp_path: Path
) -> None:
    """When the run has step events, detached.log is not duplicated."""
    result = runner.invoke(app, ["--module", str(exec_pipeline_file), "run", "copy"])
    assert result.exit_code == 0, result.output

    runs_dir = tmp_path / ".orchetto" / "runs"
    run_dir = [d for d in runs_dir.iterdir() if d.is_dir()][0]
    (run_dir / "detached.log").write_text("should not be shown\n")

    run_id = run_dir.name
    logs = runner.invoke(app, ["logs", run_id])
    assert logs.exit_code == 0, logs.output
    assert "Detached child output" not in logs.output
    assert "should not be shown" not in logs.output


# ---------------------------------------------------------------------------
# Package / version checks (moved from tests/test_placeholder.py)
# ---------------------------------------------------------------------------


def test_package_importable() -> None:
    import orchetto

    assert orchetto.__version__


def test_version_command(runner: CliRunner) -> None:
    """`orchetto version` prints the installed version."""
    result = runner.invoke(app, ["version"])
    assert result.exit_code == 0
    assert orchetto.__version__ in result.output
