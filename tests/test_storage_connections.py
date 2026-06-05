"""Tests for the storage layer's connection settings and write concurrency.

The headline behaviour under test: many connections writing at once must QUEUE
(via WAL + busy_timeout) instead of raising `sqlite3.OperationalError: database
is locked`. The pragma tests pin down *how* that is achieved so a future edit
can't silently drop WAL or the busy timeout and reintroduce the lock crashes.
"""

from __future__ import annotations

import sqlite3
import threading

from backend.storage import db, repository


def test_initialize_schema_enables_wal_journal_mode(test_db_path):
    """WAL lets readers and the single writer proceed without a whole-db lock.

    WAL is a persistent, file-level setting, so it is enabled once during
    initialize_schema rather than on every connect (see backend/storage/db.py).
    """
    conn = db.connect(test_db_path)
    try:
        db.initialize_schema(conn)
        mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
    finally:
        conn.close()
    assert mode.lower() == "wal"


def test_wal_persists_to_later_connections(test_db_path):
    """Once initialize_schema sets WAL on the file, a fresh connection that never
    runs the pragma itself still opens in WAL — proof connect needn't re-set it."""
    setup = db.connect(test_db_path)
    try:
        db.initialize_schema(setup)
    finally:
        setup.close()

    later = db.connect(test_db_path)
    try:
        mode = later.execute("PRAGMA journal_mode").fetchone()[0]
    finally:
        later.close()
    assert mode.lower() == "wal"


def test_connect_sets_a_nonzero_busy_timeout(test_db_path):
    """A zero busy_timeout means "fail instantly on a lock" — the bug. Any
    positive value means SQLite waits and retries (its built-in backoff)."""
    conn = db.connect(test_db_path)
    try:
        timeout_ms = conn.execute("PRAGMA busy_timeout").fetchone()[0]
    finally:
        conn.close()
    assert timeout_ms >= 1000


def test_busy_timeout_is_configurable_via_env(test_db_path, monkeypatch):
    monkeypatch.setenv("DEPENDENTREE_BUSY_TIMEOUT_MS", "1234")
    conn = db.connect(test_db_path)
    try:
        timeout_ms = conn.execute("PRAGMA busy_timeout").fetchone()[0]
    finally:
        conn.close()
    assert timeout_ms == 1234


def test_connect_still_enforces_foreign_keys(test_db_path):
    """The concurrency pragmas must not have displaced the existing one."""
    conn = db.connect(test_db_path)
    try:
        foreign_keys = conn.execute("PRAGMA foreign_keys").fetchone()[0]
    finally:
        conn.close()
    assert foreign_keys == 1


def test_concurrent_writers_do_not_raise_database_locked(test_db_path):
    """The real regression test: 16 threads each commit 25 inserts against the
    same file. With the default rollback journal and a zero busy timeout this
    reliably raises "database is locked"; with WAL + busy_timeout they queue and
    every write lands."""
    # Create the schema once up front so workers only race on writes, not DDL.
    setup = db.connect(test_db_path)
    db.initialize_schema(setup)
    setup.commit()
    setup.close()

    worker_count = 16
    writes_per_worker = 25
    errors: list[str] = []
    errors_lock = threading.Lock()
    ready = threading.Barrier(worker_count)

    def worker(worker_id: int) -> None:
        # Each thread owns its connection — sqlite connections aren't shared
        # across threads, and one-per-pipeline mirrors how the API works
        # (get_db yields a fresh connection per request).
        conn = db.connect(test_db_path)
        try:
            ready.wait()  # start all workers together for maximum contention
            for index in range(writes_per_worker):
                repository.add_component(
                    conn,
                    ecosystem="pypi",
                    name=f"pkg-{worker_id}-{index}",
                    version="1.0.0",
                )
                conn.commit()
        except sqlite3.OperationalError as exc:
            with errors_lock:
                errors.append(str(exc))
        finally:
            conn.close()

    threads = [
        threading.Thread(target=worker, args=(worker_id,))
        for worker_id in range(worker_count)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert errors == [], f"writers hit lock errors: {errors[:3]}"

    # Every row should have landed — proof the writes were queued, not dropped.
    verify = db.connect(test_db_path)
    try:
        count = verify.execute("SELECT COUNT(*) FROM components").fetchone()[0]
    finally:
        verify.close()
    assert count == worker_count * writes_per_worker
