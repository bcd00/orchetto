"""Unit tests for the Ploomber migration mapping layer (pure functions)."""

from __future__ import annotations

from typing import Any

from orchetto.api import ParamDef
from orchetto.migration.ploomber.map import (
    map_dag,
    slugify_asset_name,
    slugify_step_name,
)
from orchetto.migration.ploomber.model import (
    SEV_MANUAL,
    SEV_WARN,
    PloomberDAG,
    PloomberTask,
)


def make_task(name: str, **kwargs: Any) -> PloomberTask:
    """Build a PloomberTask with sensible defaults."""
    kwargs.setdefault("name", name)
    kwargs.setdefault("specifier", "pipeline.yaml")
    return PloomberTask(**kwargs)


def make_dag(tasks: list[PloomberTask], **kwargs: Any) -> PloomberDAG:
    kwargs.setdefault("name", "default")
    kwargs.setdefault("spec_file", "pipeline.yaml")
    return PloomberDAG(tasks=tuple(tasks), **kwargs)


class TestSlugify:
    def test_step_name(self) -> None:
        assert slugify_step_name("default") == "default"
        assert slugify_step_name("my pipeline") == "my-pipeline"

    def test_asset_name_from_product(self) -> None:
        assert slugify_asset_name("out/data/cleaned.csv", "clean", "out") == "cleaned"
        assert slugify_asset_name("out/data.cleaned.parquet", "clean", "out") == "data.cleaned"
        assert slugify_asset_name("summary.csv", "r", "out") == "summary"

    def test_asset_name_deterministic(self) -> None:
        first = slugify_asset_name("out/dir1/cleaned.csv", "a", "out")
        second = slugify_asset_name("out/dir2/cleaned.csv", "b", "out")
        assert first == second  # collisions are the namer's job

    def test_asset_name_empty_fallback(self) -> None:
        assert slugify_asset_name("", "task", "out") == "task-out"


class TestMapDagKinds:
    def test_python_script_tasks(self) -> None:
        dag = make_dag(
            [
                make_task("ingest", source="src/ingest.py", products=(("out", "out/cleaned.csv"),)),
                make_task(
                    "clean",
                    source="src/clean.py",
                    products=(("out", "out/features.parquet"),),
                    upstream=(("ingest", None),),
                ),
            ]
        )
        pipeline, report = map_dag(dag)
        assert len(pipeline.steps) == 2
        assert report.count(SEV_MANUAL) == 0

        clean = pipeline.steps[1]
        assert clean.kind == "python"
        assert clean.source == "src/clean.py"
        # Port names are upstream task names (§V.2).
        assert clean.inputs == {"ingest": "cleaned"}
        assert clean.outputs == {"out": "features"}

    def test_notebook_sub_products(self) -> None:
        dag = make_dag(
            [
                make_task(
                    "fetch",
                    task_class="NotebookRunner",
                    source="notebooks/fetch.ipynb",
                    products=(("nb", "out/nb/fetch.ipynb"), ("data", "out/data/fetched.csv")),
                ),
                make_task(
                    "analyze",
                    task_class="NotebookRunner",
                    source="notebooks/analyze.pct.py",
                    products=(("out", "out/nb/analyze.ipynb"),),
                    upstream=(("fetch", "data"),),
                ),
            ]
        )
        pipeline, report = map_dag(dag)
        assert len(pipeline.steps) == 2
        assert report.count(SEV_MANUAL) == 0
        fetch, analyze = pipeline.steps
        assert fetch.kind == "notebook"
        assert set(fetch.outputs.values()) == {"fetch", "fetched"}
        # product_key selection wires the *data* sub-product.
        assert analyze.inputs == {"fetch": "fetched"}

    def test_bash_and_sql_and_callable(self) -> None:
        dag = make_dag(
            [
                make_task(
                    "ingest",
                    task_class="ShellScript",
                    source="scripts/ingest.sh",
                    products=(("out", "out/raw.csv"),),
                ),
                make_task(
                    "transform",
                    task_class="SQLScript",
                    source="sql/transform.sql",
                    products=(("out", "out/transformed"),),
                    upstream=(("ingest", None),),
                ),
                make_task(
                    "aggregate",
                    task_class="PythonCallable",
                    source="tasks.aggregate:aggregate",
                    products=(("out", "out/aggregate.csv"),),
                    upstream=(("transform", None),),
                ),
            ]
        )
        pipeline, _report = map_dag(dag)
        ingest, transform, aggregate = pipeline.steps
        assert ingest.kind == "bash"
        assert ingest.source == "scripts/ingest.sh"
        assert transform.kind == "sql"
        assert transform.source == "sql/transform.sql"
        assert transform.connection == "client:"  # no client hints in dag
        assert aggregate.kind == "python"
        assert aggregate.callable == "tasks.aggregate:aggregate"
        assert aggregate.source is None

    def test_sql_connection_inference(self) -> None:
        dag = make_dag(
            [
                make_task(
                    "t",
                    task_class="SQLScript",
                    source="sql/x.sql",
                    products=(("out", "out/x"),),
                )
            ],
            clients={"SQLiteClient": "db/clients.py"},
        )
        pipeline, _report = map_dag(dag)
        assert pipeline.steps[0].connection == "sqlite:"

    def test_sql_connection_duckdb(self) -> None:
        dag = make_dag(
            [
                make_task(
                    "t",
                    task_class="SQLScript",
                    source="sql/x.sql",
                    products=(("out", "out/x"),),
                )
            ],
            clients={"DuckDBClient": "db/duck.py"},
        )
        pipeline, _report = map_dag(dag)
        assert pipeline.steps[0].connection == "duckdb:"

    def test_extension_inference_without_class(self) -> None:
        dag = make_dag(
            [
                make_task("sh", source="scripts/run.sh", products=(("out", "out/a.csv"),)),
                make_task("sql", source="sql/run.sql", products=(("out", "out/b"),)),
                make_task("nb", source="nb/run.ipynb", products=(("out", "out/c.ipynb"),)),
            ]
        )
        pipeline, report = map_dag(dag)
        kinds = {s.name: s.kind for s in pipeline.steps}
        assert kinds == {"sh": "bash", "sql": "sql", "nb": "notebook"}
        # Only the sql task lacks client hints → one manual connection entry.
        assert report.count(SEV_MANUAL) == 1
        assert any(e.code == "sql-connection" for e in report.entries)


class TestMapDagParams:
    def test_typed_params(self) -> None:
        dag = make_dag(
            [
                make_task(
                    "etl",
                    source="scripts/etl.py",
                    products=(("out", "out/results.csv"),),
                    params={"threshold": 0.5, "name": "world", "retries": 3, "strict": True},
                )
            ]
        )
        pipeline, _report = map_dag(dag)
        params = pipeline.steps[0].params
        assert isinstance(params["threshold"], ParamDef)
        assert params["threshold"].type == "float"
        assert isinstance(params["name"], ParamDef)
        assert params["name"].type == "string"
        assert isinstance(params["retries"], ParamDef)
        assert params["retries"].type == "int"
        assert isinstance(params["strict"], ParamDef)
        assert params["strict"].type == "bool"

    def test_non_scalar_params_kept_plain(self) -> None:
        dag = make_dag(
            [
                make_task(
                    "etl",
                    source="scripts/etl.py",
                    products=(("out", "out/r.csv"),),
                    params={"options": {"a": 1}},
                )
            ]
        )
        pipeline, _report = map_dag(dag)
        params = pipeline.steps[0].params
        assert params["options"] == {"a": 1}


class TestMapDagSkipping:
    def test_unknown_class_skips_transitively(self) -> None:
        dag = make_dag(
            [
                make_task("good", source="scripts/good.py", products=(("out", "out/good.csv"),)),
                make_task(
                    "custom",
                    task_class="SuperCustomTask",
                    source="scripts/custom.py",
                    products=(("out", "out/custom.csv"),),
                ),
                make_task(
                    "downstream",
                    source="scripts/downstream.py",
                    products=(("out", "out/down.csv"),),
                    upstream=(("custom", None),),
                ),
            ]
        )
        pipeline, report = map_dag(dag)
        assert [s.name for s in pipeline.steps] == ["good"]
        codes = {e.code for e in report.entries if e.severity == SEV_MANUAL}
        assert "unknown-class" in codes
        assert "transitively-skipped" in codes

    def test_email_skipped(self) -> None:
        dag = make_dag(
            [
                make_task("good", source="scripts/good.py", products=(("out", "out/good.csv"),)),
                make_task(
                    "notify",
                    task_class="Email",
                    upstream=(("good", None),),
                ),
            ]
        )
        pipeline, report = map_dag(dag)
        assert [s.name for s in pipeline.steps] == ["good"]
        assert any("Email" in e.message for e in report.entries)

    def test_wildcard_upstream_skipped(self) -> None:
        dag = make_dag(
            [
                make_task(
                    "wild",
                    source="scripts/wild.py",
                    products=(("out", "out/wild.csv"),),
                    upstream=(("{prefix}_*", None),),
                )
            ]
        )
        pipeline, report = map_dag(dag)
        assert pipeline.steps == ()
        assert any(e.code == "wildcard-upstream" for e in report.entries)

    def test_collision_suffixing(self) -> None:
        dag = make_dag(
            [
                make_task("a", source="scripts/a.py", products=(("out", "out/dir1/cleaned.csv"),)),
                make_task(
                    "b",
                    source="scripts/b.py",
                    products=(("out", "out/dir2/cleaned.csv"),),
                    upstream=(("a", None),),
                ),
            ]
        )
        pipeline, report = map_dag(dag)
        outputs = {s.name: s.outputs for s in pipeline.steps}
        assert outputs["a"]["out"] == "cleaned"
        assert outputs["b"]["out"] == "cleaned.2"
        assert report.count(SEV_WARN) == 1

    def test_missing_source_manual(self) -> None:
        dag = make_dag([make_task("mystery")])
        pipeline, report = map_dag(dag)
        assert pipeline.steps == ()
        assert any(e.code == "unknown-source" for e in report.entries)

    def test_pipeline_metadata(self) -> None:
        dag = make_dag(
            [make_task("t", source="s.py", products=(("out", "out/a.csv"),))],
            name="default",
            spec_file="pipeline.yaml",
        )
        pipeline, _report = map_dag(dag)
        assert pipeline.name == "default"
        assert pipeline.settings["migrated_from"] == "pipeline.yaml"
        assert pipeline.settings["migration"]["source"] == "ploomber"

    def test_name_override(self) -> None:
        dag = make_dag([make_task("t", source="s.py", products=(("out", "out/a.csv"),))])
        pipeline, _report = map_dag(dag, pipeline_name="my-pipeline")
        assert pipeline.name == "my-pipeline"

    def test_generated_pipeline_is_valid(self) -> None:
        from orchetto.model.defs import validate_pipeline_def

        dag = make_dag(
            [
                make_task("ingest", source="src/ingest.py", products=(("out", "out/cleaned.csv"),)),
                make_task(
                    "clean",
                    source="src/clean.py",
                    products=(("out", "out/features.parquet"),),
                    upstream=(("ingest", None),),
                ),
            ]
        )
        pipeline, _report = map_dag(dag)
        validate_pipeline_def(pipeline)
