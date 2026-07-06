"""Built-in validators for the orchetto validation framework.

This module provides five ready-to-use validators:

* :func:`file_exists` – check that a file exists at the target path.
* :func:`row_count` – check row count of a pandas-readable tabular file.
* :func:`not_null` – check that specified columns contain no null values.
* :func:`unique` – check that specified columns contain no duplicate values.
* :func:`custom` – wrap a user-provided callable as a validator.

Each factory function returns a frozen dataclass instance that implements
the :class:`~orchetto.model.validation.Validator` protocol.

For ``row_count``, ``not_null``, and ``unique``, the target file is read
using pandas.  If pandas is not installed, the validator returns a ``warn``
result with a clear message rather than raising an exception.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from orchetto.model.validation import FAIL, PASS, WARN, ValidationResult

__all__ = [
    "CustomValidator",
    "FileExistsValidator",
    "NotNullValidator",
    "RowCountValidator",
    "UniqueValidator",
    "custom",
    "file_exists",
    "not_null",
    "row_count",
    "unique",
]


# ---------------------------------------------------------------------------
# file_exists
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class FileExistsValidator:
    """Validator that checks the target path exists on disk.

    If the path is a directory, the validator passes if the directory
    contains at least one file (i.e. is non-empty).  This is useful for
    step outputs where the artefact is a directory containing ``data.*``.
    """

    name: str = "file_exists"

    def validate(self, target: Any) -> ValidationResult:
        path = Path(str(target))
        if not path.exists():
            return ValidationResult(
                status=FAIL,
                validator_name=self.name,
                summary=f"Path does not exist: {path}",
                details={"path": str(path)},
            )
        if path.is_dir():
            has_file = any(path.iterdir())
            if not has_file:
                return ValidationResult(
                    status=FAIL,
                    validator_name=self.name,
                    summary=f"Directory is empty: {path}",
                    details={"path": str(path)},
                )
            return ValidationResult(
                status=PASS,
                validator_name=self.name,
                summary=f"Directory exists and is non-empty: {path}",
                details={"path": str(path)},
            )
        return ValidationResult(
            status=PASS,
            validator_name=self.name,
            summary=f"File exists: {path}",
            details={"path": str(path), "size_bytes": path.stat().st_size},
        )


def file_exists() -> FileExistsValidator:
    """Create a :class:`FileExistsValidator`."""
    return FileExistsValidator()


# ---------------------------------------------------------------------------
# row_count
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class RowCountValidator:
    """Validator that checks the row count of a tabular file.

    The file is read using pandas.  At least one of ``min``, ``max``, or
    ``exact`` should be provided; multiple constraints are ANDed together.

    Attributes:
        min: Minimum number of rows (inclusive).
        max: Maximum number of rows (inclusive).
        exact: Exact required number of rows.
        name: Validator name (default ``"row_count"``).
    """

    min: int | None = None
    max: int | None = None
    exact: int | None = None
    name: str = "row_count"

    def validate(self, target: Any) -> ValidationResult:
        df, error = _read_tabular(target)
        if error is not None:
            return error

        count = len(df)
        details: dict[str, Any] = {"row_count": count}

        if self.exact is not None and count != self.exact:
            return ValidationResult(
                status=FAIL,
                validator_name=self.name,
                summary=f"Expected exactly {self.exact} rows, got {count}",
                details={**details, "expected": self.exact},
            )

        if self.min is not None and count < self.min:
            return ValidationResult(
                status=FAIL,
                validator_name=self.name,
                summary=f"Expected at least {self.min} rows, got {count}",
                details={**details, "min": self.min},
            )

        if self.max is not None and count > self.max:
            return ValidationResult(
                status=FAIL,
                validator_name=self.name,
                summary=f"Expected at most {self.max} rows, got {count}",
                details={**details, "max": self.max},
            )

        constraints: list[str] = []
        if self.min is not None:
            constraints.append(f"min={self.min}")
        if self.max is not None:
            constraints.append(f"max={self.max}")
        if self.exact is not None:
            constraints.append(f"exact={self.exact}")
        constraint_str = ", ".join(constraints) if constraints else "(no constraints)"

        return ValidationResult(
            status=PASS,
            validator_name=self.name,
            summary=f"Row count {count} satisfies constraints ({constraint_str})",
            details=details,
        )


def row_count(
    *,
    min: int | None = None,
    max: int | None = None,
    exact: int | None = None,
) -> RowCountValidator:
    """Create a :class:`RowCountValidator`.

    Args:
        min: Minimum number of rows (inclusive).
        max: Maximum number of rows (inclusive).
        exact: Exact required number of rows.
    """
    return RowCountValidator(min=min, max=max, exact=exact)


# ---------------------------------------------------------------------------
# not_null
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class NotNullValidator:
    """Validator that checks specified columns contain no null values.

    If no columns are specified, all columns are checked.

    Attributes:
        columns: Tuple of column names to check.  Empty means all columns.
        name: Validator name (default ``"not_null"``).
    """

    columns: tuple[str, ...] = ()
    name: str = "not_null"

    def validate(self, target: Any) -> ValidationResult:
        df, error = _read_tabular(target)
        if error is not None:
            return error

        cols = list(self.columns) if self.columns else list(df.columns)
        null_counts: dict[str, int] = {}
        for col in cols:
            if col not in df.columns:
                return ValidationResult(
                    status=FAIL,
                    validator_name=self.name,
                    summary=f"Column {col!r} not found in data",
                    details={"available_columns": list(df.columns)},
                )
            null_count = int(df[col].isna().sum())
            if null_count > 0:
                null_counts[col] = null_count

        if null_counts:
            summary_parts = [f"{c}: {n}" for c, n in null_counts.items()]
            return ValidationResult(
                status=FAIL,
                validator_name=self.name,
                summary=f"Null values found: {', '.join(summary_parts)}",
                details={"null_counts": null_counts},
            )

        return ValidationResult(
            status=PASS,
            validator_name=self.name,
            summary=f"No nulls in {len(cols)} column(s)",
            details={"columns": cols},
        )


def not_null(columns: list[str] | tuple[str, ...] | None = None) -> NotNullValidator:
    """Create a :class:`NotNullValidator`.

    Args:
        columns: Column names to check.  ``None`` or empty means all columns.
    """
    return NotNullValidator(columns=tuple(columns) if columns else ())


# ---------------------------------------------------------------------------
# unique
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class UniqueValidator:
    """Validator that checks specified columns contain no duplicate values.

    If multiple columns are specified, uniqueness is checked on the
    combination of those columns (i.e. no two rows share all values).

    Attributes:
        columns: Tuple of column names to check.  Empty means all columns.
        name: Validator name (default ``"unique"``).
    """

    columns: tuple[str, ...] = ()
    name: str = "unique"

    def validate(self, target: Any) -> ValidationResult:
        df, error = _read_tabular(target)
        if error is not None:
            return error

        cols = list(self.columns) if self.columns else list(df.columns)
        for col in cols:
            if col not in df.columns:
                return ValidationResult(
                    status=FAIL,
                    validator_name=self.name,
                    summary=f"Column {col!r} not found in data",
                    details={"available_columns": list(df.columns)},
                )

        duplicate_count = int(df.duplicated(subset=cols).sum())
        if duplicate_count > 0:
            return ValidationResult(
                status=FAIL,
                validator_name=self.name,
                summary=f"{duplicate_count} duplicate row(s) on columns {cols}",
                details={"duplicate_count": duplicate_count, "columns": cols},
            )

        return ValidationResult(
            status=PASS,
            validator_name=self.name,
            summary=f"All rows unique on columns {cols}",
            details={"columns": cols, "row_count": len(df)},
        )


def unique(columns: list[str] | tuple[str, ...] | None = None) -> UniqueValidator:
    """Create a :class:`UniqueValidator`.

    Args:
        columns: Column names to check.  ``None`` or empty means all columns.
    """
    return UniqueValidator(columns=tuple(columns) if columns else ())


# ---------------------------------------------------------------------------
# custom
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class CustomValidator:
    """Validator that wraps a user-provided callable.

    The callable receives the target path (as a string) and may return:

    * ``True`` – validation passes.
    * ``False`` – validation fails.
    * A :class:`~orchetto.model.validation.ValidationResult` – used as-is.
    * A string – treated as an error message (validation fails).

    Attributes:
        func: The callable to invoke.
        name: Validator name (default ``"custom"``).
    """

    func: Callable[[str], bool | str | ValidationResult]
    name: str = "custom"

    def validate(self, target: Any) -> ValidationResult:
        try:
            result = self.func(str(target))
        except Exception as exc:
            return ValidationResult(
                status=FAIL,
                validator_name=self.name,
                summary=f"Custom validator raised an exception: {exc}",
                details={"error_type": type(exc).__name__},
            )

        if isinstance(result, ValidationResult):
            return result
        if result is True:
            return ValidationResult(
                status=PASS,
                validator_name=self.name,
                summary="Custom validator passed",
            )
        if result is False:
            return ValidationResult(
                status=FAIL,
                validator_name=self.name,
                summary="Custom validator failed",
            )
        # String result – treat as error message.
        return ValidationResult(
            status=FAIL,
            validator_name=self.name,
            summary=str(result),
        )


def custom(
    func: Callable[[str], bool | str | ValidationResult],
    *,
    name: str = "custom",
) -> CustomValidator:
    """Create a :class:`CustomValidator` from a callable.

    Args:
        func: Callable that receives the target path string and returns
            ``True``, ``False``, a string error message, or a
            :class:`~orchetto.model.validation.ValidationResult`.
        name: Validator name.
    """
    return CustomValidator(func=func, name=name)


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _read_tabular(target: Any) -> tuple[Any, ValidationResult | None]:
    """Read a tabular file using pandas.

    Returns a tuple of ``(DataFrame, error)``.  If reading fails or pandas
    is unavailable, ``error`` is a :class:`ValidationResult` with ``warn``
    or ``fail`` status and the DataFrame is ``None``.
    """
    path = Path(str(target))

    # If the target is a directory, look for a data.* file inside it.
    if path.is_dir():
        data_files = sorted(path.glob("data.*"))
        if not data_files:
            return None, ValidationResult(
                status=FAIL,
                validator_name="tabular_read",
                summary=f"No data file found in directory: {path}",
                details={"path": str(path)},
            )
        path = data_files[0]

    if not path.exists():
        return None, ValidationResult(
            status=FAIL,
            validator_name="tabular_read",
            summary=f"File does not exist: {path}",
            details={"path": str(path)},
        )

    try:
        import pandas as pd
    except ImportError:
        return None, ValidationResult(
            status=WARN,
            validator_name="tabular_read",
            summary=f"Cannot read {path.suffix} file: pandas is not installed",
            details={"path": str(path)},
        )

    ext = path.suffix.lower()
    try:
        if ext == ".parquet":
            df = pd.read_parquet(path)
        elif ext == ".csv":
            df = pd.read_csv(path)
        elif ext == ".json":
            df = pd.read_json(path)
        else:
            return None, ValidationResult(
                status=WARN,
                validator_name="tabular_read",
                summary=f"Unsupported file extension for tabular read: {ext}",
                details={"path": str(path)},
            )
    except Exception as exc:
        return None, ValidationResult(
            status=FAIL,
            validator_name="tabular_read",
            summary=f"Failed to read {path}: {exc}",
            details={"path": str(path), "error_type": type(exc).__name__},
        )

    return df, None
