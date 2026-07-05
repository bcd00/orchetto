"""Unit tests for PipelineDef construction and validation."""

from __future__ import annotations

from typing import Any, cast

import pytest

from orchetto.errors import DefinitionError, GraphError
from orchetto.model.defs import (
    ExternalAssetDef,
    PipelineDef,
    StepDef,
    validate_pipeline_def,
)


def _nb(name: str, source: str = "nb.ipynb", outputs: dict[str, str] | None = None) -> StepDef:
    return StepDef(name=name, kind="notebook", source=source, outputs=outputs or {})


def test_pipeline_def_defaults() -> None:
    p = PipelineDef(name="empty")
    assert p.steps == ()
    assert p.external_assets == ()
    assert p.settings == {}


def test_pipeline_def_normalises_steps_to_tuple() -> None:
    steps = [_nb("a"), _nb("b")]
    p = PipelineDef(name="p", steps=cast(Any, steps))
    assert isinstance(p.steps, tuple)
    assert len(p.steps) == 2


def test_pipeline_def_is_frozen() -> None:
    p = PipelineDef(name="p", steps=(_nb("a"),))
    try:
        setattr(p, "name", "q")  # noqa: B010
    except Exception:
        pass
    else:
        raise AssertionError("PipelineDef should be frozen")


def test_validate_pipeline_ok() -> None:
    p = PipelineDef(
        name="p",
        steps=(
            _nb("clean", outputs={"cleaned": "customers.cleaned"}),
            _nb("build", outputs={"features": "features.customer_features"}),
        ),
    )
    validate_pipeline_def(p)


def test_validate_pipeline_duplicate_step_names() -> None:
    p = PipelineDef(
        name="p",
        steps=(_nb("clean"), _nb("clean")),
    )
    with pytest.raises(GraphError, match="Duplicate step name"):
        validate_pipeline_def(p)


def test_validate_pipeline_duplicate_output_assets() -> None:
    p = PipelineDef(
        name="p",
        steps=(
            _nb("a", outputs={"out": "shared.asset"}),
            _nb("b", outputs={"out": "shared.asset"}),
        ),
    )
    with pytest.raises(GraphError, match="Duplicate output asset name"):
        validate_pipeline_def(p)


def test_validate_pipeline_duplicate_external_assets() -> None:
    p = PipelineDef(
        name="p",
        steps=(_nb("a"),),
        external_assets=(
            ExternalAssetDef(name="raw.data", uri="data.parquet"),
            ExternalAssetDef(name="raw.data", uri="data2.parquet"),
        ),
    )
    with pytest.raises(GraphError, match="Duplicate external asset name"):
        validate_pipeline_def(p)


def test_validate_pipeline_propagates_step_errors() -> None:
    p = PipelineDef(
        name="p",
        steps=(StepDef(name="bad", kind="notebook"),),  # missing source
    )
    with pytest.raises(DefinitionError, match="requires 'source'"):
        validate_pipeline_def(p)


def test_validate_pipeline_unique_outputs_across_steps() -> None:
    """Two steps producing different assets should be fine."""
    p = PipelineDef(
        name="p",
        steps=(
            _nb("a", outputs={"x": "asset.a"}),
            _nb("b", outputs={"y": "asset.b"}),
        ),
    )
    validate_pipeline_def(p)
