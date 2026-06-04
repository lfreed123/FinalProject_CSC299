"""Headless tests for the Textual dashboard.

Textual apps are tested with the Pilot harness (`app.run_test()`), which drives
the app with a simulated terminal — no real TTY needed. Each test injects a fake
API so we can assert the dashboard lands in the right state for empty, loaded,
loading, and error responses.

We wrap each async test in `asyncio.run(...)` so the suite needs no extra plugin
(pytest-asyncio) or config — it runs under the project's plain pytest setup.
"""

from __future__ import annotations

import asyncio
import threading
import time

from textual.widgets import ContentSwitcher, DataTable, Static

from clients.cli.api_client import BackendUnavailable
from clients.tui.app import EMPTY, ERROR, LOADED, LOADING, DashboardApp

# ---------------------------------------------------------------------------
# Test doubles
# ---------------------------------------------------------------------------


class FakeApi:
    """Stand-in for DepTreeClient with just the two methods the TUI calls.

    `gate` (a threading.Event) lets a test hold `list_graph` open to observe the
    loading state; `error` makes it raise instead of returning.
    """

    def __init__(self, graph=None, error=None, gate=None):
        self._graph = graph or {"nodes": [], "edges": []}
        self._error = error
        self._gate = gate

    def list_graph(self):
        if self._gate is not None:
            self._gate.wait()
        if self._error is not None:
            raise self._error
        return self._graph

    def traverse(self, component_id, direction):
        node = next(
            (n for n in self._graph["nodes"] if int(n["id"]) == int(component_id)),
            None,
        )
        root = node or _node(id=component_id)
        return {"root": root, "direction": direction, "nodes": [], "edges": []}


def _node(**overrides):
    node = {
        "id": 1,
        "ecosystem": "pypi",
        "name": "payment-service",
        "version": "1.2.0",
        "purl": None,
        "is_root": False,
    }
    node.update(overrides)
    return node


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _state(app) -> str:
    return app.query_one("#switcher", ContentSwitcher).current


async def _wait_until(pilot, predicate, timeout: float = 3.0) -> bool:
    """Pump the app until `predicate()` is true or we run out of time."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        await pilot.pause()
        if predicate():
            return True
    return predicate()


# ---------------------------------------------------------------------------
# State tests
# ---------------------------------------------------------------------------


def test_empty_state_when_backend_has_no_components():
    async def scenario():
        app = DashboardApp(api=FakeApi(graph={"nodes": [], "edges": []}))
        async with app.run_test() as pilot:
            assert await _wait_until(pilot, lambda: _state(app) == EMPTY)

    asyncio.run(scenario())


def test_loaded_state_fills_the_table():
    async def scenario():
        nodes = [
            _node(id=1, name="payment-service", version="1.2.0"),
            _node(id=2, name="checkout-service", version="3.1.0"),
        ]
        edges = [
            {
                "id": 1,
                "parent_id": 2,
                "child_id": 1,
                "dep_type": "runtime",
                "version_constraint": None,
            }
        ]
        app = DashboardApp(api=FakeApi(graph={"nodes": nodes, "edges": edges}))
        async with app.run_test() as pilot:
            assert await _wait_until(pilot, lambda: _state(app) == LOADED)
            table = app.query_one("#components", DataTable)
            assert table.row_count == 2
            # The impact panel auto-loads for the first row (nothing depends on
            # it in this fixture), proving selection -> traverse is wired up.
            body = app.query_one("#impact-body", Static)
            assert await _wait_until(
                pilot, lambda: "Impact of payment-service@1.2.0" in str(body.content)
            )

    asyncio.run(scenario())


def test_loading_state_is_shown_before_data_arrives():
    async def scenario():
        gate = threading.Event()  # holds list_graph open until we release it
        app = DashboardApp(
            api=FakeApi(graph={"nodes": [_node()], "edges": []}, gate=gate)
        )
        async with app.run_test() as pilot:
            # While the fetch is blocked, the dashboard must show its loading view.
            await pilot.pause()
            await pilot.pause()
            assert _state(app) == LOADING

            gate.set()  # let the fetch complete
            assert await _wait_until(pilot, lambda: _state(app) == LOADED)

    asyncio.run(scenario())


def test_error_state_when_backend_is_unreachable():
    async def scenario():
        app = DashboardApp(api=FakeApi(error=BackendUnavailable("backend is down")))
        async with app.run_test() as pilot:
            assert await _wait_until(pilot, lambda: _state(app) == ERROR)
            message = str(app.query_one("#error", Static).content)
            assert "backend is down" in message
            assert "retry" in message.lower()

    asyncio.run(scenario())


def test_refresh_recovers_from_error_to_loaded():
    """Pressing 'r' after a failure re-fetches — the dashboard isn't stuck."""

    async def scenario():
        api = FakeApi(error=BackendUnavailable("backend is down"))
        app = DashboardApp(api=api)
        async with app.run_test() as pilot:
            assert await _wait_until(pilot, lambda: _state(app) == ERROR)

            # Backend comes back; the user hits refresh.
            api._error = None
            api._graph = {"nodes": [_node()], "edges": []}
            await pilot.press("r")
            assert await _wait_until(pilot, lambda: _state(app) == LOADED)

    asyncio.run(scenario())
