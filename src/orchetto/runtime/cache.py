"""Step execution cache – fingerprint computation and cache record persistence.

This module implements Phase 23 of the plan.  It provides:

* :func:`compute_step_fingerprint` – deterministic hash of a step's source,
  params, and upstream artefact hashes.
* :class:`StepCacheRecord` – persisted cache record mapping a fingerprint to
  the run that produced it.
* :func:`save_cache_record` / :func:`load_cache_record` – persist and load
  cache records under ``.orchetto/cache/<step_name>.json``.
* :func:`make_cache_check` – build a stateful
  :data:`~orchetto.runtime.planner.CacheCheck` callback that compares
  current fingerprints against persisted records, propagating cache misses
  to downstream steps.

Fingerprint design
------------------

The fingerprint is a SHA-256 hex digest combining four components:

1. **Step source hash** – SHA-256 of the source file content (for
   ``source``-based steps) or the command/callable string.
2. **Params hash** – SHA-256 of the JSON-serialised params declared by the
   step (filtered to keys in ``step.params``).
3. **Validator hash** – SHA-256 of the JSON-serialised output validators
   declared by the step, so that adding or modifying a validator
   invalidates the cache.
4. **Upstream artefact hash** – SHA-256 of the sorted concatenation of
   per-input asset hashes.  For produced assets, the ``ArtefactRecord.hash``
   field is used.  For external assets, a streaming SHA-256 of the file
   content is computed.

Cache-miss propagation
----------------------

Because the planner processes steps in topological order,
:func:`make_cache_check` returns a *stateful* callback.  When a step is a
cache miss, all of its downstream steps are automatically cache misses too
– their inputs will change because the upstream step is being re-executed.
This avoids the need to compute fingerprints for artefacts that do not yet
exist.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, cast

from orchetto.graph.builder import StepGraph
from orchetto.model.defs import PipelineDef, StepDef
from orchetto.storage.artefacts import get_latest_artefact
from orchetto.storage.paths import StoragePaths, normalize_asset_name
from orchetto.storage.runs import read_json, write_json_atomic

__all__ = [
    "StepCacheRecord",
    "compute_step_fingerprint",
    "load_cache_record",
    "make_cache_check",
    "make_input_check",
    "save_cache_record",
]

# Chunk size for streaming file hashes.
_HASH_CHUNK = 65536

# Suffix length for cache file name hash.
_CACHE_HASH_LEN = 8


@dataclass
class StepCacheRecord:
    """Persisted cache record for a single step.

    Attributes:
        step_name: Name of the step.
        fingerprint: Fingerprint at the time of execution.
        run_id: Run that produced the cached result.
        output_artefacts: Mapping of output asset name to the run id
            that produced the cached version (for future reference /
            diffing).
        created_at: ISO-8601 timestamp when the record was saved.
    """

    step_name: str
    fingerprint: str
    run_id: str
    output_artefacts: dict[str, str] = field(default_factory=dict)
    created_at: str = ""


# ---------------------------------------------------------------------------
# Fingerprint computation
# ---------------------------------------------------------------------------


def compute_step_fingerprint(
    step: StepDef,
    params: dict[str, Any],
    paths: StoragePaths,
    external_map: dict[str, str],
) -> str | None:
    """Compute a deterministic fingerprint for *step*.

    The fingerprint is a SHA-256 hex digest combining:

    - step source hash (file content or command/callable string)
    - params hash (only params declared by the step)
    - validator hash (output validators declared by the step)
    - upstream artefact hashes (content hash from ``ArtefactRecord`` for
      produced assets, file content hash for external assets)
    - connection string (for SQL steps, so changing the database
      connection invalidates the cache)

    Args:
        step: The step definition.
        params: Run-level parameter overrides.
        paths: Storage paths for the workspace.
        external_map: Mapping of external asset name to URI.

    Returns:
        A hex digest string, or ``None`` if the fingerprint cannot be
        computed (e.g., an external asset file is missing or a produced
        asset has no registered version).
    """
    source_hash = _compute_source_hash(step, paths)
    if source_hash is None:
        return None
    params_hash = _compute_params_hash(step, params)
    validator_hash = _compute_validator_hash(step)
    upstream_hash = _compute_upstream_hash(step, paths, external_map)
    if upstream_hash is None:
        return None
    combined = (
        f"{source_hash}:{params_hash}:{validator_hash}:{upstream_hash}:{step.connection or ''}"
    )
    return hashlib.sha256(combined.encode()).hexdigest()


def _compute_source_hash(step: StepDef, paths: StoragePaths) -> str | None:
    """Compute a hash of the step's source code or command.

    Returns ``None`` if the source file cannot be read, making the step
    uncacheable (consistent with how missing upstream artefacts are
    handled).
    """
    if step.source:
        src_path = Path(step.source)
        if not src_path.is_absolute():
            src_path = paths.workspace_root / src_path
        try:
            h = hashlib.sha256()
            with open(src_path, "rb") as f:
                while True:
                    chunk = f.read(_HASH_CHUNK)
                    if not chunk:
                        break
                    h.update(chunk)
            return h.hexdigest()
        except OSError:
            return None

    if step.command:
        return hashlib.sha256(step.command.encode()).hexdigest()

    if step.callable:
        return hashlib.sha256(step.callable.encode()).hexdigest()

    return hashlib.sha256(b"").hexdigest()


def _compute_params_hash(step: StepDef, run_params: dict[str, Any]) -> str:
    """Compute a hash of the params relevant to *step*.

    Only params declared in ``step.params`` are included, so changing an
    unrelated param does not invalidate this step's cache.
    """
    relevant: dict[str, Any] = {}
    for key in step.params:
        if key in run_params:
            relevant[key] = run_params[key]
    return hashlib.sha256(json.dumps(relevant, sort_keys=True, default=str).encode()).hexdigest()


def _compute_validator_hash(step: StepDef) -> str:
    """Compute a hash of the step's output validators.

    Validators are frozen dataclasses implementing the ``Validator``
    protocol.  We serialise each validator via ``dataclasses.asdict`` and
    hash the JSON representation so that adding, removing, or modifying a
    validator invalidates the cache.
    """
    parts: list[str] = []
    for port, validators in sorted(step.validators.items()):
        for validator in validators:
            if dataclasses.is_dataclass(validator):
                v_dict = dataclasses.asdict(cast(Any, validator))
                v_dict["_class"] = type(validator).__name__
                parts.append(f"{port}:{json.dumps(v_dict, sort_keys=True, default=str)}")
            else:
                # Not a dataclass – fall back to class name + name attr.
                parts.append(f"{port}:{type(validator).__name__}:{getattr(validator, 'name', '')}")
    combined = "|".join(sorted(parts))
    return hashlib.sha256(combined.encode()).hexdigest()


def _compute_upstream_hash(
    step: StepDef,
    paths: StoragePaths,
    external_map: dict[str, str],
) -> str | None:
    """Compute a hash of upstream artefact content.

    For produced assets, uses the ``hash`` field from the latest
    ``ArtefactRecord``.  For external assets, computes a streaming
    SHA-256 of the file content.

    Returns ``None`` if any external asset file is missing or any
    produced asset has no registered version.
    """
    seen: set[str] = set()
    parts: list[str] = []
    for _port, asset_name in step.inputs.items():
        if asset_name in seen:
            continue
        seen.add(asset_name)

        if asset_name in external_map:
            uri = external_map[asset_name]
            p = Path(uri)
            if not p.is_absolute():
                p = paths.workspace_root / p
            try:
                h = hashlib.sha256()
                with open(p, "rb") as f:
                    while True:
                        chunk = f.read(_HASH_CHUNK)
                        if not chunk:
                            break
                        h.update(chunk)
                parts.append(f"{asset_name}:{h.hexdigest()}")
            except OSError:
                return None
        else:
            record = get_latest_artefact(paths, asset_name)
            if record is None:
                return None
            # MVP limitation: when an ArtefactRecord has hash=None (e.g. when
            # artefacts are registered directly without computing a content
            # hash), we fall back to run_id.  This is safe – run_id changes
            # every run, so downstream steps will always be cache misses –
            # but suboptimal.  In the edge case where the same run_id is
            # reused with different content, it could produce a false hit.
            # Fixing this requires ensuring all ArtefactRecords have content
            # hashes, which is beyond the MVP scope.
            artefact_hash = record.hash or record.run_id
            parts.append(f"{asset_name}:{artefact_hash}")

    combined = "|".join(sorted(parts))
    return hashlib.sha256(combined.encode()).hexdigest()


# ---------------------------------------------------------------------------
# Cache record persistence
# ---------------------------------------------------------------------------


def _cache_file(paths: StoragePaths, step_name: str) -> Path:
    """Return the path to the cache record file for *step_name*.

    A short hash suffix is appended to prevent collisions between step
    names that normalise to the same filename (e.g. ``step:a`` and
    ``step_a``).
    """
    name_hash = hashlib.sha256(step_name.encode()).hexdigest()[:_CACHE_HASH_LEN]
    return paths.cache_dir / f"{normalize_asset_name(step_name)}_{name_hash}.json"


def save_cache_record(paths: StoragePaths, record: StepCacheRecord) -> Path:
    """Persist a :class:`StepCacheRecord` to ``.orchetto/cache/<step_name>.json``.

    Args:
        paths: :class:`StoragePaths` instance.
        record: The cache record to persist.

    Returns:
        The path to the written file.
    """
    path = _cache_file(paths, record.step_name)
    path.parent.mkdir(parents=True, exist_ok=True)
    write_json_atomic(path, _record_to_dict(record))
    return path


def load_cache_record(paths: StoragePaths, step_name: str) -> StepCacheRecord | None:
    """Load a :class:`StepCacheRecord` from disk.

    Args:
        paths: :class:`StoragePaths` instance.
        step_name: Name of the step whose cache record to load.

    Returns:
        The cache record, or ``None`` if no record exists or it is
        unreadable.
    """
    path = _cache_file(paths, step_name)
    if not path.exists():
        return None
    try:
        data = read_json(path)
    except Exception:
        return None
    if not isinstance(data, dict):
        return None
    return _record_from_dict(data)


# ---------------------------------------------------------------------------
# Cache check callback
# ---------------------------------------------------------------------------


def make_cache_check(
    paths: StoragePaths,
    pipeline_def: PipelineDef,
    step_graph: StepGraph,
    params: dict[str, Any],
) -> Callable[[str], bool]:
    """Build a stateful cache-check callback for :func:`plan_execution`.

    The callback processes steps in topological order (as the planner
    does) and propagates cache misses downstream: if any upstream step
    is a cache miss, the downstream step is also a cache miss.

    Args:
        paths: Storage paths for the workspace.
        pipeline_def: The pipeline definition (used to look up step
            definitions and external asset URIs).
        step_graph: The validated step graph (used for dependency
            information).
        params: Run-level parameter overrides.

    Returns:
        A callable ``(step_name) -> bool`` suitable as the
        ``cache_check`` parameter to :func:`plan_execution`.
    """
    step_map: dict[str, StepDef] = {s.name: s for s in pipeline_def.steps}
    external_map: dict[str, str] = {a.name: a.uri for a in pipeline_def.external_assets}
    deps = step_graph.deps
    cache_misses: set[str] = set()

    def cache_check(step_name: str) -> bool:
        # If any upstream step is a cache miss, this step is too.
        upstream = deps.get(step_name, set())
        if upstream & cache_misses:
            cache_misses.add(step_name)
            return False

        step = step_map.get(step_name)
        if step is None:
            cache_misses.add(step_name)
            return False

        fingerprint = compute_step_fingerprint(step, params, paths, external_map)
        if fingerprint is None:
            cache_misses.add(step_name)
            return False

        record = load_cache_record(paths, step_name)
        if record is None or record.fingerprint != fingerprint:
            cache_misses.add(step_name)
            return False

        return True

    return cache_check


def make_input_check(
    paths: StoragePaths,
    pipeline_def: PipelineDef,
) -> Callable[[str], bool]:
    """Build an input-check callback for exclusive-mode planning.

    The callback verifies that every declared input asset for a step
    resolves to an existing version:

    * **External assets** – the file at the asset's URI (resolved
      relative to the workspace root) must exist on disk.
    * **Produced assets** – a registered artefact version must exist
      (via :func:`~orchetto.storage.artefacts.get_latest_artefact`).

    Args:
        paths: Storage paths for the workspace.
        pipeline_def: The pipeline definition (used to look up step
            definitions and external asset URIs).

    Returns:
        A callable ``(step_name) -> bool`` suitable as the
        ``input_check`` parameter to :func:`plan_execution`.
    """
    step_map: dict[str, StepDef] = {s.name: s for s in pipeline_def.steps}
    external_map: dict[str, str] = {a.name: a.uri for a in pipeline_def.external_assets}

    def input_check(step_name: str) -> bool:
        step = step_map.get(step_name)
        if step is None:
            return False

        for _port, asset_name in step.inputs.items():
            if asset_name in external_map:
                p = Path(external_map[asset_name])
                if not p.is_absolute():
                    p = paths.workspace_root / p
                if not p.exists():
                    return False
            else:
                record = get_latest_artefact(paths, asset_name)
                if record is None or not Path(record.path).exists():
                    return False
        return True

    return input_check


# ---------------------------------------------------------------------------
# Serialization helpers
# ---------------------------------------------------------------------------


def _record_to_dict(record: StepCacheRecord) -> dict[str, Any]:
    """Serialize a :class:`StepCacheRecord` to a plain dict."""
    return dataclasses.asdict(record)


def _record_from_dict(data: dict[str, Any]) -> StepCacheRecord:
    """Construct a :class:`StepCacheRecord` from a dict, ignoring unknown keys."""
    field_names = {f.name for f in dataclasses.fields(StepCacheRecord)}
    filtered = {k: v for k, v in data.items() if k in field_names}
    return StepCacheRecord(**filtered)
