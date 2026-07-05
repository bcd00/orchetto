"""Unit tests for Phase 9: artefact registry and path materialization.

Covers the acceptance criteria:

* an artefact version directory is created per run
* artefact record is persisted
* ``inspect asset`` can read its version history
"""

from __future__ import annotations

from pathlib import Path

import pytest
from typer.testing import CliRunner

from orchetto.cli import app
from orchetto.errors import StorageError
from orchetto.model.artefact import ArtefactRecord
from orchetto.storage import (
    StoragePaths,
    get_latest_artefact,
    list_artefact_versions,
    normalize_asset_name,
    register_artefact,
    setup_storage,
)

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def paths(tmp_path: Path) -> StoragePaths:
    (tmp_path / "pyproject.toml").write_text("")
    return setup_storage(tmp_path)


def _make_record(
    asset_name: str,
    run_id: str,
    *,
    created_at: str = "2026-07-05T13:41:00Z",
    producer_step: str = "clean",
    fmt: str = "parquet",
    path: str | None = None,
) -> ArtefactRecord:
    return ArtefactRecord(
        asset_name=asset_name,
        run_id=run_id,
        producer_step=producer_step,
        path=path or f"/data/.orchetto/artefacts/{asset_name}/versions/{run_id}/data.{fmt}",
        format=fmt,
        hash=f"sha256:{run_id}",
        size_bytes=1024,
        created_at=created_at,
        metadata={"rows": 100},
    )


# ---------------------------------------------------------------------------
# normalize_asset_name
# ---------------------------------------------------------------------------


def test_normalize_asset_name_safe() -> None:
    assert normalize_asset_name("customers.cleaned") == "customers.cleaned"


def test_normalize_asset_name_replaces_slash() -> None:
    assert normalize_asset_name("group/sub:asset") == "group_sub_asset"


def test_normalize_asset_name_replaces_all_unsafe() -> None:
    raw = 'a/b\\c:d*e?f"g<h>i|j'
    assert normalize_asset_name(raw) == "a_b_c_d_e_f_g_h_i_j"


def test_normalize_asset_name_preserves_dot_and_dash() -> None:
    assert normalize_asset_name("my-asset.v2") == "my-asset.v2"


def test_storage_paths_uses_normalized_name(paths: StoragePaths) -> None:
    assert paths.artefact_dir("group/sub") == paths.artefacts_dir / "group_sub"


# ---------------------------------------------------------------------------
# register_artefact
# ---------------------------------------------------------------------------


def test_register_artefact_creates_version_dir(paths: StoragePaths) -> None:
    record = _make_record("customers.cleaned", "r1")
    register_artefact(paths, record)
    assert paths.artefact_version_dir("customers.cleaned", "r1").is_dir()


def test_register_artefact_persists_metadata(paths: StoragePaths) -> None:
    record = _make_record("customers.cleaned", "r1")
    metadata_path = register_artefact(paths, record)
    assert metadata_path.exists()
    assert metadata_path == paths.artefact_metadata_file("customers.cleaned", "r1")


def test_register_artefact_updates_index(paths: StoragePaths) -> None:
    record = _make_record("customers.cleaned", "r1")
    register_artefact(paths, record)
    latest = get_latest_artefact(paths, "customers.cleaned")
    assert latest is not None
    assert latest.run_id == "r1"


def test_register_artefact_multiple_versions(paths: StoragePaths) -> None:
    register_artefact(paths, _make_record("a", "r1", created_at="2026-07-05T13:00:00Z"))
    register_artefact(paths, _make_record("a", "r2", created_at="2026-07-05T14:00:00Z"))
    latest = get_latest_artefact(paths, "a")
    assert latest is not None
    assert latest.run_id == "r2"


def test_register_artefact_replaces_same_run(paths: StoragePaths) -> None:
    record = _make_record("a", "r1", path="/p1")
    register_artefact(paths, record)
    record.path = "/p2"
    register_artefact(paths, record)
    versions = list_artefact_versions(paths, "a")
    assert len(versions) == 1
    assert versions[0].path == "/p2"


# ---------------------------------------------------------------------------
# get_latest_artefact
# ---------------------------------------------------------------------------


def test_get_latest_artefact_none_when_unknown(paths: StoragePaths) -> None:
    assert get_latest_artefact(paths, "no.such.asset") is None


def test_get_latest_artefact_returns_latest(paths: StoragePaths) -> None:
    register_artefact(paths, _make_record("a", "r1", created_at="2026-07-05T13:00:00Z"))
    register_artefact(paths, _make_record("a", "r2", created_at="2026-07-05T14:00:00Z"))
    latest = get_latest_artefact(paths, "a")
    assert latest is not None
    assert latest.run_id == "r2"
    assert latest.hash == "sha256:r2"


# ---------------------------------------------------------------------------
# list_artefact_versions
# ---------------------------------------------------------------------------


def test_list_artefact_versions_empty_when_unknown(paths: StoragePaths) -> None:
    assert list_artefact_versions(paths, "no.such.asset") == []


def test_list_artefact_versions_sorted_oldest_first(paths: StoragePaths) -> None:
    register_artefact(paths, _make_record("a", "r2", created_at="2026-07-05T14:00:00Z"))
    register_artefact(paths, _make_record("a", "r1", created_at="2026-07-05T13:00:00Z"))
    register_artefact(paths, _make_record("a", "r3", created_at="2026-07-05T15:00:00Z"))
    versions = list_artefact_versions(paths, "a")
    assert [v.run_id for v in versions] == ["r1", "r2", "r3"]


def test_list_artefact_versions_returns_records(paths: StoragePaths) -> None:
    register_artefact(paths, _make_record("a", "r1"))
    versions = list_artefact_versions(paths, "a")
    assert len(versions) == 1
    v = versions[0]
    assert v.asset_name == "a"
    assert v.run_id == "r1"
    assert v.producer_step == "clean"
    assert v.format == "parquet"


# ---------------------------------------------------------------------------
# End-to-end: allocate_output_path + register_artefact
# ---------------------------------------------------------------------------


def test_allocate_and_register_end_to_end(paths: StoragePaths) -> None:
    from orchetto.storage import allocate_output_path

    out_path = allocate_output_path(paths, "features.train", "r1", "parquet")
    # Simulate writing the payload.
    out_path.write_bytes(b"fake parquet data")

    record = ArtefactRecord(
        asset_name="features.train",
        run_id="r1",
        producer_step="featurize",
        path=str(out_path),
        format="parquet",
        hash="sha256:deadbeef",
        size_bytes=len(b"fake parquet data"),
        created_at="2026-07-05T13:41:00Z",
    )
    register_artefact(paths, record)

    latest = get_latest_artefact(paths, "features.train")
    assert latest is not None
    assert latest.path == str(out_path)
    assert latest.size_bytes == 17

    versions = list_artefact_versions(paths, "features.train")
    assert len(versions) == 1


# ---------------------------------------------------------------------------
# CLI: inspect asset
# ---------------------------------------------------------------------------


@pytest.fixture
def runner() -> CliRunner:
    return CliRunner()


def test_inspect_asset_cli(
    runner: CliRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "pyproject.toml").write_text("")
    monkeypatch.chdir(tmp_path)
    paths = setup_storage(tmp_path)

    register_artefact(
        paths, _make_record("customers.cleaned", "r1", created_at="2026-07-05T13:00:00Z")
    )
    register_artefact(
        paths, _make_record("customers.cleaned", "r2", created_at="2026-07-05T14:00:00Z")
    )

    result = runner.invoke(app, ["inspect", "asset", "customers.cleaned"])
    assert result.exit_code == 0, result.output
    assert "Asset: customers.cleaned" in result.output
    assert "versions: 2" in result.output
    assert "latest:" in result.output
    assert "r2" in result.output
    assert "r1" in result.output


def test_inspect_asset_cli_not_found(
    runner: CliRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "pyproject.toml").write_text("")
    monkeypatch.chdir(tmp_path)
    result = runner.invoke(app, ["inspect", "asset", "no.such.asset"])
    assert result.exit_code == 1
    assert "No versions found" in result.output


# ---------------------------------------------------------------------------
# Regression tests for code review fixes
# ---------------------------------------------------------------------------


def test_latest_pointer_tracks_created_at_not_registration_order(
    paths: StoragePaths,
) -> None:
    """Fix #1: registering an older version after a newer one must not
    overwrite the latest pointer."""
    # Register newer version first.
    register_artefact(paths, _make_record("a", "r2", created_at="2026-07-05T14:00:00Z"))
    # Backfill an older version.
    register_artefact(paths, _make_record("a", "r1", created_at="2026-07-05T13:00:00Z"))

    latest = get_latest_artefact(paths, "a")
    assert latest is not None
    assert latest.run_id == "r2"


def test_latest_pointer_updated_when_newer_version_arrives(
    paths: StoragePaths,
) -> None:
    """Fix #1: registering a newer version after an older one updates the
    pointer as expected (sanity check)."""
    register_artefact(paths, _make_record("a", "r1", created_at="2026-07-05T13:00:00Z"))
    register_artefact(paths, _make_record("a", "r2", created_at="2026-07-05T14:00:00Z"))
    latest = get_latest_artefact(paths, "a")
    assert latest is not None
    assert latest.run_id == "r2"


def test_inspect_asset_latest_matches_last_table_row(
    runner: CliRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Fix #2: the 'latest' block must agree with the last row of the
    version table."""
    (tmp_path / "pyproject.toml").write_text("")
    monkeypatch.chdir(tmp_path)
    paths = setup_storage(tmp_path)

    # Register out of order to ensure latest is derived from created_at.
    register_artefact(
        paths, _make_record("a", "r2", created_at="2026-07-05T14:00:00Z")
    )
    register_artefact(
        paths, _make_record("a", "r1", created_at="2026-07-05T13:00:00Z")
    )

    result = runner.invoke(app, ["inspect", "asset", "a"])
    assert result.exit_code == 0, result.output
    # The latest block should show r2 (newer by created_at).
    assert "latest:   r2" in result.output
    # The version table should list r1 first, r2 last.
    # Table rows have run_id in the first column (left-aligned, 32 chars).
    lines = result.output.strip().split("\n")
    table_lines = [
        ln for ln in lines if ln.startswith("r1") or ln.startswith("r2")
    ]
    assert len(table_lines) == 2
    assert table_lines[0].startswith("r1")
    assert table_lines[1].startswith("r2")


def test_get_latest_artefact_returns_none_when_metadata_missing(
    paths: StoragePaths,
) -> None:
    """Fix #3: get_latest_artefact must not raise when the latest
    version's metadata file is missing or corrupt."""
    register_artefact(paths, _make_record("a", "r1", created_at="2026-07-05T13:00:00Z"))
    register_artefact(paths, _make_record("a", "r2", created_at="2026-07-05T14:00:00Z"))

    # Corrupt the latest version's metadata.
    metadata = paths.artefact_metadata_file("a", "r2")
    metadata.write_text("{not valid json", encoding="utf-8")

    # Should return None, not raise.
    latest = get_latest_artefact(paths, "a")
    assert latest is None


def test_get_latest_artefact_returns_none_when_metadata_corrupt(
    paths: StoragePaths,
) -> None:
    """Fix #3: corrupt metadata on the latest version returns None
    instead of propagating StorageError."""
    register_artefact(paths, _make_record("a", "r1"))
    # Delete the metadata file.
    paths.artefact_metadata_file("a", "r1").unlink()
    latest = get_latest_artefact(paths, "a")
    assert latest is None


def test_list_artefact_versions_skips_corrupt_metadata(
    paths: StoragePaths,
) -> None:
    """Fix #3/#5: list_artefact_versions skips corrupt versions and
    returns the remaining valid ones."""
    register_artefact(paths, _make_record("a", "r1", created_at="2026-07-05T13:00:00Z"))
    register_artefact(paths, _make_record("a", "r2", created_at="2026-07-05T14:00:00Z"))

    # Corrupt r1's metadata.
    paths.artefact_metadata_file("a", "r1").write_text("{bad", encoding="utf-8")

    versions = list_artefact_versions(paths, "a")
    assert len(versions) == 1
    assert versions[0].run_id == "r2"


def test_register_artefact_rejects_normalization_collision(
    paths: StoragePaths,
) -> None:
    """Fix #4: registering a name that normalizes to the same component as
    an existing asset must raise StorageError."""
    register_artefact(paths, _make_record("a/b", "r1"))

    # "a:b" normalizes to "a_b", same as "a/b".
    with pytest.raises(StorageError, match="collides"):
        register_artefact(paths, _make_record("a:b", "r1"))


def test_register_artefact_allows_same_name_reregistration(
    paths: StoragePaths,
) -> None:
    """Fix #4: re-registering the same asset name (different run) must not
    trigger the collision check."""
    register_artefact(paths, _make_record("a/b", "r1"))
    register_artefact(paths, _make_record("a/b", "r2", created_at="2026-07-05T14:00:00Z"))
    versions = list_artefact_versions(paths, "a/b")
    assert len(versions) == 2
