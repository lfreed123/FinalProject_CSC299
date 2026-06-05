"""Toxic Testing — load/stress harnesses that hammer a *running* backend.

These are deliberately NOT pytest tests: they need a live `uvicorn backend.main:app`
to talk to and they measure behaviour under concurrency, not correctness of a
single call. pytest does not collect this package (no `test_*` files), so a plain
`pytest` run stays fast. Run a harness directly instead, e.g.:

    python -m tests.stress.stress_components --workers 50
"""
