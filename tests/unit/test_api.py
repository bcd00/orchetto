"""Unit tests for the public API constructors (Phase 2)."""

from __future__ import annotations

from typing import Any, cast

import pytest

from orchetto import (
    ParamDef,
    Pipeline,
    asset,
    bash,
    external,
    notebook,
    param,
    python_step,
    sql,
)
from orchetto.errors import DefinitionError
from orchetto.model.defs import (
    AssetDef,
    ExternalAssetDef,
    PipelineDef,
    StepDef,
    validate_pipeline_def,
    validate_step_def,
)


class _DummyValidator:
    name = "dummy"

    def validate(self, target: object) -> object:  # pragma: no cover
        raise NotImplementedError


# ---------------------------------------------------------------------------
# asset()
# ---------------------------------------------------------------------------


def test_asset_defaults() -> None:
    a = asset("customers.cleaned")
    assert isinstance(a, AssetDef)
    assert a.name == "customers.cleaned"
    assert a.kind == "data"
    assert a.format is None
    assert a.path_template is None
    assert a.metadata == {}


def test_asset_full() -> None:
    a = asset(
        "reports.monthly",
        kind="report",
        format="pdf",
        path_template="reports/{run_id}/monthly.pdf",
        metadata={"author": "alice"},
    )
    assert a.kind == "report"
    assert a.format == "pdf"
    assert a.metadata == {"author": "alice"}


def test_asset_is_frozen() -> None:
    a = asset("x")
    try:
        setattr(a, "name", "y")  # noqa: B010
    except Exception:
        pass
    else:
        raise AssertionError("asset() should return a frozen AssetDef")


# ---------------------------------------------------------------------------
# external()
# ---------------------------------------------------------------------------


def test_external_defaults() -> None:
    e = external("raw.data", "data/raw.parquet")
    assert isinstance(e, ExternalAssetDef)
    assert e.name == "raw.data"
    assert e.uri == "data/raw.parquet"
    assert e.kind == "external"
    assert e.validators == ()


def test_external_with_validators() -> None:
    v = _DummyValidator()
    e = external(
        "raw.data", "data/raw.parquet", kind="file", format="parquet", validators=cast(Any, [v])
    )
    assert e.kind == "file"
    assert isinstance(e.validators, tuple)
    assert len(e.validators) == 1


# ---------------------------------------------------------------------------
# notebook()
# ---------------------------------------------------------------------------


def test_notebook_basic() -> None:
    s = notebook("nb", "nb.ipynb")
    assert isinstance(s, StepDef)
    assert s.kind == "notebook"
    assert s.source == "nb.ipynb"
    assert s.inputs == {}
    assert s.outputs == {}


def test_notebook_with_ports() -> None:
    s = notebook("nb", "nb.ipynb", inputs={"raw": "raw.data"}, outputs={"cleaned": "data.cleaned"})
    assert s.inputs == {"raw": "raw.data"}
    assert s.outputs == {"cleaned": "data.cleaned"}


def test_notebook_with_asset_objects() -> None:
    raw = asset("raw.data")
    cleaned = asset("data.cleaned", format="parquet")
    s = notebook("nb", "nb.ipynb", inputs={"raw": raw}, outputs={"out": cleaned})
    assert s.inputs == {"raw": "raw.data"}
    assert s.outputs == {"out": "data.cleaned"}


def test_notebook_with_renders_and_tags() -> None:
    s = notebook(
        "nb", "nb.ipynb", renders=cast(Any, ["ipynb", "html"]), tags=cast(Any, ["etl", "daily"])
    )
    assert s.renders == ("ipynb", "html")
    assert s.tags == ("etl", "daily")


def test_notebook_validates() -> None:
    s = notebook("nb", "nb.ipynb")
    validate_step_def(s)


def test_notebook_py_source_validates() -> None:
    s = notebook("nb", "nb.py")
    validate_step_def(s)


# ---------------------------------------------------------------------------
# python_step()
# ---------------------------------------------------------------------------


def test_python_step_with_source() -> None:
    s = python_step("py", source="run.py")
    assert s.kind == "python"
    assert s.source == "run.py"
    assert s.callable is None


def test_python_step_with_callable() -> None:
    s = python_step("py", callable="mod:func")
    assert s.callable == "mod:func"
    assert s.source is None


def test_python_step_with_ports() -> None:
    s = python_step(
        "py", source="run.py", inputs={"raw": "raw.data"}, outputs={"cleaned": "data.cleaned"}
    )
    assert s.inputs == {"raw": "raw.data"}
    assert s.outputs == {"cleaned": "data.cleaned"}


def test_python_step_with_params() -> None:
    s = python_step(
        "py", source="run.py", params={"batch_size": 100, "threshold": param.float(default=0.5)}
    )
    assert s.params["batch_size"] == 100
    assert isinstance(s.params["threshold"], ParamDef)


def test_python_step_validates() -> None:
    s = python_step("py", source="run.py")
    validate_step_def(s)


def test_python_step_both_source_and_callable_raises() -> None:
    s = python_step("py", source="run.py", callable="mod:func")
    with pytest.raises(DefinitionError, match="exactly one"):
        validate_step_def(s)


# ---------------------------------------------------------------------------
# bash()
# ---------------------------------------------------------------------------


def test_bash_with_command() -> None:
    s = bash("sh", command="echo hello")
    assert s.kind == "bash"
    assert s.command == "echo hello"
    assert s.source is None


def test_bash_with_source() -> None:
    s = bash("sh", source="script.sh")
    assert s.source == "script.sh"
    assert s.command is None


def test_bash_with_ports() -> None:
    s = bash(
        "sh", command="echo hi", inputs={"in": "data.cleaned"}, outputs={"out": "data.published"}
    )
    assert s.inputs == {"in": "data.cleaned"}
    assert s.outputs == {"out": "data.published"}


def test_bash_validates() -> None:
    s = bash("sh", command="echo hi")
    validate_step_def(s)


# ---------------------------------------------------------------------------
# sql()
# ---------------------------------------------------------------------------


def test_sql_basic() -> None:
    s = sql("q", "query.sql", "duckdb://db")
    assert s.kind == "sql"
    assert s.source == "query.sql"
    assert s.connection == "duckdb://db"


def test_sql_with_ports() -> None:
    s = sql(
        "q",
        "query.sql",
        "duckdb://db",
        inputs={"src": "raw.data"},
        outputs={"result": "query.result"},
    )
    assert s.inputs == {"src": "raw.data"}
    assert s.outputs == {"result": "query.result"}


def test_sql_validates() -> None:
    s = sql("q", "query.sql", "duckdb://db")
    validate_step_def(s)


# ---------------------------------------------------------------------------
# Pipeline()
# ---------------------------------------------------------------------------


def test_pipeline_returns_pipeline_def() -> None:
    p = Pipeline(name="empty")
    assert isinstance(p, PipelineDef)
    assert p.name == "empty"
    assert p.steps == ()
    assert p.external_assets == ()
    assert p.settings == {}


def test_pipeline_with_steps_and_externals() -> None:
    p = Pipeline(
        name="demo",
        external_assets=[external("raw.data", "data/raw.parquet")],
        steps=[
            python_step(
                "clean",
                source="clean.py",
                inputs={"raw": "raw.data"},
                outputs={"cleaned": "data.cleaned"},
            ),
            bash(
                "publish",
                command="cp x y",
                inputs={"in": "data.cleaned"},
                outputs={"out": "data.published"},
            ),
        ],
    )
    assert isinstance(p, PipelineDef)
    assert len(p.steps) == 2
    assert len(p.external_assets) == 1
    assert isinstance(p.steps, tuple)
    assert isinstance(p.external_assets, tuple)


def test_pipeline_validates() -> None:
    p = Pipeline(
        name="demo",
        steps=[
            notebook("nb1", "nb1.ipynb", outputs={"out": "asset.a"}),
            notebook("nb2", "nb2.ipynb", outputs={"out": "asset.b"}),
        ],
    )
    validate_pipeline_def(p)


def test_pipeline_with_settings() -> None:
    p = Pipeline(name="p", settings={"timeout": 300})
    assert p.settings == {"timeout": 300}


# ---------------------------------------------------------------------------
# param helpers
# ---------------------------------------------------------------------------


def test_param_string() -> None:
    p = param.string(default="hello", description="A greeting")
    assert isinstance(p, ParamDef)
    assert p.type == "string"
    assert p.default == "hello"
    assert p.description == "A greeting"


def test_param_int() -> None:
    p = param.int(default=10)
    assert p.type == "int"
    assert p.default == 10


def test_param_float() -> None:
    p = param.float(default=0.5)
    assert p.type == "float"
    assert p.default == 0.5


def test_param_bool() -> None:
    p = param.bool(default=True)
    assert p.type == "bool"
    assert p.default is True


def test_param_defaults() -> None:
    assert param.string().default is None
    assert param.int().default is None
    assert param.float().default is None
    assert param.bool().default is None


def test_param_def_is_frozen() -> None:
    p = param.int(default=5)
    try:
        setattr(p, "default", 10)  # noqa: B010
    except Exception:
        pass
    else:
        raise AssertionError("ParamDef should be frozen")


# ---------------------------------------------------------------------------
# Input/output normalization
# ---------------------------------------------------------------------------


def test_inputs_as_single_string() -> None:
    s = python_step("py", source="run.py", inputs="raw.data")
    assert s.inputs == {"raw.data": "raw.data"}


def test_outputs_as_single_asset() -> None:
    a = asset("data.cleaned")
    s = python_step("py", source="run.py", outputs=a)
    assert s.outputs == {"data.cleaned": "data.cleaned"}


def test_inputs_as_list() -> None:
    s = python_step("py", source="run.py", inputs=["raw.a", "raw.b"])
    assert s.inputs == {"raw.a": "raw.a", "raw.b": "raw.b"}


def test_inputs_as_list_of_assets() -> None:
    a1 = asset("raw.a")
    a2 = asset("raw.b")
    s = python_step("py", source="run.py", inputs=[a1, a2])
    assert s.inputs == {"raw.a": "raw.a", "raw.b": "raw.b"}


def test_inputs_as_external_asset() -> None:
    ext = external("raw.data", "data.parquet")
    s = python_step("py", source="run.py", inputs={"raw": ext})
    assert s.inputs == {"raw": "raw.data"}


def test_inputs_invalid_type_raises() -> None:
    with pytest.raises(TypeError, match="got int"):
        python_step("py", source="run.py", inputs=123)  # type: ignore[arg-type, ty:invalid-argument-type]


# ---------------------------------------------------------------------------
# Public exports
# ---------------------------------------------------------------------------


def test_public_exports_importable() -> None:
    import orchetto

    for name in [
        "Pipeline",
        "asset",
        "external",
        "notebook",
        "python_step",
        "bash",
        "sql",
        "param",
    ]:
        assert hasattr(orchetto, name), f"orchetto should export {name}"
