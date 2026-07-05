"""Unit tests for the storage layer (Phase 5).

Covers the acceptance criteria:

* calling storage setup creates ``.orchetto/``
* run record can be persisted and loaded
* events can be appended to JSONL
* artefact version directory can be created
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from orchetto.errors import StorageError
from orchetto.model.artefact import ArtefactRecord
from orchetto.model.run import RUN_SUCCESS, RunRecord
from orchetto.storage import (
    StoragePaths,
    allocate_output_path,
    append_event,
    create_artefact_version_dir,
    create_run_dir,
    detect_workspace_root,
    load_artefact_record,
    load_assets_index,
    load_run_record,
    load_runs_index,
    read_events,
    read_json,
    save_artefact_record,
    save_run_record,
    setup_storage,
    update_assets_index,
    update_runs_index,
    write_json_atomic,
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
# Workspace root detection
# ---------------------------------------------------------------------------


def test_detect_workspace_root_with_marker(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text("")
    assert detect_workspace_root(tmp_path) == tmp_path.resolve()


def test_detect_workspace_root_with_orchetto_dir(tmp_path: Path) -> None:
    (tmp_path / ".orchetto").mkdir()
    assert detect_workspace_root(tmp_path) == tmp_path.resolve()


def test_detect_workspace_root_walks_up(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text("")
    sub = tmp_path / "sub" / "deep"
    sub.mkdir(parents=True)
    assert detect_workspace_root(sub) == tmp_path.resolve()


def test_detect_workspace_root_fallback(tmp_path: Path) -> None:
    # No markers anywhere up the tree from tmp_path – returns the start.
    result = detect_workspace_root(tmp_path)
    assert result == tmp_path.resolve()


def test_detect_workspace_root_accepts_file(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text("")
    start_file = tmp_path / "pyproject.toml"
    assert detect_workspace_root(start_file) == tmp_path.resolve()


# ---------------------------------------------------------------------------
# StoragePaths
# ---------------------------------------------------------------------------


def test_storage_paths_resolves_workspace_root(tmp_path: Path) -> None:
    sp = StoragePaths(tmp_path)
    assert sp.workspace_root == tmp_path.resolve()


def test_storage_paths_properties(tmp_path: Path) -> None:
    sp = StoragePaths(tmp_path)
    assert sp.pipeline_root == tmp_path / ".orchetto"
    assert sp.runs_dir == tmp_path / ".orchetto" / "runs"
    assert sp.artefacts_dir == tmp_path / ".orchetto" / "artefacts"
    assert sp.cache_dir == tmp_path / ".orchetto" / "cache"
    assert sp.indexes_dir == tmp_path / ".orchetto" / "indexes"
    assert sp.pids_dir == tmp_path / ".orchetto" / "pids"


def test_storage_paths_run_scoped(tmp_path: Path) -> None:
    sp = StoragePaths(tmp_path)
    rid = "2026-07-05T13-40-12Z_ab12cd"
    assert sp.run_dir(rid) == tmp_path / ".orchetto" / "runs" / rid
    assert sp.run_record_file(rid) == sp.run_dir(rid) / "run.json"
    assert sp.events_file(rid) == sp.run_dir(rid) / "events.jsonl"
    assert sp.logs_dir(rid) == sp.run_dir(rid) / "logs"
    assert sp.executed_dir(rid) == sp.run_dir(rid) / "executed"
    assert sp.render_dir(rid) == sp.run_dir(rid) / "render"
    assert sp.validations_dir(rid) == sp.run_dir(rid) / "validations"
    assert sp.run_artefacts_dir(rid) == sp.run_dir(rid) / "artefacts"


def test_storage_paths_artefact_paths(tmp_path: Path) -> None:
    sp = StoragePaths(tmp_path)
    assert sp.artefact_dir("customers.cleaned") == sp.artefacts_dir / "customers.cleaned"
    assert (
        sp.artefact_version_dir("customers.cleaned", "r1")
        == sp.artefacts_dir / "customers.cleaned" / "versions" / "r1"
    )
    assert (
        sp.artefact_metadata_file("customers.cleaned", "r1")
        == sp.artefact_version_dir("customers.cleaned", "r1") / "metadata.json"
    )


def test_storage_paths_index_and_pid(tmp_path: Path) -> None:
    sp = StoragePaths(tmp_path)
    assert sp.runs_index_file == sp.indexes_dir / "runs.json"
    assert sp.assets_index_file == sp.indexes_dir / "assets.json"
    assert sp.pid_file("r1") == sp.pids_dir / "r1.pid"


# ---------------------------------------------------------------------------
# setup_storage / .orchetto creation
# ---------------------------------------------------------------------------


def test_setup_storage_creates_orchetto(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text("")
    sp = setup_storage(tmp_path)
    assert sp.pipeline_root.is_dir()
    assert sp.runs_dir.is_dir()
    assert sp.artefacts_dir.is_dir()
    assert sp.cache_dir.is_dir()
    assert sp.indexes_dir.is_dir()
    assert sp.pids_dir.is_dir()


def test_setup_storage_idempotent(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text("")
    setup_storage(tmp_path)
    # Second call should not raise.
    sp = setup_storage(tmp_path)
    assert sp.pipeline_root.is_dir()


# ---------------------------------------------------------------------------
# Run directory creation
# ---------------------------------------------------------------------------


def test_create_run_dir(paths: StoragePaths) -> None:
    rid = "2026-07-05T13-40-12Z_ab12cd"
    run_dir = create_run_dir(paths, rid)
    assert run_dir.is_dir()
    assert paths.logs_dir(rid).is_dir()
    assert paths.executed_dir(rid).is_dir()
    assert paths.render_dir(rid).is_dir()
    assert paths.validations_dir(rid).is_dir()
    assert paths.run_artefacts_dir(rid).is_dir()
    assert paths.context_dir(rid).is_dir()


def test_create_run_dir_already_exists(paths: StoragePaths) -> None:
    rid = "r1"
    create_run_dir(paths, rid)
    with pytest.raises(StorageError, match="already exists"):
        create_run_dir(paths, rid)


# ---------------------------------------------------------------------------
# JSON helpers
# ---------------------------------------------------------------------------


def test_write_and_read_json(paths: StoragePaths, tmp_path: Path) -> None:
    path = tmp_path / "data.json"
    data = {"name": "test", "values": [1, 2, 3], "nested": {"a": True}}
    write_json_atomic(path, data)
    assert read_json(path) == data


def test_read_json_missing_file(tmp_path: Path) -> None:
    with pytest.raises(StorageError, match="File not found"):
        read_json(tmp_path / "nope.json")


def test_read_json_invalid(tmp_path: Path) -> None:
    path = tmp_path / "bad.json"
    path.write_text("{not valid json", encoding="utf-8")
    with pytest.raises(StorageError, match="Invalid JSON"):
        read_json(path)


def test_write_json_atomic_replaces_existing(tmp_path: Path) -> None:
    path = tmp_path / "data.json"
    write_json_atomic(path, {"v": 1})
    write_json_atomic(path, {"v": 2})
    assert read_json(path) == {"v": 2}


# ---------------------------------------------------------------------------
# Run record persistence
# ---------------------------------------------------------------------------


def _sample_run() -> RunRecord:
    return RunRecord(
        run_id="2026-07-05T13-40-12Z_ab12cd",
        pipeline_name="customer_pipeline",
        status=RUN_SUCCESS,
        mode="build",
        targets=["render_report"],
        created_at="2026-07-05T13:40:12Z",
        started_at="2026-07-05T13:40:13Z",
        finished_at="2026-07-05T13:42:00Z",
        git_commit="abc123",
        params={"sample": True},
        steps={"clean": "success"},
        produced_artifacts=["customers.cleaned"],
    )


def test_save_and_load_run_record(paths: StoragePaths) -> None:
    record = _sample_run()
    path = save_run_record(paths, record)
    assert path.exists()

    loaded = load_run_record(paths, record.run_id)
    assert loaded.run_id == record.run_id
    assert loaded.pipeline_name == record.pipeline_name
    assert loaded.status == record.status
    assert loaded.mode == record.mode
    assert loaded.targets == record.targets
    assert loaded.created_at == record.created_at
    assert loaded.git_commit == record.git_commit
    assert loaded.params == record.params
    assert loaded.steps == record.steps
    assert loaded.produced_artifacts == record.produced_artifacts


def test_load_run_record_missing(paths: StoragePaths) -> None:
    with pytest.raises(StorageError, match="File not found"):
        load_run_record(paths, "nonexistent")


def test_run_record_json_is_utf8(paths: StoragePaths) -> None:
    record = RunRecord(
        run_id="r1",
        pipeline_name="café_pipeline",
        created_at="2026-07-05T13:40:12Z",
    )
    save_run_record(paths, record)
    raw = paths.run_record_file("r1").read_text(encoding="utf-8")
    assert "café_pipeline" in raw


# ---------------------------------------------------------------------------
# Events
# ---------------------------------------------------------------------------


def test_append_and_read_events(paths: StoragePaths) -> None:
    rid = "r1"
    create_run_dir(paths, rid)

    append_event(paths, rid, {"type": "run_started"})
    append_event(paths, rid, {"type": "step_started", "step_name": "clean"})
    append_event(paths, rid, {"type": "step_finished", "step_name": "clean", "exit_code": 0})

    events = read_events(paths, rid)
    assert len(events) == 3
    assert events[0]["type"] == "run_started"
    assert events[1]["step_name"] == "clean"
    assert events[2]["exit_code"] == 0

    # Auto-populated fields.
    for e in events:
        assert "run_id" in e
        assert "timestamp" in e


def test_append_event_preserves_existing_keys(paths: StoragePaths) -> None:
    rid = "r1"
    create_run_dir(paths, rid)
    append_event(paths, rid, {"type": "custom", "run_id": "fixed", "timestamp": "fixed-ts"})
    events = read_events(paths, rid)
    assert events[0]["run_id"] == "fixed"
    assert events[0]["timestamp"] == "fixed-ts"


def test_read_events_empty_when_no_file(paths: StoragePaths) -> None:
    assert read_events(paths, "nonexistent") == []


def test_events_jsonl_format(paths: StoragePaths) -> None:
    rid = "r1"
    create_run_dir(paths, rid)
    append_event(paths, rid, {"type": "a"})
    append_event(paths, rid, {"type": "b"})
    raw = paths.events_file(rid).read_text(encoding="utf-8")
    lines = [line for line in raw.strip().split("\n") if line]
    assert len(lines) == 2
    # Each line is valid JSON.
    json.loads(lines[0])
    json.loads(lines[1])


# ---------------------------------------------------------------------------
# Artefact directory helpers
# ---------------------------------------------------------------------------


def test_create_artefact_version_dir(paths: StoragePaths) -> None:
    d = create_artefact_version_dir(paths, "customers.cleaned", "r1")
    assert d.is_dir()
    assert d == paths.artefact_version_dir("customers.cleaned", "r1")


def test_create_artefact_version_dir_idempotent(paths: StoragePaths) -> None:
    create_artefact_version_dir(paths, "customers.cleaned", "r1")
    # Second call should not raise.
    d = create_artefact_version_dir(paths, "customers.cleaned", "r1")
    assert d.is_dir()


def test_allocate_output_path(paths: StoragePaths) -> None:
    p = allocate_output_path(paths, "customers.cleaned", "r1", "parquet")
    assert p.name == "data.parquet"
    assert p.parent.is_dir()


def test_allocate_output_path_default_ext(paths: StoragePaths) -> None:
    p = allocate_output_path(paths, "report.ipynb", "r1")
    assert p.name == "data.bin"


def test_save_and_load_artefact_record(paths: StoragePaths) -> None:
    create_artefact_version_dir(paths, "customers.cleaned", "r1")
    record = ArtefactRecord(
        asset_name="customers.cleaned",
        run_id="r1",
        producer_step="clean",
        path=str(paths.artefact_version_dir("customers.cleaned", "r1") / "data.parquet"),
        format="parquet",
        hash="sha256:abcdef",
        size_bytes=1024,
        created_at="2026-07-05T13:41:00Z",
        metadata={"rows": 1000},
    )
    path = save_artefact_record(paths, record)
    assert path.exists()

    loaded = load_artefact_record(paths, "customers.cleaned", "r1")
    assert loaded.asset_name == record.asset_name
    assert loaded.run_id == record.run_id
    assert loaded.producer_step == record.producer_step
    assert loaded.path == record.path
    assert loaded.format == record.format
    assert loaded.hash == record.hash
    assert loaded.size_bytes == record.size_bytes
    assert loaded.metadata == record.metadata


def test_load_artefact_record_missing(paths: StoragePaths) -> None:
    with pytest.raises(StorageError, match="File not found"):
        load_artefact_record(paths, "no.such.asset", "r1")


# ---------------------------------------------------------------------------
# Indexes
# ---------------------------------------------------------------------------


def test_load_runs_index_empty(paths: StoragePaths) -> None:
    index = load_runs_index(paths)
    assert index == {"version": 1, "runs": {}}


def test_update_runs_index(paths: StoragePaths) -> None:
    record = _sample_run()
    update_runs_index(paths, record)
    index = load_runs_index(paths)
    assert record.run_id in index["runs"]
    entry = index["runs"][record.run_id]
    assert entry["pipeline_name"] == record.pipeline_name
    assert entry["status"] == record.status
    assert entry["targets"] == record.targets


def test_update_runs_index_replaces(paths: StoragePaths) -> None:
    record = _sample_run()
    update_runs_index(paths, record)
    # Update with new status.
    record.status = "failed"
    update_runs_index(paths, record)
    index = load_runs_index(paths)
    assert index["runs"][record.run_id]["status"] == "failed"


def test_load_assets_index_empty(paths: StoragePaths) -> None:
    index = load_assets_index(paths)
    assert index == {"version": 1, "assets": {}}


def test_update_assets_index(paths: StoragePaths) -> None:
    record = ArtefactRecord(
        asset_name="customers.cleaned",
        run_id="r1",
        producer_step="clean",
        path="/some/path/data.parquet",
        format="parquet",
        hash="sha256:abc",
        size_bytes=100,
        created_at="2026-07-05T13:41:00Z",
    )
    update_assets_index(paths, record)
    index = load_assets_index(paths)
    assert "customers.cleaned" in index["assets"]
    entry = index["assets"]["customers.cleaned"]
    assert entry["producer_step"] == "clean"
    assert entry["latest_run_id"] == "r1"
    assert len(entry["versions"]) == 1
    assert entry["versions"][0]["hash"] == "sha256:abc"


def test_update_assets_index_multiple_versions(paths: StoragePaths) -> None:
    for rid in ("r1", "r2"):
        update_assets_index(
            paths,
            ArtefactRecord(
                asset_name="customers.cleaned",
                run_id=rid,
                producer_step="clean",
                path=f"/p/{rid}",
                created_at=f"2026-07-05T13:4{rid[1]}:00Z",
            ),
        )
    index = load_assets_index(paths)
    entry = index["assets"]["customers.cleaned"]
    assert len(entry["versions"]) == 2
    assert entry["latest_run_id"] == "r2"


def test_update_assets_index_replaces_same_run(paths: StoragePaths) -> None:
    record = ArtefactRecord(
        asset_name="a",
        run_id="r1",
        producer_step="s",
        path="/p1",
        created_at="t1",
    )
    update_assets_index(paths, record)
    record.path = "/p2"
    update_assets_index(paths, record)
    index = load_assets_index(paths)
    assert len(index["assets"]["a"]["versions"]) == 1
    assert index["assets"]["a"]["versions"][0]["path"] == "/p2"


# ---------------------------------------------------------------------------
# Concurrent index updates (file-lock regression)
# ---------------------------------------------------------------------------


def test_update_runs_index_concurrent_no_lost_updates(paths: StoragePaths) -> None:
    """N threads each insert a distinct run; all must be present afterwards.

    Without the file lock, the read-modify-write race would silently lose
    some entries because each thread reads a stale snapshot and overwrites
    the others' changes.
    """
    import threading

    n = 20
    records = [
        RunRecord(
            run_id=f"run_{i:03d}",
            pipeline_name="p",
            status="success",
            mode="build",
            targets=[],
            created_at=f"2026-07-05T13:40:{i:02d}Z",
        )
        for i in range(n)
    ]

    def _writer(rec: RunRecord) -> None:
        update_runs_index(paths, rec)

    threads = [threading.Thread(target=_writer, args=(r,)) for r in records]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    index = load_runs_index(paths)
    assert len(index["runs"]) == n
    for r in records:
        assert r.run_id in index["runs"]


def test_update_assets_index_concurrent_no_lost_versions(paths: StoragePaths) -> None:
    """N threads each register a version of the same asset; all versions present."""
    import threading

    n = 20
    records = [
        ArtefactRecord(
            asset_name="shared.asset",
            run_id=f"run_{i:03d}",
            producer_step="produce",
            path=f"/p/run_{i:03d}",
            created_at=f"2026-07-05T13:40:{i:02d}Z",
        )
        for i in range(n)
    ]

    def _writer(rec: ArtefactRecord) -> None:
        update_assets_index(paths, rec)

    threads = [threading.Thread(target=_writer, args=(r,)) for r in records]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    index = load_assets_index(paths)
    entry = index["assets"]["shared.asset"]
    assert len(entry["versions"]) == n
    version_ids = {v["run_id"] for v in entry["versions"]}
    assert version_ids == {f"run_{i:03d}" for i in range(n)}


def test_index_lock_reentrant_same_thread(paths: StoragePaths) -> None:
    """Acquiring index_lock twice on the same thread must not deadlock.

    This verifies the FileLock instance cache: both acquisitions get the
    same instance, so the second just increments the reentrancy counter.
    """
    from orchetto.storage.locking import index_lock

    index_file = paths.assets_index_file
    with index_lock(index_file):
        with index_lock(index_file):
            pass  # if this deadlocks, the test hangs and times out


def test_index_lock_caches_filelock_instance(paths: StoragePaths) -> None:
    """index_lock should reuse the same FileLock instance for the same path."""
    from orchetto.storage.locking import _get_lock

    lock1 = _get_lock(str(paths.assets_index_file) + ".lock")
    lock2 = _get_lock(str(paths.assets_index_file) + ".lock")
    assert lock1 is lock2


def test_register_artefact_reentrant_with_update_assets_index(paths: StoragePaths) -> None:
    """register_artefact holds the lock and calls update_assets_index internally.

    This is an explicit regression test for the reentrant lock: if the lock
    were not reentrant, this test would deadlock.
    """
    from orchetto.model.artefact import ArtefactRecord
    from orchetto.storage import register_artefact

    record = ArtefactRecord(
        asset_name="test.asset",
        run_id="run_001",
        producer_step="produce",
        path="/fake/path",
        created_at="2026-07-05T13:00:00.000000+00:00",
    )
    # Should complete without deadlocking
    register_artefact(paths, record)

    from orchetto.storage import load_assets_index

    index = load_assets_index(paths)
    assert "test.asset" in index["assets"]
    assert len(index["assets"]["test.asset"]["versions"]) == 1
