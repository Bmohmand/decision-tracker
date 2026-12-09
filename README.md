# decision-tracker

Codebases are full of deliberate choices (a pinned version, a suppressed warning, a hardcoded
timeout) whose reasons live in old PR threads or someone's head. decision-tracker finds them,
recovers *why* from git history, turns each into a check, and posts **one PR comment** when a
change undoes one.

CS146S Aut26 · Bahram Mohmand & Noah Sabbavarapu · **alpha (v0.1.0a1)**

## Try it in 30 seconds
```bash
python -m venv .venv && source .venv/bin/activate && pip install -e ".[dev,mcp,llm]"
make demo        # builds a demo repo with history, scans it, checks an agent's "cleanup" branch
dt serve         # http://127.0.0.1:8000 — decision tree web view (after `dt scan <repo>`)
```

`make demo` prints the comment the tool would post on the PR:
```
### decision-tracker
**2 past decision(s) this PR may undo**
- **version pin** at `requirements.txt:3`: urllib3 changed from `<2` to `==2.2.3`
  - why it was made: Pin urllib3<2: botocore 1.29 breaks on urllib3 2.0 (commit 014d918)
  - decided by: Alice Chen
...
```

## Dashboard

`web/` is a Next.js dashboard on top of the API: a repo overview, a page per decision, and an
inbox of open UNDO and STALE flags. To see it with the demo data:

```
python scripts/seed_dashboard.py && dt --db sqlite:///.dt-run/dashboard.db serve
cd web && npm install && npm run dev      # second terminal, then open http://localhost:3000
```

![The decision page for a pin that an open PR would make stale](docs/dashboard/decision.png)

Settings, tests and known gaps are in [web/README.md](web/README.md).

## What works in the alpha
| Feature (proposal MVP #) | State |
|---|---|
| Detectors: pins, suppressions, skipped tests, tuning constants, HACK/NOTE (#2) | ✅ |
| Reason finder: inline comment → introducing commit (#2) | ✅ · LLM pass optional · PR threads ⏳ |
| Checks: version constraint, config value, line-present; validated at origin commit (#3) | ✅ · Semgrep ⏳ |
| Decision tree levels repo / file / function, PR scoping (#4) | ✅ · module level + depends_on ⏳ |
| One PR comment (#6) | ✅ CLI and the GitHub Action (below) · GitHub App ⏳ |
| Event log, approvals, origin from git author (#1, #7) | ✅ · replay ⏳ |
| REST API from the tech spec | ✅ |
| MCP server (#5) | ✅ get / explain / check_change / propose_assumption · propose_decision ⏳ |
| Claude Code pre-commit hook | ✅ blocks a commit that would undo a decision or make one stale |
| Web view (#8) | placeholder server-rendered page; Next.js ⏳ |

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
  push. Syncs from the last synced commit, so a skipped run is caught up. Spec 02.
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

## Stop an agent before it commits
The PR comment arrives after the work is done. The hook and the MCP server tell a coding agent
the same thing while it can still change course.

**Hook.** `.claude/hooks/dt-precommit.sh` is a Claude Code `PreToolUse` hook. When Claude is
about to run `git commit`, it runs `dt check --staged` (or `--worktree` when the same command
also stages files). If the commit would undo a decision or make one stale, the commit is blocked
and Claude is told which decision, why it was made and who made it.

1. Install `dt` and scan the repo once: `dt scan .`
2. Copy `.claude/hooks/dt-precommit.sh` into the repo and `chmod +x` it.
3. Register it in the repo's `.claude/settings.json`, then restart Claude Code:
   ```json
   {
     "hooks": {
       "PreToolUse": [
         {
           "matcher": "Bash",
           "hooks": [
             {
               "type": "command",
               "command": "\"$CLAUDE_PROJECT_DIR\"/.claude/hooks/dt-precommit.sh",
               "timeout": 60
             }
           ]
         }
       ]
     }
   }
   ```

When the change is intended, Claude reruns the commit as `DT_ACK=1 git commit ...`. The hook
then asks *you* to allow it, with the flags in the prompt, so the acknowledgement alone doesn't
let Claude through. In headless runs (`claude -p`, the GitHub agents) there is no one to ask, so
an acknowledged commit is denied there.

The hook is a guardrail for a cooperating agent, not a security boundary. It reads the command
with `shlex` and recognises `git commit` (also `/usr/bin/git`, `git -C <dir>`, inside `( )`, after
`&&`), and checks the working tree instead of the index for `-a`, `-i`/`-o`, a pathspec or an
earlier `git add`. It doesn't see a commit run through `sh -c`, a git alias or a script.

The hook fails open: no Python, no `dt`, no scan, or a crash in the check (a bad `DT_DB`, the
database unreachable) lets the commit proceed. A hook that times out (`timeout: 60`) doesn't
block either, so keep it that way. Set `DT_DB` if the store isn't `decisions.db` in the repo root
(or `DATABASE_URL`). It looks for `dt` on `PATH`, then `.venv/bin/dt`, then
`.venv/Scripts/dt.exe` (Windows); set `DT_BIN` to override.

**MCP server.** `claude mcp add decision-tracker -- python -m decision_tracker.mcp_server`

| Tool | What it does |
|---|---|
| `get_decisions(path)` | decisions on a file plus repo-level ones, with their assumptions |
| `explain_decision(id)` | the full record: reason, source, origin, check, assumptions |
| `check_change(diff)` | the UNDO / STALE flags a diff against HEAD would raise. Applied to a scratch index, never to the checkout |
| `propose_assumption(decision_id, statement, check)` | saves a pending assumption on the current branch. Refused if the check isn't true at the branch head. Never flags until a human approves it and a push to main finds it true |

## Working on this repo
Read [CLAUDE.md](CLAUDE.md) and [docs/WORKFLOW.md](docs/WORKFLOW.md). Short version: work starts
from an issue, agents (`@claude-bahram`, `@claude-noah`) only build `agent:approved` issues, big
calls go to a `needs-decision` issue and end up in [docs/decisions/](docs/decisions/).
