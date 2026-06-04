"""Contract tests: does the CLI correctly handle the backend's JSON responses?

These verify the boundary between the CLI and the backend in two ways:

  1. The sample payloads the CLI is fed are *validated against the backend's own
     Pydantic schemas* (backend.api.schemas). If the backend's contract changes
     in a way that breaks these shapes, these tests fail — catching drift.

  2. A real DepTreeClient is driven against a MockTransport "fake backend", so we
     test the full path: build request -> receive JSON -> parse -> raise/return.

Together they answer "does the CLI accurately handle backend JSON responses?".
"""

from __future__ import annotations

import httpx
import pytest

from backend.api.schemas import (
    Component,
    Dependency,
    Graph,
    TraversalResult,
)
from clients.cli import formatting
from clients.cli.api_client import (
    IMPACT,
    ApiError,
    BackendUnavailable,
    ComponentExists,
    NotFound,
)

# ---------------------------------------------------------------------------
# Guard the samples against the real contract. If these don't validate, the
# rest of the file is testing a fiction — so assert the shapes up front.
# ---------------------------------------------------------------------------


def test_sample_payloads_match_backend_schemas(component_json):
    """Our test fixtures must be valid instances of the backend's schemas."""
    root = component_json(id=1, name="payment-service", version="1.2.0")
    dependent = {
        **component_json(id=2, name="checkout-service", version="3.1.0"),
        "depth": 1,
    }
    edge = {
        "id": 1,
        "parent_id": 2,
        "child_id": 1,
        "dep_type": "runtime",
        "version_constraint": None,
    }

    # Each .model_validate raises if the shape is wrong — that's the assertion.
    Component.model_validate(root)
    Dependency.model_validate(edge)
    Graph.model_validate({"nodes": [root, dependent], "edges": [edge]})
    TraversalResult.model_validate(
        {"root": root, "direction": "upstream", "nodes": [dependent], "edges": [edge]}
    )


# ---------------------------------------------------------------------------
# add_component
# ---------------------------------------------------------------------------


def test_add_component_parses_created_response(fake_backend, component_json):
    created = component_json(id=7)
    client, requests = fake_backend({("POST", "/components"): (201, created)})

    result = client.add_component(
        ecosystem="pypi", name="payment-service", version="1.2.0"
    )

    assert result == created
    # The CLI must send the body in the shape ComponentCreate expects.
    import json

    sent = json.loads(requests[0].content)
    assert sent["name"] == "payment-service"
    assert sent["version"] == "1.2.0"
    assert sent["ecosystem"] == "pypi"


def test_add_component_maps_409_to_component_exists(fake_backend):
    client, _ = fake_backend(
        {("POST", "/components"): (409, {"detail": "component already exists"})}
    )

    with pytest.raises(ComponentExists):
        client.add_component(ecosystem="pypi", name="requests", version="2.28.0")


def test_add_component_surfaces_validation_error_detail(fake_backend):
    client, _ = fake_backend(
        {("POST", "/components"): (422, {"detail": "version is required"})}
    )

    with pytest.raises(ApiError) as excinfo:
        client.add_component(ecosystem="pypi", name="requests", version="")

    assert "version is required" in str(excinfo.value)


# ---------------------------------------------------------------------------
# traverse (the heart of `deptree check`)
# ---------------------------------------------------------------------------


def test_traverse_parses_traversal_result(fake_backend, component_json):
    root = component_json(id=1, name="payment-service", version="1.2.0")
    dependent = {
        **component_json(id=2, name="checkout-service", version="3.1.0"),
        "depth": 1,
    }
    traversal = {
        "root": root,
        "direction": "upstream",
        "nodes": [dependent],
        "edges": [],
    }
    client, requests = fake_backend(
        {("GET", "/components/1/traverse"): (200, traversal)}
    )

    result = client.traverse(1, IMPACT)

    assert result["nodes"][0]["name"] == "checkout-service"
    # `deptree check` asks for impact -> the API's "upstream" direction.
    assert requests[0].url.params["direction"] == "upstream"


def test_traverse_maps_404_to_not_found(fake_backend):
    client, _ = fake_backend(
        {("GET", "/components/99/traverse"): (404, {"detail": "component not found"})}
    )

    with pytest.raises(NotFound):
        client.traverse(99, IMPACT)


# ---------------------------------------------------------------------------
# find_components_by_name (built on GET /graph)
# ---------------------------------------------------------------------------


def test_find_by_name_filters_the_graph(fake_backend, component_json):
    graph = {
        "nodes": [
            component_json(id=1, name="payment-service", version="1.2.0"),
            component_json(id=2, name="payment-service", version="1.3.0"),
            component_json(id=3, name="requests", version="2.28.0"),
        ],
        "edges": [],
    }
    client, _ = fake_backend({("GET", "/graph"): (200, graph)})

    all_payment = client.find_components_by_name("payment-service")
    one_payment = client.find_components_by_name("payment-service", version="1.3.0")

    assert {match["version"] for match in all_payment} == {"1.2.0", "1.3.0"}
    assert len(one_payment) == 1 and one_payment[0]["id"] == 2


# ---------------------------------------------------------------------------
# network failure
# ---------------------------------------------------------------------------


def test_unreachable_backend_becomes_backend_unavailable(fake_backend):
    def refuse(request):
        raise httpx.ConnectError("connection refused", request=request)

    client, _ = fake_backend({("GET", "/graph"): refuse})

    with pytest.raises(BackendUnavailable):
        client.list_graph()


# ---------------------------------------------------------------------------
# formatting against backend-shaped JSON
# ---------------------------------------------------------------------------


def test_format_impact_lists_dependents_with_hops(component_json):
    traversal = {
        "root": component_json(name="payment-service", version="1.2.0"),
        "direction": "upstream",
        "nodes": [
            {
                **component_json(id=2, name="checkout-service", version="3.1.0"),
                "depth": 1,
            },
            {**component_json(id=3, name="web-frontend", version="8.0.0"), "depth": 2},
        ],
        "edges": [],
    }

    text = formatting.format_impact(traversal)

    assert "Impact of payment-service@1.2.0 — 2 components depend on it:" in text
    assert "checkout-service@3.1.0" in text
    assert "(1 hop)" in text
    assert "(2 hops)" in text


def test_format_impact_when_nothing_depends_on_it(component_json):
    traversal = {
        "root": component_json(name="payment-service", version="1.2.0"),
        "direction": "upstream",
        "nodes": [],
        "edges": [],
    }

    text = formatting.format_impact(traversal)

    assert "nothing depends on it" in text
