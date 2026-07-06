"""Notebook step executor – execute notebooks in a fresh kernel.

This executor implements Phase 16 (notebook execution) and Phase 17
(notebook source formats) of the plan.  Given a
:class:`~orchetto.model.defs.StepDef` with ``kind == "notebook"`` and a
``source`` path, it:

1. Loads the notebook source.  ``.ipynb`` files are read directly via
   :mod:`nbformat`; text formats (``.py``, ``.md``, ``.Rmd``, ``.R``,
   ``.jl``, ``.qmd``) are converted to notebook form via :mod:`jupytext`.
2. Injects a runtime initialization cell that imports the orchetto
   runtime API (``load``, ``save``, ``input_path``, ``output_path``,
   ``ctx``).
3. Executes the notebook in a fresh kernel using :mod:`nbclient`.
4. Streams cell boundaries and outputs to the console and log file.
5. Saves the executed notebook to
   ``.orchetto/runs/<run_id>/executed/<step_name>.ipynb``.
6. Preserves the partial notebook on failure.

The kernel is started with ``ORCHETTO_*`` environment variables and the
workspace root as its working directory, so :mod:`orchetto.runtime_api`
can resolve the step context and relative paths work as expected.
"""

from __future__ import annotations

import hashlib
import sys
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from orchetto.errors import ExecutionError
from orchetto.executors._streaming import paths_from_ctx
from orchetto.executors.base import ExecutorResult, StepExecutor
from orchetto.runtime.env import build_step_env

__all__ = ["NotebookStepExecutor"]

# Source code injected as the first cell so notebook authors can use
# ``load()``, ``save()``, etc. without explicit imports.
_INIT_CELL_SOURCE = "from orchetto.runtime_api import ctx, load, save, input_path, output_path"


class NotebookStepExecutor(StepExecutor):
    """Execute notebook steps in a fresh kernel via nbclient.

    Supports both ``.ipynb`` files (read via :mod:`nbformat`) and
    Jupytext text formats (``.py``, ``.md``, ``.Rmd``, ``.R``, ``.jl``,
    ``.qmd``) which are converted to notebook form at execution time.
    The ``kind="notebook"`` declaration on the step disambiguates intent
    — there is no magic detection based on file content.

    The kernel is started with the ``ORCHETTO_*`` environment variables
    set, so :mod:`orchetto.runtime_api` resolves the step context
    correctly.  An initialization cell is prepended to the notebook to
    import the runtime API.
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
        """Execute a notebook step in a fresh kernel.

        Args:
            step: The :class:`~orchetto.model.defs.StepDef` to execute.
                Must have ``kind == "notebook"`` and ``source`` set.
            ctx: The :class:`~orchetto.runtime.context.StepContext` for
                this step.
            log_file: Path to the per-step log file.
            stream_to_console: If ``True``, echo output to the console.
            env: Additional env vars merged on top of the base environment.
            timeout: Optional timeout in seconds.
            on_event: Optional callback for each stdout/stderr line.
                When provided, direct console printing is suppressed.
                Events from notebook execution include a ``cell`` field
                with the cell index for cell-scoped output.

        Returns:
            An :class:`ExecutorResult`.  On success, ``extra`` contains
            ``"executed_notebook"`` with the path to the saved notebook.
            On failure, the partial notebook is still saved.

        Raises:
            ExecutionError: If the step is not a notebook step, the
                source file does not exist, the source extension is not
                a supported notebook format, or nbclient/nbformat (and
                jupytext for text formats) are not installed.
        """
        from orchetto.model.defs import STEP_NOTEBOOK

        if step.kind != STEP_NOTEBOOK:
            raise ExecutionError(
                f"NotebookStepExecutor cannot execute step {step.name!r} of kind {step.kind!r}"
            )
        if not step.source:
            raise ExecutionError(f"Step {step.name!r} has no 'source'")

        # Lazily import notebook libraries.
        try:
            import nbformat
        except ImportError:
            raise ExecutionError(
                "nbformat is required for notebook execution. Install with: pip install nbformat"
            ) from None
        try:
            from nbclient import NotebookClient
        except ImportError:
            raise ExecutionError(
                "nbclient is required for notebook execution. Install with: pip install nbclient"
            ) from None

        # Resolve the source path relative to the workspace root.
        workspace_root = Path(ctx.workspace_root)
        source_path = Path(step.source)
        if not source_path.is_absolute():
            source_path = workspace_root / source_path
        source_path = source_path.resolve()

        if not source_path.is_file():
            raise ExecutionError(
                f"Notebook step {step.name!r} source file does not exist: {source_path}"
            )

        # Load the notebook.  ``.ipynb`` files are read directly by
        # nbformat; text formats (``.py``, ``.md``, etc.) are converted
        # to notebook form by Jupytext.
        suffix = source_path.suffix
        if suffix == ".ipynb":
            try:
                nb = nbformat.read(source_path, as_version=4)
            except Exception as exc:
                raise ExecutionError(f"Failed to read notebook {source_path}: {exc}") from exc
        else:
            try:
                import jupytext
            except ImportError:
                raise ExecutionError(
                    "jupytext is required to execute text-notebook formats "
                    f"({suffix}). Install with: pip install jupytext"
                ) from None
            try:
                nb = jupytext.read(source_path)
            except Exception as exc:
                raise ExecutionError(f"Failed to read text notebook {source_path}: {exc}") from exc

        # Inject the runtime initialization cell at the beginning.
        init_cell = nbformat.v4.new_code_cell(source=_INIT_CELL_SOURCE)
        nb.cells.insert(0, init_cell)

        # Build the kernel environment.
        from orchetto.runtime.context import step_context_file
        from orchetto.storage.paths import normalize_asset_name

        context_file = step_context_file(paths_from_ctx(ctx), ctx.run_id, ctx.step_name)
        step_env = build_step_env(ctx, str(context_file), base_env=env)

        # Prepare output paths.  A short hash of the step name is appended
        # to avoid collisions between steps whose names normalise to the
        # same filesystem component (e.g. ``step:a`` vs ``step_a``).
        paths = paths_from_ctx(ctx)
        executed_dir = paths.executed_dir(ctx.run_id)
        executed_dir.mkdir(parents=True, exist_ok=True)
        name_hash = hashlib.sha256(step.name.encode()).hexdigest()[:8]
        executed_path = executed_dir / f"{normalize_asset_name(step.name)}_{name_hash}.ipynb"

        log_file.parent.mkdir(parents=True, exist_ok=True)

        prefix = f"[{ctx.step_name}] "
        stdout_lines: list[str] = []
        stderr_lines: list[str] = []
        log_lock = threading.Lock()

        # Determine the kernel name from the notebook's metadata, falling
        # back to ``python3`` if not specified.
        kernel_name = nb.metadata.get("kernelspec", {}).get("name", "python3")

        with open(log_file, "w", encoding="utf-8") as log_fh:
            log_fh.write(f"=== Step: {ctx.step_name} (run {ctx.run_id}) ===\n")
            log_fh.write(f"=== Notebook: {source_path} ===\n")
            log_fh.flush()

            # -- streaming helpers (closures over log_fh) ---------------
            def emit(line: str, *, label: str = "", cell: int | None = None) -> None:
                """Write *line* to log, capture list, and optionally console.

                When *on_event* is provided, emit a structured event
                instead of printing directly.  The *cell* field is
                included in the event when available.
                """
                with log_lock:
                    log_fh.write(line + "\n")
                    log_fh.flush()
                (stderr_lines if label else stdout_lines).append(line)
                if on_event is not None:
                    event: dict[str, Any] = {
                        "type": "step_stderr" if label else "step_stdout",
                        "step": ctx.step_name,
                        "line": line,
                    }
                    if cell is not None:
                        event["cell"] = cell
                    on_event(event)
                elif stream_to_console:
                    p = f"{prefix}{label}: " if label else prefix
                    if cell is not None:
                        p = (
                            f"{prefix}[cell {cell}] {label}: "
                            if label
                            else f"{prefix}[cell {cell}] "
                        )
                    print(f"{p}{line}", file=sys.stderr if label else sys.stdout)

            def on_cell_start(cell: Any, cell_index: int, **kw: Any) -> None:
                """Print cell boundary and source before execution."""
                if cell.get("cell_type") != "code":
                    return
                source = _cell_source(cell)
                emit(f"--- Cell {cell_index} ---", cell=cell_index)
                for line in source.splitlines():
                    emit(line, cell=cell_index)

            def on_cell_executed(cell: Any, cell_index: int, **kw: Any) -> None:
                """Stream cell outputs after execution."""
                for output in cell.get("outputs", []):
                    otype = output.get("output_type", "")
                    if otype == "stream":
                        text = output.get("text", "")
                        name = output.get("name", "stdout")
                        label = "STDERR" if name == "stderr" else ""
                        for line in text.rstrip("\n").splitlines() or [""]:
                            emit(line, label=label, cell=cell_index)
                    elif otype == "error":
                        ename = output.get("ename", "Error")
                        evalue = output.get("evalue", "")
                        emit(f"{ename}: {evalue}", label="STDERR", cell=cell_index)
                        for line in output.get("traceback", []):
                            emit(line, label="STDERR", cell=cell_index)

            # -- create client and execute --------------------------------
            client = NotebookClient(
                nb,
                timeout=timeout,
                kernel_name=kernel_name,
                allow_errors=False,
            )
            client.on_cell_start = on_cell_start
            client.on_cell_executed = on_cell_executed

            try:
                # Pass env and cwd through to the kernel subprocess via
                # nbclient's kwargs forwarding (execute -> start_kernel ->
                # Popen).  This avoids mutating os.environ and sets the
                # kernel's working directory to the workspace root.
                client.execute(env=step_env, cwd=str(workspace_root))
            except Exception as exc:
                # Save partial notebook (cells up to and including the
                # failing one have their outputs populated).  Best-effort:
                # don't let a write failure mask the original error.
                try:
                    nbformat.write(nb, str(executed_path))
                except Exception:
                    pass
                msg = _extract_error_message(exc)
                log_fh.write(f"=== Error: {msg} ===\n")
                return ExecutorResult(
                    success=False,
                    returncode=1,
                    stdout="\n".join(stdout_lines),
                    stderr="\n".join(stderr_lines),
                    log_file=log_file,
                    error=msg,
                    extra={"executed_notebook": str(executed_path)},
                )

            # Save the fully executed notebook.
            nbformat.write(nb, str(executed_path))
            log_fh.write("=== Exit code: 0 ===\n")

        return ExecutorResult(
            success=True,
            returncode=0,
            stdout="\n".join(stdout_lines),
            stderr="\n".join(stderr_lines),
            log_file=log_file,
            extra={"executed_notebook": str(executed_path)},
        )


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _cell_source(cell: Any) -> str:
    """Extract the source text from a notebook cell (str or list of str)."""
    source = cell.get("source", "")
    if isinstance(source, list):
        source = "".join(source)
    return source


def _extract_error_message(exc: Exception) -> str:
    """Extract a human-readable error message from a nbclient exception."""
    ename = getattr(exc, "ename", None) or type(exc).__name__
    evalue = getattr(exc, "evalue", None) or str(exc)
    return f"{ename}: {evalue}"
