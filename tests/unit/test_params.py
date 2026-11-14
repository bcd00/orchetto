"""Unit tests for run-parameter validation and coercion (``runtime/params.py``).

Covers the fixes for CLI param overrides arriving as raw strings:

* values are coerced to the types declared by ``param.int()`` /
  ``param.float()`` / ``param.bool()`` / ``param.string()``,
* unknown parameter names are rejected instead of silently ignored,
* already-typed (programmatic) values pass through untouched.
"""

from __future__ import annotations

import pytest

from orchetto import Pipeline, python_step
from orchetto.api import ParamDef
from orchetto.errors import ParamError
from orchetto.model.defs import PipelineDef
from orchetto.runtime.params import (
    coerce_param_value,
    coerce_step_params,
    validate_run_params,
)

# ---------------------------------------------------------------------------
# coerce_param_value
# ---------------------------------------------------------------------------


class TestCoerceParamValue:
    def test_int(self) -> None:
        assert coerce_param_value("int", "5", key="n", step="s") == 5
        assert coerce_param_value("int", " -3 ", key="n", step="s") == -3

    def test_float(self) -> None:
        assert coerce_param_value("float", "2", key="x", step="s") == 2.0
        assert coerce_param_value("float", "1.5", key="x", step="s") == 1.5

    @pytest.mark.parametrize("raw", ["true", "TRUE", "1", "yes", "on"])
    def test_bool_truthy(self, raw: str) -> None:
        assert coerce_param_value("bool", raw, key="flag", step="s") is True

    @pytest.mark.parametrize("raw", ["false", "0", "No", "off"])
    def test_bool_falsy(self, raw: str) -> None:
        assert coerce_param_value("bool", raw, key="flag", step="s") is False

    def test_bool_rejects_other_words(self) -> None:
        with pytest.raises(ParamError, match="expects bool"):
            coerce_param_value("bool", "maybe", key="flag", step="s")

    def test_string_passthrough(self) -> None:
        assert coerce_param_value("string", "  hi  ", key="w", step="s") == "  hi  "

    def test_int_rejects_non_integer(self) -> None:
        with pytest.raises(ParamError, match="expects int"):
            coerce_param_value("int", "5.0", key="n", step="s")
        with pytest.raises(ParamError, match="expects int"):
            coerce_param_value("int", "abc", key="n", step="s")

    def test_float_rejects_non_numeric(self) -> None:
        with pytest.raises(ParamError, match="expects float"):
            coerce_param_value("float", "abc", key="x", step="s")

    def test_error_message_names_step_and_param(self) -> None:
        with pytest.raises(ParamError, match="step 'my_step'") as excinfo:
            coerce_param_value("int", "zzz", key="k", step="my_step")
        assert "'k'" in str(excinfo.value)

    def test_unsupported_declared_type(self) -> None:
        with pytest.raises(ParamError, match="unsupported type"):
            coerce_param_value("tuple", "x", key="k", step="s")


# ---------------------------------------------------------------------------
# coerce_step_params
# ---------------------------------------------------------------------------


def _step(name: str = "s", params: dict[str, object] | None = None):
    from orchetto.model.defs import StepDef

    return StepDef(name=name, kind="bash", command="true", params=params or {})


class TestCoerceStepParams:
    def test_none_params_gives_empty_dict(self) -> None:
        assert coerce_step_params(_step(), None) == {}

    def test_overrides_coerced_to_declared_type(self) -> None:
        step = _step(params={"n": param_int()})
        out = coerce_step_params(step, {"n": "7"})
        assert out == {"n": 7}

    def test_undeclared_keys_pass_through(self) -> None:
        step = _step()
        assert coerce_step_params(step, {"extra": "value"}) == {"extra": "value"}

    def test_already_typed_values_untouched(self) -> None:
        step = _step(params={"n": param_int(), "x": param_float(), "flag": param_bool()})
        out = coerce_step_params(step, {"n": 9, "x": 0.5, "flag": True})
        assert out == {"n": 9, "x": 0.5, "flag": True}

    def test_plain_value_declarations_untouched(self) -> None:
        # A plain (non-ParamDef) declaration carries no type: no coercion.
        step = _step(params={"k": 5})
        assert coerce_step_params(step, {"k": "5"}) == {"k": "5"}

    def test_coercion_failure_names_the_step(self) -> None:
        step = _step(name="filter", params={"n": param_int()})
        with pytest.raises(ParamError) as excinfo:
            coerce_step_params(step, {"n": "oops"})
        assert "'filter'" in str(excinfo.value)


def param_int() -> ParamDef:
    return ParamDef(type="int", default=2)


def param_float() -> ParamDef:
    return ParamDef(type="float", default=0.5)


def param_bool() -> ParamDef:
    return ParamDef(type="bool", default=False)


# ---------------------------------------------------------------------------
# validate_run_params
# ---------------------------------------------------------------------------


def _pipeline(
    params_a: dict[str, object] | None = None, params_b: dict[str, object] | None = None
) -> PipelineDef:
    return Pipeline(
        name="p",
        steps=(
            python_step("a", source="a.py", params=params_a or {}),
            python_step("b", source="b.py", params=params_b or {}),
        ),
    )


class TestValidateRunParams:
    def test_empty_params_valid(self) -> None:
        validate_run_params(_pipeline(), {})
        validate_run_params(_pipeline(), None)

    def test_declared_keys_valid(self) -> None:
        pipeline = _pipeline({"n": param_int()}, {"x": param_float()})
        validate_run_params(pipeline, {"n": "5", "x": "1.5"})

    def test_unknown_key_rejected(self) -> None:
        pipeline = _pipeline({"n": param_int()})
        with pytest.raises(ParamError, match="Unknown parameter 'bogus'"):
            validate_run_params(pipeline, {"bogus": "1"})

    def test_unknown_key_lists_declared_params(self) -> None:
        pipeline = _pipeline({"n": param_int()}, {"x": param_float()})
        with pytest.raises(ParamError) as excinfo:
            validate_run_params(pipeline, {"bogus": "1"})
        message = str(excinfo.value)
        assert "a:n (int)" in message
        assert "b:x (float)" in message

    def test_unknown_key_with_no_declared_params(self) -> None:
        pipeline = _pipeline()
        with pytest.raises(ParamError, match="Declared parameters: none"):
            validate_run_params(pipeline, {"bogus": "1"})

    def test_mistyped_value_rejected_with_step_name(self) -> None:
        pipeline = _pipeline({"n": param_int()})
        with pytest.raises(ParamError) as excinfo:
            validate_run_params(pipeline, {"n": "abc"})
        assert "'a'" in str(excinfo.value)
        assert "expects int" in str(excinfo.value)

    def test_plain_declaration_tolerates_any_value(self) -> None:
        pipeline = _pipeline({"k": 5})
        validate_run_params(pipeline, {"k": "not-an-int"})

    def test_programmatic_typed_values_always_valid(self) -> None:
        pipeline = _pipeline({"n": param_int()})
        validate_run_params(pipeline, {"n": 42})

    def test_key_declared_in_both_steps_requires_all_types(self) -> None:
        # The same param name declared with different types across steps:
        # one run passes a single value, so it must coerce for both.
        pipeline = _pipeline({"shared": param_int()}, {"shared": param_float()})
        validate_run_params(pipeline, {"shared": "3"})  # valid int *and* float
        with pytest.raises(ParamError, match="expects int"):
            validate_run_params(pipeline, {"shared": "3.5"})  # int step rejects it
