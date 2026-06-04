"""Route for pulling the whole dependency graph."""

from __future__ import annotations

import sqlite3

from fastapi import APIRouter, Depends

from backend.api.schemas import Graph
from backend.storage import repository
from backend.storage.db import get_db

router = APIRouter(tags=["graph"])


@router.get("/graph", response_model=Graph)
def get_graph(conn: sqlite3.Connection = Depends(get_db)):
    """Return the full component graph: every node and every edge.

    Clients render this however they like — a table (CLI), an interactive view
    (TUI), or a visual graph (Web GUI).
    """
    return {
        "nodes": repository.list_components(conn),
        "edges": repository.list_dependencies(conn),
    }
