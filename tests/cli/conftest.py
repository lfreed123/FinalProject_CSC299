"""Fixtures for the CLI's contract tests.

The core idea: stand up a *fake backend* with httpx.MockTransport and point a
real DepTreeClient at it. This exercises the client's full request-building and
JSON-parsing path — the actual contract with the backend — without needing a
running Uvicorn process or a database.
"""

from __future__ import annotations

import httpx
import pytest

from clients.cli.api_client import DepTreeClient

# A route maps (METHOD, path) to either:
#   * a (status_code, json_body) tuple, or
#   * a callable(request) -> httpx.Response  (for dynamic / error responses).
Route = tuple[int, object]


@pytest.fixture
def fake_backend():
    """Return a factory: routes -> (client, recorded_requests).

    `routes` is a dict keyed by (method, path). The returned `recorded_requests`
    list lets a test assert on exactly what the CLI sent over the wire.
    """

    def build(routes: dict[tuple[str, str], object]):
        recorded_requests: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            recorded_requests.append(request)
            responder = routes.get((request.method, request.url.path))
            if responder is None:
                return httpx.Response(404, json={"detail": "no such route"})
            if callable(responder):
                return responder(request)
            status_code, body = responder
            return httpx.Response(status_code, json=body)

        transport = httpx.MockTransport(handler)
        http = httpx.Client(base_url="http://testserver", transport=transport)
        client = DepTreeClient(base_url="http://testserver", http=http)
        return client, recorded_requests

    return build


@pytest.fixture
def component_json():
    """A component exactly as the backend's Component schema serializes it."""

    def build(**overrides) -> dict:
        component = {
            "id": 1,
            "ecosystem": "pypi",
            "name": "payment-service",
            "version": "1.2.0",
            "purl": None,
            "is_root": False,
        }
        component.update(overrides)
        return component

    return build
