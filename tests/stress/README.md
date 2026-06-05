# Toxic Testing

Load/stress harnesses that hammer a **running** DependenTree backend to expose
behaviour that single-call unit tests can't: what happens under concurrency.

These are not pytest tests — they need a live server and they measure throughput
and failure modes, not the correctness of one call. `pytest` does not collect
this folder, so the normal test run stays fast. The matching *unit* test that
locks in the fix lives at `tests/test_storage_connections.py`.

## stress_components.py — concurrent write storm

Simulates N CLI pipelines (e.g. 50 parallel CI jobs running `deptree add`) all
writing new components at the same instant, to probe SQLite's single-writer file
locking.

**Why it matters.** SQLite allows only one writer at a time. With the default
rollback journal and a zero busy-timeout, the losers of that race get
`OperationalError: database is locked`, which surfaced as an HTTP 500 — a crash.
The fix in `backend/storage/db.py` turns on:

- **WAL (Write-Ahead Logging)** — readers and the one writer stop blocking each
  other.
- **`busy_timeout`** — SQLite's built-in backoff: a blocked writer waits and
  retries instead of failing instantly.

and the write routes now translate any lock that still outlasts the backoff into
a clean, retryable **503** (not a 500). This harness adds a second line of
defence: it retries a 503 with jittered exponential backoff. Net effect — writes
**queue** instead of crashing.

### Run it

```powershell
# Terminal 1 — start the backend (skip --reload; the reloader hurts under load)
uvicorn backend.main:app

# Terminal 2 — run the storm
python -m tests.stress.stress_components                       # 50 x 10 = 500 writes
python -m tests.stress.stress_components --workers 100 --per-worker 20
python -m tests.stress.stress_components --api-url http://127.0.0.1:8000
```

### Reading the result

A healthy run ends in **PASS**: every write persisted, `500 errors = 0`,
`unreachable = 0`, and the row count read back from `/graph` matches. Occasional
`retried 503` entries are fine — that's the queue working. A **FAIL** means lock
crashes (500s) got through, i.e. a writer was dropped instead of queued.

To see the *old* (broken) behaviour for comparison, force the backoff off and
the harness will report 500s:

```powershell
$env:DEPENDENTREE_BUSY_TIMEOUT_MS = "0"; uvicorn backend.main:app
```
