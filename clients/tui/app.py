"""The DependenTree dashboard — a Textual app for rapid terminal viewing.

The whole UI is a small state machine with four states, one shown at a time by a
ContentSwitcher:

    loading  -> the first fetch is in flight
    loaded   -> the graph has components: show the table + impact panel
    empty    -> the backend answered, but there are no components yet
    error    -> the backend could not be reached / returned an error

Data is fetched off the event loop with asyncio.to_thread (the DepTreeClient is
synchronous), so the UI never freezes while waiting on HTTP. Selecting a
component fetches its impact (what depends on it) on demand.
"""

from __future__ import annotations

import asyncio
import os

from textual import work
from textual.app import App, ComposeResult
from textual.containers import Center, Horizontal, Vertical, VerticalScroll
from textual.widgets import (
    ContentSwitcher,
    DataTable,
    Footer,
    Header,
    LoadingIndicator,
    Static,
)

from clients.cli import formatting
from clients.cli.api_client import (
    DEFAULT_API_URL,
    IMPACT,
    ApiError,
    DepTreeClient,
)

# These string constants are both the app's state names AND the ids of the
# ContentSwitcher's children, so switching state is just `switcher.current = X`.
LOADING = "loading"
LOADED = "loaded"
EMPTY = "empty"
ERROR = "error"

EMPTY_MESSAGE = (
    "No components yet.\n\n"
    "Add one from another terminal, for example:\n"
    "    python -m clients.cli add --name payment-service --version 1.2.0\n\n"
    "Then press [b]r[/b] to refresh."
)


def default_api_url() -> str:
    """Backend URL, overridable via DEPTREE_API_URL (matches the CLI)."""
    return os.environ.get("DEPTREE_API_URL", DEFAULT_API_URL)


class DashboardApp(App):
    """Interactive dashboard over the DependenTree REST API."""

    CSS = """
    ContentSwitcher { height: 1fr; }

    #loading { height: 1fr; align: center middle; }

    #error, #empty { padding: 2 4; height: 1fr; }
    #error { color: $error; }

    #summary { height: 3; padding: 1 2; background: $panel; }
    #body { height: 1fr; }
    #components { width: 3fr; height: 1fr; }
    #impact {
        width: 2fr;
        height: 1fr;
        border-left: solid $accent;
        padding: 1 2;
    }
    """

    BINDINGS = [
        ("r", "refresh", "Refresh"),
        ("q", "quit", "Quit"),
    ]
    TITLE = "DependenTree"
    SUB_TITLE = "component dashboard"

    def __init__(self, api: object | None = None, api_url: str | None = None) -> None:
        super().__init__()
        # `api` is duck-typed (needs list_graph() and traverse()); tests inject a
        # fake. In normal use we build the real, reusable CLI client.
        self._api = (
            api
            if api is not None
            else DepTreeClient(base_url=api_url or default_api_url())
        )
        self._graph: dict = {"nodes": [], "edges": []}
        self._error = ""

    # -- layout --------------------------------------------------------------

    def compose(self) -> ComposeResult:
        yield Header()
        with ContentSwitcher(initial=LOADING, id="switcher"):
            with Center(id=LOADING):
                yield LoadingIndicator()
            yield Static(id=ERROR)
            yield Static(EMPTY_MESSAGE, id=EMPTY)
            with Vertical(id=LOADED):
                yield Static(id="summary")
                with Horizontal(id="body"):
                    yield DataTable(id="components")
                    with VerticalScroll(id="impact"):
                        yield Static(
                            "Select a component to see its impact.",
                            id="impact-body",
                        )
        yield Footer()

    def on_mount(self) -> None:
        table = self.query_one("#components", DataTable)
        table.cursor_type = "row"
        table.zebra_stripes = True
        table.add_columns("ID", "Name", "Version", "Ecosystem", "Root")
        self.load()

    # -- loading -------------------------------------------------------------

    @work(exclusive=True, group="load")
    async def load(self) -> None:
        """Fetch the whole graph and route to the right state."""
        self._show(LOADING)
        try:
            # The client is synchronous; run it in a thread so the UI stays live.
            graph = await asyncio.to_thread(self._api.list_graph)
        except ApiError as exc:
            self._error = str(exc)
            self._show(ERROR)
            return
        self._graph = graph
        self._render_graph()

    def action_refresh(self) -> None:
        self.load()

    # -- rendering -----------------------------------------------------------

    def _show(self, state: str) -> None:
        self.query_one("#switcher", ContentSwitcher).current = state
        if state == ERROR:
            self.query_one("#error", Static).update(
                f"⚠  Could not load the dashboard.\n\n{self._error}\n\n"
                f"Press [b]r[/b] to retry."
            )

    def _render_graph(self) -> None:
        nodes = self._graph.get("nodes", [])
        edges = self._graph.get("edges", [])
        if not nodes:
            self._show(EMPTY)
            return

        table = self.query_one("#components", DataTable)
        table.clear()
        for node in nodes:
            table.add_row(
                str(node["id"]),
                node["name"],
                node["version"],
                node["ecosystem"],
                "✓" if node.get("is_root") else "",
                key=str(node["id"]),
            )

        self.query_one("#summary", Static).update(_summary_text(len(nodes), len(edges)))
        self._show(LOADED)

        # Show the first component's impact straight away, so the panel is never
        # blank when the dashboard opens.
        table.move_cursor(row=0)
        self.load_impact(int(nodes[0]["id"]))

    def on_data_table_row_highlighted(self, event: DataTable.RowHighlighted) -> None:
        """Moving the cursor to a component loads that component's impact."""
        key = event.row_key
        if key is None or key.value is None:
            return
        self.load_impact(int(key.value))

    @work(exclusive=True, group="impact")
    async def load_impact(self, component_id: int) -> None:
        body = self.query_one("#impact-body", Static)
        body.update("Loading impact…")
        try:
            traversal = await asyncio.to_thread(
                self._api.traverse, component_id, IMPACT
            )
        except ApiError as exc:
            body.update(f"⚠  {exc}")
            return
        body.update(formatting.format_impact(traversal))


def _summary_text(component_count: int, dependency_count: int) -> str:
    """One-line header above the table: counts, correctly pluralized."""
    comps = "component" if component_count == 1 else "components"
    deps = "dependency" if dependency_count == 1 else "dependencies"
    return f"[b]{component_count}[/b] {comps}  ·  [b]{dependency_count}[/b] {deps}"
