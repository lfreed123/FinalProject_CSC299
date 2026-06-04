"""Graph-traversal logic — the real work behind the traversal endpoint.

This is service-layer code: it makes decisions and loops, but it knows nothing
about HTTP and runs no SQL of its own. It reads edges through the storage layer
and returns plain data, which keeps it easy to unit-test in isolation.

Two directions of travel:
  * DOWNSTREAM follows edges parent -> child: "what does this component depend
    on?" (its transitive dependencies).
  * UPSTREAM follows edges child -> parent: "what depends on this component?"
    (its transitive impacts — e.g. who is affected if it's vulnerable).

Every walk uses a visited set, so it always terminates — even on cyclic data.
The API prevents cycles (see would_create_cycle), but traversal must be safe
regardless of how the data got into the database.
"""

from __future__ import annotations

import sqlite3
from collections import deque

from backend.storage import repository

DOWNSTREAM = "downstream"
UPSTREAM = "upstream"


def _neighbors(
    conn: sqlite3.Connection, component_id: int, direction: str
) -> list[tuple[dict, int]]:
    """Edges leaving `component_id` in the given direction, paired with the id
    of the component on the other end.

    For DOWNSTREAM the other end is the edge's child; for UPSTREAM it's the
    parent. Returning the edge too lets the caller report the path it walked.
    """
    if direction == DOWNSTREAM:
        return [
            (edge, edge["child_id"])
            for edge in repository.get_outgoing_edges(conn, component_id)
        ]
    return [
        (edge, edge["parent_id"])
        for edge in repository.get_incoming_edges(conn, component_id)
    ]


def _bfs(
    conn: sqlite3.Connection, start_id: int, direction: str
) -> tuple[dict[int, int], list[dict]]:
    """Breadth-first walk from `start_id`. Returns (depth_by_id, edges_walked).

    depth_by_id maps each reached component id to its shortest distance (in
    hops) from the start; the start itself is depth 0. A component is enqueued
    only the first time it is seen, which both gives shortest depths and
    guarantees termination if the graph contains a cycle.
    """
    depth_by_id: dict[int, int] = {start_id: 0}
    edges_walked: list[dict] = []
    queue: deque[int] = deque([start_id])

    while queue:
        current = queue.popleft()
        for edge, neighbor in _neighbors(conn, current, direction):
            edges_walked.append(edge)
            if neighbor not in depth_by_id:
                depth_by_id[neighbor] = depth_by_id[current] + 1
                queue.append(neighbor)

    return depth_by_id, edges_walked


def traverse(
    conn: sqlite3.Connection, start_id: int, direction: str
) -> tuple[list[dict], list[dict]]:
    """Recursively trace the graph from `start_id`.

    Returns (nodes, edges) where each node is the component's stored row plus a
    "depth" key, and the start component itself is excluded (it's the root the
    caller already knows). Results are sorted for a stable, readable response.
    """
    depth_by_id, edges = _bfs(conn, start_id, direction)

    nodes = []
    for component_id, depth in depth_by_id.items():
        if component_id == start_id:
            continue
        component = repository.get_component(conn, component_id)
        component["depth"] = depth
        nodes.append(component)

    nodes.sort(key=lambda component: (component["depth"], component["id"]))
    edges.sort(key=lambda edge: edge["id"])
    return nodes, edges


def reachable_ids(conn: sqlite3.Connection, start_id: int, direction: str) -> set[int]:
    """The set of component ids reachable from `start_id` (start excluded)."""
    depth_by_id, _edges = _bfs(conn, start_id, direction)
    depth_by_id.pop(start_id, None)
    return set(depth_by_id)


def would_create_cycle(conn: sqlite3.Connection, parent_id: int, child_id: int) -> bool:
    """True if adding the edge parent -> child would make the graph cyclic.

    A self-loop (parent == child) is the trivial cycle. Otherwise the new edge
    closes a loop exactly when `parent` is ALREADY reachable downstream from
    `child` — i.e. child can already get back to parent, so pointing parent at
    child completes the ring.
    """
    if parent_id == child_id:
        return True
    return parent_id in reachable_ids(conn, child_id, DOWNSTREAM)
