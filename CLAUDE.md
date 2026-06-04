# CLAUDE.md — DependenTree

Guidance for working in this repository (read by Claude Code, and useful for humans too).

DependenTree is a software dependency & vulnerability mapper. Read
[`docs/architecture.md`](docs/architecture.md) first — it explains the one-backend /
three-clients design that the rest of this file assumes.

> **Heads up:** this is an early-stage project. Some commands below describe how the project
> *will* be run once the matching code/config exists. If a command fails because a file isn't
> there yet, that's expected — create the piece, don't fight the command.

---

## The shape of the repo (planned)

```
DependenTree/
├── backend/            # the one backend process (FastAPI)
│   ├── api/            #   REST routes — HTTP in, JSON out
│   ├── services/       #   scanner + vulnerability matcher (the real logic)
│   ├── storage/        #   the ONLY code that runs SQL
│   └── main.py         #   app entry point
├── clients/
│   ├── cli/            # Typer CLI
│   ├── tui/            # Textual TUI
│   └── web/            # React + Vite Web GUI
├── tests/              # pytest tests, mirroring the structure above
├── docs/               # architecture.md, data-flow.mmd
├── requirements.txt    # Python dependencies
└── CLAUDE.md           # this file
```

---

## Tech stack

| Part      | Tool                          |
| --------- | ----------------------------- |
| Backend   | FastAPI + Uvicorn (Python)    |
| Database  | SQLite (`sqlite3`, stdlib)    |
| CLI       | Typer                         |
| TUI       | Textual                       |
| Web GUI   | React + Vite (JavaScript)     |
| Tests     | pytest                        |
| Formatter | black                         |
| Linter    | ruff                          |

Target **Python 3.11+**.

---

## First-time setup

Run these once after cloning. (Commands are written for **PowerShell** on Windows, since
that's this machine's shell. The non-Windows equivalent is in the comment.)

```powershell
# 1. Create a virtual environment (an isolated, project-local Python)
python -m venv .venv

# 2. Activate it — do this every time you open a new terminal
.\.venv\Scripts\Activate.ps1        # macOS/Linux:  source .venv/bin/activate

# 3. Install Python dependencies
pip install -r requirements.txt

# 4. Web GUI dependencies (only if working on the web client)
cd clients/web; npm install; cd ../..
```

> **What's a virtual environment?** It's a private copy of Python's package list just for
> this project, so installing something here can't break another project (or your system
> Python). You'll know it's active when your prompt shows `(.venv)`.

---

## Everyday commands

### Run the backend (start this first — the clients need it)

```powershell
uvicorn backend.main:app --reload
```

This serves the REST API at `http://127.0.0.1:8000`. `--reload` restarts it automatically
when you edit a file. Visit `http://127.0.0.1:8000/docs` for FastAPI's auto-generated,
clickable API documentation — a great way to poke at endpoints without a client.

### Run the clients (in a second terminal, with the backend already running)

```powershell
# CLI — one-off commands
python -m clients.cli scan ./some-project
python -m clients.cli findings 1

# TUI — interactive terminal app
python -m clients.tui

# Web GUI — opens a dev server, usually http://localhost:5173
cd clients/web; npm run dev; cd ../..
```

### Test

```powershell
pytest                      # run all tests
pytest tests/test_x.py      # run one file
pytest -k findings          # run tests whose name matches "findings"
pytest -v                   # verbose: show each test name + pass/fail
```

### Format & lint (run before committing)

```powershell
black .                     # auto-formats your code — just let it
ruff check .                # finds likely bugs & style problems
ruff check . --fix          # auto-fixes the ones it safely can
```

---

## Project standards

These keep the codebase readable and the design intact. None are advanced — they're habits
worth building early.

### 1. Respect the architecture boundaries

This is the most important rule, because breaking it quietly ruins the design:

- **Clients never touch the database or import backend internals.** A client makes an HTTP
  request and renders the JSON it gets back. That's all.
- **Only the `storage/` layer runs SQL.** API routes and services call storage functions;
  they don't write `SELECT`/`INSERT` themselves.
- **Services don't know about HTTP.** A function in `services/` shouldn't take a `Request`
  or return a `Response` — it takes plain data and returns plain data. That's what makes it
  testable.

If you're about to break one of these, stop — it usually means the code belongs in a
different layer.

### 2. Write tests for logic

Anything with real logic (the scanner, the matcher, anything with an `if`/loop that decides
something) gets a test. A good test is small: set up an input, call one function, assert one
expected result. You don't need to test trivial code (a getter, a constant).

### 3. Names say what things are

- Functions are verbs: `resolve_dependencies()`, `match_vulnerabilities()`.
- Variables are nouns: `package_count`, not `pc` or `x`.
- No single-letter names except loop counters (`i`) and math.
- Readable-and-long beats short-and-cryptic. Code is read far more than it's written.

### 4. Comment the *why*, not the *what*

```python
# BAD: restates the code
count = count + 1   # add one to count

# GOOD: explains a non-obvious reason
# OSV returns ranges as [introduced, fixed); the upper bound is exclusive,
# so a version equal to `fixed` is NOT vulnerable.
```

If code needs a comment to explain *what* it does, first try to make the code clearer.

### 5. Small functions, one job each

If a function is longer than a screen or you'd describe it with "...and then it also...",
split it. Small functions are easier to name, test, and reuse.

### 6. Handle errors instead of crashing

The backend talks to files, a network (the vuln source), and a database — all of which can
fail. Catch the realistic failures (file not found, network down, bad manifest) and return
a clear message. Don't let a missing file dump a raw stack trace at the user.

### 7. Don't commit secrets or junk

API keys, tokens, and the like never go in the code — read them from environment variables.
Keep `.venv/`, `__pycache__/`, `node_modules/`, and `*.db` out of git via `.gitignore`.

### 8. Commits: small and described

Commit one logical change at a time with a message that finishes the sentence "This commit
will…": `Add OSV version-range matching`, not `stuff` or `fixes`.

---

## Definition of done (before you call a change finished)

1. It runs (`uvicorn ...` starts; the relevant client works).
2. `pytest` passes.
3. `black .` and `ruff check .` are clean.
4. You didn't cross an architecture boundary (see standard #1).
5. New logic has a test.

---

## When you're stuck

- Check the auto-docs at `/docs` to see exactly what the API expects/returns.
- Read the error message top to bottom — the real cause is often the *last* line.
- Re-read [`docs/architecture.md`](docs/architecture.md): "which layer does this belong in?"
  answers a surprising number of design questions.
