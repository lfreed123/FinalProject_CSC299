"""Shared helpers for turning storage-layer failures into clean HTTP errors.

This lives in the API layer on purpose: it is the *only* place that decides
which SQLite failure becomes which HTTP status. The storage layer raises plain
sqlite3 exceptions; routes translate them here so the mapping is written once
and stays consistent across endpoints (see CLAUDE.md, standards #1 and #6).
"""

from __future__ import annotations

import sqlite3

from fastapi import HTTPException, status


def database_busy(exc: sqlite3.OperationalError) -> HTTPException:
    """Map a "database is locked / busy" OperationalError to a retryable 503.

    Under concurrent writes SQLite serializes writers; WAL + busy_timeout (see
    storage/db.py) make them queue rather than fail. If contention still
    outlasts the backoff window the write raises one of these lock errors —
    a transient, retryable condition, so 503 Service Unavailable with a
    Retry-After hint is the honest answer.

    Any *other* OperationalError (a real bug like "no such table" or "malformed
    SQL") is NOT transient and must not be disguised as a 503, so we re-raise it
    untouched and let it surface as a 500.
    """
    message = str(exc).lower()
    if "database is locked" in message or "database is busy" in message:
        return HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="database is busy, please retry",
            headers={"Retry-After": "1"},
        )
    raise exc
