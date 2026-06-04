"""The DependenTree CLI (`deptree`) — a Typer client for the REST backend.

Layered so the parts are independently testable:

  * api_client.py — turns HTTP calls into plain dicts / typed errors.
  * formatting.py — turns those dicts into human-readable text (pure functions).
  * main.py       — wires command-line options to the two modules above.

Run it with:  python -m clients.cli --help
"""
