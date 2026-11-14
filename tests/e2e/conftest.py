"""Subprocess helpers for end-to-end tests.

Unlike the unit and integration suites (which drive the CLI in-process via
``CliRunner``), end-to-end tests invoke the real ``orchetto`` console through
a ``python -m orchetto`` subprocess.  This keeps signals, console buffering,
workspace-root detection, and subprocess spawning exactly as a user
experiences them — the "rubber meets road" layer above the unit suites.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
PLAYGROUND_DIR = REPO_ROOT / "playground"

ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")


@dataclass
class CliResult:
    """Captured result of one ``orchetto`` subprocess invocation."""

    returncode: int
    stdout: str
    stderr: str

    @property
    def output(self) -> str:
        """Combined stdout + stderr, stripped of ANSI escape sequences."""
        return self.stdout + self.stderr


def run_orchetto(ws: Path, *args: str, timeout: float = 120.0) -> CliResult:
    """Run ``python -m orchetto <args>`` from the playground subdirectory.

    The working directory mirrors the playground README's quick start so
    workspace-root detection, relative ``--module`` resolution, and detached
    child spawning are exercised the way a user triggers them.
    """
    cwd = ws / "playground"
    env = dict(os.environ)
    env["NO_COLOR"] = "1"
    proc = subprocess.run(
        [sys.executable, "-m", "orchetto", *args],
        cwd=str(cwd),
        env=env,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )
    return CliResult(
        returncode=proc.returncode,
        stdout=ANSI_RE.sub("", proc.stdout),
        stderr=ANSI_RE.sub("", proc.stderr),
    )


def read_json_artifact(ws: Path, asset: str, pattern: str) -> Any:
    """Load the most recent artefact JSON produced for *asset*."""
    versions = sorted((ws / ".orchetto" / "artefacts" / asset / "versions").iterdir())
    file = versions[-1] / pattern
    return json.loads(file.read_text(encoding="utf-8"))


@pytest.fixture
def playground_ws(tmp_path: Path) -> Path:
    """A fresh workspace with an isolated copy of the real playground project.

    The copy includes the workspace marker (``pyproject.toml``) so run state
    lands in the temp workspace rather than the orchetto checkout.
    """
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "pyproject.toml").write_text("", encoding="utf-8")
    shutil.copytree(
        PLAYGROUND_DIR,
        ws / "playground",
        ignore=shutil.ignore_patterns("__pycache__"),
    )
    return ws


def wait_for_run(
    ws: Path,
    run_id: str,
    *,
    timeout: float = 60.0,
    poll_interval: float = 0.4,
) -> str:
    """Poll ``orchetto status`` until *run_id* reaches a terminal state.

    Returns the terminal status (``success``/``failed``/``cancelled``).
    Raises ``AssertionError`` with the last output on timeout.
    """
    statuses = re.compile(r"status:\s+(\S+)")
    deadline = time.monotonic() + timeout
    result = None
    while time.monotonic() < deadline:
        result = run_orchetto(ws, "status", run_id)
        match = statuses.search(result.output)
        if match and match.group(1) not in ("running", "pending"):
            return match.group(1)
        time.sleep(poll_interval)
    raise AssertionError(
        f"Run {run_id} did not reach a terminal state within {timeout}s. "
        f"Last output: {result.output if result else '<none>'}"
    )
