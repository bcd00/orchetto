<div align="center">

![orchetto logo](docs/assets/orchetto.png)

</div>

# orchetto

A local-first, notebook-native pipeline runner.

## Status

Bootstrap skeleton (Phase 0). The package is installable and exposes a `orchetto`
console script. Pipeline execution features will be added in later phases; see
[`adr/plan.md`](adr/plan.md).

## Requirements

- Python >= 3.14
- [uv](https://docs.astral.sh/uv/) (recommended) or plain pip

## Setup

```bash
# install the package + dev tooling in an editable venv
uv sync --extra dev

# or with pip
pip install -e ".[dev]"
```

## Usage

```bash
orchetto --help
orchetto version
python -m orchetto.cli --help
```

## Development commands

A `Makefile` wraps the standard `uv run` invocations. Use these targets so
commands stay consistent across contributors and agent runs:

```bash
make format   # ruff format .
make lint     # ruff check . && ty check .
make test     # pytest
make check    # lint + test (default pre-finish gate)
```

## Layout

```text
src/orchetto/   package source
  __init__.py
  cli.py         typer-based CLI entrypoint
tests/           test suite
adr/             architecture decision records and plan
```
