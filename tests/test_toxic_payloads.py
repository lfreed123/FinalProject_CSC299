"""Toxic payload tests — fuzz the write routes with hostile input.

These are the *automated* half of the Toxic Testing suite (the load storm lives
in tests/stress/). Where the storm asks "does concurrency crash it?", this asks
"does malicious or malformed input crash it, or leak internals?". Three families
of attack, all aimed at POST /components and POST /dependencies:

  1. Heavily malformed JSON bodies (truncated, wrong type, garbage bytes, deeply
     nested) — must be rejected with a clean 4xx, never a 5xx, never a traceback.
  2. Cyclic dependency structures submitted directly over HTTP, bypassing the
     CLI's own guard — the server's would_create_cycle check must still refuse
     them and leave the graph uncorrupted.
  3. Raw SQL injection syntax in the metadata fields — because the storage layer
     uses parameterized queries, these are inert DATA: they must round-trip
     literally and must NOT execute (the tables survive).

The contract under test, in one line: every hostile request gets a clean,
non-leaking client error (or is stored inertly), and the server keeps serving.

We use a TestClient with raise_server_exceptions=False on purpose: we want to
inspect the actual HTTP response to each payload, including any 500, instead of
having the test harness re-raise the server's exception and hide it. A 500 here
is a failure, and we want to see it as one — with the offending payload.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from backend.main import app
from backend.storage import db

# Substrings that betray a server-side internal leaking into a response body:
# tracebacks, the sqlite3 driver, exception class names, library/source paths.
# Note these are deliberately NOT generic SQL words — a SQL keyword echoed back
# inside a validation error is the client's own input, not a leak. These strings
# only ever appear if the server spilled its guts.
SERVER_LEAK_SIGNATURES = (
    "traceback",
    "site-packages",
    "sqlite3.",
    "operationalerror",
    "integrityerror",
    "programmingerror",
    "finalproject_csc299",  # an absolute source path in a stack frame
)

# Raw bytes posted as the request body with a JSON content-type. Each is broken
# in a different way a careless or malicious client might send.
MALFORMED_JSON_BODIES = [
    b"",  # empty body
    b"{",  # truncated object
    b"[",  # truncated array
    b'{"ecosystem":}',  # key with no value
    b'{"ecosystem": "pypi",}',  # trailing comma (invalid JSON)
    b"not json at all",  # plain text
    b"{'ecosystem': 'pypi'}",  # single quotes (Python dict, not JSON)
    b'{"name": "x" "version": "1"}',  # missing comma between members
    b"[1, 2, 3]",  # a JSON array, not the expected object
    b"null",  # JSON null
    b"123",  # bare number
    b'"just a string"',  # bare string
    b"\x00\x01\x02\xff",  # raw/non-UTF-8 bytes
    b'{"name": "caf\xc3\xa9", "version": "1\x00.0"}',  # embedded NUL byte
    b'{"a":' + b"[" * 300 + b"]" * 300 + b"}",  # deeply nested structure
]

# JSON that parses fine but violates the schema's types/required fields.
WRONG_TYPED_COMPONENT_BODIES = [
    {},  # everything required is missing
    {"ecosystem": "pypi"},  # missing name + version
    {"ecosystem": "pypi", "name": "x"},  # missing version
    {"ecosystem": 123, "name": "x", "version": "1"},  # ecosystem not a string
    {"ecosystem": "pypi", "name": ["a", "b"], "version": "1"},  # name is a list
    {"ecosystem": "pypi", "name": "x", "version": {"k": "v"}},  # version is object
    {"ecosystem": "pypi", "name": "x", "version": "1", "is_root": "DROP TABLE"},
    {"ecosystem": None, "name": "x", "version": "1"},  # null in a required field
]

# Classic SQL injection probes. With parameterized queries these are just text.
SQL_INJECTION_STRINGS = [
    "'; DROP TABLE components; --",
    "' OR '1'='1",
    "Robert'); DROP TABLE components;--",  # little Bobby Tables
    '" UNION SELECT * FROM vulnerabilities --',
    "1); DELETE FROM dependencies; --",
    "admin'--",
]


@pytest.fixture
def safe_client(test_db_path):
    """A TestClient on a throwaway DB that returns 500s instead of re-raising.

    Mirrors the conftest `client` fixture but with raise_server_exceptions=False
    so a hostile payload's response can be asserted on directly (see module
    docstring). Each test still gets its own fresh database file.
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
    with TestClient(app, raise_server_exceptions=False) as test_client:
        yield test_client
    app.dependency_overrides.clear()


def _assert_no_server_leak(response) -> None:
    """The response body must not expose any server internals."""
    body = response.text.lower()
    for signature in SERVER_LEAK_SIGNATURES:
        assert (
            signature not in body
        ), f"response leaked internal detail {signature!r}: {response.text[:300]}"


def _assert_clean_client_error(response) -> None:
    """A hostile request must be refused with a clean 4xx, not a 5xx.

    "Clean" = a real client-error status (FastAPI uses 422 for schema/JSON
    validation and 400/409 for the route's own checks — all in the 4xx family),
    a JSON body carrying a `detail`, and nothing leaking from the server.
    """
    assert 400 <= response.status_code < 500, (
        f"expected a 4xx client error, got {response.status_code}: "
        f"{response.text[:300]}"
    )
    body = response.json()
    assert "detail" in body, f"error body has no 'detail': {response.text[:300]}"
    _assert_no_server_leak(response)


def _add_component(client, name, version="1.0.0", **overrides):
    payload = {"ecosystem": "pypi", "name": name, "version": version}
    payload.update(overrides)
    response = client.post("/components", json=payload)
    assert response.status_code == 201, response.text
    return response.json()


def _link(client, parent, child, **overrides):
    payload = {"parent_id": parent["id"], "child_id": child["id"]}
    payload.update(overrides)
    return client.post("/dependencies", json=payload)


# --- 1. malformed JSON -------------------------------------------------------


@pytest.mark.parametrize("path", ["/components", "/dependencies"])
@pytest.mark.parametrize("body", MALFORMED_JSON_BODIES)
def test_malformed_json_is_rejected_cleanly(safe_client, path, body):
    """Garbage bodies get a clean 4xx, never a 5xx or a leaked traceback."""
    response = safe_client.post(
        path, content=body, headers={"content-type": "application/json"}
    )
    _assert_clean_client_error(response)


@pytest.mark.parametrize("body", WRONG_TYPED_COMPONENT_BODIES)
def test_wrong_typed_component_fields_are_rejected_cleanly(safe_client, body):
    """Schema-invalid JSON (wrong types, missing/null required fields) is a
    clean validation error, not a crash."""
    response = safe_client.post("/components", json=body)
    _assert_clean_client_error(response)


def test_bad_dep_type_enum_is_rejected_cleanly(safe_client):
    """dep_type is a closed set; an out-of-set value (here SQL-ish) is refused
    at the schema boundary before it can reach the database."""
    parent = _add_component(safe_client, "parent")
    child = _add_component(safe_client, "child")
    response = _link(safe_client, parent, child, dep_type="'; DROP TABLE x; --")
    _assert_clean_client_error(response)


# --- 2. client-bypassed cyclic structures ------------------------------------


def test_self_loop_submitted_directly_is_refused(safe_client):
    """A component depending on itself is the trivial cycle. The CLI blocks it,
    but a raw HTTP client can try anyway — the server must still refuse."""
    component = _add_component(safe_client, "lonely")
    response = _link(safe_client, component, component)
    assert response.status_code == 409, response.text
    _assert_no_server_leak(response)


def test_longer_cycle_submitted_directly_is_refused_and_graph_uncorrupted(
    safe_client,
):
    """Build a -> b -> c straight over HTTP, then try to close c -> a. The
    server's reachability check must reject it, and the rejected edge must NOT
    have been written."""
    a = _add_component(safe_client, "a")
    b = _add_component(safe_client, "b")
    c = _add_component(safe_client, "c")
    assert _link(safe_client, a, b).status_code == 201
    assert _link(safe_client, b, c).status_code == 201

    closing = _link(safe_client, c, a)  # would complete a -> b -> c -> a
    assert closing.status_code == 409, closing.text
    _assert_no_server_leak(closing)

    # The graph still has exactly the two legitimate edges — nothing corrupted.
    edges = safe_client.get("/graph").json()["edges"]
    assert len(edges) == 2


def test_duplicate_edge_submitted_directly_is_refused(safe_client):
    a = _add_component(safe_client, "a")
    b = _add_component(safe_client, "b")
    assert _link(safe_client, a, b).status_code == 201
    response = _link(safe_client, a, b)  # the exact same edge again
    assert response.status_code == 400, response.text
    _assert_no_server_leak(response)


def test_edge_referencing_unknown_components_is_refused(safe_client):
    """Foreign-key violation (ids that don't exist) is bad input, not a crash."""
    response = safe_client.post(
        "/dependencies", json={"parent_id": 999998, "child_id": 999999}
    )
    assert response.status_code == 400, response.text
    _assert_no_server_leak(response)


# --- 3. SQL injection in metadata fields -------------------------------------


def test_sql_injection_in_component_fields_is_stored_inertly(safe_client):
    """Parameterized queries mean injection strings are DATA, not code: they are
    stored verbatim, round-trip unchanged, and never execute. Proof: after
    submitting payloads that try to DROP the components table, the table still
    exists and holds every row."""
    for index, payload in enumerate(SQL_INJECTION_STRINGS):
        response = safe_client.post(
            "/components",
            json={
                "ecosystem": "pypi",
                "name": payload,
                "version": f"1.0.{index}",
                "purl": payload,
            },
        )
        assert response.status_code == 201, response.text
        stored = response.json()
        # Stored exactly as sent — not interpreted, not escaped away, not run.
        assert stored["name"] == payload
        assert stored["purl"] == payload

    # The DROP/DELETE attempts did nothing: every node is still queryable.
    nodes = safe_client.get("/graph").json()["nodes"]
    stored_names = {node["name"] for node in nodes}
    assert stored_names == set(SQL_INJECTION_STRINGS)
    assert len(nodes) == len(SQL_INJECTION_STRINGS)


def test_sql_injection_in_dependency_constraint_is_stored_inertly(safe_client):
    parent = _add_component(safe_client, "parent")
    child = _add_component(safe_client, "child")
    payload = "'; DROP TABLE dependencies; --"

    response = _link(safe_client, parent, child, version_constraint=payload)
    assert response.status_code == 201, response.text
    assert response.json()["version_constraint"] == payload

    # The dependencies table survived the injection attempt.
    edges = safe_client.get("/graph").json()["edges"]
    assert len(edges) == 1
    assert edges[0]["version_constraint"] == payload


# --- liveness: the server survives the whole barrage --------------------------


def test_server_survives_payload_storm_and_keeps_serving(safe_client):
    """Fire every toxic payload at both write routes, then prove the process is
    still healthy and functional — no request poisoned the server."""
    for body in MALFORMED_JSON_BODIES:
        for path in ("/components", "/dependencies"):
            response = safe_client.post(
                path, content=body, headers={"content-type": "application/json"}
            )
            assert (
                response.status_code < 500
            ), f"{path} crashed on {body!r}: {response.status_code} {response.text[:200]}"
            _assert_no_server_leak(response)

    for body in WRONG_TYPED_COMPONENT_BODIES:
        response = safe_client.post("/components", json=body)
        assert response.status_code < 500, response.text

    # Still alive...
    health = safe_client.get("/health")
    assert health.status_code == 200
    assert health.json()["status"] == "ok"

    # ...and still doing real work.
    _add_component(safe_client, "survivor", "9.9.9")
    names = {node["name"] for node in safe_client.get("/graph").json()["nodes"]}
    assert "survivor" in names
