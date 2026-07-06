"""Step executors – run step sources in isolated subprocesses.

This package implements Phase 11 of the plan.  Each executor knows how
to run a specific step *kind* (Python, Bash, …) in an isolated
subprocess, capturing stdout/stderr and streaming it to the console
and a per-step log file.

Public API:

* :class:`ExecutorResult` – outcome of a single step execution.
* :class:`StepExecutor` – abstract base class / protocol for executors.
* :class:`PythonStepExecutor` – executes ``python`` steps with
  ``source`` mode.
"""

from __future__ import annotations

from orchetto.executors.base import ExecutorResult, StepExecutor
from orchetto.executors.bash import BashStepExecutor
from orchetto.executors.notebook import NotebookStepExecutor
from orchetto.executors.python_step import PythonStepExecutor

__all__ = [
    "BashStepExecutor",
    "ExecutorResult",
    "NotebookStepExecutor",
    "PythonStepExecutor",
    "StepExecutor",
]
