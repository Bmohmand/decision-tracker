# CLAUDE.md (v2, 2026-11-05)

Read this fully before doing anything in this repo. Changelog at the bottom.

## What this is
decision-tracker captures *why* deliberate choices exist in a codebase (version pins, lint
suppressions, skipped tests, tuning constants, HACK/NOTE comments), turns each into a check, and
posts one PR comment when a change breaks one. Owners: Bahram Mohmand (`Bmohmand`) and Noah
Sabbavarapu (`NoahSabb`). Course: CS146S Aut26.

## Architecture
Sources, in order of precedence: `docs/specs/01-assumptions.md` (the current design) →
`docs/decisions/` → `docs/specs/00-architecture.md` (the original proposal + tech spec; a
**historical baseline**, partly overridden, see its header).

### Model (spec 01)
| Term | Meaning | Example |
|---|---|---|
| **Decision** | What we chose and where it lives in the code tree | pin `urllib3<2` (repo level) |
| **Anchor** | The code that *is* the decision; changing it = undoing it | `requirements.txt: urllib3<2` |
| **Assumption** | A statement that must stay true for the decision to be right (0..n per decision) | "botocore is below 1.31" |
| **Check** | Plain code that evaluates an assumption at a commit → true / false / unknown (0..1 per assumption; none = prose only, never flagged) | `dependency` `botocore <1.31` |
| **Flag** | What a PR is told: **UNDO** (anchor changed) or **STALE** (assumption went false) | |

- **Check types (code-only):** `dependency` (both bounds of the declared range; open upper bound
  → unknown + warning; undeclared → unknown), `pattern`, `config_value`, `symbol`. Each check's
  `reads` (files it looks at) is derived from its type + params, never typed by hand.
- **Three ways to pin an assumption**, each with its own validity rule: human `dt assume` →
  approved, must be true at the pin commit (`--force` overrides with a warning); agent via MCP
  `propose_assumption` → pending, must be true at the branch head; LLM from the recorded reason →
  pending, must be true at the origin commit or it is kept as prose only.
- **Unknown never flags. Pending never flags.** Pending assumptions are shown for approval (or
  as *invalid* if false at the merge commit) and promoted on merge to main only if a human
  approved them **and** they are true there.

### Flow
```
GitHub ─▶ Action (PR + push to main) ─┐
coding agents ─▶ mcp_server.py ───────┼─▶ store.py: events (append-only) ─▶ projections
dt CLI / api.py ──────────────────────┘     repos, decisions, assumptions, evaluations, flags

dt scan:   detectors ─▶ reasons ─▶ decision + anchor (+ check, validated at origin commit)
PR check:  diff ─┬─▶ anchors on changed paths ─▶ changed?                         → UNDO
                 └─▶ assumptions whose reads ∩ diff ≠ ∅ ─▶ evaluate at base vs. the
                     PR merge commit: true → false                                → STALE
                     (false at base = already stale, unknown either side = nothing)
           ─▶ one comment per PR: UNDO flags, then STALE flags, then items to approve
push main: re-evaluate at the new commit; promote approved+true pending; STALE marks the
           decision `stale` and opens one GitHub issue (label `decision:stale`)
```
Resolving a stale decision is human-only: still valid / supersede / retire, each an event.

### Modules (`src/decision_tracker/`)
| Module | Role | Calls LLM? |
|---|---|---|
| `detectors/` | regex + `ast` detectors over the files git sees; `place()` sets level/symbol | never |
| `git.py` | blame / show / diff / ls-files via git CLI | never |
| `reasons.py` | inline comment → commit msg (must mention the line) → optional LLM | only if `ANTHROPIC_API_KEY` |
| `checks.py` | build + evaluate checks; reject a check that fails at the decision's origin commit | never |
| `assumptions/compile.py` | reason → proposed assumption (+ check if true at the origin commit), saved pending, provenance `llm` | only if `ANTHROPIC_API_KEY` |
| `pipeline.py` | scan, decision tree, PR check, comment writer | never (LLM wording is backlog) |
| `store.py` | SQLAlchemy event log + projections | never |
| `api.py` / `view.py` | REST endpoints + placeholder HTML view | never |
| `mcp_server.py` | FastMCP tools for coding agents: lookup, `check_change` (diff on a scratch index → UNDO/STALE flags), `propose_assumption` (pending, on the branch). `propose_decision` is a stub | never |
| `cli.py` | the `dt` command | never |

### Storage (decision 0005)
Supabase Postgres is the source of truth: one `DATABASE_URL`, two schemas picked by
`DT_SCHEMA`: `dt` (demo + dogfooding, the Action's default) and `dt_dev` (local dev). Local work
uses `dt_dev` only; never run migrations against `dt`. Never put tables in `public` (Supabase
exposes it over REST). Migrations via Alembic. Tests run on SQLite with the same models, so no
Postgres-only features in the alpha path.

### Built vs. planned
The alpha (v0.1.0a1) has scan, UNDO flags, the API/view and MCP lookup, with SQLite by default.
Assumptions, the four check types, `dt assume`, STALE flags, Alembic, MCP proposals and the
GitHub Action are being built as the stacked PRs listed in `HANDOFF.md` ("Next steps"). Don't
assume a piece exists until the code does.

## Hard rules
1. **LLM boundary.** Only `reasons.py` and `assumptions/compile.py` (and later the comment
   writer) may call the LLM. Detectors, checks, tree lookup and approvals stay plain code.
   LLM output is JSON validated by a Pydantic model before it is saved.
2. **Origin and approval come from the source** (git author, the GitHub login that clicked
   approve), never from text an agent wrote.
3. **Every write hits the event log first.** Never mutate `decisions` without an event.
4. **A check must pass at the decision's origin commit** or it is discarded.
5. Prefer "reason unknown" to a wrong reason. Don't loosen `_mentions_snippet` to make metrics look
   better.

## Commands
```
python -m venv .venv && .venv/bin/pip install -e ".[dev,mcp,llm]"   # setup
make check            # ruff + pyright + pytest — run before every push
make demo             # builds a demo git repo, scans it, prints the PR comment
dt serve --port 8000  # API + alpha web view at http://127.0.0.1:8000
docker compose up     # Postgres + API
```

## How we work (humans + agents) — full detail in docs/WORKFLOW.md
- **Two kinds of agent.** *GitHub* agents (`@claude-bahram`, `@claude-noah` in Actions) can
  implement `agent:approved` issues on their own and open PRs; their commits come from the Claude
  bot. *Local* Claude Code sessions work the same way from our machines.
- **Work starts from an issue.** Only implement issues labelled `agent:approved`. If an issue is
  missing a spec or acceptance criteria, comment with questions and stop.
- **Branches:** `agent/<issue#>-<slug>` for agents, `<name>/<slug>` for humans. Never push to
  `main`. Never merge or approve a PR. Never force-push someone else's branch.
- **PRs:** small (aim < 400 changed lines), link the issue (`Closes #N`), fill the PR template,
  `make check` green. A human from the *other* person reviews when possible.
- **Big calls need a human.** New dependency, new table/column, API shape change, anything that
  contradicts this file or a doc in `docs/decisions/`: open or update an issue labelled
  `needs-decision` with options + trade-offs + your recommendation, and wait.
- **Commit authorship is honest.** Code an agent wrote carries Claude attribution (bot author in
  Actions, `Co-Authored-By: Claude` trailer locally). Code a human wrote by hand has none. Never
  make AI-written commits look human-only, or the reverse. (decision 0004)
- **Record decisions.** When a `needs-decision` issue is resolved, write
  `docs/decisions/NNNN-title.md` (template in that folder). Yes, we dogfood the product.
- **Feature specs first.** Non-trivial features get `docs/specs/NN-name.md` before code.
- **When you are pinged in the team thread** (`@claude-bahram` / `@claude-noah`), answer the
  question, propose tasks as a checklist, and do not start coding unless explicitly asked.

## Style
Python 3.12, type hints everywhere, ruff (line length 100), pyright basic. Tests in `tests/`
use the scripted repo from `scripts/make_demo_repo.sh`; add a case there rather than mocking git.

## Changelog
- v1 (2026-11-05): initial version with alpha architecture, rules, two-agent workflow.
- v2 (2026-11-05): architecture section rewritten from spec 01 (decisions, anchors,
  assumptions, checks, UNDO/STALE flags, storage per decision 0005); `docs/specs/00-architecture.md`
  linked as the historical baseline.
