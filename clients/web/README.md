# DependenTree — Web GUI

A single-page React + Vite app that visualizes the component map as an
interactive node-link network. Like the CLI and TUI, it is a **thin client**: it
only fetches JSON from the backend's REST API and renders it.

## Prerequisites

- Node.js 18+ (and npm). _Not installed on the original dev machine — install it
  before running the commands below._
- The DependenTree backend running on `http://127.0.0.1:8000`:

  ```powershell
  uvicorn backend.main:app --reload
  ```

## Setup & run

```powershell
cd clients/web
npm install
npm run dev          # opens http://localhost:5173
```

The dev server proxies `/api/*` to the backend (see `vite.config.js`), so the
browser makes same-origin requests — no CORS setup needed on the backend.

## Test & build

```powershell
npm test             # Vitest: layout, API client, and App state rendering
npm run build        # production build into dist/
```

## What it shows

- **Nodes** are components (`name@version`); root components are highlighted.
- **Edges** point from a component to the component it depends on
  (parent → child); hovering a node highlights its connected edges.
- The four UI states are explicit: **loading**, **loaded** (the graph),
  **empty** (backend reachable but no components), and **error** (with a Retry
  button).

## Layout

The node positions come from a small, dependency-free force-directed simulation
in `src/layout.js`. It is a pure, deterministic function, which is why it can be
unit-tested directly (`src/test/layout.test.js`).
