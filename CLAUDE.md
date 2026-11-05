# CLAUDE.md (v1, 2026-11-05)

Read this fully before doing anything in this repo. Changelog at the bottom.

## What this is
decision-tracker captures *why* deliberate choices exist in a codebase (version pins, lint
suppressions, skipped tests, tuning constants, HACK/NOTE comments), turns each into a check, and
posts one PR comment when a change breaks one. Owners: Bahram Mohmand (`Bmohmand`) and Noah
Sabbavarapu (`NoahSabb`). Course: CS146S Aut26.

## Architecture (see docs/specs/00-architecture.md for the long version)
```
GitHub webhooks ─▶ api.py (FastAPI) ─▶ store.py  events (append-only) ─▶ decisions (projection)
                                         ▲
dt scan / POST /scan ─▶ pipeline.scan:   detectors ─▶ reasons ─▶ checks (validated at origin commit)
dt check / PR event ─▶ pipeline.check_pr: in_scope(tree) ─▶ checks.evaluate ─▶ render_comment
coding agents ─▶ mcp_server.py (FastMCP) ─▶ store
```
| Module | Role | Calls LLM? |
|---|---|---|
| `detectors/` | regex + `ast` detectors; `place()` sets level/symbol | never |
| `git.py` | blame / show / diff via git CLI | never |
| `reasons.py` | inline comment → commit msg (must mention the line) → optional LLM | only if `ANTHROPIC_API_KEY` |
| `checks.py` | build + evaluate checks; reject a check that fails at the origin commit | never |
| `pipeline.py` | scan, decision tree, PR check, comment writer | never (LLM wording is backlog) |
| `store.py` | SQLAlchemy; SQLite default, Postgres via `DATABASE_URL` | never |
| `api.py` / `view.py` | REST endpoints from the tech spec + placeholder HTML view | never |

## Hard rules
1. **LLM boundary.** Only `reasons.py` (and later the check builder for prose assumptions and the
   comment writer) may call the LLM. Detectors, checks, tree lookup and approvals stay plain code.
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
