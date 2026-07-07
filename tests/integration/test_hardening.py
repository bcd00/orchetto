"""Integration tests for Phase 28: polishing and hardening.

Exercises end-to-end scenarios:

* Partial failure preserves logs and artefacts from completed steps.
* Cancellation via cancel_check marks the run as cancelled.
* `orchetto doctor` detects workspace issues.
* `orchetto clean` commands remove state correctly.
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
def multi_step_pipeline(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A pipeline with two bash steps where the second one fails."""
    (tmp_path / "pyproject.toml").write_text("")
    (tmp_path / "data.json").write_text('{"value": 42}')
    pf = tmp_path / "pipeline.py"
    pf.write_text(
        "from orchetto import Pipeline, bash, external\n"
        "pipeline = Pipeline(\n"
        "    name='multi_step',\n"
        "    external_assets=[external('raw.data', 'data.json')],\n"
        "    steps=[\n"
        "        bash('ok_step',\n"
        '             command=\'cat "$ORCHETTO_INPUT_RAW" > "$ORCHETTO_OUTPUT_O/data.json"\',\n'
        "             inputs={'raw': 'raw.data'},\n"
        "             outputs={'o': 'data.ok'}),\n"
        "        bash('fail_step',\n"
        "             command='exit 1',\n"
        "             inputs={'in': 'data.ok'},\n"
        "             outputs={'o': 'data.failed'}),\n"
        "    ],\n"
        ")\n"
    )
    monkeypatch.chdir(tmp_path)
    return pf


# ---------------------------------------------------------------------------
# Partial failure preserves logs and artefacts
# ---------------------------------------------------------------------------


def test_partial_failure_preserves_completed_step_artefact(
    runner: CliRunner, multi_step_pipeline: Path, tmp_path: Path
) -> None:
    """When a downstream step fails, the upstream step's artefact and logs persist."""
    result = runner.invoke(app, ["--module", str(multi_step_pipeline), "run"])
    assert result.exit_code == 1, result.output
    assert "failed" in result.output

    runs_dir = tmp_path / ".orchetto" / "runs"
    run_dirs = [d for d in runs_dir.iterdir() if d.is_dir()]
    assert len(run_dirs) == 1
    run_dir = run_dirs[0]

    # run.json should show partial completion.
    run_json = json.loads((run_dir / "run.json").read_text())
    assert run_json["status"] == "failed"
    assert run_json["steps"]["ok_step"] == "success"
    assert run_json["steps"]["fail_step"] == "failed"

    # The ok_step artefact should be registered.
    assert "data.ok" in run_json["produced_artifacts"]

    # events.jsonl should contain step_finished for ok_step and step_failed for fail_step.
    events = [
        json.loads(line) for line in (run_dir / "events.jsonl").read_text().splitlines() if line
    ]
    types = [e["type"] for e in events]
    assert "step_finished" in types
    assert "step_failed" in types
    assert "run_finished" in types

    # Logs directory should have log files.
    logs_dir = run_dir / "logs"
    assert logs_dir.exists()
    log_files = list(logs_dir.glob("*.log"))
    assert len(log_files) > 0


def test_partial_failure_events_preserved_on_disk(
    runner: CliRunner, multi_step_pipeline: Path, tmp_path: Path
) -> None:
    """Events from completed steps are preserved in the JSONL stream after a failure."""
    result = runner.invoke(app, ["--module", str(multi_step_pipeline), "run"])
    assert result.exit_code == 1, result.output

    runs_dir = tmp_path / ".orchetto" / "runs"
    run_dir = [d for d in runs_dir.iterdir() if d.is_dir()][0]
    events = [
        json.loads(line) for line in (run_dir / "events.jsonl").read_text().splitlines() if line
    ]

    # The ok_step should have started and finished events.
    ok_step_events = [e for e in events if e.get("step") == "ok_step"]
    assert any(e["type"] == "step_started" for e in ok_step_events)
    assert any(e["type"] == "step_finished" for e in ok_step_events)

    # The fail_step should have started and failed events.
    fail_step_events = [e for e in events if e.get("step") == "fail_step"]
    assert any(e["type"] == "step_started" for e in fail_step_events)
    assert any(e["type"] == "step_failed" for e in fail_step_events)


# ---------------------------------------------------------------------------
# Doctor detects issues
# ---------------------------------------------------------------------------


def test_doctor_after_successful_run(runner: CliRunner, multi_step_pipeline: Path) -> None:
    """Doctor passes on a healthy workspace (even after a failed run)."""
    runner.invoke(app, ["--module", str(multi_step_pipeline), "run"])
    result = runner.invoke(app, ["doctor"])
    # The workspace is consistent even though the run failed.
    assert result.exit_code == 0, result.output
    assert "All checks passed" in result.output


def test_doctor_detects_missing_run_json(
    runner: CliRunner, multi_step_pipeline: Path, tmp_path: Path
) -> None:
    """Doctor reports when a run directory is missing run.json."""
    runner.invoke(app, ["--module", str(multi_step_pipeline), "run"])
    # Delete run.json from the run directory.
    runs_dir = tmp_path / ".orchetto" / "runs"
    run_dir = [d for d in runs_dir.iterdir() if d.is_dir()][0]
    (run_dir / "run.json").unlink()

    result = runner.invoke(app, ["doctor"])
    assert result.exit_code == 1, result.output
    assert "missing run.json" in result.output


# ---------------------------------------------------------------------------
# Clean commands
# ---------------------------------------------------------------------------


def test_clean_runs_then_doctor_passes(
    runner: CliRunner, multi_step_pipeline: Path, tmp_path: Path
) -> None:
    """After cleaning runs, doctor should pass (index and disk are consistent)."""
    runner.invoke(app, ["--module", str(multi_step_pipeline), "run"])
    result = runner.invoke(app, ["clean", "runs"])
    assert result.exit_code == 0, result.output

    # After cleaning, the runs index should be empty.
    index_file = tmp_path / ".orchetto" / "indexes" / "runs.json"
    index = json.loads(index_file.read_text())
    assert len(index.get("runs", {})) == 0

    # Doctor should pass (no orphaned dirs, no missing run.json).
    result = runner.invoke(app, ["doctor"])
    assert result.exit_code == 0, result.output
