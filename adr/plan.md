# Plan – v0.1

It is structured as:
- phases
- concrete tasks
- expected outputs
- acceptance criteria
- suggested file/module layout
- implementation notes and guardrails

The plan assumes:
- Python package
- local filesystem only
- CLI-based UX
- modular monolith
- iterative implementation with working checkpoints

I. Implementation strategy

Build in this order:

1. Core domain model
2. Pipeline loading and graph validation
3. `.orchetto/` state management
4. CLI skeleton
5. Run planning
6. Artefact registry
7. Python/Bash execution
8. Notebook runtime API
9. Notebook execution
10. Validation
11. Detached mode
12. Asset/step graph inspection
13. Diff/inspection UX
14. SQL and renderers
15. hardening/refinement

Important rule:
At the end of each phase, the package should still be runnable and testable.

II. Suggested repository layout

Use something like:

```text
src/
  orchetto/
    __init__.py
    api.py
    cli.py
    loader.py
    errors.py

    model/
      __init__.py
      defs.py
      run.py
      artefact.py
      validation.py

    graph/
      __init__.py
      builder.py
      topo.py
      selection.py

    storage/
      __init__.py
      paths.py
      runs.py
      artefacts.py
      indexes.py
      events.py

    runtime/
      __init__.py
      context.py
      planner.py
      engine.py
      cache.py
      env.py

    executors/
      __init__.py
      base.py
      python_step.py
      bash.py
      notebook.py
      sql.py

    runtime_api/
      __init__.py
      api.py

    validation/
      __init__.py
      builtins.py
      core.py

    inspect/
      __init__.py
      graph_views.py
      diff.py
      summarize.py
```

Tests:

```text
tests/
  unit/
  integration/
  fixtures/
```

III. Phase 0: bootstrap project

Goal:
Create a clean package skeleton with test tooling and CLI entrypoint.

Tasks:
1. Initialize package structure under `src/orchetto/`
2. Add packaging config
3. Add test framework
4. Add formatter/linter
5. Add a `orchetto` console script
6. Add minimal README with dev commands

Suggested tools:
- `pytest`
- `typer`
- `dataclasses`
- `pathlib`
- `json`
- `subprocess`
- `networkx` optional, but prefer simple native DAG logic initially

Deliverables:
- installable package
- `orchetto --help` works
- CI or local test command works

Acceptance criteria:
- `python -m orchetto.cli --help` prints usage
- `pytest` runs successfully with placeholder test

IV. Phase 1: core domain model

Goal:
Define the stable internal data structures.

Files:
- `model/defs.py`
- `model/run.py`
- `model/artefact.py`
- `model/validation.py`
- `errors.py`

Tasks:
1. Define `AssetDef`
2. Define `ExternalAssetDef`
3. Define `StepDef`
4. Define `PipelineDef`
5. Define `RunRecord`
6. Define `ArtefactRecord`
7. Define `ValidationResult`
8. Define core exceptions

Suggested exceptions:
- `PipelineError`
- `GraphError`
- `DefinitionError`
- `ExecutionError`
- `ValidationError`
- `StorageError`

Implementation notes:
- use frozen dataclasses where possible
- normalize fields to plain built-in types
- avoid runtime behaviour in model layer

Acceptance criteria:
- unit tests for dataclass construction
- invalid combinations rejected via explicit validation helpers

Example checks:
- `StepDef(kind="notebook")` requires `source`
- `python_step` cannot have both `source` and `callable`
- output asset names unique at pipeline validation time, not necessarily model construction time

V. Phase 2: public API constructors

Goal:
Create the user-facing code-first API.

Files:
- `api.py`
- `__init__.py`

Tasks:
1. Implement `asset()`
2. Implement `external()`
3. Implement `notebook()`
4. Implement `python_step()`
5. Implement `bash()`
6. Stub `sql()`
7. Implement `Pipeline` wrapper or alias over `PipelineDef`
8. Implement `param` helpers

Implementation rules:
- constructors should normalize user input into domain models
- `inputs`/`outputs` should resolve to asset names internally
- keep them thin; avoid graph logic here

Public exports in `orchetto/__init__.py`:
- `Pipeline`
- `asset`
- `external`
- `notebook`
- `python_step`
- `bash`
- `sql`
- `param`

Acceptance criteria:
- a sample pipeline definition file can be imported successfully
- simple constructor unit tests pass

VI. Phase 3: pipeline loading

Goal:
Load a pipeline definition from a Python module.

Files:
- `loader.py`

Tasks:
1. Implement `load_pipeline_from_module(module_path: str) -> PipelineDef`
2. Support patterns:
   - module contains `pipeline`
   - module contains `pipe`
3. Validate loaded object type
4. Add useful errors for import failures

CLI expectation later:
- `orchetto --module pipeline_def graph --steps`

Implementation notes:
- module path may be file path or import path
- start with file path support only if simpler
- do not execute anything except normal import side effects

Acceptance criteria:
- integration test loads `tests/fixtures/basic_pipeline.py`
- wrong module path gives clean error message

VII. Phase 4: graph building and validation

Goal:
Build and validate step and asset graphs.

Files:
- `graph/builder.py`
- `graph/topo.py`
- `graph/selection.py`

Tasks:
1. Build a step dependency graph from step inputs/outputs
2. Build an asset graph
3. Validate:
   - unique step names
   - unique produced asset names
   - all non-external inputs are resolvable
   - no cycles
4. Implement topological sort
5. Implement target selection:
   - full upstream closure for selected target
   - exclusive selection mode

Design:
- represent graph in simple dictionaries/sets
- avoid heavy graph library dependency unless needed

Suggested internal structures:
```python
step_deps: dict[str, set[str]]
produced_by: dict[str, str]
consumed_by: dict[str, set[str]]
```

Acceptance criteria:
- given a small pipeline, topological order is correct
- cycle detection raises `GraphError`
- missing inputs raise `GraphError`
- `exclusive` mode returns only target step(s)

VIII. Phase 5: `.orchetto/` filesystem layout and storage layer

Goal:
Create a stable local storage abstraction.

Files:
- `storage/paths.py`
- `storage/runs.py`
- `storage/artefacts.py`
- `storage/indexes.py`
- `storage/events.py`

Tasks:
1. Implement workspace root detection
2. Implement `.orchetto/` path helpers
3. Implement run directory creation
4. Implement JSON read/write helpers
5. Implement JSONL event append helper
6. Implement artefact directory helpers
7. Implement indexes:
   - runs index
   - assets index

Path helper API should expose:
- pipeline root
- runs dir
- run dir
- logs dir
- executed dir
- validations dir
- artefacts dir
- indexes dir
- pid file path

Implementation notes:
- keep storage atomic where practical:
  - write temp file then rename
- use UTF-8 JSON
- event stream format should be append-friendly

Acceptance criteria:
- calling storage setup creates `.orchetto/`
- run record can be persisted and loaded
- events can be appended to JSONL
- artefact version directory can be created

IX. Phase 6: run id generation and run records

Goal:
Create the minimum execution bookkeeping.

Files:
- `runtime/context.py`
- `model/run.py`
- `storage/runs.py`

Tasks:
1. Implement `generate_run_id()`
2. Create `RunRecord`
3. Capture metadata:
   - created_at
   - mode
   - targets
   - git commit if available
4. Persist run record to `.orchetto/runs/<run_id>/run.json`
5. Update global run index

Suggested `run_id` format:
- timestamp and short random suffix
- e.g. `2026-07-05T13-40-12Z_ab12cd`

Optional helper:
- `detect_git_commit()`

Acceptance criteria:
- `orchetto run ...` can at least create a run record before executing steps
- `orchetto runs` can list recorded runs

X. Phase 7: CLI skeleton with non-execution commands

Goal:
Implement a usable CLI before execution.

Files:
- `cli.py`

Commands to implement first:
1. `orchetto graph --steps`
2. `orchetto graph --assets`
3. `orchetto validate`
4. `orchetto runs`
5. `orchetto inspect run <run_id>`

Global option:
- `--module path/to/pipeline_def.py`

Tasks:
1. Parse CLI args
2. Load pipeline
3. Render basic text output
4. Return non-zero exit on failures

Implementation notes:
- start with plain text output
- JSON output can come later

Acceptance criteria:
- user can validate and inspect pipeline without executing anything
- graph command prints adjacency list or edge list

XI. Phase 8: execution planning

Goal:
Turn selected targets into an ordered execution plan.

Files:
- `runtime/planner.py`

Tasks:
1. Implement `ExecutionPlan`
2. Plan selected steps based on:
   - target names
   - mode
3. For normal build:
   - include upstream closure
   - topologically sort
4. For exclusive mode:
   - only selected target(s)
5. Represent per-step planned status:
   - pending
   - cached candidate
   - skipped
   - blocked

Suggested dataclasses:
```python
@dataclass
class PlannedStep:
    step_name: str
    reason: str
    status: str
```

```python
@dataclass
class ExecutionPlan:
    run_id: str
    mode: str
    targets: list[str]
    steps: list[PlannedStep]
```

Acceptance criteria:
- planner returns correct ordered steps for normal and exclusive modes
- plan is serializable and can be logged

XII. Phase 9: artefact registry and path materialization

Goal:
Support logical assets with run-scoped physical paths.

Files:
- `storage/artefacts.py`
- `model/artefact.py`

Tasks:
1. Implement asset name normalization for filesystem paths
2. Compute materialization directory:
   - `.orchetto/artefacts/<asset_name>/versions/<run_id>/`
3. Create `ArtefactRecord`
4. Register artefact versions
5. Maintain asset index with latest version references

Design decision:
For MVP, store physical artefacts under `.orchetto/artefacts/`.
This avoids complexity around arbitrary output paths.

Later, support custom path templates.

Functions to implement:
- `allocate_output_path(asset_name, run_id, format)`
- `register_artefact(record)`
- `get_latest_artefact(asset_name)`
- `list_artefact_versions(asset_name)`

Acceptance criteria:
- an artefact version directory is created per run
- artefact record is persisted
- `inspect asset` can read its version history

XIII. Phase 10: runtime API contract

Goal:
Define how executing code interacts with the system.

Files:
- `runtime_api/api.py`
- `runtime/context.py`

Tasks:
1. Define runtime context representation
2. Expose `ctx`
3. Implement:
   - `load(name)`
   - `save(name, value, format=None, metadata=None)`
   - `input_path(name)`
   - `output_path(name)`

Important implementation approach:
Use environment variables to point executing subprocesses at a serialized runtime context file.

For example:
- parent creates `.orchetto/runs/<run_id>/context/<step_name>.json`
- subprocess receives `ORCHETTO_CONTEXT_PATH=/.../context.json`

In `runtime_api/api.py`:
- lazily read context from env var
- resolve inputs and outputs through context file

Context file should include:
- run_id
- step_name
- params
- input asset mappings
- allocated output paths
- orchetto dir
- workspace root

Serialization support for `save()`:
Start with:
- DataFrame to parquet/csv if pandas available
- plain text / bytes
- JSON for dict/list
- pickle fallback only if explicit later

Keep MVP simple:
- initially support:
  - pandas DataFrame if pandas installed
  - JSON-serializable objects
  - plain text
  - bytes
- if unsupported type, raise clear error asking for manual path-based output

Acceptance criteria:
- a subprocess can import `orchetto.runtime_api` and see the correct `ctx.run_id`
- `save()` writes to the allocated output path and registers metadata
- `load()` reads upstream artefact from registered path

XIV. Phase 11: Python step executor

Goal:
Execute Python step sources in isolated subprocesses.

Files:
- `executors/base.py`
- `executors/python_step.py`
- `runtime/engine.py`
- `runtime/env.py`

Tasks:
1. Define executor interface
2. Implement Python source execution
3. Inject runtime context env vars
4. Capture stdout/stderr
5. Stream output to:
   - console
   - step log file
6. Mark step status in event stream

Execution model:
- run Python source in subprocess:
  - `python path/to/source.py`
- or for callable later:
  - module runner helper

Initial scope:
Implement `source` mode only first.

Event stream entries:
- step started
- stdout line
- stderr line
- step finished
- step failed

Acceptance criteria:
- a Python step can print output visible in console
- the step can use `load()`/`save()`
- logs are persisted under `.orchetto/runs/<run_id>/logs/`

XV. Phase 12: Bash executor

Goal:
Execute Bash steps with the same runtime contract.

Files:
- `executors/bash.py`

Tasks:
1. Support bash from `command`
2. Optionally support bash from `source` file
3. Inject env vars:
   - `ORCHETTO_RUN_ID`
   - `ORCHETTO_STEP_NAME`
   - `ORCHETTO_CONTEXT_PATH`
   - named input/output paths if useful
4. Capture and stream stdout/stderr
5. Ensure non-zero exit becomes step failure

Acceptance criteria:
- a bash step can read env vars and produce a file output
- logs stream correctly
- artefact gets registered if produced through expected output path

XVI. Phase 13: execution engine

Goal:
Run an `ExecutionPlan`.

Files:
- `runtime/engine.py`

Tasks:
1. Implement engine loop over planned steps
2. For each step:
   - emit start event
   - allocate output locations
   - build step context file
   - invoke executor
   - collect outputs
   - run validators
   - emit finish/fail event
3. Update run record status at end
4. Stop on first failure for MVP

Engine interface:
```python
def execute_plan(
    pipeline_def: PipelineDef,
    plan: ExecutionPlan,
    workspace_root: Path,
    stream_to_console: bool = True,
) -> RunRecord:
    ...
```

Acceptance criteria:
- end-to-end execution works for a pipeline with:
  - external input
  - Python step
  - Bash step
- run status is correct
- failed step stops downstream execution

XVII. Phase 14: basic validation framework

Goal:
Support post-output and external asset validation.

Files:
- `validation/core.py`
- `validation/builtins.py`

Tasks:
1. Define `Validator` protocol
2. Implement:
   - `file_exists`
   - `row_count`
   - `not_null`
   - `unique`
   - `custom`
3. Attach validators to:
   - external assets
   - step outputs
4. Persist validation results in:
   - run validations dir
   - artefact metadata if useful
5. Treat failures as configurable:
   - MVP: fail step on validator `fail`

Implementation notes:
- `row_count`, `not_null`, `unique` can assume pandas-readable tabular files for MVP
- if pandas unavailable, return clear error or skip with warning

Acceptance criteria:
- invalid data causes validation failure
- validation results are inspectable from disk
- run output summarizes pass/fail validators

XVIII. Phase 15: external asset support in execution

Goal:
Resolve pipeline inputs that steps do not produce.

Tasks:
1. Register external assets in graph builder
2. Validate external assets before dependent step runs
3. Make `load()` support external asset URIs/paths
4. Include external assets in asset graph output

Acceptance criteria:
- a step can depend on an external parquet/json/text file
- missing external asset causes clean failure before execution
- `graph --assets` includes external nodes

XIX. Phase 16: notebook executor

Goal:
Execute notebook steps properly and stream cell output.

Files:
- `executors/notebook.py`

Recommended approach:
Use a notebook execution library if practical, but keep wrapper logic yours.
Likely candidates:
- `nbclient`
- `nbformat`

Tasks:
1. Load notebook source
2. Inject runtime initialization cell or parameter/context mechanism
3. Execute in fresh kernel
4. Stream cell outputs as they occur
5. Save executed notebook to:
   - `.orchetto/runs/<run_id>/executed/<step_name>.ipynb`
6. Preserve partial notebook on failure if possible

Important design choice:
Prefer `.ipynb` support first.
Text-notebook/Jupytext support can be added by converting source to notebook form before execution.

Streaming requirement:
- cell boundaries visible in console
- stdout/stderr visible live
- traceback visible live on failure

Acceptance criteria:
- a notebook step can call `load()` and `save()`
- executed notebook is stored
- console shows cell output
- failing cell traceback is visible

XX. Phase 17: notebook source formats

Goal:
Support text-backed notebooks.

Tasks:
1. Add support for `.py` notebook sources
2. Decide conversion path:
   - Jupytext if dependency is acceptable
   - or only `.ipynb` in v0.1 and defer `.py`
3. Normalize notebook source before execution

Recommendation:
If agent time is limited, support:
- `.ipynb` first
- plain `.py` via Python executor for now
- Jupytext integration later

Acceptance criteria:
- clear user behaviour for `.ipynb`
- no ambiguous magic for `.py`

Decision (implemented):
- Notebook steps (`kind="notebook"`) accept `.ipynb` and Jupytext text
  formats (`.py`, `.md`, `.Rmd`, `.R`, `.jl`, `.qmd`).
- `.ipynb` files are read directly via `nbformat`; text formats are
  converted to notebook form via `jupytext` at execution time.
- `jupytext` is an optional dependency in the `notebook` extras group.
  Users without it installed get a clear error pointing to `pip install
  jupytext`.
- The `kind="notebook"` declaration disambiguates intent — no magic
  detection based on file content. A `.py` file with `kind="notebook"`
  is treated as a text notebook; a `.py` file with `kind="python"` is
  executed as a plain script.
- `validate_step_def` rejects unsupported extensions (e.g. `.json`)
  with a clear error listing accepted formats.
- The executed notebook is always saved as `.ipynb` regardless of the
  source format.

XXI. Phase 18: CLI run command

Goal:
Expose execution via CLI.

Commands:
- `orchetto run <target>`
- `orchetto run <target> --exclusively`
- `orchetto run <target> --detach`
- `orchetto run <target> --param key=value`
- `orchetto run <target> --module path`

Tasks:
1. Parse target and mode
2. Load pipeline
3. Build plan
4. Create run record
5. Execute plan
6. Print summary:
   - run id
   - steps run/cached/skipped/failed
   - artefact locations

Acceptance criteria:
- a user can execute a sample pipeline from CLI
- errors produce non-zero exit code
- logs and run state persist

XXII. Phase 19: live logging and event streaming UX

Goal:
Make console output genuinely useful.

Tasks:
1. Standardize event schema in JSONL
2. Implement console renderer for events
3. Prefix logs with step name
4. Distinguish:
   - stdout
   - stderr
   - validation
   - status transitions
5. For notebooks, show cell identifiers

Example event types:
- `run_started`
- `step_started`
- `step_stdout`
- `step_stderr`
- `step_finished`
- `step_failed`
- `validation_passed`
- `validation_failed`
- `artefact_registered`
- `run_finished`

Acceptance criteria:
- foreground run output is readable and step-scoped
- logs can be replayed from event file

XXIII. Phase 20: detached mode

Goal:
Support background execution without `nohup`.

Tasks:
1. Implement `--detach`
2. Spawn child process to execute run
3. Write PID file
4. Return immediately with `run_id`
5. Implement:
   - `orchetto status <run_id>`
   - `orchetto logs <run_id>`
   - `orchetto logs <run_id> -f`

Implementation note:
Simplest robust approach:
- detached command re-invokes CLI in child mode with hidden flag, e.g. `--internal-run-id`
- child writes logs/events as normal
- parent exits after printing run id

Acceptance criteria:
- detached run continues after parent exits
- logs can be tailed
- status reflects running/completed/failed

XXIV. Phase 21: inspect commands

Goal:
Make outputs and runs discoverable.

Commands:
- `orchetto inspect run <run_id>`
- `orchetto inspect asset <asset_name>`
- `orchetto runs`

Tasks:
1. Display run summary:
   - mode
   - targets
   - step outcomes
   - produced artefacts
   - validation results
2. Display asset summary:
   - producing step
   - versions
   - latest version
   - validation history
3. Improve runs listing:
   - status
   - created time
   - target(s)

Acceptance criteria:
- easy to answer:
  - what did this run produce?
  - what versions exist for this asset?

XXV. Phase 22: graph views

Goal:
Expose both step graph and asset graph.

Files:
- `inspect/graph_views.py`

Tasks:
1. Implement text rendering for step graph
2. Implement text rendering for asset graph
3. Optional DOT export:
   - `orchetto graph --steps --dot`
   - `orchetto graph --assets --dot`

Recommendation:
DOT export is high leverage and low overhead.

Acceptance criteria:
- graph output is understandable
- asset graph includes external assets and produced assets
- DOT files can be rendered with Graphviz externally

XXVI. Phase 23: caching and changed-only execution

Goal:
Add selective rebuild behaviour.

Files:
- `runtime/cache.py`

Tasks:
1. Compute step fingerprint from:
   - step source hash
   - params hash
   - upstream artefact hashes
2. Persist step execution cache records
3. Mark planned steps as cached when fingerprints match
4. Implement `--changed-only`
5. Implement `--force`

Important nuance:
Do not conflate:
- cache hit
- asset publication
- user intent

In MVP:
- cache hit means skip execution
- output references reuse prior artefact version metadata

Acceptance criteria:
- unchanged steps are skipped in normal mode
- `--force` re-executes selected target
- `--changed-only` only runs changed steps and selected closure

XXVII. Phase 24: exclusive execution semantics

Goal:
Support your desired non-forcing behaviour.

Tasks:
1. Finalize `--exclusively`
2. In this mode:
   - do not traverse upstream build graph
   - require all declared input assets to resolve to existing versions
3. Error clearly if any required input is unavailable

Acceptance criteria:
- `orchetto run step_x --exclusively` only runs `step_x`
- if upstream artefacts are present, step works
- if not, user gets explicit missing-input error

XXVIII. Phase 25: run diffing

Goal:
Help users compare outputs across code changes.

Files:
- `inspect/diff.py`

Tasks:
1. Implement `orchetto diff run <run_a> <run_b>`
2. Compare:
   - step outcomes
   - produced assets
   - artefact hashes
   - validation results
3. Show summary:
   - added assets
   - removed assets
   - changed assets
   - unchanged assets

MVP scope:
Metadata/hash diff only.
Content-level dataset diffs later.

Acceptance criteria:
- two runs with different outputs show changed assets clearly

XXIX. Phase 26: SQL executor

Goal:
Support SQL steps as first-class steps.

Files:
- `executors/sql.py`

Tasks:
1. Execute SQL from file
2. Support connection string input
3. Materialize outputs to file/table as declared
4. Capture logs and failures
5. Add validators on SQL outputs

Implementation caution:
Keep initial SQL support narrow.
Example:
- DuckDB or SQLite first

Acceptance criteria:
- SQL step can produce a file-based artefact or named table
- logs/errors are visible

XXX. Phase 27: notebook renderers

Goal:
Support multi-format notebook outputs.

Tasks:
1. For notebook steps, render:
   - executed `.ipynb`
   - optional `.html`
   - optional `.pdf`
2. Register render artefacts as normal asset versions
3. Keep rendering decoupled from notebook execution result where possible

Recommendation:
Implement HTML before PDF.
PDF is often much more brittle.

Acceptance criteria:
- notebook step can declare multiple outputs
- render files appear in artefact registry

XXXI. Phase 28: polishing and hardening

Goal:
Make the tool resilient and pleasant.

Tasks:
1. Improve error messages
2. Add richer integration tests
3. Add signal handling for cancellation
4. Ensure partial failures still preserve logs/notebooks
5. Add retention/clean-up command later
6. Add `orchetto doctor` or `orchetto validate` enhancements

Nice-to-have commands:
- `orchetto clean cache`
- `orchetto clean runs`
- `orchetto doctor`

Decision (implemented):

1. Error messages:
   - Enhanced the "no registered version" error in `_resolve_input_path`
     to suggest running upstream steps or using `--force`.
   - All `PipelineError` subclasses in the CLI are caught and rendered
     with red highlighting and a non-zero exit code.

2. Integration tests:
   - `tests/integration/test_hardening.py` covers partial failure
     artefact preservation, event stream integrity, doctor health
     checks, and clean-then-doctor consistency.
   - `tests/unit/test_engine.py` adds cancellation and crash protection
     tests.
   - `tests/unit/test_cli.py` adds 12 tests for clean cache, clean runs,
     and doctor commands.

3. Signal handling for cancellation:
   - `_CancelEvent` class in `cli.py` provides a thread-safe flag.
   - `SIGINT` and `SIGTERM` handlers are installed around the
     `execute_plan` call and restored in a `finally` block.
   - The `cancel_check` callback is checked before each step in
     `execute_plan`. When triggered, the run is marked `RUN_CANCELLED`,
     the run record is persisted, and a terminal `run_finished` event
     is emitted. Completed step logs and artefacts are preserved.

4. Crash protection:
   - The main execution loop in `execute_plan` is wrapped in
     `try/except Exception`. On unexpected errors, the run record is
     persisted as `RUN_FAILED` with `finished_at` set, and a
     `run_finished` event with the error message is emitted.
   - A `_finished` flag prevents duplicate `run_finished` events if
     the exception occurs during the success path's own event emission.
   - Logs, artefacts, and executed notebooks from completed steps
     remain on disk.

5. Clean-up commands:
   - `orchetto clean cache` removes all `*.json` cache records under
     `.orchetto/cache/`. Supports `--dry-run`.
   - `orchetto clean runs` removes old run directories. Supports
     `--keep N` (preserve most recent), `--status` (filter by status),
     and `--dry-run`. The runs index is updated under lock before
     directory deletion so that interruption leaves orphaned
     directories (detectable by `doctor`) rather than dangling index
     references.

6. `orchetto doctor`:
   - Check 1: top-level `.orchetto/` subdirectories exist.
   - Check 2: runs index is readable; indexed runs have directories
     and `run.json` files.
   - Check 3: assets index is readable; indexed versions have
     metadata files.
   - Check 4: orphaned run directories (on disk but not in index).
   - Check 5: stale PID files (process no longer alive).
   - Exits non-zero if any issues are found.

Known limitations (MVP):
- `_is_child_alive` uses `os.kill(pid, 0)` which checks whether *any*
  process with that PID exists, not specifically the original child.
  PID reuse by the OS can cause false negatives. This is documented in
  the `doctor` command's Check 5 comment and is an inherent limitation
  of PID-based liveness checks without additional mechanisms (e.g.,
  process groups, PID FDs).

XXXII. Minimal test plan by phase

This is important for agent guidance.

1. Domain tests
- constructors work
- invalid combinations rejected

2. Graph tests
- dependencies inferred correctly
- cycles rejected
- exclusive selection works

3. Storage tests
- `.orchetto/` created
- run record persisted
- artefact index persisted

4. Runtime API tests
- `ctx` loads from env
- `save()` writes expected files
- `load()` resolves paths

5. Executor tests
- Python step prints and saves output
- Bash step prints and saves output
- notebook step executes and stores executed notebook

6. Validation tests
- row count and not-null validators pass/fail correctly

7. CLI integration tests
- `run`
- `runs`
- `inspect run`
- `inspect asset`
- `graph --steps`
- `graph --assets`
- `logs -f` for detached mode if possible

XXXIII. Suggested milestone breakdown

Milestone 1: definition and graphing
Includes:
- API
- loader
- graph validation
- `graph`
- `validate`

Milestone 2: local run state
Includes:
- `.orchetto/`
- run ids
- run records
- inspect/list runs

Milestone 3: execution core
Includes:
- planner
- artefact registry
- runtime API
- Python/Bash execution
- `run`

Milestone 4: notebook-native workflow
Includes:
- notebook executor
- live cell output
- executed notebook persistence

Milestone 5: data quality and control
Includes:
- validation
- external assets
- changed-only
- exclusive mode

Milestone 6: observability and portability
Includes:
- detached mode
- logs/status
- run diff
- SQL
- notebook rendering

XXXIV. Coding agent instructions

If you are handing this to an agent, these constraints will help a lot:

1. Never mix domain models and filesystem side effects in the same module.
2. Prefer small pure functions for graph resolution and cache key computation.
3. Use dataclasses for internal models unless a stronger need emerges.
4. Keep persisted JSON formats explicit and versionable.
5. Add tests with every phase before moving on.
6. Do not introduce a database before JSON/JSONL starts to hurt.
7. Do not build a web UI before CLI inspection commands are excellent.
8. Do not implement dynamic DAG mutation in v0.1.

XXXV. Concrete first 10 tasks for the coding agent

If you want the agent to start immediately, I’d give it these exact first tasks:

1. Create package skeleton and CLI entrypoint.
2. Implement domain dataclasses:
   - `AssetDef`
   - `ExternalAssetDef`
   - `StepDef`
   - `PipelineDef`
3. Implement public API functions:
   - `asset`
   - `external`
   - `notebook`
   - `python_step`
   - `bash`
   - `Pipeline`
4. Implement pipeline loader from Python file path.
5. Implement graph builder and topological sort.
6. Implement graph validation:
   - duplicate steps
   - duplicate outputs
   - missing inputs
   - cycles
7. Implement `.orchetto/` path helper and run record persistence.
8. Implement CLI commands:
   - `graph --steps`
   - `graph --assets`
   - `validate`
   - `runs`
9. Implement artefact path allocation and artefact record persistence.
10. Implement runtime context serialization and `orchetto.runtime_api` with `ctx`, `load`, `save`, `input_path`, `output_path`.

That sequence gets you to a strong foundation quickly.

XXXVI. Concrete next 10 tasks after that

11. Implement Python step executor with stdout/stderr streaming.
12. Implement Bash executor.
13. Implement execution planner and engine.
14. Implement CLI `run <target>`.
15. Implement external asset resolution.
16. Implement validator protocol and built-ins.
17. Persist validation results.
18. Implement `inspect run` and `inspect asset`.
19. Implement detached mode with PID/log follow.
20. Implement notebook executor and executed notebook storage.

XXXVII. Definition of done for v0.1

I would consider v0.1 done when all of these are true:

- A user can define a pipeline entirely in Python.
- A pipeline can include external, Python, Bash, and notebook steps.
- Running a target creates a run-scoped record in `.orchetto/`.
- Run versions outputs.
- `run_id` is accessible inside executing code.
- Notebook cell output streams to console.
- Executed notebooks are saved.
- Basic validators can fail runs.
- Asset and step graphs can be inspected.
- Detached/background execution works.
- Exclusive execution works.
