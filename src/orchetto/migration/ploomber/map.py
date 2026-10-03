"""Pure mapping layer – Ploomber DAG → orchetto ``PipelineDef``.

No filesystem access in this module: everything operates on the normalized
:class:`~orchetto.migration.ploomber.model.PloomberDAG` produced by the
parse layer and returns frozen orchetto domain models plus a
:class:`~orchetto.migration.ploomber.model.MigrationReport`.

Decisions implemented (per ``adr/ploomber-migration.md`` §V):

* Port names are the upstream *task names* (§V.2, pinned).
* Asset names derive from product filenames (§V.2) with deterministic
  uniquification (``name.2``, ``name.3`` …) recorded in the report.
* Env/task params are converted to typed ``orchetto.param`` declarations
  (§V.3) so per-step cache fingerprints respond to ``--param`` overrides.
* SQL connections map to ``sqlite:`` / ``duckdb:`` when inferable from the
  client declaration, otherwise ``client:`` with a manual-action entry
  (§V.4).
* Unknown task classes and unresolvable upstream references cause the task
  (and transitively its dependents) to be *skipped* with a
  ``manual_action`` report entry – never silently altered.
"""

from __future__ import annotations

import dataclasses
import re
from typing import Any

from orchetto.api import ParamDef, bash, notebook, python_step, sql
from orchetto.migration.ploomber.model import (
    SEV_INFO,
    SEV_MANUAL,
    SEV_WARN,
    MigrationReport,
    PloomberDAG,
    PloomberTask,
)
from orchetto.model.defs import PipelineDef, StepDef

__all__ = ["map_dag", "map_project", "slugify_asset_name", "slugify_step_name"]

# Notebook source extensions (kept in sync with model/defs.py).
_NOTEBOOK_EXTENSIONS = frozenset({".ipynb", ".md", ".Rmd", ".R", ".jl", ".qmd"})

# Declared Ploomber task classes grouped by target orchetto step kind.
_NOTEBOOK_CLASSES = frozenset({"NotebookRunner"})
_PYTHON_CLASSES = frozenset({"PythonCallable", "PythonScript", "ScriptRunner"})
_BASH_CLASSES = frozenset({"ShellScript", "BashScript"})
_SQL_CLASSES = frozenset({"SQLScript", "SQLDump", "SQLUpload", "SQLRelation"})

# Classes with no orchetto equivalent – skipped with a manual entry.
_UNSUPPORTED_CLASSES = frozenset({"Email", "Mail", "Notify", "Slack", "Webhook"})

# Client declaration substrings → connection string prefix (§V.4).  "duck"
# covers duckdb, DuckDBClient, and duck_client.py-style names; checked
# before sqlite so "duckdb.sqlite" hybrids resolve to duckdb.
_CLIENT_PREFIXES = (("duck", "duckdb:"), ("sqlite", "sqlite:"))
_FALLBACK_CONNECTION = "client:"

# Wildcards that make an upstream reference statically unresolvable.
_WILDCARD_PATTERN = re.compile(r"[*?]|\{.+\}")


def slugify_step_name(name: str) -> str:
    """Convert a Ploomber variant name to a safe orchetto pipeline name."""
    slug = re.sub(r"\s+", "-", name.strip()) or "pipeline"
    return slug


def slugify_asset_name(product_path: str, task_name: str, port: str) -> str:
    """Derive a dotted asset name from a product path (§V.2, option 1).

    Deterministic: the filename stem is used, whitespace and repeated
    separators collapsed, dashes converted to dots.  Directory products
    (trailing slash) use the last directory component.  When nothing
    usable remains, a ``task-port`` fallback is used.
    """
    cleaned = product_path.rstrip("/")
    if cleaned:
        stem = cleaned.rsplit("/", 1)[-1].rsplit(".", 1)[0]
    else:
        stem = ""
    slug = re.sub(r"[\s_-]+", "-", stem).replace("-", ".")
    slug = re.sub(r"\.{2,}", ".", slug).strip(".")
    slug = slug or f"{task_name}-{port}".replace("_", "-")
    return slug


# ---------------------------------------------------------------------------
# Task classification
# ---------------------------------------------------------------------------


def _infer_kind(task: PloomberTask, report: MigrationReport) -> str | None:
    """Classify a task into an orchetto step kind, or ``None`` to skip.

    Classification order: declared ``class`` first, then source-extension
    inference.  Unsupported classes produce a manual entry and ``None``.
    """
    cls = task.task_class

    if cls is not None:
        base = cls.rsplit(".", 1)[-1]
        if base in _UNSUPPORTED_CLASSES:
            report.add(
                SEV_MANUAL,
                "unsupported-task",
                f"task {task.name!r}: class {cls!r} has no orchetto equivalent; "
                f"step skipped",
            )
            return None
        if base in _NOTEBOOK_CLASSES or base.startswith("NotebookRunner"):
            return "notebook"
        if base in _SQL_CLASSES:
            return "sql"
        if base in _BASH_CLASSES:
            return "bash"
        if base in _PYTHON_CLASSES:
            return "python"
        report.add(
            SEV_MANUAL,
            "unknown-class",
            f"task {task.name!r}: unknown class {cls!r}; step skipped",
        )
        return None

    # No declared class: infer from the source extension.
    source = task.source or ""
    ext = f".{source.rsplit('.', 1)[-1].lower()}" if "." in source else ""
    if ext in _NOTEBOOK_EXTENSIONS:
        return "notebook"
    if ext == ".sh":
        return "bash"
    if ext == ".sql":
        return "sql"
    if ext == ".py":
        return "python"
    report.add(
        SEV_MANUAL,
        "unknown-source",
        f"task {task.name!r}: cannot infer kind from source {source!r}; step skipped",
    )
    return None


# ---------------------------------------------------------------------------
# Asset naming with deterministic collision suffixes
# ---------------------------------------------------------------------------


class _AssetNamer:
    """Enforces global asset-name uniqueness for one mapping run."""

    def __init__(self, report: MigrationReport) -> None:
        self._report = report
        self._seen: set[str] = set()

    def assign(self, proposed: str, task_name: str, port: str) -> str:
        """Assign a unique asset name, suffixing deterministically on collision."""
        if proposed not in self._seen:
            self._seen.add(proposed)
            return proposed
        counter = 2
        candidate = f"{proposed}.{counter}"
        while candidate in self._seen:
            counter += 1
            candidate = f"{proposed}.{counter}"
        self._seen.add(candidate)
        self._report.add(
            SEV_WARN,
            "asset-collision",
            f"task {task_name!r}: asset name {proposed!r} already used; "
            f"output port {port!r} renamed to {candidate!r}",
        )
        return candidate


# ---------------------------------------------------------------------------
# Connection string inference (§V.4)
# ---------------------------------------------------------------------------


def _infer_connection(task: PloomberTask, dag: PloomberDAG, report: MigrationReport) -> str:
    """Infer an orchetto connection string for a SQL task (§V.4).

    Considers the task's own ``client`` declaration first, then the DAG's
    root ``clients`` mapping.
    """
    haystack_parts: list[str] = []
    if task.client:
        haystack_parts.append(task.client)
    haystack_parts.extend(dag.clients.keys())
    for value in dag.clients.values():
        if isinstance(value, str):
            haystack_parts.append(value)
        elif isinstance(value, dict):
            haystack_parts.extend(str(k) for k in value.keys())
            haystack_parts.extend(str(v) for v in value.values() if isinstance(v, str))
    haystack = " ".join(haystack_parts).lower()

    for needle, prefix in _CLIENT_PREFIXES:
        if needle in haystack:
            return prefix

    report.add(
        SEV_MANUAL,
        "sql-connection",
        f"task {task.name!r}: cannot infer a supported connection (duckdb:/sqlite:); "
        f"emitted as {_FALLBACK_CONNECTION!r} with a stub module",
    )
    return _FALLBACK_CONNECTION


# ---------------------------------------------------------------------------
# Param typing (§V.3)
# ---------------------------------------------------------------------------


def _infer_param_type(value: Any) -> str | None:
    """Infer an orchetto param type string from a default value."""
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, int):
        return "int"
    if isinstance(value, float):
        return "float"
    if isinstance(value, str):
        return "string"
    return None


def _typed_params(params: dict[str, Any]) -> dict[str, Any]:
    """Convert plain param values into typed ``ParamDef`` declarations."""
    typed: dict[str, Any] = {}
    for key, value in params.items():
        ptype = _infer_param_type(value)
        if ptype is not None:
            typed[key] = ParamDef(type=ptype, default=value)
        else:
            typed[key] = value
    return typed


def _rebuild_step(step: StepDef, **overrides: Any) -> StepDef:
    """Rebuild a frozen :class:`StepDef` with some fields replaced."""
    return dataclasses.replace(step, **overrides)


# ---------------------------------------------------------------------------
# Step construction
# ---------------------------------------------------------------------------


def _build_step(
    task: PloomberTask,
    kind: str,
    dag: PloomberDAG,
    report: MigrationReport,
) -> StepDef | None:
    """Build a kind-specific :class:`StepDef` for *task*.

    Inputs/outputs are not wired here (they need the whole DAG);
    :func:`map_dag` stitches them afterwards.
    """
    source = task.source

    if kind == "notebook":
        if not source:
            report.add(
                SEV_MANUAL,
                "missing-source",
                f"task {task.name!r}: notebook task has no source; step skipped",
            )
            return None
        return notebook(task.name, source, params=task.params or None)

    if kind == "python":
        if not source:
            report.add(
                SEV_MANUAL,
                "missing-source",
                f"task {task.name!r}: python task has no source; step skipped",
            )
            return None
        # ``module:callable`` references map to ``callable``; file paths to
        # ``source`` (PythonCallable scripts are preserved as source files
        # so their module context does not need to be importable).
        if source.endswith(".py") or "/" in source:
            return python_step(task.name, source=source, params=task.params or None)
        return python_step(task.name, callable=source, params=task.params or None)

    if kind == "bash":
        if not source:
            report.add(
                SEV_MANUAL,
                "missing-source",
                f"task {task.name!r}: bash task has no source; step skipped",
            )
            return None
        if source.endswith(".sh") or "/" in source:
            return bash(task.name, source=source, params=task.params or None)
        return bash(task.name, command=source, params=task.params or None)

    if kind == "sql":
        if not source:
            report.add(
                SEV_MANUAL,
                "missing-source",
                f"task {task.name!r}: sql task has no source; step skipped",
            )
            return None
        connection = _infer_connection(task, dag, report)
        return sql(task.name, source, connection, params=task.params or None)

    # pragma: no cover – kinds are produced by _infer_kind only
    return None


# ---------------------------------------------------------------------------
# Mapping entry points
# ---------------------------------------------------------------------------


def map_dag(
    dag: PloomberDAG, pipeline_name: str | None = None
) -> tuple[PipelineDef, MigrationReport]:
    """Map one parsed Ploomber DAG to orchetto models (pure function).

    Args:
        dag: The parsed DAG (from the parse layer).
        pipeline_name: Optional override for the orchetto pipeline name;
            defaults to the variant name.

    Returns:
        A ``(pipeline, report)`` pair.  The pipeline contains only the
        steps that could be mapped losslessly; every skip, rename, and
        collision is recorded in the report.
    """
    report = MigrationReport()
    report.add(
        SEV_INFO, "spec", f"mapping Ploomber spec {dag.spec_file!r} ({len(dag.tasks)} tasks)"
    )

    # Surface parse-level observations as warnings.
    for note in dag.notes:
        report.add(SEV_WARN, "parse-note", note)

    namer = _AssetNamer(report)

    # Pass 1: classify tasks; compute asset names per (task, port).
    kinds: dict[str, str] = {}
    asset_of: dict[str, dict[str, str]] = {}  # task name -> {port: asset}
    for task in dag.tasks:
        kind = _infer_kind(task, report)
        if kind is None:
            continue
        if any(_WILDCARD_PATTERN.search(ref) for ref, _key in task.upstream):
            report.add(
                SEV_MANUAL,
                "wildcard-upstream",
                f"task {task.name!r}: dynamic upstream cannot be resolved "
                f"statically; step skipped",
            )
            continue
        kinds[task.name] = kind
        ports: dict[str, str] = {}
        for port, path in task.products:
            if not path:
                report.add(
                    SEV_MANUAL,
                    "unsupported-product",
                    f"task {task.name!r}: product for port {port!r} uses an "
                    f"unsupported form; output dropped",
                )
                continue
            proposed = slugify_asset_name(path, task.name, port)
            ports[port] = namer.assign(proposed, task.name, port)
        asset_of[task.name] = ports

    # Transitively drop tasks whose upstream mates were skipped.  Iterate
    # to fixpoint: a task becomes kept once all its upstream refs are also
    # kept-mappable; the loop ends when a full pass adds nothing new.
    kept: set[str] = set()
    changed = True
    while changed:
        changed = False
        for task in dag.tasks:
            if task.name not in kinds or task.name in kept:
                continue
            if all(ref in kinds for ref, _key in task.upstream):
                kept.add(task.name)
                changed = True
    for task in dag.tasks:
        if task.name in kinds and task.name not in kept:
            report.add(
                SEV_MANUAL,
                "transitively-skipped",
                f"task {task.name!r}: an upstream dependency was skipped; step skipped",
            )

    # Pass 2: build steps for kept tasks and wire inputs/outputs.
    steps: list[StepDef] = []
    for task in dag.tasks:
        if task.name not in kept:
            continue
        step = _build_step(task, kinds[task.name], dag, report)
        if step is None:
            continue

        inputs: dict[str, str] = {}
        for ref, key in task.upstream:
            up_ports = asset_of.get(ref, {})
            if key is not None and key in up_ports:
                inputs[ref] = up_ports[key]
            elif up_ports:
                if len(up_ports) > 1:
                    report.add(
                        SEV_WARN,
                        "ambiguous-upstream",
                        f"task {task.name!r}: upstream {ref!r} has multiple products; "
                        f"input wired to the first ({next(iter(up_ports.values()))!r})",
                    )
                inputs[ref] = next(iter(up_ports.values()))
            else:
                report.add(
                    SEV_MANUAL,
                    "missing-upstream-product",
                    f"task {task.name!r}: upstream {ref!r} has no mappable product; "
                    f"input dropped",
                )

        outputs = dict(asset_of.get(task.name, {}))
        params = _typed_params(task.params)

        steps.append(
            _rebuild_step(
                step,
                inputs=inputs,
                outputs=outputs,
                params=params,
            )
        )

    name = slugify_step_name(pipeline_name or dag.name)
    pipeline = PipelineDef(
        name=name,
        steps=tuple(steps),
        settings={
            "migrated_from": dag.spec_file,
            "migration": {"source": "ploomber", "variant": dag.name},
        },
    )
    return pipeline, report


def map_project(
    project: Any,
    only: str | None = None,
) -> list[tuple[PloomberDAG, PipelineDef, MigrationReport]]:
    """Map every parsed DAG of a :class:`PloomberProject`.

    Args:
        project: Parsed project (from the parse layer).
        only: Optional profile filter – when given, only the DAG whose
            variant name matches is mapped.

    Returns:
        One ``(dag, pipeline, report)`` triple per mapped variant.
    """
    results = []
    for dag in project.dags:
        if only is not None and dag.name != only:
            continue
        pipeline, report = map_dag(dag)
        results.append((dag, pipeline, report))
    return results
