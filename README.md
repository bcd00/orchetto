<div align="center">

![orchetto logo](https://raw.githubusercontent.com/bcd00/orchetto/main/docs/assets/orchetto.png)

[![CI](https://github.com/bcd00/orchetto/actions/workflows/ci.yml/badge.svg)](https://github.com/bcd00/orchetto/actions/workflows/ci.yml)
[![PyPI - Version](https://img.shields.io/pypi/v/orchetto?v=1)](https://pypi.org/project/orchetto/)
![Supported Python versions](https://img.shields.io/badge/python-3.14%2B-blue)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)

</div>

# orchetto

A local-first, notebook-native pipeline runner for Python, Bash, SQL, and
notebook steps — with caching, validation, detached execution, and run
diffing built in.

## Features

- **Code-first pipeline definitions** — define pipelines in plain Python using
  a simple declarative API (`Pipeline`, `python_step`, `bash`, `notebook`,
  `sql`, `external`).
- **Multiple step types** — Python scripts, Bash commands, Jupyter notebooks
  (`.ipynb` and Jupytext text formats), and SQL (DuckDB / SQLite).
- **Caching and incremental builds** — step-level fingerprinting skips
  unchanged steps automatically. Use `--force` to re-execute or
  `--changed-only` to run only modified steps.
- **Exclusive mode** — run a single step without rebuilding upstream
  dependencies (requires existing artefacts).
- **Detached execution** — `--detach` runs pipelines in the background with
  PID tracking, live log tailing (`orchetto logs <run_id> -f`), and status
  polling (`orchetto status <run_id>`).
- **Validation framework** — built-in validators (`file_exists`, `row_count`,
  `not_null`, `unique`, `custom`) with pass/fail/warn severity levels.
- **Run inspection and diffing** — `orchetto inspect run`, `orchetto inspect
  asset`, and `orchetto diff run <a> <b>` to compare outputs across runs.
- **Graph visualisation** — `orchetto graph --steps` / `--assets` with
  optional DOT export for Graphviz.
- **Signal handling** — `SIGINT`/`SIGTERM` trigger graceful cancellation;
  completed step logs and artefacts are preserved.
- **Crash protection** — unexpected errors mark the run as failed and persist
  partial results so logs and notebooks from completed steps survive.
- **Workspace health checks** — `orchetto doctor` validates storage layout,
  index consistency, and detects orphaned directories and stale PID files.
- **Clean-up commands** — `orchetto clean cache` and `orchetto clean runs`
  with `--dry-run`, `--keep N`, and `--status` filters.
- **Ploomber migration** — `orchetto migrate ploomber <project>` converts
  Ploomber `pipeline.yaml` projects (Python/Bash/SQL/notebook tasks,
  sub-products, env params, profile variants) into runnable orchetto
  pipelines with a migration report. Requires the optional `migrate` extra
  (`pip install "orchetto[migrate]"`). See
  [`docs/ploomber-migration.md`](docs/ploomber-migration.md).

## Requirements

- Python >= 3.14
- [uv](https://docs.astral.sh/uv/) (recommended) or plain pip
- Optional: `jupytext` for text-format notebook support (`pip install
  ".[notebook]"`)

## Setup

```bash
# install the package + dev tooling in an editable venv
uv sync --extra dev

# or with pip
pip install -e ".[dev]"
```

## Quick start

Create a pipeline definition file (e.g. `pipeline.py`):

```python
from orchetto import Pipeline, bash, external, python_step

pipeline = Pipeline(
    name="my_pipeline",
    external_assets=[
        external("raw.data", "data/input.json"),
    ],
    steps=[
        python_step(
            "transform",
            source="scripts/transform.py",
            inputs={"raw": "raw.data"},
            outputs={"out": "data.transformed"},
        ),
        bash(
            "summarise",
            command='cat "$ORCHETTO_INPUT_IN" > "$ORCHETTO_OUTPUT_O/summary.json"',
            inputs={"in": "data.transformed"},
            outputs={"o": "data.summary"},
        ),
    ],
)
```

Run it:

```bash
# run the full pipeline (upstream closure of all steps)
orchetto --module pipeline.py run

# run a specific target
orchetto --module pipeline.py run summarise

# run a single step without rebuilding upstream (requires existing artefacts)
orchetto --module pipeline.py run summarise --exclusively

# run in the background
orchetto --module pipeline.py run --detach

# pass parameters
orchetto --module pipeline.py run --param threshold=0.95

# force re-execution (skip cache)
orchetto --module pipeline.py run --force
```

## CLI reference

### Pipeline commands

| Command | Description |
|---|---|
| `orchetto --module <path> run [target]` | Execute a pipeline (or specific target) |
| `orchetto --module <path> validate` | Validate pipeline definition and graph |
| `orchetto --module <path> graph --steps` | Show step dependency graph |
| `orchetto --module <path> graph --assets` | Show asset dependency graph |
| `orchetto --module <path> graph --steps --dot` | Export step graph as DOT |

### Run inspection commands

| Command | Description |
|---|---|
| `orchetto runs` | List all recorded runs |
| `orchetto status <run_id>` | Show status of a run |
| `orchetto logs <run_id>` | Show run logs |
| `orchetto logs <run_id> -f` | Follow live logs (detached mode) |
| `orchetto inspect run <run_id>` | Detailed run summary (steps, artefacts, validations) |
| `orchetto inspect asset <asset_name>` | Asset version history and metadata |
| `orchetto diff run <run_a> <run_b>` | Compare two runs (steps, assets, hashes, validations) |

### Maintenance commands

| Command | Description |
|---|---|
| `orchetto doctor` | Check workspace health (directories, indexes, orphans, stale PIDs) |
| `orchetto clean cache` | Remove step cache records (`--dry-run` available) |
| `orchetto clean runs` | Remove old run directories (`--keep N`, `--status`, `--dry-run`) |

| Command | Description |
|---|---|
| `orchetto migrate ploomber <path>` | Convert a Ploomber project to orchetto (`--output`, `--only`, `--name`, `--dry-run`, `--force`) |

### Run options

| Option | Description |
|---|---|
| `--exclusively` | Run only the target step(s) without upstream closure |
| `--detach` | Run in background; returns immediately with run ID |
| `--param key=value` | Pass parameters to the pipeline (repeatable) |
| `--force` | Skip cache; re-execute all selected steps |
| `--changed-only` | Run only steps whose inputs or source have changed |

## Development commands

A `Makefile` wraps the standard `uv run` invocations:

| Command | What it does |
|---|---|
| `make format` | `ruff format .` + `ruff check --fix .` |
| `make lint` | `ruff check .` + `ty check .` |
| `make test` | `pytest` |
| `make coverage` | `pytest` with coverage, writes `coverage.xml` |
| `make check` | `lint` + `coverage` — the default gate |

See [`CONTRIBUTING.md`](https://github.com/bcd00/orchetto/blob/main/CONTRIBUTING.md)
for the full contributor guide.

## Project layout

```text
src/orchetto/
  __init__.py          public API (Pipeline, step constructors, param)
  api.py               user-facing constructor functions
  cli.py               typer-based CLI entrypoint
  loader.py            pipeline definition loader
  errors.py            exception hierarchy (PipelineError and subclasses)
  model/               domain dataclasses (defs, run, artefact, validation)
  graph/               graph building, topological sort, target selection
  storage/             .orchetto/ filesystem layer (paths, runs, artefacts, indexes, events)
  runtime/             execution planning, engine, caching, context
  executors/           step executors (Python, Bash, notebook, SQL)
  runtime_api/         in-step runtime API (load, save, input_path, output_path)
  validation/          validator protocol and built-in validators
  inspect/             graph views, run diffing, summarisation
  migration/           foreign-format migrations (ploomber/)
console/               console event renderer
tests/
  unit/                unit tests for each module
  integration/         end-to-end integration tests
  fixtures/            sample pipeline definitions
adr/                   architecture decision records and roadmap
```

## The `.orchetto/` directory

All pipeline state is stored under `.orchetto/` in the workspace root:

```text
.orchetto/
  runs/                per-run directories (run.json, events.jsonl, logs/, context/)
  artefacts/           versioned artefact outputs (per asset, per run)
  cache/               step execution cache records (fingerprint → run mapping)
  indexes/             runs.json and assets.json for fast lookups
  pids/                PID files for detached runs
```

## Further reading

- [`docs/ploomber-migration.md`](https://github.com/bcd00/orchetto/blob/main/docs/ploomber-migration.md)
  — converting Ploomber projects.
- [`CHANGELOG.md`](https://github.com/bcd00/orchetto/blob/main/CHANGELOG.md)
  — release history.
- [`CONTRIBUTING.md`](https://github.com/bcd00/orchetto/blob/main/CONTRIBUTING.md)
  — development set-up and conventions.
