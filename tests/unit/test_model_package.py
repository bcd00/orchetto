"""Unit tests for orchetto.model package re-exports."""

from __future__ import annotations

from orchetto.model import (
    ArtefactRecord,
    AssetDef,
    ExternalAssetDef,
    PipelineDef,
    RunRecord,
    StepDef,
    ValidationResult,
    Validator,
    validate_pipeline_def,
    validate_step_def,
)


def test_all_exports_importable() -> None:
    # Simply constructing each type verifies the re-exports work.
    AssetDef(name="a")
    ExternalAssetDef(name="e", uri="u")
    StepDef(name="s", kind="python", source="s.py")
    PipelineDef(name="p")
    RunRecord(run_id="r", pipeline_name="p")
    ArtefactRecord(asset_name="a", run_id="r", producer_step="s", path="/p")
    ValidationResult(status="pass", validator_name="v", summary="ok")
    assert Validator is not None
    assert callable(validate_step_def)
    assert callable(validate_pipeline_def)
