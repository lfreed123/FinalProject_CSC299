"""The CLI's window onto the backend REST API.

This is the *only* module in the CLI that knows about HTTP. Every method either
returns plain Python data (parsed from the backend's JSON) or raises one of the
typed errors below. Keeping HTTP here means the formatting layer and the command
layer deal only with data, never with status codes or sockets.

The backend has no "find a component by name" endpoint — it addresses components
by integer id. So `find_components_by_name` reads the whole graph (GET /graph)
and filters client-side. That keeps the CLI honest about the architecture: it
uses the public REST API and never reaches into the database.
"""

from __future__ import annotations

import httpx

DEFAULT_API_URL = "http://127.0.0.1:8000"

# Directions understood by GET /components/{id}/traverse. The backend names them
# from the graph's point of view (see backend/services/graph.py):
#   * UPSTREAM   = "what depends on this?"  -> a change's blast radius / impact
#   * DOWNSTREAM = "what does this depend on?" -> its own dependencies
IMPACT = "upstream"
DEPENDENCIES = "downstream"


class ApiError(Exception):
    """Base class for every failure the CLI can report to the user.

    Carries a human-readable message (suitable for printing) rather than a raw
    status code or traceback.
    """


class BackendUnavailable(ApiError):
    """The backend could not be reached at all (process down, wrong URL, …)."""


class ComponentExists(ApiError):
    """Tried to add a component that the backend already stores (HTTP 409)."""


class NotFound(ApiError):
    """The requested resource does not exist (HTTP 404)."""


class BadRequest(ApiError):
    """The backend rejected the request as invalid (HTTP 400 / 422)."""


class BackendBusy(ApiError):
    """The backend was too busy to serve the request (HTTP 503).

    Transient and retryable: under heavy concurrent writes a request can wait
    out the backend's lock backoff and still not get through. The right
    response is to back off and retry, not to treat it as a hard failure.
    """


class DepTreeClient:
    """A thin, typed wrapper around the DependenTree REST API.

    An httpx.Client can be injected (the `http` argument) so tests can supply a
    MockTransport and exercise the full request/response path without a running
    server. In normal use, one is created automatically from `base_url`.
    """

    def __init__(
        self, base_url: str = DEFAULT_API_URL, http: httpx.Client | None = None
    ):
        self._base_url = base_url
        # Inject for tests; otherwise build a real client bound to the base URL.
        self._http = http or httpx.Client(base_url=base_url, timeout=10.0)

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> "DepTreeClient":
        return self

    def __exit__(self, *_exc) -> None:
        self.close()

    # -- low-level request plumbing ------------------------------------------

    def _send(self, method: str, path: str, **kwargs) -> httpx.Response:
        """Issue one request, converting connection failures into ApiError.

        A dead backend raises httpx.RequestError deep in the stack; catching it
        here means callers (and the command layer) never see an httpx exception,
        only our own BackendUnavailable.
        """
        try:
            return self._http.request(method, path, **kwargs)
        except httpx.RequestError as exc:
            raise BackendUnavailable(
                f"could not reach the backend at {self._base_url} "
                f"({exc.__class__.__name__}). Is it running? "
                f"Start it with: uvicorn backend.main:app --reload"
            ) from exc

    # -- components ----------------------------------------------------------

    def add_component(
        self,
        *,
        ecosystem: str,
        name: str,
        version: str,
        purl: str | None = None,
        is_root: bool = False,
    ) -> dict:
        """POST /components — add a node. Returns the stored component dict."""
        response = self._send(
            "POST",
            "/components",
            json={
                "ecosystem": ecosystem,
                "name": name,
                "version": version,
                "purl": purl,
                "is_root": is_root,
            },
        )
        if response.status_code == httpx.codes.CONFLICT:
            raise ComponentExists(
                f"{ecosystem} component '{name}' version {version} already exists"
            )
        self._raise_for_status(response)
        return response.json()

    def list_graph(self) -> dict:
        """GET /graph — the whole graph as {"nodes": [...], "edges": [...]}."""
        response = self._send("GET", "/graph")
        self._raise_for_status(response)
        return response.json()

    def traverse(self, component_id: int, direction: str) -> dict:
        """GET /components/{id}/traverse — trace the graph from one component.

        `direction` is IMPACT (who depends on it) or DEPENDENCIES (what it
        depends on). Returns the backend's TraversalResult dict.
        """
        response = self._send(
            "GET",
            f"/components/{component_id}/traverse",
            params={"direction": direction},
        )
        if response.status_code == httpx.codes.NOT_FOUND:
            raise NotFound(f"component {component_id} not found")
        self._raise_for_status(response)
        return response.json()

    def map_dependency(
        self,
        *,
        parent_id: int,
        child_id: int,
        dep_type: str = "runtime",
        version_constraint: str | None = None,
    ) -> dict:
        """POST /dependencies — add an edge (parent depends on child)."""
        response = self._send(
            "POST",
            "/dependencies",
            json={
                "parent_id": parent_id,
                "child_id": child_id,
                "dep_type": dep_type,
                "version_constraint": version_constraint,
            },
        )
        self._raise_for_status(response)
        return response.json()

    # -- name-based helpers (built on the public endpoints above) ------------

    def find_components_by_name(
        self, name: str, version: str | None = None
    ) -> list[dict]:
        """Look up components by name (optionally pinned to one version).

        The backend addresses components by id, so we pull the graph and filter
        here. Returns every match; the caller decides what to do with 0, 1, or
        many (a name alone can match several versions).
        """
        nodes = self.list_graph()["nodes"]
        matches = [node for node in nodes if node["name"] == name]
        if version is not None:
            matches = [node for node in matches if node["version"] == version]
        return matches

    # -- shared error handling -----------------------------------------------

    @staticmethod
    def _raise_for_status(response: httpx.Response) -> None:
        """Turn any remaining non-2xx response into a typed ApiError.

        Specific cases (404, 409) are handled by callers before this runs; this
        catches everything else and surfaces the backend's `detail` message when
        there is one, so the user sees *why* it failed.
        """
        if response.is_success:
            return
        detail = _detail_of(response)
        if response.status_code in (
            httpx.codes.BAD_REQUEST,
            httpx.codes.UNPROCESSABLE_ENTITY,
        ):
            raise BadRequest(detail)
        if response.status_code == httpx.codes.SERVICE_UNAVAILABLE:
            raise BackendBusy(detail)
        raise ApiError(f"backend returned HTTP {response.status_code}: {detail}")


def _detail_of(response: httpx.Response) -> str:
    """Best-effort extraction of FastAPI's {"detail": ...} error message."""
    try:
        body = response.json()
    except ValueError:
        return response.text or "no error detail"
    detail = body.get("detail") if isinstance(body, dict) else None
    return detail if detail else (response.text or "no error detail")
