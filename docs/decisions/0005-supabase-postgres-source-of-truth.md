# 0005: Supabase Postgres is the source of truth for decisions and assumptions

- Status: accepted
- Decided by: Bmohmand
- Date: 2026-11-05

## Context
Decisions and assumptions could live as files in each repo (`.decisions/*.json`) or in our own
database. The alpha used SQLite by default (decision 0001).

## Decision
- One hosted Postgres (Supabase free tier, session pooler) holds everything, in schema `dt`.
- SQLite remains only for tests and offline `dt` runs.
- Alembic (the standard SQLAlchemy migration tool) manages migrations. Approved by Bmohmand.
- One Supabase project, two schemas: `dt` (demo/dogfooding) and `dt_dev` (local), chosen by `DT_SCHEMA`.
- Agent proposals are saved as *pending* rows tied to their branch. Human review happens in the
  PR comment instead of a file diff.

## Assumptions (revisit if any stop being true)
- A cross-repo dataset we can query and migrate is worth more than repo-local state.
- The free tier's limits (500 MB, paused after a week idle) are fine through Dec 10.
- Holding code-derived data for other people's repos is acceptable for the class. It's a trust
  question for a real product.

## Alternatives considered
- `.decisions/` files in the repo: reviewable in PRs and no server needed, but they add files to
  every repo, are hard to analyze across repos, and each schema change becomes a migration in
  every repo.
- Keep SQLite plus a per-run database for the Action: we'd throw it away later.
