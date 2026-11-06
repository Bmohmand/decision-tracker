# 0006: The store uses the spec 01 tables; the alpha tables are dropped

- Status: accepted
- Decided by: Bmohmand (option b of the PR 5 blocker, recorded in HANDOFF.md)
- Date: 2026-11-05

## Context
After PR 3 there were two sets of tables: the alpha's `store.py` (`events`, `decisions` with a
JSON `data` blob) and spec 01's `db.py` (`repos`, `decisions`, `assumptions`, `evaluations`,
`flags`, `events`). Both define `events` and `decisions` with different columns, so they can't
share a database, and assumptions (PR 5b) need a `decisions` row to point at.

## Decision
- `Store` reads and writes the `db.py` models. Its public methods and the alpha `Decision`
  Pydantic model stay the same, so callers (CLI, API, MCP, pipeline) don't change.
- Mapping: `path` → `scope_path`, `commit` → `origin_commit`, `origin` → `origin_login`, the repo
  name → a `repos` row, and the line-level anchor (`path`, `line`, `snippet`, the alpha undo
  `check`) → `anchor` jsonb.
- Alpha `approval` → spec `status`: pending → `pending`, approved → `approved`,
  rejected → `retired` (a human removed it). `stale` / `superseded` aren't produced yet.
- SQLite: `Store` creates the tables on open (zero-setup `dt`, tests). Postgres: Alembic owns the
  tables (`alembic upgrade head`) and `Store` only sets `schema_translate_map` from `DT_SCHEMA`.
- The alpha `EventRow` / `DecisionRow` tables are gone. An old local `decisions.db` from the alpha
  must be deleted and rescanned.

## Assumptions (revisit if any stop being true)
- Nobody has alpha data worth migrating (only local SQLite files and the demo existed).
- "Rejected" for an alpha decision means the same as spec 01's "retire".

## Alternatives considered
- (a) Keep both table sets in separate schemas or databases: two sources of truth, and
  assumptions would need a cross-database foreign key.
- Add a `rejected` value to the spec `status` enum: a schema change for something "retired"
  already covers.
