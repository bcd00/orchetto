"""Topological ordering and cycle detection for step dependency graphs.

The graph is represented as a ``deps`` mapping::

    deps: dict[str, set[str]]

where ``deps[step]`` holds the set of *upstream* step names that ``step``
directly depends on.  A topological order lists every step *after* all of its
dependencies.

The implementation is deliberately dependency-free (plain dicts/sets) per the
ADR's "avoid heavy graph library" guidance.
"""

from __future__ import annotations

from collections import deque

from orchetto.errors import GraphError

__all__ = ["topological_sort", "detect_cycle"]


def topological_sort(deps: dict[str, set[str]]) -> list[str]:
    """Return steps in dependency order (dependencies before dependents).

    Args:
        deps: Mapping of step name -> set of upstream step names it depends on.
            Every step referenced as a dependency must have its own entry in
            the mapping (use an empty set for dependency-free steps).

    Returns:
        A list of step names such that each step appears after all of its
        declared dependencies.

    Raises:
        GraphError: If the graph contains a cycle.
    """
    cycle = detect_cycle(deps)
    if cycle is not None:
        raise GraphError(f"Cycle detected in step dependency graph: {' -> '.join(cycle)}")

    # Kahn's algorithm operating on the "depends-on" representation.
    # ``indegree[step]`` = number of unresolved upstream dependencies.
    indegree: dict[str, int] = {step: len(deps[step]) for step in deps}
    # ``dependents[step]`` = steps that depend on ``step`` (reverse edges).
    dependents: dict[str, list[str]] = {step: [] for step in deps}
    for step, upstream in deps.items():
        for parent in upstream:
            dependents[parent].append(step)

    ready: deque[str] = deque(sorted(s for s, n in indegree.items() if n == 0))
    order: list[str] = []
    while ready:
        step = ready.popleft()
        order.append(step)
        for child in dependents[step]:
            indegree[child] -= 1
            if indegree[child] == 0:
                ready.append(child)

    # detect_cycle already guarantees no cycles, so every node is emitted.
    return order


def detect_cycle(deps: dict[str, set[str]]) -> list[str] | None:
    """Return a cycle (as a list of step names) if one exists, else ``None``.

    Uses an iterative DFS with colour marking:
    - ``WHITE``: unvisited.
    - ``GRAY``: on the current recursion stack.
    - ``BLACK``: fully processed.

    The returned list is a path that closes a cycle, e.g. ``["a", "b", "c"]``
    means ``a -> b -> c -> a``.
    """
    WHITE, GRAY, BLACK = 0, 1, 2
    colour: dict[str, int] = {step: WHITE for step in deps}
    parent: dict[str, str | None] = {step: None for step in deps}

    for root in deps:
        if colour[root] != WHITE:
            continue
        stack: list[tuple[str, set[str]]] = [(root, set(deps[root]))]
        colour[root] = GRAY
        while stack:
            node, remaining = stack[-1]
            advanced = False
            for parent_name in list(remaining):
                remaining.discard(parent_name)
                state = colour.get(parent_name, WHITE)
                if state == BLACK:
                    continue
                if state == GRAY:
                    # Found a back edge: reconstruct the cycle path from
                    # ``parent_name`` ... ``node`` then back to ``parent_name``.
                    cycle = [parent_name]
                    cur: str | None = node
                    while cur is not None and cur != parent_name:
                        cycle.append(cur)
                        cur = parent[cur]
                    cycle.append(parent_name)
                    cycle.reverse()
                    return cycle
                # WHITE: descend.
                colour[parent_name] = GRAY
                parent[parent_name] = node
                stack.append((parent_name, set(deps.get(parent_name, set()))))
                advanced = True
                break
            if not advanced:
                colour[node] = BLACK
                stack.pop()

    return None
