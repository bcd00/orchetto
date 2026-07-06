"""Unit tests for StepDef construction and validation."""

from __future__ import annotations

from typing import Any, cast

import pytest

from orchetto.errors import DefinitionError
from orchetto.model.defs import (
    STEP_BASH,
    STEP_NOTEBOOK,
    STEP_PYTHON,
    STEP_SQL,
    StepDef,
    validate_step_def,
)


class _DummyValidator:
    name = "dummy"

    def validate(self, target: object) -> object:  # pragma: no cover
        raise NotImplementedError


# ---------------------------------------------------------------------------
# Construction
# ---------------------------------------------------------------------------


def test_step_def_defaults() -> None:
    s = StepDef(name="my_step", kind=STEP_PYTHON, source="scripts/run.py")
    assert s.source == "scripts/run.py"
    assert s.callable is None
    assert s.inputs == {}
    assert s.outputs == {}
    assert s.params == {}
    assert s.validators == {}
    assert s.renders == ()
    assert s.tags == ()


def test_step_def_normalises_list_to_tuple() -> None:
    s = StepDef(
        name="nb",
        kind=STEP_NOTEBOOK,
        source="nb.ipynb",
        renders=cast(Any, ["ipynb", "pdf"]),
        tags=cast(Any, ["etl", "daily"]),
    )
    assert s.renders == ("ipynb", "pdf")
    assert s.tags == ("etl", "daily")
    assert isinstance(s.renders, tuple)
    assert isinstance(s.tags, tuple)


def test_step_def_normalises_validators_to_tuple() -> None:
    v = _DummyValidator()
    s = StepDef(
        name="nb",
        kind=STEP_NOTEBOOK,
        source="nb.ipynb",
        validators=cast(Any, {"cleaned": [v]}),
    )
    assert isinstance(s.validators["cleaned"], tuple)


def test_step_def_is_frozen() -> None:
    s = StepDef(name="x", kind=STEP_PYTHON, source="x.py")
    try:
        setattr(s, "name", "y")  # noqa: B010
    except Exception:
        pass
    else:
        raise AssertionError("StepDef should be frozen")


# ---------------------------------------------------------------------------
# Validation: notebook
# ---------------------------------------------------------------------------


def test_notebook_requires_source() -> None:
    s = StepDef(name="nb", kind=STEP_NOTEBOOK)
    with pytest.raises(DefinitionError, match="requires 'source'"):
        validate_step_def(s)


def test_notebook_with_source_valid() -> None:
    s = StepDef(name="nb", kind=STEP_NOTEBOOK, source="nb.ipynb")
    validate_step_def(s)


def test_notebook_with_py_source_valid() -> None:
    s = StepDef(name="nb", kind=STEP_NOTEBOOK, source="nb.py")
    validate_step_def(s)


def test_notebook_with_md_source_valid() -> None:
    s = StepDef(name="nb", kind=STEP_NOTEBOOK, source="nb.md")
    validate_step_def(s)


def test_notebook_with_unsupported_extension_rejected() -> None:
    s = StepDef(name="nb", kind=STEP_NOTEBOOK, source="nb.json")
    with pytest.raises(DefinitionError, match="must be a notebook file"):
        validate_step_def(s)


# ---------------------------------------------------------------------------
# Validation: python
# ---------------------------------------------------------------------------


def test_python_step_source_only() -> None:
    s = StepDef(name="py", kind=STEP_PYTHON, source="run.py")
    validate_step_def(s)


def test_python_step_callable_only() -> None:
    s = StepDef(name="py", kind=STEP_PYTHON, callable="mod:func")
    validate_step_def(s)


def test_python_step_both_source_and_callable_rejected() -> None:
    s = StepDef(name="py", kind=STEP_PYTHON, source="run.py", callable="mod:func")
    with pytest.raises(DefinitionError, match="exactly one"):
        validate_step_def(s)


def test_python_step_neither_source_nor_callable_rejected() -> None:
    s = StepDef(name="py", kind=STEP_PYTHON)
    with pytest.raises(DefinitionError, match="exactly one"):
        validate_step_def(s)


# ---------------------------------------------------------------------------
# Validation: bash
# ---------------------------------------------------------------------------


def test_bash_command_only() -> None:
    s = StepDef(name="sh", kind=STEP_BASH, command="echo hello")
    validate_step_def(s)


def test_bash_source_only() -> None:
    s = StepDef(name="sh", kind=STEP_BASH, source="script.sh")
    validate_step_def(s)


def test_bash_both_rejected() -> None:
    s = StepDef(name="sh", kind=STEP_BASH, command="echo hi", source="script.sh")
    with pytest.raises(DefinitionError, match="exactly one"):
        validate_step_def(s)


def test_bash_neither_rejected() -> None:
    s = StepDef(name="sh", kind=STEP_BASH)
    with pytest.raises(DefinitionError, match="exactly one"):
        validate_step_def(s)


# ---------------------------------------------------------------------------
# Validation: sql
# ---------------------------------------------------------------------------


def test_sql_requires_source_and_connection() -> None:
    s = StepDef(name="q", kind=STEP_SQL)
    with pytest.raises(DefinitionError, match="requires 'source'"):
        validate_step_def(s)

    s2 = StepDef(name="q", kind=STEP_SQL, source="query.sql")
    with pytest.raises(DefinitionError, match="requires 'connection'"):
        validate_step_def(s2)


def test_sql_valid() -> None:
    s = StepDef(name="q", kind=STEP_SQL, source="query.sql", connection="duckdb://db")
    validate_step_def(s)


# ---------------------------------------------------------------------------
# Validation: unknown kind
# ---------------------------------------------------------------------------


def test_unknown_kind_rejected() -> None:
    s = StepDef(name="x", kind="rust")
    with pytest.raises(DefinitionError, match="unknown kind"):
        validate_step_def(s)
