II. Minimal API sketch

The goal of the API:
- explicit
- small
- easy to parse mentally
- easy for an agent to implement incrementally

1. Top-level user experience

Example:

```python
from orchetto import (
    Pipeline,
    notebook,
    python_step,
    sql,
    bash,
    external,
    asset,
    param,
)
from orchetto.validate import not_null, row_count, file_exists

raw = external(
    "raw.customers",
    uri="data/raw/customers.parquet",
    kind="file",
    validators=[file_exists()],
)

cleaned = asset("customers.cleaned", format="parquet")
features = asset("features.customer_features", format="parquet")
report_nb = asset("reports.customer_report.ipynb", format="ipynb")
report_pdf = asset("reports.customer_report.pdf", format="pdf")

clean = notebook(
    "clean_customers",
    source="notebooks/clean_customers.py",
    inputs={"customers": raw},
    outputs={"cleaned": cleaned},
    params={"sample": param.bool(default=False)},
    validators={
        "cleaned": [
            row_count(min=1),
            not_null("customer_id"),
        ]
    },
)

build_features = notebook(
    "build_features",
    source="notebooks/build_features.py",
    inputs={"customers": cleaned},
    outputs={"features": features},
)

render_report = notebook(
    "render_report",
    source="notebooks/render_report.py",
    inputs={"features": features},
    outputs={
        "report_nb": report_nb,
        "report_pdf": report_pdf,
    },
)

pipe = Pipeline(
    name="customer_pipeline",
    steps=[clean, build_features, render_report],
)
```

2. API design goals

- explicit names everywhere
- no required decorators for notebook steps
- asset declarations separate from step declarations where useful
- inputs/outputs are mappings of local port name to asset definition
- params are explicit and typed later
- validators attached to output ports or assets

3. Core public API

3.1 `Pipeline`

```python
class Pipeline:
    def __init__(
        self,
        name: str,
        steps: list["StepDef"],
        settings: dict | None = None,
    ) -> None: ...

    def graph(self) -> "PipelineGraph": ...
    def validate(self) -> None: ...
```

Notes:
- Pipeline construction should be side-effect free.
- `validate()` should raise clear graph/config errors.

3.2 `asset()`

```python
def asset(
    name: str,
    *,
    format: str | None = None,
    kind: str = "data",
    path_template: str | None = None,
    metadata: dict | None = None,
) -> "AssetDef": ...
```

Semantics:
- defines a logical asset
- optional `path_template` may control materialization path
- not required for MVP if storage layout is centralized

Examples:
```python
asset("customers.cleaned", format="parquet")
asset("reports.monthly.pdf", kind="report", format="pdf")
```

3.3 `external()`

```python
def external(
    name: str,
    *,
    uri: str,
    kind: str = "external",
    format: str | None = None,
    metadata: dict | None = None,
    validators: list["Validator"] | None = None,
) -> "ExternalAssetDef": ...
```

Examples:
```python
external("raw.customers", uri="data/raw/customers.parquet", format="parquet")
external("warehouse.sales", uri="duckdb://main.sales", kind="table")
```

3.4 Step constructors

Notebook:

```python
def notebook(
    name: str,
    *,
    source: str,
    inputs: dict[str, "AssetLike"] | None = None,
    outputs: dict[str, "AssetDef"] | None = None,
    params: dict[str, "ParamDef | object"] | None = None,
    validators: dict[str, list["Validator"]] | None = None,
    renders: list[str] | None = None,
    tags: list[str] | None = None,
) -> "StepDef": ...
```

Python:

```python
def python_step(
    name: str,
    *,
    source: str | None = None,
    callable: str | None = None,
    inputs: dict[str, "AssetLike"] | None = None,
    outputs: dict[str, "AssetDef"] | None = None,
    params: dict[str, "ParamDef | object"] | None = None,
    validators: dict[str, list["Validator"]] | None = None,
    tags: list[str] | None = None,
) -> "StepDef": ...
```

SQL:

```python
def sql(
    name: str,
    *,
    source: str,
    connection: str,
    inputs: dict[str, "AssetLike"] | None = None,
    outputs: dict[str, "AssetDef"] | None = None,
    params: dict[str, "ParamDef | object"] | None = None,
    validators: dict[str, list["Validator"]] | None = None,
    tags: list[str] | None = None,
) -> "StepDef": ...
```

Bash:

```python
def bash(
    name: str,
    *,
    command: str | None = None,
    source: str | None = None,
    inputs: dict[str, "AssetLike"] | None = None,
    outputs: dict[str, "AssetDef"] | None = None,
    params: dict[str, "ParamDef | object"] | None = None,
    validators: dict[str, list["Validator"]] | None = None,
    tags: list[str] | None = None,
) -> "StepDef": ...
```

Rules:
- exactly one of `command` or `source` for bash
- exactly one of `source` or `callable` for python step
- notebook `source` is required

3.5 Params

Minimal typed param helpers:

```python
class ParamDef: ...

class param:
    @staticmethod
    def string(default: str | None = None) -> ParamDef: ...
    @staticmethod
    def int(default: int | None = None) -> ParamDef: ...
    @staticmethod
    def bool(default: bool | None = None) -> ParamDef: ...
    @staticmethod
    def float(default: float | None = None) -> ParamDef: ...
```

Notes:
- If a plain object is supplied in `params`, treat as fixed default.
- CLI can override params later.

4. Runtime API inside executing code

This is critical for notebooks and scripts.

Provide a small runtime module, e.g. `orchetto.runtime_api`.

4.1 Context access

```python
from orchetto.runtime_api import ctx
```

Available fields:

```python
ctx.run_id
ctx.pipeline_name
ctx.step_name
ctx.params
ctx.workspace_root
ctx.orchetto_dir
ctx.mode
ctx.git_commit
```

4.2 Input/output helpers

```python
from orchetto.runtime_api import load, save, input_path, output_path
```

Functions:

```python
def load(name: str): ...
def save(name: str, value, *, format: str | None = None, metadata: dict | None = None) -> None: ...
def input_path(name: str) -> str: ...
def output_path(name: str) -> str: ...
```

Guidance:
- `load()` should deserialize known formats where practical.
- `input_path()` / `output_path()` are escape hatches for custom logic.
- `save()` should register the asset version.

Notebook example:

```python
from orchetto.runtime_api import ctx, load, save

df = load("customers")
df = df.drop_duplicates(subset=["customer_id"])

print(f"run_id={ctx.run_id}, rows={len(df)}")

save("cleaned", df, format="parquet")
```

Bash example could receive env vars instead:
- `ORCHETTO_RUN_ID`
- `ORCHETTO_INPUT_<NAME>`
- `ORCHETTO_OUTPUT_<NAME>`

5. Validation API

Keep validation tiny initially.

5.1 Validator protocol

```python
class Validator:
    name: str

    def validate(self, target) -> "ValidationResult": ...
```

5.2 Validation result

```python
class ValidationResult:
    status: str  # "pass" | "warn" | "fail"
    summary: str
    details: dict
```

5.3 Built-ins

```python
def file_exists() -> Validator: ...
def row_count(*, min: int | None = None, max: int | None = None) -> Validator: ...
def not_null(column: str) -> Validator: ...
def unique(column: str) -> Validator: ...
def custom(fn, *, name: str | None = None) -> Validator: ...
```

6. CLI sketch

6.1 Primary commands

```bash
orchetto run <target>
orchetto run <target> --exclusively
orchetto run <target> --changed-only
orchetto run <target> --force
orchetto run <target> --detach
orchetto run <target> --param sample=true
```

```bash
orchetto runs
orchetto status <run_id>
orchetto logs <run_id>
orchetto logs <run_id> -f
```

```bash
orchetto inspect run <run_id>
orchetto inspect asset <asset_name>
orchetto diff run <run_a> <run_b>
```

```bash
orchetto graph --steps
orchetto graph --assets
```

6.2 Expected semantics

`orchetto run render_report`
- resolve selected step target
- include dependencies in normal build mode
- create `run_id`
- stream logs
- store outputs/version records

`orchetto run render_report --exclusively`
- run only `render_report`
- do not rebuild dependencies
- fail if required inputs unavailable

`orchetto run render_report --detach`
- spawn background process
- print `run_id`
- logs available via `orchetto logs <run_id> -f`

7. Internal domain model sketch

The coding agent can use dataclasses/pydantic-like models.

```python
@dataclass(frozen=True)
class AssetDef:
    name: str
    kind: str = "data"
    format: str | None = None
    path_template: str | None = None
    metadata: dict[str, object] = field(default_factory=dict)


@dataclass(frozen=True)
class ExternalAssetDef:
    name: str
    uri: str
    kind: str = "external"
    format: str | None = None
    metadata: dict[str, object] = field(default_factory=dict)
    validators: tuple["Validator", ...] = ()


@dataclass(frozen=True)
class StepDef:
    name: str
    kind: str
    source: str | None
    callable: str | None
    command: str | None
    connection: str | None
    inputs: dict[str, str]           # local port -> asset name
    outputs: dict[str, str]          # local port -> asset name
    params: dict[str, object]
    validators: dict[str, tuple["Validator", ...]]
    renders: tuple[str, ...]
    tags: tuple[str, ...]
```


```python
@dataclass
class RunRecord:
    run_id: str
    pipeline_name: str
    status: str
    mode: str
    targets: list[str]
    created_at: str
    started_at: str | None
    finished_at: str | None
    git_commit: str | None
    params: dict[str, object]
```


```python
@dataclass
class ArtifactRecord:
    asset_name: str
    run_id: str
    producer_step: str
    path: str
    format: str | None
    hash: str | None
    size_bytes: int | None
    created_at: str
    metadata: dict[str, object]
```

8. Suggested implementation order for the coding agent

This is important if you want agent-friendly execution.

Phase 1: domain + graph
- implement core models
- implement Python API constructors
- implement graph builder/validator
- implement topological ordering
- implement basic CLI `graph` and `validate`

Phase 2: local run state
- implement `.orchetto/` layout creation
- implement `RunRecord` persistence
- implement event/log writing
- implement run id generation

Phase 3: artifact registry
- implement asset version records
- implement path resolution for versioned artifacts
- implement simple hashing
- implement `inspect asset`

Phase 4: bash/python execution
- implement subprocess-based python and bash executors
- implement runtime env/context injection
- implement `load/save/input_path/output_path`

Phase 5: notebook execution
- implement notebook executor
- execute in fresh kernel/process
- stream cell output
- save executed notebook

Phase 6: validation
- implement validator protocol
- implement basic validators
- persist validation results

Phase 7: detached mode
- background process spawning
- pid file
- follow logs

Phase 8: SQL + rendering
- add SQL executor
- add notebook html/pdf render outputs

9. Human/agent-friendly constraints and conventions

To make this easy to implement reliably:

1. Prefer pure data models
- Use dataclasses or pydantic-style models.
- Avoid hidden mutable state.

2. Keep step constructors thin
- Normalize into a common `StepDef`.

3. Keep file formats simple
- JSON for records
- JSONL for events/log events
- plain text logs

4. Separate logical names from paths
- Asset names should not depend on filesystem layout.

5. Make all side effects runtime-only
- Importing a pipeline definition should not execute anything.

6. Avoid magic discovery initially
- Let the user point CLI to a pipeline module explicitly if needed.

10. Example end-to-end user file

`pipeline_def.py`:

```python
from orchetto import Pipeline, notebook, external, asset
from orchetto.validate import file_exists, row_count, not_null

raw = external(
    "raw.customers",
    uri="data/raw/customers.parquet",
    format="parquet",
    validators=[file_exists()],
)

cleaned = asset("customers.cleaned", format="parquet")
features = asset("features.customer_features", format="parquet")
report_ipynb = asset("reports.customer_report.ipynb", format="ipynb")
report_pdf = asset("reports.customer_report.pdf", format="pdf")

clean = notebook(
    "clean_customers",
    source="notebooks/clean_customers.py",
    inputs={"customers": raw},
    outputs={"cleaned": cleaned},
    validators={
        "cleaned": [
            row_count(min=1),
            not_null("customer_id"),
        ]
    },
)

build = notebook(
    "build_features",
    source="notebooks/build_features.py",
    inputs={"customers": cleaned},
    outputs={"features": features},
)

report = notebook(
    "render_report",
    source="notebooks/render_report.py",
    inputs={"features": features},
    outputs={
        "report_ipynb": report_ipynb,
        "report_pdf": report_pdf,
    },
    renders=["ipynb", "pdf"],
)

pipeline = Pipeline(
    name="customer_pipeline",
    steps=[clean, build, report],
)
```

Notebook body:

```python
from orchetto.runtime_api import ctx, load, save

df = load("customers")
df = df.drop_duplicates(subset=["customer_id"])

print(f"step={ctx.step_name} run_id={ctx.run_id} rows={len(df)}")

save("cleaned", df, format="parquet")
```

11. Recommended first release boundaries

If you want the smallest coherent v0.1:

Include:
- Python-defined graph
- external assets
- notebook + bash + python steps
- `.orchetto/` directory
- versioned artifacts
- run id/context
- graph validation
- live logs
- detached mode
- basic validation

Delay:
- SQL if it complicates connection management
- PDF rendering if notebook execution is not stable yet
- rich diffing beyond metadata and hashes
- web UI

12. Final design recommendation

If there is one architectural heuristic to keep everything coherent, it is this:

Model the system around:
- immutable pipeline definitions
- run-scoped execution records
- versioned asset materializations

And expose a very small runtime API:
- `ctx`
- `load()`
- `save()`
- `input_path()`
- `output_path()`

That gives you a clean boundary between:
- authoring
- planning
- execution
- storage
- inspection