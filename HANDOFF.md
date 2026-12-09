# HANDOFF

Written 2026-11-05 ~18:15 PT, when work moved from a claude.ai cloud session to Claude Code on
another account. It only covers things you can't get from reading the code. Read `CLAUDE.md`,
`docs/WORKFLOW.md`, `docs/specs/00-architecture.md` (original proposal + tech spec; historical,
later docs override it) and `docs/specs/01-assumptions.md` next.

## Goal of the alpha release
CS146S Aut26 milestone **"Alpha Release & Task Backlog", due Thu 2026-11-05 11:59pm PT**. Deliverable
is a 1–2 page doc with:
1. A working demo: a description, screenshots, and what works vs. what's still a placeholder.
2. A backlog in a task tool, where each task has a title, description, status, priority and
   assignee.
3. A reflection on using AI tools.

What the demo has to show, per spec 01: a decision **plus the assumption behind it**, and a PR
that never touches the decision but breaks its assumption getting a **STALE** flag (the
urllib3-pin / botocore-bump scenario). The current alpha only shows UNDO flags.

**Where the write-up lives:** a Claude Doc on Bahram's claude.ai account, "CS146S Aut26 Alpha
Release & Task Backlog" (https://claude.ai/artifact/AkNt1zo3qiytWKjibNe3bd). The new account can't
edit it. Edit it from Bahram's claude.ai account, or export it to .docx/PDF and keep working there.

## GitHub: what exists
**Repo** `Bmohmand/decision-tracker`
- Private, default branch `main`.
- Issues on, Projects on, Discussions off, Wiki off.
- Merge, squash and rebase are all allowed. Auto-delete branches is **off**.

**Branches**
| Branch | State |
|---|---|
| `main` | Alpha v0.1.0a1 + spec 01 (squash-merged as PR #21, `26ac951`). CI green. |
| `agent/assumptions-spec` | Merged as #21. Safe to delete. |
| `agent/14-propose-decision-dogfood` | **Paused WIP** (`a4ebf5d`), unreviewed, tests not updated. Don't merge. See gotchas. |

**Tags / releases:** none. `pyproject.toml` version is `0.1.0a1`. Nothing is configured for
releases. If you want one for the alpha, tag `v0.1.0a1` on the final alpha commit.

**Branch protection / rulesets: none, and none are possible.** GitHub returns "Upgrade to GitHub
Pro or make this repository public" for a private repo on a free account. So
`.github/CODEOWNERS` (`* @Bmohmand @NoahSabb`) only requests reviews and enforces nothing.
"Humans merge" is a convention for now. Getting enforcement means GitHub Pro (free with the
Student Developer Pack) or making the repo public.

**Workflows** (`.github/workflows/`)
| File | Trigger | Notes |
|---|---|---|
| `ci.yml` | push to main, all PRs | Python 3.12, `pip install -e ".[dev,mcp,llm]"`, `make check`, then `make demo` into the job summary. Green. |
| `claude-bahram.yml` | `@claude-bahram` in an issue, comment or review | `anthropics/claude-code-action@v1`, `contents: write`, `branch_prefix: agent/`, only fires for actors `Bmohmand` / `NoahSabb`. **Never run yet.** |
| `claude-noah.yml` | `@claude-noah` | Same, using Noah's token. **Never run yet.** |

**Secrets** (names only)
| Name | Status | Used by |
|---|---|---|
| `DATABASE_URL` | **Set** by Bahram (2026-11-05) | Future `decision-tracker.yml` Action |
| `CLAUDE_OAUTH_BAHRAM` | **Not set.** Bahram runs `claude setup-token` (Max login) and saves the printed token here | `claude-bahram.yml` |
| `CLAUDE_OAUTH_NOAH` | **Not set.** Noah does the same with his account | `claude-noah.yml` |

The two `CLAUDE_OAUTH_*` secrets let the `@claude-…` agents run on each person's Max
subscription. Without them, pinging an agent does nothing. They aren't needed for the demo.

No Actions variables or environments.

**Labels** (15): `status:{proposed,todo,in-progress,in-review,done}`,
`priority:{high,medium,low}`, `type:{feature,bug,chore,docs,decision}`, `agent:approved`,
`needs-decision`. Spec 01 adds `decision:stale`, which **isn't created yet**.

**Issues:** #1 is the team thread (pin it if that hasn't been done). #2–7 are done and closed,
and #8–20 are open.
- **Noah's tasks (#10–13, #16) have his name in the issue body, but the assignee field is
  empty.** As of 18:16 PT, GitHub's assignable list for the repo is only `Bmohmand`, and
  `GET /repos/Bmohmand/decision-tracker/assignees/NoahSabb` returns 404. So the invite is probably
  still pending, or his login isn't `NoahSabb`. Once he's in:
  `for n in 10 11 12 13 16; do gh issue edit $n --add-assignee NoahSabb; done`
- Spec 01 replaces parts of #9, #14 and #17. Update or close those once the build PRs land.

**Collaborators / apps**
- The Claude GitHub App has access to this repo, which was added by hand under "selected
  repositories".
- Noah (`NoahSabb`): invited; Bahram says he's in the repo, but GitHub doesn't list him as
  assignable yet (see Issues above). Check Settings → Collaborators for "Pending invite".

## External services
- **Supabase**, free tier.
  - Project ref `fpzqqozcalkqaubxfmgs`, region **us-east-2**.
  - Use the **Session pooler** URL: `aws-0-us-east-2.pooler.supabase.com:5432`, user
    `postgres.<ref>`, written as `postgresql+psycopg://...`.
  - Local `.env` has `DATABASE_URL`. **Add `DT_SCHEMA=dt_dev`.** The Action should use `dt`.
  - No tables or schemas exist yet; the first Alembic migration creates them.
- **Anthropic API:** optional. The LLM step in `reasons.py` only runs if `ANTHROPIC_API_KEY` is
  set, and the model comes from `DT_MODEL` (default `claude-sonnet-5-5`). No key is set anywhere
  right now.

## Decisions (full records in `docs/decisions/`)
| # | Decision | Why |
|---|---|---|
| 0001 *(proposed, needs approval: issue #20)* | Alpha used SQLite, the git CLI, Python `ast` and a server-rendered HTML view instead of Postgres, GitPython, tree-sitter and Next.js | Demoable in a day. Partly superseded by 0005. |
| 0002 *(proposed, #20)* | A blamed commit message counts as the reason only if it mentions an identifier from the line | Blame often lands on "Initial commit". Better to say "reason unknown" than give a wrong reason. |
| 0003 *(superseded)* | GitHub agents read-only; humans author every commit | Wanted clean authorship. Reversed within the hour. |
| 0004 | Agents commit on their own with honest Claude attribution: the bot as author in Actions, a `Co-Authored-By: Claude` trailer locally. Humans approve issues (`agent:approved`) and merge. | Speed. Honest provenance also matches the product's own rule. |
| 0005 | Supabase Postgres is the source of truth: one project, two schemas (`dt` demo/dogfood, `dt_dev` local) chosen by `DT_SCHEMA`; Alembic for migrations; SQLite only for tests | A cross-repo dataset is easier to query and migrate than `.decisions/` files in every repo. One project keeps one URL. |
| Spec 01 (accepted by Bahram; Noah hasn't reviewed) | Assumptions are separate from decisions. 4 code-only check types. 3 ways to pin (human CLI / agent MCP / LLM). Evaluate at the PR **merge commit**. Pending never flags, and is promoted on merge only if approved **and** true. Dependency checks use **both bounds**, and an open upper bound means unknown + warning. Stale on main opens an issue. | Detecting staleness (an assumption broken elsewhere) is the product. The alpha only detected undos. |

Also decided, but not yet in a record: **GitHub Action for the demo, GitHub App later.**
**Code-only assumptions** for the class; external and time-based checks come later.

## Done vs. pending
**Done:** `HANDOFF.md`, `docs/specs/00-architecture.md`, `.claude/settings.json` (deny rules: no force-push, no push to main, no `gh pr merge`, no reading `.env`) and the `.gitignore` entries for `run-prs.sh` / `.dt-run/` are committed on main. Also the alpha CLI/API pipeline with 15 tests, CI, the two-agent workflow files, labels,
templates, the backlog (#1–20), spec 01, the Supabase project + `DATABASE_URL` secret, and the
alpha doc draft (on claude.ai) with 3 screenshots (`docs/alpha/*.png`).

**Pending (in order of importance for tonight):**
1. Implement spec 01 as the stacked PRs below. Nothing is built yet.
2. Update the alpha doc: the "What works" table, a STALE-flag screenshot, Noah's reflection, and
   a real backlog screenshot (`docs/alpha/backlog.png` was generated from issue data, not taken
   from a real board).
3. Noah: confirm the invite is accepted (he isn't assignable yet), review spec 01, get his tasks assigned.
4. Set the `CLAUDE_OAUTH_*` secrets and test one `@claude-…` ping in #1.

## Next steps: small stacked PRs
**Rules for every PR:**
- Branch it from an up-to-date `main`. **Exception: unattended runs (`run-prs.sh`) stack PRs.**
  Each one branches off the previous PR's branch and targets it as base, because nobody is there
  to merge. When stacking, the run prompt's base branch overrides this rule and "merge before the
  next".
- Keep it to about 300 changed lines or fewer, with one concern per PR.
- Before merging, `make check` must be green **plus** the PR-specific check listed below.
- Merge it before starting the next one. If a PR runs into trouble, earlier merged PRs stay
  intact, and later ones haven't started yet.
- Don't change code from an earlier PR inside a later one. If something needs fixing, it gets its
  own fix PR.

**Setup (once):** `git pull`, put `run-prs.sh` in the repo root (it's gitignored), add `DT_SCHEMA=dt_dev` to `.env`, then
`python3.12 -m venv .venv && source .venv/bin/activate && pip install -e ".[dev,mcp,llm,postgres]"`.
Activate the venv first, because `make check` points pyright at the active interpreter.

**Demo cut = PRs 1–6 (5 split into 5a + 5b).** That gives the STALE flag for tonight. PRs 7–11 can land after the
deadline.

| # | PR | Scope | Test before merge |
|---|---|---|---|
| 1 | `fix/ignore-strings-in-detectors` | Port only `_py_views` from `agent/14-propose-decision-dogfood` (drop `DECLARED` and the `.decisions` detector), add tests, then delete the WIP branch | `dt scan .` on our repo: the 7 known false positives (matches inside strings/regexes in `tests/` and `detectors/`) are gone; any remaining hit must be a real comment/decorator, listed in the PR body |
| 2 | `docs/claude-md-v2` | CLAUDE.md v2: architecture section from spec 01 (link `docs/specs/00-architecture.md` as the historical baseline) | Docs only; every path it mentions exists |
| 3 | `db/models-alembic` | SQLAlchemy models for the spec's tables (no behaviour change), Alembic init, a first migration that creates schemas `dt` + `dt_dev`, schema picked by `DT_SCHEMA`; existing `store.py` keeps working | `alembic upgrade head` on SQLite in tests; then on Supabase with `DT_SCHEMA=dt_dev`, and confirm via `SELECT table_name FROM information_schema.tables WHERE table_schema='dt_dev'` that every spec table exists. Never touch schema `dt`. |
| 4 | `checks/assumption-types` | The 4 check types (`dependency` with both bounds + open-upper unknown, `pattern`, `config_value`, `symbol`) and derived `reads`, as **pure functions**, not wired into anything | Unit tests per type, including `>=1.29` vs `<1.31` → unknown + warning |
| 5a | `db/store-on-spec-tables` | **Decided 2026-11-05 (option b of the PR 5 blocker):** move `store.py` onto the spec 01 tables in `db.py` (`repos`, `decisions`, `events`), keep `Store`'s public methods, drop the alpha tables, write decision 0006. No behaviour change. May go over 300 lines (say why in the PR body). | `make check` green with existing tests unchanged (apart from imports), and `make demo` output **identical** to the base branch's |
| 5b | `cli/dt-assume` | Assumptions through the event log; `dt assume <decision> "<statement>" --check …` (human path, approved) with the must-be-true-at-pin-commit rule and `--force`; **also add `botocore==1.29.0` to the demo repo's main** (its own commit after the urllib3 pin; since #62 it comes *before* the pin, so a check on botocore can be validated at the pin's origin commit) | Pin `botocore<1.31` on the demo `urllib3<2` decision **without** `--force`; it evaluates true and shows up in `dt` / the API |
| 6 | `pipeline/staleness-funnel` | `check_pr` evaluates affected assumptions at base vs. the merge commit; UNDO vs. STALE flags in the one comment; demo branch `deps/bump-botocore` → `botocore==1.31.0` (botocore is already on main after 5b) | `make demo` on the botocore branch prints **exactly one STALE** flag (urllib3 pin) and no UNDO; the old cleanup branch still gives its UNDO flags. **Take the screenshot here.** |
| 7 | `mcp/propose` | MCP `propose_decision` / `propose_assumption`: pending rows tied to the branch; pending never flags; shown as "invalid" if false at the merge commit | Call the tool from Claude Code locally, then run `dt check` on that branch |
| 8 | `reasons/llm-to-check` | LLM turns the recorded reason into a check (Pydantic-validated JSON), kept only if true at the origin commit, otherwise prose-only | With `ANTHROPIC_API_KEY` set: the demo pin gets a `botocore<1.31`-style check; with no key, nothing changes |
| 9 | `ci/decision-tracker-pr` | `.github/workflows/decision-tracker.yml`, PR part only: check out `refs/pull/N/merge`, run against Supabase `dt`, post or update one comment found by the `<!-- decision-tracker -->` marker; perms `pull-requests: write`, `contents: read` | The PR runs on itself; push a second commit and check the **same** comment updates |
| 10 | `ci/decision-tracker-main` | `push` to main: promote approved + true pending assumptions, open a `decision:stale` issue per stale decision; create that label; perm `issues: write` | Merge a test PR that bumps a dependency and see one issue opened |
| 11 | `chore/tag-alpha` | Tag `v0.1.0a1` on the final alpha commit (optional) | n/a |

**Run log 2026-11-05:** PRs 1–4 → #22–#25 (stacked, CI green). PR 5 blocked: (1) alpha `store.py` and spec 01 `db.py` both define `events`/`decisions` → split into 5a/5b above; (2) the demo repo never declared botocore → moved into 5b.

**After PR 6 (tonight):** update the alpha doc: the "What works" table, the STALE screenshot,
Noah's reflection, a real backlog screenshot. Export it and submit.

## Gotchas and things that didn't work
- **Free private repo means no branch protection.** See above.
- **Supabase connection strings:**
  - "Direct connection" is IPv6-only on the free tier, and GitHub Actions can't reach it.
  - The transaction pooler (port 6543) breaks psycopg's prepared statements.
  - Use the session pooler on 5432 and prefix `postgresql+psycopg://`. URL-encode the password
    or keep it to letters and digits.
- **Supabase exposes the `public` schema over its REST API with the anon key.** Keep our tables in
  `dt` / `dt_dev` and never in `public`.
- **The Supabase GitHub integration (Branching) was evaluated and rejected.** It wants
  `supabase/migrations/*.sql`, which conflicts with Alembic, creates per-PR databases we don't
  need, and bills branches by the hour.
- **Supabase free projects pause after 1 week idle.** That's 500 MB and a manual restore, so it
  will bite over Thanksgiving.
- **Dependencies only have lower bounds**, and the latest versions resolved during setup were
  fastapi 0.162, SQLAlchemy 2.1.8, pydantic 2.14, fastmcp 4.1.6, ruff 0.17.3, pyright 1.1.414,
  pytest 9.2. A new major (fastmcp especially) can break CI unannounced. Consider a lockfile.
- **First CI run failed:** pyright couldn't import `anthropic`, because CI didn't install the
  `llm` extra. Fixed by installing `.[dev,mcp,llm]` everywhere.
- **Running the tool on our own repo found 7 "decisions", all false positives.** They were `HACK`
  / `noqa` / `skip` text inside string literals and regexes in our own tests and detectors. The fix
  is on the WIP branch (`_py_views`). **Only port that part.** The same branch also adds a
  `DECLARED` kind and a `.decisions/*.json` detector, which **contradicts decision 0005** (DB,
  not files), so drop it.
- **`git blame` reasons were often wrong** ("Initial payments client" given as the reason for a
  pin), which is what led to decision 0002. Don't loosen `_mentions_snippet` to raise coverage.
- **The demo numbers are self-graded,** since we wrote both the demo repo and the detectors. Say
  so in the write-up. The real measure is the replay benchmark (#42, `docs/bench/results.md`).
- **`docs/specs/00-architecture.md` is the original proposal + tech spec, converted from PDF.**
  Several parts are overridden (storage, proposals-as-files); its header lists which.
- **`Dockerfile` / `docker-compose.yml` have never been built,** since there was no Docker in the
  session.
- **Authorship history:** the first commit on `main` was amended and force-pushed once, early on,
  to remove a Claude trailer (decision 0003). Then 0004 reversed that policy. Commits after the
  first 3 follow 0004.
- **PR comment markdown:** nested bullets need 4-space indents, or some renderers flatten them.
- **The old session's sandbox couldn't do several things:** create repos through the API, see a
  new repo until it was added to the Claude GitHub App's repository list, reach PyPI until
  `pypi.org` + `files.pythonhosted.org` were allowlisted, use `gh pr create` (GraphQL blocked;
  used `gh api repos/.../pulls`), or read secrets, collaborators or invites. Local Claude Code
  shouldn't hit any of these.
- **The `claude-*.yml` agents are untested.** First test: set a token, comment `@claude-bahram
  hello` in #1, and check the Actions tab.
