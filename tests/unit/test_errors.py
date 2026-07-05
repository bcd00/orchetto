"""Unit tests for core exception hierarchy."""

from __future__ import annotations

import pytest

from orchetto.errors import (
    DefinitionError,
    ExecutionError,
    GraphError,
    PipelineError,
    StorageError,
    ValidationError,
)


def test_all_exceptions_inherit_pipeline_error() -> None:
    for exc_cls in [
        GraphError,
        DefinitionError,
        ExecutionError,
        ValidationError,
        StorageError,
    ]:
        assert issubclass(exc_cls, PipelineError)


def test_exceptions_are_distinct() -> None:
    classes = [GraphError, DefinitionError, ExecutionError, ValidationError, StorageError]
    for i, a in enumerate(classes):
        for b in classes[i + 1 :]:
            assert a is not b


def test_exceptions_can_be_raised_and_caught() -> None:
    with pytest.raises(PipelineError):
        raise GraphError("cycle detected")
    with pytest.raises(DefinitionError):
        raise DefinitionError("bad step")
