"""orchetto command-line interface."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer

from orchetto import __version__

app = typer.Typer(
    name="orchetto",
    help="A local-first, notebook-native pipeline runner.",
    no_args_is_help=True,
    add_completion=False,
)


@app.callback()
def _main() -> None:
    """orchetto: a local-first, notebook-native pipeline runner."""


@app.command()
def version() -> None:
    """Print the orchetto version and exit."""
    typer.echo(f"orchetto {__version__}")


@app.command()
def run(
    target: Annotated[str, typer.Argument(help="Target step name to run.")] = "",
    module: Annotated[
        Path | None,
        typer.Option("--module", "-m", help="Path to the pipeline definition file."),
    ] = None,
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

    try:
        pipeline_name = "<unnamed>"
        if module is not None:
            pipeline = load_pipeline_from_module(str(module))
            pipeline_name = pipeline.name

        paths = setup_storage()
        mode = "exclusive" if exclusively else "build"
        targets = [target] if target else []
        ctx = create_run(
            paths,
            pipeline_name,
            mode=mode,
            targets=targets,
        )
        typer.echo(f"Created run {ctx.record.run_id}")
        typer.echo(f"  pipeline: {ctx.record.pipeline_name}")
        typer.echo(f"  mode:     {ctx.record.mode}")
        typer.echo(
            f"  targets:  {', '.join(ctx.record.targets) if ctx.record.targets else '(all)'}"
        )
        typer.echo(f"  status:   {ctx.record.status}")
        if ctx.record.git_commit:
            typer.echo(f"  git:      {ctx.record.git_commit}")
    except PipelineError as exc:
        typer.secho(f"Error: {exc}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc


@app.command("runs")
def list_runs() -> None:
    """List recorded runs."""
    from orchetto.storage import load_runs_index, setup_storage

    paths = setup_storage()
    index = load_runs_index(paths)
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


def main() -> None:
    """Entry point for the ``orchetto`` console script."""
    app()


if __name__ == "__main__":
    main()
