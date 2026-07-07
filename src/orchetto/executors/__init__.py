"""Step executors – run step sources in isolated subprocesses.

Each executor knows how to run a specific step *kind* (Python, Bash,
Notebook, …) in an isolated subprocess or kernel, capturing stdout/stderr
and streaming it to the console and a per-step log file.

Public API:

* :class:`ExecutorResult` – outcome of a single step execution.
* :class:`StepExecutor` – abstract base class / protocol for executors.
* :class:`PythonStepExecutor` – executes ``python`` steps with
  ``source`` mode.
* :class:`BashStepExecutor` – executes ``bash`` steps.
* :class:`NotebookStepExecutor` – executes ``notebook`` steps
  (``.ipynb`` and Jupytext text formats) in a fresh kernel.
* :class:`SqlStepExecutor` – executes ``sql`` steps against DuckDB or
  SQLite.
"""

from __future__ import annotations

from orchetto.executors.base import ExecutorResult, StepExecutor
from orchetto.executors.bash import BashStepExecutor
from orchetto.executors.notebook import NotebookStepExecutor
from orchetto.executors.python_step import PythonStepExecutor
from orchetto.executors.sql import SqlStepExecutor

__all__ = [
    "BashStepExecutor",
    "ExecutorResult",
    "NotebookStepExecutor",
    "PythonStepExecutor",
    "SqlStepExecutor",
    "StepExecutor",
]
