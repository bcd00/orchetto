"""Unit tests for Phase 23: step execution cache."""

from __future__ import annotations

from pathlib import Path

import pytest

from orchetto.model.defs import ExternalAssetDef, PipelineDef, StepDef
from orchetto.runtime.cache import (
    StepCacheRecord,
    compute_step_fingerprint,
    load_cache_record,
    make_cache_check,
    make_input_check,
    save_cache_record,
)
from orchetto.storage import StoragePaths, setup_storage

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def paths(tmp_path: Path) -> StoragePaths:
    (tmp_path / "pyproject.toml").write_text("")
    return setup_storage(tmp_path)


def _step(
    name: str,
    inputs: dict[str, str] | None = None,
    outputs: dict[str, str] | None = None,
    params: dict[str, object] | None = None,
    command: str | None = None,
    source: str | None = None,
) -> StepDef:
    if command is not None:
        return StepDef(
            name=name,
            kind="bash",
            command=command,
            inputs=inputs or {},
            outputs=outputs or {},
            params=params or {},
        )
    if source is not None:
        return StepDef(
            name=name,
            kind="python",
            source=source,
            inputs=inputs or {},
            outputs=outputs or {},
            params=params or {},
        )
    return StepDef(
        name=name,
        kind="python",
        source=f"scripts/{name}.py",
        inputs=inputs or {},
        outputs=outputs or {},
        params=params or {},
    )


def _simple_pipeline(tmp_path: Path) -> PipelineDef:
    scripts = tmp_path / "scripts"
    scripts.mkdir(exist_ok=True)
    (scripts / "a.py").write_text("print('a')")
    (scripts / "b.py").write_text("print('b')")
    return PipelineDef(
        name="simple",
        external_assets=(ExternalAssetDef(name="raw.x", uri="raw.parquet"),),
        steps=(
            _step("a", inputs={"raw": "raw.x"}, outputs={"o": "x.a"}),
            _step("b", inputs={"i": "x.a"}, outputs={"o": "x.b"}),
        ),
    )


# ---------------------------------------------------------------------------
# Fingerprint computation
# ---------------------------------------------------------------------------


class TestComputeStepFingerprint:
    def test_returns_hex_string(self, paths: StoragePaths, tmp_path: Path) -> None:
        pipeline = _simple_pipeline(tmp_path)
        ext_file = tmp_path / "raw.parquet"
        ext_file.write_text("data")
        external_map = {"raw.x": "raw.parquet"}
        step = pipeline.steps[0]
        fp = compute_step_fingerprint(step, {}, paths, external_map)
        assert fp is not None
        assert len(fp) == 64
        assert all(c in "0123456789abcdef" for c in fp)

    def test_none_when_external_file_missing(self, paths: StoragePaths, tmp_path: Path) -> None:
        pipeline = _simple_pipeline(tmp_path)
        external_map = {"raw.x": "raw.parquet"}
        step = pipeline.steps[0]
        fp = compute_step_fingerprint(step, {}, paths, external_map)
        assert fp is None

    def test_none_when_produced_asset_missing(self, paths: StoragePaths, tmp_path: Path) -> None:
        pipeline = _simple_pipeline(tmp_path)
        ext_file = tmp_path / "raw.parquet"
        ext_file.write_text("data")
        external_map = {"raw.x": "raw.parquet"}
        step_b = pipeline.steps[1]
        fp = compute_step_fingerprint(step_b, {}, paths, external_map)
        assert fp is None

    def test_different_source_different_fingerprint(
        self, paths: StoragePaths, tmp_path: Path
    ) -> None:
        ext_file = tmp_path / "raw.parquet"
        ext_file.write_text("data")
        external_map = {"raw.x": "raw.parquet"}
        scripts = tmp_path / "scripts"
        scripts.mkdir(exist_ok=True)
        (scripts / "a.py").write_text("print('a')")
        (scripts / "b.py").write_text("print('b')")
        step1 = _step("a", inputs={"raw": "raw.x"}, outputs={"o": "x.a"}, source="scripts/a.py")
        step2 = _step("a", inputs={"raw": "raw.x"}, outputs={"o": "x.a"}, source="scripts/b.py")
        fp1 = compute_step_fingerprint(step1, {}, paths, external_map)
        fp2 = compute_step_fingerprint(step2, {}, paths, external_map)
        assert fp1 is not None
        assert fp2 is not None
        assert fp1 != fp2

    def test_different_params_different_fingerprint(
        self, paths: StoragePaths, tmp_path: Path
    ) -> None:
        ext_file = tmp_path / "raw.parquet"
        ext_file.write_text("data")
        external_map = {"raw.x": "raw.parquet"}
        scripts = tmp_path / "scripts"
        scripts.mkdir(exist_ok=True)
        (scripts / "a.py").write_text("print('a')")
        step = _step(
            "a",
            inputs={"raw": "raw.x"},
            outputs={"o": "x.a"},
            params={"threshold": None},
            source="scripts/a.py",
        )
        fp1 = compute_step_fingerprint(step, {"threshold": 10}, paths, external_map)
        fp2 = compute_step_fingerprint(step, {"threshold": 20}, paths, external_map)
        assert fp1 is not None
        assert fp2 is not None
        assert fp1 != fp2

    def test_unrelated_params_do_not_change_fingerprint(
        self, paths: StoragePaths, tmp_path: Path
    ) -> None:
        ext_file = tmp_path / "raw.parquet"
        ext_file.write_text("data")
        external_map = {"raw.x": "raw.parquet"}
        scripts = tmp_path / "scripts"
        scripts.mkdir(exist_ok=True)
        (scripts / "a.py").write_text("print('a')")
        step = _step(
            "a",
            inputs={"raw": "raw.x"},
            outputs={"o": "x.a"},
            params={"threshold": None},
            source="scripts/a.py",
        )
        fp1 = compute_step_fingerprint(step, {"threshold": 10, "other": "x"}, paths, external_map)
        fp2 = compute_step_fingerprint(step, {"threshold": 10, "other": "y"}, paths, external_map)
        assert fp1 is not None
        assert fp2 is not None
        assert fp1 == fp2

    def test_command_based_step(self, paths: StoragePaths, tmp_path: Path) -> None:
        ext_file = tmp_path / "raw.parquet"
        ext_file.write_text("data")
        external_map = {"raw.x": "raw.parquet"}
        step = _step("a", inputs={"raw": "raw.x"}, outputs={"o": "x.a"}, command="echo hello")
        fp = compute_step_fingerprint(step, {}, paths, external_map)
        assert fp is not None
        assert len(fp) == 64

    def test_different_external_content_different_fingerprint(
        self, paths: StoragePaths, tmp_path: Path
    ) -> None:
        external_map = {"raw.x": "raw.parquet"}
        step = _step("a", inputs={"raw": "raw.x"}, outputs={"o": "x.a"}, command="echo hi")

        ext_file = tmp_path / "raw.parquet"
        ext_file.write_text("content_v1")
        fp1 = compute_step_fingerprint(step, {}, paths, external_map)

        ext_file.write_text("content_v2")
        fp2 = compute_step_fingerprint(step, {}, paths, external_map)
        assert fp1 is not None
        assert fp2 is not None
        assert fp1 != fp2

    def test_source_file_missing_returns_none(self, paths: StoragePaths, tmp_path: Path) -> None:
        """Bug 2: unreadable source file makes step uncacheable."""
        ext_file = tmp_path / "raw.parquet"
        ext_file.write_text("data")
        external_map = {"raw.x": "raw.parquet"}
        step = _step(
            "a",
            inputs={"raw": "raw.x"},
            outputs={"o": "x.a"},
            source="scripts/nonexistent.py",
        )
        fp = compute_step_fingerprint(step, {}, paths, external_map)
        assert fp is None

    def test_different_validators_different_fingerprint(
        self, paths: StoragePaths, tmp_path: Path
    ) -> None:
        """Bug 1: adding/modifying validators invalidates the cache."""
        from orchetto.validation.builtins import file_exists, not_null

        ext_file = tmp_path / "raw.parquet"
        ext_file.write_text("data")
        external_map = {"raw.x": "raw.parquet"}
        scripts = tmp_path / "scripts"
        scripts.mkdir(exist_ok=True)
        (scripts / "a.py").write_text("print('a')")

        step_no_val = _step(
            "a", inputs={"raw": "raw.x"}, outputs={"o": "x.a"}, source="scripts/a.py"
        )
        step_with_val = StepDef(
            name="a",
            kind="python",
            source="scripts/a.py",
            inputs={"raw": "raw.x"},
            outputs={"o": "x.a"},
            validators={"o": (file_exists(),)},
        )
        step_diff_val = StepDef(
            name="a",
            kind="python",
            source="scripts/a.py",
            inputs={"raw": "raw.x"},
            outputs={"o": "x.a"},
            validators={"o": (not_null(),)},
        )

        fp_no = compute_step_fingerprint(step_no_val, {}, paths, external_map)
        fp_with = compute_step_fingerprint(step_with_val, {}, paths, external_map)
        fp_diff = compute_step_fingerprint(step_diff_val, {}, paths, external_map)
        assert fp_no is not None
        assert fp_with is not None
        assert fp_diff is not None
        assert fp_no != fp_with
        assert fp_with != fp_diff

    def test_different_connection_different_fingerprint(
        self, paths: StoragePaths, tmp_path: Path
    ) -> None:
        """Regression test: changing the connection string invalidates the cache."""
        scripts = tmp_path / "scripts"
        scripts.mkdir(exist_ok=True)
        (scripts / "query.sql").write_text("SELECT 1;")

        step_conn1 = StepDef(
            name="a",
            kind="sql",
            source="scripts/query.sql",
            connection="sqlite:db1.db",
        )
        step_conn2 = StepDef(
            name="a",
            kind="sql",
            source="scripts/query.sql",
            connection="sqlite:db2.db",
        )
        step_no_conn = StepDef(
            name="a",
            kind="sql",
            source="scripts/query.sql",
        )

        fp1 = compute_step_fingerprint(step_conn1, {}, paths, {})
        fp2 = compute_step_fingerprint(step_conn2, {}, paths, {})
        fp_none = compute_step_fingerprint(step_no_conn, {}, paths, {})
        assert fp1 is not None
        assert fp2 is not None
        assert fp_none is not None
        assert fp1 != fp2
        assert fp1 != fp_none


# ---------------------------------------------------------------------------
# Cache record persistence
# ---------------------------------------------------------------------------


class TestCacheRecordPersistence:
    def test_save_and_load(self, paths: StoragePaths) -> None:
        record = StepCacheRecord(
            step_name="my_step",
            fingerprint="abc123",
            run_id="run-001",
            output_artefacts={"x.a": "run-001"},
            created_at="2024-01-01T00:00:00Z",
        )
        save_cache_record(paths, record)

        loaded = load_cache_record(paths, "my_step")
        assert loaded is not None
        assert loaded.step_name == "my_step"
        assert loaded.fingerprint == "abc123"
        assert loaded.run_id == "run-001"
        assert loaded.output_artefacts == {"x.a": "run-001"}
        assert loaded.created_at == "2024-01-01T00:00:00Z"

    def test_load_nonexistent_returns_none(self, paths: StoragePaths) -> None:
        assert load_cache_record(paths, "nonexistent") is None

    def test_load_corrupt_returns_none(self, paths: StoragePaths) -> None:
        from orchetto.runtime.cache import _cache_file

        cache_file = _cache_file(paths, "bad_step")
        cache_file.parent.mkdir(parents=True, exist_ok=True)
        cache_file.write_text("not valid json")
        assert load_cache_record(paths, "bad_step") is None

    def test_save_creates_directory(self, paths: StoragePaths) -> None:
        from orchetto.runtime.cache import _cache_file

        record = StepCacheRecord(
            step_name="new_step",
            fingerprint="def456",
            run_id="run-002",
        )
        save_cache_record(paths, record)
        assert _cache_file(paths, "new_step").exists()

    def test_save_overwrites_existing(self, paths: StoragePaths) -> None:
        record1 = StepCacheRecord(
            step_name="step_a",
            fingerprint="old",
            run_id="run-001",
        )
        save_cache_record(paths, record1)

        record2 = StepCacheRecord(
            step_name="step_a",
            fingerprint="new",
            run_id="run-002",
        )
        save_cache_record(paths, record2)

        loaded = load_cache_record(paths, "step_a")
        assert loaded is not None
        assert loaded.fingerprint == "new"
        assert loaded.run_id == "run-002"

    def test_no_collision_between_normalised_names(self, paths: StoragePaths) -> None:
        """Bug 3: step names that normalise to the same string must not collide."""
        record1 = StepCacheRecord(
            step_name="step:a",
            fingerprint="fp1",
            run_id="run-001",
        )
        record2 = StepCacheRecord(
            step_name="step_a",
            fingerprint="fp2",
            run_id="run-002",
        )
        save_cache_record(paths, record1)
        save_cache_record(paths, record2)

        loaded1 = load_cache_record(paths, "step:a")
        loaded2 = load_cache_record(paths, "step_a")
        assert loaded1 is not None
        assert loaded2 is not None
        assert loaded1.fingerprint == "fp1"
        assert loaded2.fingerprint == "fp2"
        assert loaded1.run_id == "run-001"
        assert loaded2.run_id == "run-002"


# ---------------------------------------------------------------------------
# make_cache_check
# ---------------------------------------------------------------------------


class TestMakeCacheCheck:
    def test_cache_hit_when_record_matches(self, paths: StoragePaths, tmp_path: Path) -> None:
        pipeline = _simple_pipeline(tmp_path)
        ext_file = tmp_path / "raw.parquet"
        ext_file.write_text("data")
        external_map = {"raw.x": "raw.parquet"}

        from orchetto.graph.builder import build_graphs

        step_graph, _ = build_graphs(pipeline)

        step_a = pipeline.steps[0]
        fp = compute_step_fingerprint(step_a, {}, paths, external_map)
        assert fp is not None
        save_cache_record(
            paths,
            StepCacheRecord(step_name="a", fingerprint=fp, run_id="run-prev"),
        )

        check = make_cache_check(paths, pipeline, step_graph, {})
        assert check("a") is True

    def test_cache_miss_when_no_record(self, paths: StoragePaths, tmp_path: Path) -> None:
        pipeline = _simple_pipeline(tmp_path)
        ext_file = tmp_path / "raw.parquet"
        ext_file.write_text("data")

        from orchetto.graph.builder import build_graphs

        step_graph, _ = build_graphs(pipeline)

        check = make_cache_check(paths, pipeline, step_graph, {})
        assert check("a") is False

    def test_cache_miss_when_fingerprint_differs(self, paths: StoragePaths, tmp_path: Path) -> None:
        pipeline = _simple_pipeline(tmp_path)
        ext_file = tmp_path / "raw.parquet"
        ext_file.write_text("data")

        from orchetto.graph.builder import build_graphs

        step_graph, _ = build_graphs(pipeline)

        save_cache_record(
            paths,
            StepCacheRecord(step_name="a", fingerprint="wrong", run_id="run-prev"),
        )

        check = make_cache_check(paths, pipeline, step_graph, {})
        assert check("a") is False

    def test_cache_miss_propagates_downstream(self, paths: StoragePaths, tmp_path: Path) -> None:
        pipeline = _simple_pipeline(tmp_path)
        ext_file = tmp_path / "raw.parquet"
        ext_file.write_text("data")
        external_map = {"raw.x": "raw.parquet"}

        from orchetto.graph.builder import build_graphs

        step_graph, _ = build_graphs(pipeline)

        step_a = pipeline.steps[0]
        fp_a = compute_step_fingerprint(step_a, {}, paths, external_map)
        assert fp_a is not None
        save_cache_record(
            paths,
            StepCacheRecord(step_name="a", fingerprint=fp_a, run_id="run-prev"),
        )

        check = make_cache_check(paths, pipeline, step_graph, {})

        assert check("a") is True
        assert check("b") is False

    def test_cache_hit_propagates_downstream_when_artefact_exists(
        self, paths: StoragePaths, tmp_path: Path
    ) -> None:
        pipeline = _simple_pipeline(tmp_path)
        ext_file = tmp_path / "raw.parquet"
        ext_file.write_text("data")
        external_map = {"raw.x": "raw.parquet"}

        from orchetto.graph.builder import build_graphs
        from orchetto.model.artefact import ArtefactRecord
        from orchetto.storage.artefacts import register_artefact

        step_graph, _ = build_graphs(pipeline)

        # Register the upstream artefact so step b's fingerprint can be computed.
        artefact_record = ArtefactRecord(
            asset_name="x.a",
            run_id="run-prev",
            producer_step="a",
            path=str(tmp_path / "x.a.parquet"),
            format="parquet",
        )
        register_artefact(paths, artefact_record)
        (tmp_path / "x.a.parquet").write_text("artefact content")

        step_a = pipeline.steps[0]
        fp_a = compute_step_fingerprint(step_a, {}, paths, external_map)
        assert fp_a is not None
        save_cache_record(
            paths,
            StepCacheRecord(step_name="a", fingerprint=fp_a, run_id="run-prev"),
        )

        step_b = pipeline.steps[1]
        fp_b = compute_step_fingerprint(step_b, {}, paths, external_map)
        assert fp_b is not None
        save_cache_record(
            paths,
            StepCacheRecord(step_name="b", fingerprint=fp_b, run_id="run-prev"),
        )

        check = make_cache_check(paths, pipeline, step_graph, {})
        assert check("a") is True
        assert check("b") is True


# ---------------------------------------------------------------------------
# make_input_check (Phase 24: exclusive mode input verification)
# ---------------------------------------------------------------------------


class TestMakeInputCheck:
    def test_external_asset_missing_returns_false(
        self, paths: StoragePaths, tmp_path: Path
    ) -> None:
        pipeline = _simple_pipeline(tmp_path)
        check = make_input_check(paths, pipeline)
        # raw.parquet does not exist
        assert check("a") is False

    def test_external_asset_present_returns_true(self, paths: StoragePaths, tmp_path: Path) -> None:
        pipeline = _simple_pipeline(tmp_path)
        (tmp_path / "raw.parquet").write_text("data")
        check = make_input_check(paths, pipeline)
        assert check("a") is True

    def test_produced_asset_missing_returns_false(
        self, paths: StoragePaths, tmp_path: Path
    ) -> None:
        pipeline = _simple_pipeline(tmp_path)
        (tmp_path / "raw.parquet").write_text("data")
        check = make_input_check(paths, pipeline)
        # step b depends on x.a which has no registered version
        assert check("b") is False

    def test_produced_asset_present_returns_true(self, paths: StoragePaths, tmp_path: Path) -> None:
        pipeline = _simple_pipeline(tmp_path)
        (tmp_path / "raw.parquet").write_text("data")

        from orchetto.model.artefact import ArtefactRecord
        from orchetto.storage.artefacts import register_artefact

        register_artefact(
            paths,
            ArtefactRecord(
                asset_name="x.a",
                run_id="run-prev",
                producer_step="a",
                path=str(tmp_path / "x.a.parquet"),
                format="parquet",
            ),
        )
        (tmp_path / "x.a.parquet").write_text("content")

        check = make_input_check(paths, pipeline)
        assert check("b") is True

    def test_produced_asset_file_missing_returns_false(
        self, paths: StoragePaths, tmp_path: Path
    ) -> None:
        """Registry record exists but the file was deleted — should block."""
        pipeline = _simple_pipeline(tmp_path)
        (tmp_path / "raw.parquet").write_text("data")

        from orchetto.model.artefact import ArtefactRecord
        from orchetto.storage.artefacts import register_artefact

        register_artefact(
            paths,
            ArtefactRecord(
                asset_name="x.a",
                run_id="run-prev",
                producer_step="a",
                path=str(tmp_path / "x.a.parquet"),
                format="parquet",
            ),
        )
        # Deliberately do NOT create x.a.parquet on disk.

        check = make_input_check(paths, pipeline)
        assert check("b") is False

    def test_step_with_no_inputs_returns_true(self, paths: StoragePaths, tmp_path: Path) -> None:
        scripts = tmp_path / "scripts"
        scripts.mkdir(exist_ok=True)
        (scripts / "s.py").write_text("print('s')")
        pipeline = PipelineDef(
            name="no_inputs",
            steps=(_step("s", outputs={"o": "x.s"}),),
        )
        check = make_input_check(paths, pipeline)
        assert check("s") is True

    def test_unknown_step_returns_false(self, paths: StoragePaths, tmp_path: Path) -> None:
        pipeline = _simple_pipeline(tmp_path)
        check = make_input_check(paths, pipeline)
        assert check("nonexistent") is False
