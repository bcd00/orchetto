# Contributing to orchetto

Thanks for your interest in contributing! This document covers local
development set-up and the conventions the project follows. AI coding
assistants should also read [`AGENTS.md`](AGENTS.md).

## Development set-up

This project uses [uv](https://docs.astral.sh/uv/) for dependency and
environment management, and requires Python >= 3.14.

```bash
git clone https://github.com/bcd00/orchetto
cd orchetto

# install the package (editable) + dev tooling + every optional extra
uv sync --all-extras
```

If you prefer plain pip: `pip install -e ".[dev]"`.

## Common commands

A `Makefile` wraps the standard `uv run` invocations:

| Command | What it does |
|---|---|
| `make format` | `ruff format .` + `ruff check --fix .` |
| `make lint` | `ruff check .` + `ty check .` |
| `make test` | `pytest` |
| `make coverage` | `pytest` with coverage, writes `coverage.xml` |
| `make coverage-html` | coverage with HTML report under `htmlcov/` |
| `make coverage-report` | re-print last coverage summary |
| `make check` | `lint` + `coverage` — the default gate |

`make check` is the single command everything should pass before you open a
pull request (CI runs the same gate).

## Project layout

```text
src/orchetto/        package sources (see README for the module map)
tests/
  unit/              unit tests, one module per package area
  integration/       end-to-end tests (in-process via CliRunner)
  e2e/               real-subprocess CLI tests against the playground project
  fixtures/          sample pipeline definitions
adr/                 architecture decision records
docs/                user-facing documentation
```

## Style notes

- Formatting is enforced by `ruff format` (double quotes, spaces); line length
  is 100.
- Lint rules live in `pyproject.toml` (`[tool.ruff.lint]`); type checking uses
  `ty`.
- Prefer plain `dataclasses` for domain models and plain text/JSON output for
  CLI UX.

## Pull requests

1. Fork or branch from `main`, and keep PRs focused; one topic per PR.
2. Add or extend tests for any behaviour change.
3. Run `make check` before pushing.
4. Populate the PR template; link any related issues.

## Reporting issues

Bugs and feature requests go through the GitHub issue templates. Security
vulnerabilities should **not** be filed as public issues — see
[`SECURITY.md`](SECURITY.md).

## Licensing

By contributing, you agree that your contributions will be licensed under the
MIT License that covers this project.
