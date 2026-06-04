# DependenTree — Architecture

> **Status:** Foundational blueprint (v0.1). This is a design document, not a record of
> what's built yet. As code lands, keep this file honest — update it when reality drifts.

## 1. What DependenTree does

DependenTree scans a software project, figures out which third-party packages it depends
on (and which packages *those* depend on, and so on), and cross-references that dependency
tree against known security vulnerabilities. The result is a map: "here is everything your
project pulls in, and here is what's known to be dangerous."

A user can ask three questions:

1. **What do I depend on?** — the full dependency tree, direct and transitive.
2. **What's vulnerable?** — which of those dependencies have known CVEs/advisories.
3. **Where did it come from?** — the *path* from your project to a vulnerable package
   (so you know which direct dependency to upgrade to fix it).

## 2. The big idea: one brain, three faces

The most important architectural rule in this project:

> **All real work happens in one backend process. The CLI, the TUI, and the Web GUI are
> thin clients that talk to that backend over a REST API. None of them touch the database
> directly.**

Why this matters:

- **No duplicated logic.** Vulnerability matching is written *once*, in the backend. If we
  wrote it three times (once per client), the three copies would slowly disagree and we'd
  have three sets of bugs.
- **Consistency.** The CLI, TUI, and Web GUI always show the same answer because they ask
  the same source.
- **Each piece stays simple.** A client's only job is "send a request, show the response."
  The backend's only job is "scan, store, analyze, answer." Neither has to know how the
  other works internally.

This is the same shape as a website: a browser (client) never opens the website's database
directly — it asks the server, and the server is the only thing that touches the data.

## 3. The components

### 3.1 Backend process (the "brain")

A single long-running Python program, built with **FastAPI** and served by **Uvicorn**.
Responsibilities:

- **Scanner** — reads a project's manifest (e.g. `requirements.txt`, `package.json`) and
  resolves the dependency tree.
- **Vulnerability matcher** — compares resolved packages + versions against a vulnerability
  data source (e.g. the [OSV.dev](https://osv.dev) database) and records matches.
- **Storage layer** — the *only* code in the whole system allowed to read/write the SQLite
  database. Everything else goes through it.
- **REST API** — the public doorway. Defines the endpoints the clients call.

Internally the backend is layered so responsibilities don't bleed together:

```
API layer (FastAPI routes)   ← validates requests, returns JSON
        │
Service layer (scan, match)  ← the actual logic; knows nothing about HTTP
        │
Storage layer (repository)   ← the only code that runs SQL
        │
   SQLite database
```

A route should never run SQL directly, and the storage layer should never know it's being
called because of an HTTP request. Keeping these separate is what makes the code testable.

### 3.2 Database (SQLite)

A single SQLite file (default: `dependentree.db`). SQLite is a real SQL database that lives
in one file — no separate database server to install or run, which is perfect for a project
this size. Rough starting tables:

| Table             | Holds                                                        |
| ----------------- | ----------------------------------------------------------- |
| `projects`        | each scanned project (name, path, last scanned time)        |
| `packages`        | a package + version (e.g. `requests 2.28.0`)                |
| `dependencies`    | edges: "package A depends on package B" (the tree itself)   |
| `vulnerabilities` | known advisories (CVE id, severity, affected versions)      |
| `findings`        | a join: "this package in this project matches this advisory"|

### 3.3 REST API (the contract)

The boundary between the backend and the clients. A first sketch of the endpoints:

| Method | Path                          | Purpose                                  |
| ------ | ----------------------------- | ---------------------------------------- |
| `POST` | `/scans`                      | start a scan of a project path           |
| `GET`  | `/scans/{id}`                 | check scan status / get summary          |
| `GET`  | `/projects/{id}/tree`         | the full dependency tree (JSON)          |
| `GET`  | `/projects/{id}/findings`     | vulnerabilities found, with paths        |
| `GET`  | `/health`                     | is the backend alive?                    |

The API speaks **JSON** and nothing else. As long as a client can make an HTTP request and
parse JSON, it can be a DependenTree client. That's why we can have three different clients
without changing the backend.

### 3.4 The three clients

All three are interchangeable from the backend's point of view — they're just HTTP callers.

- **CLI** (Typer) — for scripts and quick one-off commands.
  `dependentree scan ./myproject`, `dependentree findings 1`. Prints text/tables. Great for
  automation and CI.
- **TUI** (Textual) — an interactive terminal app. Browse the dependency tree, scroll
  through findings, drill into a vulnerability — all with the keyboard, no mouse, no browser.
- **Web GUI** (React + Vite) — runs in a browser. Best for visualizing the tree graphically
  and for users who aren't comfortable in a terminal. It calls the same REST API via `fetch`.

## 4. Data flow

The end-to-end story of a scan, in words:

1. A user triggers a scan from **any** client (e.g. `dependentree scan ./myproject`).
2. The client sends `POST /scans` to the backend. Its job is now basically done — it waits.
3. The backend's **scanner** reads the project's manifest and resolves the dependency tree.
4. The backend's **matcher** checks each resolved package against the vulnerability source.
5. The **storage layer** writes the tree and the findings into SQLite.
6. The backend responds to the original request (and later `GET` calls) with JSON.
7. The client renders that JSON — as a table (CLI), an interactive view (TUI), or a graph
   (Web GUI).

See [`data-flow.mmd`](./data-flow.mmd) for the source. Rendered:

```mermaid
flowchart TD
    subgraph clients["Clients (thin — HTTP + render only)"]
        CLI["CLI\n(Typer)"]
        TUI["TUI\n(Textual)"]
        WEB["Web GUI\n(React + Vite)"]
    end

    subgraph backend["Backend process (FastAPI / Uvicorn)"]
        API["REST API layer\n(routes, JSON)"]
        SVC["Service layer\n(scanner + matcher)"]
        STORE["Storage layer\n(the only SQL)"]
    end

    DB[("SQLite\ndependentree.db")]
    OSV{{"Vulnerability source\n(e.g. OSV.dev)"}}
    PROJ[/"Scanned project\n(requirements.txt, etc.)"/]

    CLI  -- "HTTP + JSON" --> API
    TUI  -- "HTTP + JSON" --> API
    WEB  -- "HTTP + JSON" --> API

    API  --> SVC
    SVC  -- "read manifest" --> PROJ
    SVC  -- "query advisories" --> OSV
    SVC  --> STORE
    STORE <--> DB
    STORE --> SVC
    SVC  --> API

    API  -- "JSON response" --> CLI
    API  -- "JSON response" --> TUI
    API  -- "JSON response" --> WEB
```

Read the diagram as: **every arrow into the database passes through the storage layer, and
every arrow from a client passes through the REST API.** Those two chokepoints are the whole
design.

## 5. Key decisions (and why)

| Decision                               | Reason                                                        |
| -------------------------------------- | ------------------------------------------------------------ |
| One backend, thin clients              | Write the hard logic once; keep clients trivial and consistent. |
| Clients never touch the DB             | The DB schema can change without breaking three clients.     |
| SQLite (not Postgres/MySQL)            | Zero-setup, single file, plenty for this scale.              |
| REST + JSON boundary                   | Any language/tool can be a client; easy to test with `curl`. |
| Layered backend (API / service / store)| Each layer is testable in isolation; logic isn't tangled with HTTP or SQL. |

## 6. Open questions (decide before/while building)

These are deliberately *not* answered yet — flag them as you go:

- **Scan synchronicity:** is `POST /scans` blocking (wait for the result) or does it return
  a job id immediately and run in the background? (Start blocking; revisit if scans get slow.)
- **Languages/ecosystems supported:** Python only at first, or also npm/Maven/etc.?
- **Vulnerability source:** OSV.dev is a good free default — confirm before wiring it in.
- **Auth:** the v0.1 assumption is the backend runs locally with no auth. Revisit before
  anything is exposed on a network.
