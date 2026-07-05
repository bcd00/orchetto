"""Placeholder test to verify the test harness works."""

from __future__ import annotations

from typer.testing import CliRunner

import orchetto
from orchetto.cli import app


def test_package_importable() -> None:
    assert orchetto.__version__


def test_version_command() -> None:
    runner = CliRunner()
    result = runner.invoke(app, ["version"])
    assert result.exit_code == 0
    assert orchetto.__version__ in result.stdout
