"""Runtime API implementation – user-facing functions for executing steps.

This module implements the Phase 10 runtime contract.  It is imported by
code running inside an orchetto step execution (Python source, notebook,
etc.) and provides :data:`ctx`, :func:`load`, :func:`save`,
:func:`input_path`, and :func:`output_path`.

The context is lazily loaded from the ``ORCHETTO_CONTEXT_PATH``
environment variable on first access.
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING, Any

from orchetto.errors import ExecutionError
from orchetto.model.artefact import ArtefactRecord
from orchetto.runtime.context import (
    ORCHETTO_CONTEXT_PATH_ENV,
    load_step_context_from_env,
)
from orchetto.storage.artefacts import register_artefact
from orchetto.storage.paths import StoragePaths, utc_now_iso

if TYPE_CHECKING:
    from orchetto.runtime.context import StepContext

__all__ = [
    "ctx",
    "input_path",
    "load",
    "output_path",
    "save",
]


# ---------------------------------------------------------------------------
# Lazy context proxy
# ---------------------------------------------------------------------------


class _CtxProxy:
    """Lazy proxy that loads :class:`StepContext` on first attribute access."""

    __slots__ = ("_cached",)

    def __init__(self) -> None:
        self._cached: Any = None

    def _resolve(self) -> StepContext:
        if self._cached is None:
            self._cached = load_step_context_from_env()
        return self._cached

    @property
    def run_id(self) -> str:
        return self._resolve().run_id

    @property
    def step_name(self) -> str:
        return self._resolve().step_name

    @property
    def params(self) -> dict[str, Any]:
        return self._resolve().params

    @property
    def inputs(self) -> dict[str, str]:
        return self._resolve().inputs

    @property
    def outputs(self) -> dict[str, str]:
        return self._resolve().outputs

    @property
    def orchetto_dir(self) -> str:
        return self._resolve().orchetto_dir

    @property
    def workspace_root(self) -> str:
        return self._resolve().workspace_root

    def __repr__(self) -> str:
        try:
            c = self._resolve()
            return f"StepContext(run_id={c.run_id!r}, step_name={c.step_name!r})"
        except Exception:
            return f"<StepContext unloaded ({ORCHETTO_CONTEXT_PATH_ENV} not set)>"

    def reset(self) -> None:
        """Clear the cached context, forcing a reload on next access.

        Useful for tests and future in-process execution modes that run
        multiple steps in a single process.
        """
        self._cached = None


ctx = _CtxProxy()


# ---------------------------------------------------------------------------
# Path helpers
# ---------------------------------------------------------------------------


def input_path(name: str) -> Path:
    """Return the physical path for an input asset.

    Args:
        name: Logical asset name declared as a step input.

    Returns:
        The :class:`Path` to the artefact on disk.

    Raises:
        ExecutionError: If *name* is not a declared input.
    """
    sc = ctx._resolve()  # type: ignore[attr-defined]
    if name not in sc.inputs:
        raise ExecutionError(
            f"No input asset named {name!r} in step {sc.step_name!r}; "
            f"available inputs: {', '.join(sorted(sc.inputs)) or '(none)'}"
        )
    return Path(sc.inputs[name])


def output_path(name: str) -> Path:
    """Return the allocated output directory for an output asset.

    The directory is the artefact version directory
    (``.orchetto/artefacts/<asset>/versions/<run_id>/``).  The caller
    may write any file(s) into it.  When using :func:`save`, the file
    name is determined automatically from the serialized format.

    Args:
        name: Logical asset name declared as a step output.

    Returns:
        The :class:`Path` to the output directory.

    Raises:
        ExecutionError: If *name* is not a declared output.
    """
    sc = ctx._resolve()  # type: ignore[attr-defined]
    if name not in sc.outputs:
        raise ExecutionError(
            f"No output asset named {name!r} in step {sc.step_name!r}; "
            f"available outputs: {', '.join(sorted(sc.outputs)) or '(none)'}"
        )
    return Path(sc.outputs[name])


# ---------------------------------------------------------------------------
# load()
# ---------------------------------------------------------------------------


def load(name: str) -> Any:
    """Read an upstream artefact by asset name.

    The format is auto-detected from the file extension:

    * ``.parquet`` – :func:`pandas.read_parquet` (requires pandas)
    * ``.csv`` – :func:`pandas.read_csv` (requires pandas)
    * ``.json`` – parsed as JSON
    * ``.txt`` – read as UTF-8 text
    * other – read as raw bytes

    Args:
        name: Logical asset name declared as a step input.

    Returns:
        The deserialized artefact content (type depends on format).

    Raises:
        ExecutionError: If *name* is not a declared input or the file
            cannot be read.
    """
    path = input_path(name)
    if not path.exists():
        raise ExecutionError(f"Input artefact file does not exist: {path}")
    try:
        return _read_artefact(path)
    except ExecutionError:
        raise
    except Exception as exc:
        raise ExecutionError(f"Failed to read artefact {name!r} from {path}: {exc}") from exc


def _read_artefact(path: Path) -> Any:
    """Read an artefact file, auto-detecting format from the extension."""
    ext = path.suffix.lower()
    if ext == ".json":
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    if ext == ".txt":
        return path.read_text(encoding="utf-8")
    if ext in (".parquet", ".csv"):
        try:
            import pandas as pd
        except ImportError:
            raise ExecutionError(
                f"Cannot read {ext} file {path}: pandas is not installed"
            ) from None
        if ext == ".parquet":
            return pd.read_parquet(path)
        return pd.read_csv(path)
    # Default: raw bytes.
    return path.read_bytes()


# ---------------------------------------------------------------------------
# save()
# ---------------------------------------------------------------------------


def save(
    name: str, value: Any, format: str | None = None, metadata: dict[str, Any] | None = None
) -> Path:
    """Write *value* to the allocated output path and register the artefact.

    Serialization is determined by the type of *value* and the *format*
    hint:

    * **pandas DataFrame** (if pandas is installed) – written as parquet
      (default) or csv.
    * **dict / list** – serialized as JSON.
    * **str** – written as UTF-8 text.
    * **bytes** – written as raw bytes.
    * Other types raise a clear :class:`~orchetto.errors.ExecutionError`
      asking the user to write to :func:`output_path` manually.

    Args:
        name: Logical asset name declared as a step output.
        value: The value to serialize and write.
        format: Optional format override (``"parquet"``, ``"csv"``,
            ``"json"``, ``"txt"``, ``"bin"``).  If ``None``, the format
            is inferred from the value type.
        metadata: Optional free-form metadata dict to attach to the
            artefact record.

    Returns:
        The :class:`Path` where the artefact was written.

    Raises:
        ExecutionError: If *name* is not a declared output, the value
            type is unsupported, or the file cannot be written.
    """
    sc = ctx._resolve()  # type: ignore[attr-defined]
    if name not in sc.outputs:
        raise ExecutionError(
            f"No output asset named {name!r} in step {sc.step_name!r}; "
            f"available outputs: {', '.join(sorted(sc.outputs)) or '(none)'}"
        )

    out_dir = Path(sc.outputs[name])
    out_dir.mkdir(parents=True, exist_ok=True)

    # Determine format and construct the file path.
    fmt = _infer_format(value, format)
    path = out_dir / f"data.{fmt}"

    # Clean up stale data.* files from a previous save with a different format.
    for stale in out_dir.glob("data.*"):
        if stale != path:
            stale.unlink(missing_ok=True)

    try:
        _serialize_value(value, path, fmt)
    except ExecutionError:
        raise
    except Exception as exc:
        raise ExecutionError(f"Failed to write artefact {name!r} to {path}: {exc}") from exc

    # Compute hash and size for the artefact record using streaming reads
    # to avoid doubling peak memory for large artefacts.
    h = hashlib.sha256()
    size = 0
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
            size += len(chunk)
    digest = h.hexdigest()

    record = ArtefactRecord(
        asset_name=name,
        run_id=sc.run_id,
        producer_step=sc.step_name,
        path=str(path),
        format=fmt,
        hash=f"sha256:{digest}",
        size_bytes=size,
        created_at=utc_now_iso(),
        metadata=dict(metadata) if metadata else {},
    )

    paths = StoragePaths(Path(sc.workspace_root))
    try:
        register_artefact(paths, record)
    except Exception as exc:
        # Registration failed — remove the data file and any metadata file
        # to avoid orphaned partial writes or corrupt state where metadata
        # references a non-existent data file.
        path.unlink(missing_ok=True)
        paths.artefact_metadata_file(name, sc.run_id).unlink(missing_ok=True)
        raise ExecutionError(f"Failed to register artefact {name!r}: {exc}") from exc
    return path


def _infer_format(value: Any, format_: str | None) -> str:
    """Determine the serialization format from *value* type or *format* hint."""
    if format_ is not None:
        return format_.lower()
    if _is_dataframe(value):
        return "parquet"
    if isinstance(value, (dict, list)):
        return "json"
    if isinstance(value, str):
        return "txt"
    if isinstance(value, (bytes, bytearray)):
        return "bin"
    raise ExecutionError(
        f"Cannot serialize value of type {type(value).__name__!r}. "
        f"Supported types: pandas.DataFrame, dict, list, str, bytes. "
        f"For other types, write to output_path() manually."
    )


def _serialize_value(value: Any, path: Path, fmt: str) -> None:
    """Serialize *value* to *path* using the given *format*.

    Writes to a temporary file in the same directory and atomically
    replaces the target, so a crash mid-serialization cannot leave a
    corrupt file on disk.

    Raises :class:`~orchetto.errors.ExecutionError` for type/format mismatches.
    """
    # Validate type/format compatibility before touching the filesystem.
    _check_value_format(value, fmt)

    # Write to a temp file in the same directory, then atomically replace.
    fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=f".tmp.{fmt}")
    tmp_path = Path(tmp)
    try:
        _write_value(value, tmp_path, fmt)
        os.close(fd)
        os.replace(tmp_path, path)
    except BaseException:
        # Clean up the temp file on any failure (including ExecutionError).
        try:
            os.close(fd)
        except OSError:
            pass
        tmp_path.unlink(missing_ok=True)
        raise


def _check_value_format(value: Any, fmt: str) -> None:
    """Validate that *value* is compatible with *fmt*, raising ExecutionError if not."""
    if fmt in ("parquet", "csv"):
        if not _is_dataframe(value):
            raise ExecutionError(
                f"Format {fmt!r} requires a pandas DataFrame, got {type(value).__name__!r}"
            )
    elif fmt == "json":
        if not isinstance(value, (dict, list)):
            raise ExecutionError(
                f"Format 'json' requires a dict or list, got {type(value).__name__!r}"
            )
    elif fmt == "txt":
        if not isinstance(value, str):
            raise ExecutionError(f"Format 'txt' requires a str, got {type(value).__name__!r}")
    elif fmt == "bin":
        if not isinstance(value, (bytes, bytearray)):
            raise ExecutionError(f"Format 'bin' requires bytes, got {type(value).__name__!r}")
    elif fmt not in ("parquet", "csv", "json", "txt", "bin"):
        raise ExecutionError(
            f"Unsupported format {fmt!r}.  Supported: parquet, csv, json, txt, bin."
        )


def _write_value(value: Any, path: Path, fmt: str) -> None:
    """Write *value* to *path* using the given *format* (no type checking)."""
    if fmt == "parquet":
        value.to_parquet(path, index=False)
    elif fmt == "csv":
        value.to_csv(path, index=False)
    elif fmt == "json":
        with open(path, "w", encoding="utf-8") as f:
            json.dump(value, f, indent=2, ensure_ascii=False)
            f.write("\n")
    elif fmt == "txt":
        path.write_text(value, encoding="utf-8")
    elif fmt == "bin":
        path.write_bytes(bytes(value))


def _is_dataframe(value: Any) -> bool:
    """Check if *value* is a pandas DataFrame."""
    try:
        import pandas as pd
    except ImportError:
        return False
    return isinstance(value, pd.DataFrame)
