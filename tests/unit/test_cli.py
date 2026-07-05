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

    # Create a run first.
    create_result = runner.invoke(app, ["run", "my_target"])
    assert create_result.exit_code == 0, create_result.output

    # Extract run id from the runs index.
    index = json.loads(
        (tmp_path / ".orchetto" / "indexes" / "runs.json").read_text(encoding="utf-8")
    )
    run_ids = list(index["runs"].keys())
    assert len(run_ids) == 1
    run_id = run_ids[0]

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
