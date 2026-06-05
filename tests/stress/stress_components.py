"""Toxic Testing — concurrent write storm against POST /components.

Simulates many CLI pipelines (think `deptree add ...` running in 50 parallel CI
jobs) all writing new components to the backend at the same instant. The point
is to find out what SQLite's single-writer file locking does under that load:

  * BEFORE the storage layer enabled WAL + busy_timeout, concurrent writers
    raced for the database lock and the loser got `OperationalError: database is
    locked`, which escaped as an HTTP 500 — a crash, from the client's view.
  * AFTER the fix (backend/storage/db.py), writers QUEUE: WAL keeps readers and
    the one writer out of each other's way, and busy_timeout makes a blocked
    writer wait-and-retry instead of failing. If contention ever still outlasts
    the backoff window, the route returns a clean, retryable 503 instead of a
    500, and this harness retries it with its own jittered backoff.

A healthy run therefore writes every component with ZERO server errors (500s)
and ZERO unreachable errors. Any 503s should be rare and should clear on retry.

This harness is a *thin client*: it goes through the public REST API via the
same DepTreeClient the real CLI uses. It never touches the database (CLAUDE.md
standard #1).

Usage (with the backend already running in another terminal):

    uvicorn backend.main:app                 # terminal 1 (no --reload for load!)
    python -m tests.stress.stress_components # terminal 2

    python -m tests.stress.stress_components --workers 50 --per-worker 10
    python -m tests.stress.stress_components --api-url http://127.0.0.1:8000
"""

from __future__ import annotations

import argparse
import random
import sys
import time
import uuid
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from threading import Barrier

import httpx

from clients.cli.api_client import (
    DEFAULT_API_URL,
    ApiError,
    BackendBusy,
    BackendUnavailable,
    ComponentExists,
    DepTreeClient,
)

# Client-side read timeout. Deliberately generous: under a synchronized burst,
# writes legitimately QUEUE behind SQLite's single writer for several seconds —
# that's the backpressure we're testing, not a failure. A tight timeout would
# misreport a slow-but-served request as "unreachable". Overridable via --timeout.
DEFAULT_TIMEOUT_SECONDS = 30.0


def _make_client(api_url: str, timeout: float) -> DepTreeClient:
    """Build a DepTreeClient with an explicit timeout (the default client uses
    a fixed 10s, too tight for a write storm)."""
    return DepTreeClient(
        base_url=api_url, http=httpx.Client(base_url=api_url, timeout=timeout)
    )


# Outcome categories for a single write attempt. Kept as plain strings so the
# summary can just Counter them.
CREATED = "created"  # 201 — the row landed
CONFLICT = "conflict"  # 409 — name already existed (shouldn't happen: names are unique)
FAILED_BUSY = "failed_busy"  # 503 that never cleared, even after retries
SERVER_ERROR = "server_error"  # 500 — the pre-fix "database is locked" crash signature
UNREACHABLE = "unreachable"  # couldn't reach the backend at all

# A hard failure means the backend crashed or was unreachable, not merely busy.
HARD_FAILURES = (SERVER_ERROR, UNREACHABLE)


@dataclass
class WorkerReport:
    """What one simulated pipeline (one worker thread) observed."""

    outcomes: Counter = field(default_factory=Counter)
    retries: int = 0  # how many times a 503 forced a client-side backoff+retry
    latencies: list[float] = field(default_factory=list)  # seconds, terminal attempts


def _post_with_backoff(
    client: DepTreeClient,
    *,
    name: str,
    version: str,
    ecosystem: str,
    max_retries: int,
    base_delay: float,
) -> tuple[str, float, int]:
    """Write one component, retrying a 503 with exponential + jittered backoff.

    Returns (outcome, latency_seconds, retries). The server-side busy_timeout is
    the first line of defence; this client-side retry is the second, so a brief
    503 under a burst becomes an eventual success instead of a reported failure.
    """
    delay = base_delay
    retries = 0
    start = time.perf_counter()
    for attempt in range(max_retries + 1):
        try:
            client.add_component(ecosystem=ecosystem, name=name, version=version)
            return CREATED, time.perf_counter() - start, retries
        except ComponentExists:
            return CONFLICT, time.perf_counter() - start, retries
        except BackendBusy:
            if attempt == max_retries:
                return FAILED_BUSY, time.perf_counter() - start, retries
            # Jittered exponential backoff so the retrying workers don't all
            # stampede the lock again in lockstep.
            time.sleep(delay + random.uniform(0.0, delay))
            delay *= 2
            retries += 1
        except BackendUnavailable:
            return UNREACHABLE, time.perf_counter() - start, retries
        except ApiError:
            # Anything else non-2xx — most importantly the HTTP 500 that a raw
            # "database is locked" produced before the fix. That's the crash we
            # are hunting, so record it distinctly.
            return SERVER_ERROR, time.perf_counter() - start, retries
    # Unreachable in practice (the loop always returns), but keeps types honest.
    return FAILED_BUSY, time.perf_counter() - start, retries


def _run_worker(
    *,
    worker_id: int,
    run_id: str,
    per_worker: int,
    ecosystem: str,
    api_url: str,
    barrier: Barrier,
    max_retries: int,
    base_delay: float,
    timeout: float,
) -> WorkerReport:
    """One simulated CLI pipeline: open a client, wait at the barrier so every
    worker fires its first write at the same instant, then write its batch."""
    report = WorkerReport()
    with _make_client(api_url, timeout) as client:
        # Synchronise the starting gun: maximum simultaneity = maximum contention.
        barrier.wait()
        for index in range(per_worker):
            # Globally unique name so writes never 409 — we want to measure the
            # write path, not dedup. run_id keeps reruns from colliding too.
            name = f"stress-{run_id}-w{worker_id:03d}-{index:04d}"
            outcome, latency, retries = _post_with_backoff(
                client,
                name=name,
                version="1.0.0",
                ecosystem=ecosystem,
                max_retries=max_retries,
                base_delay=base_delay,
            )
            report.outcomes[outcome] += 1
            report.retries += retries
            report.latencies.append(latency)
    return report


def _percentile(values: list[float], pct: float) -> float:
    """Simple nearest-rank percentile (no numpy dependency)."""
    if not values:
        return 0.0
    ordered = sorted(values)
    rank = max(0, min(len(ordered) - 1, int(round((pct / 100.0) * len(ordered)) - 1)))
    return ordered[rank]


def _verify_landed(
    api_url: str, run_id: str, expected_created: int, timeout: float
) -> tuple[int, bool]:
    """Read the graph back and count how many of THIS run's rows actually landed.

    Confirms the writes are really persisted (not just acknowledged) and that the
    count matches what the workers think they created. A read failure here is
    reported as "couldn't verify" (-1) rather than crashing the whole run.
    """
    try:
        with _make_client(api_url, timeout) as client:
            nodes = client.list_graph()["nodes"]
    except ApiError:
        return -1, False
    prefix = f"stress-{run_id}-"
    found = sum(1 for node in nodes if node["name"].startswith(prefix))
    return found, found == expected_created


def run_storm(
    *,
    workers: int,
    per_worker: int,
    ecosystem: str,
    api_url: str,
    max_retries: int,
    base_delay: float,
    timeout: float,
) -> int:
    """Run the write storm and print a report. Returns a process exit code."""
    run_id = uuid.uuid4().hex[:8]
    total = workers * per_worker
    print(
        f"Toxic Testing — write storm\n"
        f"  backend     : {api_url}\n"
        f"  run id      : {run_id}\n"
        f"  workers     : {workers} concurrent pipelines\n"
        f"  per worker  : {per_worker} components\n"
        f"  total writes: {total}\n"
    )

    # Fail fast with a friendly message if the backend isn't up.
    try:
        with _make_client(api_url, timeout) as probe:
            probe.list_graph()
    except BackendUnavailable as exc:
        print(f"Backend not reachable: {exc}", file=sys.stderr)
        return 2

    barrier = Barrier(workers)
    reports: list[WorkerReport] = []
    wall_start = time.perf_counter()
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [
            pool.submit(
                _run_worker,
                worker_id=worker_id,
                run_id=run_id,
                per_worker=per_worker,
                ecosystem=ecosystem,
                api_url=api_url,
                barrier=barrier,
                max_retries=max_retries,
                base_delay=base_delay,
                timeout=timeout,
            )
            for worker_id in range(workers)
        ]
        for future in as_completed(futures):
            reports.append(future.result())
    wall_seconds = time.perf_counter() - wall_start

    totals: Counter = Counter()
    latencies: list[float] = []
    total_retries = 0
    for report in reports:
        totals.update(report.outcomes)
        latencies.extend(report.latencies)
        total_retries += report.retries

    found, all_landed = _verify_landed(api_url, run_id, totals[CREATED], timeout)
    verified_text = (
        "read failed" if found < 0 else f"{found}/{totals[CREATED]} rows read back"
    )

    print("Results")
    print(f"  wall time   : {wall_seconds:.2f}s")
    print(f"  throughput  : {total / wall_seconds:,.0f} writes/sec")
    print(f"  created     : {totals[CREATED]}")
    print(f"  conflict    : {totals[CONFLICT]}")
    print(f"  retried 503 : {total_retries} (cleared on retry)")
    print(f"  failed 503  : {totals[FAILED_BUSY]} (never cleared)")
    print(f"  500 errors  : {totals[SERVER_ERROR]}  <- 'database is locked' crash")
    print(f"  unreachable : {totals[UNREACHABLE]}")
    print(
        f"  latency     : p50 {_percentile(latencies, 50) * 1000:.0f}ms  "
        f"p95 {_percentile(latencies, 95) * 1000:.0f}ms  "
        f"max {(max(latencies) if latencies else 0) * 1000:.0f}ms"
    )
    print(f"  verified    : {verified_text} from /graph")

    hard_failures = sum(totals[category] for category in HARD_FAILURES)
    print()
    if hard_failures == 0 and totals[FAILED_BUSY] == 0 and all_landed:
        print(
            "PASS — every write was queued and persisted; no lock crashes. "
            "WAL + busy_timeout held under load."
        )
        return 0
    if hard_failures == 0 and not all_landed:
        print(
            "WARN — no crashes, but some writes did not land. "
            "Check failed_503/conflict counts above."
        )
        return 1
    print(
        "FAIL — the backend returned lock crashes (HTTP 500) or was unreachable. "
        "SQLite serialized writers and a writer was dropped instead of queued."
    )
    return 1


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Hammer POST /components with concurrent pipelines.",
    )
    parser.add_argument(
        "--workers", type=int, default=50, help="concurrent pipelines (default 50)"
    )
    parser.add_argument(
        "--per-worker",
        type=int,
        default=10,
        help="components each worker writes (default 10)",
    )
    parser.add_argument(
        "--ecosystem", default="pypi", help="ecosystem to tag the rows with"
    )
    parser.add_argument("--api-url", default=DEFAULT_API_URL, help="backend base URL")
    parser.add_argument(
        "--max-retries",
        type=int,
        default=5,
        help="client-side retries on a 503 before giving up (default 5)",
    )
    parser.add_argument(
        "--base-delay",
        type=float,
        default=0.05,
        help="initial backoff in seconds, doubled each retry (default 0.05)",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=DEFAULT_TIMEOUT_SECONDS,
        help="per-request client timeout in seconds (default 30)",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    return run_storm(
        workers=args.workers,
        per_worker=args.per_worker,
        ecosystem=args.ecosystem,
        api_url=args.api_url,
        max_retries=args.max_retries,
        base_delay=args.base_delay,
        timeout=args.timeout,
    )


if __name__ == "__main__":
    raise SystemExit(main())
