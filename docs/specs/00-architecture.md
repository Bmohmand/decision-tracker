# 00: Original proposal and technical spec (Oct 1 / Oct 15, 2026)

> **Historical baseline. Later documents override it.** This is the proposal and tech spec we
> submitted for CS146S, converted from PDF. Where they disagree, these win, in order:
> `docs/specs/01-assumptions.md` → `docs/decisions/*` → this file.
>
> Already overridden:
> - **Storage:** Supabase Postgres (schemas `dt` / `dt_dev`), not self-hosted Postgres 16 (decision 0005).
> - **Agent proposals are pending rows in the DB tied to the branch, not files on the branch**
>   (decision 0005, spec 01). The "propose new ones as files on the branch" line below is out of date.
> - **Assumptions are separate from decisions**, and staleness is the main signal (spec 01).
> - **Delivery for the class:** a GitHub Action, with the GitHub App later (spec 01).
> - **Alpha shortcuts** (git CLI instead of GitPython, `ast` instead of tree-sitter, HTML view instead of Next.js): decision 0001, pending approval.

## Problem
Codebases are full of deliberate choices (pinned versions, suppressed warnings, hardcoded
timeouts), but the reasons live in old PR threads, chats, or someone's head.
- When a reason stops being true, nothing notices. Old workarounds linger, and new changes
  quietly break earlier assumptions.
- Coding agents make it worse. They don't know the history, and their own reasoning is lost once
  the PR opens.

We scope this to code and GitHub PRs, where decisions leave traces we can detect this quarter.

## Target users
Teams of about 3–50 engineers who work through GitHub PRs and use agents like Claude Code and
Cursor. Coding agents are secondary users. Engineers want to know why code is the way it is
before changing it. Reviewers want to catch changes that undermine past decisions before merge.
Nobody will write decision docs by hand, so it has to add close to zero extra work.

## MVP features (the proposal's numbering, used in issues and the alpha doc)
1. **Event log.** Every repo event goes into an append-only Postgres log we can replay.
2. **Code-first capture.** Detectors find decisions in code (version pins, lint suppressions,
   skipped tests, tuning constants, HACK/NOTE comments), and git history finds the reason. Runs
   on the whole repo at install.
3. **Checkable assumptions.** Assumptions become checks where possible (version constraint,
   config value, Semgrep pattern). A check must pass on the commit where the decision was made.
4. **Decision tree.** Each decision sits at a level (repo, module, file, or function) based on
   the code it covers. A PR is only checked against decisions on the code it changes and the
   levels above it, and replacing a decision flags the ones that depend on it.
5. **MCP server.** Agents look up past decisions and propose new ones. *(Proposals: see header.)*
6. **One comment per PR.** Approve the decisions a PR introduces, and flag past ones whose checks
   it breaks.
7. **Origin and approval tracking.** Who came up with each decision, and whether a human approved
   it, based on the source rather than what an agent claims.
8. **Web view.** A decision tree that mirrors the codebase, with history and open challenges.

**Stretch:** capture Claude Code sessions (approved plans, rejected options); assumptions
backed by live metrics; sources beyond code (Slack, Jira, meeting notes); a graph view of how
decisions connect, plus automatic dependency finding.

## Architecture (tech spec, Fig. 1)
- **Install:** detectors scan the repo for decisions. The reason finder reads git blame, commits
  and the linked PR thread to find why. The check builder turns the assumption into a check
  (version constraint, config value, or Semgrep pattern), and keeps it only if it passes on the
  commit where the decision was made.
- **Every event:** each GitHub event is appended to the event log first, so the decision store
  can be rebuilt by replaying it.
- **Every PR:** the PR checker runs the checks for decisions on the changed code and the levels
  above it (function, file, module, repo), then posts one comment. The comment covers new
  decisions to approve, and past decisions whose checks now fail or that depend on a replaced
  one.
- **Agents:** look up decisions through the MCP server and propose new ones. Origin and approval
  come from the source (commit author, who clicked approve), never from what an agent claims.
- **LLM boundary:** only the reason finder, check builder, and comment writer call the LLM.
  Detectors, checks, tree lookup and approvals are plain code, so results are repeatable.

## API design
| Endpoint / tool | In → out |
|---|---|
| `POST /webhooks/github` | GitHub event + signature → 202. Logs the event and queues a job. |
| `POST /repos/{repo}/scan` | repo id → job id. Runs the install scan. |
| `GET /decisions?path=&symbol=` | file path, optional function → decisions at that level and above |
| `GET /decisions/{id}` | id → reason, sources, check, origin, approval, history |
| `POST /decisions/{id}/approve` | id + GitHub login → updated approval status |
| `GET /repos/{repo}/tree` | repo id, optional path → decision tree with counts, for the web view |
| MCP (FastMCP) | `get_decisions(path)`, `explain_decision(id)`, `check_change(diff)`, `propose_decision(...)`. Spec 01 adds `propose_assumption`. |

External services:
- **GitHub API** (App later; an Action for the class) reads code, commits and PR threads, and
  posts the comment.
- **Claude API** gets a snippet, its history and PR thread, and returns the reason plus a
  proposed check as JSON. The JSON is schema-validated before saving.
- **Semgrep** runs pattern checks.

## Planned stack
- **Backend:** Python 3.12, FastAPI, Pydantic, SQLAlchemy + Alembic, a Postgres-backed job queue.
- **Data:** Postgres *(now Supabase)*.
- **Code analysis:** GitPython, tree-sitter, Semgrep, packaging.
- **AI:** Anthropic Python SDK, FastMCP.
- **Web:** Next.js, React, TypeScript, Tailwind.
- **Quality/infra:** pytest, ruff, pyright, Docker, GitHub Actions, Render.

## Success metrics
| Where | Target |
|---|---|
| Replay benchmark on real open-source history | ≥70% of flags correct; ≥50% of known breakages flagged |
| Detected decisions | ≥60% get a reason; ≥40% get a working check |
| Our own repo (dogfooding) | ≤10% of flags dismissed as wrong; PR comment posts within 2 minutes |

## Agent readiness and AI tool plan
- Versioned CLAUDE.md (architecture, data model, rules, exact commands), with each version noted
  and real prompts saved.
- Spec first: each feature gets a short spec in `docs/specs/` before Claude Code builds it.
- Agents check their own work: one command runs lint, types and fast tests on small fixture
  repos. Claude writes tests for the deterministic parts, and we review them.
- CI runs lint, tests, the replay benchmark, Semgrep, and an AI review bot on every PR.
- Dogfooding: the tool runs on our own repo, and its MCP server is connected to Claude Code so
  our agents see past decisions before editing.
