"""SQLite connection handling for the storage layer.

This module is *infrastructure*, not business logic: it knows how to open a
connection, turn on the settings SQLite needs, and create the schema. It does
NOT know what a "component" or a "dependency" is — that lives in repository.py.
"""

from __future__ import annotations

import os
import sqlite3
import threading
from pathlib import Path

# The schema script ships next to this file, so the storage layer is
# self-contained: it always knows where to find its own table definitions.
SCHEMA_PATH = Path(__file__).with_name("schema.sql")

# Default database file. Overridable via an environment variable so tests (and
# alternate deployments) can point at a different file without editing code.
DEFAULT_DB_PATH = "dependentree.db"

# How long (in milliseconds) SQLite waits for a locked database before giving
# up. This is SQLite's *own* connection-level backoff: when a write can't take
# the lock because another connection holds it, SQLite sleeps and retries
# internally for up to this long before raising "database is locked". The
# default is 0 (fail instantly), which is precisely what makes concurrent
# writers crash — so we always raise it.
#
# But this wait BLOCKS the worker thread serving the request: FastAPI runs each
# sync route on a bounded thread pool, so a writer parked here holds a worker
# for up to this long. Set too high, a write burst parks every worker and even
# read-only routes (/health, /graph) starve. So we keep it modest — long enough
# to ride out normal contention, short enough to bound worst-case thread-hold —
# and widen the pool in backend/main.py so reads keep flowing. A request whose
# wait still outlasts this becomes a clean, retryable 503 (see api/errors.py).
# Overridable so a stress test can tune the contention window.
DEFAULT_BUSY_TIMEOUT_MS = 1000


def _database_path() -> str:
    return os.environ.get("DEPENDENTREE_DB", DEFAULT_DB_PATH)


def _busy_timeout_ms() -> int:
    return int(os.environ.get("DEPENDENTREE_BUSY_TIMEOUT_MS", DEFAULT_BUSY_TIMEOUT_MS))


def connect(db_path: str) -> sqlite3.Connection:
    """Open a SQLite connection with the settings DependenTree relies on.

    The non-defaults here all matter for correctness and concurrency:

      * row_factory = sqlite3.Row lets callers read columns by name (row["name"]).
      * foreign_keys = ON makes SQLite actually enforce the foreign-key
        constraints in the schema. SQLite leaves this OFF by default, and the
        setting is per-connection — it must be set every time we connect.
        journal_mode = WAL is deliberately NOT set here. WAL (Write-Ahead
        Logging) lets readers and the single writer proceed at the same time
        instead of locking the whole database on every write, but it is a
        property of the database *file* that persists once set — so re-issuing
        it on every request's connection was redundant hot-path work. It is set
        once, during one-time file setup (see initialize_schema); every later
        connection inherits it from the file.
      * busy_timeout turns SQLite's built-in lock retry/backoff on (see
        DEFAULT_BUSY_TIMEOUT_MS). Per-connection, so set on every connect.
      * synchronous = NORMAL is the recommended, durable pairing with WAL: it
        only risks losing the very last commit on an OS crash / power loss, in
        exchange for far less fsync contention under load.

    check_same_thread=False is required, not optional, for the FastAPI backend:
    it serves each sync request from a thread pool, and a single request can be
    created on one pool thread and used on another (dependency setup, handler,
    teardown can each land on a different thread). sqlite3 forbids that by
    default. It is safe here because each request still gets its OWN connection
    and is only ever touched by one thread at a time — the threads hand off
    sequentially, they never share a connection concurrently.
    """
    conn = sqlite3.connect(db_path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute(f"PRAGMA busy_timeout = {_busy_timeout_ms()}")
    conn.execute("PRAGMA synchronous = NORMAL")
    return conn


def initialize_schema(conn: sqlite3.Connection) -> None:
    """Create the tables/indexes/views if they don't already exist.

    schema.sql uses CREATE ... IF NOT EXISTS throughout, so running this against
    an existing database is a harmless no-op rather than an error.

    This is also where journal_mode = WAL is enabled. WAL is a persistent,
    file-level setting (unlike the per-connection pragmas in connect), so it
    belongs with one-time file setup rather than on every request's connection.
    Once set, every later connection to this file inherits WAL automatically.
    """
    conn.execute("PRAGMA journal_mode = WAL")
    conn.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))


# Which database files this process has already initialized. Schema creation is
# a one-time setup, not per-request work: `executescript` takes a write lock for
# the whole (idempotent) DDL script, so running it on every request turns every
# request into a writer and serializes them all behind that lock under load.
# We run it once per distinct path instead, guarded for thread safety because
# the backend resolves this dependency from a thread pool.
_initialized_paths: set[str] = set()
_init_lock = threading.Lock()


def _ensure_schema(conn: sqlite3.Connection, db_path: str) -> None:
    """Initialize `db_path`'s schema the first time we see it this process.

    Double-checked locking: the common case (already initialized) takes no lock;
    only the first connection per path pays for the DDL + the lock.
    """
    if db_path in _initialized_paths:
        return
    with _init_lock:
        if db_path in _initialized_paths:
            return
        initialize_schema(conn)
        conn.commit()
        _initialized_paths.add(db_path)


def get_db():
    """FastAPI dependency that yields one SQLite connection per request.

    Schema creation happens once per database file (see _ensure_schema), not on
    every request, so a brand-new database still just works without a separate
    setup step but concurrent requests don't all serialize behind the DDL write
    lock. The connection is committed only when the request handler returns
    normally — if it raises, the exception is thrown back into this generator,
    we skip the commit, and `finally` still closes the connection.

    Concurrency is handled at the SQLite level, not with an application lock:
    WAL lets readers and the single writer proceed together, and busy_timeout
    (see connect) makes a blocked writer wait-and-retry instead of failing. An
    in-process write lock was tried and removed — holding it across this yield
    deadlocks the server, because FastAPI runs sync requests on a *bounded*
    thread pool and the threads waiting on the lock starve the very teardown
    that would release it.
    """
    db_path = _database_path()
    conn = connect(db_path)
    _ensure_schema(conn, db_path)
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()
