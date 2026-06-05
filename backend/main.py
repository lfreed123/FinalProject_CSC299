"""DependenTree backend — application entry point.

Run it with:  uvicorn backend.main:app --reload

This wires the REST API together: each feature lives in its own router under
backend/api/, and create_app() mounts them onto a single FastAPI app. The
clients (CLI, TUI, Web GUI) talk only to these endpoints — never to the
database directly (see docs/architecture.md).
"""

from contextlib import asynccontextmanager

import anyio
from fastapi import FastAPI

from backend.api import components, dependencies, graph

# AnyIO (which FastAPI uses) runs every sync (`def`) route on a worker thread
# pool whose default size is only 40. A SQLite writer that loses the lock blocks
# its worker for up to busy_timeout (see storage/db.py) while it waits-and-
# retries, so a burst of concurrent writes can park all 40 default workers and
# starve even read-only routes like /health. We widen the pool so spare workers
# stay available for reads while writers queue. Paired with a bounded
# busy_timeout, no worker is ever held for long.
WORKER_THREAD_CAPACITY = 200


def configure_worker_threadpool(capacity: int = WORKER_THREAD_CAPACITY) -> None:
    """Raise AnyIO's sync-route worker-thread limit to `capacity`.

    Must run inside the event loop (the limiter is loop-local), so create_app
    wires it into the app's startup via the lifespan handler below.
    """
    anyio.to_thread.current_default_thread_limiter().total_tokens = capacity


@asynccontextmanager
async def lifespan(app: FastAPI):
    configure_worker_threadpool()
    yield


def create_app() -> FastAPI:
    app = FastAPI(title="DependenTree", version="0.1.0", lifespan=lifespan)

    app.include_router(components.router)
    app.include_router(dependencies.router)
    app.include_router(graph.router)

    @app.get("/health", tags=["health"])
    def health() -> dict:
        """Liveness check — confirms the backend process is up."""
        return {"status": "ok"}

    return app


app = create_app()
