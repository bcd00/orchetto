"""Console rendering for pipeline events.

Public API:

* :class:`ConsoleRenderer` – render events to the terminal with colors and
  step-scoped prefixes.
* :func:`replay_events` – replay a list of events (e.g. read from a JSONL
  event file) to the console.
"""

from __future__ import annotations

from orchetto.console.renderer import ConsoleRenderer, replay_events

__all__ = ["ConsoleRenderer", "replay_events"]
