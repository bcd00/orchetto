# Migrating Ploomber projects to orchetto

`orchetto migrate ploomber` converts a Ploomber project (a `pipeline.yaml`
DAG) into a runnable orchetto pipeline. The migration is **static**:

- it parses your spec and env files,
- maps every task it can represent losslessly,
- skips what it cannot represent — with an explicit, actionable report
  entry — and never guesses.

Requires the optional `migrate` dependency group:

```bash
pip install "orchetto[migrate]"    # provides PyYAML
```

## Usage

```bash
# preview the migration report without writing anything
orchetto migrate ploomber path/to/project --dry-run

# migrate (writes to a sibling '<name>-orchetto' directory)
orchetto migrate ploomber path/to/project

# explicit output, single variant, custom pipeline name
orchetto migrate ploomber path/to/project --output out-dir --only prod --name my-pipeline

# re-run after fixing your spec
orchetto migrate ploomber path/to/project --output out-dir --force
```

The migration then verifies its own output: the generated `pipeline.py`
must load, pass `orchetto.model.defs.validate_pipeline_def`, and build
graphs. A migration only "succeeds" if the result is immediately runnable
with orchetto's existing tooling.

## What is produced

```text
<output-dir>/
  pipeline.py              # orchetto pipeline (pipeline_<variant>.py per variant)
  migration-report.json    # versioned report (orchetto.migration-report/v1)
  <task sources...>        # copied preserving their relative paths
  client_<step>.py         # stub clients for 'client:' SQL steps (if any)
```

Run the migrated pipeline:

```bash
orchetto --module out-dir/pipeline.py run
```

## Supported mapping

### Pipeline level

| Ploomber | Orchetto |
|---|---|
| `pipeline.yaml` DAG | `PipelineDef` + generated `pipeline.py` |
| `pipeline.<profile>.yaml` variants | one orchetto pipeline per variant (`--only` limits) |
| `env.yaml` / `env.<profile>.yaml` / inline `env:` | typed `orchetto.param.*` defaults on consuming steps |
| spec `clients:` / task `client:` | `connection` string on SQL steps (see below) |
| `meta:`, `config:`, hooks, serializers | report-only (no direct equivalent) |

### Task types

| Ploomber task | Orchetto mapping |
|---|---|
| `NotebookRunner` (`.ipynb`, py:percent, md, Rmd, qmd) | `notebook(source=...)` |
| `PythonCallable` (`module:func`) | `python_step(callable=...)` |
| `.py` script task | `python_step(source=...)` |
| `ShellScript` (`.sh`) | `bash(source=...)` |
| `SQLScript` | `sql(source=..., connection=...)` |
| `SQLDump` / `SQLUpload` / `SQLRelation` | `sql`, product caveats below |
| classes without a declaration | inferred from the source extension |
| `Email` / `Mail` / notify hooks | **skipped** – manual action |

### Products and dependencies

| Ploomber | Orchetto |
|---|---|
| single file product | one output port `out`, asset named from the filename (`out/data/cleaned.csv` → `cleaned`) |
| sub-product dict `{nb: …, data: …}` | one asset per key; upstream may select via `upstream: [{task: key}]` |
| directory product (`out/dist/`) | asset named from the directory slug |
| `.product` metadata dirs | dropped – orchetto fingerprints natively |
| `upstream: [a, b]` | `inputs={"a": <asset of a>, …}` – the port name is the upstream task name |
| relation products (`[schema, table]`) | **output dropped** – manual action; the step remains |
| wildcard/`jinja` upstream | **step skipped** – manual action |

### SQL connections

| Ploomber client declaration | orchetto `connection` |
|---|---|
| anything mentioning `sqlite` | `sqlite:` |
| anything mentioning `duck` (duckdb) | `duckdb:` |
| anything else | `client:` + generated stub module with a `get_connection()` placeholder (manual action) |

The task's own `client:` declaration is checked first, then the spec's
`clients:` mapping.

## What is reported, never guessed

Every transformation lands in the migration report with a severity:

- `+` **info** — normal mapping (spec mapped, files emitted)
- `!` **warn** — safe but noteworthy (asset-name collisions get `.2`/`.3`
  suffixes; ambiguous upstream selection; parse notes such as unknown task
  keys or unresolvable `${ref}` patterns)
- `x` **manual** — requires your attention (skipped tasks, dropped
  relation products, client stubs to implement)

Important consequence: a task whose upstream was skipped is itself skipped
(*transitively*), so you never end up with a pipeline whose edges silently
differ from the original DAG.

## Parameters

Ploomber `env` params referenced with `${param}` are resolved at migration
time:

- a reference that is a full value (`threshold: ${threshold}`) preserves
  the value's type and becomes a typed `orchetto.param.*` default;
- partial references inside strings (`out/${dataset}.csv`) are substituted
  literally;
- params declared per-task become that step's `params`, so orchetto's
  per-step cache fingerprints respond to `--param key=value` overrides
  exactly where they should.

Unresolvable references stay literal and are reported as warnings.

## Known limitations

- Arbitrary Jinja in specs (conditionals, task generation, loops) is not
  evaluated — static env-param substitution only. Specs relying on
  generated tasks should be flattened first or migrated manually.
- Database relation products are dropped: orchetto v0.1 models file
  assets; the SQL step remains and its table persists in the database.
- `Email`/notify/hook tasks have no equivalent.
- Task sources are copied; imports relative to the original project root
  may need a `PYTHONPATH` tweak if your project relied on it.

## Where is this implemented?

See [`adr/ploomber-migration.md`](../adr/ploomber-migration.md) for the
architecture, phase plan, and decision records behind the migration.
