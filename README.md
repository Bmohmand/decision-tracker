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
| One PR comment (#6) | ✅ via CLI · posting through GitHub App ⏳ |
| Event log, approvals, origin from git author (#1, #7) | ✅ · replay ⏳ |
| REST API from the tech spec | ✅ |
| MCP server (#5) | partial: get/explain work, check_change/propose stubbed |
| Web view (#8) | placeholder server-rendered page; Next.js ⏳ |

## Working on this repo
Read [CLAUDE.md](CLAUDE.md) and [docs/WORKFLOW.md](docs/WORKFLOW.md). Short version: work starts
from an issue, agents (`@claude-bahram`, `@claude-noah`) only build `agent:approved` issues, big
calls go to a `needs-decision` issue and end up in [docs/decisions/](docs/decisions/).
