"""Unit tests for the runtime context module (Phase 6).

Covers the acceptance criteria:

* ``generate_run_id()`` produces the expected timestamp+suffix format
* ``detect_git_commit()`` returns ``None`` outside a git repo
* ``create_run()`` persists a run record to
  ``.orchetto/runs/<run_id>/run.json`` and updates the runs index
* ``orchetto run`` / ``orchetto runs`` CLI commands work end-to-end
"""

from __future__ import annotations

import json
import re
from datetime import UTC
from pathlib import Path

import pytest
from typer.testing import CliRunner

from orchetto.cli import app
from orchetto.model.run import MODE_BUILD, MODE_EXCLUSIVE
from orchetto.runtime import create_run, detect_git_commit, generate_run_id
from orchetto.runtime.context import RunContext
from orchetto.storage import (
    StoragePaths,
    load_run_record,
    load_runs_index,
    setup_storage,
)

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def paths(tmp_path: Path) -> StoragePaths:
    """Return :class:`StoragePaths` with ``.orchetto/`` initialized in *tmp_path*."""
    (tmp_path / "pyproject.toml").write_text("")
    return setup_storage(tmp_path)


# ---------------------------------------------------------------------------
# generate_run_id
# ---------------------------------------------------------------------------


_RUN_ID_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}-\d{2}-\d{2}Z_[0-9a-f]{6}$")


def test_generate_run_id_format() -> None:
    rid = generate_run_id()
    assert _RUN_ID_RE.match(rid), f"run id {rid!r} does not match expected format"


def test_generate_run_id_is_unique() -> None:
    ids = {generate_run_id() for _ in range(100)}
    assert len(ids) == 100


def test_generate_run_id_with_explicit_now() -> None:
    from datetime import datetime

    now = datetime(2026, 7, 5, 13, 40, 12, tzinfo=UTC)
    rid = generate_run_id(now=now)
    assert rid.startswith("2026-07-05T13-40-12Z_")


def test_generate_run_id_is_filesystem_safe() -> None:
    rid = generate_run_id()
    assert "/" not in rid
    assert ":" not in rid
    assert " " not in rid


# ---------------------------------------------------------------------------
# detect_git_commit
# ---------------------------------------------------------------------------


def test_detect_git_commit_outside_repo(tmp_path: Path) -> None:
    assert detect_git_commit(tmp_path) is None


def test_detect_git_commit_in_repo(tmp_path: Path) -> None:
    import subprocess

    subprocess.run(["git", "init"], cwd=str(tmp_path), capture_output=True, check=True)
    subprocess.run(
        ["git", "config", "user.email", "test@example.com"],
        cwd=str(tmp_path),
        capture_output=True,
        check=True,
    )
    subprocess.run(
        ["git", "config", "user.name", "Test"],
        cwd=str(tmp_path),
        capture_output=True,
        check=True,
    )
    (tmp_path / "file.txt").write_text("hello")
    subprocess.run(["git", "add", "."], cwd=str(tmp_path), capture_output=True, check=True)
    subprocess.run(
        ["git", "commit", "-m", "init"],
        cwd=str(tmp_path),
        capture_output=True,
        check=True,
    )
    commit = detect_git_commit(tmp_path)
    assert commit is not None
    assert len(commit) == 40


# ---------------------------------------------------------------------------
# create_run
# ---------------------------------------------------------------------------


def test_create_run_persists_record(paths: StoragePaths) -> None:
    ctx = create_run(paths, "my_pipeline", targets=["step_a"])
    assert isinstance(ctx, RunContext)
    assert ctx.record.run_id
    assert ctx.record.pipeline_name == "my_pipeline"
    assert ctx.record.mode == MODE_BUILD
    assert ctx.record.targets == ["step_a"]
    assert ctx.record.status == "pending"
    assert ctx.record.created_at

    loaded = load_run_record(paths, ctx.record.run_id)
    assert loaded.run_id == ctx.record.run_id
    assert loaded.pipeline_name == "my_pipeline"
    assert loaded.targets == ["step_a"]


def test_create_run_creates_run_dir(paths: StoragePaths) -> None:
    ctx = create_run(paths, "p")
    run_dir = paths.run_dir(ctx.record.run_id)
    assert run_dir.is_dir()
    assert paths.run_record_file(ctx.record.run_id).is_file()


def test_create_run_updates_runs_index(paths: StoragePaths) -> None:
    ctx = create_run(paths, "p", targets=["t1"])
    index = load_runs_index(paths)
    assert ctx.record.run_id in index["runs"]
    entry = index["runs"][ctx.record.run_id]
    assert entry["pipeline_name"] == "p"
    assert entry["targets"] == ["t1"]


def test_create_run_record_json_on_disk(paths: StoragePaths) -> None:
    ctx = create_run(paths, "café_pipeline", targets=["x"])
    raw = paths.run_record_file(ctx.record.run_id).read_text(encoding="utf-8")
    data = json.loads(raw)
    assert data["run_id"] == ctx.record.run_id
    assert data["pipeline_name"] == "café_pipeline"


def test_create_run_with_explicit_run_id(paths: StoragePaths) -> None:
    ctx = create_run(paths, "p", run_id="2026-07-05T13-40-12Z_ab12cd")
    assert ctx.record.run_id == "2026-07-05T13-40-12Z_ab12cd"


def test_create_run_with_explicit_created_at(paths: StoragePaths) -> None:
    ctx = create_run(paths, "p", created_at="2026-01-01T00:00:00+00:00")
    assert ctx.record.created_at == "2026-01-01T00:00:00+00:00"


def test_create_run_exclusive_mode(paths: StoragePaths) -> None:
    ctx = create_run(paths, "p", mode=MODE_EXCLUSIVE, targets=["only_this"])
    assert ctx.record.mode == MODE_EXCLUSIVE


def test_create_run_with_params(paths: StoragePaths) -> None:
    ctx = create_run(paths, "p", params={"sample": True, "n": 10})
    assert ctx.record.params == {"sample": True, "n": 10}


def test_create_run_git_commit_disabled(paths: StoragePaths) -> None:
    ctx = create_run(paths, "p", git_commit=False)
    assert ctx.record.git_commit is None


def test_create_run_git_commit_explicit(paths: StoragePaths) -> None:
    ctx = create_run(paths, "p", git_commit="abc123")
    assert ctx.record.git_commit == "abc123"


def test_create_run_multiple_runs_indexed(paths: StoragePaths) -> None:
    c1 = create_run(paths, "p", targets=["a"])
    c2 = create_run(paths, "p", targets=["b"])
    index = load_runs_index(paths)
    assert c1.record.run_id in index["runs"]
    assert c2.record.run_id in index["runs"]


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


@pytest.fixture
def runner() -> CliRunner:
    return CliRunner()


def test_cli_run_creates_record(
    runner: CliRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The run command persists a run record to disk."""
    (tmp_path / "pyproject.toml").write_text("")
    pipeline_file = tmp_path / "pipeline_def.py"
    pipeline_file.write_text(
        "from orchetto import Pipeline, bash\n"
        "pipeline = Pipeline('test_pipeline', steps=[\n"
        "    bash('my_target', command='echo hello'),\n"
        "])\n"
    )
    monkeypatch.chdir(tmp_path)
    result = runner.invoke(app, ["--module", str(pipeline_file), "run", "my_target"])
    assert result.exit_code == 0, result.output
    assert "Run:" in result.output
    assert "test_pipeline" in result.output

    # Verify the run was persisted to disk.
    index_path = tmp_path / ".orchetto" / "indexes" / "runs.json"
    assert index_path.is_file()
    index = json.loads(index_path.read_text(encoding="utf-8"))
    assert len(index["runs"]) == 1


def test_cli_run_with_module(
    runner: CliRunner,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    (tmp_path / "pyproject.toml").write_text("")
    pipeline_file = tmp_path / "pipeline_def.py"
    pipeline_file.write_text(
        "from orchetto import Pipeline, python_step\n"
        "pipeline = Pipeline('test_pipeline', steps=[\n"
        "    python_step('step_a', source='step_a.py'),\n"
        "])\n"
    )
    (tmp_path / "step_a.py").write_text("print('hello')\n")
    monkeypatch.chdir(tmp_path)

    result = runner.invoke(app, ["--module", str(pipeline_file), "run", "step_a"])
    assert result.exit_code == 0, result.output
    assert "test_pipeline" in result.output


def test_cli_run_exclusively(
    runner: CliRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "pyproject.toml").write_text("")
    pipeline_file = tmp_path / "pipeline_def.py"
    pipeline_file.write_text(
        "from orchetto import Pipeline, bash\n"
        "pipeline = Pipeline('test_pipeline', steps=[\n"
        "    bash('target_x', command='echo hello'),\n"
        "])\n"
    )
    monkeypatch.chdir(tmp_path)
    result = runner.invoke(
        app, ["--module", str(pipeline_file), "run", "target_x", "--exclusively"]
    )
    assert result.exit_code == 0, result.output
    assert "mode:" in result.output
    assert "exclusive" in result.output


def test_cli_runs_lists_recorded(
    runner: CliRunner,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    (tmp_path / "pyproject.toml").write_text("")
    monkeypatch.chdir(tmp_path)

    # Create a run record directly via the runtime API.
    from orchetto.runtime import create_run
    from orchetto.storage import setup_storage

    paths = setup_storage()
    create_run(paths, "test_pipeline", targets=["t1"])

    result = runner.invoke(app, ["runs"])
    assert result.exit_code == 0, result.output
    assert "RUN ID" in result.output
    assert "t1" in result.output


def test_cli_runs_empty(runner: CliRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "pyproject.toml").write_text("")
    monkeypatch.chdir(tmp_path)
    result = runner.invoke(app, ["runs"])
    assert result.exit_code == 0, result.output
    assert "No runs recorded" in result.output


def test_cli_run_error_on_bad_module(
    runner: CliRunner,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    (tmp_path / "pyproject.toml").write_text("")
    monkeypatch.chdir(tmp_path)
    result = runner.invoke(app, ["--module", str(tmp_path / "nope.py"), "run", "t"])
    assert result.exit_code == 1
    assert "Error" in result.output
