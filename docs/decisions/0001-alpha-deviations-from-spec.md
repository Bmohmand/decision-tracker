# 0001: Alpha shortcuts that deviate from the tech spec

- Status: **proposed** (needs Bahram or Noah to accept; agent-drafted)
- Decided by: —
- Date: 2026-11-05

## Context
The alpha had to be demoable within a day. Four places diverge from the Oct 15 tech spec.

## Decision
| Spec says | Alpha does | Why | Revisit when |
|---|---|---|---|
| Postgres 16 | SQLAlchemy with SQLite default, Postgres via `DATABASE_URL` (compose file provided) | zero-setup `dt` CLI and tests | we deploy to Render or add the job queue |
| GitPython | `git` CLI via subprocess (`git.py`) | only need blame/show/diff | we need object-level history walks (replay benchmark) |
| tree-sitter function boundaries | Python `ast` only | Python repos are the first target | we support a non-Python repo |
| Next.js web view | server-rendered HTML in `view.py` | prove the data model first | the Next.js app is built (backlog) |

## Assumptions
- Our first benchmark repos are Python.
- Nobody depends on `view.py` markup.

## Alternatives considered
Building to spec directly; rejected because it would leave nothing demoable for the alpha.
