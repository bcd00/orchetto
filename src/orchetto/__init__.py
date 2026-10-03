"""orchetto: a local-first notebook-native pipeline runner."""

from importlib.metadata import PackageNotFoundError
from importlib.metadata import version as _package_version

from orchetto.api import (
    ParamDef,
    Pipeline,
    asset,
    bash,
    external,
    notebook,
    param,
    python_step,
    sql,
)

try:
    __version__ = _package_version("orchetto")
except PackageNotFoundError:  # pragma: no cover - bare checkout without install
    __version__ = "0.0.0.dev0"

__all__ = [
    "ParamDef",
    "Pipeline",
    "asset",
    "bash",
    "external",
    "notebook",
    "param",
    "python_step",
    "sql",
]
