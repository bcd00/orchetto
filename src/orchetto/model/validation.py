"""Validation result model and validator protocol.

This module defines the *data* structures for validation.  Actual validator
implementations live in :mod:`orchetto.validation` (Phase 14).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable

# Canonical status values for ValidationResult.
PASS = "pass"
WARN = "warn"
FAIL = "fail"
_VALID_STATUSES = frozenset({PASS, WARN, FAIL})


@dataclass(frozen=True)
class ValidationResult:
    """Outcome of running a single validator against a target asset/version.

    Fields are normalized to plain built-in types so that results can be
    serialized to JSON without custom encoders.
    """

    status: str
    validator_name: str
    summary: str
    details: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.status not in _VALID_STATUSES:
            raise ValueError(
                f"ValidationResult.status must be one of {sorted(_VALID_STATUSES)}, "
                f"got {self.status!r}"
            )

    @property
    def passed(self) -> bool:
        return self.status == PASS

    @property
    def failed(self) -> bool:
        return self.status == FAIL


@runtime_checkable
class Validator(Protocol):
    """Protocol implemented by all validators.

    Implementations are expected to be immutable or at least idempotent –
    the model layer stores them inside frozen dataclasses.
    """

    name: str

    def validate(self, target: Any) -> ValidationResult: ...
