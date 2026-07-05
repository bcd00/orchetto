"""Core domain model package.

Re-exports the stable internal data structures so that callers can import
from a single location::

```
from orchetto.model import AssetDef, StepDef, PipelineDef, RunRecord
```
"""

from __future__ import annotations

from orchetto.model.artefact import ArtefactRecord
from orchetto.model.defs import (
    AssetDef,
    ExternalAssetDef,
    PipelineDef,
    StepDef,
    validate_pipeline_def,
    validate_step_def,
)
from orchetto.model.run import RunRecord
from orchetto.model.validation import ValidationResult, Validator

__all__ = [
    "ArtefactRecord",
    "AssetDef",
    "ExternalAssetDef",
    "PipelineDef",
    "RunRecord",
    "StepDef",
    "ValidationResult",
    "Validator",
    "validate_pipeline_def",
    "validate_step_def",
]
