"""Routes for dependencies — the edges of the dependency graph."""

from __future__ import annotations

import sqlite3

from fastapi import APIRouter, Depends, HTTPException, status

from backend.api.errors import database_busy
from backend.api.schemas import Dependency, DependencyCreate
from backend.services import graph as graph_service
from backend.storage import repository
from backend.storage.db import get_db

router = APIRouter(prefix="/dependencies", tags=["dependencies"])


@router.post("", response_model=Dependency, status_code=status.HTTP_201_CREATED)
def map_dependency(
    payload: DependencyCreate, conn: sqlite3.Connection = Depends(get_db)
):
    """Map a dependency edge: component `parent_id` depends on `child_id`."""
    # Refuse to close a loop. SQLite can block a self-loop and duplicate edges,
    # but it cannot detect a longer cycle (A -> B -> A) — keeping the graph
    # acyclic is the application's job, done here before we insert.
    if graph_service.would_create_cycle(conn, payload.parent_id, payload.child_id):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"adding this dependency would create a cycle: component "
                f"{payload.child_id} can already reach component "
                f"{payload.parent_id}"
            ),
        )

    try:
        return repository.add_dependency(
            conn,
            parent_id=payload.parent_id,
            child_id=payload.child_id,
            dep_type=payload.dep_type,
            version_constraint=payload.version_constraint,
        )
    except sqlite3.IntegrityError:
        # Either a referenced component doesn't exist (foreign key), the edge
        # is a self-loop (CHECK parent_id <> child_id), or the edge already
        # exists (UNIQUE). All are bad input rather than a server fault.
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                "invalid dependency: parent and child must both exist, "
                "must differ, and the edge must not already exist"
            ),
        )
    except sqlite3.OperationalError as exc:
        # Same concurrency story as POST /components: a lock that outlasts the
        # busy_timeout backoff becomes a retryable 503, not a raw 500.
        raise database_busy(exc)
