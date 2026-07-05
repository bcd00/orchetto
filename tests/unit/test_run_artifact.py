"""Unit tests for RunRecord and ArtifactRecord."""

from __future__ import annotations

from orchetto.model.artefact import ArtefactRecord
from orchetto.model.run import (
    MODE_BUILD,
    RUN_PENDING,
    RunRecord,
)


def test_run_record_defaults() -> None:
    r = RunRecord(run_id="2026-07-05T13-40-12Z_ab12cd", pipeline_name="p")
    assert r.status == RUN_PENDING
    assert r.mode == MODE_BUILD
    assert r.targets == []
    assert r.created_at == ""
    assert r.started_at is None
    assert r.finished_at is None
    assert r.git_commit is None
    assert r.params == {}
    assert r.steps == {}
    assert r.produced_artifacts == []


def test_run_record_is_mutable() -> None:
    r = RunRecord(run_id="r1", pipeline_name="p")
    r.status = "running"
    r.started_at = "2026-07-05T13:40:12Z"
    assert r.status == "running"
    assert r.started_at == "2026-07-05T13:40:12Z"


def test_run_record_full() -> None:
    r = RunRecord(
        run_id="r1",
        pipeline_name="customer_pipeline",
        status="success",
        mode="exclusive",
        targets=["render_report"],
        created_at="2026-07-05T13:40:12Z",
        started_at="2026-07-05T13:40:13Z",
        finished_at="2026-07-05T13:42:00Z",
        git_commit="abc123",
        params={"sample": True},
        steps={"clean": "success", "build": "success"},
        produced_artifacts=["customers.cleaned", "features.customer_features"],
    )
    assert r.targets == ["render_report"]
    assert r.steps["clean"] == "success"
    assert len(r.produced_artifacts) == 2


def test_artifact_record_defaults() -> None:
    a = ArtefactRecord(
        asset_name="customers.cleaned",
        run_id="r1",
        producer_step="clean",
        path="/data/.orchetto/artifacts/customers.cleaned/versions/r1/data.parquet",
    )
    assert a.format is None
    assert a.hash is None
    assert a.size_bytes is None
    assert a.created_at == ""
    assert a.metadata == {}


def test_artifact_record_full() -> None:
    a = ArtefactRecord(
        asset_name="customers.cleaned",
        run_id="r1",
        producer_step="clean",
        path="/data/output.parquet",
        format="parquet",
        hash="sha256:abcdef",
        size_bytes=1024,
        created_at="2026-07-05T13:41:00Z",
        metadata={"rows": 1000},
    )
    assert a.format == "parquet"
    assert a.size_bytes == 1024
    assert a.metadata == {"rows": 1000}


def test_artifact_record_is_mutable() -> None:
    a = ArtefactRecord(
        asset_name="x", run_id="r1", producer_step="s", path="/p"
    )
    a.hash = "sha256:new"
    a.size_bytes = 42
    assert a.hash == "sha256:new"
    assert a.size_bytes == 42
