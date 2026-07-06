"""Artefact record model.

An :class:`ArtifactRecord` represents a single physical materialization of a
logical asset for a specific run.  Like :class:`~orchetto.model.run.RunRecord`,
this dataclass is mutable so that fields such as ``hash`` and ``size_bytes``
can be populated after the artefact is written to disk.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class ArtefactRecord:
    """A versioned materialization of an asset.

    Attributes:
        asset_name: Logical asset name (e.g. ``customers.cleaned``).
        run_id: Run that produced this artefact.
        producer_step: Name of the step that produced it.
        path: Physical path or URI to the artefact data.
        format: Format hint (``parquet``, ``ipynb``, ...).
        hash: Content hash (e.g. SHA-256 hex digest).
        size_bytes: Size of the artefact payload in bytes.
        created_at: ISO-8601 timestamp.
        metadata: Free-form metadata dict.
        files: List of per-file metadata dicts (path, format, hash,
            size_bytes) when an artefact consists of multiple files.
            Empty for single-file artefacts.
    """

    asset_name: str
    run_id: str
    producer_step: str
    path: str
    format: str | None = None
    hash: str | None = None
    size_bytes: int | None = None
    created_at: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)
    files: list[dict[str, Any]] = field(default_factory=list)
