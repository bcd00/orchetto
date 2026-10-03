"""Unit tests for the Ploomber migration parse layer."""

from __future__ import annotations

from pathlib import Path

import pytest

from orchetto.errors import MigrationParseError
from orchetto.migration.ploomber.model import SEV_WARN
from orchetto.migration.ploomber.parse import (
    discover_spec_files,
    parse_ploomber_project,
    substitute_params,
)

FIXTURES = Path(__file__).parent.parent / "fixtures" / "ploomber"


class TestSubstituteParams:
    def test_resolves_refs(self) -> None:
        assert substitute_params("a/${name}/b", {"name": "x"}) == "a/x/b"

    def test_keeps_unresolvable(self) -> None:
        missing: list[str] = []
        result = substitute_params("a/${nope}/b", {}, report_missing=missing)
        assert result == "a/${nope}/b"
        assert missing == ["nope"]

    def test_walks_dicts_and_lists(self) -> None:
        params = {"a": "1", "b": "2"}
        result = substitute_params({"k": ["${a}", "${b}"]}, params)
        assert result == {"k": ["1", "2"]}

    def test_non_string_leaves_unchanged(self) -> None:
        assert substitute_params(42, {}) == 42
        assert substitute_params({"k": [1, None, True]}, {}) == {"k": [1, None, True]}


class TestDiscoverSpecFiles:
    def test_finds_default_and_variants(self) -> None:
        root = FIXTURES / "variants"
        specs = discover_spec_files(root)
        names = [p.name for p in specs]
        assert names == ["pipeline.yaml", "pipeline.prod.yaml"]

    def test_missing_root_raises(self) -> None:
        with pytest.raises(MigrationParseError):
            discover_spec_files(Path("/nonexistent/orchetto/fixture"))


class TestParseProject:
    def test_basic_project(self) -> None:
        project = parse_ploomber_project(FIXTURES / "basic")
        assert len(project.dags) == 1
        dag = project.dags[0]
        assert dag.name == "default"
        assert dag.spec_file == "pipeline.yaml"
        assert [t.name for t in dag.tasks] == ["ingest", "clean", "report"]
        ingest = dag.tasks[0]
        assert ingest.source == "src/ingest.py"
        assert ingest.products == (("out", "out/data/cleaned.csv"),)
        assert ingest.upstream == ()
        clean = dag.tasks[1]
        assert clean.upstream == (("ingest", None),)

    def test_notebook_project_subproducts(self) -> None:
        project = parse_ploomber_project(FIXTURES / "notebook")
        dag = project.dags[0]
        fetch = dag.tasks[0]
        assert fetch.task_class == "NotebookRunner"
        assert fetch.products == (
            ("nb", "out/notebooks/fetch.ipynb"),
            ("data", "out/data/fetched.csv"),
        )
        analyze = dag.tasks[1]
        assert analyze.upstream == (("fetch", None),)
        # .pct.py counts as a py:percent notebook source; class is declared.
        assert analyze.source == "notebooks/analyze.pct.py"

    def test_mixed_project_params(self) -> None:
        project = parse_ploomber_project(FIXTURES / "mixed")
        dag = project.dags[0]
        by_name = {t.name: t for t in dag.tasks}
        assert by_name["ingest"].task_class == "ShellScript"
        assert by_name["transform"].task_class == "SQLScript"
        assert by_name["aggregate"].task_class == "PythonCallable"
        assert by_name["aggregate"].params == {
            "threshold": 0.9,
            "label": "default",
            "retries": 3,
            "strict": False,
        }

    def test_params_substitution(self) -> None:
        project = parse_ploomber_project(FIXTURES / "params")
        dag = project.dags[0]
        task = dag.tasks[0]
        assert dag.env_params == {"threshold": 0.5, "name": "world", "out_name": "results"}
        # ${out_name} and ${threshold}/${name} resolved from env params.
        assert task.products == (("out", "out/results.csv"),)
        assert task.params == {"threshold": 0.5, "name": "world"}

    def test_variant_env_merge(self) -> None:
        project = parse_ploomber_project(FIXTURES / "variants")
        by_name = {dag.name: dag for dag in project.dags}
        assert set(by_name) == {"default", "prod"}
        assert by_name["default"].env_params["threshold"] == 0.5
        assert by_name["prod"].env_params["threshold"] == 0.95
        assert by_name["prod"].spec_file == "pipeline.prod.yaml"

    def test_missing_root(self) -> None:
        with pytest.raises(MigrationParseError, match="not found"):
            parse_ploomber_project("/nonexistent/orchetto")

    def test_no_specs(self, tmp_path: Path) -> None:
        project = parse_ploomber_project(tmp_path)
        assert project.dags == ()

    def test_reserved_root_keys_not_tasks(self) -> None:
        # The `config` root key is reserved and must not become a task.
        project = parse_ploomber_project(FIXTURES / "mixed")
        dag = project.dags[0]
        names = [t.name for t in dag.tasks]
        assert "config" not in names
        assert names == ["ingest", "transform", "aggregate"]


class TestReportModel:
    def test_report_counts_and_render(self) -> None:
        from orchetto.migration.ploomber.model import MigrationReport

        report = MigrationReport()
        report.add("info", "spec", "one")
        report.add("warn", "asset-collision", "two")
        report.add("manual", "unsupported-task", "three")
        assert report.count("info") == 1
        assert report.count("warn") == 1
        assert report.count("manual") == 1
        text = report.render_text()
        assert "[asset-collision]" in text
        assert "[unsupported-task]" in text

    def test_report_json(self, tmp_path: Path) -> None:
        import json

        from orchetto.migration.ploomber.model import MigrationReport

        report = MigrationReport()
        report.add(SEV_WARN, "asset-collision", "msg")
        path = tmp_path / "report.json"
        MigrationReport.write_json(path, report)
        payload = json.loads(path.read_text())
        assert payload["schema"] == "orchetto.migration-report/v1"
        assert payload["summary"]["warn"] == 1
        assert payload["entries"][0]["code"] == "asset-collision"
