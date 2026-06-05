# DependenTree — Security & Architecture Audit

> **Scope:** Backend (`backend/api`, `backend/services`, `backend/storage`), the REST
> boundary, and the SQLite configuration. Focus areas, per the audit request:
> (1) privilege boundaries & route validation, (2) unhandled error propagation that
> could leak system internals, (3) redundant or synchronous database-lock configuration.
>
> **Date:** 2026-06-05 · **Reviewed commit:** `b9d543c` · **Verdict:** healthy for a
> local-only v0.1. No SQL injection, no traceback leakage today. The findings below are
> mostly *hardening* and *defense-in-depth* — read the severity caveats, they matter.

---

## Summary table

| #  | Priority   | Area                | Finding                                                                 |
|----|------------|---------------------|-------------------------------------------------------------------------|
| C1 | **Critical** | Privilege boundary | No authentication/authorization on any route — every write is anonymous |
| C2 | **Critical** | DB lock / concurrency | `busy_timeout` (blocking) + bounded sync threadpool → threadpool starvation under write contention |
| M1 | Medium     | Route validation    | `ecosystem`/`name`/`version` are unconstrained strings (empty, NUL, unbounded length accepted) |
| M2 | Medium     | Error propagation   | Read routes (`/graph`, `/traverse`) don't translate `OperationalError`; inconsistent with write routes |
| M3 | Medium     | DB config redundancy | `PRAGMA journal_mode = WAL` re-issued on every request (hot path); per-request connect with no pooling |
| M4 | Medium     | Resource exhaustion | No pagination / response-size cap on `/graph`; N+1 component reads in `traverse` |
| L1 | Low        | Error propagation   | `database_busy()` mixes *return* and *raise* — confusing control flow |
| L2 | Low        | Error propagation   | No hardened global 500 handler; safe today only because `debug` is left False |
| L3 | Low        | DB config           | Read requests `COMMIT` an empty transaction every time |
| L4 | Low        | Config robustness   | Bad `DEPENDENTREE_BUSY_TIMEOUT_MS` / `DEPENDENTREE_DB` turns every request into a 500 |
| L5 | Low        | Deployment          | Docs prescribe `--reload`; no documented production bind/host guidance |

---

## Critical

### C1 — No privilege boundary: all routes are unauthenticated

**Where:** `backend/main.py`, all of `backend/api/*`.

Every endpoint — including the two **write** routes `POST /components` and
`POST /dependencies` — is open. There is no API key, no auth dependency, no per-route
guard. Anyone who can reach the port can mutate the graph.

`docs/architecture.md §6` explicitly defers this ("the v0.1 assumption is the backend
runs locally with no auth"), and Uvicorn's default bind is `127.0.0.1`, so **today the
exposure is local-only and the risk is contained.** It is filed as Critical because it
is the single change that turns this from "fine on a laptop" into "remote write access to
anyone on the network," and the codebase contains nothing that would *stop* someone from
running `uvicorn ... --host 0.0.0.0`.

**Recommendation**
- Add a single auth dependency (even a shared bearer token read from an env var) and
  attach it to the write routes via `dependencies=[Depends(require_token)]` on the
  routers. Reads can stay open if desired.
- Document the trust boundary in `README`/`CLAUDE.md`: "binds to localhost; do **not**
  expose with `--host 0.0.0.0` until auth lands."
- Keep the token in an env var, never in code (CLAUDE.md standard #7).

---

### C2 — `busy_timeout` + bounded sync threadpool can starve the server

**Where:** `backend/storage/db.py:74` (`PRAGMA busy_timeout = 5000`), interaction with
FastAPI's sync-route threadpool.

The routes are `def` (sync), so FastAPI runs each on Starlette's **bounded**
`AnyIO` worker threadpool (default 40). `busy_timeout = 5000` tells SQLite to **block the
calling thread for up to 5 seconds** waiting for a write lock before raising. Under a write
storm, blocked writers each pin a worker thread for up to 5s. Once ~40 requests are parked
in that backoff, *every* route — including read-only `/graph` and `/health` — has no worker
left and the whole server stalls. The 503 translation in `errors.py` only fires *after* the
full 5s wait, so the relief valve opens late.

This is the subtle "synchronous lock configuration" the audit asked about: the lock wait is
correct for *avoiding spurious failures*, but combined with sync routes + a bounded pool it
converts write contention into a whole-service latency cliff. The existing
`tests/stress/` storm exercises throughput but a sustained-writer scenario would surface this.

**Recommendation (pick one, in order of preference)**
1. Lower `busy_timeout` to a few hundred ms and let the client retry on the 503 (the CLI
   already models `BackendBusy` as retryable) — caps how long a thread can be held.
2. Serialize writes through a single short-lived path (e.g. a small dedicated write
   connection / queue) so reads never compete for worker threads.
3. Raise the threadpool limit *and* lower the timeout together; raising it alone just moves
   the cliff.

Document the chosen ceiling: `max held threads ≈ pool_size`, `worst-case stall ≈ busy_timeout`.

---

## Medium

### M1 — Unconstrained string fields on write routes

**Where:** `backend/api/schemas.py` — `ComponentCreate.ecosystem/name/version`,
`DependencyCreate.version_constraint`, `ComponentCreate.purl`.

These are bare `str`. The schema accepts `""`, pure whitespace, embedded NUL bytes, and
arbitrarily long values. The toxic-payload suite *confirms* this: a NUL-bearing name and
SQL-injection text both round-trip and are stored (they're inert as data — good — but they
are still **accepted**, not rejected). Consequences: junk/empty nodes pollute the graph, and
an unbounded-length field is a cheap memory/storage amplification vector on an
unauthenticated write route (compounds C1/C2).

**Recommendation**
- Constrain at the Pydantic boundary so bad input is a clean 422 before it touches storage:
  ```python
  from pydantic import StringConstraints
  from typing import Annotated
  NonEmptyStr = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=256)]
  ```
  Apply to `ecosystem`, `name`, `version` (and a sane cap on `purl`/`version_constraint`).
- Consider rejecting control characters (`\x00`) explicitly — they're valid in SQLite TEXT
  but never legitimate in a package name.

### M2 — Read routes don't translate `OperationalError`

**Where:** `backend/api/graph.py:17`, `backend/api/components.py:50` (`traverse_component`).

The write routes wrap storage calls in `except sqlite3.OperationalError → database_busy()`,
turning a transient lock into a clean retryable 503. The **read** routes (`GET /graph`,
`GET /components/{id}/traverse`) do not. A lock or other `OperationalError` on a read
propagates to FastAPI's default 500. Under WAL reads rarely lock, so this is latent rather
than active — but it's an inconsistency: identical failure, two different client-visible
outcomes (retryable 503 vs. opaque 500).

**Recommendation**
- Route reads through the same `database_busy()` translation, or (cleaner) install one app-
  level handler for `sqlite3.OperationalError` so every route inherits the mapping and the
  per-route `try/except` boilerplate disappears. See L1/L2 — these three want to be solved
  together.

### M3 — Redundant per-request `journal_mode = WAL` and no connection reuse

**Where:** `backend/storage/db.py:70-75` (`connect`), called once per request by `get_db`.

WAL is a **persistent property of the database file**; once set it survives. The code's own
comment acknowledges re-setting it is "a cheap confirmation, not a reset" — but it still
issues the pragma (a write to the DB header path) on *every* request's fresh connection,
alongside opening a new file handle and running four pragmas each time. That's redundant
hot-path work, and issuing `journal_mode` while another connection holds the WAL writer can
momentarily contend. (Credit where due: the schema-init double-checked-lock in
`_ensure_schema` already solved the *worse* version of this for DDL — apply the same
"do-it-once" instinct here.)

**Recommendation**
- Set the file-level pragma (`journal_mode = WAL`) **once at startup**, not per request.
  Keep only the genuinely per-connection pragmas (`foreign_keys`, `busy_timeout`,
  `synchronous`) in `connect()`.
- Consider a small connection pool / a module-level connection factory so each request
  isn't paying for `open + 4 pragmas + close`. Keep the one-connection-per-request thread
  safety story intact (the `check_same_thread=False` rationale in the docstring is correct
  and worth preserving).
- **Non-finding (commend):** `synchronous = NORMAL` is the *correct* durable pairing with
  WAL — do **not** "fix" it to FULL unless last-commit durability on power loss becomes a
  requirement. The current setting is right.

### M4 — No pagination or response cap; N+1 reads in traversal

**Where:** `backend/api/graph.py` (`get_graph`), `backend/services/graph.py:85-91`
(`traverse`).

`GET /graph` returns *every* node and edge in one unbounded payload. `traverse` calls
`repository.get_component` once per reached node (N+1 query pattern) inside the result
build. On a large graph this is a memory/latency hazard, and on an unauthenticated route it
compounds C1.

**Recommendation**
- Add `limit`/`offset` (or cursor) params to `/graph`, with a server-side max page size.
- In `traverse`, fetch reached components in a single `WHERE id IN (...)` storage call
  instead of one query per id.

---

## Low

### L1 — `database_busy()` both returns and raises
**Where:** `backend/api/errors.py:16-36`. The helper *returns* an `HTTPException` for the
lock case but *raises* the original `exc` for everything else, and callers write
`raise database_busy(exc)`. It works, but a function that sometimes returns its result and
sometimes raises before returning is a control-flow trap for the next maintainer.
**Recommendation:** make it total — always `raise` inside, or always `return` an exception
to be raised. Folding this into an app-level exception handler (M2/L2) removes the ambiguity
entirely.

### L2 — No hardened global 500 handler
**Where:** `backend/main.py`. Today nothing leaks: FastAPI's default 500 returns
`{"detail":"Internal Server Error"}` with no traceback, and the toxic suite proves no
internals escape. That safety rests entirely on `debug` staying False. There's no explicit,
tested guarantee.
**Recommendation:** add an `@app.exception_handler(Exception)` that logs the real error
server-side and returns a fixed, internals-free body — defense-in-depth so a future
`debug=True` or a stray `str(exc)` in a response can't regress the no-leak property the
toxic tests assert.

### L3 — Read requests commit an empty transaction
**Where:** `backend/storage/db.py:136-137`. `get_db` does `yield conn; conn.commit()` for
*every* request, including pure reads (`/graph`, `/traverse`). A COMMIT with no pending
writes is nearly free but unnecessary, and it muddies the read/write distinction.
**Recommendation:** only commit when the handler actually wrote, or split read vs. write
dependencies. Minor.

### L4 — Bad env-var config fails every request with a 500
**Where:** `backend/storage/db.py:37-38, 74`. `int(os.environ[...])` raises `ValueError` on
a non-numeric `DEPENDENTREE_BUSY_TIMEOUT_MS`; an unopenable `DEPENDENTREE_DB` raises inside
`connect()` *before* `get_db`'s `try`, so it surfaces as a 500 on every request rather than
a clear startup failure.
**Recommendation:** validate these once at startup (fail fast with a readable message)
instead of per request. Note: the `f"PRAGMA busy_timeout = {...}"` interpolation is **not**
an injection vector because the value is forced through `int()` first — that's correctly
done; the only gap is the error UX.

### L5 — Docs prescribe `--reload`; no production bind guidance
**Where:** `CLAUDE.md`, `docs/architecture.md`. The run command is `uvicorn ... --reload`,
which is a dev-only flag, and nothing documents the intended production host/port or warns
against `--host 0.0.0.0` before C1 is resolved.
**Recommendation:** add a one-line "Running in production" note: drop `--reload`, keep the
localhost bind until auth exists.

---

## What's already done right (don't regress these)

- **No SQL injection.** Every query in `repository.py` is parameterized; the toxic suite
  proves injection strings are stored as inert data. Storage is the *only* SQL layer, per
  the architecture — boundary held.
- **Cycle protection** (`would_create_cycle`) is enforced server-side, not just in the CLI,
  and BFS traversal is cycle-safe via a visited set regardless of DB contents.
- **Schema init** is correctly done once-per-path with double-checked locking, not per
  request — exactly the fix M3 asks you to extend to `journal_mode`.
- **Error mapping on writes** already distinguishes 409 (conflict) / 400 (bad FK/self-loop)
  / 503 (busy) cleanly, and the `database_busy` helper deliberately re-raises non-lock
  `OperationalError`s instead of masking real bugs as transient.
- **No traceback leakage today**, asserted by `tests/test_toxic_payloads.py`'s
  `SERVER_LEAK_SIGNATURES` checks.

---

## Suggested fix order

1. **C2 + M2 + L1 + L2 together** — one app-level `sqlite3.OperationalError`/`Exception`
   handler plus a `busy_timeout` retune cleans up four findings and removes per-route
   boilerplate.
2. **M1** — add Pydantic string constraints (small, self-contained, high value on an
   unauthenticated write route).
3. **M3 + L3** — move `journal_mode` to startup; stop committing reads.
4. **C1** — add token auth before any non-local deployment; until then, document the
   localhost-only boundary loudly.
5. **M4, L4, L5** — pagination, fail-fast config validation, prod run notes.
