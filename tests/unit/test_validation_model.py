"""Unit tests for ValidationResult and Validator protocol."""

from __future__ import annotations

import pytest

from orchetto.model.validation import (
    FAIL,
    PASS,
    WARN,
    ValidationResult,
    Validator,
)


class _AlwaysPass:
    name = "always_pass"

    def validate(self, target: object) -> ValidationResult:
        return ValidationResult(status=PASS, validator_name=self.name, summary="ok")


class _AlwaysFail:
    name = "always_fail"

    def validate(self, target: object) -> ValidationResult:
        return ValidationResult(status=FAIL, validator_name=self.name, summary="bad")


def test_validation_result_pass() -> None:
    r = ValidationResult(status=PASS, validator_name="file_exists", summary="ok")
    assert r.passed
    assert not r.failed
    assert r.status == "pass"


def test_validation_result_fail() -> None:
    r = ValidationResult(status=FAIL, validator_name="row_count", summary="too few rows")
    assert r.failed
    assert not r.passed


def test_validation_result_warn() -> None:
    r = ValidationResult(status=WARN, validator_name="not_null", summary="some nulls")
    assert not r.passed
    assert not r.failed


def test_validation_result_default_details() -> None:
    r = ValidationResult(status=PASS, validator_name="x", summary="ok")
    assert r.details == {}


def test_validation_result_with_details() -> None:
    r = ValidationResult(
        status=FAIL,
        validator_name="row_count",
        summary="too few",
        details={"min": 10, "actual": 0},
    )
    assert r.details["min"] == 10


def test_validation_result_invalid_status_rejected() -> None:
    with pytest.raises(ValueError, match="must be one of"):
        ValidationResult(status="error", validator_name="x", summary="bad")


def test_validation_result_is_frozen() -> None:
    r = ValidationResult(status=PASS, validator_name="x", summary="ok")
    try:
        setattr(r, "status", "fail")  # noqa: B010
    except Exception:
        pass
    else:
        raise AssertionError("ValidationResult should be frozen")


def test_validator_protocol_pass() -> None:
    v = _AlwaysPass()
    assert isinstance(v, Validator)
    result = v.validate(None)
    assert result.passed


def test_validator_protocol_fail() -> None:
    v = _AlwaysFail()
    assert isinstance(v, Validator)
    result = v.validate(None)
    assert result.failed


def test_non_validator_not_recognised() -> None:
    class NotAValidator:
        pass

    assert not isinstance(NotAValidator(), Validator)
