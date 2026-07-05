---
description: Format, lint, type-check, and test the orchetto codebase before finishing a task
---

# Code quality checks

Run these via the Makefile so commands stay consistent across agent runs and
local development. All targets delegate to `uv run`, so no manual venv
activation is needed.

## Targets

- `make format` — format the code with `ruff format .`
- `make lint` — run `ruff check .` then `ty check .`
- `make test` — run `pytest`
- `make coverage` — run `pytest` with coverage, printing a term-missing
  summary and writing `coverage.xml`
- `make coverage-html` — run `pytest` with coverage and emit an HTML report
  under `htmlcov/`
- `make coverage-report` — re-print the coverage summary from the last run
  via `coverage report -m`
- `make check` — run `lint` then `coverage` (use this as the default
  pre-finish gate)

## When to run

1. **Before declaring a task complete**: run `make check` and ensure it passes.
   If it fails, fix the reported issues before finishing.
2. **After creating or editing Python files**: run `make format` so formatting
   stays stable, then `make check`.
3. **Before committing**: run `make check` as the final gate.

## Notes

- Do not invoke `ruff`, `ty`, or `pytest` directly; prefer the Makefile targets
  so the command set stays in sync with `pyproject.toml` configuration.
- If a target fails because a tool is missing, run `uv sync --extra dev` first.
- `make check` is the single command to run when you want "everything green".
