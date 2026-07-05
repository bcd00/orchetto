"""Runtime package – execution bookkeeping and orchestration.

Public API:

* :func:`generate_run_id` – create a timestamped run identifier.
* :func:`detect_git_commit` – best-effort current git commit hash.
* :func:`create_run` – create a run directory, persist a
  :class:`~orchetto.model.run.RunRecord`, and update the runs index.
* :class:`RunContext` – lightweight handle bundling a
  :class:`~orchetto.storage.paths.StoragePaths` with a
  :class:`~orchetto.model.run.RunRecord`.
"""

from __future__ import annotations

from orchetto.runtime.context import (
    RunContext,
    create_run,
    detect_git_commit,
    generate_run_id,
)

__all__ = [
    "RunContext",
    "create_run",
    "detect_git_commit",
    "generate_run_id",
]
