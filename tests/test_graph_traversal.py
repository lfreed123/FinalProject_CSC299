"""Tests for recursive graph traversal and cycle prevention.

Two features are covered here, because they share one piece of logic (walking
the graph):

  1. GET /components/{id}/traverse — recursively trace a component's downstream
     dependencies (what it depends on) or upstream impacts (what depends on it).

  2. Cycle prevention — POST /dependencies must refuse to create an edge that
     would close a loop (A -> B -> A), returning a clear validation error
     instead of silently corrupting the graph into something non-acyclic.

The cycle tests are deliberately thorough: a direct 2-node loop, a self-loop, a
longer transitive loop, and negative controls proving that legitimate
(acyclic) edges are NOT blocked. A final unit test proves the traversal itself
terminates even if a cycle somehow exists in the data, so a single missed check
elsewhere can never hang the server.
"""

from backend.storage import repository


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------
def _add_component(client, name, version="1.0.0", **overrides):
    payload = {"ecosystem": "pypi", "name": name, "version": version}
    payload.update(overrides)
    response = client.post("/components", json=payload)
    assert response.status_code == 201, response.text
    return response.json()


def _map_dependency(client, parent, child):
    """POST an edge parent -> child and return the raw HTTP response (callers
    assert on status, because some of these are expected to be rejected)."""
    return client.post(
        "/dependencies", json={"parent_id": parent["id"], "child_id": child["id"]}
    )


def _build_diamond(client):
    """A small acyclic graph used by the traversal tests:

            A
           / \\
          B   C        (A depends on B and C; B and C both depend on D)
           \\ /
            D
    """
    a = _add_component(client, "a")
    b = _add_component(client, "b")
    c = _add_component(client, "c")
    d = _add_component(client, "d")
    assert _map_dependency(client, a, b).status_code == 201
    assert _map_dependency(client, a, c).status_code == 201
    assert _map_dependency(client, b, d).status_code == 201
    assert _map_dependency(client, c, d).status_code == 201
    return a, b, c, d


# --------------------------------------------------------------------------
# Cycle prevention (the headline behaviour)
# --------------------------------------------------------------------------
def test_direct_two_node_cycle_is_blocked(client):
    a = _add_component(client, "a")
    b = _add_component(client, "b")

    assert _map_dependency(client, a, b).status_code == 201  # A -> B is fine

    response = _map_dependency(client, b, a)  # B -> A closes the loop

    assert response.status_code == 409, response.text
    assert "cycle" in response.json()["detail"].lower()

    # The rejected edge must NOT have been persisted: the graph still has one.
    graph = client.get("/graph").json()
    assert len(graph["edges"]) == 1


def test_self_dependency_is_blocked(client):
    a = _add_component(client, "a")

    response = _map_dependency(client, a, a)  # A -> A is the trivial cycle

    assert response.status_code == 409, response.text
    assert "cycle" in response.json()["detail"].lower()
    assert client.get("/graph").json()["edges"] == []


def test_transitive_cycle_is_blocked(client):
    a = _add_component(client, "a")
    b = _add_component(client, "b")
    c = _add_component(client, "c")

    assert _map_dependency(client, a, b).status_code == 201  # A -> B
    assert _map_dependency(client, b, c).status_code == 201  # B -> C

    response = _map_dependency(client, c, a)  # C -> A would close A->B->C->A

    assert response.status_code == 409, response.text
    assert "cycle" in response.json()["detail"].lower()
    graph = client.get("/graph").json()
    assert len(graph["edges"]) == 2  # C -> A not added


def test_longer_chain_cycle_is_blocked(client):
    nodes = [_add_component(client, name) for name in ("a", "b", "c", "d", "e")]
    for parent, child in zip(nodes, nodes[1:]):  # A->B->C->D->E
        assert _map_dependency(client, parent, child).status_code == 201

    response = _map_dependency(client, nodes[-1], nodes[0])  # E -> A

    assert response.status_code == 409, response.text
    assert len(client.get("/graph").json()["edges"]) == 4


def test_acyclic_edges_are_not_falsely_blocked(client):
    """Negative control: a diamond is perfectly acyclic, so none of its edges
    (nor a shortcut edge B -> C reusing shared nodes) should be rejected."""
    a, b, c, d = _build_diamond(client)

    # B and C both already depend on D; adding B -> C is still acyclic.
    assert _map_dependency(client, b, c).status_code == 201
    assert len(client.get("/graph").json()["edges"]) == 5


# --------------------------------------------------------------------------
# Traversal endpoint correctness
# --------------------------------------------------------------------------
def _depth_by_name(traversal):
    """Map component name -> depth from a traversal response body."""
    return {node["name"]: node["depth"] for node in traversal["nodes"]}


def test_downstream_traversal_lists_transitive_dependencies(client):
    a, b, c, d = _build_diamond(client)

    response = client.get(f"/components/{a['id']}/traverse?direction=downstream")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["root"]["id"] == a["id"]
    assert body["direction"] == "downstream"
    # A depends on B and C (depth 1) and transitively on D (depth 2).
    assert _depth_by_name(body) == {"b": 1, "c": 1, "d": 2}
    assert len(body["edges"]) == 4


def test_upstream_traversal_lists_transitive_impacts(client):
    a, b, c, d = _build_diamond(client)

    response = client.get(f"/components/{d['id']}/traverse?direction=upstream")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["root"]["id"] == d["id"]
    assert body["direction"] == "upstream"
    # D is depended on directly by B and C (depth 1) and transitively by A.
    assert _depth_by_name(body) == {"b": 1, "c": 1, "a": 2}


def test_traverse_defaults_to_downstream(client):
    a, b, c, d = _build_diamond(client)

    response = client.get(f"/components/{a['id']}/traverse")

    assert response.status_code == 200, response.text
    assert response.json()["direction"] == "downstream"
    assert _depth_by_name(response.json()) == {"b": 1, "c": 1, "d": 2}


def test_traverse_leaf_has_no_downstream_dependencies(client):
    a, b, c, d = _build_diamond(client)

    response = client.get(f"/components/{d['id']}/traverse?direction=downstream")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["nodes"] == []
    assert body["edges"] == []


def test_traverse_unknown_component_returns_404(client):
    response = client.get("/components/9999/traverse")

    assert response.status_code == 404, response.text


# --------------------------------------------------------------------------
# Traversal safety: it must terminate even on cyclic data.
# --------------------------------------------------------------------------
def test_traversal_terminates_on_cyclic_data(db_conn):
    """If a cycle ever reaches the database by some other path, the recursive
    traversal must still terminate (a visited-set guard), not loop forever.

    We force a real 2-cycle by inserting both edges directly through the
    storage layer, which (correctly) has no cycle check — that check lives in
    the service layer, exercised by the API tests above. The DB's own
    constraints can't stop this longer loop, which is exactly why traversal
    needs its own guard.
    """
    from backend.services import graph as graph_service

    a = repository.add_component(db_conn, ecosystem="pypi", name="a", version="1.0.0")
    b = repository.add_component(db_conn, ecosystem="pypi", name="b", version="1.0.0")
    repository.add_dependency(db_conn, parent_id=a["id"], child_id=b["id"])
    repository.add_dependency(db_conn, parent_id=b["id"], child_id=a["id"])

    # Each of these would hang on a naive recursive walk; they must return.
    nodes, _edges = graph_service.traverse(db_conn, a["id"], "downstream")
    assert {node["id"] for node in nodes} == {b["id"]}  # A reaches B, then stops

    assert graph_service.reachable_ids(db_conn, a["id"], "downstream") == {b["id"]}
    assert graph_service.reachable_ids(db_conn, b["id"], "downstream") == {a["id"]}

    # And the service would have caught this cycle if asked before inserting.
    assert graph_service.would_create_cycle(db_conn, a["id"], b["id"]) is True
