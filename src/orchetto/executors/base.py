"""Executor interface – abstract base for step executors.

A :class:`StepExecutor` knows how to run a single step in an isolated
subprocess.  The executor receives the step's runtime context (already
serialized to a file by the engine) and is responsible for:

1. Launching the subprocess with the correct interpreter / command.
2. Injecting runtime context environment variables.
3. Capturing stdout and stderr line-by-line.
4. Streaming each line to the console and a per-step log file.
5. Returning an :class:`ExecutorResult` describing the outcome.

The engine (:mod:`orchetto.runtime.engine`) owns the event stream and
emits ``step_started`` / ``step_finished`` / ``step_failed`` events;
the executor focuses on process management and output streaming.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from orchetto.model.defs import StepDef
    from orchetto.runtime.context import StepContext

__all__ = [
    "ExecutorResult",
    "StepExecutor",
]


# ---------------------------------------------------------------------------
# Result
# ---------------------------------------------------------------------------


@dataclass
class ExecutorResult:
    """Outcome of a single step execution.

    Attributes:
        success: ``True`` if the subprocess exited with code 0.
        returncode: The subprocess exit code.
        stdout: Captured stdout (joined lines).
        stderr: Captured stderr (joined lines).
        log_file: Path to the per-step log file.
        error: Error message when the step failed (``None`` on success).
    """

    success: bool
    returncode: int
    stdout: str = ""
    stderr: str = ""
    log_file: Path | None = None
    error: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)


# ---------------------------------------------------------------------------
# Abstract executor
# ---------------------------------------------------------------------------


class StepExecutor(ABC):
    """Abstract base class for step executors.

    Subclasses implement :meth:`execute`, which runs a single step and
    returns an :class:`ExecutorResult`.
    """

    @abstractmethod
    def execute(
        self,
        step: StepDef,
        ctx: StepContext,
        *,
        log_file: Path,
        stream_to_console: bool = True,
        env: dict[str, str] | None = None,
        timeout: float | None = None,
        on_event: Callable[[dict[str, Any]], None] | None = None,
    ) -> ExecutorResult:
        """Execute *step* in an isolated subprocess.

        Args:
            step: The step definition to execute.
            ctx: The serialized runtime context for this step.
            log_file: Path to the per-step log file.  The executor
                appends stdout/stderr lines to this file.
            stream_to_console: If ``True``, print output lines to the
                console in real time.
            env: Additional environment variables to inject (merged on
                top of the current process environment).
            timeout: Optional timeout in seconds.  If the subprocess
                does not finish within this duration, it is killed and
                the step is marked as failed.
            on_event: Optional callback invoked for each stdout/stderr
                line event.  When provided, the callback handles console
                rendering and event persistence; direct console printing
                is suppressed.

        Returns:
            An :class:`ExecutorResult` describing the outcome.
        """
        raise NotImplementedError
