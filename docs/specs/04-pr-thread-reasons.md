# Spec 04: Reasons from the PR and issue behind a decision (#10)

Status: **proposed**, for review before code. Extends the reason finder (`reasons.py`) as the
original architecture said: "The reason finder reads git blame, commits **and the linked PR
thread** to find why."

## Why
The replay benchmark (`docs/bench/results.md`) shows the reason finder is the weakest part:
- The 60% "has a reason" target is met only because "Bump x from 1 to 2" commit subjects name
  the package.
- Counting reasons that say *why*, httpx, requests and fastapi reach 11%, 10% and 25%.

In repos that work through PRs, the why is usually in the PR description, a review thread
("pin this until botocore ships the fix") or the issue the PR closes. It is not in the squash
commit's subject. A reason the tool can't find can't become an assumption (spec 01: the LLM
compiler works from the recorded reason), so this caps everything downstream.

## Sources, in order (cheapest and most trusted first)
1. Inline comment (unchanged).
2. The introducing commit's message, if it mentions the line (unchanged, `_mentions_snippet`,
   hard rule 5).
3. **New: the PR that introduced the commit**, from
   `GET /repos/{o}/{r}/commits/{sha}/pulls`. If several PRs list the commit, use the merged one
   into the default branch with the lowest number. The text read is:
   - the PR title and body;
   - review comments (`GET /pulls/{n}/comments`) on the decision's file. A comment whose
     `diff_hunk` contains the snippet comes first;
   - conversation comments (`GET /issues/{n}/comments`).
4. **New: issues the PR closes.** Closing keywords in the PR body ("Closes #12", "Fixes
   owner/repo#12", same repo only), then that issue's title, body and first 20 comments.
5. Optional LLM pass over all of the above (exists today; it now also sees 3 and 4).

**Deterministic first, as today.** Without an LLM, a PR or issue passage counts as the reason
only if it passes the same `_mentions_snippet` test the commit message does. The unit is a
paragraph or a single comment, not the whole thread. This rule is not loosened (hard rule 5).
`reason_source` becomes `PR #N`, `PR #N review`, or `issue #M via PR #N`. It fits the existing
`String(40)` column, and the URL is derived from the repo id, so **no new column**.

**Precedence.** A matching PR or issue passage beats a matching commit message *only if* the
commit subject is a generic bump ("Bump x from 1 to 2", "Update x", dependabot or renovate
authors). Otherwise the commit message keeps priority: it is closer to the line.

## Untrusted text (this is the main risk)
PR and issue text is written by anyone who can open a PR or comment, including outside
contributors on public repos.
- **Hard rule 2 is unchanged.** Origin is still the git author from blame, and approval still
  comes only from GitHub logins on answers. Nothing from PR or issue text is written to
  `origin_login`, `approved_by` or `status`. Tests prove that PR text containing "approved by
  Bmohmand", "status: approved" or an injected JSON object changes none of them.
- **The LLM sees it as data.** It goes inside a random per-call tag, as `compile.py` already
  does, with the instruction that the text can't change the task. Output is the existing
  `LLMReason` JSON, validated by Pydantic. Extra keys are ignored.
- **Size caps.** 4 KB per comment, 20 comments per thread, 16 KB per decision in total. The
  passage that matched `_mentions_snippet` is always kept.
- **What we store.** The chosen reason text and its source, as today. The reason is newly
  capped at 1,000 characters; the column is `Text` and has no cap now. The thread is never stored. Rendering already escapes reasons (`safe_text`, `code_span`
  in the comment; JSX in the dashboard).
- **Bots.** Text written by bot accounts is skipped: comments, and also **PR and issue titles
  and bodies** whose author is a bot (`[bot]` logins, `dependabot`, `renovate`), plus anything
  with our own `<!-- decision-tracker -->` marker. A dependabot PR body names the package, so it
  would pass `_mentions_snippet` and bring back exactly the "Bump x" noise the benchmark
  warned about. The tool also never cites itself.

## Talking to GitHub
- A small client in `github.py` (new module, plain code, never calls the LLM). It is REST only,
  on the standard library's `urllib.request`, so **no new dependency**: `httpx` is only a dev
  extra today, and the core install shouldn't grow for four GET endpoints. Tests run against a
  recorded fake behind a `Protocol`, as `compile.py`'s `Client` already does.
- **Token:** `GITHUB_TOKEN` or `GH_TOKEN` from the environment. In the Action it's the
  workflow token (`contents: read`, `pull-requests: read`). Today the action passes it only to
  the push and comment steps, not to "Check the PR". No token means the step is skipped with one
  line on stderr, and the reason finder behaves exactly as today.
- **Which repo:** `DT_REPO_ID` (`owner/name`), as the Action already sets it, else the
  `origin` remote. A repo we can't map is skipped.
- **Budget:** one cache per run, keyed by commit sha, PR number and issue number. `DT_GITHUB_MAX`
  caps calls per run (default 300). A 403 or 429 from rate limiting stops further calls for
  the run, and the decisions not reached keep their current reason. The scan never fails
  because GitHub is unavailable.
- **Where it runs.** A PR comment must never wait on reason lookups, so the PR job doesn't call
  GitHub for reasons, including the first-run `dt scan --if-empty` in "Check the PR". The
  lookups happen in three places instead:
  - **push sync, step 2** (spec 02): decisions a push adds get PR reasons as they're recorded,
    since the token is already there;
  - **push job, then an incremental backfill:** `dt reasons --refresh --only-unknown`, capped
    by `DT_GITHUB_MAX`. Each push fills in more of the decisions the first scan left without a
    reason, so a big repo is covered over a few pushes, not in one slow run;
  - **by hand:** `dt scan` and `dt reasons --refresh` with a token in the shell.

## Events (rule 3)
`decision.reason_updated`, with payload `{id, before_source, source, reason_chars}`, is written
before `dt reasons --refresh` changes a stored decision's reason. That covers the push job's
backfill too. New decisions from the push sync are already covered by `main.recorded`, and a
re-scan by `decision.rescanned` (spec 03, slice 03-1). Until 03-1 lands, a plain re-scan still
changes reasons without an event; that is a known gap, not something this spec adds. The
reason text itself is in the decision row, as today.

## Measuring it (part of done-when, not optional)
Re-run the replay benchmark on httpx, requests and fastapi with a token. Report, per repo,
before and after:
- **"has a real reason":** the existing column, which excludes bare bumps;
- **where reasons came from:** inline, commit, PR, PR review or issue;
- **a hand check of 30 random PR-sourced reasons:** does it actually say why this line
  exists? Count yes, partly and no.

The 30-sample hand check is what stops this from "improving" the metric with noise (hard rule
5). If "no" exceeds 20%, the PR source stays behind a flag (`DT_PR_REASONS=1`) until it's fixed.

## Tests
- A recorded fake client with fixtures for:
  - a squash-merged PR whose body explains the pin;
  - a review comment on the line;
  - a PR closing an issue that explains it;
  - a PR with nothing relevant (the reason stays unknown);
  - a commit with no PR.
- **Injection** (as above): PR text can't change origin, approval or status, and can't add keys.
- Budget: the cap stops calls, and a 403 mid-run keeps going without GitHub.
- Bots: a dependabot PR whose body names the package doesn't become the reason.
- No token: output is byte-for-byte today's.
- The demo repo's botocore PR is added as a fixture, so `make demo` shows a `PR #N` reason when
  the fake is used.

## Slices
| # | Slice | Depends on |
|---|---|---|
| 04-1 | `github.py` client (Protocol, real `urllib.request` implementation, cache, budget, rate-limit stop) and its fake; unit tests | none |
| 04-2 | Deterministic PR, review and issue sources in `reasons.py`; precedence; size caps; bot skip; injection tests | 04-1 |
| 04-3 | LLM pass sees the thread inside a data tag; injection tests with a fake LLM | 04-2 |
| 04-4 | Wiring: the push sync, `dt reasons --refresh [--only-unknown]`, the `decision.reason_updated` event, the push job's incremental backfill step in `action.yml` | 04-2 |
| 04-5 | Benchmark rerun and hand check; `docs/bench/results.md` updated with before and after | 04-4 |

## Open questions for review
1. **Cross-repo closing references** (`Fixes other/repo#3`): skip (recommended, since the
   token may not reach it), or follow when readable?
2. **`DT_PR_REASONS` default:** on, unless the hand check fails (recommended), or off until a
   human turns it on?
   *Update 2026-12-09:* the check failed (`docs/bench/results.md`, "Reasons from PR threads"),
   so the lookups are opt-in: they run only with `DT_PR_REASONS=1`. Turning them on by default
   is a human decision, after a person repeats the sample check.
