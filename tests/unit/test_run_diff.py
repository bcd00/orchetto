"""Unit tests for Phase 25: run diffing."""

from __future__ import annotations

from pathlib import Path

import pytest
from typer.testing import CliRunner

from orchetto.cli import app
from orchetto.inspect.diff import (
    diff_runs,
    render_run_diff,
)
from orchetto.model.artefact import ArtefactRecord
from orchetto.model.run import RUN_SUCCESS, RunRecord
from orchetto.model.validation import FAIL, PASS, ValidationResult
from orchetto.storage import register_artefact, setup_storage
from orchetto.validation.core import ValidationBatch, persist_validation_results

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def runner() -> CliRunner:
    return CliRunner()


def _make_run_record(run_id: str, pipeline: str = "test") -> RunRecord:
    """Create a minimal RunRecord for testing."""
    return RunRecord(
        run_id=run_id,
        pipeline_name=pipeline,
        status=RUN_SUCCESS,
    )


def _make_artefact(
    asset_name: str,
    run_id: str,
    producer_step: str = "step_a",
    hash_val: str = "hash_abc",
    size: int = 100,
    fmt: str = "parquet",
) -> ArtefactRecord:
    return ArtefactRecord(
        asset_name=asset_name,
        run_id=run_id,
        producer_step=producer_step,
        path=f".orchetto/artefacts/{asset_name}/versions/{run_id}/data.{fmt}",
        format=fmt,
        hash=hash_val,
        size_bytes=size,
        created_at="2026-07-07T12-00-00.000000+00:00",
    )


@pytest.fixture
def workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Set up a workspace with .orchetto storage initialised."""
    (tmp_path / "pyproject.toml").write_text("")
    monkeypatch.chdir(tmp_path)
    setup_storage()
    return tmp_path


@pytest.fixture
def exec_pipeline_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Write a pipeline with an external asset and a bash step that can run."""
    (tmp_path / "pyproject.toml").write_text("")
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


# ---------------------------------------------------------------------------
# diff_runs unit tests
# ---------------------------------------------------------------------------


def test_diff_runs_identical_runs(workspace: Path) -> None:
    """Two runs with identical steps and assets show no changes."""
    paths = setup_storage()

    record_a = _make_run_record("run_a")
    record_b = _make_run_record("run_b")

    record_a.steps = {"step1": "success", "step2": "success"}
    record_b.steps = {"step1": "success", "step2": "success"}

    record_a.produced_artifacts = ["data.out"]
    record_b.produced_artifacts = ["data.out"]

    register_artefact(paths, _make_artefact("data.out", "run_a", hash_val="h1"))
    register_artefact(paths, _make_artefact("data.out", "run_b", hash_val="h1"))

    diff = diff_runs(paths, "run_a", "run_b", record_a, record_b)

    assert all(not s.changed for s in diff.step_diffs)
    assert all(a.category == "unchanged" for a in diff.asset_diffs)
    assert diff.validation_diffs == []


def test_diff_runs_changed_step(workspace: Path) -> None:
    """A step with different outcomes is flagged as changed."""
    paths = setup_storage()

    record_a = _make_run_record("run_a")
    record_b = _make_run_record("run_b")

    record_a.steps = {"step1": "success"}
    record_b.steps = {"step1": "failed"}

    diff = diff_runs(paths, "run_a", "run_b", record_a, record_b)

    changed = [s for s in diff.step_diffs if s.changed]
    assert len(changed) == 1
    assert changed[0].step_name == "step1"
    assert changed[0].status_a == "success"
    assert changed[0].status_b == "failed"


def test_diff_runs_added_step(workspace: Path) -> None:
    """A step present only in run B shows as changed (absent -> status)."""
    paths = setup_storage()

    record_a = _make_run_record("run_a")
    record_b = _make_run_record("run_b")

    record_a.steps = {"step1": "success"}
    record_b.steps = {"step1": "success", "step2": "success"}

    diff = diff_runs(paths, "run_a", "run_b", record_a, record_b)

    changed = [s for s in diff.step_diffs if s.changed]
    assert len(changed) == 1
    assert changed[0].step_name == "step2"
    assert changed[0].status_a is None
    assert changed[0].status_b == "success"


def test_diff_runs_added_asset(workspace: Path) -> None:
    """An asset present only in run B is categorised as 'added'."""
    paths = setup_storage()

    record_a = _make_run_record("run_a")
    record_b = _make_run_record("run_b")

    record_a.produced_artifacts = []
    record_b.produced_artifacts = ["data.new"]

    register_artefact(paths, _make_artefact("data.new", "run_b", hash_val="h_new"))

    diff = diff_runs(paths, "run_a", "run_b", record_a, record_b)

    added = [a for a in diff.asset_diffs if a.category == "added"]
    assert len(added) == 1
    assert added[0].asset_name == "data.new"
    assert added[0].hash_a is None
    assert added[0].hash_b == "h_new"


def test_diff_runs_removed_asset(workspace: Path) -> None:
    """An asset present only in run A is categorised as 'removed'."""
    paths = setup_storage()

    record_a = _make_run_record("run_a")
    record_b = _make_run_record("run_b")

    record_a.produced_artifacts = ["data.old"]
    record_b.produced_artifacts = []

    register_artefact(paths, _make_artefact("data.old", "run_a", hash_val="h_old"))

    diff = diff_runs(paths, "run_a", "run_b", record_a, record_b)

    removed = [a for a in diff.asset_diffs if a.category == "removed"]
    assert len(removed) == 1
    assert removed[0].asset_name == "data.old"
    assert removed[0].hash_a == "h_old"
    assert removed[0].hash_b is None


def test_diff_runs_changed_asset(workspace: Path) -> None:
    """An asset with different hashes is categorised as 'changed'."""
    paths = setup_storage()

    record_a = _make_run_record("run_a")
    record_b = _make_run_record("run_b")

    record_a.produced_artifacts = ["data.out"]
    record_b.produced_artifacts = ["data.out"]

    register_artefact(paths, _make_artefact("data.out", "run_a", hash_val="hash_v1", size=100))
    register_artefact(paths, _make_artefact("data.out", "run_b", hash_val="hash_v2", size=200))

    diff = diff_runs(paths, "run_a", "run_b", record_a, record_b)

    changed = [a for a in diff.asset_diffs if a.category == "changed"]
    assert len(changed) == 1
    assert changed[0].asset_name == "data.out"
    assert changed[0].hash_a == "hash_v1"
    assert changed[0].hash_b == "hash_v2"
    assert changed[0].size_a == 100
    assert changed[0].size_b == 200


def test_diff_runs_unchanged_asset(workspace: Path) -> None:
    """An asset with the same hash in both runs is 'unchanged'."""
    paths = setup_storage()

    record_a = _make_run_record("run_a")
    record_b = _make_run_record("run_b")

    record_a.produced_artifacts = ["data.out"]
    record_b.produced_artifacts = ["data.out"]

    register_artefact(paths, _make_artefact("data.out", "run_a", hash_val="same_hash"))
    register_artefact(paths, _make_artefact("data.out", "run_b", hash_val="same_hash"))

    diff = diff_runs(paths, "run_a", "run_b", record_a, record_b)

    unchanged = [a for a in diff.asset_diffs if a.category == "unchanged"]
    assert len(unchanged) == 1
    assert unchanged[0].asset_name == "data.out"
    assert unchanged[0].hash_a == unchanged[0].hash_b == "same_hash"


def test_diff_runs_validation_changed(workspace: Path) -> None:
    """Validation results that differ between runs are flagged."""
    paths = setup_storage()

    record_a = _make_run_record("run_a")
    record_b = _make_run_record("run_b")

    batch_a = ValidationBatch(
        target_name="data.out",
        target_path="/tmp/data.out",
        source="step_a",
        results=[ValidationResult(status=PASS, validator_name="non_empty", summary="ok")],
    )
    batch_b = ValidationBatch(
        target_name="data.out",
        target_path="/tmp/data.out",
        source="step_a",
        results=[ValidationResult(status=FAIL, validator_name="non_empty", summary="empty")],
    )
    persist_validation_results(paths, "run_a", batch_a)
    persist_validation_results(paths, "run_b", batch_b)

    diff = diff_runs(paths, "run_a", "run_b", record_a, record_b)

    assert len(diff.validation_diffs) == 1
    val = diff.validation_diffs[0]
    assert val.target_name == "data.out"
    assert val.source == "step_a"
    assert val.passed_a is True
    assert val.passed_b is False


def test_diff_runs_validation_absent_in_one_run(workspace: Path) -> None:
    """Validation present only in run B shows as changed."""
    paths = setup_storage()

    record_a = _make_run_record("run_a")
    record_b = _make_run_record("run_b")

    batch_b = ValidationBatch(
        target_name="data.out",
        target_path="/tmp/data.out",
        source="step_a",
        results=[ValidationResult(status=PASS, validator_name="non_empty", summary="ok")],
    )
    persist_validation_results(paths, "run_b", batch_b)

    diff = diff_runs(paths, "run_a", "run_b", record_a, record_b)

    assert len(diff.validation_diffs) == 1
    val = diff.validation_diffs[0]
    assert val.passed_a is None
    assert val.passed_b is True


def test_diff_runs_validation_duplicate_target_different_sources(workspace: Path) -> None:
    """Batches with the same target but different sources are all preserved."""
    paths = setup_storage()

    record_a = _make_run_record("run_a")
    record_b = _make_run_record("run_b")

    # Run A: target validated by two different sources.
    batch_a1 = ValidationBatch(
        target_name="data.out",
        target_path="/tmp/data.out",
        source="step_a",
        results=[ValidationResult(status=PASS, validator_name="non_empty", summary="ok")],
    )
    batch_a2 = ValidationBatch(
        target_name="data.out",
        target_path="/tmp/data.out",
        source="step_b",
        results=[ValidationResult(status=FAIL, validator_name="non_empty", summary="empty")],
    )
    # Run B: only step_a validates.
    batch_b1 = ValidationBatch(
        target_name="data.out",
        target_path="/tmp/data.out",
        source="step_a",
        results=[ValidationResult(status=PASS, validator_name="non_empty", summary="ok")],
    )
    persist_validation_results(paths, "run_a", batch_a1)
    persist_validation_results(paths, "run_a", batch_a2)
    persist_validation_results(paths, "run_b", batch_b1)

    diff = diff_runs(paths, "run_a", "run_b", record_a, record_b)

    # Two entries: (data.out, step_a) and (data.out, step_b).
    assert len(diff.validation_diffs) == 2
    by_source = {v.source: v for v in diff.validation_diffs}
    assert "step_a" in by_source
    assert "step_b" in by_source
    # step_a: both pass -> unchanged.
    assert by_source["step_a"].passed_a is True
    assert by_source["step_a"].passed_b is True
    # step_b: run A fails, run B absent.
    assert by_source["step_b"].passed_a is False
    assert by_source["step_b"].passed_b is None


# ---------------------------------------------------------------------------
# render_run_diff tests
# ---------------------------------------------------------------------------


def test_render_run_diff_shows_summary_categories(workspace: Path) -> None:
    """The rendered output includes added/removed/changed/unchanged labels."""
    paths = setup_storage()

    record_a = _make_run_record("run_a")
    record_b = _make_run_record("run_b")

    record_a.produced_artifacts = ["data.kept", "data.removed"]
    record_b.produced_artifacts = ["data.kept", "data.added"]

    register_artefact(paths, _make_artefact("data.kept", "run_a", hash_val="same"))
    register_artefact(paths, _make_artefact("data.kept", "run_b", hash_val="same"))
    register_artefact(paths, _make_artefact("data.removed", "run_a", hash_val="h_rem"))
    register_artefact(paths, _make_artefact("data.added", "run_b", hash_val="h_add"))

    diff = diff_runs(paths, "run_a", "run_b", record_a, record_b)
    output = render_run_diff(diff)

    assert "Diff: run_a vs run_b" in output
    assert "Assets:" in output
    assert "1 added" in output
    assert "1 removed" in output
    assert "1 unchanged" in output
    assert "Added assets:" in output
    assert "Removed assets:" in output
    assert "Unchanged assets:" in output
    assert "data.added" in output
    assert "data.removed" in output
    assert "data.kept" in output


def test_render_run_diff_shows_changed_asset_hash(workspace: Path) -> None:
    """Changed assets show the hash transition."""
    paths = setup_storage()

    record_a = _make_run_record("run_a")
    record_b = _make_run_record("run_b")

    record_a.produced_artifacts = ["data.out"]
    record_b.produced_artifacts = ["data.out"]

    register_artefact(paths, _make_artefact("data.out", "run_a", hash_val="old_hash"))
    register_artefact(paths, _make_artefact("data.out", "run_b", hash_val="new_hash"))

    diff = diff_runs(paths, "run_a", "run_b", record_a, record_b)
    output = render_run_diff(diff)

    assert "Changed assets:" in output
    assert "old_hash" in output
    assert "new_hash" in output
    assert "1 changed" in output


def test_render_run_diff_shows_changed_steps(workspace: Path) -> None:
    """Changed step outcomes are rendered with the transition."""
    paths = setup_storage()

    record_a = _make_run_record("run_a")
    record_b = _make_run_record("run_b")

    record_a.steps = {"step1": "success", "step2": "success"}
    record_b.steps = {"step1": "success", "step2": "failed"}

    diff = diff_runs(paths, "run_a", "run_b", record_a, record_b)
    output = render_run_diff(diff)

    assert "Steps:" in output
    assert "1 changed" in output
    assert "step2" in output
    assert "success -> failed" in output


def test_render_run_diff_shows_validation_diff(workspace: Path) -> None:
    """Validation differences are rendered."""
    paths = setup_storage()

    record_a = _make_run_record("run_a")
    record_b = _make_run_record("run_b")

    batch_a = ValidationBatch(
        target_name="data.out",
        target_path="/tmp/data.out",
        source="step_a",
        results=[ValidationResult(status=PASS, validator_name="non_empty", summary="ok")],
    )
    batch_b = ValidationBatch(
        target_name="data.out",
        target_path="/tmp/data.out",
        source="step_a",
        results=[ValidationResult(status=FAIL, validator_name="non_empty", summary="empty")],
    )
    persist_validation_results(paths, "run_a", batch_a)
    persist_validation_results(paths, "run_b", batch_b)

    diff = diff_runs(paths, "run_a", "run_b", record_a, record_b)
    output = render_run_diff(diff)

    assert "Validations:" in output
    assert "1 changed" in output
    assert "PASS -> FAIL" in output
    assert "data.out" in output
    assert "source: step_a" in output


# ---------------------------------------------------------------------------
# CLI tests
# ---------------------------------------------------------------------------


def test_cli_diff_run_identical(
    runner: CliRunner, exec_pipeline_file: Path, tmp_path: Path
) -> None:
    """`orchetto diff run` on two identical runs shows no changes."""
    # Run the pipeline twice to create two runs.
    r1 = runner.invoke(app, ["--module", str(exec_pipeline_file), "run", "copy"])
    assert r1.exit_code == 0, r1.output
    r2 = runner.invoke(app, ["--module", str(exec_pipeline_file), "run", "copy"])
    assert r2.exit_code == 0, r2.output

    runs_dir = tmp_path / ".orchetto" / "runs"
    run_ids = sorted(d.name for d in runs_dir.iterdir() if d.is_dir())
    assert len(run_ids) == 2

    result = runner.invoke(app, ["diff", "run", run_ids[0], run_ids[1]])
    assert result.exit_code == 0, result.output
    assert "Diff:" in result.output
    assert "Assets:" in result.output


def test_cli_diff_run_changed_assets(
    runner: CliRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two runs with different outputs show changed assets clearly."""
    (tmp_path / "pyproject.toml").write_text("")
    monkeypatch.chdir(tmp_path)

    from orchetto.storage import save_run_record

    paths = setup_storage()

    # Create two run records with different produced assets.
    record_a = _make_run_record("run_a")
    record_b = _make_run_record("run_b")

    record_a.produced_artifacts = ["data.shared", "data.only_a"]
    record_b.produced_artifacts = ["data.shared", "data.only_b"]

    record_a.steps = {"step1": "success"}
    record_b.steps = {"step1": "success"}

    save_run_record(paths, record_a)
    save_run_record(paths, record_b)

    register_artefact(paths, _make_artefact("data.shared", "run_a", hash_val="hash_v1"))
    register_artefact(paths, _make_artefact("data.shared", "run_b", hash_val="hash_v2"))
    register_artefact(paths, _make_artefact("data.only_a", "run_a", hash_val="h_a"))
    register_artefact(paths, _make_artefact("data.only_b", "run_b", hash_val="h_b"))

    result = runner.invoke(app, ["diff", "run", "run_a", "run_b"])
    assert result.exit_code == 0, result.output
    assert "Diff: run_a vs run_b" in result.output
    assert "1 added" in result.output
    assert "1 removed" in result.output
    assert "1 changed" in result.output
    assert "data.only_b" in result.output
    assert "data.only_a" in result.output
    assert "data.shared" in result.output
    assert "hash_v1" in result.output
    assert "hash_v2" in result.output


def test_cli_diff_run_not_found(
    runner: CliRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`diff run` with a non-existent run exits non-zero."""
    (tmp_path / "pyproject.toml").write_text("")
    monkeypatch.chdir(tmp_path)
    setup_storage()

    result = runner.invoke(app, ["diff", "run", "nonexistent", "also_nonexistent"])
    assert result.exit_code == 1
    assert "Error" in result.output
