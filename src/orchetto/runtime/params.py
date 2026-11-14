"""Parameter coercion for run-level overrides.

CLI overrides arrive as raw strings (``--param min_orders=5``) while step
scripts expect values matching the declared :class:`~orchetto.api.ParamDef`
type (``param.int(...)``).  Without coercion, scripts receive strings and
mismatched-type comparisons crash deep inside the step — exactly the class of
bug the playground exposed (``int >= str``).

Two layers guard against this:

* :func:`validate_run_params` — called early by the CLI so that unknown
  parameter names or malformed values fail fast before a run record is
  created.
* :func:`coerce_step_params` — called by the execution engine when building
  each step's :class:`~orchetto.runtime.context.StepContext`, so scripts
  always receive values typed as declared.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from orchetto.api import ParamDef
from orchetto.errors import ParamError

__all__ = [
    "coerce_param_value",
    "coerce_step_params",
    "validate_run_params",
]

_BOOL_TRUE = frozenset({"true", "1", "yes", "on"})
_BOOL_FALSE = frozenset({"false", "0", "no", "off"})


def coerce_param_value(value_type: str, raw: str, *, key: str, step: str) -> Any:
    """Coerce a raw string override to the declared param type.

    Args:
        value_type: Declared type name (``"string"``, ``"int"``, ``"float"``,
            ``"bool"``).
        raw: Raw string value as supplied by the CLI.
        key: Parameter name (for error messages).
        step: Step name (for error messages).

    Returns:
        The coerced value.  ``"string"`` params are returned unchanged.

    Raises:
        ParamError: If the value cannot be coerced to the declared type.
    """
    if value_type == "string":
        return raw

    stripped = raw.strip()
    try:
        if value_type == "int":
            return int(stripped)
        if value_type == "float":
            return float(stripped)
    except ValueError as exc:
        raise ParamError(
            f"Parameter {key!r} (step {step!r}) expects {value_type}, got {raw!r}: {exc}"
        ) from exc

    if value_type == "bool":
        lowered = stripped.lower()
        if lowered in _BOOL_TRUE:
            return True
        if lowered in _BOOL_FALSE:
            return False
        raise ParamError(
            f"Parameter {key!r} (step {step!r}) expects bool, got {raw!r}. "
            "Accepted values: true/false, 1/0, yes/no, on/off."
        )

    raise ParamError(f"Parameter {key!r} (step {step!r}) declares unsupported type {value_type!r}")


def coerce_step_params(step: Any, params: Mapping[str, Any] | None) -> dict[str, Any]:
    """Return a copy of *params* with values coerced to *step*'s declared types.

    Only overrides whose value is a string and whose key maps to a
    :class:`~orchetto.api.ParamDef` in ``step.params`` are coerced.  Everything
    else (already-typed values, plain non-ParamDef declarations, and undeclared
    keys) is passed through unchanged so programmatic callers and scripts that
    read extra context params keep working.
    """
    if not params:
        return {}
    out = dict(params)
    for key, value in out.items():
        if not isinstance(value, str):
            continue
        declared = step.params.get(key)
        if isinstance(declared, ParamDef):
            out[key] = coerce_param_value(declared.type, value, key=key, step=step.name)
    return out


def _declared_summary(pipeline: Any) -> str:
    """Describe a pipeline's declared parameters for error messages."""
    parts: list[str] = []
    for step in pipeline.steps:
        for key, value in step.params.items():
            if isinstance(value, ParamDef):
                parts.append(f"{step.name}:{key} ({value.type})")
            else:
                parts.append(f"{step.name}:{key}")
    if not parts:
        return "none"
    return ", ".join(parts)


def validate_run_params(pipeline: Any, params: Mapping[str, Any] | None) -> None:
    """Validate run-level overrides against a pipeline's declared parameters.

    Raises a single :class:`~orchetto.errors.ParamError` describing the first
    problem found:

    * Unknown parameter names (keys not declared by any step) — these would
      otherwise reach no step and silently do nothing.
    * String values that cannot be coerced to their declared type.

    Plain (non-``ParamDef``) declarations are treated as declared-but-untyped:
    any value is accepted for those keys.  Already-typed (non-string) values,
    as passed by programmatic callers, are never modified or checked here.
    """
    if not params:
        return

    # Every key declared by any step counts as "known"; only ParamDef
    # declarations carry type information.
    known: set[str] = set()
    typed: dict[str, list[tuple[Any, ParamDef]]] = {}
    for step in pipeline.steps:
        for key, value in step.params.items():
            known.add(key)
            if isinstance(value, ParamDef):
                typed.setdefault(key, []).append((step, value))

    error: str | None = None
    for key, raw in params.items():
        if key not in known:
            error = f"Unknown parameter {key!r}. Declared parameters: {_declared_summary(pipeline)}"
            break
        for step, decl in typed.get(key, ()):
            if isinstance(raw, str):
                try:
                    coerce_param_value(decl.type, raw, key=key, step=step.name)
                except ParamError:
                    error = (
                        f"Parameter {key!r} for step {step.name!r} expects {decl.type}, got {raw!r}"
                    )
                    break
        if error is not None:
            break

    if error is not None:
        raise ParamError(error)
