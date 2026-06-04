"""DependenTree backend — application entry point.

Run it with:  uvicorn backend.main:app --reload

This wires the REST API together: each feature lives in its own router under
backend/api/, and create_app() mounts them onto a single FastAPI app. The
clients (CLI, TUI, Web GUI) talk only to these endpoints — never to the
database directly (see docs/architecture.md).
"""

from fastapi import FastAPI

from backend.api import components, dependencies, graph


def create_app() -> FastAPI:
    app = FastAPI(title="DependenTree", version="0.1.0")

    app.include_router(components.router)
    app.include_router(dependencies.router)
    app.include_router(graph.router)

    @app.get("/health", tags=["health"])
    def health() -> dict:
        """Liveness check — confirms the backend process is up."""
        return {"status": "ok"}

    return app


app = create_app()
