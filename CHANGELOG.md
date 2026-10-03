# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html)
for the public API; while the major version is `0.x`, breaking changes may
occur in minor releases.

## [Unreleased]

## [0.1.0] - 2026-10-03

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

[Unreleased]: https://github.com/bcd00/orchetto/compare/v0.1.0...HEAD
[0.1.0]: https://github.com/bcd00/orchetto/releases/tag/v0.1.0
