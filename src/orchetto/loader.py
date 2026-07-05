"""Pipeline loader – import a pipeline definition from a Python module.

This module is the bridge between user-authored pipeline definition files and
the internal :class:`~orchetto.model.defs.PipelineDef` model.

Supported lookup patterns (in order):

1. A module-level attribute named ``pipeline``.
2. A module-level attribute named ``pipe``.

The first attribute that is present wins.  The loaded object must be an
instance of :class:`~orchetto.model.defs.PipelineDef` (the public
:func:`~orchetto.api.Pipeline` constructor returns a ``PipelineDef`` directly).

Only normal Python import side effects are executed – the loader does not run
any pipeline steps or arbitrary code beyond importing the target module.

Currently supported module path forms:

* File system paths, e.g. ``path/to/pipeline_def.py`` or ``./pipeline_def.py``.
  The file is imported by path using :func:`importlib.util.spec_from_file_location`.

Dotted import paths (e.g. ``my_pkg.pipeline_def``) may be added later.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import ModuleType

from orchetto.errors import LoaderError
from orchetto.model.defs import PipelineDef

__all__ = ["load_pipeline_from_module", "PIPELINE_ATTR_NAMES"]


# Attribute names looked up on the imported module, in priority order.
PIPELINE_ATTR_NAMES: tuple[str, ...] = ("pipeline", "pipe")


def load_pipeline_from_module(module_path: str) -> PipelineDef:
    """Load a :class:`~orchetto.model.defs.PipelineDef` from a Python module.

    Args:
        module_path: Path to a Python file that defines a pipeline.  The module
            must expose either a ``pipeline`` or ``pipe`` module-level
            attribute holding a :class:`PipelineDef` instance.

    Returns:
        The loaded :class:`PipelineDef`.

    Raises:
        LoaderError: If the file cannot be found, the module cannot be
            imported, no pipeline attribute is present, or the attribute is
            not a :class:`PipelineDef`.
    """
    path = _resolve_module_file(module_path)
    module = _import_module_from_file(path)
    return _extract_pipeline(module, path)


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _resolve_module_file(module_path: str) -> Path:
    """Resolve ``module_path`` to an existing ``.py`` file."""
    raw = Path(module_path).expanduser()
    path = raw.resolve()

    if not path.exists():
        raise LoaderError(f"Pipeline module not found: {module_path!r} (resolved to {path!s}).")

    if not path.is_file():
        raise LoaderError(
            f"Pipeline module path is not a file: {module_path!r} (resolved to {path!s})."
        )

    if path.suffix != ".py":
        raise LoaderError(f"Pipeline module must be a Python file (got {module_path!r}).")

    return path


def _import_module_from_file(path: Path) -> ModuleType:
    """Import a Python file by path and return the loaded module."""
    module_name = f"_orchetto_pipeline_{path.stem}_{abs(hash(path))}"
    spec = importlib.util.spec_from_file_location(module_name, str(path))
    if spec is None or spec.loader is None:
        raise LoaderError(f"Could not build import spec for {path!s}.")

    module = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(module)
    except Exception as exc:  # noqa: BLE001 - re-wrapped as LoaderError
        raise LoaderError(
            f"Failed to import pipeline module {path!s}: {type(exc).__name__}: {exc}"
        ) from exc
    return module


def _extract_pipeline(module: ModuleType, path: Path) -> PipelineDef:
    """Find and validate the pipeline object on the imported module."""
    missing: list[str] = []
    for attr_name in PIPELINE_ATTR_NAMES:
        if hasattr(module, attr_name):
            candidate = getattr(module, attr_name)
            if not isinstance(candidate, PipelineDef):
                raise LoaderError(
                    f"Module {path!s} exposes {attr_name!r} but it is "
                    f"{type(candidate).__name__}, expected PipelineDef."
                )
            return candidate
        missing.append(attr_name)

    raise LoaderError(
        f"Module {path!s} does not define a pipeline. "
        f"Expected one of these module-level attributes: {missing}."
    )
