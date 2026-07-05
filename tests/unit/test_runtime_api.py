"""Unit tests for Phase 10: runtime API contract.

Covers the acceptance criteria:

* a subprocess can import ``orchetto.runtime_api`` and see the correct
  ``ctx.run_id``
* ``save()`` writes to the allocated output path and registers metadata
* ``load()`` reads upstream artefact from registered path
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from orchetto.errors import ExecutionError
from orchetto.model.artefact import ArtefactRecord
from orchetto.runtime.context import (
    ORCHETTO_CONTEXT_PATH_ENV,
    StepContext,
    load_step_context_from_env,
    load_step_context_from_file,
    step_context_file,
    step_context_from_dict,
    step_context_to_dict,
    write_step_context,
)
from orchetto.storage import (
    StoragePaths,
    get_latest_artefact,
    register_artefact,
    setup_storage,
)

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
    outputs: list[str] | None = None,
) -> StepContext:
    """Build a StepContext with allocated output directories."""
    out_map: dict[str, str] = {}
    for asset_name in outputs or []:
        version_dir = paths.artefact_version_dir(asset_name, run_id)
        version_dir.mkdir(parents=True, exist_ok=True)
        out_map[asset_name] = str(version_dir)

    return StepContext(
        run_id=run_id,
        step_name=step_name,
        params={"threshold": 0.5},
        inputs=inputs or {},
        outputs=out_map,
        orchetto_dir=str(paths.pipeline_root),
        workspace_root=str(paths.workspace_root),
    )


def _setup_env(
    paths: StoragePaths,
    sc: StepContext,
    monkeypatch: pytest.MonkeyPatch,
) -> Path:
    """Write the step context file and set the env var. Returns the file path."""
    ctx_path = write_step_context(paths, sc)
    monkeypatch.setenv(ORCHETTO_CONTEXT_PATH_ENV, str(ctx_path))
    # Clear any cached proxy from a previous test.
    import orchetto.runtime_api.api as api_mod

    api_mod.ctx.reset()
    return ctx_path


# ---------------------------------------------------------------------------
# StepContext serialization
# ---------------------------------------------------------------------------


def test_step_context_to_dict_and_back() -> None:
    sc = StepContext(
        run_id="r1",
        step_name="clean",
        params={"k": 1},
        inputs={"raw": "/path/to/raw.parquet"},
        outputs={"cleaned": "/path/to/cleaned"},
        orchetto_dir="/ws/.orchetto",
        workspace_root="/ws",
    )
    d = step_context_to_dict(sc)
    assert d["run_id"] == "r1"
    assert d["step_name"] == "clean"
    assert d["params"] == {"k": 1}
    assert d["inputs"] == {"raw": "/path/to/raw.parquet"}
    assert d["outputs"] == {"cleaned": "/path/to/cleaned"}

    restored = step_context_from_dict(d)
    assert restored == sc


def test_step_context_from_dict_ignores_unknown_keys() -> None:
    d = {
        "run_id": "r1",
        "step_name": "s",
        "unknown_field": "ignored",
    }
    sc = step_context_from_dict(d)
    assert sc.run_id == "r1"
    assert sc.step_name == "s"


def test_step_context_defaults() -> None:
    sc = StepContext(run_id="r1", step_name="s")
    assert sc.params == {}
    assert sc.inputs == {}
    assert sc.outputs == {}
    assert sc.orchetto_dir == ""
    assert sc.workspace_root == ""


# ---------------------------------------------------------------------------
# write_step_context / load_step_context
# ---------------------------------------------------------------------------


def test_write_step_context_creates_file(paths: StoragePaths, run_id: str) -> None:
    sc = _make_step_context(paths, run_id, outputs=["result"])
    path = write_step_context(paths, sc)
    assert path.exists()
    assert path == step_context_file(paths, run_id, "step_a")


def test_step_context_file_path(paths: StoragePaths, run_id: str) -> None:
    path = step_context_file(paths, run_id, "my_step")
    assert path == paths.context_dir(run_id) / "my_step.json"


def test_load_step_context_from_file(paths: StoragePaths, run_id: str) -> None:
    sc = _make_step_context(paths, run_id, outputs=["result"])
    path = write_step_context(paths, sc)
    loaded = load_step_context_from_file(path)
    assert loaded.run_id == run_id
    assert loaded.step_name == "step_a"
    assert loaded.params == {"threshold": 0.5}


def test_load_step_context_from_file_missing() -> None:
    with pytest.raises(ExecutionError, match="Failed to load step context"):
        load_step_context_from_file("/nonexistent/path.json")


def test_load_step_context_from_env_not_set(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(ORCHETTO_CONTEXT_PATH_ENV, raising=False)
    with pytest.raises(ExecutionError, match="not set"):
        load_step_context_from_env()


def test_load_step_context_from_env_with_explicit_env(
    paths: StoragePaths,
    run_id: str,
) -> None:
    sc = _make_step_context(paths, run_id, outputs=["result"])
    path = write_step_context(paths, sc)
    loaded = load_step_context_from_env({ORCHETTO_CONTEXT_PATH_ENV: str(path)})
    assert loaded.run_id == run_id


# ---------------------------------------------------------------------------
# ctx proxy
# ---------------------------------------------------------------------------


def test_ctx_run_id(
    paths: StoragePaths,
    run_id: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sc = _make_step_context(paths, run_id, outputs=["result"])
    _setup_env(paths, sc, monkeypatch)

    from orchetto.runtime_api import ctx

    assert ctx.run_id == run_id
    assert ctx.step_name == "step_a"
    assert ctx.params == {"threshold": 0.5}


def test_ctx_lazy_loading(
    paths: StoragePaths,
    run_id: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Set up context file but don't set env var yet.
    sc = _make_step_context(paths, run_id, outputs=["result"])
    ctx_path = write_step_context(paths, sc)

    import orchetto.runtime_api.api as api_mod

    api_mod.ctx.reset()
    monkeypatch.delenv(ORCHETTO_CONTEXT_PATH_ENV, raising=False)

    # Accessing ctx without env var should raise.
    with pytest.raises(ExecutionError, match="not set"):
        _ = api_mod.ctx.run_id

    # Now set the env var and access again.
    monkeypatch.setenv(ORCHETTO_CONTEXT_PATH_ENV, str(ctx_path))
    api_mod.ctx.reset()
    assert api_mod.ctx.run_id == run_id


def test_ctx_repr_unloaded(monkeypatch: pytest.MonkeyPatch) -> None:
    import orchetto.runtime_api.api as api_mod

    api_mod.ctx.reset()
    monkeypatch.delenv(ORCHETTO_CONTEXT_PATH_ENV, raising=False)
    r = repr(api_mod.ctx)
    assert "unloaded" in r


# ---------------------------------------------------------------------------
# input_path / output_path
# ---------------------------------------------------------------------------


def test_input_path(
    paths: StoragePaths,
    run_id: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    input_file = paths.workspace_root / "data.parquet"
    input_file.write_bytes(b"fake")
    sc = _make_step_context(paths, run_id, inputs={"raw": str(input_file)}, outputs=["result"])
    _setup_env(paths, sc, monkeypatch)

    from orchetto.runtime_api import input_path

    p = input_path("raw")
    assert p == input_file


def test_input_path_not_declared(
    paths: StoragePaths,
    run_id: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sc = _make_step_context(paths, run_id, outputs=["result"])
    _setup_env(paths, sc, monkeypatch)

    from orchetto.runtime_api import input_path

    with pytest.raises(ExecutionError, match="No input asset named"):
        input_path("nonexistent")


def test_output_path(
    paths: StoragePaths,
    run_id: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sc = _make_step_context(paths, run_id, outputs=["result"])
    _setup_env(paths, sc, monkeypatch)

    from orchetto.runtime_api import output_path

    p = output_path("result")
    assert p.is_dir() or p.parent.exists()


def test_output_path_not_declared(
    paths: StoragePaths,
    run_id: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sc = _make_step_context(paths, run_id, outputs=["result"])
    _setup_env(paths, sc, monkeypatch)

    from orchetto.runtime_api import output_path

    with pytest.raises(ExecutionError, match="No output asset named"):
        output_path("nonexistent")


# ---------------------------------------------------------------------------
# save()
# ---------------------------------------------------------------------------


def test_save_dict(
    paths: StoragePaths,
    run_id: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sc = _make_step_context(paths, run_id, outputs=["result"])
    _setup_env(paths, sc, monkeypatch)

    from orchetto.runtime_api import save

    path = save("result", {"key": "value", "n": 42})
    assert path.exists()
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data == {"key": "value", "n": 42}
    assert path.suffix == ".json"

    # Verify artefact was registered.
    latest = get_latest_artefact(paths, "result")
    assert latest is not None
    assert latest.run_id == run_id
    assert latest.format == "json"
    assert latest.hash and latest.hash.startswith("sha256:")
    assert latest.size_bytes is not None and latest.size_bytes > 0


def test_save_str(
    paths: StoragePaths,
    run_id: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sc = _make_step_context(paths, run_id, outputs=["text_out"])
    _setup_env(paths, sc, monkeypatch)

    from orchetto.runtime_api import save

    path = save("text_out", "hello world")
    assert path.read_text(encoding="utf-8") == "hello world"
    assert path.suffix == ".txt"

    latest = get_latest_artefact(paths, "text_out")
    assert latest is not None
    assert latest.format == "txt"


def test_save_bytes(
    paths: StoragePaths,
    run_id: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sc = _make_step_context(paths, run_id, outputs=["bin_out"])
    _setup_env(paths, sc, monkeypatch)

    from orchetto.runtime_api import save

    payload = b"\x00\x01\x02\x03binary"
    path = save("bin_out", payload)
    assert path.read_bytes() == payload
    assert path.suffix == ".bin"

    latest = get_latest_artefact(paths, "bin_out")
    assert latest is not None
    assert latest.format == "bin"


def test_save_list(
    paths: StoragePaths,
    run_id: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sc = _make_step_context(paths, run_id, outputs=["list_out"])
    _setup_env(paths, sc, monkeypatch)

    from orchetto.runtime_api import save

    path = save("list_out", [1, 2, 3])
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data == [1, 2, 3]
    assert path.suffix == ".json"


def test_save_with_metadata(
    paths: StoragePaths,
    run_id: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sc = _make_step_context(paths, run_id, outputs=["result"])
    _setup_env(paths, sc, monkeypatch)

    from orchetto.runtime_api import save

    save("result", {"x": 1}, metadata={"author": "test", "version": 2})
    latest = get_latest_artefact(paths, "result")
    assert latest is not None
    assert latest.metadata == {"author": "test", "version": 2}


def test_save_with_explicit_format(
    paths: StoragePaths,
    run_id: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sc = _make_step_context(paths, run_id, outputs=["result"])
    _setup_env(paths, sc, monkeypatch)

    from orchetto.runtime_api import save

    path = save("result", "hello", format="txt")
    assert path.read_text(encoding="utf-8") == "hello"
    assert path.suffix == ".txt"

    latest = get_latest_artefact(paths, "result")
    assert latest is not None
    assert latest.format == "txt"


def test_save_explicit_format_type_mismatch(
    paths: StoragePaths,
    run_id: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sc = _make_step_context(paths, run_id, outputs=["result"])
    _setup_env(paths, sc, monkeypatch)

    from orchetto.runtime_api import save

    with pytest.raises(ExecutionError, match="requires a str"):
        save("result", {"x": 1}, format="txt")


def test_save_unsupported_type(
    paths: StoragePaths,
    run_id: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sc = _make_step_context(paths, run_id, outputs=["result"])
    _setup_env(paths, sc, monkeypatch)

    from orchetto.runtime_api import save

    with pytest.raises(ExecutionError, match="Cannot serialize"):
        save("result", 42)


def test_save_unsupported_type_suggests_manual_path(
    paths: StoragePaths,
    run_id: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sc = _make_step_context(paths, run_id, outputs=["result"])
    _setup_env(paths, sc, monkeypatch)

    from orchetto.runtime_api import save

    with pytest.raises(ExecutionError, match="output_path"):
        save("result", object())


def test_save_not_declared_output(
    paths: StoragePaths,
    run_id: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sc = _make_step_context(paths, run_id, outputs=["result"])
    _setup_env(paths, sc, monkeypatch)

    from orchetto.runtime_api import save

    with pytest.raises(ExecutionError, match="No output asset named"):
        save("nonexistent", {"x": 1})


# ---------------------------------------------------------------------------
# load()
# ---------------------------------------------------------------------------


def test_load_json(
    paths: StoragePaths,
    run_id: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Set up an upstream artefact.
    input_dir = paths.artefact_version_dir("upstream", run_id)
    input_dir.mkdir(parents=True, exist_ok=True)
    input_file = input_dir / "data.json"
    input_file.write_text('{"value": 123}', encoding="utf-8")

    register_artefact(
        paths,
        ArtefactRecord(
            asset_name="upstream",
            run_id=run_id,
            producer_step="prev_step",
            path=str(input_file),
            format="json",
            created_at="2026-07-05T13:00:00Z",
        ),
    )

    sc = _make_step_context(paths, run_id, inputs={"upstream": str(input_file)}, outputs=["result"])
    _setup_env(paths, sc, monkeypatch)

    from orchetto.runtime_api import load

    data = load("upstream")
    assert data == {"value": 123}


def test_load_txt(
    paths: StoragePaths,
    run_id: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    input_dir = paths.artefact_version_dir("text_asset", run_id)
    input_dir.mkdir(parents=True, exist_ok=True)
    input_file = input_dir / "data.txt"
    input_file.write_text("hello\nworld\n", encoding="utf-8")

    sc = _make_step_context(
        paths, run_id, inputs={"text_asset": str(input_file)}, outputs=["result"]
    )
    _setup_env(paths, sc, monkeypatch)

    from orchetto.runtime_api import load

    text = load("text_asset")
    assert text == "hello\nworld\n"


def test_load_bytes(
    paths: StoragePaths,
    run_id: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    input_dir = paths.artefact_version_dir("bin_asset", run_id)
    input_dir.mkdir(parents=True, exist_ok=True)
    input_file = input_dir / "data.bin"
    input_file.write_bytes(b"\x00\x01\x02")

    sc = _make_step_context(
        paths, run_id, inputs={"bin_asset": str(input_file)}, outputs=["result"]
    )
    _setup_env(paths, sc, monkeypatch)

    from orchetto.runtime_api import load

    raw = load("bin_asset")
    assert raw == b"\x00\x01\x02"


def test_load_not_declared_input(
    paths: StoragePaths,
    run_id: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sc = _make_step_context(paths, run_id, outputs=["result"])
    _setup_env(paths, sc, monkeypatch)

    from orchetto.runtime_api import load

    with pytest.raises(ExecutionError, match="No input asset named"):
        load("nonexistent")


def test_load_file_missing(
    paths: StoragePaths,
    run_id: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sc = _make_step_context(
        paths, run_id, inputs={"missing": "/nonexistent/file.json"}, outputs=["result"]
    )
    _setup_env(paths, sc, monkeypatch)

    from orchetto.runtime_api import load

    with pytest.raises(ExecutionError, match="does not exist"):
        load("missing")


# ---------------------------------------------------------------------------
# End-to-end: save then load in a "subprocess"
# ---------------------------------------------------------------------------


def test_save_then_load_roundtrip(
    paths: StoragePaths,
    run_id: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Step 1: "step_a" saves an artefact.
    sc_a = _make_step_context(paths, run_id, outputs=["intermediate"])
    _setup_env(paths, sc_a, monkeypatch)

    from orchetto.runtime_api import save

    save("intermediate", {"processed": True, "count": 10})

    # Step 2: "step_b" loads it.
    latest = get_latest_artefact(paths, "intermediate")
    assert latest is not None

    sc_b = _make_step_context(
        paths,
        run_id,
        step_name="step_b",
        inputs={"intermediate": latest.path},
        outputs=["final"],
    )
    _setup_env(paths, sc_b, monkeypatch)

    from orchetto.runtime_api import load

    data = load("intermediate")
    assert data == {"processed": True, "count": 10}


# ---------------------------------------------------------------------------
# Subprocess simulation
# ---------------------------------------------------------------------------


def test_subprocess_can_import_and_see_ctx(
    paths: StoragePaths,
    run_id: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Acceptance criterion: a subprocess can import orchetto.runtime_api
    and see the correct ctx.run_id."""
    sc = _make_step_context(paths, run_id, outputs=["result"])
    _setup_env(paths, sc, monkeypatch)

    # Simulate what a subprocess would do.
    import orchetto.runtime_api as runtime_api

    assert runtime_api.ctx.run_id == run_id
    assert runtime_api.ctx.step_name == "step_a"


# ---------------------------------------------------------------------------
# Regression tests for code review findings
# ---------------------------------------------------------------------------


def test_load_corrupt_json_wraps_in_execution_error(
    paths: StoragePaths,
    run_id: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Bug 2: load() should wrap deserialization errors in ExecutionError."""
    input_dir = paths.artefact_version_dir("bad_json", run_id)
    input_dir.mkdir(parents=True, exist_ok=True)
    input_file = input_dir / "data.json"
    input_file.write_text("{invalid json}", encoding="utf-8")

    sc = _make_step_context(paths, run_id, inputs={"bad_json": str(input_file)}, outputs=["result"])
    _setup_env(paths, sc, monkeypatch)

    from orchetto.runtime_api import load

    with pytest.raises(ExecutionError, match="Failed to read artefact"):
        load("bad_json")


def test_load_corrupt_txt_wraps_in_execution_error(
    paths: StoragePaths,
    run_id: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Bug 2: load() should wrap UnicodeDecodeError in ExecutionError."""
    input_dir = paths.artefact_version_dir("bad_txt", run_id)
    input_dir.mkdir(parents=True, exist_ok=True)
    input_file = input_dir / "data.txt"
    input_file.write_bytes(b"\xff\xfe invalid utf-8")

    sc = _make_step_context(paths, run_id, inputs={"bad_txt": str(input_file)}, outputs=["result"])
    _setup_env(paths, sc, monkeypatch)

    from orchetto.runtime_api import load

    with pytest.raises(ExecutionError, match="Failed to read artefact"):
        load("bad_txt")


def test_save_non_serializable_json_wraps_in_execution_error(
    paths: StoragePaths,
    run_id: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Bug 3: save() should wrap serialization errors in ExecutionError."""
    sc = _make_step_context(paths, run_id, outputs=["result"])
    _setup_env(paths, sc, monkeypatch)

    from orchetto.runtime_api import save

    # dict with a non-JSON-serializable value (set) — json.dump will raise TypeError
    with pytest.raises(ExecutionError, match="Failed to write artefact"):
        save("result", {"items": {1, 2, 3}})


def test_utc_now_iso_always_has_microseconds() -> None:
    """Bug 5: utc_now_iso should always include microseconds for correct sorting."""
    from orchetto.storage.paths import utc_now_iso

    ts = utc_now_iso()
    # Must contain a microseconds component (dot followed by 6 digits)
    parts = ts.split("+")
    assert "." in parts[0], f"Timestamp {ts!r} missing microseconds"
    fractional = parts[0].split(".")[1]
    assert len(fractional) == 6, (
        f"Timestamp {ts!r} has {len(fractional)} microsecond digits, expected 6"
    )


def test_utc_now_iso_sorts_correctly() -> None:
    """Bug 5: timestamps should sort lexicographically in chronological order."""
    from orchetto.storage.paths import utc_now_iso

    ts1 = utc_now_iso()
    ts2 = utc_now_iso()
    # Both should have fixed-width format so lexicographic sort == chronological
    assert len(ts1) == len(ts2), f"Timestamps have different lengths: {len(ts1)} vs {len(ts2)}"


def test_step_context_file_sanitizes_step_name(
    paths: StoragePaths,
    run_id: str,
) -> None:
    """Bug 6: step_context_file should sanitize step_name for filesystem safety."""
    from orchetto.runtime.context import step_context_file

    safe_path = step_context_file(paths, run_id, "normal_step")
    assert safe_path.name == "normal_step.json"

    # A step name with path separators should be sanitized
    risky_path = step_context_file(paths, run_id, "dir/sub")
    assert risky_path.name == "dir_sub.json"
    assert risky_path.parent == paths.context_dir(run_id)


# ---------------------------------------------------------------------------
# Regression tests for second code review
# ---------------------------------------------------------------------------


def test_save_atomic_no_partial_file_on_serialization_error(
    paths: StoragePaths,
    run_id: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Bug 1: a failed serialization must not leave a corrupt data file behind."""
    sc = _make_step_context(paths, run_id, outputs=["result"])
    _setup_env(paths, sc, monkeypatch)

    from orchetto.runtime_api import save

    # dict with a non-JSON-serializable value (set) — json.dump will raise TypeError
    with pytest.raises(ExecutionError, match="Failed to write artefact"):
        save("result", {"items": {1, 2, 3}})

    # No data.json should exist (atomic write via temp + os.replace)
    out_dir = paths.artefact_version_dir("result", run_id)
    assert not (out_dir / "data.json").exists()
    # No temp files should be left behind
    leftovers = list(out_dir.glob("*.tmp.*"))
    assert leftovers == []


def test_index_lock_creates_missing_indexes_dir(tmp_path: Path) -> None:
    """Bug 2: index_lock should create the parent directory if it doesn't exist."""
    from orchetto.storage.locking import index_lock

    # Point to a file in a non-existent directory
    index_file = tmp_path / "deeply" / "nested" / "missing" / "index.json"
    assert not index_file.parent.exists()

    # Should not raise
    with index_lock(index_file):
        assert index_file.parent.exists()


def test_save_wraps_register_artefact_error(
    paths: StoragePaths,
    run_id: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Bug 3: save() should wrap register_artefact failures in ExecutionError
    and clean up the data file on failure."""
    sc = _make_step_context(paths, run_id, outputs=["result"])
    _setup_env(paths, sc, monkeypatch)

    import orchetto.runtime_api.api as api_mod
    from orchetto.errors import StorageError
    from orchetto.runtime_api import save

    def _fail_register(p: object, r: object) -> object:
        raise StorageError("simulated collision")

    monkeypatch.setattr(api_mod, "register_artefact", _fail_register)

    with pytest.raises(ExecutionError, match="Failed to register artefact"):
        save("result", {"x": 1})

    # Data file should be cleaned up after failed registration
    out_dir = paths.artefact_version_dir("result", run_id)
    assert not (out_dir / "data.json").exists()


def test_save_cleans_stale_files_on_format_change(
    paths: StoragePaths,
    run_id: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Bug 4: changing format between saves should not orphan old data files."""
    sc = _make_step_context(paths, run_id, outputs=["result"])
    _setup_env(paths, sc, monkeypatch)

    from orchetto.runtime_api import save

    # Save as JSON (default for dict)
    save("result", {"x": 1})
    out_dir = paths.artefact_version_dir("result", run_id)
    assert (out_dir / "data.json").exists()

    # Save as txt (explicit format)
    save("result", "hello", format="txt")
    assert (out_dir / "data.txt").exists()
    # Old data.json should be cleaned up
    assert not (out_dir / "data.json").exists()

    # Save as bin
    save("result", b"raw", format="bin")
    assert (out_dir / "data.bin").exists()
    assert not (out_dir / "data.txt").exists()


def test_ctx_reset_clears_cache(
    paths: StoragePaths,
    run_id: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Design: ctx.reset() should clear the cached context."""
    sc = _make_step_context(paths, run_id, outputs=["result"])
    _setup_env(paths, sc, monkeypatch)

    import orchetto.runtime_api.api as api_mod

    # Access to cache
    assert api_mod.ctx.run_id == run_id
    assert api_mod.ctx._cached is not None

    # Reset
    api_mod.ctx.reset()
    assert api_mod.ctx._cached is None

    # Re-access loads again
    assert api_mod.ctx.run_id == run_id
    assert api_mod.ctx._cached is not None
