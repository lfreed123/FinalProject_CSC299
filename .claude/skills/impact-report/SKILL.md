---
name: impact-report
description: >-
  Analyzes the DependenTree dependency graph to find single points of failure
  and writes a markdown impact report. Use when the user asks which services
  break if a library changes, to assess blast radius, find single points of
  failure / critical dependencies, score dependency risk, or produce an impact
  or "what breaks if X has a breaking change" report. Reads the component graph
  from the running FastAPI backend, computes blast-radius and centrality metrics
  for core libraries, and writes a developer-facing markdown report naming the
  dependent microservices that would break. Read-only: it never mutates the
  database.
allowed-tools: Bash, Read, Write, Grep, Glob
---

# Impact Report

Examine the existing dependency graph, compute risk metrics that identify
**single points of failure (SPOFs)**, and write a markdown report warning which
dependent microservices will break if a key core library ships a breaking
change.

This skill is **read-only** with respect to the database: it reads the graph
over the API and writes a `.md` file. It must never POST/PATCH/DELETE graph data
or touch the SQLite file directly (`CLAUDE.md` standard #1).

## Quick path: the `deptree impact` command

For a report on **one named core library**, the CLI already does this end to end
— prefer it over hand-rolling the analysis:

```powershell
python -m clients.cli impact --name <library>                 # print to stdout
python -m clients.cli impact --name <library> --version 2.0.0 # pin an ambiguous name
python -m clients.cli impact --name <library> -o docs/impact-report.md
```

It resolves the library, walks its upstream blast radius via the backend, scores
the risk (tier, blast radius, affected microservices), and renders the markdown
report below. Reach for the manual workflow when the user wants something the
command does not yet do — e.g. ranking **all** components to find the top SPOFs,
or a custom scoring rubric.

## Graph model you are reasoning over

From `backend/storage/schema.sql` and `backend/services/graph.py`:

- A **component** (graph node) is a package at one version: `id`, `ecosystem`,
  `name`, `version`, `is_root`. `is_root = 1` marks a scanned project — treat
  these as the **microservices** at the top of the tree.
- A **dependency** (graph edge) means `parent_id` **depends on** `child_id`.
- Therefore a *core library* is a **child**; the things that would break if it
  changes are its **parents**, transitively. Walking those is an **UPSTREAM**
  traversal ("what depends on this?"). Downstream is the opposite ("what does
  this depend on?") and is *not* what an impact report wants.

> Direction is the easiest thing to get backwards. Blast radius = **upstream**.
> If a metric is counting a library's own dependencies, you walked the wrong way.

## Prerequisites

Backend running and healthy (see `CLAUDE.md` for startup):

```powershell
uvicorn backend.main:app --reload      # in one terminal
curl http://127.0.0.1:8000/health      # expect {"status":"ok"}
```

If `/health` does not answer, stop and ask the user to start the backend — do
not read `dependentree.db` as a fallback.

## Step 1 — Pull the whole graph (one call)

```powershell
curl http://127.0.0.1:8000/graph
```

You get `{ "nodes": [...], "edges": [...] }`. This single payload is enough to
compute every metric locally; you do not need one API call per component. (You
*may* cross-check a specific library's blast radius against
`GET /components/{id}/traverse?direction=upstream`, which returns the same
dependents each tagged with a `depth`.)

## Step 2 — Compute the risk metrics

Build a reverse adjacency map (`child_id -> [parent_id, ...]`) from the edges,
then for each candidate library compute:

| Metric | Meaning | How |
| --- | --- | --- |
| **Direct dependents** | immediate fan-in | count edges where `child_id == lib.id` |
| **Blast radius** | transitive dependents | size of the UPSTREAM-reachable set (BFS over reversed edges) |
| **Affected services** | microservices that break | count of `is_root == 1` nodes inside the blast radius |
| **Max depth** | how far the break propagates | longest hop distance to a dependent |
| **Is a SPOF?** | bottleneck flag | `affected_services >= 1` and the library is itself shared (`direct_dependents >= 2`) |

BFS must use a visited set so it terminates even on unexpected cyclic data —
mirror the approach in `backend/services/graph.py::_bfs`. A compact local
implementation you can adapt:

```python
from collections import deque, defaultdict

def blast_radius(start_id, edges):
    """Ids that transitively DEPEND ON start_id (upstream), start excluded."""
    parents_of = defaultdict(list)          # child_id -> [parent_id, ...]
    for e in edges:
        parents_of[e["child_id"]].append(e["parent_id"])
    seen, queue = set(), deque([start_id])
    while queue:
        current = queue.popleft()
        for parent in parents_of[current]:
            if parent not in seen:
                seen.add(parent)
                queue.append(parent)
    seen.discard(start_id)
    return seen
```

### Risk score and tiers

Use this default scoring (state it in the report so it's transparent; let the
user override the weights/thresholds):

```
risk_score = (affected_services * 10) + blast_radius + direct_dependents
```

| Tier | Condition (first match wins) |
| --- | --- |
| 🔴 **Critical** | `affected_services >= 3` or `blast_radius >= 10` |
| 🟠 **High** | `affected_services >= 1` |
| 🟡 **Medium** | `blast_radius >= 3` |
| 🟢 **Low** | otherwise |

## Step 3 — Pick what to report on

- If the user named a specific core library, report on that one (resolve its
  `ecosystem`/`name`/`version` to a node `id`; if several versions exist, ask
  which, or report each).
- Otherwise, rank **all** non-root components by `risk_score` and report the top
  SPOFs (default: every Critical/High, plus the top 5 overall).

## Step 4 — Write the markdown report

Write to `docs/impact-report.md` (or a path the user gives). Use this template:

```markdown
# Dependency Impact Report

_Generated: <YYYY-MM-DD> · Source: DependenTree graph (<N> components, <M> edges)_

## Summary

<one paragraph: how many SPOFs, the single biggest blast radius, the most
exposed microservice.>

## Single points of failure (ranked)

| Rank | Library | Tier | Risk | Direct dependents | Blast radius | Services affected |
| ---- | ------- | ---- | ---- | ----------------- | ------------ | ----------------- |
| 1 | `name@version` | 🔴 Critical | 48 | 6 | 19 | 4 |
| 2 | ... | | | | | |

## Detail

### 🔴 `name@version`  — Critical

**If this library ships a breaking change, these microservices break:**

- `service-a` (root) — depth 2, via `name → mid-lib → service-a`
- `service-b` (root) — depth 1, direct dependent
- ...

**All transitive dependents:** <count> components (list or collapse if long).

**Recommendation:** pin a compatible version range, add a contract/integration
test at the boundary, and stage the upgrade behind the most-affected service
first.

### (repeat per SPOF)

## Methodology

Blast radius = transitive UPSTREAM dependents (things that depend on the
library). Risk score = `(affected_services * 10) + blast_radius +
direct_dependents`. Tiers: <restate thresholds>.
```

Concrete guidance for the prose:

- **Name the microservices explicitly** — that is the whole point. For each
  affected `is_root` node, show its name and the shortest dependency path from
  the library to it (you have the path from BFS predecessors, or from the
  traverse endpoint's edges).
- Sort affected services by depth (closest blast first).
- Keep recommendations actionable and specific to the finding, not generic.

## Step 5 — Report back

Tell the user where the file was written and give a 2–3 line spoken summary: the
top SPOF, how many services it threatens, and the single most urgent action.

## Guardrails

- Read graph data **only** over HTTP; never run SQL or open the `.db` file.
- This skill **writes one markdown file** and changes nothing else — no edits to
  components, edges, or any backend code.
- Always compute blast radius **upstream**. If a result lists the library's own
  dependencies, the direction is inverted — fix it before writing the report.
- Handle an empty or single-node graph gracefully: report "no single points of
  failure found" rather than emitting an empty table.
