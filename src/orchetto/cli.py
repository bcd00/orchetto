"""orchetto command-line interface.

Phase 7 implements the non-execution commands:

* ``orchetto --module path graph --steps``
* ``orchetto --module path graph --assets``
* ``orchetto --module path validate``
* ``orchetto runs``
* ``orchetto inspect run <run_id>``

The ``--module`` option is global and must be supplied before the subcommand.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Annotated

import typer

from orchetto import __version__

if TYPE_CHECKING:
    from orchetto.graph.builder import AssetGraph, StepGraph
    from orchetto.model.defs import PipelineDef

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
) -> None:
    """Create a run record for a target (execution comes in later phases).

    At minimum this creates a run record before executing steps, satisfying
    the Phase 6 acceptance criterion.
    """
    from orchetto.errors import PipelineError
    from orchetto.loader import load_pipeline_from_module
    from orchetto.runtime import create_run
    from orchetto.storage import setup_storage

    module = ctx.obj
    try:
        pipeline_name = "<unnamed>"
        if module is not None:
            pipeline = load_pipeline_from_module(str(module))
            pipeline_name = pipeline.name

        paths = setup_storage()
        mode = "exclusive" if exclusively else "build"
        targets = [target] if target else []
        run_ctx = create_run(
            paths,
            pipeline_name,
            mode=mode,
            targets=targets,
        )
        typer.echo(f"Created run {run_ctx.record.run_id}")
        typer.echo(f"  pipeline: {run_ctx.record.pipeline_name}")
        typer.echo(f"  mode:     {run_ctx.record.mode}")
        targets_str = ", ".join(run_ctx.record.targets) if run_ctx.record.targets else "(all)"
        typer.echo(f"  targets:  {targets_str}")
        typer.echo(f"  status:   {run_ctx.record.status}")
        if run_ctx.record.git_commit:
            typer.echo(f"  git:      {run_ctx.record.git_commit}")
    except PipelineError as exc:
        typer.secho(f"Error: {exc}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc


@app.command()
def graph(
    ctx: typer.Context,
    steps: Annotated[
        bool, typer.Option("--steps", help="Print the step dependency graph.")
    ] = False,
    assets: Annotated[bool, typer.Option("--assets", help="Print the asset graph.")] = False,
) -> None:
    """Print the step or asset graph for a pipeline."""
    module = _require_module(ctx)
    if not steps and not assets:
        typer.secho("Error: specify --steps or --assets.", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=2)

    from orchetto.errors import PipelineError
    from orchetto.graph import build_graphs
    from orchetto.model.defs import validate_pipeline_def

    pipeline = _load_pipeline(module)
    try:
        validate_pipeline_def(pipeline)
        step_graph, asset_graph = build_graphs(pipeline)
    except PipelineError as exc:
        typer.secho(f"Error: {exc}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc

    if steps:
        _print_step_graph(pipeline.name, step_graph)
    if assets:
        _print_asset_graph(pipeline.name, asset_graph)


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
    typer.echo(f"{'RUN ID':<32} {'STATUS':<10} {'MODE':<10} {'TARGETS':<20} CREATED")
    for entry in entries:
        run_id = entry.get("run_id", "")
        status = entry.get("status", "")
        mode = entry.get("mode", "")
        targets = ", ".join(entry.get("targets", [])) or "(all)"
        created = entry.get("created_at", "")
        typer.echo(f"{run_id:<32} {status:<10} {mode:<10} {targets:<20} {created}")


@inspect_app.command("run")
def inspect_run(
    run_id: Annotated[str, typer.Argument(help="Run id to inspect.")],
) -> None:
    """Display details of a recorded run."""
    from orchetto.errors import PipelineError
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
    if record.steps:
        typer.echo("  steps:")
        for step_name, status in record.steps.items():
            typer.echo(f"    {step_name}: {status}")
    if record.produced_artifacts:
        typer.echo("  artefacts:")
        for art in record.produced_artifacts:
            typer.echo(f"    {art}")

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

    typer.echo(f"Asset: {asset_name}")
    typer.echo(f"  versions: {len(versions)}")
    if latest:
        typer.echo(f"  latest:   {latest.run_id}")
        typer.echo(f"    produced by: {latest.producer_step}")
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


# ---------------------------------------------------------------------------
# Graph rendering helpers
# ---------------------------------------------------------------------------


def _print_step_graph(pipeline_name: str, step_graph: StepGraph) -> None:
    """Render the step dependency graph as an adjacency list."""
    typer.echo(f"Step graph: {pipeline_name} ({len(step_graph.deps)} steps)")
    typer.echo()
    typer.echo("Dependencies (adjacency list):")
    for step_name in step_graph.order:
        deps = sorted(step_graph.deps.get(step_name, set()))
        if deps:
            typer.echo(f"  {step_name} <- {', '.join(deps)}")
        else:
            typer.echo(f"  {step_name} <- (none)")
    typer.echo()
    typer.echo("Topological order:")
    typer.echo("  " + " -> ".join(step_graph.order))


def _print_asset_graph(pipeline_name: str, asset_graph: AssetGraph) -> None:
    """Render the asset graph with producer/consumer relationships."""
    all_assets = sorted(asset_graph.all_assets)
    typer.echo(f"Asset graph: {pipeline_name} ({len(all_assets)} assets)")
    typer.echo()
    for name in all_assets:
        if name in asset_graph.external:
            kind = "external"
            producer = "(external)"
        else:
            kind = "produced"
            producer = asset_graph.produced_by.get(name, "?")
        consumers = sorted(asset_graph.consumed_by.get(name, set()))
        consumers_str = ", ".join(consumers) if consumers else "(none)"
        typer.echo(f"  [{kind}] {name}")
        typer.echo(f"      produced by: {producer}")
        typer.echo(f"      consumed by: {consumers_str}")


def main() -> None:
    """Entry point for the ``orchetto`` console script."""
    app()


if __name__ == "__main__":
    main()
