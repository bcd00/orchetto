"""Ploomber project parser – the first explicit IO layer of the migration.

Turns a Ploomber project directory into the normalized plain-data model in
:mod:`orchetto.migration.ploomber.model`.  Supported inputs:

* Spec files: ``pipeline.yaml`` and ``pipeline.<profile>.yaml`` searched in
  the project root and one level below (``src/``, ``pipeline/``, ``specs/``,
  ``tasks/``).  The base spec (exact ``pipeline.yaml`` or
  ``pipeline.default.yaml``) sorts first; other variants follow
  alphabetically.
* Env params: ``env.yaml`` merged first, then ``env.<profile>.yaml`` (the
  variant-specific file wins), then an inline ``env:`` mapping in the spec.
* ``${param}`` substitution: literal substitution from env params in string
  fields (task ``source``, ``product`` paths, ``upstream`` references,
  ``params`` values, ``command``).  Unresolvable references are left as-is
  and reported as warnings.  Arbitrary Jinja is **not** evaluated.

Task extraction patterns:

* Root mapping containing a ``tasks`` key → tasks come from that key
  (list or mapping form).
* Otherwise each top-level key that is not reserved (``meta``, ``config``,
  ``env``, ``clients``, ``tasks``) is a task name whose value is the task
  mapping (including Ploomber's dotted ``a.b.c:`` style).

This module performs filesystem IO and YAML parsing only; all mapping to
orchetto domain types happens in :mod:`orchetto.migration.ploomber.map`.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from orchetto.errors import MigrationParseError
from orchetto.migration.ploomber.model import PloomberDAG, PloomberProject, PloomberTask

__all__ = ["parse_ploomber_project", "discover_spec_files", "substitute_params"]

# Root keys that are configuration, not tasks.
_RESERVED_ROOT_KEYS = frozenset({"meta", "config", "env", "clients", "tasks"})

# Directories (relative to a project root) searched for spec files, in
# addition to the root itself.  Mirrors common Ploomber layouts.
_SEARCH_DIRS = ("", "src", "pipeline", "specs", "tasks")

_SPEC_ENV_PATTERN = r"\$\{([^}]+)\}"


# ---------------------------------------------------------------------------
# YAML loading (lazy optional dependency)
# ---------------------------------------------------------------------------


def _yaml() -> Any:
    """Return the ``yaml`` module, raising a helpful error when missing."""
    try:
        import yaml  # noqa: PLC0415 - lazy import of an optional dependency
    except ImportError as exc:  # pragma: no cover - trivial import guard
        raise MigrationParseError(
            "Parsing Ploomber projects requires PyYAML. "
            'Install it with: pip install "orchetto[migrate]"'
        ) from exc
    return yaml


def _load_yaml_file(path: Path, dict_name: str) -> dict[str, Any]:
    """safe-load a YAML file, enforcing mapping form."""
    import yaml  # noqa: PLC0415 - lazy import (guarded by _yaml first use)

    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise MigrationParseError(f"Invalid YAML in {dict_name} file {path}: {exc}") from exc
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise MigrationParseError(f"{dict_name} file {path} must contain a YAML mapping.")
    return raw


# ---------------------------------------------------------------------------
# Spec discovery
# ---------------------------------------------------------------------------


def discover_spec_files(project_root: Path) -> list[Path]:
    """Find Ploomber spec files under *project_root*.

    Searches the root and one level below (``src/``, ``pipeline/``,
    ``specs/``, ``tasks/``) for ``pipeline*.yaml``.  The base spec
    (``pipeline.yaml`` or ``pipeline.default.yaml``) sorts first.
    """
    if not project_root.is_dir():
        raise MigrationParseError(f"Project root not found: {project_root}")

    candidates: list[Path] = []
    for sub in _SEARCH_DIRS:
        base = project_root / sub if sub else project_root
        if not base.is_dir():
            continue
        candidates.extend(p for p in base.glob("pipeline*.yaml") if p.is_file())

    if not candidates:
        return []

    def _sort_key(path: Path) -> tuple[int, str]:
        stem = path.stem.removeprefix("pipeline")
        is_default = stem in ("", ".default")
        return (0 if is_default else 1, str(path))

    return sorted(candidates, key=_sort_key)


def _profile_from_spec(spec: Path) -> str:
    """Derive the profile name from a spec filename.

    ``pipeline.yaml`` → ``default``; ``pipeline.prod.yaml`` → ``prod``.
    """
    stem = spec.stem.removeprefix("pipeline")
    stem = stem.removeprefix(".")
    return stem or "default"


def _find_env_params(spec_file: Path) -> dict[str, Any]:
    """Locate and merge ``env.yaml`` / ``env.<profile>.yaml`` for *spec*.

    Precedence (later wins): ``env.yaml`` < ``env.<profile>.yaml``.
    Returns an empty dict when the search directory has no env files.
    """
    env: dict[str, Any] = {}
    search_dir = spec_file.parent
    profile = _profile_from_spec(spec_file)

    base = search_dir / "env.yaml"
    if base.is_file():
        env.update(_load_yaml_file(base, "env"))

    profile_env = search_dir / f"env.{profile}.yaml"
    if profile_env.is_file():
        env.update(_load_yaml_file(profile_env, "env"))

    return env


# ---------------------------------------------------------------------------
# ${param} substitution
# ---------------------------------------------------------------------------


def substitute_params(
    value: Any,
    params: dict[str, Any],
    *,
    report_missing: list[str] | None = None,
) -> Any:
    """Recursively substitute ``${name}`` references from *params*.

    Strings have ``${name}`` replaced with the param value.  Dicts, lists,
    and tuples are walked.  Unresolvable references are left literal; when
    *report_missing* is given, the missing names are appended to it
    (duplicates de-duplicated by the caller via list usage).

    Non-string leaves are returned unchanged.
    """

    pattern = re.compile(_SPEC_ENV_PATTERN)
    full_pattern = re.compile(rf"^{_SPEC_ENV_PATTERN}$")

    def _walk(node: Any) -> Any:
        if isinstance(node, str):
            # A string that is exactly one ${ref} resolves to the raw
            # param value, preserving its type (int/float/bool/...).
            full = full_pattern.match(node)
            if full is not None:
                name = full.group(1)
                if name in params:
                    return params[name]
                if report_missing is not None:
                    report_missing.append(name)
                return node

            def _replace(match: Any) -> str:
                name = match.group(1)
                if name in params:
                    return str(params[name])
                if report_missing is not None:
                    report_missing.append(name)
                return match.group(0)

            return pattern.sub(_replace, node)
        if isinstance(node, dict):
            return {k: _walk(v) for k, v in node.items()}
        if isinstance(node, (list, tuple)):
            return type(node)(_walk(item) for item in node)  # type: ignore[return-value]
        return node

    return _walk(value)


# ---------------------------------------------------------------------------
# Task extraction
# ---------------------------------------------------------------------------

# Keys inside a task entry that carry configuration rather than behaviour.
_IGNORED_TASK_KEYS = frozenset(
    {"name", "product_metadata", "on_finish", "on_failure", "on_render", "hook_class"}
)


def _normalize_products(
    raw: Any,
    task_name: str,
    missing_params: list[str],
    env_params: dict[str, Any],
) -> tuple[tuple[str, str], ...]:
    """Normalize a task ``product`` value to ``((port, path), ...)`` pairs."""
    if raw is None:
        return ()
    raw = substitute_params(raw, env_params, report_missing=missing_params)

    pairs: list[tuple[str, str]] = []
    if isinstance(raw, str):
        pairs.append(("out", raw))
    elif isinstance(raw, dict):
        for key, value in raw.items():
            if isinstance(value, str):
                pairs.append((str(key), value))
            else:
                # Nested sub-product structures (dicts of dicts) are not
                # representable yet – encoded as JSON-ish fallback label.
                pairs.append((str(key), ""))
    elif isinstance(raw, (list, tuple)):
        for index, item in enumerate(raw):
            if isinstance(item, str):
                pairs.append((f"out{index + 1}", item))
            else:
                pairs.append((f"out{index + 1}", ""))
    else:
        pairs.append(("out", ""))
    return tuple(pairs)


def _extract_tasks_from_section(
    section: Any,
    missing_params: list[str],
) -> list[tuple[str, dict[str, Any]]]:
    """Extract ``(task_name, raw_entry)`` pairs from a tasks section.

    Supports mapping form (``name: {source: ...}``) and list form where
    each item carries a ``name`` key or a dotted-name string key.
    """
    entries: list[tuple[str, dict[str, Any]]] = []

    if isinstance(section, dict):
        for name, value in section.items():
            if isinstance(value, dict):
                entries.append((str(name), value))
            elif isinstance(value, str):
                # ``name: path/to/source`` shorthand – treat as source.
                entries.append((str(name), {"source": value}))
            else:
                missing_params.append(f"tasks[{name}]")
    elif isinstance(section, list):
        for item in section:
            if not isinstance(item, dict):
                missing_params.append("tasks[<non-mapping>]")
                continue
            name = item.get("name")
            if isinstance(name, str):
                entries.append((name, item))
            elif "source" in item:
                # Infer a name from the source path.
                stem = Path(str(item["source"])).stem
                entries.append((stem or f"task{len(entries) + 1}", item))
            else:
                missing_params.append("tasks[<no name>]")

    return entries


def _build_task(
    name: str,
    raw: dict[str, Any],
    env_params: dict[str, Any],
    missing_params: list[str],
) -> PloomberTask:
    """Normalize one raw task entry into a :class:`PloomberTask`."""
    unknown_refs: list[str] = []
    source = raw.get("source")
    if isinstance(source, str):
        source = substitute_params(source, env_params, report_missing=unknown_refs)
    elif source is not None:
        source = str(source)

    task_class = raw.get("class")
    if task_class is not None and not isinstance(task_class, str):
        task_class = str(task_class)

    products = _normalize_products(raw.get("product"), name, missing_params, env_params)

    upstream_raw = substitute_params(raw.get("upstream"), env_params, report_missing=missing_params)
    upstream: list[tuple[str, str | None]] = []
    if upstream_raw is None:
        pass
    elif isinstance(upstream_raw, str):
        upstream.append((upstream_raw, None))
    elif isinstance(upstream_raw, list):
        for item in upstream_raw:
            if isinstance(item, str):
                upstream.append((item, None))
            elif isinstance(item, dict):
                for ref, keys in item.items():
                    if isinstance(keys, str):
                        upstream.append((str(ref), keys))
                    elif isinstance(keys, (list, tuple)):
                        for key in keys:
                            upstream.append((str(ref), str(key)))
                    else:
                        upstream.append((str(ref), None))
    elif isinstance(upstream_raw, dict):
        for ref, keys in upstream_raw.items():
            if isinstance(keys, str):
                upstream.append((str(ref), keys))
            elif isinstance(keys, (list, tuple)):
                for key in keys:
                    upstream.append((str(ref), str(key)))
            else:
                upstream.append((str(ref), None))

    # Task params: substitute ${param} from env.
    params_raw = raw.get("params")
    params: dict[str, Any] = {}
    if isinstance(params_raw, dict):
        resolved = substitute_params(params_raw, env_params, report_missing=missing_params)
        for key, value in resolved.items():
            if isinstance(value, str) and value.startswith("${"):
                missing_params.append(f"{name}.params.{key}")
                continue
            params[str(key)] = value

    # Task-level client declaration (SQL connection inference input).
    client_raw = raw.get("client")
    client = client_raw if isinstance(client_raw, str) and client_raw else None

    for extra in raw:
        if extra not in _IGNORED_TASK_KEYS and extra not in {
            "source",
            "product",
            "upstream",
            "params",
            "class",
            "client",
        }:
            missing_params.append(f"{name}.{extra}")

    return PloomberTask(
        name=name,
        source=source,
        task_class=task_class,
        products=products,
        upstream=tuple(upstream),
        params=params,
        client=client,
    )


def _parse_spec(spec_file: Path, project_root: Path) -> PloomberDAG:
    """Parse one spec file into a :class:`PloomberDAG`."""
    _yaml()  # fail fast with a helpful message when PyYAML is missing

    root = _load_yaml_file(spec_file, "spec")
    if not root:
        return PloomberDAG(
            name=_profile_from_spec(spec_file),
            spec_file=str(spec_file.relative_to(project_root)),
        )

    env_params: dict[str, Any] = _find_env_params(spec_file)
    inline_env = root.get("env")
    if isinstance(inline_env, dict):
        env_params.update(inline_env)

    clients_raw = root.get("clients")
    clients: dict[str, Any] = {}
    if isinstance(clients_raw, dict):
        clients = {
            str(key): (substitute_params(value, env_params) if isinstance(value, str) else value)
            for key, value in clients_raw.items()
        }

    profile_name = _profile_from_spec(spec_file)
    spec_rel = str(spec_file.relative_to(project_root))
    missing_params: list[str] = []

    tasks_section = root.get("tasks")
    if isinstance(tasks_section, (dict, list)):
        raw_entries = _extract_tasks_from_section(tasks_section, missing_params)
    else:
        # Top-level dotted style: every non-reserved key with a mapping
        # value containing task-ish keys is a task.
        raw_entries = []
        for key, value in root.items():
            if str(key) in _RESERVED_ROOT_KEYS:
                continue
            if isinstance(value, dict):
                raw_entries.append((str(key), value))

    tasks = tuple(
        _build_task(name, raw, env_params, missing_params) for name, raw in raw_entries
    )

    # Deduplicate parse notes while preserving order.
    notes = tuple(dict.fromkeys(missing_params))

    dag = PloomberDAG(
        name=profile_name,
        spec_file=spec_rel,
        tasks=tasks,
        env_params=env_params,
        clients=clients,
        notes=notes,
    )
    return dag


def parse_ploomber_project(project_root: str | Path) -> PloomberProject:
    """Parse a Ploomber project directory into a :class:`PloomberProject`.

    Args:
        project_root: Directory containing the Ploomber project.

    Returns:
        The parsed project with one DAG per discovered spec file.  When no
        spec files exist, the returned project has an empty ``dags`` tuple.

    Raises:
        MigrationParseError: If the project root does not exist or a spec
            file cannot be parsed.
    """
    root = Path(project_root).expanduser().resolve()
    if not root.is_dir():
        raise MigrationParseError(f"Project root not found: {project_root}")

    spec_files = discover_spec_files(root)
    dags = tuple(_parse_spec(spec, root) for spec in spec_files)
    return PloomberProject(root=str(root), dags=dags)
