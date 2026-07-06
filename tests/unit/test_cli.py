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
