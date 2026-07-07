"""Console renderer for pipeline events.

This module provides a :class:`ConsoleRenderer` that formats event
dictionaries (as stored in the JSONL event stream) into human-readable,
step-scoped console output.  It distinguishes:

* **stdout** – plain output lines, prefixed with the step name.
* **stderr** – error/warning lines, prefixed and coloured red.
* **validation** – validator results, coloured green/red/yellow.
* **status transitions** – run/step started/finished/failed, coloured and
  marked with unicode arrows.

For notebook steps, cell identifiers (e.g. ``[cell 3]``) are included in
the prefix when the event carries a ``cell`` field.

The renderer uses :mod:`typer` for terminal colours so it stays consistent
with the rest of the CLI.
"""

from __future__ import annotations

import sys
from typing import Any, TextIO

import typer

__all__ = ["ConsoleRenderer", "replay_events"]

# Unicode markers for status transitions.
_RUN_START = "\u25b6"  # ▶
_RUN_END = "\u25a0"  # ■
_STEP_START = "\u25b8"  # ▸
_STEP_OK = "\u2713"  # ✓
_STEP_CACHED = "\u2248"  # ≈
_STEP_FAIL = "\u2717"  # ✗
_VALIDATE_OK = "\u2713"  # ✓
_VALIDATE_FAIL = "\u2717"  # ✗
_VALIDATE_WARN = "\u26a0"  # ⚠
_ARTEFACT = "\u25c7"  # ◇
_RENDER_FAIL = "\u2717"  # ✗


class ConsoleRenderer:
    """Render pipeline events to the terminal.

    The renderer is callable – pass it as an ``on_event`` callback to
    :func:`~orchetto.runtime.engine.execute_plan` or call
    :meth:`render` directly.

    Args:
        stdout: Stream for stdout and status messages (defaults to
            ``sys.stdout``).
        stderr: Stream for stderr messages (defaults to ``sys.stderr``).
        use_colors: If ``True``, use ANSI colours via :mod:`typer`.
            Defaults to ``True``.
    """

    def __init__(
        self,
        *,
        stdout: TextIO | None = None,
        stderr: TextIO | None = None,
        use_colors: bool = True,
    ) -> None:
        self._stdout = stdout or sys.stdout
        self._stderr = stderr or sys.stderr
        self._use_colors = use_colors

    def __call__(self, event: dict[str, Any]) -> None:
        """Render *event* to the appropriate stream."""
        self.render(event)

    def render(self, event: dict[str, Any]) -> None:
        """Render a single event to the console."""
        etype = event.get("type", "")
        handler = _HANDLERS.get(etype)
        if handler is not None:
            handler(self, event)

    # -- individual renderers ---------------------------------------------

    def _emit(self, text: str, *, color: str | None = None, err: bool = False) -> None:
        """Write *text* to the appropriate stream with optional colour."""
        stream = self._stderr if err else self._stdout
        if color and self._use_colors:
            typer.secho(text, fg=color, file=stream)
        else:
            print(text, file=stream)

    def _render_run_started(self, event: dict[str, Any]) -> None:
        run_id = event.get("run_id", "")
        pipeline = event.get("pipeline", "")
        label = f"{_RUN_START} Run {run_id} started"
        if pipeline:
            label += f"  ({pipeline})"
        self._emit(label, color=typer.colors.CYAN, err=True)

    def _render_run_finished(self, event: dict[str, Any]) -> None:
        run_id = event.get("run_id", "")
        status = event.get("status", "")
        label = f"{_RUN_END} Run {run_id} finished  ({status})"
        color = typer.colors.GREEN if status == "success" else typer.colors.RED
        self._emit(label, color=color, err=True)

    def _render_step_started(self, event: dict[str, Any]) -> None:
        step = event.get("step", "?")
        kind = event.get("kind", "")
        label = f"  {_STEP_START} [{step}] Started"
        if kind:
            label += f"  ({kind})"
        self._emit(label, color=typer.colors.CYAN, err=True)

    def _render_step_finished(self, event: dict[str, Any]) -> None:
        step = event.get("step", "?")
        rc = event.get("returncode", 0)
        label = f"  {_STEP_OK} [{step}] Finished  (exit {rc})"
        self._emit(label, color=typer.colors.GREEN, err=True)

    def _render_step_failed(self, event: dict[str, Any]) -> None:
        step = event.get("step", "?")
        error = event.get("error", "")
        rc = event.get("returncode")
        label = f"  {_STEP_FAIL} [{step}] Failed"
        if rc is not None:
            label += f"  (exit {rc})"
        if error:
            label += f": {error}"
        self._emit(label, color=typer.colors.RED, err=True)

    def _render_step_cached(self, event: dict[str, Any]) -> None:
        step = event.get("step", "?")
        label = f"  {_STEP_CACHED} [{step}] Cached  (skipped – cache hit)"
        self._emit(label, color=typer.colors.YELLOW, err=True)

    def _render_step_stdout(self, event: dict[str, Any]) -> None:
        step = event.get("step", "?")
        line = event.get("line", "")
        cell = event.get("cell")
        prefix = f"[{step}]"
        if cell is not None:
            prefix += f" [cell {cell}]"
        self._emit(f"  {prefix} {line}")

    def _render_step_stderr(self, event: dict[str, Any]) -> None:
        step = event.get("step", "?")
        line = event.get("line", "")
        cell = event.get("cell")
        prefix = f"[{step}]"
        if cell is not None:
            prefix += f" [cell {cell}]"
        self._emit(f"  {prefix} STDERR: {line}", color=typer.colors.RED, err=True)

    def _render_validation(self, event: dict[str, Any], marker: str, color: str) -> None:
        step = event.get("step", "?")
        validator = event.get("validator", "?")
        summary = event.get("summary", "")
        target = event.get("target", "")
        label = f"    {marker} [{step}] {validator}"
        if target:
            label += f" ({target})"
        label += f": {summary}"
        self._emit(label, color=color, err=True)

    def _render_validation_passed(self, event: dict[str, Any]) -> None:
        self._render_validation(event, _VALIDATE_OK, typer.colors.GREEN)

    def _render_validation_failed(self, event: dict[str, Any]) -> None:
        self._render_validation(event, _VALIDATE_FAIL, typer.colors.RED)

    def _render_validation_warned(self, event: dict[str, Any]) -> None:
        self._render_validation(event, _VALIDATE_WARN, typer.colors.YELLOW)

    def _render_artefact_registered(self, event: dict[str, Any]) -> None:
        step = event.get("step", "?")
        asset = event.get("asset", "?")
        path = event.get("path", "")
        label = f"    {_ARTEFACT} [{step}] Artefact registered: {asset}"
        if path:
            label += f"  -> {path}"
        self._emit(label, color=typer.colors.BLUE, err=True)

    def _render_render_failed(self, event: dict[str, Any]) -> None:
        step = event.get("step", "?")
        fmt = event.get("format", "?")
        error = event.get("error", "")
        label = f"    {_RENDER_FAIL} [{step}] Render failed: {fmt}"
        if error:
            label += f": {error}"
        self._emit(label, color=typer.colors.YELLOW, err=True)


# Dispatch table mapping event types to renderer methods.
_HANDLERS: dict[str, Any] = {
    "run_started": ConsoleRenderer._render_run_started,
    "run_finished": ConsoleRenderer._render_run_finished,
    "step_started": ConsoleRenderer._render_step_started,
    "step_finished": ConsoleRenderer._render_step_finished,
    "step_cached": ConsoleRenderer._render_step_cached,
    "step_failed": ConsoleRenderer._render_step_failed,
    "step_stdout": ConsoleRenderer._render_step_stdout,
    "step_stderr": ConsoleRenderer._render_step_stderr,
    "validation_passed": ConsoleRenderer._render_validation_passed,
    "validation_failed": ConsoleRenderer._render_validation_failed,
    "validation_warned": ConsoleRenderer._render_validation_warned,
    "artefact_registered": ConsoleRenderer._render_artefact_registered,
    "render_failed": ConsoleRenderer._render_render_failed,
}


def replay_events(events: list[dict[str, Any]]) -> None:
    """Replay a list of events to the console in order.

    This is the primary entry point for replaying a run's event stream
    from the JSONL file.  Events are rendered via :class:`ConsoleRenderer`
    in the order they appear in the list.

    Args:
        events: List of event dictionaries (as returned by
            :func:`~orchetto.storage.events.read_events`).
    """
    renderer = ConsoleRenderer()
    for event in events:
        renderer.render(event)
