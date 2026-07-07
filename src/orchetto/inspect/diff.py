"""Run diffing utilities.

Compares two runs by their metadata (step outcomes, produced assets,
artefact hashes, and validation results) and produces a structured
:class:`RunDiff` that can be rendered to text.

MVP scope: metadata/hash diff only.  Content-level dataset diffs are
deferred to a later phase.
"""

from __future__ import annotations

import dataclasses
from typing import Any

from orchetto.model.artefact import ArtefactRecord
from orchetto.model.run import RunRecord
from orchetto.model.validation import FAIL, PASS, WARN
from orchetto.storage.paths import StoragePaths
from orchetto.validation.core import load_validation_results

__all__ = [
    "AssetDiffEntry",
    "RunDiff",
    "StepDiffEntry",
    "ValidationDiffEntry",
    "diff_runs",
    "render_run_diff",
]


# ---------------------------------------------------------------------------
# Data classes
# ---------------------------------------------------------------------------


@dataclasses.dataclass(frozen=True)
class StepDiffEntry:
    """Difference for a single step between two runs.

    Attributes:
        step_name: Name of the step.
        status_a: Status in run A (``None`` if absent).
        status_b: Status in run B (``None`` if absent).
        changed: ``True`` when the status differs between the two runs.
    """

    step_name: str
    status_a: str | None
    status_b: str | None
    changed: bool


@dataclasses.dataclass(frozen=True)
class AssetDiffEntry:
    """Difference for a single asset between two runs.

    Attributes:
        asset_name: Logical asset name.
        category: One of ``"added"``, ``"removed"``, ``"changed"``,
            ``"unchanged"``.
        hash_a: Artefact hash in run A (``None`` if absent).
        hash_b: Artefact hash in run B (``None`` if absent).
        size_a: Artefact size in bytes in run A (``None`` if absent).
        size_b: Artefact size in bytes in run B (``None`` if absent).
        format_a: Format hint in run A (``None`` if absent).
        format_b: Format hint in run B (``None`` if absent).
    """

    asset_name: str
    category: str
    hash_a: str | None
    hash_b: str | None
    size_a: int | None
    size_b: int | None
    format_a: str | None
    format_b: str | None


@dataclasses.dataclass(frozen=True)
class ValidationDiffEntry:
    """Difference for validation results of a single target between two runs.

    A single target may be validated by multiple source steps.  Each
    (target_name, source) pair produces its own diff entry so that no
    validation batch is silently dropped.

    Attributes:
        target_name: Logical asset name that was validated.
        source: Origin of the validation – ``"external"`` or a step name.
        passed_a: Whether validation passed in run A (``None`` if no
            validation results for this target/source in run A).
        passed_b: Whether validation passed in run B (``None`` if no
            validation results for this target/source in run B).
        summary_a: Short summary string for run A.
        summary_b: Short summary string for run B.
    """

    target_name: str
    source: str
    passed_a: bool | None
    passed_b: bool | None
    summary_a: str
    summary_b: str


@dataclasses.dataclass
class RunDiff:
    """Structured diff between two runs.

    Attributes:
        run_a: Run id of the first run.
        run_b: Run id of the second run.
        step_diffs: Per-step differences.
        asset_diffs: Per-asset differences, categorized as added/removed/
            changed/unchanged.
        validation_diffs: Per-target validation differences.
    """

    run_a: str
    run_b: str
    step_diffs: list[StepDiffEntry]
    asset_diffs: list[AssetDiffEntry]
    validation_diffs: list[ValidationDiffEntry]


# ---------------------------------------------------------------------------
# Core diff function
# ---------------------------------------------------------------------------


def diff_runs(
    paths: StoragePaths,
    run_a: str,
    run_b: str,
    record_a: RunRecord,
    record_b: RunRecord,
) -> RunDiff:
    """Compute a structured diff between two runs.

    Args:
        paths: :class:`StoragePaths` instance for loading artefact metadata.
        run_a: Run id of the first run.
        run_b: Run id of the second run.
        record_a: :class:`RunRecord` for run A.
        record_b: :class:`RunRecord` for run B.

    Returns:
        A :class:`RunDiff` containing step, asset, and validation diffs.
    """
    step_diffs = _diff_steps(record_a, record_b)
    asset_diffs = _diff_assets(paths, run_a, run_b, record_a, record_b)
    validation_diffs = _diff_validations(paths, run_a, run_b)
    return RunDiff(
        run_a=run_a,
        run_b=run_b,
        step_diffs=step_diffs,
        asset_diffs=asset_diffs,
        validation_diffs=validation_diffs,
    )


# ---------------------------------------------------------------------------
# Step diff
# ---------------------------------------------------------------------------


def _diff_steps(record_a: RunRecord, record_b: RunRecord) -> list[StepDiffEntry]:
    """Compare step outcomes between two run records."""
    steps_a = record_a.steps
    steps_b = record_b.steps
    all_steps = sorted(set(steps_a) | set(steps_b))
    entries: list[StepDiffEntry] = []
    for step_name in all_steps:
        status_a = steps_a.get(step_name)
        status_b = steps_b.get(step_name)
        changed = status_a != status_b
        entries.append(
            StepDiffEntry(
                step_name=step_name,
                status_a=status_a,
                status_b=status_b,
                changed=changed,
            )
        )
    return entries


# ---------------------------------------------------------------------------
# Asset diff
# ---------------------------------------------------------------------------


def _diff_assets(
    paths: StoragePaths,
    run_a: str,
    run_b: str,
    record_a: RunRecord,
    record_b: RunRecord,
) -> list[AssetDiffEntry]:
    """Compare produced assets and their artefact hashes between two runs."""
    from orchetto.errors import StorageError
    from orchetto.storage import load_artefact_record

    assets_a = set(record_a.produced_artifacts)
    assets_b = set(record_b.produced_artifacts)
    all_assets = sorted(assets_a | assets_b)

    entries: list[AssetDiffEntry] = []
    for asset_name in all_assets:
        in_a = asset_name in assets_a
        in_b = asset_name in assets_b

        art_a: ArtefactRecord | None = None
        art_b: ArtefactRecord | None = None
        if in_a:
            try:
                art_a = load_artefact_record(paths, asset_name, run_a)
            except StorageError:
                art_a = None
        if in_b:
            try:
                art_b = load_artefact_record(paths, asset_name, run_b)
            except StorageError:
                art_b = None

        if in_a and not in_b:
            category = "removed"
        elif in_b and not in_a:
            category = "added"
        else:
            hash_a = art_a.hash if art_a else None
            hash_b = art_b.hash if art_b else None
            category = "unchanged" if hash_a == hash_b else "changed"

        entries.append(
            AssetDiffEntry(
                asset_name=asset_name,
                category=category,
                hash_a=art_a.hash if art_a else None,
                hash_b=art_b.hash if art_b else None,
                size_a=art_a.size_bytes if art_a else None,
                size_b=art_b.size_bytes if art_b else None,
                format_a=art_a.format if art_a else None,
                format_b=art_b.format if art_b else None,
            )
        )
    return entries


# ---------------------------------------------------------------------------
# Validation diff
# ---------------------------------------------------------------------------


def _summarize_validation(batch: dict[str, Any]) -> tuple[bool | None, str]:
    """Return (passed, summary) for a validation batch dict.

    Returns ``(None, "")`` if the batch has no results.
    """
    results = batch.get("results", [])
    if not results:
        return None, ""

    failed = sum(1 for r in results if r.get("status") == FAIL)
    passed = sum(1 for r in results if r.get("status") == PASS)
    warned = sum(1 for r in results if r.get("status") == WARN)
    is_pass = failed == 0
    summary = f"{passed} passed, {failed} failed, {warned} warned"
    return is_pass, summary


def _diff_validations(
    paths: StoragePaths,
    run_a: str,
    run_b: str,
) -> list[ValidationDiffEntry]:
    """Compare validation results between two runs on a per-target basis.

    A target may be validated by multiple source steps.  Each
    (target_name, source) pair is diffed independently so that no batch
    is silently dropped.
    """
    batches_a = load_validation_results(paths, run_a)
    batches_b = load_validation_results(paths, run_b)

    # Key by (target_name, source) to preserve all batches — a single
    # target can be validated from multiple sources.
    by_key_a: dict[tuple[str, str], dict[str, Any]] = {
        (b.get("target_name", ""), b.get("source", "")): b for b in batches_a
    }
    by_key_b: dict[tuple[str, str], dict[str, Any]] = {
        (b.get("target_name", ""), b.get("source", "")): b for b in batches_b
    }

    all_keys = sorted(set(by_key_a) | set(by_key_b))
    entries: list[ValidationDiffEntry] = []
    for target, source in all_keys:
        batch_a = by_key_a.get((target, source))
        batch_b = by_key_b.get((target, source))
        passed_a, summary_a = _summarize_validation(batch_a) if batch_a else (None, "")
        passed_b, summary_b = _summarize_validation(batch_b) if batch_b else (None, "")
        entries.append(
            ValidationDiffEntry(
                target_name=target,
                source=source,
                passed_a=passed_a,
                passed_b=passed_b,
                summary_a=summary_a,
                summary_b=summary_b,
            )
        )
    return entries


# ---------------------------------------------------------------------------
# Rendering
# ---------------------------------------------------------------------------


def render_run_diff(diff: RunDiff) -> str:
    """Render a :class:`RunDiff` as human-readable text.

    The output includes:

    * A header identifying the two runs.
    * Step outcome differences (only changed steps are shown in detail).
    * Asset summary with added/removed/changed/unchanged counts and
      per-asset details.
    * Validation result differences.
    """
    lines: list[str] = []
    lines.append(f"Diff: {diff.run_a} vs {diff.run_b}")
    lines.append("")

    # --- Step outcomes ---
    changed_steps = [s for s in diff.step_diffs if s.changed]
    lines.append(f"Steps: {len(changed_steps)} changed, {len(diff.step_diffs)} total")
    if changed_steps:
        lines.append("  Changed steps:")
        for s in changed_steps:
            lines.append(
                f"    {s.step_name}: {s.status_a or '(absent)'} -> {s.status_b or '(absent)'}"
            )
    lines.append("")

    # --- Asset summary ---
    added = [a for a in diff.asset_diffs if a.category == "added"]
    removed = [a for a in diff.asset_diffs if a.category == "removed"]
    changed = [a for a in diff.asset_diffs if a.category == "changed"]
    unchanged = [a for a in diff.asset_diffs if a.category == "unchanged"]

    lines.append(
        f"Assets: {len(added)} added, {len(removed)} removed, "
        f"{len(changed)} changed, {len(unchanged)} unchanged"
    )

    if added:
        lines.append("  Added assets:")
        for a in added:
            lines.append(f"    + {a.asset_name}  (hash: {a.hash_b or 'none'})")
    if removed:
        lines.append("  Removed assets:")
        for a in removed:
            lines.append(f"    - {a.asset_name}  (hash: {a.hash_a or 'none'})")
    if changed:
        lines.append("  Changed assets:")
        for a in changed:
            lines.append(f"    ~ {a.asset_name}")
            lines.append(f"        hash: {a.hash_a or 'none'} -> {a.hash_b or 'none'}")
            if a.size_a is not None or a.size_b is not None:
                lines.append(f"        size: {a.size_a or 'none'} -> {a.size_b or 'none'}")
            if a.format_a != a.format_b:
                lines.append(f"        format: {a.format_a or 'none'} -> {a.format_b or 'none'}")
    if unchanged:
        lines.append("  Unchanged assets:")
        for a in unchanged:
            lines.append(f"    = {a.asset_name}  (hash: {a.hash_a or 'none'})")
    lines.append("")

    # --- Validation diff ---
    val_changed = [v for v in diff.validation_diffs if v.passed_a != v.passed_b]
    lines.append(f"Validations: {len(val_changed)} changed, {len(diff.validation_diffs)} total")
    if val_changed:
        lines.append("  Changed validations:")
        for v in val_changed:
            label_a = _val_label(v.passed_a)
            label_b = _val_label(v.passed_b)
            lines.append(f"    {v.target_name} (source: {v.source}): {label_a} -> {label_b}")
            if v.summary_a:
                lines.append(f"        run A: {v.summary_a}")
            if v.summary_b:
                lines.append(f"        run B: {v.summary_b}")

    return "\n".join(lines)


def _val_label(passed: bool | None) -> str:
    """Return a human-readable label for a validation pass/fail/absent state."""
    if passed is None:
        return "(none)"
    return "PASS" if passed else "FAIL"
