"""Tests for the server's request-concurrency configuration.

The backend serves each sync route on AnyIO's worker thread pool. Under a write
burst, SQLite writers block their worker threads while they wait out the lock
backoff (see backend/storage/db.py). If the pool is too small those blocked
writers starve read-only routes, so the app widens the pool at startup. These
tests pin that down so a future edit can't silently drop back to the small
default pool and reintroduce the starvation cliff.
"""

from __future__ import annotations

import anyio

from backend.main import WORKER_THREAD_CAPACITY, configure_worker_threadpool


def test_configure_worker_threadpool_sets_capacity():
    """The helper raises the loop-local worker-thread limit to the given value."""

    async def run() -> int:
        configure_worker_threadpool(123)
        return anyio.to_thread.current_default_thread_limiter().total_tokens

    assert anyio.run(run) == 123


def test_default_capacity_exceeds_starlette_default():
    """Our default must beat AnyIO's 40-thread default — otherwise a write burst
    can still consume every worker and starve reads."""
    assert WORKER_THREAD_CAPACITY > 40
