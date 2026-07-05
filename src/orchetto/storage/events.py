"""JSONL event stream helpers.

The event stream is an append-only JSONL file (one JSON object per line)
stored at ``.orchetto/runs/<run_id>/events.jsonl``.  This format is
append-friendly: new events can be added without reading or rewriting the
entire file.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from orchetto.storage.paths import StoragePaths, utc_now_iso

__all__ = ["append_event", "read_events"]


def append_event(
    paths: StoragePaths,
    run_id: str,
    event: dict[str, Any],
) -> Path:
    """Append a single event to the run's JSONL event stream.

    The event dict is serialized to a single JSON line.  If the event does
    not already contain ``run_id`` or ``timestamp`` keys, they are added
    automatically.

    Args:
        paths: :class:`StoragePaths` instance.
        run_id: Run identifier whose event stream to append to.
        event: Event dictionary.  Should contain at least a ``"type"`` key.

    Returns:
        The path to the events file.
    """
    events_file = paths.events_file(run_id)
    events_file.parent.mkdir(parents=True, exist_ok=True)

    entry = dict(event)
    entry.setdefault("run_id", run_id)
    entry.setdefault("timestamp", utc_now_iso())

    with open(events_file, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    return events_file


def read_events(paths: StoragePaths, run_id: str) -> list[dict[str, Any]]:
    """Read all events from a run's JSONL stream.

    Args:
        paths: :class:`StoragePaths` instance.
        run_id: Run identifier whose events to read.

    Returns:
        A list of event dictionaries in insertion order.  Returns an empty
        list if the events file does not exist.
    """
    events_file = paths.events_file(run_id)
    if not events_file.exists():
        return []

    events: list[dict[str, Any]] = []
    with open(events_file, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                events.append(json.loads(line))
    return events
