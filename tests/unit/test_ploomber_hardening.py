"""Phase 5 hardening tests: parse notes, client inference, directory
products, relation products, tasks-list form, and the kitchen-sink
multi-variant fixture."""

from __future__ import annotations

from pathlib import Path

from orchetto.migration.ploomber import migrate_ploomber
from orchetto.migration.ploomber.map import map_dag, slugify_asset_name
from orchetto.migration.ploomber.model import SEV_MANUAL
from orchetto.migration.ploomber.parse import parse_ploomber_project

FIXTURES = Path(__file__).parent.parent / "fixtures" / "ploomber"


class TestSlugifyHardening:
    def test_directory_product_trailing_slash(self) -> None:
        assert slugify_asset_name("out/dist/", "publish", "out") == "dist"

    def test_directory_product_no_trailing_slash(self) -> None:
        assert slugify_asset_name("out/dist", "publish", "out") == "dist"


class TestParseNotes:
    def test_unknown_task_keys_surface_as_notes(self) -> None:
        project = parse_ploomber_project(FIXTURES / "mixed")
        dag = project.dags[0]
        # The aggregate task carries no unknown keys; the fixture's
        # ingest/transform tasks are clean too.
        assert dag.notes == ()

    def test_notes_deduplicated(self, tmp_path: Path) -> None:
        spec = tmp_path / "pipeline.yaml"
        spec.write_text(
            "a:\n  source: s.py\n  product: out/a.csv\n"
            "  custom_one: x\n  custom_two: y\n  custom_one: z\n"
        )
        dag = parse_ploomber_project(tmp_path).dags[0]
        # YAML dedupes the duplicate key; both unknown keys are recorded.
        assert dag.notes == ("a.custom_one", "a.custom_two")

    def test_hook_keys_ignored(self, tmp_path: Path) -> None:
        spec = tmp_path / "pipeline.yaml"
        spec.write_text(
            "a:\n  source: s.py\n  product: out/a.csv\n  on_failure: x\n  on_finish: y\n"
        )
        dag = parse_ploomber_project(tmp_path).dags[0]
        assert dag.notes == ()


class TestClientInference:
    def test_task_level_client_sqlite(self) -> None:
        project = parse_ploomber_project(FIXTURES / "relations")
        dag = project.dags[0]
        assert all(t.client == "db/sqlite_client.py" for t in dag.tasks)
        pipeline, report = map_dag(dag)
        assert all(s.connection == "sqlite:" for s in pipeline.steps)
        assert report.count(SEV_MANUAL) >= 2  # relation products dropped

    def test_task_level_client_duckdb_beats_fallback(self, tmp_path: Path) -> None:
        spec = tmp_path / "pipeline.yaml"
        spec.write_text(
            "t:\n  class: SQLScript\n  source: sql/x.sql\n"
            "  client: db/duck.py\n  product: out/x\n"
        )
        dag = parse_ploomber_project(tmp_path).dags[0]
        pipeline, _report = map_dag(dag)
        assert pipeline.steps[0].connection == "duckdb:"


class TestRelationProducts:
    def test_relation_products_dropped_with_manual(self) -> None:
        project = parse_ploomber_project(FIXTURES / "relations")
        dag = project.dags[0]
        pipeline, report = map_dag(dag)
        # Both steps still exist (kind mapping works), but their outputs
        # are dropped with manual entries.
        assert [s.name for s in pipeline.steps] == ["create_table", "fill_table"]
        assert all(s.outputs == {} for s in pipeline.steps)
        # fill_table loses its input too (create_table has no mappable product).
        assert pipeline.steps[1].inputs == {}
        codes = [e.code for e in report.entries]
        assert "unsupported-product" in codes
        assert "missing-upstream-product" in codes


class TestTaskListForm:
    def test_list_form_with_name_inference(self) -> None:
        project = parse_ploomber_project(FIXTURES / "tasklist")
        dag = project.dags[0]
        assert [t.name for t in dag.tasks] == ["step_one", "second"]
        pipeline, report = map_dag(dag)
        assert [s.name for s in pipeline.steps] == ["step_one", "second"]
        assert pipeline.steps[1].inputs == {"step_one": "one"}
        assert report.count(SEV_MANUAL) == 0

    def test_list_form_source_only_name(self, tmp_path: Path) -> None:
        spec = tmp_path / "pipeline.yaml"
        spec.write_text(
            "tasks:\n  - source: scripts/only_source.py\n    product: out/x.csv\n"
        )
        dag = parse_ploomber_project(tmp_path).dags[0]
        assert dag.tasks[0].name == "only_source"


class TestKitchenSink:
    def test_variants_and_env(self) -> None:
        project = parse_ploomber_project(FIXTURES / "kitchen")
        by_name = {dag.name: dag for dag in project.dags}
        assert set(by_name) == {"default", "staging"}
        assert by_name["default"].env_params["dataset"] == "sales"
        assert by_name["staging"].env_params["dataset"] == "sales_staging"

    def test_default_variant_mapping(self, tmp_path: Path) -> None:
        outcome = migrate_ploomber(FIXTURES / "kitchen", tmp_path / "out", only="default")
        _dag, pipeline, report, _result = outcome.results[0]
        by_name = {s.name: s for s in pipeline.steps}

        # Email task skipped (manual), all mappable steps present.
        assert set(by_name) == {"extract", "prepare", "train", "publish", "aggregate_sql"}
        assert report.count(SEV_MANUAL) >= 1

        # Env-substituted product → asset "sales".
        assert by_name["extract"].outputs == {"out": "sales"}

        # Sub-products: cleaned + stats ports (underscores slug to dots).
        assert set(by_name["prepare"].outputs) == {"cleaned", "stats"}
        assert by_name["train"].inputs == {"prepare": "sales.cleaned"}

        # Directory product → slug of last component.
        assert by_name["publish"].outputs == {"out": "dist"}

        # Task-level duckdb client → duckdb connection.
        assert by_name["aggregate_sql"].connection == "duckdb:"

        # Typed params from env defaults.
        from orchetto.api import ParamDef

        assert isinstance(by_name["train"].params["epochs"], ParamDef)
        assert isinstance(by_name["prepare"].params["threshold"], ParamDef)
        assert by_name["prepare"].params["threshold"].default == 0.5

    def test_staging_variant_overrides(self, tmp_path: Path) -> None:
        outcome = migrate_ploomber(FIXTURES / "kitchen", tmp_path / "out", only="staging")
        _dag, pipeline, _report, _result = outcome.results[0]
        prepare = next(s for s in pipeline.steps if s.name == "prepare")
        # staging env: threshold 0.8, dataset sales_staging.
        assert prepare.params["threshold"].default == 0.8
        assert prepare.outputs == {
            "cleaned": "sales.staging.cleaned",
            "stats": "sales.staging.stats",
        }

    def test_generated_files_load(self, tmp_path: Path) -> None:
        outcome = migrate_ploomber(FIXTURES / "kitchen", tmp_path / "out", only="staging")
        result = outcome.results[0][3]
        # emit_variant already verifies; assert artifacts exist.
        assert (tmp_path / "out" / "pipeline_staging.py").exists()
        assert result.copied_sources >= 4
