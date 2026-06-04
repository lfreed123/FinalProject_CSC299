"""Shared pytest fixtures for the backend tests.

Putting these here (rather than in one test file) lets every test module use the
same throwaway-database setup, so tests stay isolated from each other and never
touch the real dependentree.db.
"""

import pytest
from fastapi.testclient import TestClient

from backend.main import app
from backend.storage import db


@pytest.fixture
def test_db_path(tmp_path):
    """Path to a fresh SQLite file, unique per test (pytest's tmp_path)."""
    return str(tmp_path / "test.db")


@pytest.fixture
def db_conn(test_db_path):
    """A direct connection to a fresh, schema-initialized database.

    For unit-testing the storage and service layers without going through HTTP.
    """
    conn = db.connect(test_db_path)
    db.initialize_schema(conn)
    yield conn
    conn.close()


@pytest.fixture
def client(test_db_path):
    """A TestClient whose request handlers talk to a fresh per-test database.

    We override the app's get_db dependency so handlers use the throwaway file
    instead of the default dependentree.db.
    """

    def override_get_db():
        conn = db.connect(test_db_path)
        db.initialize_schema(conn)
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    app.dependency_overrides[db.get_db] = override_get_db
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()
