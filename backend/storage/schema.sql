-- ============================================================================
-- DependenTree — SQLite schema / initialization script
-- ----------------------------------------------------------------------------
-- Creates the relational model for a dependency graph and its known
-- vulnerabilities. See docs/architecture.md (section 3.2) for the design.
--
-- The graph is a DAG (Directed Acyclic Graph):
--   * NODES are rows in `components`        (a package at a specific version)
--   * EDGES are rows in `dependencies`      (parent depends on child)
--
-- HOW TO APPLY THIS FILE
--   From the project root:
--     sqlite3 dependentree.db < backend/storage/schema.sql
--   Or from Python:
--     conn = sqlite3.connect("dependentree.db")
--     conn.executescript(open("backend/storage/schema.sql").read())
--
-- This script is idempotent: every table uses CREATE TABLE IF NOT EXISTS, so
-- running it twice is safe and will not drop existing data.
--
-- ACYCLICITY NOTE
--   SQL constraints below prevent self-loops (A -> A) and duplicate edges, but
--   they CANNOT prevent a longer cycle (A -> B -> C -> A). Keeping the graph
--   acyclic is the application's job: before inserting an edge parent -> child,
--   verify that `parent` is not already reachable from `child`. That check
--   lives in the storage layer, not here.
-- ============================================================================

-- SQLite does NOT enforce foreign keys unless this is turned on, and it must be
-- set on EVERY connection (it is not stored in the database file). The storage
-- layer must run this pragma right after connecting.
PRAGMA foreign_keys = ON;

-- ----------------------------------------------------------------------------
-- components — the NODES of the dependency graph.
-- One row = one package pinned to one exact version.
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS components (
    id          INTEGER PRIMARY KEY,           -- auto-incrementing rowid
    ecosystem   TEXT    NOT NULL,              -- e.g. 'pypi', 'npm', 'maven'
    name        TEXT    NOT NULL,              -- package name, e.g. 'requests'
    version     TEXT    NOT NULL,              -- exact version, e.g. '2.28.0'
    purl        TEXT,                          -- optional Package URL identifier
    is_root     INTEGER NOT NULL DEFAULT 0,    -- 1 = the scanned project itself
    created_at  TEXT    NOT NULL DEFAULT (datetime('now')),

    -- the same package+version in the same ecosystem is stored only once
    UNIQUE (ecosystem, name, version),

    -- is_root is a boolean: only 0 or 1 allowed
    CHECK (is_root IN (0, 1))
);

-- ----------------------------------------------------------------------------
-- dependencies — the directed EDGES of the graph.
-- A row means: component `parent_id` depends on component `child_id`.
-- This table references `components` twice, which is what turns a flat list of
-- packages into a graph.
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS dependencies (
    id                 INTEGER PRIMARY KEY,
    parent_id          INTEGER NOT NULL,       -- the package that has the dependency
    child_id           INTEGER NOT NULL,       -- the package being depended on
    dep_type           TEXT    NOT NULL DEFAULT 'runtime',
    version_constraint TEXT,                   -- requested range, e.g. '>=2.0,<3.0'

    FOREIGN KEY (parent_id) REFERENCES components (id) ON DELETE CASCADE,
    FOREIGN KEY (child_id)  REFERENCES components (id) ON DELETE CASCADE,

    -- a package cannot depend on itself (blocks the simplest cycle)
    CHECK (parent_id <> child_id),

    -- recognised dependency kinds
    CHECK (dep_type IN ('runtime', 'dev', 'optional', 'build')),

    -- the same edge (of the same kind) is stored only once
    UNIQUE (parent_id, child_id, dep_type)
);

-- ----------------------------------------------------------------------------
-- vulnerabilities — known security advisories.
-- Each row describes an advisory and the version RANGE of a package it affects,
-- expressed as a half-open interval [introduced_version, fixed_version):
--   * introduced_version is the first affected version (inclusive)
--   * fixed_version is the first SAFE version (EXCLUSIVE); NULL = no fix yet
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS vulnerabilities (
    id                 INTEGER PRIMARY KEY,
    external_id        TEXT    NOT NULL UNIQUE, -- 'CVE-2023-1234', 'GHSA-xxxx', etc.
    source             TEXT,                    -- where it came from: 'osv','nvd','ghsa'
    ecosystem          TEXT    NOT NULL,        -- must match components.ecosystem
    package_name       TEXT    NOT NULL,        -- affected package name
    introduced_version TEXT,                    -- inclusive lower bound (NULL = from start)
    fixed_version      TEXT,                    -- exclusive upper bound (NULL = unfixed)
    severity           TEXT    NOT NULL DEFAULT 'unknown',
    cvss_score         REAL,                    -- 0.0 .. 10.0
    summary            TEXT,                    -- one-line description
    details            TEXT,                    -- longer description
    published_at       TEXT,                    -- when the advisory was published
    created_at         TEXT    NOT NULL DEFAULT (datetime('now')),

    CHECK (severity IN ('low', 'medium', 'high', 'critical', 'unknown')),
    CHECK (cvss_score IS NULL OR (cvss_score >= 0.0 AND cvss_score <= 10.0))
);

-- ----------------------------------------------------------------------------
-- component_vulnerabilities — the FINDINGS (a many-to-many join).
-- One row links a specific installed component to an advisory that affects it.
-- A component can have many advisories; an advisory can hit many components.
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS component_vulnerabilities (
    id               INTEGER PRIMARY KEY,
    component_id     INTEGER NOT NULL,
    vulnerability_id INTEGER NOT NULL,
    detected_at      TEXT    NOT NULL DEFAULT (datetime('now')),

    FOREIGN KEY (component_id)     REFERENCES components (id)      ON DELETE CASCADE,
    FOREIGN KEY (vulnerability_id) REFERENCES vulnerabilities (id) ON DELETE CASCADE,

    -- don't record the same finding twice
    UNIQUE (component_id, vulnerability_id)
);

-- ----------------------------------------------------------------------------
-- Indexes.
-- Foreign-key columns are NOT auto-indexed in SQLite, so we add indexes on the
-- columns we will filter/join on most: walking the graph and matching advisories.
-- ----------------------------------------------------------------------------
CREATE INDEX IF NOT EXISTS idx_dependencies_parent ON dependencies (parent_id);
CREATE INDEX IF NOT EXISTS idx_dependencies_child  ON dependencies (child_id);
CREATE INDEX IF NOT EXISTS idx_components_name      ON components (name);
CREATE INDEX IF NOT EXISTS idx_vulns_package        ON vulnerabilities (ecosystem, package_name);
CREATE INDEX IF NOT EXISTS idx_findings_component   ON component_vulnerabilities (component_id);
CREATE INDEX IF NOT EXISTS idx_findings_vuln        ON component_vulnerabilities (vulnerability_id);

-- ----------------------------------------------------------------------------
-- Convenience view: every finding, flattened into one readable row.
-- Lets clients/queries read vulnerable components without re-writing the joins.
-- ----------------------------------------------------------------------------
CREATE VIEW IF NOT EXISTS vulnerable_components AS
SELECT
    c.id        AS component_id,
    c.ecosystem,
    c.name      AS component_name,
    c.version   AS component_version,
    v.id        AS vulnerability_id,
    v.external_id,
    v.severity,
    v.cvss_score,
    v.summary,
    cv.detected_at
FROM component_vulnerabilities AS cv
JOIN components      AS c ON c.id = cv.component_id
JOIN vulnerabilities AS v ON v.id = cv.vulnerability_id;
