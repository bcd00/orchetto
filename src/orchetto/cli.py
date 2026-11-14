"""orchetto command-line interface.

Commands:

* ``orchetto --module path run [target]`` — execute a pipeline
* ``orchetto --module path run [target] --exclusively`` — run without upstream
* ``orchetto --module path run [target] --detach`` — background execution
* ``orchetto --module path run [target] --param key=value`` — pass parameters
* ``orchetto --module path validate`` — validate pipeline definition and graph
* ``orchetto --module path graph --steps`` / ``--assets`` — show graphs
* ``orchetto --module path graph --steps --dot`` — DOT export
* ``orchetto runs`` — list recorded runs
* ``orchetto status <run_id>`` — show run status
* ``orchetto logs <run_id>`` / ``-f`` — show or follow logs
* ``orchetto inspect run <run_id>`` — detailed run summary
* ``orchetto inspect asset <asset_name>`` — asset version history
* ``orchetto diff run <run_a> <run_b>`` — compare two runs
* ``orchetto doctor`` — workspace health checks
* ``orchetto clean cache`` — remove step cache records
* ``orchetto clean runs`` — remove old run directories
* ``orchetto migrate ploomber <path>`` — migrate a Ploomber project

The ``--module`` option is global and must be supplied before the subcommand.
It can also be passed per-command to ``run``.
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Any

import typer

from orchetto import __version__

if TYPE_CHECKING:
    from orchetto.model.defs import PipelineDef
    from orchetto.model.run import RunRecord
    from orchetto.storage.paths import StoragePaths

app = typer.Typer(
    name="orchetto",
    help="A local-first, notebook-native pipeline runner.",
    no_args_is_help=True,
    add_completion=False,
)

inspect_app = typer.Typer(
    name="inspect",
    help="Inspect recorded runs and assets.",
    no_args_is_help=True,
    add_completion=False,
)
app.add_typer(inspect_app, name="inspect")

diff_app = typer.Typer(
    name="diff",
    help="Compare runs and their outputs.",
    no_args_is_help=True,
    add_completion=False,
)
app.add_typer(diff_app, name="diff")

clean_app = typer.Typer(
    name="clean",
    help="Clean up cached state or old run directories.",
    no_args_is_help=True,
    add_completion=False,
)
app.add_typer(clean_app, name="clean")

migrate_app = typer.Typer(
    name="migrate",
    help="Migrate foreign pipeline formats to orchetto.",
    no_args_is_help=True,
    add_completion=False,
)
app.add_typer(migrate_app, name="migrate")


@app.callback()
def _main(
    ctx: typer.Context,
    module: Annotated[
        Path | None,
        typer.Option("--module", "-m", help="Path to the pipeline definition file."),
    ] = None,
) -> None:
    """orchetto: a local-first, notebook-native pipeline runner."""
    ctx.obj = module


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _require_module(ctx: typer.Context) -> Path:
    """Return the global ``--module`` value or exit with an error."""
    module = ctx.obj
    if module is None:
        typer.secho(
            "Error: --module is required for this command.",
            fg=typer.colors.RED,
            err=True,
        )
        raise typer.Exit(code=2)
    return module


def _load_pipeline(module: Path) -> PipelineDef:
    """Load a pipeline from *module*, exiting on failure."""
    from orchetto.errors import PipelineError
    from orchetto.loader import load_pipeline_from_module

    try:
        return load_pipeline_from_module(str(module))
    except PipelineError as exc:
        typer.secho(f"Error: {exc}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc


def _parse_params(param_list: list[str] | None) -> dict[str, str]:
    """Parse a list of ``key=value`` strings into a dict."""
    if not param_list:
        return {}
    result: dict[str, str] = {}
    for item in param_list:
        if "=" not in item:
            typer.secho(
                f"Error: invalid --param value {item!r}, expected key=value.",
                fg=typer.colors.RED,
                err=True,
            )
            raise typer.Exit(code=2)
        key, value = item.split("=", 1)
        result[key.strip()] = value
    return result


class _CancelEvent:
    """Thread-safe cancellation flag for signal handling."""

    def __init__(self) -> None:
        self._cancelled = False

    def cancel(self) -> None:
        self._cancelled = True

    def is_cancelled(self) -> bool:
        return self._cancelled


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------


@app.command()
def version() -> None:
    """Print the orchetto version and exit."""
    typer.echo(f"orchetto {__version__}")


@app.command()
def run(
    ctx: typer.Context,
    target: Annotated[str, typer.Argument(help="Target step name to run.")] = "",
    exclusively: Annotated[
        bool,
        typer.Option("--exclusively", help="Run only the target step(s) without upstream closure."),
    ] = False,
    force: Annotated[
        bool,
        typer.Option("--force", help="Re-execute the selected target without cache."),
    ] = False,
    changed_only: Annotated[
        bool,
        typer.Option("--changed-only", help="Only run changed steps within the selected closure."),
    ] = False,
    detach: Annotated[
        bool,
        typer.Option("--detach", help="Run in background (detached mode)."),
    ] = False,
    module: Annotated[
        Path | None,
        typer.Option("--module", "-m", help="Path to the pipeline definition file."),
    ] = None,
    params: Annotated[
        list[str] | None,
        typer.Option("--param", "-p", help="Parameter override as key=value."),
    ] = None,
    internal_run_id: Annotated[
        str | None,
        typer.Option("--internal-run-id", hidden=True),
    ] = None,
) -> None:
    """Execute a pipeline target.

    Loads the pipeline, builds an execution plan, creates a run record,
    executes the plan, and prints a summary.

    With --detach, spawns a background child process and returns immediately
    with the run id.
    """
    from orchetto.errors import ParamError, PipelineError
    from orchetto.graph import build_graphs
    from orchetto.model.defs import validate_pipeline_def
    from orchetto.model.run import MODE_BUILD, MODE_CHANGED_ONLY, MODE_EXCLUSIVE, MODE_FORCE
    from orchetto.runtime import generate_run_id, make_cache_check, make_input_check, plan_execution
    from orchetto.runtime.params import validate_run_params
    from orchetto.storage import setup_storage

    # Use per-command --module if provided, otherwise fall back to global.
    mod = module if module is not None else ctx.obj
    if mod is None:
        typer.secho(
            "Error: --module is required for this command.",
            fg=typer.colors.RED,
            err=True,
        )
        raise typer.Exit(code=2)

    # Resolve to an absolute path: the detached child runs with its working
    # directory set to the workspace root, so a relative module path would
    # resolve against the wrong directory there.
    mod = mod.resolve()

    run_id = internal_run_id if internal_run_id is not None else generate_run_id()

    # Set up storage early so the PID file can be cleaned up even if
    # pipeline loading or validation fails before execution.
    paths = setup_storage()

    try:
        pipeline = _load_pipeline(mod)
        validate_pipeline_def(pipeline)
        step_graph, _ = build_graphs(pipeline)

        # Determine execution mode.
        if exclusively:
            mode = MODE_EXCLUSIVE
        elif force:
            mode = MODE_FORCE
        elif changed_only:
            mode = MODE_CHANGED_ONLY
        else:
            mode = MODE_BUILD

        targets = [target] if target else []
        parsed_params = _parse_params(params)

        # Fail fast on unknown or mistyped parameter overrides before any
        # run state is created.
        try:
            validate_run_params(pipeline, parsed_params)
        except ParamError as exc:
            typer.secho(f"Error: {exc}", fg=typer.colors.RED, err=True)
            raise typer.Exit(code=2) from exc

        # Build cache check for modes that use caching.
        # MODE_FORCE skips cache entirely (all steps re-executed).
        # MODE_EXCLUSIVE skips cache (its contract is "run only this step",
        # not "skip if cached" – use --force to bypass cache in other modes).
        cache_check = None
        if mode not in (MODE_FORCE, MODE_EXCLUSIVE):
            cache_check = make_cache_check(
                paths,
                pipeline,
                step_graph,
                parsed_params,
            )

        # In exclusive mode, build an input-check callback that verifies
        # all declared input assets resolve to existing versions.
        input_check = None
        if mode == MODE_EXCLUSIVE:
            input_check = make_input_check(paths, pipeline)

        # Build the plan before persisting a run record so that planning
        # failures (e.g. unknown target) don't leave a stale "pending"
        # record on disk.
        plan = plan_execution(
            step_graph,
            run_id=run_id,
            mode=mode,
            targets=targets,
            cache_check=cache_check,
            input_check=input_check,
        )

        if detach and internal_run_id is None:
            # Parent (detach) mode: create run record, spawn child, exit.
            from orchetto.runtime import create_run

            create_run(
                paths,
                pipeline.name,
                mode=mode,
                targets=targets,
                params=parsed_params,
                run_id=run_id,
            )
            _spawn_detached_child(
                paths=paths,
                run_id=run_id,
                target=target,
                mod=mod,
                exclusively=exclusively,
                force=force,
                changed_only=changed_only,
                params_list=params,
            )
            typer.echo(f"Detached run started: {run_id}")
            typer.echo(f"  status: orchetto status {run_id}")
            typer.echo(f"  logs:   orchetto logs {run_id}")
            return

        # Foreground or child mode: execute the plan.
        from orchetto.console import ConsoleRenderer
        from orchetto.runtime import execute_plan

        if internal_run_id is None:
            # Foreground: create the run record.
            from orchetto.runtime import create_run

            create_run(
                paths,
                pipeline.name,
                mode=mode,
                targets=targets,
                params=parsed_params,
                run_id=run_id,
            )

        # Set up signal handling for graceful cancellation.
        cancel_event = _CancelEvent()

        def _signal_handler(signum: int, frame: object) -> None:
            cancel_event.cancel()

        old_int = signal.signal(signal.SIGINT, _signal_handler)
        old_term = signal.signal(signal.SIGTERM, _signal_handler)

        try:
            record = execute_plan(
                pipeline_def=pipeline,
                plan=plan,
                workspace_root=paths.workspace_root,
                stream_to_console=True,
                paths=paths,
                on_event=ConsoleRenderer(),
                cancel_check=cancel_event.is_cancelled,
            )
        finally:
            signal.signal(signal.SIGINT, old_int)
            signal.signal(signal.SIGTERM, old_term)

        # Update runs index with final status.
        from orchetto.storage.indexes import update_runs_index

        update_runs_index(paths, record)

        _print_run_summary(paths, record)

        if record.status in ("failed", "cancelled"):
            raise typer.Exit(code=1)

    except typer.Exit as exc:
        # Deliberate early exit (module load failure, invalid params, or a
        # run that finished failed/cancelled).  The reason was already
        # printed; re-raise without the generic handler appending a bare,
        # empty ``Error: `` line.  Child runs must still be marked failed so
        # their records do not stay "pending" forever.
        if internal_run_id is not None:
            _mark_child_failed(paths, run_id, str(exc) or "run exited non-zero")
        raise
    except PipelineError as exc:
        typer.secho(f"Error: {exc}", fg=typer.colors.RED, err=True)
        if internal_run_id is not None:
            _mark_child_failed(paths, run_id, str(exc))
        raise typer.Exit(code=1) from exc
    except Exception as exc:
        typer.secho(f"Error: {exc}", fg=typer.colors.RED, err=True)
        if internal_run_id is not None:
            _mark_child_failed(paths, run_id, str(exc))
        raise
    finally:
        if internal_run_id is not None:
            _cleanup_pid_file(paths, run_id)


@app.command()
def status(
    run_id: Annotated[str, typer.Argument(help="Run id to check.")],
) -> None:
    """Print the status of a run."""
    from orchetto.errors import PipelineError
    from orchetto.storage import load_run_record, setup_storage

    try:
        paths = setup_storage()
        record = load_run_record(paths, run_id)
    except PipelineError as exc:
        typer.secho(f"Error: {exc}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc

    typer.echo(f"Run: {record.run_id}")
    typer.echo(f"  status:   {record.status}")
    typer.echo(f"  pipeline: {record.pipeline_name}")
    typer.echo(f"  mode:     {record.mode}")
    if record.targets:
        typer.echo(f"  targets:  {', '.join(record.targets)}")
    if record.created_at:
        typer.echo(f"  created:  {record.created_at}")
    if record.started_at:
        typer.echo(f"  started:  {record.started_at}")
    if record.finished_at:
        typer.echo(f"  finished: {record.finished_at}")
    if record.steps:
        typer.echo("  steps:")
        for step_name, step_status in record.steps.items():
            typer.echo(f"    {step_name}: {step_status}")


def _show_detached_output(paths: Any, run_id: str, events: list[dict[str, Any]]) -> None:
    """Print the detached child's output when it died before executing a step.

    When a detached run crashes during startup (e.g. the module cannot be
    loaded, or a spawned child lost its CWD), the event stream holds no
    step activity and ``orchetto logs`` would show nothing useful — the
    actual error lives in ``detached.log``.  Surface it here.
    """
    from orchetto.errors import PipelineError
    from orchetto.storage import load_run_record

    if any(str(e.get("type", "")).startswith("step_") for e in events):
        return
    detached_log = paths.run_dir(run_id) / "detached.log"
    if not detached_log.exists():
        return
    try:
        record = load_run_record(paths, run_id)
    except PipelineError:
        return
    if record.status not in ("failed", "cancelled"):
        return
    content = detached_log.read_text(encoding="utf-8", errors="replace").strip()
    if not content:
        return
    typer.echo()
    typer.secho("Detached child output (detached.log):", fg=typer.colors.YELLOW, err=True)
    typer.echo(content)


@app.command()
def logs(
    run_id: Annotated[str, typer.Argument(help="Run id whose logs to display.")],
    follow: Annotated[
        bool,
        typer.Option("--follow", "-f", help="Follow log output as new events arrive."),
    ] = False,
) -> None:
    """Display or follow the event log for a run."""
    from orchetto.console import replay_events
    from orchetto.errors import PipelineError
    from orchetto.storage import read_events, setup_storage

    try:
        paths = setup_storage()
    except PipelineError as exc:
        typer.secho(f"Error: {exc}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc

    events_file = paths.events_file(run_id)
    if not events_file.exists():
        typer.secho(f"No logs found for run {run_id!r}.", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1)

    if not follow:
        events = read_events(paths, run_id)
        replay_events(events)
        _show_detached_output(paths, run_id, events)
        return

    _tail_events(events_file)


@app.command()
def graph(
    ctx: typer.Context,
    steps: Annotated[
        bool, typer.Option("--steps", help="Print the step dependency graph.")
    ] = False,
    assets: Annotated[bool, typer.Option("--assets", help="Print the asset graph.")] = False,
    dot: Annotated[
        bool,
        typer.Option("--dot", help="Output in Graphviz DOT format instead of text."),
    ] = False,
) -> None:
    """Print the step or asset graph for a pipeline."""
    module = _require_module(ctx)
    if not steps and not assets:
        typer.secho("Error: specify --steps or --assets.", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=2)

    from orchetto.errors import PipelineError
    from orchetto.graph import build_graphs
    from orchetto.inspect import (
        render_asset_graph,
        render_asset_graph_dot,
        render_step_graph,
        render_step_graph_dot,
    )
    from orchetto.model.defs import validate_pipeline_def

    pipeline = _load_pipeline(module)
    try:
        validate_pipeline_def(pipeline)
        step_graph, asset_graph = build_graphs(pipeline)
    except PipelineError as exc:
        typer.secho(f"Error: {exc}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc

    # MVP limitation: when --dot is used with both --steps and --assets, two
    # separate ``digraph`` blocks are echoed one after another.  A DOT file
    # can only contain one top-level graph, so the combined output is not
    # valid DOT when piped to ``dot``.  Users should use --steps or --assets
    # individually with --dot.  This is acceptable for the MVP.
    if steps:
        if dot:
            typer.echo(render_step_graph_dot(pipeline.name, step_graph))
        else:
            typer.echo(render_step_graph(pipeline.name, step_graph))
    if assets:
        if dot:
            typer.echo(render_asset_graph_dot(pipeline.name, asset_graph))
        else:
            typer.echo(render_asset_graph(pipeline.name, asset_graph))


@app.command()
def validate(ctx: typer.Context) -> None:
    """Validate a pipeline definition and its graphs."""
    from orchetto.errors import PipelineError
    from orchetto.graph import build_graphs
    from orchetto.model.defs import validate_pipeline_def

    module = _require_module(ctx)
    pipeline = _load_pipeline(module)
    try:
        validate_pipeline_def(pipeline)
        step_graph, asset_graph = build_graphs(pipeline)
    except PipelineError as exc:
        typer.secho(f"Validation failed: {exc}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc

    typer.secho(f"Validation passed: {pipeline.name}", fg=typer.colors.GREEN)
    typer.echo(f"  steps:   {len(pipeline.steps)}")
    typer.echo(f"  assets:  {len(asset_graph.all_assets)}")
    typer.echo(f"  order:   {' -> '.join(step_graph.order)}")


@app.command("runs")
def list_runs() -> None:
    """List recorded runs."""
    from orchetto.errors import PipelineError
    from orchetto.storage import load_runs_index, setup_storage

    try:
        paths = setup_storage()
        index = load_runs_index(paths)
    except PipelineError as exc:
        typer.secho(f"Error: {exc}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc

    runs = index.get("runs", {})
    if not runs:
        typer.echo("No runs recorded.")
        return

    entries = sorted(runs.values(), key=lambda r: r.get("created_at", ""), reverse=True)
    typer.echo(
        f"{'RUN ID':<32} {'STATUS':<10} {'PIPELINE':<18} {'MODE':<10} {'TARGETS':<20} CREATED"
    )
    for entry in entries:
        run_id = entry.get("run_id", "")
        status = entry.get("status", "")
        pipeline = entry.get("pipeline_name", "")
        mode = entry.get("mode", "")
        targets = ", ".join(entry.get("targets", [])) or "(all)"
        created = entry.get("created_at", "")
        typer.echo(f"{run_id:<32} {status:<10} {pipeline:<18} {mode:<10} {targets:<20} {created}")


@inspect_app.command("run")
def inspect_run(
    run_id: Annotated[str, typer.Argument(help="Run id to inspect.")],
) -> None:
    """Display details of a recorded run."""
    from orchetto.errors import PipelineError, StorageError
    from orchetto.storage import load_run_record, setup_storage

    try:
        paths = setup_storage()
        record = load_run_record(paths, run_id)
    except PipelineError as exc:
        typer.secho(f"Error: {exc}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc

    typer.echo(f"Run: {record.run_id}")
    typer.echo(f"  pipeline: {record.pipeline_name}")
    typer.echo(f"  status:   {record.status}")
    typer.echo(f"  mode:     {record.mode}")
    typer.echo(f"  targets:  {', '.join(record.targets) if record.targets else '(all)'}")
    typer.echo(f"  created:  {record.created_at}")
    if record.started_at:
        typer.echo(f"  started:  {record.started_at}")
    if record.finished_at:
        typer.echo(f"  finished: {record.finished_at}")
    if record.git_commit:
        typer.echo(f"  git:      {record.git_commit}")
    if record.params:
        typer.echo(f"  params:   {record.params}")

    # Step outcomes with summary counts.
    if record.steps:
        from collections import Counter

        counts = Counter(record.steps.values())
        summary_parts = [f"{v} {k}" for k, v in sorted(counts.items())]
        typer.echo(f"  steps:    {', '.join(summary_parts)} ({len(record.steps)} total)")
        typer.echo("  step outcomes:")
        for step_name, status in record.steps.items():
            typer.echo(f"    {step_name}: {status}")

    # Produced artefacts with details.
    if record.produced_artifacts:
        from orchetto.storage import load_artefact_record

        typer.echo("  artefacts:")
        for asset_name in record.produced_artifacts:
            try:
                art = load_artefact_record(paths, asset_name, run_id)
                typer.echo(f"    {asset_name}:")
                typer.echo(f"      path:   {art.path}")
                if art.format:
                    typer.echo(f"      format: {art.format}")
                if art.hash:
                    typer.echo(f"      hash:   {art.hash}")
                if art.size_bytes is not None:
                    typer.echo(f"      size:   {art.size_bytes} bytes")
                typer.echo(f"      step:   {art.producer_step}")
            except StorageError:
                typer.echo(f"    {asset_name}: (metadata unavailable)")

    # Show validation results if any exist.
    from orchetto.validation.core import load_validation_results, summarize_validations

    validations = load_validation_results(paths, run_id)
    if validations:
        typer.echo("  validations:")
        summary = summarize_validations(validations)
        for line in summary.splitlines():
            typer.echo(f"    {line}")


@inspect_app.command("asset")
def inspect_asset(
    asset_name: Annotated[str, typer.Argument(help="Asset name to inspect.")],
) -> None:
    """Display version history for a registered asset."""
    from orchetto.errors import PipelineError
    from orchetto.storage import list_artefact_versions, setup_storage

    try:
        paths = setup_storage()
        versions = list_artefact_versions(paths, asset_name)
    except PipelineError as exc:
        typer.secho(f"Error: {exc}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc

    if not versions:
        typer.secho(f"No versions found for asset '{asset_name}'.", fg=typer.colors.YELLOW)
        raise typer.Exit(code=1)

    # versions is sorted oldest-first, so the last entry is the latest.
    latest = versions[-1]

    # Look up producer_step from the assets index for the header.
    from orchetto.storage import load_assets_index

    assets_index = load_assets_index(paths)
    index_entry = assets_index.get("assets", {}).get(asset_name, {})
    producer_step = index_entry.get("producer_step") or latest.producer_step

    typer.echo(f"Asset: {asset_name}")
    typer.echo(f"  produced by: {producer_step}")
    typer.echo(f"  versions:    {len(versions)}")
    typer.echo(f"  latest:      {latest.run_id}")
    typer.echo(f"    format:      {latest.format or '(none)'}")
    typer.echo(f"    path:        {latest.path}")
    if latest.hash:
        typer.echo(f"    hash:        {latest.hash}")
    if latest.size_bytes is not None:
        typer.echo(f"    size:        {latest.size_bytes} bytes")
    typer.echo(f"    created:     {latest.created_at}")
    typer.echo()
    typer.echo(f"{'RUN ID':<32} {'FORMAT':<10} {'CREATED':<24} HASH")
    for v in versions:
        fmt = v.format or "-"
        hash_val = v.hash or "-"
        typer.echo(f"{v.run_id:<32} {fmt:<10} {v.created_at:<24} {hash_val}")

    # Validation history across versions.
    from orchetto.model.validation import FAIL, PASS, WARN
    from orchetto.validation.core import load_validation_results

    typer.echo()
    typer.echo("Validation history:")
    has_any = False
    for v in versions:
        val_results = load_validation_results(paths, v.run_id)
        asset_vals = [b for b in val_results if b.get("target_name") == asset_name]
        if asset_vals:
            has_any = True
            for batch in asset_vals:
                results = batch.get("results", [])
                passed = sum(1 for r in results if r.get("status") == PASS)
                failed = sum(1 for r in results if r.get("status") == FAIL)
                warned = sum(1 for r in results if r.get("status") == WARN)
                status_label = "PASS" if failed == 0 else "FAIL"
                typer.echo(
                    f"  {v.run_id}  [{status_label}]  "
                    f"{passed} passed, {failed} failed, {warned} warned"
                )
                for r in results:
                    icon = {PASS: "+", FAIL: "x", WARN: "!"}.get(r.get("status"), "?")
                    typer.echo(f"    {icon} {r.get('validator_name', '?')}: {r.get('summary', '')}")
    if not has_any:
        typer.echo("  (no validation results recorded)")


# ---------------------------------------------------------------------------
# Phase 25: diff run
# ---------------------------------------------------------------------------


@diff_app.command("run")
def diff_run(
    run_a: Annotated[str, typer.Argument(help="First run id to compare.")],
    run_b: Annotated[str, typer.Argument(help="Second run id to compare.")],
) -> None:
    """Compare two runs and show differences in steps, assets, and validations."""
    from orchetto.errors import PipelineError
    from orchetto.inspect import diff_runs, render_run_diff
    from orchetto.storage import load_run_record, setup_storage

    try:
        paths = setup_storage()
        record_a = load_run_record(paths, run_a)
        record_b = load_run_record(paths, run_b)
    except PipelineError as exc:
        typer.secho(f"Error: {exc}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc

    diff = diff_runs(paths, run_a, run_b, record_a, record_b)
    typer.echo(render_run_diff(diff))


# ---------------------------------------------------------------------------
# Migration commands
# ---------------------------------------------------------------------------


@migrate_app.command("ploomber")
def migrate_ploomber(
    project_root: Annotated[
        Path,
        typer.Argument(help="Path to the Ploomber project directory."),
    ],
    output: Annotated[
        Path | None,
        typer.Option(
            "--output",
            "-o",
            help="Destination directory (default: a sibling '<name>-orchetto' directory).",
        ),
    ] = None,
    only: Annotated[
        str | None,
        typer.Option("--only", help="Migrate only the variant with this profile name."),
    ] = None,
    name: Annotated[
        str | None,
        typer.Option("--name", help="Override the generated pipeline name."),
    ] = None,
    dry_run: Annotated[
        bool,
        typer.Option("--dry-run", help="Show the migration report without writing files."),
    ] = False,
    force: Annotated[
        bool,
        typer.Option("--force", help="Overwrite existing generated files."),
    ] = False,
) -> None:
    """Migrate a Ploomber project (pipeline.yaml DAG) to orchetto.

    Generates a runnable orchetto pipeline definition file, copies task
    sources, and prints a migration report.  Requires the optional
    ``migrate`` extra: pip install orchetto\\[migrate].

    Examples:

    \b
        # preview the migration report without writing files
        orchetto migrate ploomber path/to/project --dry-run
        # migrate to a sibling '<name>-orchetto' directory
        orchetto migrate ploomber path/to/project
        # migrate one variant with an explicit output and name
        orchetto migrate ploomber path/to/project -o out --only prod -n my-pipeline

    See docs/ploomber-migration.md for the full guide.
    """
    from orchetto.errors import MigrationError, MigrationParseError
    from orchetto.migration.ploomber import format_report
    from orchetto.migration.ploomber import migrate_ploomber as run_migration

    try:
        outcome = run_migration(
            project_root,
            output,
            only=only,
            name=name,
            dry_run=dry_run,
            force=force,
        )
    except (MigrationParseError, MigrationError) as exc:
        typer.secho(f"Error: {exc}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc

    if not outcome.reports:
        typer.secho("No variants matched the --only filter.", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1)

    for report in outcome.reports:
        typer.echo(format_report(report, dry_run=dry_run))
        typer.echo()

    if not dry_run:
        files = sorted({result.pipeline_file for _, _, _, result in outcome.results})
        typer.secho("Migrated project written:", fg=typer.colors.GREEN)
        for pipeline_file in files:
            typer.echo(f"  {pipeline_file}")
        manual = sum(report.count("manual") for report in outcome.reports)
        if manual:
            typer.secho(
                f"{manual} manual action(s) required – see migration-report.json",
                fg=typer.colors.YELLOW,
            )


# ---------------------------------------------------------------------------
# Phase 28: clean and doctor commands
# ---------------------------------------------------------------------------


@clean_app.command("cache")
def clean_cache(
    dry_run: Annotated[
        bool,
        typer.Option("--dry-run", help="Show what would be removed without deleting."),
    ] = False,
) -> None:
    """Remove all step cache records under .orchetto/cache/."""
    import shutil

    from orchetto.errors import PipelineError
    from orchetto.storage import setup_storage

    try:
        paths = setup_storage()
    except PipelineError as exc:
        typer.secho(f"Error: {exc}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc

    cache_dir = paths.cache_dir
    if not cache_dir.exists():
        typer.echo("Cache directory does not exist. Nothing to clean.")
        return

    files = list(cache_dir.glob("*.json"))
    if not files:
        typer.echo("Cache is empty. Nothing to clean.")
        return

    total_size = sum(f.stat().st_size for f in files if f.exists())
    typer.echo(f"Found {len(files)} cache record(s), {total_size} bytes.")

    if dry_run:
        typer.echo("(dry-run: no files removed)")
        return

    shutil.rmtree(cache_dir)
    cache_dir.mkdir(parents=True, exist_ok=True)
    typer.secho("Cache cleared.", fg=typer.colors.GREEN)


@clean_app.command("runs")
def clean_runs(
    keep: Annotated[
        int,
        typer.Option("--keep", help="Keep the N most recent runs (default 0)."),
    ] = 0,
    status: Annotated[
        str | None,
        typer.Option("--status", help="Only remove runs matching this status."),
    ] = None,
    dry_run: Annotated[
        bool,
        typer.Option("--dry-run", help="Show what would be removed without deleting."),
    ] = False,
) -> None:
    """Remove old run directories under .orchetto/runs/."""
    import shutil

    from orchetto.errors import PipelineError
    from orchetto.storage import load_runs_index, setup_storage

    try:
        paths = setup_storage()
    except PipelineError as exc:
        typer.secho(f"Error: {exc}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc

    runs_dir = paths.runs_dir
    if not runs_dir.exists():
        typer.echo("Runs directory does not exist. Nothing to clean.")
        return

    index = load_runs_index(paths)
    runs = index.get("runs", {})
    if not runs:
        typer.echo("No runs recorded. Nothing to clean.")
        return

    entries = sorted(runs.values(), key=lambda r: r.get("created_at", ""), reverse=True)

    to_keep: set[str] = set()
    kept = 0
    for entry in entries:
        if kept < keep:
            to_keep.add(entry.get("run_id", ""))
            kept += 1

    to_remove: list[dict[str, Any]] = []
    for entry in entries:
        run_id = entry.get("run_id", "")
        if run_id in to_keep:
            continue
        if status is not None and entry.get("status") != status:
            continue
        to_remove.append(entry)

    if not to_remove:
        typer.echo("No runs match the removal criteria. Nothing to clean.")
        return

    typer.echo(f"Found {len(to_remove)} run(s) to remove:")
    for entry in to_remove:
        run_id = entry.get("run_id", "")
        run_status = entry.get("status", "")
        created = entry.get("created_at", "")
        typer.echo(f"  {run_id:<32} {run_status:<10} {created}")

    if dry_run:
        typer.echo("(dry-run: no directories removed)")
        return

    # Update the runs index first (under lock), then delete directories.
    # If the process is interrupted between these steps, the result is
    # orphaned directories (detectable by `orchetto doctor` and safely
    # re-cleanable), which is a better failure mode than dangling index
    # references to deleted run directories.
    from orchetto.storage.locking import index_lock
    from orchetto.storage.runs import write_json_atomic

    with index_lock(paths.runs_index_file):
        index = load_runs_index(paths)
        for entry in to_remove:
            run_id = entry.get("run_id", "")
            index.get("runs", {}).pop(run_id, None)
        write_json_atomic(paths.runs_index_file, index)

    for entry in to_remove:
        run_id = entry.get("run_id", "")
        run_dir = paths.run_dir(run_id)
        if run_dir.exists():
            shutil.rmtree(run_dir)

    typer.secho(f"Removed {len(to_remove)} run(s).", fg=typer.colors.GREEN)


@app.command()
def doctor() -> None:
    """Check workspace health: storage layout, indexes, and orphaned artefacts."""
    from orchetto.errors import PipelineError
    from orchetto.storage import load_assets_index, load_runs_index, setup_storage

    try:
        paths = setup_storage()
    except PipelineError as exc:
        typer.secho(f"Error: {exc}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc

    issues: list[str] = []
    checks_passed = 0

    # Check 1: top-level directories exist.
    expected_dirs = [
        paths.runs_dir,
        paths.artefacts_dir,
        paths.cache_dir,
        paths.indexes_dir,
        paths.pids_dir,
    ]
    for d in expected_dirs:
        if not d.exists():
            issues.append(f"Missing directory: {d}")
        else:
            checks_passed += 1

    # Check 2: runs index is readable and entries have run directories.
    runs_index: dict[str, Any] = {"runs": {}}
    try:
        runs_index = load_runs_index(paths)
        runs = runs_index.get("runs", {})
        for run_id, _entry in runs.items():
            run_dir = paths.run_dir(run_id)
            if not run_dir.exists():
                issues.append(f"Run index references missing run directory: {run_id}")
            elif not paths.run_record_file(run_id).exists():
                issues.append(f"Run directory missing run.json: {run_id}")
        checks_passed += 1
    except PipelineError as exc:
        issues.append(f"Runs index unreadable: {exc}")

    # Check 3: assets index is readable and version directories exist.
    try:
        assets_index = load_assets_index(paths)
        assets = assets_index.get("assets", {})
        for asset_name, entry in assets.items():
            versions = entry.get("versions", [])
            for v in versions:
                run_id = v.get("run_id")
                if run_id:
                    metadata = paths.artefact_metadata_file(asset_name, run_id)
                    if not metadata.exists():
                        issues.append(
                            f"Asset index references missing metadata: {asset_name} (run {run_id})"
                        )
        checks_passed += 1
    except PipelineError as exc:
        issues.append(f"Assets index unreadable: {exc}")

    # Check 4: orphaned run directories (exist on disk but not in index).
    if paths.runs_dir.exists():
        indexed_runs = set(runs_index.get("runs", {}).keys())
        on_disk_runs = {d.name for d in paths.runs_dir.iterdir() if d.is_dir()}
        orphans = on_disk_runs - indexed_runs
        for run_id in sorted(orphans):
            issues.append(f"Orphaned run directory (not in index): {run_id}")
        checks_passed += 1

    # Check 5: orphaned PID files (process no longer alive).
    # NOTE: _is_child_alive uses os.kill(pid, 0) which only checks whether
    # *any* process with that PID exists, not specifically the original
    # child.  If the child has exited and the OS has reused the PID for a
    # different process, the PID file will not be reported as stale.  This
    # is a known limitation of PID-based liveness checks in this MVP.
    if paths.pids_dir.exists():
        for pid_file in paths.pids_dir.glob("*.pid"):
            if not _is_child_alive(pid_file):
                issues.append(f"Stale PID file: {pid_file.name}")
        checks_passed += 1

    # Report.
    typer.echo(f"orchetto doctor — workspace: {paths.workspace_root}")
    typer.echo(f"  checks passed: {checks_passed}")
    typer.echo(f"  issues found:  {len(issues)}")

    if issues:
        typer.echo()
        for issue in issues:
            typer.secho(f"  [!] {issue}", fg=typer.colors.YELLOW)
        raise typer.Exit(code=1)
    else:
        typer.secho("  All checks passed.", fg=typer.colors.GREEN)


# ---------------------------------------------------------------------------
# Run summary helper
# ---------------------------------------------------------------------------


def _print_run_summary(paths: StoragePaths, record: RunRecord) -> None:
    """Print a summary of a completed run."""
    from collections import Counter

    from orchetto.storage import get_latest_artefact

    counts = Counter(record.steps.values())
    run_count = counts.get("success", 0)
    cached_count = counts.get("cached", 0)
    skipped_count = counts.get("skipped", 0)
    failed_count = counts.get("failed", 0)

    typer.echo(f"Run: {record.run_id}")
    typer.echo(f"  status:   {record.status}")
    typer.echo(f"  pipeline: {record.pipeline_name}")
    typer.echo(f"  mode:     {record.mode}")
    typer.echo(
        f"  steps:    {run_count} run, {cached_count} cached, "
        f"{skipped_count} skipped, {failed_count} failed"
    )
    if record.produced_artifacts:
        typer.echo("  artefacts:")
        for asset_name in record.produced_artifacts:
            artefact = get_latest_artefact(paths, asset_name)
            if artefact is not None:
                typer.echo(f"    {asset_name}: {artefact.path}")
            else:
                typer.echo(f"    {asset_name}: (path unavailable)")


# ---------------------------------------------------------------------------
# Detached mode helpers
# ---------------------------------------------------------------------------


def _spawn_detached_child(
    *,
    paths: StoragePaths,
    run_id: str,
    target: str,
    mod: Path,
    exclusively: bool,
    force: bool,
    changed_only: bool,
    params_list: list[str] | None,
) -> None:
    """Spawn a detached child process to execute the run in the background."""
    cmd = [sys.executable, "-m", "orchetto", "run"]
    if target:
        cmd.append(target)
    cmd.extend(["--module", str(mod), "--internal-run-id", run_id])
    if exclusively:
        cmd.append("--exclusively")
    if force:
        cmd.append("--force")
    if changed_only:
        cmd.append("--changed-only")
    for p in params_list or []:
        cmd.extend(["--param", p])

    detached_log = paths.run_dir(run_id) / "detached.log"
    detached_log.parent.mkdir(parents=True, exist_ok=True)
    log_fh = open(detached_log, "w", encoding="utf-8")

    proc = subprocess.Popen(
        cmd,
        stdout=log_fh,
        stderr=log_fh,
        stdin=subprocess.DEVNULL,
        start_new_session=True,
        cwd=str(paths.workspace_root),
    )
    log_fh.close()

    pid_file = paths.pid_file(run_id)
    pid_file.parent.mkdir(parents=True, exist_ok=True)
    pid_file.write_text(str(proc.pid))


def _cleanup_pid_file(paths: StoragePaths, run_id: str) -> None:
    """Remove the PID file for a completed child run."""
    pid_file = paths.pid_file(run_id)
    pid_file.unlink(missing_ok=True)


def _mark_child_failed(paths: StoragePaths, run_id: str, error: str) -> None:
    """Mark a run as failed when an error occurs in child mode before execution.

    Updates the run record, runs index, and emits a ``run_finished`` event
    to the JSONL event stream so that ``orchetto logs --follow`` terminates
    and the error message is preserved.
    """
    from orchetto.model.run import RUN_FAILED
    from orchetto.storage import load_run_record, save_run_record
    from orchetto.storage.events import append_event
    from orchetto.storage.indexes import update_runs_index
    from orchetto.storage.paths import utc_now_iso

    try:
        record = load_run_record(paths, run_id)
    except Exception:
        return

    record.status = RUN_FAILED
    record.finished_at = utc_now_iso()
    save_run_record(paths, record)
    update_runs_index(paths, record)

    append_event(
        paths,
        run_id,
        {
            "type": "run_finished",
            "run_id": run_id,
            "status": "failed",
            "error": error,
        },
    )


def _is_child_alive(pid_file: Path) -> bool:
    """Check whether the detached child process is still running.

    Returns ``False`` if the PID file does not exist (child has cleaned up)
    or if the process is no longer alive (checked via ``os.kill(pid, 0)``).
    """
    if not pid_file.exists():
        return False
    try:
        pid = int(pid_file.read_text().strip())
    except ValueError, OSError:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError, PermissionError, OSError:
        return False
    return True


def _tail_events(events_file: Path) -> None:
    """Follow an events JSONL file, rendering new events as they arrive.

    Terminates when a ``run_finished`` event is seen, or when the child
    process is no longer alive (PID file gone or process dead).  This
    prevents indefinite polling if the child crashes without emitting
    a terminal event.
    """
    from orchetto.console import ConsoleRenderer

    renderer = ConsoleRenderer()
    events_file.parent.mkdir(parents=True, exist_ok=True)

    while not events_file.exists():
        time.sleep(0.1)

    # Derive the PID file path from the events file location.
    # events_file is .orchetto/runs/<run_id>/events.jsonl
    # pid_file is .orchetto/pids/<run_id>.pid
    run_id = events_file.parent.name
    pid_file = events_file.parent.parent.parent / "pids" / f"{run_id}.pid"

    finished = False
    with open(events_file, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                continue
            renderer.render(event)
            if event.get("type") == "run_finished":
                finished = True

        if finished:
            return

        try:
            while not finished:
                line = f.readline()
                if not line:
                    # No new data — check if the child process is still alive.
                    if not _is_child_alive(pid_file):
                        break
                    time.sleep(0.1)
                    continue
                line = line.strip()
                if not line:
                    continue
                try:
                    event = json.loads(line)
                except json.JSONDecodeError:
                    continue
                renderer.render(event)
                if event.get("type") == "run_finished":
                    finished = True
        except KeyboardInterrupt:
            pass


def main() -> None:
    """Entry point for the ``orchetto`` console script."""
    app()


if __name__ == "__main__":
    main()
