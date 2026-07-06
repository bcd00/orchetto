"""Validation core – runner, persistence, and inspection helpers.

This module implements the Phase 14 validation framework.  It provides:

* :class:`ValidationBatch` – results of running one or more validators
  against a single target (an external asset or a step output).
* :func:`run_validators` – run a sequence of validators against a target
  path and return a :class:`ValidationBatch`.
* :func:`persist_validation_results` – write a batch to the run's
  ``validations/`` directory as JSON.
* :func:`load_validation_results` – read all validation batches for a run.
* :func:`summarize_validations` – produce a human-readable pass/fail summary.

The :class:`~orchetto.model.validation.Validator` protocol and
:class:`~orchetto.model.validation.ValidationResult` dataclass are defined
in :mod:`orchetto.model.validation`.
"""

from __future__ import annotations

import dataclasses
import logging
from pathlib import Path
from typing import Any

from orchetto.model.validation import FAIL, PASS, WARN, ValidationResult, Validator
from orchetto.storage.paths import StoragePaths, normalize_asset_name, utc_now_iso
from orchetto.storage.runs import read_json, write_json_atomic

logger = logging.getLogger(__name__)

__all__ = [
    "ValidationBatch",
    "load_validation_results",
    "persist_validation_results",
    "run_validators",
    "summarize_validations",
]


# ---------------------------------------------------------------------------
# ValidationBatch
# ---------------------------------------------------------------------------


@dataclasses.dataclass
class ValidationBatch:
    """Results of running one or more validators against a single target.

    Attributes:
        target_name: Logical asset name that was validated.
        target_path: Physical path string that validators received.
        source: Origin of the target – ``"external"`` or a step name.
        results: List of :class:`ValidationResult` instances.
        timestamp: ISO-8601 timestamp when validation was performed.
    """

    target_name: str
    target_path: str
    source: str
    results: list[ValidationResult] = dataclasses.field(default_factory=list)
    timestamp: str = ""

    @property
    def passed(self) -> bool:
        """``True`` if no validator in this batch returned ``fail``."""
        return all(r.status != FAIL for r in self.results)

    @property
    def failed(self) -> bool:
        """``True`` if at least one validator in this batch returned ``fail``."""
        return any(r.status == FAIL for r in self.results)


# ---------------------------------------------------------------------------
# Runner
# ---------------------------------------------------------------------------


def run_validators(
    validators: tuple[Validator, ...] | list[Validator],
    target_path: str | Path,
    target_name: str,
    source: str,
) -> ValidationBatch:
    """Run a sequence of validators against *target_path*.

    Each validator's :meth:`~orchetto.model.validation.Validator.validate`
    method is called with *target_path* (as a string).  Exceptions raised
    by individual validators are caught and converted to ``fail`` results
    so that one broken validator does not abort the entire batch.

    Args:
        validators: Validators to run.
        target_path: Physical path to the artefact file/directory.
        target_name: Logical asset name being validated.
        source: Origin – ``"external"`` or the producing step name.

    Returns:
        A :class:`ValidationBatch` containing all results.
    """
    path_str = str(target_path)
    results: list[ValidationResult] = []
    for v in validators:
        try:
            result = v.validate(path_str)
        except Exception as exc:
            result = ValidationResult(
                status=FAIL,
                validator_name=getattr(v, "name", "unknown"),
                summary=f"Validator raised an exception: {exc}",
                details={"error_type": type(exc).__name__},
            )
            logger.warning(
                "Validator %s raised an exception while validating %s: %s",
                getattr(v, "name", "unknown"),
                target_name,
                exc,
            )
        results.append(result)
    return ValidationBatch(
        target_name=target_name,
        target_path=path_str,
        source=source,
        results=results,
        timestamp=utc_now_iso(),
    )


# ---------------------------------------------------------------------------
# Persistence
# ---------------------------------------------------------------------------


def persist_validation_results(
    paths: StoragePaths,
    run_id: str,
    batch: ValidationBatch,
) -> Path:
    """Persist a :class:`ValidationBatch` to the run's validations directory.

    The file is written to
    ``.orchetto/runs/<run_id>/validations/<source>__<target_name>.json``
    and contains the serialized batch.

    Args:
        paths: :class:`StoragePaths` instance.
        run_id: Run identifier.
        batch: The validation batch to persist.

    Returns:
        The path to the written JSON file.
    """
    validations_dir = paths.validations_dir(run_id)
    validations_dir.mkdir(parents=True, exist_ok=True)

    filename = (
        f"{normalize_asset_name(batch.source)}__{normalize_asset_name(batch.target_name)}.json"
    )
    path = validations_dir / filename
    write_json_atomic(path, _batch_to_dict(batch))
    return path


def load_validation_results(
    paths: StoragePaths,
    run_id: str,
) -> list[dict[str, Any]]:
    """Load all validation result files for a run.

    Reads every ``*.json`` file in the run's validations directory and
    returns a list of batch dicts sorted by target name.

    Args:
        paths: :class:`StoragePaths` instance.
        run_id: Run identifier.

    Returns:
        A list of validation batch dicts, each containing ``target_name``,
        ``target_path``, ``source``, ``timestamp``, and ``results``.
    """
    validations_dir = paths.validations_dir(run_id)
    if not validations_dir.exists():
        return []

    batches: list[dict[str, Any]] = []
    for json_file in sorted(validations_dir.glob("*.json")):
        try:
            data = read_json(json_file)
            if isinstance(data, dict):
                batches.append(data)
        except Exception:
            logger.warning("Skipping unreadable validation file: %s", json_file)
            continue

    batches.sort(key=lambda b: b.get("target_name", ""))
    return batches


# ---------------------------------------------------------------------------
# Summary
# ---------------------------------------------------------------------------


def summarize_validations(batches: list[dict[str, Any]]) -> str:
    """Produce a human-readable summary of validation results.

    Args:
        batches: List of validation batch dicts (as produced by
            :func:`load_validation_results`).

    Returns:
        A multi-line string summarizing pass/fail validators per target.
    """
    if not batches:
        return "No validation results."

    lines: list[str] = []
    total_pass = 0
    total_fail = 0
    total_warn = 0

    for batch in batches:
        target = batch.get("target_name", "?")
        source = batch.get("source", "?")
        results = batch.get("results", [])
        passed = sum(1 for r in results if r.get("status") == PASS)
        failed = sum(1 for r in results if r.get("status") == FAIL)
        warned = sum(1 for r in results if r.get("status") == WARN)
        total_pass += passed
        total_fail += failed
        total_warn += warned

        status_icon = "PASS" if failed == 0 else "FAIL"
        lines.append(f"  [{status_icon}] {target} (source: {source})")
        for r in results:
            vname = r.get("validator_name", "?")
            status = r.get("status", "?")
            summary = r.get("summary", "")
            icon = {PASS: "+", FAIL: "x", WARN: "!"}.get(status, "?")
            lines.append(f"      {icon} {vname}: {summary}")

    header = f"Validation: {total_pass} passed, {total_fail} failed, {total_warn} warned"
    return header + "\n" + "\n".join(lines)


# ---------------------------------------------------------------------------
# Internal serialization helpers
# ---------------------------------------------------------------------------


def _batch_to_dict(batch: ValidationBatch) -> dict[str, Any]:
    """Serialize a :class:`ValidationBatch` to a plain dict."""
    return {
        "target_name": batch.target_name,
        "target_path": batch.target_path,
        "source": batch.source,
        "timestamp": batch.timestamp,
        "results": [dataclasses.asdict(r) for r in batch.results],
    }
