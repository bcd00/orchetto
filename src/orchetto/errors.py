"""Core exception hierarchy for orchetto.

All orchetto-specific exceptions inherit from :class:`PipelineError` so that
callers can catch any framework error with a single ``except`` clause when
needed.
"""

from __future__ import annotations


class PipelineError(Exception):
    """Base exception for all orchetto errors."""


class GraphError(PipelineError):
    """Raised when the step/asset graph is invalid (cycles, missing inputs, duplicate names)."""


class DefinitionError(PipelineError):
    """Raised when a pipeline or step definition contains invalid field combinations."""


class ExecutionError(PipelineError):
    """Raised when a step execution fails."""


class ValidationError(PipelineError):
    """Raised when a data-quality validator reports a failure."""


class ParamError(PipelineError):
    """Raised when run-level parameter overrides are invalid for the pipeline."""


class StorageError(PipelineError):
    """Raised when reading or writing ``.orchetto/`` state fails."""


class LoaderError(PipelineError):
    """Raised when loading a pipeline definition from a module fails."""


class MigrationError(PipelineError):
    """Raised when a migration from a foreign pipeline format fails."""


class MigrationParseError(MigrationError):
    """Raised when a foreign pipeline format cannot be parsed during migration."""
