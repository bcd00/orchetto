"""Validation framework – validators, runner, and persistence.

Public API:

* :class:`~orchetto.model.validation.Validator` – protocol for validators.
* :class:`~orchetto.model.validation.ValidationResult` – validator outcome.
* Built-in validators: :func:`file_exists`, :func:`row_count`,
  :func:`not_null`, :func:`unique`, :func:`custom`.
* :func:`run_validators` – run validators against a target path.
* :func:`persist_validation_results` / :func:`load_validation_results` –
  persist and read validation batches from disk.
* :func:`summarize_validations` – human-readable pass/fail summary.
* :class:`ValidationBatch` – results of validating a single target.
"""

from __future__ import annotations

from orchetto.model.validation import (
    FAIL,
    PASS,
    WARN,
    ValidationResult,
    Validator,
)
from orchetto.validation.builtins import (
    CustomValidator,
    FileExistsValidator,
    NotNullValidator,
    RowCountValidator,
    UniqueValidator,
    custom,
    file_exists,
    not_null,
    row_count,
    unique,
)
from orchetto.validation.core import (
    ValidationBatch,
    load_validation_results,
    persist_validation_results,
    run_validators,
    summarize_validations,
)

__all__ = [
    "CustomValidator",
    "FAIL",
    "FileExistsValidator",
    "NotNullValidator",
    "PASS",
    "RowCountValidator",
    "UniqueValidator",
    "ValidationBatch",
    "ValidationResult",
    "Validator",
    "WARN",
    "custom",
    "file_exists",
    "load_validation_results",
    "not_null",
    "persist_validation_results",
    "row_count",
    "run_validators",
    "summarize_validations",
    "unique",
]
