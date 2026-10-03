"""Normalized Ploomber DAG model and migration report dataclasses.

This module mirrors the house rules from :mod:`orchetto.model.defs`:

* frozen dataclasses where possible
* fields normalized to plain built-in types (``str``, ``dict``, ``tuple``)
* no runtime behaviour – no filesystem access, no subprocess, no network

It contains:

* :class:`PloomberTask` – one normalized task entry.
* :class:`PloomberDAG` – one parsed spec (variant) with merged env params.
* :class:`PloomberProject` – all parsed variants of a project.
* :class:`ReportEntry` – a single migration-report line.
* :class:`MigrationReport` – collection of entries with counters and
  text/JSON rendering.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

__all__ = [
    "PloomberProject",
    "PloomberTask",
    "MigrationReport",
    "ReportEntry",
]

# Severity levels used by :class:`ReportEntry`.
SEV_INFO = "info"
SEV_WARN = "warn"
SEV_MANUAL = "manual"


@dataclass(frozen=True)
class PloomberTask:
    """One normalized Ploomber task.

    Attributes:
        name: Task name as written in the spec (dotted names preserved).
        source: Task source string (file path or ``module:callable``).
        task_class: Declared task class name (e.g. ``NotebookRunner``) or
            ``None`` when the spec omits it (extension inference applies).
        products: Tuple of ``(port, product_path)`` pairs.  A single
            file product is normalized to ``("out", path)``; sub-product
            dicts keep their keys as ports.
        upstream: Tuple of ``(ref, product_key)`` pairs, where ``ref`` is
            the referenced task name and ``product_key`` selects a
            sub-product (``None`` = use the task's single/default product).
        params: Free-form params dict already resolved against env params.
        specifier: The spec file this task came from (relative to the
            project root) – used in report entries.
        client: Task-level ``client`` declaration (e.g. ``db/clients.py``)
            or ``None``.  Used for SQL connection inference (§V.4).
    """

    name: str
    source: str | None = None
    task_class: str | None = None
    products: tuple[tuple[str, str], ...] = ()
    upstream: tuple[tuple[str, str | None], ...] = ()
    params: dict[str, Any] = field(default_factory=dict)
    specifier: str = ""
    client: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.products, tuple):
            object.__setattr__(self, "products", tuple(self.products))
        if not isinstance(self.upstream, tuple):
            object.__setattr__(self, "upstream", tuple(self.upstream))
        if not isinstance(self.params, dict):
            object.__setattr__(self, "params", dict(self.params))


@dataclass(frozen=True)
class PloomberDAG:
    """One parsed Ploomber spec (a "variant"/profile).

    Attributes:
        name: Variant name derived from the spec filename (``default``
            for the base ``pipeline.yaml``).
        spec_file: Spec file path relative to the project root.
        tasks: Tuple of :class:`PloomberTask`.
        env_params: Merged env params (``env.yaml`` + ``env.<name>.yaml``
            + inline spec ``env:``).
        clients: Raw ``clients`` mapping from the spec (class name ->
            value), or empty.
        notes: Parse-level observations (unknown task keys, unresolvable
            ``${ref}`` patterns, skipped malformed entries).  Surfaced as
            report warnings by the mapping layer.
    """

    name: str
    spec_file: str
    tasks: tuple[PloomberTask, ...] = ()
    env_params: dict[str, Any] = field(default_factory=dict)
    clients: dict[str, Any] = field(default_factory=dict)
    notes: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.tasks, tuple):
            object.__setattr__(self, "tasks", tuple(self.tasks))
        if not isinstance(self.env_params, dict):
            object.__setattr__(self, "env_params", dict(self.env_params))
        if not isinstance(self.clients, dict):
            object.__setattr__(self, "clients", dict(self.clients))
        if not isinstance(self.notes, tuple):
            object.__setattr__(self, "notes", tuple(self.notes))


@dataclass(frozen=True)
class PloomberProject:
    """All parsed variants of a Ploomber project.

    Attributes:
        root: Project root directory (as given; not a filesystem object
            contract – parse.py already resolved it).
        dags: One :class:`PloomberDAG` per discovered spec file.
    """

    root: str
    dags: tuple[PloomberDAG, ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.dags, tuple):
            object.__setattr__(self, "dags", tuple(self.dags))


# ---------------------------------------------------------------------------
# Migration report
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ReportEntry:
    """A single migration-report line.

    Attributes:
        severity: One of ``"info"``, ``"warn"``, ``"manual"``.
        code: Short machine-readable code, e.g. ``"renamed"``,
            ``"unsupported-task"``, ``"asset-collision"``.
        message: Human-readable description.
    """

    severity: str
    code: str
    message: str


@dataclass(frozen=True)
class MigrationReport:
    """Structured report of everything that happened during a migration."""

    entries: tuple[ReportEntry, ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.entries, tuple):
            object.__setattr__(self, "entries", tuple(self.entries))

    def add(self, severity: str, code: str, message: str) -> None:
        """Append an entry, returning a new frozen report.

        Implemented by rebuilding the entries tuple (frozen dataclass).
        """
        object.__setattr__(self, "entries", self.entries + (ReportEntry(severity, code, message),))

    def count(self, severity: str) -> int:
        """Count entries with the given severity."""
        return sum(1 for e in self.entries if e.severity == severity)

    def render_text(self) -> str:
        """Render the report as human-readable text."""
        lines: list[str] = []
        lines.append("Migration report")
        lines.append(
            f"  infos: {self.count(SEV_INFO)}, warnings: {self.count(SEV_WARN)}, "
            f"manual actions: {self.count(SEV_MANUAL)}"
        )
        if self.entries:
            lines.append("")
            icons = {SEV_INFO: "+", SEV_WARN: "!", SEV_MANUAL: "x"}
            for entry in self.entries:
                icon = icons.get(entry.severity, "?")
                lines.append(f"  {icon} [{entry.code}] {entry.message}")
        return "\n".join(lines)

    def to_dict(self) -> dict[str, Any]:
        """Serialize to a plain dict suitable for ``json.dump``."""
        return {
            "summary": {
                "info": self.count(SEV_INFO),
                "warn": self.count(SEV_WARN),
                "manual": self.count(SEV_MANUAL),
            },
            "entries": [
                {"severity": e.severity, "code": e.code, "message": e.message}
                for e in self.entries
            ],
        }

    @staticmethod
    def write_json(path: Any, report: MigrationReport) -> None:
        """Write *report* as JSON to *path* (explicit versioned format)."""
        payload = {
            "schema": "orchetto.migration-report/v1",
            **report.to_dict(),
        }
        path.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
