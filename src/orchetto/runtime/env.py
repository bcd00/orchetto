"""Runtime environment variable injection.

This module builds the environment dictionary that is passed to step
subprocesses.  The runtime context file path is communicated via
:data:`~orchetto.runtime.context.ORCHETTO_CONTEXT_PATH_ENV`, and
additional metadata (run id, step name, workspace root) is exposed as
``ORCHETTO_*`` variables for convenience and for non-Python executors
(e.g. Bash) that do not read the JSON context file.
"""

from __future__ import annotations

import os
from typing import TYPE_CHECKING

from orchetto.runtime.context import ORCHETTO_CONTEXT_PATH_ENV

if TYPE_CHECKING:
    from orchetto.runtime.context import StepContext

__all__ = [
    "ORCHETTO_RUN_ID_ENV",
    "ORCHETTO_STEP_NAME_ENV",
    "ORCHETTO_WORKSPACE_ROOT_ENV",
    "build_step_env",
]

# ---------------------------------------------------------------------------
# Environment variable names
# ---------------------------------------------------------------------------

ORCHETTO_RUN_ID_ENV = "ORCHETTO_RUN_ID"
ORCHETTO_STEP_NAME_ENV = "ORCHETTO_STEP_NAME"
ORCHETTO_WORKSPACE_ROOT_ENV = "ORCHETTO_WORKSPACE_ROOT"


def build_step_env(
    ctx: StepContext,
    context_file_path: str,
    *,
    base_env: dict[str, str] | None = None,
) -> dict[str, str]:
    """Build the environment dictionary for a step subprocess.

    The resulting environment is a copy of *base_env* (or the current
    process environment if ``None``) with the following ``ORCHETTO_*``
    variables set:

    * ``ORCHETTO_CONTEXT_PATH`` – path to the serialized
      :class:`~orchetto.runtime.context.StepContext` JSON file.
    * ``ORCHETTO_RUN_ID`` – the run identifier.
    * ``ORCHETTO_STEP_NAME`` – the step name.
    * ``ORCHETTO_WORKSPACE_ROOT`` – absolute path to the workspace root.

    Args:
        ctx: The step's runtime context.
        context_file_path: Absolute path to the serialized context file.
        base_env: Optional base environment.  Defaults to
            :func:`os.environ.copy`.

    Returns:
        A new environment dictionary suitable for
        :func:`subprocess.run`'s ``env`` parameter.
    """
    env = dict(base_env if base_env is not None else os.environ)
    env[ORCHETTO_CONTEXT_PATH_ENV] = context_file_path
    env[ORCHETTO_RUN_ID_ENV] = ctx.run_id
    env[ORCHETTO_STEP_NAME_ENV] = ctx.step_name
    env[ORCHETTO_WORKSPACE_ROOT_ENV] = ctx.workspace_root
    return env
