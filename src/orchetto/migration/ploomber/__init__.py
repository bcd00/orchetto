"""Ploomber → orchetto migration.

Public entry point: :func:`migrate_ploomber`.

Pipeline:
    parse (``parse.py``)  →  map (``map.py``)  →  emit (``emit.py``)

Requires the optional ``migrate`` dependency group for PyYAML:
``pip install "orchetto[migrate]"``.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from orchetto.migration.ploomber.model import (
    SEV_MANUAL,
    MigrationReport,
    PloomberProject,
)

__all__ = ["MigrationOutcome", "migrate_ploomber"]


@dataclass(frozen=True)
class MigrationOutcome:
    """Result of a full project migration.

    Attributes:
        project: Parsed Ploomber project (one DAG per discovered spec).
        results: One ``(dag, pipeline, report, emit_result)`` tuple per
            emitted variant (empty for ``dry_run=True``).
        reports: One report per *mapped* variant, including dry runs.
    """

    project: PloomberProject
    results: tuple[tuple[Any, Any, MigrationReport, Any], ...] = ()
    reports: tuple[MigrationReport, ...] = ()


def _render_report(report: MigrationReport, *, dry_run: bool) -> str:
    """Render the report text plus a trailing dry-run marker."""
    text = report.render_text()
    if dry_run:
        text += "\n(dry-run: no files written)"
    return text


def migrate_ploomber(
    project_root: str | Path,
    output_dir: str | Path | None = None,
    *,
    only: str | None = None,
    name: str | None = None,
    dry_run: bool = False,
    force: bool = False,
) -> MigrationOutcome:
    """Migrate a Ploomber project to an orchetto pipeline project.

    Args:
        project_root: Directory containing the Ploomber project.
        output_dir: Destination directory.  Defaults to a sibling
            ``<project>-orchetto`` directory.
        only: Migrate only the variant with this profile name.
        name: Override the generated pipeline name.
        dry_run: Parse and map, render the reports, but write nothing.
        force: Allow overwriting existing generated files.

    Returns:
        A :class:`MigrationOutcome`.

    Raises:
        MigrationParseError: When the project cannot be parsed or no spec
            files are found.
        MigrationError: When emission would overwrite an existing file
            without ``force`` or the generated output fails verification.
    """
    from orchetto.migration.ploomber.emit import emit_variant
    from orchetto.migration.ploomber.map import map_dag
    from orchetto.migration.ploomber.parse import parse_ploomber_project

    root = Path(project_root).expanduser().resolve()
    project = parse_ploomber_project(root)

    if not project.dags:
        raise _no_spec_error(root)

    if only is not None and not any(dag.name == only for dag in project.dags):
        available = ", ".join(dag.name for dag in project.dags)
        raise _variant_error(only, available)

    if dry_run:
        reports = []
        for dag in project.dags:
            if only is not None and dag.name != only:
                continue
            _pipeline, report = map_dag(dag, pipeline_name=name)
            reports.append(report)
        return MigrationOutcome(project=project, reports=tuple(reports))

    out_dir = (
        Path(output_dir).expanduser()
        if output_dir is not None
        else root.parent / f"{root.name}-orchetto"
    ).resolve()

    results = []
    reports = []
    for dag in project.dags:
        if only is not None and dag.name != only:
            continue
        pipeline, report = map_dag(dag, pipeline_name=name)
        result = emit_variant(
            dag, pipeline, report, root, out_dir, force=force
        )
        reports.append(report)
        results.append((dag, pipeline, report, result))

    return MigrationOutcome(project=project, results=tuple(results), reports=tuple(reports))


def _no_spec_error(root: Path) -> Exception:
    """Build the error raised when no Ploomber spec files are found."""
    from orchetto.errors import MigrationParseError

    return MigrationParseError(
        f"No Ploomber spec files (pipeline*.yaml) found under {root}."
    )


def _variant_error(only: str, available: str) -> Exception:
    """Build the error raised when --only does not match any variant."""
    from orchetto.errors import MigrationParseError

    return MigrationParseError(
        f"Variant {only!r} not found in the project. Available variants: {available}."
    )


def count_manual(reports: tuple[MigrationReport, ...]) -> int:  # noqa: ARG001
    """Count manual-action entries across reports (helper for callers)."""
    return sum(report.count(SEV_MANUAL) for report in reports)


def format_report(report: MigrationReport, *, dry_run: bool = False) -> str:
    """Render one report via the shared helper (caller convenience)."""
    return _render_report(report, dry_run=dry_run)
