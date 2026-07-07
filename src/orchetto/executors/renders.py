"""Notebook render — convert executed notebooks to HTML/PDF and register as artefacts.

This module implements Phase 27 (notebook renderers) of the plan.  It is
called by the execution engine after a notebook step succeeds.  For each
format listed in ``step.renders``, it:

1. Converts the executed notebook to the requested format (``ipynb``,
   ``html``, ``pdf``).
2. Registers the rendered file as a normal artefact version in the
   artefact registry.

Rendering is decoupled from notebook execution: a render failure does not
cause the step to fail.  Instead, a ``render_failed`` event is emitted
and the step remains successful.  This aligns with the plan's
recommendation that "PDF is often much more brittle".
"""

from __future__ import annotations

import hashlib
import logging
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

from orchetto.model.artefact import ArtefactRecord
from orchetto.runtime.engine import _emit_event
from orchetto.storage.artefacts import create_artefact_version_dir, register_artefact
from orchetto.storage.paths import StoragePaths, utc_now_iso

logger = logging.getLogger(__name__)

__all__ = ["render_notebook"]

_SUPPORTED_FORMATS = frozenset({"ipynb", "html", "pdf"})


def render_notebook(
    paths: StoragePaths,
    step_name: str,
    run_id: str,
    executed_nb_path: Path,
    renders: tuple[str, ...],
    *,
    on_event: Callable[[dict[str, Any]], None] | None = None,
) -> list[str]:
    """Render an executed notebook to requested formats and register as artefacts.

    For each format in *renders*, the executed notebook at
    *executed_nb_path* is converted and the result is registered as a
    normal artefact version with asset name ``<step_name>.<format>``.

    Render failures are non-fatal: a ``render_failed`` event is emitted
    and the step remains successful.

    Args:
        paths: :class:`StoragePaths` instance.
        step_name: Name of the notebook step.
        run_id: Current run ID.
        executed_nb_path: Path to the executed ``.ipynb`` file.
        renders: Tuple of render format names (e.g. ``("ipynb", "html")``).
        on_event: Optional callback for each event.

    Returns:
        List of registered asset names.
    """
    registered: list[str] = []

    for fmt in renders:
        if fmt not in _SUPPORTED_FORMATS:
            logger.warning("Unsupported render format %r for step %r, skipping", fmt, step_name)
            _emit_event(
                paths,
                run_id,
                on_event,
                {
                    "type": "render_failed",
                    "step": step_name,
                    "format": fmt,
                    "error": f"Unsupported render format {fmt!r}",
                },
            )
            continue

        asset_name = f"{step_name}.{fmt}"

        try:
            file_path = _render_and_register(
                paths, asset_name, run_id, step_name, executed_nb_path, fmt
            )
            registered.append(asset_name)
            _emit_event(
                paths,
                run_id,
                on_event,
                {
                    "type": "artefact_registered",
                    "step": step_name,
                    "asset": asset_name,
                    "path": str(file_path.parent),
                    "render": fmt,
                },
            )
        except Exception as exc:
            logger.warning("Render %r for step %r failed: %s", fmt, step_name, exc)
            _emit_event(
                paths,
                run_id,
                on_event,
                {
                    "type": "render_failed",
                    "step": step_name,
                    "format": fmt,
                    "error": str(exc),
                },
            )

    return registered


# ---------------------------------------------------------------------------
# Internal: render and register
# ---------------------------------------------------------------------------


def _render_and_register(
    paths: StoragePaths,
    asset_name: str,
    run_id: str,
    step_name: str,
    nb_path: Path,
    fmt: str,
) -> Path:
    """Render notebook to *fmt* and register as an artefact.

    Returns the path to the rendered file in the artefact version directory.
    """
    version_dir = create_artefact_version_dir(paths, asset_name, run_id)
    out_path = version_dir / f"data.{fmt}"

    if fmt == "ipynb":
        shutil.copy2(nb_path, out_path)
    elif fmt == "html":
        _convert_html(nb_path, out_path)
    elif fmt == "pdf":
        _convert_pdf(nb_path, out_path)

    # Compute hash and size for the artefact record.
    h = hashlib.sha256()
    size = 0
    with open(out_path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
            size += len(chunk)

    record = ArtefactRecord(
        asset_name=asset_name,
        run_id=run_id,
        producer_step=step_name,
        path=str(out_path),
        format=fmt,
        hash=f"sha256:{h.hexdigest()}",
        size_bytes=size,
        created_at=utc_now_iso(),
        metadata={"render": True},
    )
    register_artefact(paths, record)
    return out_path


# ---------------------------------------------------------------------------
# Internal: format-specific converters
# ---------------------------------------------------------------------------


def _convert_html(nb_path: Path, out_path: Path) -> None:
    """Convert notebook to HTML using nbconvert."""
    try:
        from nbconvert import HTMLExporter
    except ImportError:
        raise ImportError(
            "nbconvert is required for HTML rendering. Install with: pip install nbconvert"
        ) from None

    exporter = HTMLExporter()
    body, _ = exporter.from_filename(str(nb_path))
    out_path.write_text(body, encoding="utf-8")


def _convert_pdf(nb_path: Path, out_path: Path) -> None:
    """Convert notebook to PDF using nbconvert.

    PDF export requires LaTeX (texlive/xelatex) to be installed on the
    system.  This is intentionally brittle — callers should handle
    failures gracefully.
    """
    try:
        from nbconvert import PDFExporter
    except ImportError:
        raise ImportError(
            "nbconvert is required for PDF rendering. Install with: pip install nbconvert"
        ) from None

    exporter = PDFExporter()
    body, _ = exporter.from_filename(str(nb_path))
    # PDFExporter.from_filename returns (bytes, dict) at runtime, but
    # nbconvert's type stubs declare the return type as str.  The stubs
    # are incorrect for PDFExporter — body is bytes read from the
    # generated PDF file.
    out_path.write_bytes(body)  # ty: ignore[invalid-argument-type]
