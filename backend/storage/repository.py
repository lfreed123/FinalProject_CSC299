"""The repository: the ONLY place in the codebase that runs SQL.

Routes and services call these functions and get back plain Python dicts; they
never write SELECT/INSERT themselves. That boundary is what lets us change the
database without touching the rest of the app (see CLAUDE.md, standard #1).

Every function takes an open sqlite3.Connection as its first argument rather
than opening its own, so the caller controls the transaction (commit/rollback)
and tests can hand in a throwaway connection.
"""

from __future__ import annotations

import sqlite3


def _row_to_dict(row: sqlite3.Row | None) -> dict | None:
    """Convert a sqlite3.Row to a plain dict (or pass through None).

    The API layer turns dicts into Pydantic models; keeping the storage layer
    returning dicts means it has no dependency on the API's models.
    """
    return dict(row) if row is not None else None


def add_component(
    conn: sqlite3.Connection,
    *,
    ecosystem: str,
    name: str,
    version: str,
    purl: str | None = None,
    is_root: bool = False,
) -> dict:
    """Insert one component (a graph node) and return the stored row.

    Raises sqlite3.IntegrityError if this (ecosystem, name, version) already
    exists — the UNIQUE constraint in the schema. The caller decides how to
    report that to the client.
    """
    cursor = conn.execute(
        """
        INSERT INTO components (ecosystem, name, version, purl, is_root)
        VALUES (?, ?, ?, ?, ?)
        """,
        (ecosystem, name, version, purl, 1 if is_root else 0),
    )
    return get_component(conn, cursor.lastrowid)


def get_component(conn: sqlite3.Connection, component_id: int) -> dict | None:
    row = conn.execute(
        "SELECT * FROM components WHERE id = ?", (component_id,)
    ).fetchone()
    return _row_to_dict(row)


def add_dependency(
    conn: sqlite3.Connection,
    *,
    parent_id: int,
    child_id: int,
    dep_type: str = "runtime",
    version_constraint: str | None = None,
) -> dict:
    """Insert one dependency edge (parent depends on child) and return it.

    Raises sqlite3.IntegrityError if either component id doesn't exist (the
    foreign keys), if parent_id == child_id (the CHECK), or if the edge already
    exists (the UNIQUE constraint).
    """
    cursor = conn.execute(
        """
        INSERT INTO dependencies (parent_id, child_id, dep_type, version_constraint)
        VALUES (?, ?, ?, ?)
        """,
        (parent_id, child_id, dep_type, version_constraint),
    )
    return get_dependency(conn, cursor.lastrowid)


def get_dependency(conn: sqlite3.Connection, dependency_id: int) -> dict | None:
    row = conn.execute(
        "SELECT * FROM dependencies WHERE id = ?", (dependency_id,)
    ).fetchone()
    return _row_to_dict(row)


def get_outgoing_edges(conn: sqlite3.Connection, parent_id: int) -> list[dict]:
    """Edges where `parent_id` is the parent — i.e. its direct dependencies.

    Used to walk the graph DOWNSTREAM (parent -> child).
    """
    rows = conn.execute(
        "SELECT * FROM dependencies WHERE parent_id = ? ORDER BY id", (parent_id,)
    ).fetchall()
    return [dict(row) for row in rows]


def get_incoming_edges(conn: sqlite3.Connection, child_id: int) -> list[dict]:
    """Edges where `child_id` is the child — i.e. its direct dependents.

    Used to walk the graph UPSTREAM (child -> parent).
    """
    rows = conn.execute(
        "SELECT * FROM dependencies WHERE child_id = ? ORDER BY id", (child_id,)
    ).fetchall()
    return [dict(row) for row in rows]


def list_components(conn: sqlite3.Connection) -> list[dict]:
    """All components, oldest first — the nodes of the graph."""
    rows = conn.execute("SELECT * FROM components ORDER BY id").fetchall()
    return [dict(row) for row in rows]


def list_dependencies(conn: sqlite3.Connection) -> list[dict]:
    """All dependency edges, oldest first — the edges of the graph."""
    rows = conn.execute("SELECT * FROM dependencies ORDER BY id").fetchall()
    return [dict(row) for row in rows]
