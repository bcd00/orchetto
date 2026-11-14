# AGENTS.md

Guidance for AI coding assistants working in this repository. The same rules
apply to human contributors; see [`CONTRIBUTING.md`](CONTRIBUTING.md) for
project background and set-up instructions.

## Environment

- Python >= 3.14. All Python execution goes through [uv](https://docs.astral.sh/uv/);
  never invoke bare `python`, `pip`, `pytest`, `ruff`, or `ty` directly.
- Install everything once with `uv sync --all-extras` (editable install of
  `orchetto` plus dev tooling and every optional extra).
- If a Makefile target fails with "tool not found", run `uv sync --all-extras`
  first, then retry.

## Code quality checks

Run these via the Makefile so command sets stay consistent across agent runs
and local development. All targets delegate to `uv run`, so no manual venv
activation is needed.

- `make format` — format the code (`ruff format .`), then apply `ruff check --fix .`
- `make lint` — run `ruff check .` then `ty check .`
- `make test` — run `pytest`
- `make coverage` — run `pytest` with coverage, printing a term-missing summary and writing `coverage.xml`
- `make coverage-html` — coverage with an HTML report under `htmlcov/`
- `make coverage-report` — re-print the summary from the last run
- `make check` — `lint` then `coverage`; the default pre-finish gate

## When to run

1. Before declaring a task complete: run `make check` and make sure it passes.
   If it fails, fix the reported issues before finishing.
2. After creating or editing Python files: run `make format` so formatting stays
   stable, then `make check`.
3. Before committing: run `make check` as the final gate.

## Conventions

- Do not invoke `ruff`, `ty`, or `pytest` directly; prefer the Makefile targets
  so the command set stays in sync with `pyproject.toml` configuration.
- Tests live in `tests/unit/`, `tests/integration/`, and `tests/e2e/`; add
  tests alongside any behaviour change. `tests/e2e/` runs the real CLI via
  `python -m orchetto` subprocesses against the playground project — these
  are slow but user-shaped; prefer unit tests for logic and reserve e2e for
  CLI/user-facing workflows. A failing run is not "done".
- Version numbers are managed in `pyproject.toml` only
  (`uv version <x.y.z>`); `orchetto.__version__` reads installed package
  metadata, so never hardcode a version string elsewhere.
