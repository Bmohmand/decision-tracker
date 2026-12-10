# Spec 01: Assumptions and staleness

- Status: **accepted by Bahram 2026-11-05; Noah to review (changes go in a follow-up PR)**
- Replaces: the alpha's "line is still there" model as the main signal
- Related: decision 0005 (Supabase as source of truth)

## Why
The alpha stores a decision and checks that its line hasn't changed. That catches someone
*undoing* a decision, but not a decision going *stale*. Stale is the product: the reason a
decision was made stops being true, usually because of a change somewhere else.

> `urllib3<2` was pinned because botocore 1.29 breaks on urllib3 2.0. A later PR bumps botocore
> to 1.31 and never touches the pin. The alpha says nothing. This spec makes it say: "the urllib3
> pin was there for old botocore; this PR upgrades botocore, so the pin can probably go."

## Concepts
| Term | Meaning | Example |
|---|---|---|
| **Decision** | What we chose, and where it lives in the code tree | pin `urllib3<2` (repo level) |
| **Anchor** | The code that *is* the decision; changing it means undoing it | `requirements.txt: urllib3<2` |
| **Assumption** | A statement that must stay true for the decision to be right | "botocore is below 1.31" |
| **Check** | Code that evaluates an assumption at a commit → true / false / unknown | dependency constraint `botocore <1.31` |
| **Flag** | What we tell people | *undo* (anchor changed) or *stale* (assumption went false) |

A decision has 0..n assumptions. An assumption has 0..1 check: one with no check is prose
only. Prose-only assumptions are stored and shown, but never flagged in the alpha.

## Check types (alpha: code-only)
| Type | Params | True when | Reads |
|---|---|---|---|
| `dependency` | `package`, `specifier` | the package's declared version satisfies `specifier` (below) | requirements*.txt, pyproject.toml, setup.cfg |
| `pattern` | `regex`, `globs`, `expect: present\|absent` | the regex matches / doesn't match in any file under `globs` | files under `globs` |
| `config_value` | `file`, `name`, `value` | `NAME = value` in `file` | `file` |
| `symbol` | `file`, `qualname` | that function/class exists (Python `ast`) | `file` |

**Declared version rule (both bounds):** read the declared range `[lo, hi]` (`==X` → `[X, X]`;
`~=1.4` → `[1.4, 2)`; `>=1.29,<1.31` → `[1.29, 1.31)`). The assumption is **true** only if both
ends satisfy it. For an open upper end, the version just below `hi` is the end that's checked.
- No upper bound declared while the assumption has one (`>=1.29` vs `<1.31`) → **unknown +
  warning** ("could install a newer version"), not false.
- Not declared at all → **unknown**. Unknown never flags.
- Limits: ranges are treated as one interval (`!=` holes are ignored). Lockfiles, which give the
  exact installed version, come later.

**Reads** is derived from the type and params, never typed in by hand. It drives the staleness
funnel below.

## Three ways to pin an assumption
| Path | How | Saved as | Validity rule |
|---|---|---|---|
| Human | `dt assume <decision> "<statement>" --check dependency:botocore<1.31`, or `/assume` in a PR comment | approved | must be true at the commit where it's pinned; `--force` to override with a warning |
| Human, dashboard | "Add an assumption" on a decision's page (`POST /decisions/{id}/assumptions`, #127; proposed, decision 0011) | with a check: pending, approved by that login; without one: approved | the API has no checkout, so it isn't evaluated when added: the next push to main promotes it if true there, and shows it as false on main otherwise |
| Agent | MCP `propose_assumption(decision_id, statement, check)` | pending, tied to the agent's branch | must be true at the branch head |
| LLM | the reason finder turns the recorded reason into a check (JSON, Pydantic-validated) | pending | must be true at the decision's origin commit, otherwise dropped to prose-only |

Pending assumptions show up in the PR comment for approval. Approval comes from a human's GitHub
login. An agent's or the LLM's own claim never counts (hard rule 2).

## Staleness funnel (what runs on a PR)
```
PR diff (changed paths)
   │
   ├─▶ anchors on changed paths ───────────▶ re-check anchor ──▶ changed?  → UNDO flag
   │
   └─▶ assumptions whose `reads` ∩ diff ≠ ∅ ─▶ evaluate at base and head
                                                │
                                   true at base, false at head → STALE flag
                                   false at base              → already stale, don't re-flag
                                   unknown on either side     → nothing
```
- **Evaluate at the PR's merge commit** (`refs/pull/N/merge`), not the branch head, so the result
  includes everything already on main. Re-run when the PR or main changes.
- Evaluated: approved assumptions + pending ones from *this* branch.
  - approved: true at base, false at merge commit → **STALE**
  - pending (this branch): false at merge commit → shown as **invalid: conflicts with current
    code**. Pending never produces a stale flag.
- Conflicts between assumptions come out of this for free: two assumptions conflict only if they
  can't both be true at the same commit, and everything is evaluated at the same commit.
- One comment per PR. Undo flags first, then stale flags, then new decisions and assumptions to
  approve.
- On a **push to main**: re-evaluate everything at the new main commit. A pending assumption from
  the merged branch becomes **approved** only if a human approved it *and* it is true at this
  commit. Otherwise it stays pending (never flags). Then run the funnel against the previous main
  commit. A STALE result
  marks the decision `stale` and opens one GitHub issue per stale decision (labels
  `decision:stale`).
- Resolving a stale decision (human only): **still valid** (update the assumption), **supersede**
  (new decision replaces it), or **retire** (remove it). Each one is an event.

## Storage (Supabase Postgres, schema `dt`)
Every write goes to `events` first (hard rule 3). The other tables are projections of it.
```
repos        (id, full_name)
decisions    (id, repo_id, kind, scope_path, symbol, level, anchor jsonb, reason, reason_source,
              origin_login, origin_commit, status[pending|approved|stale|superseded|retired],
              approved_by, branch, created_at)
assumptions  (id, decision_id, statement, check_type, check_params jsonb, reads jsonb,
              provenance[human|agent|llm], status[pending|approved|rejected], branch,
              approved_by, created_at)
evaluations  (assumption_id, commit, value[true|false|unknown], detail, evaluated_at)
flags        (id, repo_id, pr_number, kind[undo|stale], decision_id, assumption_id,
              state[open|dismissed|resolved], resolved_by, created_at)
events       (id, repo_id, type, payload jsonb, actor_login, received_at)
```
- Alembic migrations (approved by Bahram, decision 0005).
- **One database, two schemas:** `dt` (demo + dogfooding, the Action's default) and `dt_dev`
  (local dev). Picked with `DT_SCHEMA`. Same `DATABASE_URL` everywhere.
- Tests run on SQLite. Same SQLAlchemy models, no Postgres-only features in the alpha path.
- The `dt` schema is not exposed by Supabase's REST API.

## Triggers and delivery
- **GitHub Action** (`.github/workflows/decision-tracker.yml`) on `pull_request` and `push` to main.
  It runs `dt check` with the `DATABASE_URL` secret and posts or updates one comment through
  `GITHUB_TOKEN`. On the first run it does `dt scan` to backfill.
- **MCP server** (local, for coding agents): `get_decisions(path)`, `explain_decision(id)`,
  `propose_decision(scope_path, symbol?, reason, assumptions[])`,
  `propose_assumption(decision_id, statement, check)`. Proposals are saved as pending with the
  current branch. Origin is set from the commit or PR author when the branch merges.
- GitHub App: later. Not needed for the demo.

## Demo addition
A new branch in `scripts/make_demo_repo.sh`, `deps/bump-botocore`, changes `botocore==1.29.0`
→ `1.31.0`. The urllib3 pin isn't touched. Expected comment: one STALE flag on the pin, with its
original reason and the assumption that broke.

## Out of scope (alpha)
External or time-based checks, an LLM judge for prose assumptions, cascading invalidation
(`depends_on`), the web approve UI (CLI approve only), the GitHub App, and Semgrep.

## Resolved questions (Bahram, 2026-11-05)
1. Pending assumptions never flag. They are evaluated at the merge commit and shown as invalid if
   false, and they're promoted on merge only if approved and true (see funnel).
2. Dependency checks use both bounds. An open upper bound means unknown + warning.
3. Stale on main opens a GitHub issue.
4. One Supabase project with two schemas (`dt`, `dt_dev`), selected by `DT_SCHEMA`.

## Still open
- Noah's review.
