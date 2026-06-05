"""Routes for components — the nodes of the dependency graph."""

from __future__ import annotations

import sqlite3

from fastapi import APIRouter, Depends, HTTPException, status

from backend.api.errors import database_busy
from backend.api.schemas import (
    Component,
    ComponentCreate,
    Direction,
    TraversalResult,
)
from backend.services import graph as graph_service
from backend.storage import repository
from backend.storage.db import get_db

router = APIRouter(prefix="/components", tags=["components"])


@router.post("", response_model=Component, status_code=status.HTTP_201_CREATED)
def add_component(payload: ComponentCreate, conn: sqlite3.Connection = Depends(get_db)):
    """Add a component (a package at a specific version) to the graph."""
    try:
        return repository.add_component(
            conn,
            ecosystem=payload.ecosystem,
            name=payload.name,
            version=payload.version,
            purl=payload.purl,
            is_root=payload.is_root,
        )
    except sqlite3.IntegrityError:
        # The UNIQUE (ecosystem, name, version) constraint fired: this exact
        # package version is already stored. That's a conflict, not a crash.
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="component already exists",
        )
    except sqlite3.OperationalError as exc:
        # WAL + busy_timeout (see storage/db.py) make concurrent writers queue
        # instead of failing. If contention still outlasts the backoff window,
        # SQLite raises "database is locked" — surface it as a clean, retryable
        # 503 rather than letting it escape as a raw 500 stack trace.
        raise database_busy(exc)


@router.get("/{component_id}/traverse", response_model=TraversalResult)
def traverse_component(
    component_id: int,
    direction: Direction = Direction.downstream,
    conn: sqlite3.Connection = Depends(get_db),
):
    """Recursively trace a component's dependencies (downstream) or the
    components it impacts (upstream)."""
    root = repository.get_component(conn, component_id)
    if root is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="component not found"
        )

    nodes, edges = graph_service.traverse(conn, component_id, direction.value)
    return {"root": root, "direction": direction, "nodes": nodes, "edges": edges}
