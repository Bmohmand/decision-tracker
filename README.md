# decision-tracker

Codebases are full of deliberate choices (a pinned version, a suppressed warning, a hardcoded
timeout) whose reasons live in old PR threads or in someone's head. decision-tracker finds them,
recovers *why* from git history, records what has to stay true for each one, and tells a pull
request when it undoes a decision or makes one pointless.

CS146S Aut26 · Bahram Mohmand & Noah Sabbavarapu

**Live:** the [dashboard](https://decision-tracker-bmo-0f17.vercel.app) (read-only) and the
[API](https://decision-tracker-api-cipj.onrender.com/repos) it reads. To see the bot at work, open
the two PRs in [decision-tracker-demo](https://github.com/Bmohmand/decision-tracker-demo/pulls):
[#1](https://github.com/Bmohmand/decision-tracker-demo/pull/1) undoes two decisions, and
[#2](https://github.com/Bmohmand/decision-tracker-demo/pull/2) makes the `urllib3<2` pin stale
without touching it. The API is on a free plan, so its first request after a quiet spell takes
about 30 seconds.

## Try it

Needs Python 3.12 or newer and git, on macOS, Linux, or Windows with Git Bash (activate with
`source .venv/Scripts/activate` there).

```bash
python -m venv .venv && source .venv/bin/activate && pip install -e ".[dev,mcp,llm]"
make demo                                  # a PR that undoes two decisions
make demo DEMO_HEAD=deps/bump-botocore     # a PR that makes a decision stale
```

`make demo` builds a small git repo with history, scans it, and prints the comment a pull request
would get. The second run is the interesting one. Nobody touches the `urllib3<2` pin, but the PR
upgrades the package the pin was there for. An excerpt of its comment:

```
**1 past decision(s) this PR makes stale**

- **STALE version pin** at `requirements.txt:3`: `urllib3<2`
    - assumed: botocore is below 1.31
    - was: botocore declared ==1.29.0 in requirements.txt; assumption <1.31
    - now: botocore declared ==1.31.0 in requirements.txt; assumption <1.31
    - why it was made: Pin urllib3<2: botocore 1.29 breaks on urllib3 2.0 _(commit 4e59986)_
    - decided by: Alice Chen
    - the decision may no longer be needed: keep, supersede or retire it
```

## The two flags

| Flag | Means | Example |
|---|---|---|
| **UNDO** | The PR changes the code that *is* the decision | `urllib3<2` becomes `urllib3==2.2.3` |
| **STALE** | The PR leaves the decision alone but breaks the thing it relied on | botocore goes to 1.31, so the `urllib3<2` pin may no longer be needed |

A STALE flag needs an **assumption**: a statement that has to stay true for the decision to be
right, with a check that plain code can evaluate at any commit. A person pins one with
`dt assume`. A coding agent or the LLM compiler can propose one, and a person approves it. An assumption nobody
approved never flags, and neither does a check that can't tell (unknown).

## How it fits together

```mermaid
flowchart LR
    PR[Pull request] --> ACT[GitHub Action]
    MAIN[Push to main] --> ACT
    CMT[PR or issue comment] --> ACT
    ACT --> PIPE
    CLI[dt CLI] --> PIPE
    AG[Coding agent] --> HOOK[pre-commit hook]
    AG --> MCP[MCP server]
    HOOK --> PIPE
    MCP --> PIPE

    subgraph PIPE["Pipeline: scan, PR check, main sync"]
        DET[Detectors] --> REA[Reason finder]
        REA --> CHK[Checks]
        REA -.->|"optional LLM"| COMP[Assumption compiler]
    end

    PIPE -->|"event first"| STORE[("Event log and tables<br/>Postgres or SQLite")]
    STORE --> API[REST API]
    API --> DASH[Next.js dashboard]
    PIPE --> COM[One PR comment]
    PIPE --> ISS[One issue per stale decision]
```

Two parts may call an LLM, and only when `ANTHROPIC_API_KEY` is set: the reason finder, and the
compiler that proposes an assumption from a recorded reason. Detectors, checks and approvals are
plain code. The design is in [docs/specs/01-assumptions.md](docs/specs/01-assumptions.md).

## Dashboard

`web/` is a Next.js dashboard on top of the API: a repo overview, a page per decision, and an
inbox of flags to answer. To see it with the demo data:

```bash
python scripts/seed_dashboard.py && dt --db sqlite:///.dt-run/dashboard.db serve
cd web && npm install && npm run dev      # second terminal, then open http://localhost:3000
```

![The decision page for a pin that an open PR would make stale](docs/dashboard/decision.png)

Settings, tests and known gaps are in [web/README.md](web/README.md).

## Use it on your own repo

```bash
dt scan path/to/repo                            # find decisions and their reasons
dt assume <decision-id> "botocore is below 1.31" \
    --check "dependency:botocore<1.31" --repo path/to/repo
dt check path/to/repo --base main --head my-branch    # the comment a PR would get
dt serve                                        # the API, for the dashboard
```

Check types are `dependency`, `pattern`, `config_value` and `symbol`. The store is SQLite by
default (`decisions.db`). For Postgres, install `.[postgres]`, set `DATABASE_URL` and `DT_SCHEMA`
(`dt_dev` by default, `dt` for the demo; never `public`), then run
`DT_SCHEMA=dt_dev alembic upgrade head`.

## GitHub Action

`action.yml` at the repo root checks every pull request and keeps **one** comment on it up to
date: decisions the PR may undo (UNDO), decisions it makes stale (STALE), and new decisions to
approve. The flags are saved to the store, so the dashboard shows them too.

```yaml
# .github/workflows/decision-tracker.yml
on: pull_request
permissions:
  contents: read
  pull-requests: write
concurrency:  # one run per PR at a time, so two quick pushes can't post two comments
  group: decision-tracker-${{ github.event.pull_request.number }}
  cancel-in-progress: true
jobs:
  check:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
        with: { fetch-depth: 0 }  # blame needs history to find each decision's reason
      - uses: Bmohmand/decision-tracker@v1
        with:
          database-url: ${{ secrets.DATABASE_URL }}  # postgresql+psycopg://... (session pooler)
          schema: dt
```

`@v1` is the first release and does PR checks only. Push sync and comment commands (below) need
`@main` until the next release tag. If you add `push`, give pushes their own concurrency group
that doesn't cancel, as this repo's [workflow](.github/workflows/decision-tracker.yml) does, so a
sync is never killed halfway.

- **First run:** scans the PR's base commit once to record the repo's decisions
  (`dt scan --at <base> --if-empty`); a repo with none is not rescanned on every run. Pin
  assumptions afterwards with `dt assume` so STALE flags have something to check.
- **Database:** must be at the code's migration head (`dt db-status`). If it's behind, the PR is
  skipped with a warning; migrations run on deploy, never from a PR.
- **Each push:** `dt check` from the base to the PR's merge commit. The comment is found by its
  `<!-- decision-tracker -->` marker and edited. If nothing is flagged and nothing was posted
  before, it stays quiet.
- **Push to the default branch** (add `push: branches: [main]` and `issues: write`): records
  decisions the push added, supersedes or retires the ones whose line it changed (the merge is
  the answer), promotes approved pending assumptions that hold on main, closes the merged PRs'
  flags, and marks a decision `stale` when an assumption goes true to false. Each stale decision
  gets one `decision:stale` issue; answering it in the dashboard closes the issue on the next
  push. Syncs from the last synced commit, so a skipped run is caught up. See
  [spec 02](docs/specs/02-main-and-commands.md).
- **Comment commands** (`.github/workflows/decision-tracker-commands.yml`): in a PR or
  `decision:stale` issue, owners, members and collaborators can reply `/approve <id>`,
  `/approve-assumption <n>`, `/still-valid <id>`, `/retire <id>`, `/supersede <id> <by id>` or
  `/assume <id> "<statement>" --check <type>:<params>`. The login comes from GitHub, never the
  text. The job runs from the default branch and only reads the PR's merge commit as data.
- **Forks:** a fork's PR gets no secrets and a read-only token, so the action notes that in the job
  summary and skips.
- **Inputs:** `database-url` (required), `schema` (default `dt`), `fail-on-flags` (default
  `false`), `python-version`, `github-token`, `comment-author` (default
  `github-actions[bot]`; only that login's marker comment is edited). **Outputs:** `undo`,
  `stale`.
- **`DT_REPO_ID`** is how the Action stores data under `owner/name`. Set it in the Action or an
  MCP config, not in your shell profile: it applies to every `dt` command, so the pre-commit
  hook and `dt scan` would all use that one id.
- This repo runs it on itself: `.github/workflows/decision-tracker.yml`.

## For coding agents

The PR comment arrives after the work is done. A Claude Code pre-commit hook and an MCP server
tell an agent the same thing while it can still change course: the hook blocks a `git commit`
that would raise a flag, and the MCP tools let the agent look up decisions and propose
assumptions. Setup and limits are in [docs/agents.md](docs/agents.md).

## What works

| Part | State |
|---|---|
| Detectors: version pins (including ranges like `>=1,<2`), lint suppressions, skipped tests, tuning constants, HACK/NOTE comments | works |
| Reason finder: inline comment, then the commit that introduced the line | works, LLM pass optional |
| Assumptions and the four check types, validated where they are pinned | works |
| UNDO and STALE flags in one PR comment | works from the CLI and the GitHub Action |
| REST API with a frozen contract ([docs/api/openapi.json](docs/api/openapi.json)) | works |
| Dashboard | works locally |
| MCP server and Claude Code pre-commit hook | works |
| LLM compiler: proposes a pending assumption from a recorded reason during `dt scan` | works, needs `ANTHROPIC_API_KEY`; not measured on live runs yet |
| Push to main: marks a decision stale and opens one `decision:stale` issue for it | works |
| Answering from a PR or issue comment: `/approve`, `/approve-assumption`, `/still-valid`, `/retire`, `/supersede`, `/assume` | works, owners, members and collaborators only |
| Hosted API and dashboard (#43) | not deployed yet |

## How well it works

We replayed the history of httpx, requests and fastapi and compared what the tool would have
said with what later happened to each version pin. The UNDO check fires on nearly every pin
change, which is true almost by construction. Predicting that a pin will be given up is much
harder: a naive stand-in for assumptions caught 6 of fastapi's 161 given-up pins ahead of time.
The numbers and what they do and don't show are in [docs/bench/results.md](docs/bench/results.md).

## Working on this repo

`make check` runs ruff, pyright and the tests with an 85% coverage floor. Read
[CLAUDE.md](CLAUDE.md) and [docs/WORKFLOW.md](docs/WORKFLOW.md) first. Short version: work starts
from an issue, agents (`@claude-bahram`, `@claude-noah`) only build `agent:approved` issues, big
calls go to a `needs-decision` issue and end up in [docs/decisions/](docs/decisions/).
