# AI-assisted QA log

A running record of bugs that an AI review or an AI-written test caught, and of the ones they
missed. We keep it so the final report can judge AI-assisted QA on evidence, not on impressions.
Add a row whenever a bug is found, including false alarms.

"Found by" is one of: **human**, **Claude review** (a Claude Code session reviewing a PR or
running the code), **test** (an automated test or CI), **dogfooding** (running the tool on a
real repo).

| # | Date | Where | What | Found by | Missed by | Real? | Outcome |
|---|---|---|---|---|---|---|---|
| 1 | 2026-11-05 | `detectors/` | `dt scan .` on our own repo reported 7 decisions and all 7 were wrong: `HACK`, `noqa` and skip text inside strings, regexes and test fixtures. | dogfooding | The AI-written detector tests, which only used the demo repo | real | Fixed in #22: detectors read a comment-only and a string-blanked view |
| 2 | 2026-11-05 | `reasons.py` | `git blame` landed on a broad commit ("Initial payments client") and gave it as the reason for an unrelated pin. | dogfooding (finder not recorded) | Tests, which only checked that a reason existed | real | Decision 0002: a commit message counts only if it names something on the line |
| 3 | 2026-11-05 | `scripts/make_demo_repo.sh` | `sed -i '...'` is the GNU form. BSD sed on macOS fails, so `make demo` and every test that builds the demo repo errored on a Mac. | Claude review, running `make check` on macOS | CI (Linux only) and the AI that wrote the script | real | Fixed in #30 with `perl -pi -e` |
| 4 | 2026-11-05 | repo root | `HANDOFF.md` and `handoff.md` were both tracked. On a case-insensitive disk they are one file, so the tree was always dirty. | Claude review, on macOS | CI (Linux only) | real | Fixed in #30 |
| 5 | 2026-11-06 | `detectors/` | Tuning constants still read the raw text, so `MAX_RETRIES = 5` inside a docstring was a decision. | Claude review of #22 | The author agent, which fixed strings for three detectors and left the fourth | real | Fixed in `806c3fc`, test added |
| 6 | 2026-11-06 | `assumption_checks.validate` | A `config_value` check with `value: 0` or `False` was rejected as "missing its value" because the check used falsiness. | Claude review of #25 | The AI-written unit tests for the check types | real | Fix `70aff0b`, test added. Lost in #48, see row 13 |
| 7 | 2026-11-06 | `store.upsert_decisions` | A rescan round-tripped the row through the alpha `Approval` enum, so a `stale` or `superseded` decision came back as `pending`. | Claude review of #26 | Store tests, which only used statuses the alpha enum has | real, latent until something writes `stale` | Fix `5a29227`, test added. Lost in #48, see row 13 |
| 8 | 2026-11-06 | `db.py` | `evaluations` has primary key (assumption, commit). Evaluating the same assumption at the same commit twice will hit it. | Claude review of #24 | n/a, nothing persists repeated evaluations yet | real, not triggered yet | Open: whoever persists evaluations needs an upsert |
| 9 | 2026-11-06 | `models.Decision.make_id` | The decision id is a hash of kind, path and snippet with no repo in it, so two repos with the same `requirements.txt` line share an id. | Claude review of #26 | Tests, which use one repo per database | real, not triggered yet | Open: matters once the Action writes several repos to one schema |
| 10 | 2026-11-06 | `make demo DEMO_HEAD=deps/bump-botocore` | The handoff expected "one STALE and no UNDO". The demo prints one UNDO too, because the botocore pin is itself a decision. | Claude review of #28, running the demo | The acceptance line in the handoff | false alarm: the tool is right, the expectation was wrong | Accepted. Wording follow-up in #29 |
| 11 | 2026-11-06 | `scripts/make_demo_repo.sh` | #28 added one more `sed -i` after #30 had removed the others, which would break the Mac demo again. | Claude review of #28, and again by the agent that wrote #48 | CI (Linux only) | real | Fixed in the #48 merge commit |
| 12 | 2026-11-08 | merge order | #23 to #28 were merged into their parent branches after #22 had merged, so `main` never got them. Six green PRs, nothing landed. | Claude review, checking `main` after the merges | Both humans, GitHub's green "merged" badge, CI | real | #48 lands the stack. New rule: one PR per task, no stacking |
| 13 | 2026-12-08 | #48 | The landing PR merged the top branch of the stack. The fixes from rows 6 and 7 had been pushed to lower branches, so #48 silently dropped both. CI was green with 74 tests; the two missing tests could not fail. | Claude review, diffing #48 against a merge of every stack branch | The agent that wrote #48, CI | real | Restored in #50 (`5aa7361`) |
| 14 | 2026-12-08 | `tests/` | Wrote 31 tests to fill the coverage gaps (CLI output, API errors, the alpha checks, `!=` and `~=` bounds, the event log, git failure paths). All 31 passed on the first run. | test | n/a | no bug found | Coverage went from 87% to 94%. See the note below |
| 15 | 2026-12-08 | `git.py`, pre-commit check (#41) | The staged check copied the git index to a scratch file. The copy got a fresh mtime, which defeats git's check for a same-size edit made in the same second, so the botocore bump (`1.29.0` to `1.31.0`, same length) was reported as "nothing changed". | test: the hook test failed while running the hook by hand passed | Claude, which wrote the code and tested it by hand first | real | Fixed before the PR: the copy keeps the mtime |
| 16 | 2026-12-08 | `scripts/make_demo_repo.sh` | On Windows, Git's default `core.autocrlf=true` rewrote `requirements.txt` with CRLF when the script checked `main` out again, so the `deps/bump-botocore` edit matched nothing and 13 tests errored with "nothing to commit". | human, running `make check` in Git Bash on Windows | The agent that wrote #48 (Linux only), the macOS review of #48, CI (Linux only) | real | Fixed in #48 (`30caaff`): the demo repo sets `core.autocrlf false`; a test forces autocrlf on, so Linux CI now catches it |
| 17 | 2026-12-09 | repo, registry Semgrep rules (#96) | First run of `p/python` and `p/github-actions` on the repo (Semgrep 1.188.0, 163 rules loaded, 162 run, 38 files scanned), on the branch with the new `semgrep` job in it: 20 findings, 1 error and 19 warnings. The error is `avoid-sqlalchemy-text` at `migrations/env.py:33`, an f-string in `text()` that only ever holds a schema name from the fixed list in `db.SCHEMAS`. The warnings are 18 `github-actions-mutable-action-tag` (actions pinned by tag; 16 before this branch, the new job adds 2) and 1 `insecure-hash-algorithm-sha1` (`models.make_id`, an id, not a security use). Our own five rules in `.semgrep/rules.yml` found nothing in `src`, `scripts` and `web/src` (35 files). | test (Semgrep, run by a Claude Code session) | n/a | false alarm (the error); warnings not judged one by one | Nothing fixed. The error is allow-listed by excluding `migrations/env.py` from the registry step, reason in `.semgrep/README.md`. Warnings do not fail CI and are left open |
| 18 | 2026-12-09 | `.semgrep/`, spec 05 section 5 | The spec's test command, `semgrep --test .semgrep/`, prints "No unit tests found" and exits 0: Semgrep's test runner skips rule files in a folder whose name starts with a dot. The CI step would have been green while testing nothing. | Claude review, running the command before writing the CI job | The spec and the issue, which both name that command | real | `.semgrep/test.sh` runs `semgrep --test` per test file and fails if a rule has no test or no test ran. Checked by removing each rule in turn: its positive test fails all five times |
| 19 | 2026-12-09 | `semgrep_check.py`, registry Semgrep rules | Main went red right after #103 (semgrep check kind) and #104 (registry rulesets in CI) merged: the taint rule `dangerous-subprocess-use-tainted-env-args` flags `subprocess.Popen` in `semgrep_check.py`, because the binary comes from `DT_SEMGREP_BIN`. Each PR was green on its own; only the two together hit it. | test (CI on main, after merge) | Our merge order: each PR was reviewed and tested alone, and the combination wasn't tested with the registry step, which needs network | false alarm | Excluded that one rule on the registry step, reason in `.semgrep/README.md` (operator-set binary, argument list, no shell). Lesson: after merging PRs that touch each other, check main's CI before starting the next wave |

## What the log says so far

- **Review found more than tests did.** Rows 5, 6, 7 and 13 were all in code that had passing,
  AI-written tests. The tests checked what the author had thought of. The review read the code
  against the spec and asked what the author had not thought of.
- **AI-written tests share the author's blind spots.** In rows 1, 6 and 7 the tests and the code
  came from the same session and made the same assumption (only the demo repo, only truthy
  values, only alpha statuses).
- **Running the code on a second machine was worth more than reading it.** Rows 3, 4 and 16 are
  portability bugs that no amount of reading on Linux would have shown. (Row 11 is one too, but
  a review caught it by reading the diff against an earlier fix.)
- **Green CI is not the same as "it landed".** Rows 12 and 13 were both fully green.
- **Tests did catch what a hand check hid.** Row 15 passed when run by hand, slowly, and
  failed in the test, which edits and checks within the same second. Timing bugs are where an
  automated test beat both the author and a manual run.
- **Coverage is a floor, not a finding.** Row 14 added 31 tests and found nothing new. High
  coverage tells us the lines ran. It did not tell us about any of rows 1 to 13.
