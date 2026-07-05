"""Workspace root detection and ``.orchetto/`` path helpers.

This module is the foundation of the storage layer.  It provides:

* :func:`detect_workspace_root` – walk up from a starting directory to find
  the project root (identified by a ``.orchetto/`` directory or a standard
  project marker file).
* :class:`StoragePaths` – a frozen dataclass that derives every well-known
  path in the ``.orchetto/`` layout from a single ``workspace_root``.
* :func:`setup_storage` – convenience that detects the workspace root,
  creates the ``.orchetto/`` structure, and returns a :class:`StoragePaths`.

The directory layout follows the architecture document::

    .orchetto/
      runs/
        <run_id>/
          run.json
          events.jsonl
          logs/
          executed/
          render/
          validations/
          artefacts/
      artefacts/
        <asset_name>/
          versions/
            <run_id>/
              metadata.json
          aliases/
      cache/
      indexes/
        runs.json
        assets.json
      pids/
        <run_id>.pid
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

ORCHETTO_DIR_NAME = ".orchetto"

# Files/dirs that indicate a workspace root when ``.orchetto/`` is absent.
_WORKSPACE_MARKERS: tuple[str, ...] = ("pyproject.toml", ".git", "setup.py", "setup.cfg")

# Characters that are unsafe in filesystem path components.
_UNSAFE_CHARS = '/\\:*?"<>|' + "\x00"


def normalize_asset_name(name: str) -> str:
    """Normalize a logical asset name into a filesystem-safe path component.

    Replaces path separators and other characters that are invalid in
    filesystem directory names (``/ \\ : * ? " < > |`` and null) with
    underscores.  Already-safe names (e.g. ``customers.cleaned``) are
    returned unchanged.

    Args:
        name: Logical asset name.

    Returns:
        A filesystem-safe string suitable for use as a directory name.
    """
    result = name
    for ch in _UNSAFE_CHARS:
        result = result.replace(ch, "_")
    return result


def utc_now_iso() -> str:
    """Return the current UTC time as an ISO-8601 string.

    Microseconds are always included (even when zero) so that timestamps
    have a fixed-width format and sort correctly under lexicographic
    comparison.
    """
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def detect_workspace_root(start: Path | None = None) -> Path:
    """Walk up from *start* to find the workspace root.

    A workspace root is identified by the presence of a ``.orchetto/``
    directory or one of the standard project marker files
    (``pyproject.toml``, ``.git``, …).  If none is found, *start* (or the
    current working directory) is returned as a fallback.

    Args:
        start: Starting directory or file path.  Defaults to ``Path.cwd()``.

    Returns:
        The resolved workspace root directory.
    """
    if start is None:
        start = Path.cwd()
    start = Path(start)
    if start.is_file():
        start = start.parent
    start = start.resolve()

    current = start
    while True:
        if (current / ORCHETTO_DIR_NAME).is_dir():
            return current
        if any((current / marker).exists() for marker in _WORKSPACE_MARKERS):
            return current
        if current == current.parent:
            return start
        current = current.parent


@dataclass(frozen=True)
class StoragePaths:
    """Path helpers for the ``.orchetto/`` storage layout.

    All paths are derived from ``workspace_root``.  The dataclass is frozen
    so it can be safely shared across components.

    Attributes:
        workspace_root: Resolved project root directory.
    """

    workspace_root: Path

    def __post_init__(self) -> None:
        root = Path(self.workspace_root).resolve()
        object.__setattr__(self, "workspace_root", root)

    # ------------------------------------------------------------------
    # Top-level directories
    # ------------------------------------------------------------------

    @property
    def pipeline_root(self) -> Path:
        """The ``.orchetto/`` directory – root of all pipeline state."""
        return self.workspace_root / ORCHETTO_DIR_NAME

    @property
    def runs_dir(self) -> Path:
        return self.pipeline_root / "runs"

    @property
    def artefacts_dir(self) -> Path:
        return self.pipeline_root / "artefacts"

    @property
    def cache_dir(self) -> Path:
        return self.pipeline_root / "cache"

    @property
    def indexes_dir(self) -> Path:
        return self.pipeline_root / "indexes"

    @property
    def pids_dir(self) -> Path:
        return self.pipeline_root / "pids"

    # ------------------------------------------------------------------
    # Run-scoped paths
    # ------------------------------------------------------------------

    def run_dir(self, run_id: str) -> Path:
        return self.runs_dir / run_id

    def run_record_file(self, run_id: str) -> Path:
        return self.run_dir(run_id) / "run.json"

    def events_file(self, run_id: str) -> Path:
        return self.run_dir(run_id) / "events.jsonl"

    def logs_dir(self, run_id: str) -> Path:
        return self.run_dir(run_id) / "logs"

    def executed_dir(self, run_id: str) -> Path:
        return self.run_dir(run_id) / "executed"

    def render_dir(self, run_id: str) -> Path:
        return self.run_dir(run_id) / "render"

    def validations_dir(self, run_id: str) -> Path:
        return self.run_dir(run_id) / "validations"

    def run_artefacts_dir(self, run_id: str) -> Path:
        return self.run_dir(run_id) / "artefacts"

    def context_dir(self, run_id: str) -> Path:
        return self.run_dir(run_id) / "context"

    # ------------------------------------------------------------------
    # Artefact paths
    # ------------------------------------------------------------------

    def artefact_dir(self, asset_name: str) -> Path:
        return self.artefacts_dir / normalize_asset_name(asset_name)

    def artefact_versions_dir(self, asset_name: str) -> Path:
        return self.artefact_dir(asset_name) / "versions"

    def artefact_version_dir(self, asset_name: str, run_id: str) -> Path:
        return self.artefact_versions_dir(asset_name) / run_id

    def artefact_metadata_file(self, asset_name: str, run_id: str) -> Path:
        return self.artefact_version_dir(asset_name, run_id) / "metadata.json"

    def artefact_aliases_dir(self, asset_name: str) -> Path:
        return self.artefact_dir(asset_name) / "aliases"

    # ------------------------------------------------------------------
    # Index files
    # ------------------------------------------------------------------

    @property
    def runs_index_file(self) -> Path:
        return self.indexes_dir / "runs.json"

    @property
    def assets_index_file(self) -> Path:
        return self.indexes_dir / "assets.json"

    # ------------------------------------------------------------------
    # PID file
    # ------------------------------------------------------------------

    def pid_file(self, run_id: str) -> Path:
        return self.pids_dir / f"{run_id}.pid"

    # ------------------------------------------------------------------
    # Setup
    # ------------------------------------------------------------------

    def setup(self) -> None:
        """Create the top-level ``.orchetto/`` directory structure."""
        _ensure_dirs(
            self.pipeline_root,
            self.runs_dir,
            self.artefacts_dir,
            self.cache_dir,
            self.indexes_dir,
            self.pids_dir,
        )


def setup_storage(workspace_root: Path | None = None) -> StoragePaths:
    """Detect workspace root, create ``.orchetto/``, return :class:`StoragePaths`.

    This is the primary entry point for initializing the storage layer.

    Args:
        workspace_root: Optional explicit workspace root.  If ``None``, the
            root is auto-detected from the current working directory.

    Returns:
        A :class:`StoragePaths` instance with the ``.orchetto/`` structure
        created on disk.
    """
    root = detect_workspace_root(workspace_root)
    paths = StoragePaths(root)
    paths.setup()
    return paths


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _ensure_dirs(*dirs: Path) -> None:
    """Create each directory in *dirs* with parents, ignoring existing ones."""
    for d in dirs:
        d.mkdir(parents=True, exist_ok=True)
