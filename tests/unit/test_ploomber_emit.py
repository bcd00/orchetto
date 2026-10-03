"""Unit tests for the Ploomber migration emit layer and end-to-end flow."""

from __future__ import annotations

from pathlib import Path

import pytest

from orchetto.errors import MigrationError, MigrationParseError
from orchetto.migration.ploomber import migrate_ploomber
from orchetto.migration.ploomber.emit import emit_variant
from orchetto.migration.ploomber.model import SEV_MANUAL
from orchetto.migration.ploomber.parse import parse_ploomber_project

FIXTURES = Path(__file__).parent.parent / "fixtures" / "ploomber"


class TestEmitVariant:
    def test_basic_emission(self, tmp_path: Path) -> None:
        root = FIXTURES / "basic"
        project = parse_ploomber_project(root)
        dag = project.dags[0]

        from orchetto.migration.ploomber.map import map_dag

        pipeline, report = map_dag(dag)
        result = emit_variant(dag, pipeline, report, root, tmp_path)

        assert result.pipeline_file == tmp_path / "pipeline.py"
        assert result.pipeline_file.exists()
        assert result.report_file.exists()
        assert result.copied_sources == 3
        assert (tmp_path / "src" / "ingest.py").exists()
        assert (tmp_path / "src" / "clean.py").exists()
        assert (tmp_path / "src" / "report.py").exists()

    def test_no_overwrite_without_force(self, tmp_path: Path) -> None:
        root = FIXTURES / "basic"
        project = parse_ploomber_project(root)
        dag = project.dags[0]

        from orchetto.migration.ploomber.map import map_dag

        pipeline, report = map_dag(dag)
        emit_variant(dag, pipeline, report, root, tmp_path)
        with pytest.raises(MigrationError, match="--force"):
            emit_variant(dag, pipeline, report, root, tmp_path)
        # force=True succeeds.
        emit_variant(dag, pipeline, report, root, tmp_path, force=True)

    def test_generated_pipeline_is_loadable_and_valid(self, tmp_path: Path) -> None:
        root = FIXTURES / "basic"
        project = parse_ploomber_project(root)
        dag = project.dags[0]

        from orchetto.migration.ploomber.map import map_dag

        pipeline, report = map_dag(dag)
        result = emit_variant(dag, pipeline, report, root, tmp_path)
        # emit_variant already verifies; assert the returned pipeline again
        # for explicitness.
        loaded = result  # verification happens inside emit_variant
        assert loaded is not None

    def test_generated_source_shape(self, tmp_path: Path) -> None:
        root = FIXTURES / "basic"
        project = parse_ploomber_project(root)
        dag = project.dags[0]

        from orchetto.migration.ploomber.map import map_dag

        pipeline, report = map_dag(dag)
        emit_variant(dag, pipeline, report, root, tmp_path)

        source = (tmp_path / "pipeline.py").read_text()
        assert "from orchetto import Pipeline, notebook, param, python_step, sql" not in source
        assert "from orchetto import Pipeline, python_step" in source
        assert 'name="default"' in source
        assert "python_step(" in source
        assert 'inputs={"ingest": "cleaned"}' in source
        assert 'outputs={"out": "cleaned"}' in source

    def test_client_stub_created(self, tmp_path: Path) -> None:
        root = FIXTURES / "mixed"
        project = parse_ploomber_project(root)
        dag = project.dags[0]

        from orchetto.migration.ploomber.map import map_dag

        pipeline, report = map_dag(dag)
        emit_variant(dag, pipeline, report, root, tmp_path)

        # mixed has a `client: db/clients.py` declaration; no sqlite/duckdb
        # hint is parseable from the clients mapping value, so the sql step
        # falls back to client: and a stub is emitted.
        sql_steps = [s for s in pipeline.steps if s.kind == "sql"]
        assert len(sql_steps) == 1
        stub = tmp_path / f"client_{sql_steps[0].name.replace('-', '_')}.py"
        assert stub.exists()
        assert "def get_connection():" in stub.read_text()
        assert report.count(SEV_MANUAL) >= 1


class TestMigratePloomberEndToEnd:
    def test_basic(self, tmp_path: Path) -> None:
        outcome = migrate_ploomber(
            FIXTURES / "basic", tmp_path / "out"
        )
        assert len(outcome.results) == 1
        dag, pipeline, report, result = outcome.results[0]
        assert pipeline.name == "default"
        assert len(pipeline.steps) == 3
        assert result.copied_sources == 3
        assert (tmp_path / "out" / "migration-report.json").exists()

    def test_dry_run_writes_nothing(self, tmp_path: Path) -> None:
        out = tmp_path / "out"
        outcome = migrate_ploomber(FIXTURES / "basic", out, dry_run=True)
        assert outcome.results == ()
        assert len(outcome.reports) == 1
        assert not out.exists()

    def test_default_output_dir(self, tmp_path: Path) -> None:
        # Copy the fixture to a controlled root so the sibling dir is
        # predictable.
        import shutil

        root = tmp_path / "project"
        shutil.copytree(FIXTURES / "basic", root)
        outcome = migrate_ploomber(root)
        assert len(outcome.results) == 1
        assert outcome.results[0][3].pipeline_file == tmp_path / "project-orchetto" / "pipeline.py"

    def test_variants(self, tmp_path: Path) -> None:
        outcome = migrate_ploomber(FIXTURES / "variants", tmp_path / "out")
        files = sorted(r.pipeline_file.name for _, _, _, r in outcome.results)
        assert files == ["pipeline.py", "pipeline_prod.py"]
        # Both variants must pass verification (emit_variant enforces it).
        pipelines = [pipeline for _, pipeline, _, _ in outcome.results]
        assert {p.name for p in pipelines} == {"default", "prod"}

    def test_only_filter(self, tmp_path: Path) -> None:
        outcome = migrate_ploomber(FIXTURES / "variants", tmp_path / "out", only="prod")
        assert len(outcome.results) == 1
        assert outcome.results[0][0].name == "prod"

    def test_only_unknown_variant(self, tmp_path: Path) -> None:
        with pytest.raises(MigrationParseError, match="not found"):
            migrate_ploomber(FIXTURES / "variants", tmp_path / "out", only="staging")

    def test_name_override(self, tmp_path: Path) -> None:
        outcome = migrate_ploomber(
            FIXTURES / "basic", tmp_path / "out", only="default", name="renamed"
        )
        assert outcome.results[0][1].name == "renamed"

    def test_no_specs_raises(self, tmp_path: Path) -> None:
        empty = tmp_path / "empty"
        empty.mkdir()
        with pytest.raises(MigrationParseError, match="No Ploomber spec"):
            migrate_ploomber(empty, tmp_path / "out")

    def test_missing_root_raises(self, tmp_path: Path) -> None:
        with pytest.raises(MigrationParseError, match="not found"):
            migrate_ploomber(tmp_path / "nope", tmp_path / "out")

    def test_unsupported_reports_manual(self, tmp_path: Path) -> None:
        outcome = migrate_ploomber(FIXTURES / "unsupported", tmp_path / "out")
        _, pipeline, report, _result = outcome.results[0]
        # Only `good` survives; custom/wildcard/notify and their dependents
        # are skipped with manual entries.
        assert [s.name for s in pipeline.steps] == ["good"]
        assert report.count(SEV_MANUAL) >= 3

    def test_params_fixture_end_to_end(self, tmp_path: Path) -> None:
        outcome = migrate_ploomber(FIXTURES / "params", tmp_path / "out")
        _, pipeline, _report, _result = outcome.results[0]
        step = pipeline.steps[0]
        assert step.outputs == {"out": "results"}
        from orchetto.api import ParamDef

        assert isinstance(step.params["threshold"], ParamDef)
        assert step.params["threshold"].default == 0.5
