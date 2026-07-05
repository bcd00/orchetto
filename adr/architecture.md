# Architecture document

1. Project summary

Goal:
Build a local-first, code-defined pipeline framework for notebooks, Python, SQL, and Bash, with versioned artefacts, explicit validation, strong CLI observability, and first-class lineage.

Non-goals for initial versions:
- distributed execution
- cloud control plane
- multi-user tenancy
- complex scheduler
- remote orchestration service
- dynamic DAGs with arbitrary runtime graph mutation

Primary users:
- data scientists
- ML practitioners
- analytics engineers
- researchers using notebooks locally or on a single VM/workstation

Primary use cases:
- define pipelines in Python, not YAML
- execute notebooks in dependency order
- pass data via named versioned artefacts
- inspect and diff outputs between runs
- validate data contracts
- support notebook, Python, SQL, Bash steps
- run in foreground or detached mode
- browse step and asset graphs

2. Product principles

1. Code-first, not YAML-first
- Pipelines are defined in Python.
- Optional config files may exist for project settings only.
- No required pipeline DSL in YAML.

2. Local-first, inspectable state
- All runtime state lives under `.orchetto/`.
- A user should be able to inspect runs, logs, and metadata from disk.

3. Assets are first-class
- Steps are execution units.
- Assets/artefacts are the primary outputs users care about.
- Graphing and history should centre on assets as much as steps.

4. Explicit contracts over hidden magic
- Inputs, outputs, external sources, and validations are declared.
- Avoid heavy notebook introspection or implicit namespace scraping.

5. Version everything by run
- Outputs are versioned by default.
- Overwrite-in-place is convenience behaviour, not the storage model.

6. UX over orchestration breadth
- Excellent CLI, logging, notebook execution visibility, and debugging matter more than advanced scheduling.

3. Core concepts

3.1 Pipeline
A Pipeline is a collection of Step and ExternalAsset definitions, plus project-level settings.

Responsibilities:
- define graph
- validate graph
- resolve dependencies
- expose targets to CLI/runtime

3.2 Step
A Step is an executable node.

Initial step kinds:
- notebook
- python
- sql
- bash

Each Step has:
- unique name
- source definition
- inputs
- outputs
- params
- validators
- execution options
- materializers/renderers depending on type

3.3 Asset
An Asset is a named logical data/report/output entity.

Examples:
- `customers.cleaned`
- `features.customer_features`
- `reports.monthly_report.ipynb`
- `reports.monthly_report.pdf`

An Asset has:
- logical name
- type/kind
- format
- producing step or external source
- version history
- validation history
- metadata

3.4 ExternalAsset
An ExternalAsset is a graph node that the pipeline depends on but does not build.

Examples:
- local file
- database table
- S3 object/prefix
- manually refreshed dataset

External assets support:
- metadata
- validators
- optional freshness checks
- optional version/fingerprint detection

3.5 Run
A Run is one pipeline execution instance with a stable `run_id`.

A Run records:
- selected targets
- execution mode
- resolved graph/subgraph
- params/context
- git/environment metadata
- logs
- produced artefact versions
- validation results
- final status

3.6 Artefact version
An ArtefactVersion is a physical materialization of an Asset for a specific run.

It includes:
- `asset_name`
- `run_id`
- path/URI
- content hash
- metadata
- validation results
- producer step
- timestamps

4. System architecture

Use a modular monolith initially.

Top-level modules:

- `orchetto.api`
  - user-facing Python API for pipeline definitions

- `orchetto.model`
  - immutable core domain models:
    - PipelineDef
    - StepDef
    - AssetDef
    - ExternalAssetDef
    - RunRecord
    - ArtefactRecord

- `orchetto.graph`
  - DAG construction
  - dependency validation
  - topological ordering
  - subgraph selection
  - step graph and asset graph generation

- `orchetto.runtime`
  - execution planner
  - run context
  - cache/rebuild decisions
  - execution state machine

- `orchetto.executors`
  - notebook executor
  - python executor
  - sql executor
  - bash executor

- `orchetto.artefacts`
  - asset registry
  - version storage
  - path resolution
  - content hashing
  - retention helpers

- `orchetto.validation`
  - validation API
  - built-in validators
  - result recording
  - schema integrations later

- `orchetto.storage`
  - local filesystem-backed metadata store
  - indexes and records in JSON/TOML/SQLite
  - choose simple storage now, abstract later

- `orchetto.cli`
  - run/status/logs/inspect/graph/diff commands

- `orchetto.rendering`
  - notebook render to ipynb/html/pdf
  - report materializations

5. Repository/runtime state layout

All runtime state lives under `.orchetto/`.

Suggested layout:

```text
.orchetto/
  settings.toml
  runs/
    <run_id>/
      run.json
      events.jsonl
      logs/
        <step_name>.log
      executed/
        <step_name>.ipynb
      render/
        <step_name>.html
        <step_name>.pdf
      validations/
        <asset_name>.json
      artefacts/
        manifest.json
  artefacts/
    <asset_name>/
      versions/
        <run_id>/
          data...
          metadata.json
      aliases/
        latest
        stable
  cache/
    step-executions/
  indexes/
    runs.json
    assets.json
    steps.json
  pids/
    <run_id>.pid
```

Notes:
- `artefacts/` may store payloads directly for local outputs.
- Alternatively, payloads can live in project paths while `.orchetto/indexes` records mappings.
- Prefer a design that can support both.

6. Execution model

6.1 Graph resolution
Pipeline definitions are imported from a Python module, producing:
- step graph
- asset graph

Graph validation checks:
- unique step names
- unique output asset names
- no cycles
- all inputs resolved
- external assets not accidentally executable
- output names do not collide ambiguously

6.2 Execution unit
The execution unit is a Step run within a Run context.

Default execution isolation:
- notebook: fresh kernel/process
- python: fresh process by default
- sql: separate DB session/transaction policy configurable
- bash: subprocess

No shared in-memory data between steps.

6.3 Data passing
Data flows via assets, not in-memory objects across steps.

Allowed:
- small parameters passed via context/params
- large data via files/tables/declared outputs

6.4 Execution modes
Support these modes in MVP design, even if initially only a subset is fully implemented:

- `build`
  - normal dependency traversal

- `exclusive`
  - run selected steps only, assuming dependencies are already materialized

- `missing_only`
  - run only missing outputs

- `changed_only`
  - run only changed steps

- `force`
  - ignore cache for selected targets

6.5 Caching/change detection
Step cache key should include:
- step definition fingerprint
- source content hash
- params hash
- upstream artefact version hashes
- relevant environment fingerprint if configured

Decision outcomes:
- `cached`
- `needs_run`
- `skipped_by_mode`
- `blocked`

7. Runtime context

Every executing step receives a `RunContext`.

Minimum fields:
- `run_id`
- `pipeline_name`
- `step_name`
- `started_at`
- `params`
- `git_commit` if available
- `workspace_root`
- `orchetto_dir`
- `mode`

Capabilities:
- resolve input asset paths/URIs
- save outputs
- emit metrics
- log messages
- attach metadata
- record validations

Notebook runtime API should expose the same context cleanly.

8. Notebook execution architecture

Notebook execution is central, so keep it simple and explicit.

Source formats:
- `.ipynb`
- text notebooks via Jupytext-compatible `.py` or `.md` later
- plain `.py` notebook-style scripts optional

Execution behavior:
- inject runtime context and params
- execute notebook in fresh kernel
- stream cell outputs to CLI and step log
- persist executed notebook
- support multiple render outputs

Outputs:
- declared data assets via API calls
- executed notebook artefact
- optional HTML/PDF render artefacts

Avoid:
- inferring outputs from arbitrary global variables
- relying heavily on notebook metadata for contracts

9. Validation architecture

Validation is attached to assets and optionally steps.

Validation phases:
- pre-execution
  - validate external/source availability if needed
- post-materialization
  - validate produced assets
- comparison/regression
  - compare against prior selected version

Validation result model:
- status: pass / warn / fail
- validator name
- target asset/version
- structured details
- summary message

Built-in validation categories:
- existence
- row count
- file size
- schema placeholder interface
- custom callable validator

Design for extension:
- validator protocol/interface
- asset-type-specific validators

10. Artefact/versioning architecture

Logical vs physical model:

Logical:
- asset name: `features.customer_features`

Physical:
- materialization path tied to `run_id`

Each materialization must record:
- logical asset name
- producing step
- run id
- path/URI
- format
- content hash
- size
- created timestamp

Aliases:
- `latest`
- user-defined aliases later

Important behaviors:
- default is to create a new version per successful run
- “publish latest alias” can be separate from “materialize”
- comparing run outputs must be easy

11. Graph model

Maintain two graphs:

11.1 Step graph
Nodes:
- steps

Edges:
- execution dependencies

Use for:
- scheduling
- topological ordering
- execution planning
- debug

11.2 Asset graph
Nodes:
- assets
- external assets
- optionally steps as transform nodes in a bipartite view

Edges:
- step consumes asset
- step produces asset

Use for:
- lineage
- discoverability
- impact analysis
- validation/health display

12. CLI architecture

Core commands:

- `orchetto run <target>`
- `orchetto runs`
- `orchetto status <run_id>`
- `orchetto logs <run_id> [-f]`
- `orchetto inspect run <run_id>`
- `orchetto inspect asset <asset_name>`
- `orchetto graph --steps`
- `orchetto graph --assets`
- `orchetto diff run <run_a> <run_b>`

CLI requirements:
- human-readable by default
- machine-readable JSON modes later
- stream notebook cell output in real time
- detached mode support
- clear run ids and artefact locations

13. Detached mode architecture

MVP approach:
- launch child process
- write PID to `.orchetto/pids/<run_id>.pid`
- logs/events written to run directory
- CLI follows logs by reading files/events

No daemon required initially.

14. Persistence strategy

For MVP:
- structured JSON/JSONL in `.orchetto/`
- optional SQLite later if indexes become painful

Recommendation:
- use JSON for per-run records
- use JSONL for event streams
- use simple index files initially
- define repository interfaces so SQLite can replace indexes later

15. Error handling model

Failure categories:
- graph definition error
- input resolution error
- execution error
- validation failure
- materialization error
- render error

Each step terminal state:
- success
- failed
- cached
- skipped
- blocked

A Run terminal state:
- success
- failed
- partial
- cancelled

Notebook failures should preserve:
- failing cell index
- traceback
- executed partial notebook if possible
- streamed logs

16. Security assumptions

Initial assumption:
- local trusted execution environment

Do not promise:
- sandboxing
- untrusted notebook execution isolation
- secrets management platform

17. MVP scope

Must-have:
- code-defined pipeline
- notebook/python/bash/sql steps
- explicit inputs/outputs
- `.orchetto/` state
- run id/context
- versioned artefacts
- step graph and asset graph generation
- foreground + detached run
- live logs/cell output
- basic validation API
- external assets

Can wait:
- HTML/PDF rendering if it delays core execution too much
- retention policies
- advanced schema integrations
- rich TUI/web UI
- remote stores
