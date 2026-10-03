"""Edge-case tests for the Ploomber migration parse layer (Phase 5
hardening): malformed YAML, product/upstream forms, and tasks-section
variants."""

from __future__ import annotations

from pathlib import Path

import pytest

from orchetto.errors import MigrationParseError
from orchetto.migration.ploomber.parse import parse_ploomber_project


def write_spec(tmp_path: Path, text: str) -> Path:
    spec = tmp_path / "pipeline.yaml"
    spec.write_text(text)
    return spec


class TestMalformedInputs:
    def test_invalid_yaml_raises(self, tmp_path: Path) -> None:
        write_spec(tmp_path, "a:\n  - broken: [unclosed")
        with pytest.raises(MigrationParseError, match="Invalid YAML"):
            parse_ploomber_project(tmp_path)

    def test_non_mapping_spec_raises(self, tmp_path: Path) -> None:
        write_spec(tmp_path, "- just\n- a\n- list\n")
        with pytest.raises(MigrationParseError, match="must contain a YAML mapping"):
            parse_ploomber_project(tmp_path)

    def test_non_mapping_env_raises(self, tmp_path: Path) -> None:
        (tmp_path / "env.yaml").write_text("- not\n- a mapping\n")
        write_spec(tmp_path, "a:\n  source: s.py\n  product: out/a.csv\n")
        with pytest.raises(MigrationParseError, match="env"):
            parse_ploomber_project(tmp_path)

    def test_empty_spec_is_empty_dag(self, tmp_path: Path) -> None:
        write_spec(tmp_path, "")
        project = parse_ploomber_project(tmp_path)
        assert len(project.dags) == 1
        assert project.dags[0].tasks == ()

    def test_invalid_yaml_in_profile_env(self, tmp_path: Path) -> None:
        (tmp_path / "env.default.yaml").write_text("{unclosed: [")
        write_spec(tmp_path, "a:\n  source: s.py\n  product: out/a.csv\n")
        with pytest.raises(MigrationParseError, match="env"):
            parse_ploomber_project(tmp_path)


class TestProductForms:
    def test_list_products(self, tmp_path: Path) -> None:
        write_spec(
            tmp_path,
            "a:\n  source: s.py\n  product:\n    - out/first.csv\n    - out/second.csv\n",
        )
        dag = parse_ploomber_project(tmp_path).dags[0]
        assert dag.tasks[0].products == (("out1", "out/first.csv"), ("out2", "out/second.csv"))

    def test_nested_dict_product_unsupported(self, tmp_path: Path) -> None:
        write_spec(
            tmp_path,
            "a:\n  source: s.py\n  product:\n    table:\n      schema: public\n      name: t\n",
        )
        dag = parse_ploomber_project(tmp_path).dags[0]
        assert dag.tasks[0].products == (("table", ""),)

    def test_scalar_product_unsupported(self, tmp_path: Path) -> None:
        write_spec(tmp_path, "a:\n  source: s.py\n  product: 42\n")
        dag = parse_ploomber_project(tmp_path).dags[0]
        assert dag.tasks[0].products == (("out", ""),)


class TestUpstreamForms:
    def test_string_upstream(self, tmp_path: Path) -> None:
        write_spec(
            tmp_path,
            "a:\n  source: s.py\n  product: out/a.csv\n"
            "b:\n  source: t.py\n  product: out/b.csv\n  upstream: a\n",
        )
        dag = parse_ploomber_project(tmp_path).dags[0]
        assert dag.tasks[1].upstream == (("a", None),)

    def test_dict_upstream_with_product_key(self, tmp_path: Path) -> None:
        write_spec(
            tmp_path,
            "a:\n  source: s.py\n  product:\n    data: out/data.csv\n"
            "b:\n  source: t.py\n  product: out/b.csv\n  upstream: {a: data}\n",
        )
        dag = parse_ploomber_project(tmp_path).dags[0]
        assert dag.tasks[1].upstream == (("a", "data"),)

    def test_list_dict_upstream_with_key_list(self, tmp_path: Path) -> None:
        write_spec(
            tmp_path,
            "a:\n  source: s.py\n  product:\n    data: out/data.csv\n    nb: out/nb.ipynb\n"
            "b:\n  source: t.py\n  product: out/b.csv\n  upstream:\n    - a: [data, nb]\n",
        )
        dag = parse_ploomber_project(tmp_path).dags[0]
        assert dag.tasks[1].upstream == (("a", "data"), ("a", "nb"))

    def test_substituted_upstream(self, tmp_path: Path) -> None:
        (tmp_path / "env.yaml").write_text("up: dep\n")
        write_spec(
            tmp_path,
            "dep:\n  source: s.py\n  product: out/a.csv\n"
            "b:\n  source: t.py\n  product: out/b.csv\n  upstream: ${up}\n",
        )
        dag = parse_ploomber_project(tmp_path).dags[0]
        assert dag.tasks[1].upstream == (("dep", None),)

    def test_unresolvable_upstream_left_literal(self, tmp_path: Path) -> None:
        write_spec(
            tmp_path,
            "b:\n  source: t.py\n  product: out/b.csv\n  upstream: ${missing}\n",
        )
        dag = parse_ploomber_project(tmp_path).dags[0]
        assert dag.tasks[0].upstream == (("${missing}", None),)
        assert "missing" in dag.notes


class TestTasksSectionVariants:
    def test_mapping_shorthand_source(self, tmp_path: Path) -> None:
        write_spec(tmp_path, "tasks:\n  a: src/a.py\n")
        dag = parse_ploomber_project(tmp_path).dags[0]
        assert dag.tasks[0].name == "a"
        assert dag.tasks[0].source == "src/a.py"

    def test_mapping_non_mapping_value_recorded(self, tmp_path: Path) -> None:
        write_spec(tmp_path, "tasks:\n  a: 42\n")
        dag = parse_ploomber_project(tmp_path).dags[0]
        assert dag.tasks == ()
        assert dag.notes == ("tasks[a]",)

    def test_list_non_mapping_recorded(self, tmp_path: Path) -> None:
        write_spec(tmp_path, "tasks:\n  - just_a_string\n")
        dag = parse_ploomber_project(tmp_path).dags[0]
        assert dag.tasks == ()
        assert "tasks[<non-mapping>]" in dag.notes

    def test_list_no_name_no_source_recorded(self, tmp_path: Path) -> None:
        write_spec(tmp_path, "tasks:\n  - product: out/x.csv\n")
        dag = parse_ploomber_project(tmp_path).dags[0]
        assert dag.tasks == ()
        assert "tasks[<no name>]" in dag.notes

    def test_inline_env_merge(self, tmp_path: Path) -> None:
        write_spec(
            tmp_path,
            "env:\n  threshold: 0.7\na:\n  source: s.py\n  product: out/x.csv\n"
            "  params:\n    threshold: ${threshold}\n",
        )
        dag = parse_ploomber_project(tmp_path).dags[0]
        assert dag.env_params["threshold"] == 0.7
        assert dag.tasks[0].params == {"threshold": 0.7}

    def test_clients_substituted(self, tmp_path: Path) -> None:
        (tmp_path / "env.yaml").write_text("db: my_db\n")
        write_spec(
            tmp_path,
            "clients:\n  DefaultSQLClient: db/${db}/client.py\n"
            "a:\n  class: SQLScript\n  source: s.sql\n  product: out/x\n",
        )
        dag = parse_ploomber_project(tmp_path).dags[0]
        assert dag.clients == {"DefaultSQLClient": "db/my_db/client.py"}


class TestParamEdgeCases:
    def test_unresolvable_param_reported_and_dropped(self, tmp_path: Path) -> None:
        write_spec(
            tmp_path,
            "a:\n  source: s.py\n  product: out/x.csv\n"
            "  params:\n    bad: ${nope}\n",
        )
        dag = parse_ploomber_project(tmp_path).dags[0]
        assert dag.tasks[0].params == {}
        assert any("a.params.bad" in n for n in dag.notes)
