"""Python step executor – run ``python`` step sources in isolated subprocesses.

This executor implements the *source* execution mode for Python steps
(Phase 11 initial scope).  Given a :class:`~orchetto.model.defs.StepDef`
with ``kind == "python"`` and a ``source`` path, it:

1. Resolves the source file path relative to the workspace root.
2. Builds the subprocess environment via
   :func:`~orchetto.runtime.env.build_step_env`.
3. Launches ``python <source>`` as a subprocess.
4. Streams stdout and stderr line-by-line to the console and a
   per-step log file.
5. Returns an :class:`~orchetto.executors.base.ExecutorResult`.

The *callable* execution mode (``step.callable``) is left for a later
phase; this executor raises :class:`~orchetto.errors.ExecutionError`
if called with a callable-mode step.
"""

from __future__ import annotations

import subprocess
import sys
import threading
from pathlib import Path
from typing import Any

from orchetto.errors import ExecutionError
from orchetto.executors.base import ExecutorResult, StepExecutor
from orchetto.runtime.env import build_step_env

__all__ = ["PythonStepExecutor"]


class PythonStepExecutor(StepExecutor):
    """Execute Python steps with ``source`` mode in isolated subprocesses.

    The executor uses :data:`sys.executable` as the Python interpreter
    so that the subprocess runs in the same environment as the parent
    process (e.g. the project's virtualenv).
    """

    def execute(
        self,
        step: Any,
        ctx: Any,
        *,
        log_file: Path,
        stream_to_console: bool = True,
        env: dict[str, str] | None = None,
        timeout: float | None = None,
    ) -> ExecutorResult:
        """Execute a Python ``source`` step in a subprocess.

        Args:
            step: The :class:`~orchetto.model.defs.StepDef` to execute.
                Must have ``kind == "python"`` and ``source`` set.
            ctx: The :class:`~orchetto.runtime.context.StepContext` for
                this step.
            log_file: Path to the per-step log file.
            stream_to_console: If ``True``, echo output to the console.
            env: Additional env vars merged on top of the base environment.
            timeout: Optional timeout in seconds.  If the subprocess does
                not finish within this duration, it is killed and the
                step is marked as failed.

        Returns:
            An :class:`ExecutorResult`.

        Raises:
            ExecutionError: If the step is not a ``source``-mode Python
                step or the source file does not exist.
        """
        from orchetto.model.defs import STEP_PYTHON

        if step.kind != STEP_PYTHON:
            raise ExecutionError(
                f"PythonStepExecutor cannot execute step {step.name!r} of kind {step.kind!r}"
            )
        if not step.source:
            raise ExecutionError(
                f"Step {step.name!r} has no 'source'; PythonStepExecutor "
                f"only supports source-mode execution (callable mode is not yet implemented)"
            )

        # Resolve the source path relative to the workspace root.
        workspace_root = Path(ctx.workspace_root)
        source_path = Path(step.source)
        if not source_path.is_absolute():
            source_path = workspace_root / source_path
        source_path = source_path.resolve()

        if not source_path.is_file():
            raise ExecutionError(
                f"Python step {step.name!r} source file does not exist: {source_path}"
            )

        # Build the subprocess environment.
        # The context file is expected to already be written to disk by
        # the engine; we pass its path via the env var.
        from orchetto.runtime.context import step_context_file

        context_file = step_context_file(_paths_from_ctx(ctx), ctx.run_id, ctx.step_name)
        step_env = build_step_env(ctx, str(context_file), base_env=env)

        # Build the command.
        cmd = [sys.executable, str(source_path)]

        # Prepare the log file directory.
        log_file.parent.mkdir(parents=True, exist_ok=True)

        prefix = f"[{ctx.step_name}] "

        stdout_lines: list[str] = []
        stderr_lines: list[str] = []
        log_lock = threading.Lock()
        returncode: int | None = None
        timed_out = False

        with open(log_file, "w", encoding="utf-8") as log_fh:
            log_fh.write(f"=== Step: {ctx.step_name} (run {ctx.run_id}) ===\n")
            log_fh.write(f"=== Command: {' '.join(cmd)} ===\n")
            log_fh.flush()

            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env=step_env,
                cwd=str(workspace_root),
                text=True,
                bufsize=1,
            )

            stdout_thread = threading.Thread(
                target=_capture_stream,
                args=(proc.stdout, log_fh, stream_to_console, prefix, stdout_lines, log_lock),
            )
            stderr_thread = threading.Thread(
                target=_capture_stream,
                args=(
                    proc.stderr,
                    log_fh,
                    stream_to_console,
                    prefix,
                    stderr_lines,
                    log_lock,
                    "STDERR",
                ),
            )
            try:
                stdout_thread.start()
                stderr_thread.start()

                try:
                    returncode = proc.wait(timeout=timeout)
                except subprocess.TimeoutExpired:
                    timed_out = True
                    proc.kill()
                    returncode = proc.wait()

                stdout_thread.join()
                stderr_thread.join()
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait()
                stdout_thread.join(timeout=5)
                stderr_thread.join(timeout=5)

            log_fh.write(f"=== Exit code: {returncode} ===\n")
            if timed_out:
                log_fh.write(f"=== Timed out after {timeout}s ===\n")

        stdout = "\n".join(stdout_lines)
        stderr = "\n".join(stderr_lines)

        if returncode == 0 and not timed_out:
            return ExecutorResult(
                success=True,
                returncode=returncode,
                stdout=stdout,
                stderr=stderr,
                log_file=log_file,
            )

        error = f"Step {step.name!r} exited with code {returncode}"
        if timed_out:
            error = f"Step {step.name!r} timed out after {timeout}s"

        return ExecutorResult(
            success=False,
            returncode=returncode if returncode is not None else -1,
            stdout=stdout,
            stderr=stderr,
            log_file=log_file,
            error=error,
        )


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _capture_stream(
    stream: Any,
    log_fh: Any,
    stream_to_console: bool,
    prefix: str,
    lines: list[str],
    log_lock: threading.Lock,
    label: str = "",
) -> None:
    """Read lines from *stream*, append to *lines*, write to log and console.

    Uses *log_lock* to synchronise writes to the shared log file handle.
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
        if stream_to_console:
            print(f"{console_prefix}{line}", file=sys.stderr if label else sys.stdout)


def _paths_from_ctx(ctx: Any):
    """Build a StoragePaths from a StepContext's workspace_root."""
    from orchetto.storage.paths import StoragePaths

    return StoragePaths(Path(ctx.workspace_root))
