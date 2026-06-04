"""SQLite connection handling for the storage layer.

This module is *infrastructure*, not business logic: it knows how to open a
connection, turn on the settings SQLite needs, and create the schema. It does
NOT know what a "component" or a "dependency" is — that lives in repository.py.
"""

from __future__ import annotations

import os
import sqlite3
from pathlib import Path

# The schema script ships next to this file, so the storage layer is
# self-contained: it always knows where to find its own table definitions.
SCHEMA_PATH = Path(__file__).with_name("schema.sql")

# Default database file. Overridable via an environment variable so tests (and
# alternate deployments) can point at a different file without editing code.
DEFAULT_DB_PATH = "dependentree.db"


def _database_path() -> str:
    return os.environ.get("DEPENDENTREE_DB", DEFAULT_DB_PATH)


def connect(db_path: str) -> sqlite3.Connection:
    """Open a SQLite connection with the settings DependenTree relies on.

    Two non-defaults matter here:
      * row_factory = sqlite3.Row lets callers read columns by name (row["name"]).
      * foreign_keys = ON makes SQLite actually enforce the foreign-key
        constraints in the schema. SQLite leaves this OFF by default, and the
        setting is per-connection — it must be set every time we connect.
    """
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def initialize_schema(conn: sqlite3.Connection) -> None:
    """Create the tables/indexes/views if they don't already exist.

    schema.sql uses CREATE ... IF NOT EXISTS throughout, so running this against
    an existing database is a harmless no-op rather than an error.
    """
    conn.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))


def get_db():
    """FastAPI dependency that yields one SQLite connection per request.

    Schema creation happens here (it's idempotent) so a brand-new database file
    just works without a separate setup step. The connection is committed only
    when the request handler returns normally — if it raises, the exception is
    thrown back into this generator, we skip the commit, and `finally` still
    closes the connection.
    """
    conn = connect(_database_path())
    initialize_schema(conn)
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()
