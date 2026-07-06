"""Bash step executor – run ``bash`` steps in isolated subprocesses.

This executor implements Phase 12 of the plan.  Given a
:class:`~orchetto.model.defs.StepDef` with ``kind == "bash"``, it supports
two execution modes:

* **command** – an inline bash command string (``step.command``).
* **source** – a path to a bash script file (``step.source``).

The executor mirrors the runtime contract of
:class:`~orchetto.executors.python_step.PythonStepExecutor`:

1. Resolves the source file path (for *source* mode) relative to the
   workspace root.
2. Builds the subprocess environment via
   :func:`~orchetto.runtime.env.build_step_env`, additionally injecting
   named input/output path variables so bash scripts can locate artefacts
   without parsing the JSON context file.
3. Launches ``bash`` as a subprocess.
4. Streams stdout and stderr line-by-line to the console and a per-step
   log file.
5. After a successful exit, registers any artefacts found in the declared
   output directories.
6. Returns an :class:`~orchetto.executors.base.ExecutorResult`.
"""

from __future__ import annotations

import hashlib
import os
import signal
import subprocess
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from orchetto.errors import ExecutionError
from orchetto.executors._streaming import capture_stream, paths_from_ctx
from orchetto.executors.base import ExecutorResult, StepExecutor
from orchetto.runtime.env import build_step_env
from orchetto.storage.paths import utc_now_iso

__all__ = ["BashStepExecutor"]


class BashStepExecutor(StepExecutor):
    """Execute Bash steps (``command`` or ``source`` mode) in isolated subprocesses.

    The executor uses ``bash`` from the system ``PATH``.  Environment
    variables injected in addition to the standard ``ORCHETTO_*`` set:

    * ``ORCHETTO_INPUT_<PORT>`` – physical path for each declared input,
      where ``<PORT>`` is the local port name uppercased with
      non-alphanumeric characters replaced by underscores.
    * ``ORCHETTO_OUTPUT_<PORT>`` – allocated output directory for each
      declared output, following the same naming convention.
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
        on_event: Callable[[dict[str, Any]], None] | None = None,
    ) -> ExecutorResult:
        """Execute a Bash step in a subprocess.

        Args:
            step: The :class:`~orchetto.model.defs.StepDef` to execute.
                Must have ``kind == "bash"`` and exactly one of
                ``command`` or ``source`` set.
            ctx: The :class:`~orchetto.runtime.context.StepContext` for
                this step.
            log_file: Path to the per-step log file.
            stream_to_console: If ``True``, echo output to the console.
            env: Additional env vars merged on top of the base environment.
            timeout: Optional timeout in seconds.
            on_event: Optional callback for each stdout/stderr line.
                When provided, direct console printing is suppressed.

        Returns:
            An :class:`ExecutorResult`.

        Raises:
            ExecutionError: If the step is not a bash step, has neither
                ``command`` nor ``source``, or the source file does not
                exist.
        """
        from orchetto.model.defs import STEP_BASH

        if step.kind != STEP_BASH:
            raise ExecutionError(
                f"BashStepExecutor cannot execute step {step.name!r} of kind {step.kind!r}"
            )
        if bool(step.command) == bool(step.source):
            raise ExecutionError(
                f"Step {step.name!r} must have exactly one of 'command' or 'source'"
            )

        workspace_root = Path(ctx.workspace_root)

        # Build the command.
        if step.command:
            cmd = ["bash", "-c", step.command]
        else:
            source_path = Path(step.source)
            if not source_path.is_absolute():
                source_path = workspace_root / source_path
            source_path = source_path.resolve()
            if not source_path.is_file():
                raise ExecutionError(
                    f"Bash step {step.name!r} source file does not exist: {source_path}"
                )
            cmd = ["bash", str(source_path)]

        # Build the subprocess environment.
        from orchetto.runtime.context import step_context_file

        context_file = step_context_file(paths_from_ctx(ctx), ctx.run_id, ctx.step_name)
        step_env = build_step_env(ctx, str(context_file), base_env=env)

        # Inject named input/output path variables.
        for port_name, asset_name in step.inputs.items():
            path = ctx.inputs.get(asset_name)
            if path is not None:
                step_env[_port_env_var("INPUT", port_name)] = path
        for port_name, asset_name in step.outputs.items():
            path = ctx.outputs.get(asset_name)
            if path is not None:
                step_env[_port_env_var("OUTPUT", port_name)] = path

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
            if step.command:
                log_fh.write(f"=== Command: bash -c {step.command!r} ===\n")
            else:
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
                start_new_session=True,
            )

            stdout_thread = threading.Thread(
                target=capture_stream,
                args=(proc.stdout, log_fh, stream_to_console, prefix, stdout_lines, log_lock),
                kwargs={"on_event": on_event, "step_name": ctx.step_name},
            )
            stderr_thread = threading.Thread(
                target=capture_stream,
                args=(
                    proc.stderr,
                    log_fh,
                    stream_to_console,
                    prefix,
                    stderr_lines,
                    log_lock,
                    "STDERR",
                ),
                kwargs={"on_event": on_event, "step_name": ctx.step_name},
            )
            try:
                stdout_thread.start()
                stderr_thread.start()

                try:
                    returncode = proc.wait(timeout=timeout)
                except subprocess.TimeoutExpired:
                    timed_out = True
                    os.killpg(proc.pid, signal.SIGKILL)
                    returncode = proc.wait()

                stdout_thread.join()
                stderr_thread.join()
            finally:
                if proc.poll() is None:
                    os.killpg(proc.pid, signal.SIGKILL)
                    proc.wait()
                if stdout_thread.is_alive():
                    stdout_thread.join(timeout=5)
                if stderr_thread.is_alive():
                    stderr_thread.join(timeout=5)

            log_fh.write(f"=== Exit code: {returncode} ===\n")
            if timed_out:
                log_fh.write(f"=== Timed out after {timeout}s ===\n")

        stdout = "\n".join(stdout_lines)
        stderr = "\n".join(stderr_lines)

        if returncode == 0 and not timed_out:
            # Register artefacts produced in output directories.
            _register_outputs(step, ctx)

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


def _port_env_var(direction: str, port_name: str) -> str:
    """Build an env var name like ``ORCHETTO_INPUT_RAW`` from a port name."""
    safe = "".join(c if c.isalnum() else "_" for c in port_name).upper()
    return f"ORCHETTO_{direction}_{safe}"


def _register_outputs(step: Any, ctx: Any) -> None:
    """Register artefacts found in declared output directories.

    After a successful bash execution, each declared output directory is
    inspected for data files.  All files in the directory are registered
    as part of a single :class:`~orchetto.model.artefact.ArtefactRecord`.

    The record's ``path`` points to the *primary* file (the first
    ``data.*`` file if any exist, otherwise the first file alphabetically).
    The ``files`` list records metadata for every file so downstream
    consumers can locate all outputs.  The aggregate ``hash`` and
    ``size_bytes`` reflect the primary file; per-file hashes are in the
    ``files`` entries.

    This mirrors the behaviour of :func:`~orchetto.runtime_api.save` but
    operates from the parent process since bash subprocesses cannot call
    the Python runtime API.
    """
    from orchetto.model.artefact import ArtefactRecord
    from orchetto.storage import StoragePaths, register_artefact

    paths = StoragePaths(Path(ctx.workspace_root))

    for _port_name, asset_name in step.outputs.items():
        out_dir_str = ctx.outputs.get(asset_name)
        if out_dir_str is None:
            continue
        out_dir = Path(out_dir_str)
        if not out_dir.is_dir():
            continue

        # Collect all regular files in the output directory.
        all_files = sorted(f for f in out_dir.iterdir() if f.is_file())
        if not all_files:
            continue

        # Determine the primary file: prefer data.* convention, else first file.
        data_files = [f for f in all_files if f.name.startswith("data.")]
        primary = data_files[0] if data_files else all_files[0]

        # Build per-file metadata for all files.
        file_entries: list[dict[str, Any]] = []
        for f in all_files:
            file_entries.append(_hash_file(f))

        primary_entry = next(e for e in file_entries if e["path"] == str(primary))
        primary_fmt = primary.suffix.lstrip(".") or "bin"

        record = ArtefactRecord(
            asset_name=asset_name,
            run_id=ctx.run_id,
            producer_step=ctx.step_name,
            path=str(primary),
            format=primary_fmt,
            hash=primary_entry["hash"],
            size_bytes=primary_entry["size_bytes"],
            created_at=utc_now_iso(),
            metadata={"file_count": len(all_files)},
            files=file_entries,
        )
        try:
            register_artefact(paths, record)
        except Exception as exc:
            raise ExecutionError(f"Failed to register artefact {asset_name!r}: {exc}") from exc


def _hash_file(path: Path) -> dict[str, Any]:
    """Compute SHA-256 hash and size for *path* and return a metadata dict."""
    h = hashlib.sha256()
    size = 0
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
            size += len(chunk)
    return {
        "path": str(path),
        "format": path.suffix.lstrip(".") or "bin",
        "hash": f"sha256:{h.hexdigest()}",
        "size_bytes": size,
    }
