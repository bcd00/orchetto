"""Cross-platform file locking for index updates.

The storage layer's read-modify-write pattern for ``runs.json`` and
``assets.json`` is vulnerable to lost updates when two processes update
the same index concurrently.  This module provides a context manager
that acquires an exclusive lock on a sidecar ``.lock`` file, serialising
the critical section.

Locking is provided by the ``filelock`` package, which dispatches to
``fcntl.flock`` on Unix and ``msvcrt.locking`` on Windows.

``FileLock`` instances are cached per lock-file path so that re-entrant
acquisition within the same process (e.g. ``register_artefact`` calling
``update_assets_index``) uses the same instance and increments the
reentrancy counter instead of deadlocking.  Inter-process mutual
exclusion is still enforced by the OS-level file lock.
"""

from __future__ import annotations

import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from filelock import FileLock

__all__ = ["index_lock"]

_lock_cache: dict[str, FileLock] = {}
_cache_guard = threading.Lock()


def _get_lock(lock_path: str) -> FileLock:
    """Return a cached :class:`FileLock` for *lock_path*, creating one if needed."""
    with _cache_guard:
        lock = _lock_cache.get(lock_path)
        if lock is None:
            lock = FileLock(lock_path)
            _lock_cache[lock_path] = lock
        return lock


@contextmanager
def index_lock(index_file: Path) -> Iterator[None]:
    """Acquire an exclusive lock for an index file.

    A sidecar ``<name>.lock`` file is created next to *index_file* and
    held for the duration of the ``with`` block.  The lock blocks
    indefinitely until acquired.

    Re-entrant acquisition within the same process is supported: if the
    caller already holds the lock (via the same :class:`FileLock`
    instance), the reentrancy counter is incremented and no OS-level
    lock call is made.  This allows ``register_artefact`` to hold the
    lock and then call ``update_assets_index`` without deadlocking.

    Args:
        index_file: Path to the index file being updated (e.g.
            ``runs.json``).  The lock file is derived by appending
            ``.lock``.
    """
    index_file.parent.mkdir(parents=True, exist_ok=True)
    lock = _get_lock(str(index_file) + ".lock")
    with lock:
        yield
