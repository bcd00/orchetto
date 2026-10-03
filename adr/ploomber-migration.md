# Plan – Auto migration from Ploomber projects

Status: implemented (Phases 0–5 complete)

Goal:
Provide an automated migration path for turning Ploomber projects
(`pipeline.yaml`-based DAGs) into orchetto pipelines, producing:

- a runnable orchetto pipeline definition file
- imported/copied task sources
- a migration report documenting every transformation and every
  placeholder requiring manual attention

Likely entry point:

```text
src/orchetto/migration/
  __init__.py
  ploomber/
    __init__.py
    parse.py       # pipeline.yaml / env.yaml / spec variants -> parse tree
    model.py       # normalized Ploomber DAG (tasks, upstream, products)
    map.py         # Ploomber DAG -> PipelineDef
    emit.py        # PipelineDef -> pipeline.py + copy sources + report
```

CLI:

```text
orchetto migrate ploomber <project_root> --output <dir> --dry-run
```

---

## I. Background / current state

- Orchetto has **no migration tooling today** (`grep ploomber|migrat` finds
  nothing in source, tests, or ADRs).
- The target model is stable and well suited to incoming mapping:
  - `PipelineDef(name, steps, external_assets, settings)`
  - `StepDef(name, kind ∈ {notebook, python, sql, bash}, source, callable,
    command, connection, inputs, outputs, params, validators, tags)`
  - `ExternalAssetDef(name, uri, ...)` for sources orchetto does not build
  - loaders only accept a `.py` module exporting `pipeline`/`pipe`
- Constraints to respect (from ADR rules):
  - no domain/IO mixing: keep parsing (IO) separate from pure mapping
  - pure functions for graph-related logic; dataclasses for normalized
    intermediate model
  - explicit, versionable persisted formats if anything is written to disk
  - add tests with every phase; never leave the package unrunnable

## II. What must be mapped Ploomber → orchetto

### Pipeline-level

| Ploomber                                 | Orchetto                                        |
|------------------------------------------|-------------------------------------------------|
| `pipeline.yaml` DAG                      | `PipelineDef` + generated `pipeline.py`         |
| `pipeline.*.yaml` variants               | one orchetto pipeline per variant (report if many) |
| `env.yaml` / spec `env` params           | typed `orchetto.param.*` defaults fanned out to each consuming step's `params`; CLI `--param` at run (see §V.3) |
| `meta=`, `config=`, `serializer`/`parser` | mostly report-only (no direct equivalent)       |
| profile / `client.yaml` connections      | `connection` string on SQL steps (see §V.4)     |

### Task types

| Ploomber task                            | Orchetto mapping                                |
|------------------------------------------|-------------------------------------------------|
| `NotebookRunner` (`.ipynb`, py:percent, md, Rmd, qmd) | `notebook(source=<same file>)`     |
| `NotebookRunner(returns_generator=True)` | `notebook` – flag ignored, report               |
| `PythonCallable` (module:func)           | `python_step(callable="module:func")`           |
| `.py` script task                        | `python_step(source=...)`                       |
| `ShellScript` (`.sh`) or inline shell    | `bash(source=...)` / `bash(command=...)`        |
| `SQLScript`                              | `sql(source=..., connection=...)`               |
| `SQLDump`                                | `sql` with file output note (dump semantics)    |
| `SQLUpload`                              | `sql` targeting a table product (report)        |
| `Sample` / `Download` / `Upload`         | `bash` wrappers, or `external()` + note         |
| `Email` / hook tasks                     | no equivalent – report as unsupported           |

### Products & dependencies

| Ploomber                                 | Orchetto mapping                                |
|------------------------------------------|-------------------------------------------------|
| single file product (`out.csv`)          | `outputs={"out": "<dotted asset>"}`             |
| sub-product dict `{data:…, nb:…}`         | multiple ports on one step: `{data:…, nb:…}` (one extra asset per key) |
| directory products                       | mapped asset with `path_template`; report expectations |
| `.product` metadata dirs                 | dropped – orchetto fingerprints natively        |
| SQLite/Postgres relations (`ClientTask`/relations) | no direct equivalent in v0.1 – keep as SQL assets named tables, report; or advise `duckdb://` path |
| `upstream: [a, b]`                       | `inputs={"a": "<asset produced by a>", …}` where the port name is the upstream task name (pinned, see §V.2) |
| wildcard/regex upstream                  | resolved at parse time only if literal; otherwise report |
| task without upstream                    | no inputs; becomes graph root                   |
| root external sources                    | `external_assets=[external(...)]`               |

## III. Phases

### Phase 0 – Snapshot & fixtures (scaffolding)

Goal: a migration subpackage skeleton with fixture Ploomber projects and
tests, before writing parsers.

Tasks:
1. Create `src/orchetto/migration/ploomber/` with empty module docs.
2. Add `tests/fixtures/ploomber/<scenario>/` covering:
   - basic: `.py` scripts + file products + linear upstream
   - notebook: `NotebookRunner` `.ipynb` and `py:percent`
   - sql: `SQLScript` + client/config
   - shell: `ShellScript`
   - callable: `PythonCallable`
   - sub-products + directory products
   - params via `env.yaml`
   - unsupported: wildcards, Email tasks, relation products
3. Decide the YAML dependency story: add optional extra `migrate` (or reuse
   `data`) with `PyYAML`; import lazily inside `migration/` so the core
   package stays dependency-light. **Do not add a hard dependency**.
4. Wire a stub CLI command returning "not implemented" so the surface exists.

Acceptance:
- `uv run pytest` still green; new fixtures exist; `orchetto migrate ploomber --help` works.

### Phase 1 – Parse Ploomber project (explicit IO layer)

Goal: turn a Ploomber project directory into a normalized, plain-data
intermediate model. No orchetto domain types here yet.

Tasks:
1. `parse.py`:
   - locate spec file(s): `pipeline.yaml`, `pipeline.*.yaml` (variants,
     smallest/WQ-first ordering), `ploomber.yaml` aliases
   - parse YAML (safe_load) → dict
   - merge `env.yaml` / `env.*.yaml` params (precedence per Ploomber,
     documented in the module docstring)
   - inline `${...}` jinja: **do not evaluate arbitrary Jinja**; support
     plain env-param substitution; anything else → migration report warning
2. `model.py` – normalized `PloomberSpec` dataclasses:
   - `PloomberTask(name, type, source, product(s), upstream, params, hooks…)`
   - `PloomberDAG(tasks, env_params, meta, variants)`
   - frozen dataclasses, all values plain built-ins (mirrors `model/defs.py`
     house rules)
3. Error hierarchy: `MigrationError` in `errors.py` (subclass of
   `PipelineError`), with `MigrationParseError`.

Acceptance:
- Unit tests parse every fixture and assert the normalized tree; unknown
  task types surface as warnings, not crashes.

### Phase 2 – Pure mapping (parse tree → `PipelineDef`)

Goal: pure functions, no IO, following "graph logic only by asset names".

Tasks:
1. `map.py`:
   - task name → step name (slugged; report renames)
   - product → asset naming: derive dotted asset names from product paths
     (e.g. `out/data.cleaned.parquet` → `data.cleaned`); guarantee global
     uniqueness; collisions get numeric suffixes + report entries
   - upstream → `inputs={port: asset}` where port defaults to the upstream
     step name; same-name port collisions get suffixed ports
   - task type mapping per the tables in §II; unknowable constructs land
     in the report instead of guesses
   - params: spec params → step `params`; param types inferred from
     defaults (`int`/`float`/`bool`/`string`) into `orchetto.param.*`
2. Guardrails:
   - fail loudly on ambiguity that cannot be represented or safely defaulted
   - keep all edits additive – never silently drop upstream edges
3. Report model: `MigrationReport` (steps, assets, contacts equivalents)
   with entries: `mapped`, `renamed`, `warned`, `manual_action`.

Acceptance:
- Mapping is fully unit-testable with in-memory `PloomberDAG` fixtures (no
  filesystem), per house rule that mapping stays pure.

### Phase 3 – Emit artifacts (IO layer #2)

Goal: materialize a runnable migrated project.

Tasks:
1. `emit.py`:
   - write `pipeline.py` (generated from `PipelineDef` via `api.py`
     constructors) with a `MIGRATION REPORT` header comment
   - copy task sources into an `orchetto_pipeline/` directory (or in place
     with `--in-place`, defaulting to copy); rewrite `source:` references
     consistently
   - never overwrite existing files unless `--force`
2. Post-conditions validated immediately:
   - generated project loads via `load_pipeline_from_module`
   - `validate_pipeline_def` + graph builder + topo sort pass
   - `orchetto graph --steps` renders (ties the migration into existing
     correctness tooling – the pipeline is "proved" at migration time)
3. Report model: `MigrationReport` with entries: `mapped`, `renamed`,
   `warned`, `manual_action`.
   Report rendering: human-readable text (console renderer style) +
   optional `migration-report.json` (explicit versioned schema, per ADR).

Acceptance:
- For each fixture project, migration produces a pipeline that loads,
  validates, and (where fixtures permit) runs end-to-end against
  `.orchetto/` state in a tmpdir.

### Phase 4 – CLI integration

Tasks:
1. `orchetto migrate ploomber <path>`:
   - `--output dir` (default `<path>.orchetto-migrated/`)
   - `--dry-run` → prints report only, writes nothing
   - `--in-place`, `--force`, `--name` (pipeline name override)
   - exit non-zero if any `manual_action` and no `--hash-naming` override …
     keep simple: non-zero exit only on parse failure; always print report
2. Wire into existing typer app with the same console-renderer styling used
   by `doctor`/`inspect`.

Acceptance:
- CLI tests cover dry-run, real run overwrite protection, load-after-migrate.

### Phase 5 – Hardening & docs

Status: complete.

Tasks:
1. Real-world-shaped fixtures: multi-variant pipelines, paramized env,
   mixed task types, relation products. → `tests/fixtures/ploomber/`:
   `kitchen/` (multi-variant, env-paramized products, sub-products,
   directory product, notebook, SQL, Email), `relations/` (relation
   products + task-level client), `tasklist/` (`tasks:` list form).
2. Document: `docs/ploomber-migration.md` (supported/unsupported matrix,
   usage, workflow); CLI `--help` examples.
3. README migration section under "Features" + project layout entry.
4. Coverage gate: `make check` green; migration package ≥ 89% coverage.

## IV. Non-goals (v1 of the migration tool)

- No execution of Ploomber code at migration time (only parse & copy).
- No full Jinja evaluation inside specs – static params only.
- No automatic translation of `PythonCallable` bodies to ambient-script
  form (callable reference is preserved verbatim).
- No database product re-materialization (relation products map to report
  notes; users keep their DB, orchetto treats SQL as `kind="sql"` steps).
- No dynamic DAG behavior – respects orchetto's no-dynamic-DAG rule.

## V. Open decisions (to resolve before Phase 1)

### V.1 YAML dependency

**Problem.** orchetto's core deps are deliberately minimal (`typer`,
`filelock`); the plan rule "do not introduce a database before JSON/JSONL
starts to hurt" reflects the general philosophy. Every orchetto user would
pay for a YAML parser they only need once, at migration time.

**Options.**
1. Optional extra `migrate = ["pyyaml"]`, imported lazily inside
   `migration/` only. Mirrors the existing DuckDB pattern (optional dep +
   friendly "install orchetto[...]" error). The mapping pure functions work
   on plain dicts either way, so the testable logic has no YAML coupling.
2. Rely on PyYAML arriving transitively via the notebook extra (jupytext
   pulls it) – rejected: optional-of-optional, never guaranteed.
3. Hand-rolled mini-parser – rejected: Ploomber specs use anchors, merges,
   nested dicts and jinja fragments; a toy parser becomes the first place
   the migration silently breaks.

**Recommendation: option 1.** Note that "safe_load only, never `yaml.load`"
must be a hard rule in `parse.py` regardless, and the `${...}` jinja
fragments in specs mean PyYAML alone is not full fidelity – literal env-param
substitution only, everything else → report warning.

### V.2 Asset naming policy

**Problem.** Ploomber wires tasks by *task name* (`upstream: [clean]`);
orchetto wires steps by *asset name*. Every Ploomber product needs a derived
dotted asset name that appears in the generated `pipeline.py`, in
`inspect asset` / `diff run` output, and as the artefact directory under
`.orchetto/artefacts/`. Duplicate output asset names are a hard
`GraphError` (`model/defs.py` `_check_unique`), so the naming scheme must
guarantee uniqueness deterministically.

Split into two sub-decisions:

*Port names* (keys of `inputs`/`outputs`): simply reuse the upstream task
name, so `inputs={"clean": ...}` reads like the Ploomber source. Not an
open point – pin this.

*Asset names* (values): the actual decision.

**Options.**
1. Derive from product filenames: `out/data/cleaned.csv` →
   `data.cleaned`. Self-documenting in inspect/diff output; safe characters
   (`.` passes through `storage.paths` sanitisation). Con: collision-prone
   (real Ploomber projects reuse product filenames across directories) –
   needs deterministic uniquification (`data.cleaned.2`) plus report
   entries for every rename.
2. `<step-name>.<port>`: e.g. `clean.out`. Unique by construction (step
   names are validated unique), robust to users renaming output files. Con:
   noisy, less meaningful names.

**Recommendation: option 1** with two safeguards: (a) slugging must be
deterministic (extension stripped, separators dotted, runs collapsed) so
re-running migration on the same project is idempotent; (b) every
rename/collision is recorded in the migration report. If fixture studies
show collisions dominate, switching to option 2 is contained to `map.py`.

### V.3 Params handling (newly surfaced)

Not originally listed but forced by cache correctness: `runtime/cache.py`
includes only params *declared in `step.params`* in the per-step fingerprint
hash, and `PipelineDef.settings` is read by nothing at runtime. Therefore
`env.yaml` defaults **must** be fanned out into each consuming step's
`params` as typed `orchetto.param.*` declarations (type inferred from the
default's Python type). Dumping them into `settings` would leave `--param`
overrides unable to invalidate step caches and would silently serve stale
artefacts.

### V.4 SQL connection strings (newly surfaced)

Orchetto's SQL executor supports exactly `duckdb:`, `sqlite:`, and
`client:<path>` (module exposing `get_connection()`). Ploomber declares
clients per product (`SQLiteClient`, `SQLRelation`, arbitrary URIs). Honest
mapping:

- Ploomber `SQLiteClient` / local DuckDB → direct `sqlite:`/`duckdb:`
  connection strings (runnable as-is).
- Anything else → `client:` + a generated stub client module wrapping the
  project's existing client setup into `get_connection()`, plus a
  `manual_action` report entry. Migrated SQL steps stay loadable and
  validateable even where they are not yet runnable.

### V.5 Variant handling

**Problem.** Ploomber profiles ship as sibling specs (`pipeline.prod.yaml`,
`pipeline.ew.yaml`) paired with `env.{profile}.yaml` overrides. orchetto's
`PipelineDef` has no profile concept.

**Options.**
1. One orchetto pipeline per variant: `pipeline.{profile}.py` with env
   defaults baked in, provenance recorded as
   `settings={"migrated_from": "pipeline.prod.yaml"}` (settings is
   free-form so this is free). Fairest fidelity: each file is independently
   valid. `--only <profile>` limits which are emitted.
2. One pipeline whose steps take the union of variant params, passed as
   `--param` at run time – rejected: variants can change graph structure
   (add/remove tasks via jinja), so a union graph matches no real profile.
3. Migrate only the default variant, list the rest as `manual_action`
   report entries; useful `--dry-run` experience.

**Recommendation: option 1**, `--only` optional, always counting variants in
the report.
