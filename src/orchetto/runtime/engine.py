"""Execution engine – run an :class:`~orchetto.runtime.planner.ExecutionPlan`.

This module implements Phase 11 (engine loop) of the plan.  The engine
iterates over the planned steps in order, and for each step:

1. Emits a ``step_started`` event to the run's JSONL event stream.
2. Allocates output directories for each output asset.
3. Resolves input paths (external assets use their URI; produced
   assets use the latest registered artefact path).
4. Builds and serializes a :class:`~orchetto.runtime.context.StepContext`.
5. Invokes the appropriate :class:`~orchetto.executors.base.StepExecutor`.
6. Emits ``step_stdout`` / ``step_stderr`` events for captured output.
7. Emits ``step_finished`` or ``step_failed`` events.
8. Updates the :class:`~orchetto.model.run.RunRecord` step status.

For MVP, execution stops on the first failing step.
"""

from __future__ import annotations

import hashlib
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from orchetto.errors import ExecutionError, StorageError
from orchetto.executors.base import ExecutorResult, StepExecutor
from orchetto.model.defs import STEP_NOTEBOOK, ExternalAssetDef, PipelineDef, StepDef
from orchetto.model.run import (
    RUN_CANCELLED,
    RUN_FAILED,
    RUN_RUNNING,
    RUN_SUCCESS,
    RunRecord,
)
from orchetto.model.validation import FAIL, PASS, WARN
from orchetto.runtime.context import StepContext, write_step_context
from orchetto.runtime.params import coerce_step_params
from orchetto.runtime.planner import STATUS_BLOCKED, STATUS_CACHED, STATUS_PENDING, ExecutionPlan
from orchetto.storage.artefacts import create_artefact_version_dir, get_latest_artefact
from orchetto.storage.events import append_event
from orchetto.storage.paths import StoragePaths, normalize_asset_name, utc_now_iso
from orchetto.storage.runs import save_run_record
from orchetto.validation.core import (
    ValidationBatch,
    persist_validation_results,
    run_validators,
)

__all__ = ["execute_plan", "get_executor"]

# Step status constants for the run record.
STEP_RUNNING = "running"
STEP_SUCCESS = "success"
STEP_FAILED = "failed"
STEP_SKIPPED = "skipped"
STEP_CACHED = "cached"


# ---------------------------------------------------------------------------
# Executor registry
# ---------------------------------------------------------------------------

_default_executors: dict[str, StepExecutor] = {}
_default_executors_lock = threading.Lock()


def _ensure_default_executors() -> dict[str, StepExecutor]:
    """Lazily build the default executor map (one instance per kind)."""
    if not _default_executors:
        with _default_executors_lock:
            if not _default_executors:
                from orchetto.executors.bash import BashStepExecutor
                from orchetto.executors.notebook import NotebookStepExecutor
                from orchetto.executors.python_step import PythonStepExecutor
                from orchetto.executors.sql import SqlStepExecutor
                from orchetto.model.defs import STEP_BASH, STEP_NOTEBOOK, STEP_PYTHON, STEP_SQL

                _default_executors[STEP_PYTHON] = PythonStepExecutor()
                _default_executors[STEP_BASH] = BashStepExecutor()
                _default_executors[STEP_NOTEBOOK] = NotebookStepExecutor()
                _default_executors[STEP_SQL] = SqlStepExecutor()
    return _default_executors


def get_executor(step: StepDef) -> StepExecutor:
    """Return the appropriate executor for *step*.

    Args:
        step: The step definition.

    Returns:
        A :class:`StepExecutor` instance for the step's kind.

    Raises:
        ExecutionError: If no executor is registered for the step kind.
    """
    executors = _ensure_default_executors()
    executor = executors.get(step.kind)
    if executor is None:
        raise ExecutionError(
            f"No executor registered for step kind {step.kind!r} (step {step.name!r})"
        )
    return executor


# ---------------------------------------------------------------------------
# Main entry point
# ---------------------------------------------------------------------------


def execute_plan(
    pipeline_def: PipelineDef,
    plan: ExecutionPlan,
    workspace_root: Path,
    *,
    stream_to_console: bool = True,
    paths: StoragePaths | None = None,
    on_event: Callable[[dict[str, Any]], None] | None = None,
    cancel_check: Callable[[], bool] | None = None,
) -> RunRecord:
    """Execute an :class:`ExecutionPlan` and return the updated run record.

    The engine creates a :class:`RunRecord` (if *paths* already has one,
    it is loaded), iterates over the planned steps, and invokes the
    appropriate executor for each ``pending`` step.  Execution stops on
    the first failure (MVP behaviour).

    If *cancel_check* is provided, it is called before each step.  When
    it returns ``True``, execution stops and the run is marked as
    ``cancelled``.  Logs and artefacts from already-completed steps are
    preserved.

    Args:
        pipeline_def: The pipeline definition (used to look up step
            definitions and external asset URIs).
        plan: The execution plan to run.
        workspace_root: Absolute path to the workspace root.
        stream_to_console: If ``True``, stream step output to the console.
        paths: Optional :class:`StoragePaths` instance.  If ``None``, one
            is constructed from *workspace_root*.
        on_event: Optional callback invoked for every event (run lifecycle,
            step lifecycle, stdout/stderr, validation, artefact registration).
            When provided, the callback handles console rendering and
            ``stream_to_console`` is ignored by executors.
        cancel_check: Optional callable that returns ``True`` when the
            run should be cancelled (e.g. via SIGINT/SIGTERM).

    Returns:
        The updated :class:`RunRecord`.
    """
    if paths is None:
        paths = StoragePaths(workspace_root)

    run_id = plan.run_id

    # Load or create the run record.
    from orchetto.storage.runs import load_run_record

    try:
        record = load_run_record(paths, run_id)
    except StorageError:
        record = RunRecord(
            run_id=run_id,
            pipeline_name=pipeline_def.name,
            status=RUN_RUNNING,
            mode=plan.mode,
            targets=list(plan.targets),
            created_at=utc_now_iso(),
        )

    record.status = RUN_RUNNING
    record.started_at = utc_now_iso()
    save_run_record(paths, record)

    # Emit run_started event.
    _emit_event(
        paths,
        run_id,
        on_event,
        {
            "type": "run_started",
            "run_id": run_id,
            "pipeline": pipeline_def.name,
            "mode": plan.mode,
            "targets": list(plan.targets),
        },
    )

    # Build step lookup.
    step_map: dict[str, StepDef] = {s.name: s for s in pipeline_def.steps}
    external_map: dict[str, str] = {a.name: a.uri for a in pipeline_def.external_assets}
    external_defs: dict[str, ExternalAssetDef] = {a.name: a for a in pipeline_def.external_assets}

    # Execute each planned step.
    _finished = False
    try:
        for planned_step in plan.steps:
            # Check for cancellation before each step.
            if cancel_check is not None and cancel_check():
                record.status = RUN_CANCELLED
                record.finished_at = utc_now_iso()
                save_run_record(paths, record)
                _emit_event(
                    paths,
                    run_id,
                    on_event,
                    {"type": "run_finished", "run_id": run_id, "status": RUN_CANCELLED},
                )
                _finished = True
                return record
            if planned_step.status == STATUS_CACHED:
                # Cache hit: skip execution, record as cached, and reuse
                # prior artefact version metadata.
                step = step_map.get(planned_step.step_name)
                if step is not None:
                    for asset_name in step.outputs.values():
                        if asset_name not in record.produced_artifacts:
                            record.produced_artifacts.append(asset_name)
                record.steps[planned_step.step_name] = STEP_CACHED
                _emit_event(
                    paths,
                    run_id,
                    on_event,
                    {"type": "step_cached", "step": planned_step.step_name},
                )
                continue

            if planned_step.status == STATUS_BLOCKED:
                # A required input artefact is unavailable (exclusive mode).
                # Fail the run with a clear error rather than silently skipping.
                record.steps[planned_step.step_name] = STEP_FAILED
                record.status = RUN_FAILED
                record.finished_at = utc_now_iso()
                save_run_record(paths, record)
                _emit_event(
                    paths,
                    run_id,
                    on_event,
                    {
                        "type": "step_failed",
                        "step": planned_step.step_name,
                        "error": planned_step.reason,
                    },
                )
                _emit_event(
                    paths,
                    run_id,
                    on_event,
                    {"type": "run_finished", "run_id": run_id, "status": record.status},
                )
                _finished = True
                return record

            if planned_step.status != STATUS_PENDING:
                # In changed_only mode, cache-hit steps are marked STATUS_SKIPPED
                # with a reason starting "Cache hit".  Emit a step_cached event
                # for observability parity with build mode.
                if planned_step.reason.startswith("Cache hit"):
                    record.steps[planned_step.step_name] = STEP_CACHED
                    _emit_event(
                        paths,
                        run_id,
                        on_event,
                        {"type": "step_cached", "step": planned_step.step_name},
                    )
                else:
                    record.steps[planned_step.step_name] = STEP_SKIPPED
                continue

            step = step_map.get(planned_step.step_name)
            if step is None:
                _emit_event(
                    paths,
                    run_id,
                    on_event,
                    {"type": "step_started", "step": planned_step.step_name, "kind": "unknown"},
                )
                _emit_event(
                    paths,
                    run_id,
                    on_event,
                    {
                        "type": "step_failed",
                        "step": planned_step.step_name,
                        "error": (
                            f"Step {planned_step.step_name!r} not found in pipeline definition"
                        ),
                    },
                )
                record.steps[planned_step.step_name] = STEP_FAILED
                record.status = RUN_FAILED
                record.finished_at = utc_now_iso()
                save_run_record(paths, record)
                _emit_event(
                    paths,
                    run_id,
                    on_event,
                    {"type": "run_finished", "run_id": run_id, "status": record.status},
                )
                _finished = True
                return record

            success = _execute_single_step(
                step=step,
                run_id=run_id,
                paths=paths,
                external_map=external_map,
                external_defs=external_defs,
                stream_to_console=stream_to_console,
                params=record.params,
                on_event=on_event,
            )

            if not success:
                record.steps[step.name] = STEP_FAILED
                record.status = RUN_FAILED
                record.finished_at = utc_now_iso()
                save_run_record(paths, record)
                _emit_event(
                    paths,
                    run_id,
                    on_event,
                    {"type": "run_finished", "run_id": run_id, "status": record.status},
                )
                _finished = True
                return record

            record.steps[step.name] = STEP_SUCCESS
            # Persist after each step so a crash doesn't lose completed steps.
            _update_produced_artifacts(paths, record, step, run_id)
            # Save cache record so future runs can skip this step.
            _save_step_cache(paths, step, run_id, record.params, external_map)
            save_run_record(paths, record)

        # All steps succeeded.
        record.status = RUN_SUCCESS
        record.finished_at = utc_now_iso()
        save_run_record(paths, record)
        _emit_event(
            paths,
            run_id,
            on_event,
            {"type": "run_finished", "run_id": run_id, "status": record.status},
        )
        _finished = True
        return record

    except Exception as exc:
        # Crash protection: mark the run as failed, persist the record
        # with whatever step state was completed, and emit a terminal
        # event so logs-follow terminates.  Logs and artefacts from
        # already-completed steps are preserved on disk.
        record.status = RUN_FAILED
        record.finished_at = utc_now_iso()
        save_run_record(paths, record)
        if not _finished:
            _emit_event(
                paths,
                run_id,
                on_event,
                {
                    "type": "run_finished",
                    "run_id": run_id,
                    "status": RUN_FAILED,
                    "error": f"Unexpected error: {type(exc).__name__}: {exc}",
                },
            )
        raise


# ---------------------------------------------------------------------------
# Internal: single step execution
# ---------------------------------------------------------------------------


def _execute_single_step(
    step: StepDef,
    run_id: str,
    paths: StoragePaths,
    external_map: dict[str, str],
    external_defs: dict[str, ExternalAssetDef],
    *,
    stream_to_console: bool = True,
    params: dict[str, Any] | None = None,
    on_event: Callable[[dict[str, Any]], None] | None = None,
) -> bool:
    """Execute a single step.

    Returns ``True`` on success, ``False`` on failure.

    Validation is performed at two points:

    1. **Before execution** – external asset inputs with validators are
       checked.  If any validator fails, the step is not executed.
    2. **After execution** – step outputs with validators are checked.
       If any validator fails, the step is marked as failed.
    """
    # Emit step_started event.
    _emit_event(
        paths,
        run_id,
        on_event,
        {"type": "step_started", "step": step.name, "kind": step.kind},
    )

    # Resolve inputs, verify external assets exist, and run validators –
    # all in a single deduplicated pass over step.inputs.
    # MVP note: the same external asset is re-validated per consuming step.
    # A cache keyed by (asset_name, run_id) could avoid redundant work but
    # is deferred for simplicity.
    inputs: dict[str, str] = {}
    seen_assets: set[str] = set()
    for _port_name, asset_name in step.inputs.items():
        if asset_name in seen_assets:
            continue
        seen_assets.add(asset_name)

        # Resolve the physical path for this asset.
        try:
            input_path = _resolve_input_path(paths, asset_name, external_map)
        except ExecutionError as exc:
            _emit_event(
                paths,
                run_id,
                on_event,
                {"type": "step_failed", "step": step.name, "error": str(exc)},
            )
            return False
        inputs[asset_name] = input_path

        # For external assets, verify the file exists before execution.
        if asset_name in external_map:
            if not Path(input_path).exists():
                _emit_event(
                    paths,
                    run_id,
                    on_event,
                    {
                        "type": "step_failed",
                        "step": step.name,
                        "error": f"External asset {asset_name!r} not found at {input_path}",
                    },
                )
                return False

            # Run validators if any are declared.
            ext_def = external_defs.get(asset_name)
            if ext_def is not None and ext_def.validators:
                # Source includes the consuming step name to avoid file
                # collisions when multiple steps consume the same external asset.
                batch = run_validators(
                    ext_def.validators,
                    input_path,
                    asset_name,
                    source=f"external:{step.name}",
                )
                persist_validation_results(paths, run_id, batch)
                _emit_validation_events(paths, run_id, step.name, batch, on_event)
                if batch.failed:
                    _emit_event(
                        paths,
                        run_id,
                        on_event,
                        {
                            "type": "step_failed",
                            "step": step.name,
                            "error": (
                                f"External asset validation failed for {asset_name!r}: "
                                + "; ".join(r.summary for r in batch.results if r.status == FAIL)
                            ),
                        },
                    )
                    return False

    # Allocate outputs (keyed by asset name for the runtime API).
    outputs: dict[str, str] = {}
    for _port_name, asset_name in step.outputs.items():
        version_dir = create_artefact_version_dir(paths, asset_name, run_id)
        outputs[asset_name] = str(version_dir)

    # Build and serialize step context.  Param overrides supplied by the
    # CLI arrive as strings; coerce them to the types declared by this
    # step's ParamDefs so scripts receive properly typed values.
    ctx = StepContext(
        run_id=run_id,
        step_name=step.name,
        params=coerce_step_params(step, params),
        inputs=inputs,
        outputs=outputs,
        orchetto_dir=str(paths.pipeline_root),
        workspace_root=str(paths.workspace_root),
    )
    write_step_context(paths, ctx)

    # Determine log file path.  A short hash of the step name is
    # appended to avoid collisions between steps whose names normalize
    # to the same filesystem component (e.g. ``step:a`` vs ``step_a``).
    name_hash = hashlib.sha256(step.name.encode()).hexdigest()[:8]
    log_file = paths.logs_dir(run_id) / f"{normalize_asset_name(step.name)}_{name_hash}.log"

    # Get executor and execute.
    # NOTE: env and timeout are not forwarded to executor.execute() in this
    # MVP.  They default to None for all executor types.  Wiring them through
    # from the engine is deferred to a later phase (e.g. per-step timeout
    # configuration, env injection from pipeline settings).

    # Wrap the on_event callback so that events emitted by the executor
    # (e.g. step_stdout/step_stderr with cell info from notebooks) are
    # also persisted to the JSONL stream.  Without this wrapping, cell
    # metadata would be lost on replay.
    executor_on_event: Callable[[dict[str, Any]], None] | None = None
    if on_event is not None:

        def executor_on_event(event: dict[str, Any]) -> None:
            append_event(paths, run_id, event)
            on_event(event)

    try:
        executor = get_executor(step)
        result: ExecutorResult = executor.execute(
            step,
            ctx,
            log_file=log_file,
            stream_to_console=stream_to_console,
            on_event=executor_on_event,
        )
    except Exception as exc:
        _emit_event(
            paths,
            run_id,
            on_event,
            {"type": "step_failed", "step": step.name, "error": str(exc)},
        )
        return False

    # Persist stdout/stderr lines to the JSONL stream for replay.
    # When on_event is provided, the executor already persisted these
    # in real time (via the wrapped callback above), so we skip the
    # post-hoc emission to avoid duplicates.
    if on_event is None:
        for line in result.stdout.splitlines():
            append_event(
                paths,
                run_id,
                {"type": "step_stdout", "step": step.name, "line": line},
            )
        for line in result.stderr.splitlines():
            append_event(
                paths,
                run_id,
                {"type": "step_stderr", "step": step.name, "line": line},
            )

    # Emit artefact_registered events for outputs that were registered.
    if result.success:
        for asset_name in step.outputs.values():
            metadata_file = paths.artefact_metadata_file(asset_name, run_id)
            if metadata_file.exists():
                _emit_event(
                    paths,
                    run_id,
                    on_event,
                    {
                        "type": "artefact_registered",
                        "step": step.name,
                        "asset": asset_name,
                        "path": str(metadata_file.parent),
                    },
                )

        # Validate step outputs after successful execution.
        # MVP note: the artefact has already been registered on disk by the
        # subprocess (via save() -> register_artefact).  If output validation
        # fails here, the step is marked as failed and _update_produced_artifacts
        # is not called, so the run record excludes it.  However,
        # get_latest_artefact could still return it for future runs.  This is
        # acceptable under the current MVP "stop on first failure" behaviour
        # but should be revisited if the engine is extended to continue past
        # failures.
        for port_name, asset_name in step.outputs.items():
            validators = step.validators.get(port_name)
            if not validators:
                continue
            output_dir = outputs[asset_name]
            batch = run_validators(
                validators,
                output_dir,
                asset_name,
                source=step.name,
            )
            persist_validation_results(paths, run_id, batch)
            _emit_validation_events(paths, run_id, step.name, batch, on_event)
            if batch.failed:
                _emit_event(
                    paths,
                    run_id,
                    on_event,
                    {
                        "type": "step_failed",
                        "step": step.name,
                        "error": (
                            f"Output validation failed for {asset_name!r}: "
                            + "; ".join(r.summary for r in batch.results if r.status == FAIL)
                        ),
                    },
                )
                return False

        # Render notebook outputs if the step declares render formats.
        # Rendering is decoupled from execution: failures emit a
        # ``render_failed`` event but do not cause the step to fail.
        if step.kind == STEP_NOTEBOOK and step.renders:
            executed_nb = result.extra.get("executed_notebook")
            if executed_nb:
                from orchetto.executors.renders import render_notebook

                render_notebook(
                    paths,
                    step.name,
                    run_id,
                    Path(executed_nb),
                    step.renders,
                    on_event=on_event,
                )
            else:
                _emit_event(
                    paths,
                    run_id,
                    on_event,
                    {
                        "type": "render_failed",
                        "step": step.name,
                        "format": ",".join(step.renders),
                        "error": "executed notebook path missing from executor result",
                    },
                )

        # All validations passed — emit step_finished.
        _emit_event(
            paths,
            run_id,
            on_event,
            {"type": "step_finished", "step": step.name, "returncode": result.returncode},
        )
        return True

    _emit_event(
        paths,
        run_id,
        on_event,
        {
            "type": "step_failed",
            "step": step.name,
            "returncode": result.returncode,
            "error": result.error or "",
        },
    )
    return False


# ---------------------------------------------------------------------------
# Internal: validation event emission
# ---------------------------------------------------------------------------


def _emit_validation_events(
    paths: StoragePaths,
    run_id: str,
    step_name: str,
    batch: ValidationBatch,
    on_event: Callable[[dict[str, Any]], None] | None = None,
) -> None:
    """Emit ``validation_passed`` / ``validation_failed`` events for a batch."""
    for result in batch.results:
        event_type = {
            PASS: "validation_passed",
            FAIL: "validation_failed",
            WARN: "validation_warned",
        }.get(result.status, "validation_warned")
        _emit_event(
            paths,
            run_id,
            on_event,
            {
                "type": event_type,
                "step": step_name,
                "target": batch.target_name,
                "validator": result.validator_name,
                "status": result.status,
                "summary": result.summary,
            },
        )


# ---------------------------------------------------------------------------
# Internal: event emission helper
# ---------------------------------------------------------------------------


def _emit_event(
    paths: StoragePaths,
    run_id: str,
    on_event: Callable[[dict[str, Any]], None] | None,
    event: dict[str, Any],
) -> None:
    """Persist *event* to the JSONL stream and invoke *on_event* if provided."""
    append_event(paths, run_id, event)
    if on_event is not None:
        on_event(event)


# ---------------------------------------------------------------------------
# Internal: input path resolution
# ---------------------------------------------------------------------------


def _resolve_input_path(
    paths: StoragePaths,
    asset_name: str,
    external_map: dict[str, str],
) -> str:
    """Resolve the physical path for an input asset.

    For external assets, the URI is resolved relative to the workspace
    root.  For produced assets, the latest registered artefact's
    ``path`` is used.

    Args:
        paths: :class:`StoragePaths` instance.
        asset_name: Logical asset name.
        external_map: Mapping of external asset name -> URI.

    Returns:
        The absolute path string for the asset.

    Raises:
        ExecutionError: If a produced asset has no registered version.
    """
    if asset_name in external_map:
        uri = external_map[asset_name]
        p = Path(uri)
        if not p.is_absolute():
            p = paths.workspace_root / p
        return str(p.resolve())

    # Produced asset: look up the latest artefact record.
    record = get_latest_artefact(paths, asset_name)
    if record is None:
        raise ExecutionError(
            f"Input asset {asset_name!r} has no registered version. "
            f"The producing step may not have been executed yet, "
            f"or its artefact registration may have failed. "
            f"Run the upstream step first or use --force to re-execute."
        )
    return record.path


# ---------------------------------------------------------------------------
# Internal: produced-artefact tracking
# ---------------------------------------------------------------------------


def _update_produced_artifacts(
    paths: StoragePaths,
    record: RunRecord,
    step: StepDef,
    run_id: str,
) -> None:
    """Update ``record.produced_artifacts`` with outputs registered by *step*.

    After a step succeeds, check each declared output asset for a
    ``metadata.json`` in the run's version directory.  If present, the
    artefact was registered (e.g. via ``save()`` in the subprocess) and
    its name is added to ``produced_artifacts`` if not already present.
    """
    for asset_name in step.outputs.values():
        metadata_file = paths.artefact_metadata_file(asset_name, run_id)
        if metadata_file.exists() and asset_name not in record.produced_artifacts:
            record.produced_artifacts.append(asset_name)

    # Also track render artefacts (e.g. <step_name>.ipynb, <step_name>.html).
    if step.renders:
        for fmt in step.renders:
            render_asset = f"{step.name}.{fmt}"
            metadata_file = paths.artefact_metadata_file(render_asset, run_id)
            if metadata_file.exists() and render_asset not in record.produced_artifacts:
                record.produced_artifacts.append(render_asset)


# ---------------------------------------------------------------------------
# Internal: cache record saving
# ---------------------------------------------------------------------------


def _save_step_cache(
    paths: StoragePaths,
    step: StepDef,
    run_id: str,
    params: dict[str, Any],
    external_map: dict[str, str],
) -> None:
    """Compute fingerprint and persist a cache record after successful execution.

    If the fingerprint cannot be computed (e.g. a source file is missing),
    the cache record is silently skipped – the step still executed, it just
    won't be cacheable in future runs.
    """
    from orchetto.runtime.cache import (
        StepCacheRecord,
        compute_step_fingerprint,
        save_cache_record,
    )

    fingerprint = compute_step_fingerprint(step, params, paths, external_map)
    if fingerprint is None:
        return

    output_artefacts = {asset_name: run_id for asset_name in step.outputs.values()}
    cache_record = StepCacheRecord(
        step_name=step.name,
        fingerprint=fingerprint,
        run_id=run_id,
        output_artefacts=output_artefacts,
        created_at=utc_now_iso(),
    )
    save_cache_record(paths, cache_record)
