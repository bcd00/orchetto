"""Unit tests for AssetDef and ExternalAssetDef construction."""

from __future__ import annotations

from typing import Any, cast

from orchetto.model.defs import AssetDef, ExternalAssetDef
from orchetto.model.validation import Validator


class _DummyValidator:
    name = "dummy"

    def validate(self, target: object) -> object:  # pragma: no cover
        raise NotImplementedError


def test_asset_def_defaults() -> None:
    a = AssetDef(name="customers.cleaned")
    assert a.name == "customers.cleaned"
    assert a.kind == "data"
    assert a.format is None
    assert a.path_template is None
    assert a.metadata == {}


def test_asset_def_full() -> None:
    a = AssetDef(
        name="reports.monthly.pdf",
        kind="report",
        format="pdf",
        path_template="reports/{run_id}/monthly.pdf",
        metadata={"author": "alice"},
    )
    assert a.kind == "report"
    assert a.format == "pdf"
    assert a.metadata == {"author": "alice"}


def test_asset_def_is_frozen() -> None:
    a = AssetDef(name="x")
    try:
        setattr(a, "name", "y")  # noqa: B010
    except Exception:
        pass
    else:
        raise AssertionError("AssetDef should be frozen")


def test_asset_def_equality() -> None:
    a = AssetDef(name="x", format="parquet")
    assert a == AssetDef(name="x", format="parquet")
    assert a != AssetDef(name="y", format="parquet")


def test_external_asset_def_defaults() -> None:
    e = ExternalAssetDef(name="raw.customers", uri="data/raw/customers.parquet")
    assert e.kind == "external"
    assert e.format is None
    assert e.validators == ()


def test_external_asset_def_with_validators() -> None:
    v = _DummyValidator()
    e = ExternalAssetDef(
        name="raw.customers",
        uri="data/raw/customers.parquet",
        kind="file",
        format="parquet",
        validators=cast(Any, [v]),
    )
    assert e.kind == "file"
    assert len(e.validators) == 1
    assert isinstance(e.validators, tuple)


def test_external_asset_def_is_frozen() -> None:
    e = ExternalAssetDef(name="x", uri="x")
    try:
        setattr(e, "uri", "y")  # noqa: B010
    except Exception:
        pass
    else:
        raise AssertionError("ExternalAssetDef should be frozen")


def test_external_asset_def_satisfies_validator_protocol() -> None:
    v = _DummyValidator()
    assert isinstance(v, Validator)
