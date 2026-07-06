"""Shared streaming and context helpers for step executors.

These utilities were originally private to
:mod:`orchetto.executors.python_step` but are needed by
:mod:`orchetto.executors.bash` (and future executors) as well.
Extracting them here avoids cross-module imports of underscore-prefixed
private functions.
"""

from __future__ import annotations

import sys
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

__all__ = ["capture_stream", "paths_from_ctx"]


def capture_stream(
    stream: Any,
    log_fh: Any,
    stream_to_console: bool,
    prefix: str,
    lines: list[str],
    log_lock: threading.Lock,
    label: str = "",
    on_event: Callable[[dict[str, Any]], None] | None = None,
    step_name: str = "",
) -> None:
    """Read lines from *stream*, append to *lines*, write to log and console.

    Uses *log_lock* to synchronise writes to the shared log file handle.

    When *on_event* is provided, it is called with a ``step_stdout`` or
    ``step_stderr`` event dict for each line, and direct console printing
    is suppressed (the callback is expected to handle rendering).
    """
    assert stream is not None
    console_prefix = prefix
    if label:
        console_prefix = f"{prefix}{label}: "
    for raw in stream:
        line = raw.rstrip("\n")
        lines.append(line)
        with log_lock:
            log_fh.write(line + "\n")
            log_fh.flush()
        if on_event is not None:
            event: dict[str, Any] = {
                "type": "step_stderr" if label else "step_stdout",
                "step": step_name,
                "line": line,
            }
            on_event(event)
        elif stream_to_console:
            print(f"{console_prefix}{line}", file=sys.stderr if label else sys.stdout)


def paths_from_ctx(ctx: Any):
    """Build a StoragePaths from a StepContext's workspace_root."""
    from orchetto.storage.paths import StoragePaths

    return StoragePaths(Path(ctx.workspace_root))
