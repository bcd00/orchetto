# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html)
for the public API; while the major version is `0.x`, breaking changes may
occur in minor releases.

## [0.1.0] - 2026-11-14

Initial release.

### Added

- Code-first pipeline definitions in plain Python (`Pipeline`, `python_step`,
  `bash`, `notebook`, `sql`, `external`, `param`).
- Multiple step types: Python scripts, Bash commands, Jupyter notebooks
  (`.ipynb` and Jupytext text formats), and SQL (DuckDB / SQLite).
- Step-level caching with fingerprinting, plus `--force` and `--changed-only`
  selective rebuild modes.
- Exclusive execution mode (`--exclusively`) for running a single step against
  existing artefacts.
- Detached execution (`--detach`) with PID tracking, status polling, and
  followable logs (`orchetto logs <run_id> -f`).
- Validation framework with built-in validators (`file_exists`, `row_count`,
  `not_null`, `unique`, `custom`) and pass/fail/warn severities.
- Run inspection and diffing (`inspect run`, `inspect asset`, `diff run`).
- Step and asset graph visualisation with optional DOT export.
- Graceful `SIGINT`/`SIGTERM` cancellation and crash protection that preserves
  logs, artefacts, and executed notebooks.
- Workspace health checks (`orchetto doctor`) and clean-up commands
  (`clean cache`, `clean runs` with `--dry-run` / `--keep` / `--status`).
- Ploomber project migration (`orchetto migrate ploomber`) with a migration
  report.
- End-to-end test suite under `tests/e2e/` that drives the real CLI through
  `python -m orchetto` subprocesses against a fresh copy of the playground
  project: full pipeline runs and artefact contents, cache hits, parameter
  round-trips, typed rejection of bad parameters, detached-run lifecycle
  and failure visibility, exclusive mode, plus `graph`, `validate`, and
  `doctor` sanity.  It runs as part of the default `pytest` suite, so CI
  exercises the documented playground workflow on every change.

### Fixed

- `duckdb` is pinned to `1.5.6`, which publishes CPython 3.14 wheels.  The
  previous `1.3.2` pin predates 3.14, so installation compiled duckdb from
  source for roughly 15 minutes on machines without a cached build.
- `--param` overrides are now coerced to the types declared by `param.int()`,
  `param.float()`, `param.bool()`, and `param.string()`, so step scripts
  receive properly typed values instead of raw strings.  Previously the
  playground's documented `--param min_orders=5` crashed inside the step with
  `int >= str`.
- Unknown `--param` keys and values that cannot be coerced are rejected at
  invocation time (exit code 2) with a clear message, before any run state is
  created.
- `--detach` now works with a relative `--module` path from a subdirectory:
  the detached child previously resolved the path against the workspace root
  and crashed before starting.  Child-run failures are still recorded on the
  run record.
- Failed and cancelled runs no longer print a bare `Error: ` line with an
  empty message after the run summary.
- `orchetto logs` now prints the detached child's output (`detached.log`)
  when a detached run died before executing any step, so the failure cause is
  visible without hunting for the file on disk.
- `.gitignore` covers the actual `.orchetto/` state directory (the previous
  `.pipeline/` pattern was stale), so trying the playground no longer leaves
  untracked state in `git status`.

[0.1.0]: https://github.com/bcd00/orchetto/releases/tag/v0.1.0
