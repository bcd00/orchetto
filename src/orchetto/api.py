"""Public code-first API for building orchetto pipelines.

This module provides thin constructor functions that normalize user input into
the frozen domain models defined in :mod:`orchetto.model.defs`.

Design rules (per ADR):

* Constructors normalize user input into domain models.
* ``inputs``/``outputs`` resolve to asset names internally.
* No graph logic here – validation happens in dedicated modules.

Typical usage::

```
from orchetto import Pipeline, asset, external, notebook, python_step, bash

pipeline = Pipeline(
    name="demo",
    external_assets=[external("raw.data", uri="data/raw.parquet")],
    steps=[
        python_step("clean", source="clean.py",
                    inputs={"raw": "raw.data"},
                    outputs={"cleaned": "data.cleaned"}),
        bash("publish", command="cp ...",
             inputs={"in": "data.cleaned"},
             outputs={"out": "data.published"}),
    ],
)
```
"""

from __future__ import annotations

import builtins
from dataclasses import dataclass
from typing import Any

from orchetto.model.defs import (
    STEP_BASH,
    STEP_NOTEBOOK,
    STEP_PYTHON,
    STEP_SQL,
    AssetDef,
    ExternalAssetDef,
    PipelineDef,
    StepDef,
)
from orchetto.model.validation import Validator

__all__ = [
    "ParamDef",
    "Pipeline",
    "asset",
    "bash",
    "external",
    "notebook",
    "param",
    "python_step",
    "sql",
]


# ---------------------------------------------------------------------------
# Param helpers
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ParamDef:
    """Typed parameter declaration for a step.

    Attributes:
        type: Expected value type – ``"string"``, ``"int"``, ``"float"``, ``"bool"``.
        default: Default value used when the parameter is not supplied at run time.
        description: Human-readable description of the parameter.
    """

    type: str
    default: Any = None
    description: str = ""


class _ParamFactory:
    """Namespace providing typed ``ParamDef`` constructors.

    Accessed via the module-level :data:`param` singleton::

        from orchetto import param
        p = param.int(default=10, description="Batch size")
    """

    @staticmethod
    def string(default: Any = None, description: str = "") -> ParamDef:
        return ParamDef(type="string", default=default, description=description)

    @staticmethod
    def int(default: builtins.int | None = None, description: str = "") -> ParamDef:
        return ParamDef(type="int", default=default, description=description)

    @staticmethod
    def float(default: builtins.float | None = None, description: str = "") -> ParamDef:
        return ParamDef(type="float", default=default, description=description)

    @staticmethod
    def bool(default: builtins.bool | None = None, description: str = "") -> ParamDef:
        return ParamDef(type="bool", default=default, description=description)


param = _ParamFactory()


# ---------------------------------------------------------------------------
# Internal normalization helpers
# ---------------------------------------------------------------------------

_AnyAsset = str | AssetDef | ExternalAssetDef
_Ports = _AnyAsset | dict[str, _AnyAsset] | list[_AnyAsset] | tuple[_AnyAsset, ...] | None


def _resolve_asset_name(value: _AnyAsset) -> str:
    """Resolve a value to an asset name string."""
    if isinstance(value, str):
        return value
    if isinstance(value, (AssetDef, ExternalAssetDef)):
        return value.name
    raise TypeError(f"Expected str, AssetDef, or ExternalAssetDef, got {type(value).__name__}")


def _normalize_ports(
    ports: _Ports,
) -> dict[str, str]:
    """Normalize various input/output forms into a ``{port: asset_name}`` dict.

    Accepted forms:
    - ``None`` → empty dict
    - ``str`` / ``AssetDef`` / ``ExternalAssetDef`` → ``{name: name}``
    - ``dict[port, name_or_asset]`` → ``{port: name}``
    - ``list[str | AssetDef]`` / ``tuple[...]`` → ``{name: name}`` for each
    """
    if ports is None:
        return {}
    if isinstance(ports, (str, AssetDef, ExternalAssetDef)):
        name = _resolve_asset_name(ports)
        return {name: name}
    if isinstance(ports, dict):
        return {str(port): _resolve_asset_name(name) for port, name in ports.items()}
    if isinstance(ports, (list, tuple)):
        result: dict[str, str] = {}
        for item in ports:
            name = _resolve_asset_name(item)
            result[name] = name
        return result
    raise TypeError(
        f"inputs/outputs must be str, AssetDef, ExternalAssetDef, dict, list, or tuple, "
        f"got {type(ports).__name__}"
    )


def _normalize_validators(
    validators: dict[str, Any] | None,
) -> dict[str, tuple[Validator, ...]]:
    """Normalize a validators mapping to ``{port: tuple[Validator, ...]}``."""
    if not validators:
        return {}
    return {
        port: tuple(vals) if not isinstance(vals, tuple) else vals
        for port, vals in validators.items()
    }


# ---------------------------------------------------------------------------
# Asset constructors
# ---------------------------------------------------------------------------


def asset(
    name: str,
    *,
    kind: str = "data",
    format: str | None = None,
    path_template: str | None = None,
    metadata: dict[str, Any] | None = None,
) -> AssetDef:
    """Declare a logical asset produced by a step.

    Returns:
        A frozen :class:`~orchetto.model.defs.AssetDef`.
    """
    return AssetDef(
        name=name,
        kind=kind,
        format=format,
        path_template=path_template,
        metadata=metadata or {},
    )


def external(
    name: str,
    uri: str,
    *,
    kind: str = "external",
    format: str | None = None,
    metadata: dict[str, Any] | None = None,
    validators: list[Validator] | tuple[Validator, ...] | None = None,
) -> ExternalAssetDef:
    """Declare an external asset that the pipeline does not build.

    Returns:
        A frozen :class:`~orchetto.model.defs.ExternalAssetDef`.
    """
    return ExternalAssetDef(
        name=name,
        uri=uri,
        kind=kind,
        format=format,
        metadata=metadata or {},
        validators=tuple(validators) if validators else (),
    )


# ---------------------------------------------------------------------------
# Step constructors
# ---------------------------------------------------------------------------


def notebook(
    name: str,
    source: str,
    *,
    inputs: _Ports = None,
    outputs: _Ports = None,
    params: dict[str, Any] | None = None,
    validators: dict[str, Any] | None = None,
    renders: list[str] | tuple[str, ...] | None = None,
    tags: list[str] | tuple[str, ...] | None = None,
) -> StepDef:
    """Declare a notebook step.

    Notebook sources can be ``.ipynb`` files (read via nbformat) or
    Jupytext text formats (``.py``, ``.md``, ``.Rmd``, ``.R``, ``.jl``,
    ``.qmd``) which are converted to notebook form at execution time.
    The ``kind="notebook"`` declaration disambiguates intent — no magic
    detection based on file content.

    Args:
        name: Unique step name.
        source: Path to the notebook source file (``.ipynb`` or a
            Jupytext text format).

    Returns:
        A frozen :class:`~orchetto.model.defs.StepDef` with ``kind="notebook"``.
    """
    return StepDef(
        name=name,
        kind=STEP_NOTEBOOK,
        source=source,
        inputs=_normalize_ports(inputs),
        outputs=_normalize_ports(outputs),
        params=params or {},
        validators=_normalize_validators(validators),
        renders=tuple(renders) if renders else (),
        tags=tuple(tags) if tags else (),
    )


def python_step(
    name: str,
    *,
    source: str | None = None,
    callable: str | None = None,
    inputs: _Ports = None,
    outputs: _Ports = None,
    params: dict[str, Any] | None = None,
    validators: dict[str, Any] | None = None,
    tags: list[str] | tuple[str, ...] | None = None,
) -> StepDef:
    """Declare a Python step.

    Exactly one of ``source`` or ``callable`` must be provided.

    Args:
        name: Unique step name.
        source: Path to a Python source file to execute.
        callable: Dotted callable reference (e.g. ``"mymod:my_func"``).

    Returns:
        A frozen :class:`~orchetto.model.defs.StepDef` with ``kind="python"``.
    """
    return StepDef(
        name=name,
        kind=STEP_PYTHON,
        source=source,
        callable=callable,
        inputs=_normalize_ports(inputs),
        outputs=_normalize_ports(outputs),
        params=params or {},
        validators=_normalize_validators(validators),
        tags=tuple(tags) if tags else (),
    )


def bash(
    name: str,
    *,
    command: str | None = None,
    source: str | None = None,
    inputs: _Ports = None,
    outputs: _Ports = None,
    params: dict[str, Any] | None = None,
    validators: dict[str, Any] | None = None,
    tags: list[str] | tuple[str, ...] | None = None,
) -> StepDef:
    """Declare a Bash step.

    Exactly one of ``command`` or ``source`` must be provided.

    Args:
        name: Unique step name.
        command: Inline bash command string.
        source: Path to a bash script file.

    Returns:
        A frozen :class:`~orchetto.model.defs.StepDef` with ``kind="bash"``.
    """
    return StepDef(
        name=name,
        kind=STEP_BASH,
        command=command,
        source=source,
        inputs=_normalize_ports(inputs),
        outputs=_normalize_ports(outputs),
        params=params or {},
        validators=_normalize_validators(validators),
        tags=tuple(tags) if tags else (),
    )


def sql(
    name: str,
    source: str,
    connection: str,
    *,
    inputs: _Ports = None,
    outputs: _Ports = None,
    params: dict[str, Any] | None = None,
    validators: dict[str, Any] | None = None,
    tags: list[str] | tuple[str, ...] | None = None,
) -> StepDef:
    """Declare a SQL step (stub – full SQL execution arrives in a later phase).

    Args:
        name: Unique step name.
        source: Path to a SQL file.
        connection: Connection string (e.g. ``"duckdb://db"``).

    Returns:
        A frozen :class:`~orchetto.model.defs.StepDef` with ``kind="sql"``.
    """
    return StepDef(
        name=name,
        kind=STEP_SQL,
        source=source,
        connection=connection,
        inputs=_normalize_ports(inputs),
        outputs=_normalize_ports(outputs),
        params=params or {},
        validators=_normalize_validators(validators),
        tags=tuple(tags) if tags else (),
    )


# ---------------------------------------------------------------------------
# Pipeline constructor
# ---------------------------------------------------------------------------


def Pipeline(
    name: str,
    *,
    steps: list[StepDef] | tuple[StepDef, ...] | None = None,
    external_assets: list[ExternalAssetDef] | tuple[ExternalAssetDef, ...] | None = None,
    settings: dict[str, Any] | None = None,
) -> PipelineDef:
    """Build a :class:`~orchetto.model.defs.PipelineDef` from user input.

    Lists are normalized to tuples internally by ``PipelineDef``.

    Args:
        name: Pipeline name.
        steps: Step definitions created via :func:`notebook`, :func:`python_step`,
            :func:`bash`, or :func:`sql`.
        external_assets: External asset declarations created via :func:`external`.
        settings: Free-form project-level settings.

    Returns:
        A frozen :class:`~orchetto.model.defs.PipelineDef`.
    """
    return PipelineDef(
        name=name,
        steps=tuple(steps) if steps else (),
        external_assets=tuple(external_assets) if external_assets else (),
        settings=settings or {},
    )
