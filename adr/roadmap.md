# Roadmap

This document tracks the project's direction: what shipped in the current
release, the guiding principles, and the planned/under-consideration work
ahead. For the reasoning behind design decisions, see the architecture notes
in [`adr/architecture.md`](architecture.md) and the API reference in
[`adr/api.md`](api.md).

## Current state (v0.1)

orchetto is a local-first, notebook-native pipeline runner. The initial
release provides:

- Code-first pipeline definitions (Python, Bash, notebook, SQL, external assets).
- Step-level caching with fingerprinting, selective rebuild (`--force`,
  `--changed-only`), and exclusive execution.
- Versioned artefact storage under `.orchetto/` with run records, indexes, and
  an append-only event stream.
- Detached execution with PID tracking, live log tailing, and status polling.
- A validation framework (built-in validators, severity levels).
- Run inspection, asset lineage, run diffing, and graph visualisation (text
  and DOT export).
- Workspace health checks (`orchetto doctor`) and retention/clean-up commands.
- Ploomber project migration.

Explicit non-goals for the current architecture: distributed execution, cloud
control planes, and multi-tenant operation. orchetto is deliberately a
local-first, single-operator tool.

## Guiding principles

These guardrails shaped v0.1 and continue to apply:

1. Keep domain models free of filesystem side effects.
2. Prefer small, pure functions for graph resolution and cache-key computation.
3. Keep persisted JSON formats explicit and versionable; do not introduce a
   database until the JSON/JSONL storage demonstrably hurts.
4. Do not build a web UI before the CLI inspection commands are excellent.
5. No dynamic DAG mutation in the execution engine.
6. Every change ships with tests; the package stays runnable and testable at
   all times.

## Near term (next releases)

Stabilisation and ecosystem work around the v0.1 core:

- **API hardening** — review the public constructors (`Pipeline`,
  `python_step`, `bash`, `notebook`, `sql`, `external`) for consistency and
  error-message quality before the API gathers external users; refine the
  documented API surface in [`adr/api.md`](api.md).
- **Fix the detached-run liveness check** — `_is_child_alive` currently uses
  `os.kill(pid, 0)`, which cannot distinguish the original child from a
  reused PID. Move to a more robust mechanism (process groups, PID files with
  start-time validation, or platform-specific PID FDs where available).
- **CI and release automation** — GitHub Actions for lint/type-check/tests on
  every change and Trusted-Publishing releases on version tags.
- **Content-level run diffing** — beyond hash/metadata comparison, optional
  data-level diffs for tabular artefacts.
- **More built-in validators and richer severity handling** in the validation
  framework.

## Mid term (candidates)

Under consideration; will be scoped when the near-term items settle:

- **Custom artefact path templates** — output locations beyond
  `.orchetto/artefacts/` for users who need artefacts in specific project
  locations.
- **Additional serialisation formats** in the in-step runtime API (beyond
  pandas/DataFrame, JSON, text, and bytes), with explicit opt-in for anything
  unsafe.
- **Scheduling hooks** — light-weight recurring or job-triggered invocation of
  existing pipelines, without becoming a workflow scheduler.
- **Parallel step execution** within dependency-safe limits of the current
  planner, as an opt-in alternative to serial execution.
- **Richer notebook rendering targets** (HTML is supported today; PDF and
  other formats remain brittle but can be revisited).

## Longer term (ideas)

Not committed; recorded so direction stays deliberate:

- A local server/dashboard for run browsing — only once the CLI experience is
  genuinely excellent.
- Plug-in interface for custom executors and validators.
- Remote storage backends for artefacts — only if they can be added without
  compromising the local-first model.

## How to influence direction

Open a [feature request](https://github.com/bcd00/orchetto/issues/new/choose)
describing the problem you are trying to solve; roadmap items are prioritised
by real usage, not by feature lists.
