"""CLI tests for `orchetto migrate ploomber`."""

from __future__ import annotations

import re
from pathlib import Path

from typer.testing import CliRunner

from orchetto.cli import app

runner = CliRunner()

# Rich highlighters wrap individual words of a rendered option name in
# separate ANSI escape sequences (e.g. "-dry-run" split across styled runs),
# which breaks plain-substring assertions whenever colour output is forced
# (GitHub Actions runners do this even under CliRunner).  Strip styling so
# assertions are environment-independent.
_ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")


def _plain(output: str) -> str:
    return _ANSI_RE.sub("", output)


FIXTURES = Path(__file__).parent.parent / "fixtures" / "ploomber"


class TestMigratePloomberCLI:
    def test_help(self) -> None:
        result = runner.invoke(app, ["migrate", "ploomber", "--help"])
        assert result.exit_code == 0
        plain = _plain(result.output)
        assert "--dry-run" in plain
        assert "--only" in plain
        assert "--force" in plain

    def test_migrate_basic(self, tmp_path: Path) -> None:
        out = tmp_path / "out"
        result = runner.invoke(
            app, ["migrate", "ploomber", str(FIXTURES / "basic"), "--output", str(out)]
        )
        assert result.exit_code == 0, result.output
        assert "Migration report" in result.output
        assert "Migrated project written:" in result.output
        assert (out / "pipeline.py").exists()
        assert (out / "migration-report.json").exists()

    def test_dry_run(self, tmp_path: Path) -> None:
        out = tmp_path / "out"
        result = runner.invoke(
            app,
            ["migrate", "ploomber", str(FIXTURES / "basic"), "--output", str(out), "--dry-run"],
        )
        assert result.exit_code == 0, result.output
        assert "(dry-run: no files written)" in result.output
        assert not out.exists()

    def test_missing_project_errors(self, tmp_path: Path) -> None:
        result = runner.invoke(
            app, ["migrate", "ploomber", str(tmp_path / "nope"), "--output", str(tmp_path)]
        )
        assert result.exit_code == 1
        assert "Error:" in result.output

    def test_manual_actions_flagged(self, tmp_path: Path) -> None:
        out = tmp_path / "out"
        result = runner.invoke(
            app,
            ["migrate", "ploomber", str(FIXTURES / "unsupported"), "--output", str(out)],
        )
        assert result.exit_code == 0, result.output
        assert "manual action(s) required" in result.output

    def test_only_filter(self, tmp_path: Path) -> None:
        out = tmp_path / "out"
        result = runner.invoke(
            app,
            [
                "migrate",
                "ploomber",
                str(FIXTURES / "variants"),
                "--output",
                str(out),
                "--only",
                "prod",
            ],
        )
        assert result.exit_code == 0, result.output
        assert (out / "pipeline_prod.py").exists()
        assert not (out / "pipeline.py").exists()
