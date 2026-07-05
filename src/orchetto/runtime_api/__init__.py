"""Runtime API for executing steps.

This package is imported by user code running inside an orchetto step
execution (Python source, notebook, etc.).  It provides:

* :data:`ctx` – a lazy proxy to the current :class:`~orchetto.runtime.StepContext`.
* :func:`load` – read an upstream artefact by asset name.
* :func:`save` – write a value to an allocated output path and register it.
* :func:`input_path` – return the physical path for an input asset.
* :func:`output_path` – return the allocated physical path for an output asset.

The context is loaded from the ``ORCHETTO_CONTEXT_PATH`` environment
variable, which the parent process sets before launching the subprocess.
"""

from __future__ import annotations

from orchetto.runtime_api.api import ctx, input_path, load, output_path, save

__all__ = [
    "ctx",
    "input_path",
    "load",
    "output_path",
    "save",
]
