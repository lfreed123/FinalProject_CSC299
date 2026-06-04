"""DependenTree clients.

Each client (CLI, TUI, Web GUI) is a *thin* caller of the backend's REST API:
it sends an HTTP request and renders the JSON it gets back. Clients never touch
the database or import backend internals (see docs/architecture.md, section 2).
"""
