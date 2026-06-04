"""Integration tests for the backend's REST routing.

These exercise the three core operations of the API over real HTTP (via
FastAPI's TestClient), end to end through the storage layer:

  1. adding a component        -> POST /components
  2. mapping a dependency      -> POST /dependencies
  3. pulling the component graph -> GET  /graph

They are "routing" tests in the sense that they assert each endpoint exists,
accepts the documented request shape, and returns the documented response
shape. They are written BEFORE the route handlers exist, so they fail first
(the routes 404), then drive the minimal implementation that makes them pass.

Each test runs against a throwaway SQLite database (a temp file), so tests are
isolated from each other and never touch the real dependentree.db.
"""


def _add_component(client, **overrides):
    """Helper: POST a component, return its parsed JSON body.

    Keeps each test focused on the one behaviour it's checking instead of
    repeating the same request payload.
    """
    payload = {"ecosystem": "pypi", "name": "requests", "version": "2.28.0"}
    payload.update(overrides)
    response = client.post("/components", json=payload)
    assert response.status_code == 201, response.text
    return response.json()


def test_add_component_route_creates_a_component(client):
    response = client.post(
        "/components",
        json={"ecosystem": "pypi", "name": "requests", "version": "2.28.0"},
    )

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["id"] > 0
    assert body["name"] == "requests"
    assert body["version"] == "2.28.0"
    assert body["is_root"] is False


def test_map_dependency_route_links_two_components(client):
    parent = _add_component(client, name="myapp", version="1.0.0", is_root=True)
    child = _add_component(client, name="requests", version="2.28.0")

    response = client.post(
        "/dependencies",
        json={"parent_id": parent["id"], "child_id": child["id"]},
    )

    assert response.status_code == 201, response.text
    edge = response.json()
    assert edge["parent_id"] == parent["id"]
    assert edge["child_id"] == child["id"]
    assert edge["dep_type"] == "runtime"  # documented default


def test_get_graph_route_returns_nodes_and_edges(client):
    parent = _add_component(client, name="myapp", version="1.0.0", is_root=True)
    child = _add_component(client, name="requests", version="2.28.0")
    client.post(
        "/dependencies",
        json={"parent_id": parent["id"], "child_id": child["id"]},
    )

    response = client.get("/graph")

    assert response.status_code == 200, response.text
    graph = response.json()
    assert {"nodes", "edges"} <= graph.keys()
    assert len(graph["nodes"]) == 2
    assert len(graph["edges"]) == 1
    assert graph["edges"][0]["parent_id"] == parent["id"]


def test_get_graph_route_is_empty_before_anything_is_added(client):
    response = client.get("/graph")

    assert response.status_code == 200, response.text
    graph = response.json()
    assert graph["nodes"] == []
    assert graph["edges"] == []
