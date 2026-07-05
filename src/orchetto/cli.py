"""orchetto command-line interface."""

from __future__ import annotations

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


def main() -> None:
    """Entry point for the ``orchetto`` console script."""
    app()


if __name__ == "__main__":
    main()
