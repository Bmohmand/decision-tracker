# Replay benchmark: results

Issue #42. Rerun on 2026-12-08 after the review fixes on #53, with `scripts/bench/replay.py`, which walks a repo's first-parent
history and stops at every commit that touches a dependency file the pin detector reads. It
compares what the tool would have said with what later happened to each version pin. No LLM is
involved. These are **in-sample** results: the `is_routine` test strings and the short-name rule
in the stand-in were written after looking at fastapi and httpx, and the "with fix" table is
scored on the same repos that showed the bug. A repo nobody has looked at yet (say pydantic or
starlette) would be the honest held-out test.

```bash
git clone https://github.com/fastapi/fastapi
git -C fastapi checkout 0124309ed   # the commit in the table
PYTHONPATH=src python scripts/bench/replay.py fastapi --name fastapi/fastapi --json out.json
```

**Short version.** The UNDO check fires on nearly every pin change (97 to 100%). That is close
to true by construction, since the check compares the specifier, so it is a sanity check of the
plumbing and not a result. Most of those flags are routine version bumps. The tool almost never
knew *why* a pin existed in a way that could predict it being given up: with the range-pin fix
(#54), the stand-in for assumptions flagged 6 of fastapi's 161 given-up pins ahead of time, and
0 of 33 without the fix. The run also found a detector bug that hid more than half of fastapi's
pins. The sections below say what each number means.

## What was measured

- **Ground truth** comes from history alone. A pin is *given up* when its specifier is later
  loosened (`<0.47` to `<0.48`), its cap is raised past the old one (`<2` to `==2.2.3`), the
  package stays but the pin goes, or the package leaves the file (*dropped*). Dropped counts on
  both the recall and the precision side. Exact-to-exact changes are *bumps*. A pin that the
  same commit adds to another file is *moved*, and is not given up.
- **Pins found** counts every version of a pin: each specifier change ends one pin and starts a
  new one with its own reason. *Distinct pins* counts each (file, package) once.
- **Reason:** the reason finder at the commit that introduced the pin (inline comment, then a
  commit message that names the package). A *real* reason excludes subjects that only say a
  version moved ("Bump x from 1 to 2", "Upgrade ...", dependabot).
- **UNDO:** the same check the PR comment uses, kept only if it passes where the pin was made.
- **STALE** needs assumptions, and nobody has run `dt assume` on these repos. The benchmark
  uses a stand-in: if a pin's reason names another declared package, assume that package's
  declared range stays what it was. It is plain code and deliberately naive. The LLM assumption
  compiler (#40) should replace it in this script and beat these numbers.
  - *Recall:* of the pins given up, how many had a STALE flag at or before that commit.
  - *Precision:* of the STALE flags, how many were followed within 50 commits by the pin
    changing at all, and (strict) by the pin being given up or dropped.

## Results on `main` before #54

| | encode/httpx | psf/requests | fastapi/fastapi |
|---|---|---|---|
| Commit replayed up to | `e347fb5` | `76dfda3d` | `0124309ed` |
| First-parent commits / touching dependency files | 1421 / 252 | 2671 / 93 | 8168 / 361 |
| Pins found (every version of a pin counts) | 267 | 160 | 173 |
| Distinct pins (file, package) | 39 | 53 | 58 |
| With a reason (spec target 60%) | 60.3% | 11.2% | 70.5% |
| With a real reason | 11.2% | 10.0% | 25.4% |
| With an UNDO check (spec target 40%) | 100% | 100% | 99.4% |
| Pins given up (dropped included) | 24 | 127 | 33 |
| ... of which dropped | 20 | 117 | 3 |
| UNDO recall on those | 24/24 | 127/127 | 32/33 |
| UNDO flags in total | 248 | 155 | 172 |
| ... that were routine bumps | 89.1% | 18.1% | 63.4% |
| ... that were pins moved between files | 0 | 0 | 31 |
| Pins with a stand-in assumption | 20 | 3 | 18 |
| STALE flags (stand-in assumptions) | 5 | 0 | 1 |
| ... too recent to score | 0 | 0 | 0 |
| STALE recall | 0/24 | 0/127 | 0/33 |
| STALE precision, any change / strict | 5/5, 0/5 | n/a | 0/1, 0/1 |

requests' 127 is mostly cleanup: 93 of its 117 dropped pins come from three commits that
deleted or emptied a whole requirements file. That is "removed" by the issue's definition, but
nobody decided anything about those pins one by one.

## What the run found wrong with the tool

1. **Range pins were invisible.** The detector wanted the capping operator first, so
   `starlette>=0.40.0,<0.47.0`, the most common hand-written cap, was not a decision. fastapi
   raises that cap every few weeks and the tool saw none of it. Fixed in #54, with the
   numbers below.
2. **The 60% reason target is met by noise.** httpx reaches 60% only because dependabot's
   "Bump x from 1 to 2" names the package. Counting reasons that say *why*, the three repos
   reach 11%, 10% and 25%.
   Decision 0002 (the message must mention the line) is necessary but not enough.
3. **A substring counts as a mention.** `mkdocs==1.2.3` got the reason "Bump mkdocs-material
   from 7.2.6 to 8.0.2" because `mkdocs` is inside `mkdocs-material`. All five STALE flags on
   httpx trace back to reasons like this. Tightening `_mentions_snippet` to whole package names
   is allowed by hard rule 5 (it makes reasons rarer, not looser) and needs its own issue.
4. **Most UNDO flags are bumps.** On httpx 221 of 248 UNDO flags are dependabot upgrades. A
   bot that comments "this PR may undo a decision" on each of those would be muted in a week.
   This is issue #29, and the data says it is not cosmetic.
5. **Moving a pin to another file is flagged as undoing it** (31 times on fastapi).
6. **A package declared twice in one file loses its check.** fastapi lists `pygithub` in two
   dependency groups; the check reads the first line it finds, fails at the origin commit and
   is dropped. That is the one miss in "32/33".

## With the range-pin fix (#54 at `21fd253`)

This is #53 with #54 merged in, including #54's later change that raising only the floor of a
capped range is not an undo.

| | encode/httpx | psf/requests | fastapi/fastapi |
|---|---|---|---|
| Pins found | 277 | 174 | 369 |
| Distinct pins (file, package) | 42 | 60 | 127 |
| With a reason / a real reason | 59.6% / 11.6% | 12.6% / 10.9% | 61.2% / 26.0% |
| With an UNDO check | 100% | 100% | 98.6% |
| Pins given up (dropped included) | 31 | 133 | 161 |
| UNDO recall on those | 31/31 | 133/133 | 161/161 |
| UNDO flags in total / routine bumps | 255 / 86.7% | 161 / 17.4% | 340 / 32.9% |
| Tightened ranges flagged as UNDO | 3 of 4 | 0 of 2 | 5 of 17 |
| Pins with a stand-in assumption | 20 | 5 | 36 |
| STALE flags / too recent to score | 5 / 0 | 0 / 0 | 11 / 0 |
| STALE recall | 0/31 | 0/133 | 6/161 (3.7%) |
| STALE precision, any change / strict | 5/5, 0/5 | n/a | 5/11, 3/11 |

fastapi's ground truth goes from 33 to 161 pins given up, because its caps are now seen. The
"tightened" row is the floor-bump change at work: 12 of fastapi's 17 tightened ranges raise no
UNDO flag now, because the part that holds the version back did not change.

Recall and precision count differently, which is why fastapi has 6 recall hits and 3 strict
precision hits. Recall asks whether a given-up pin had a STALE flag at any earlier point.
Precision asks whether a flag was followed by a give-up within 50 commits. The three httpx hits
came true later than that.

## The one flag that was exactly right

fastapi `pyproject.toml`, 2023:

```
# TODO: remove this pin after upgrading Starlette 0.31.1
"anyio>=3.7.1,<4.0.0",
```

The reason names Starlette, so the stand-in assumed `starlette>=0.27.0,<0.28.0`. Commit
`d633953f` ("Upgrade Starlette to 0.28.0") touched only the Starlette line. The replay raised a
STALE flag on the anyio pin at that commit, and fastapi removed the pin three commits later
(`c55f90df`). In the tables that removal is a *dropped* event, one of the 6 recall hits. That is the product's whole idea, on real history, from one comment. The
assumption came from the stand-in, not a human; in the product a person, an agent or the LLM
compiler would pin it and a human would approve it.

It is also 1 of only 3 strict hits. The other flags came from reasons like "Upgrade test
dependencies: Black, HTTPX, databases", which name packages without depending on them.

## How to read these numbers

- **UNDO works and is too loud.** Recall is near 100% because the check is mechanical. Its
  value depends on separating "gave up a constraint" from "bumped a version".
- **STALE is limited by reasons, not by checks.** Of the 161 pins fastapi gave up, 36 had a
  real reason and 12 had an assumption, and 6 of those 12 were flagged ahead of time. (These
  counts come from the per-pin list in the JSON output, not the printed summary.) So the funnel
  is not the main limit, though it missed 6 of 12. The bigger gap is upstream: most pins have
  no recorded why, in the commit or anywhere the tool reads. Linked PR threads (#10) and the LLM compiler (#40) are the two ways to close it.
- **Precision by "any change" is not informative** on repos where bots bump everything
  monthly: 5/5 on httpx is all coincidence. Use the strict column.
- **Limits.** Three repos, all Python libraries. Only version pins, not the other four
  decision kinds. First-parent history only. Reverts are not counted separately. Nobody
  labelled the ground truth by hand; "given up" is a rule, and a cap raised on schedule and a
  cap removed because its reason went away look the same to it. STALE flags in the last
  `--window` commits can't come true inside the window, and pins still live at HEAD are never
  scored as given up, so recent history counts against recall.

## Reasons from PR threads (#91, spec 04) — 2026-12-09

Spec 04 added the PR behind a commit, its review comments and the issues it closes as places to
look for a reason. This section is the measurement the spec asks for ("Measuring it"). Same
three repos, same commits as above, the code of slices 04-1 to 04-4 (`f5aab51`), no LLM.

**Short version. The first run did not work well enough.** Every pin that needed a lookup got
one, and only 42 of 820 pins got a reason from a thread. Read one by one, 20 of a sample of 30
do not say why the line exists. That is 67% "no" against the spec's limit of 20%, so by the
spec's own rule **the PR source is now behind `DT_PR_REASONS=1`** (off unless set). The "real
reason" column went up by 1.7 to 6.2 points in that run, and most of the rise was noise that
the column can't see.

After that, the rule for thread passages was tightened and the benchmark run again ("Run 2"
below). 11 thread reasons are left of 42, and 1 of the 11 is a "no". That is in-sample: the
rules were written from run 1's failures on these same repos. **The flag stays off. Turning it
on is a human decision, after a person repeats the sample check.**

```bash
git clone https://github.com/encode/httpx && git -C httpx checkout e347fb5
# token in the environment as GH_TOKEN or GITHUB_TOKEN; it is never printed or stored
DT_GITHUB_MAX=1200 PYTHONPATH=src python scripts/bench/replay.py httpx \
    --name encode/httpx --github --json httpx.json
# requests at 76dfda3d with DT_GITHUB_MAX=700, fastapi at 0124309ed with DT_GITHUB_MAX=2800
PYTHONPATH=src python scripts/bench/replay.py --sample 30 --seed 91 \
    --sample-from httpx.json requests.json fastapi.json
```

With `--github` each pin's reason is found twice at the same commit, without and with GitHub,
so "before" and "after" come from one run. The "before" numbers equal the "with the range-pin
fix" table above, and a run without `--github` still prints exactly those.

### Run 1: before and after

| | encode/httpx | psf/requests | fastapi/fastapi |
|---|---|---|---|
| Pins found | 277 | 174 | 369 |
| With a reason, before → after | 165 → 172 (59.6% → 62.1%) | 22 → 25 (12.6% → 14.4%) | 226 → 247 (61.2% → 66.9%) |
| With a real reason, before → after | 32 → 46 (11.6% → 16.6%) | 19 → 22 (10.9% → 12.6%) | 96 → 119 (26.0% → 32.2%) |
| Pins that needed a GitHub lookup / answered | 240 / 240 | 152 / 152 | 200 / 200 |
| GitHub API calls (budget) | 433 (1200) | 35 (700) | 257 (2800) |

"Real" here is still only "the first line is not a bump subject" (`is_routine`). It counts 40
of the 42 thread reasons as real. The sample check below says about one in five is.

### Run 1: where reasons came from

| | httpx before | httpx after | requests before | requests after | fastapi before | fastapi after |
|---|---|---|---|---|---|---|
| none | 112 | 105 | 152 | 149 | 143 | 122 |
| inline comment | 18 | 18 | 2 | 2 | 34 | 34 |
| commit message | 147 | 139 | 20 | 20 | 192 | 189 |
| PR (title, body, conversation) | 0 | 13 | 0 | 3 | 0 | 22 |
| PR review comment | 0 | 2 | 0 | 0 | 0 | 2 |
| issue closed by the PR | 0 | 0 | 0 | 0 | 0 | 0 |

Of the 42 thread reasons, 31 filled a pin that had no reason and 11 replaced a commit message
that was only a bump (httpx 8, fastapi 3). No reason came from an issue on any repo.

### Run 1: the 30-sample check (checked by Claude, not yet by a person)

30 of the 42 thread reasons, drawn with seed 91 (httpx 8, requests 2, fastapi 20). Each was
read against the question "does it actually say why this line exists?", strictly. All 30 rows,
with one line of justification each, are in [pr-reasons-sample.md](pr-reasons-sample.md).
**This is an AI reviewer's judgement. Issue #91 asks for a human hand check, which is still to
do.**

| | yes | partly | no |
|---|---|---|---|
| Count (of 30) | 6 | 4 | 20 |
| Share | 20% | 13% | 67% |

A second Claude reviewer disagreed on two rows: it would label rows 4 and 23 "no" rather than
"partly", which makes 22 of 30 "no". The labels were left as first given; the conclusion does
not change.

What the 20 "no" rows are:
- **Lists copied from the diff or the PR body** (8): a bullet list of package names or of the
  pins themselves. It names the package, so it passes `_mentions_snippet`, and says nothing.
- **A word that happens to be a package name** (4): "build backends" for `build`, "coverage
  data" for `coverage`, a `graphql` directory for `strawberry-graphql`, "docs preview for
  commit ..." for `pre-commit`.
- **Pasted output or code** (3): a pip install log, the top of a Python script, a review
  `suggestion` block that holds only the pin.
- **Titles and one-liners** (3): "Starlette up version", "see also" plus a link, a title
  about another package.
- **Talk about what the upgrade broke** (2): a mypy error after the bump, a note that nobody
  checked the docs site. A consequence, not a reason.

The 6 "yes" rows are what spec 04 hoped for. requests PR #6069: "We're still stuck on Flask<2.0
because our test suite broke when it was released and never got fixed." fastapi PR #16285, in
a review comment: "Ruff 0.16.0 starts linting code inside markdown files. [...] Pinned it to
`<0.16.0` until then." Neither is in the commit message.

### Run 1: effect on the stand-in assumptions

More reasons means more text for the stand-in to find package names in. Pins with a stand-in
assumption went 20 → 23 (httpx), 5 → 7 (requests), 36 → 45 (fastapi). STALE flags went 5 → 6 on
httpx and stayed 0 and 11 on the others. STALE recall (0/31, 0/133, 6/161) and strict
precision (0, n/a, 3/11) did not move. Thread reasons bought nothing downstream on these repos.

### Run 2 (after tightening)

**What changed.** A PR or issue passage must still pass the old test, and now also
(`_thread_says_why` in `reasons.py`; inline comments and commit messages are judged as before,
and `_mentions_snippet` is untouched):
1. Pasted material is taken out first: fenced blocks (code, `suggestion`), installer, CI and
   diff lines, quoted lines, links.
2. What is left must name the line on word boundaries. `commit` inside "pre-commit" is not a
   mention. An everyday word that is also a package name (a short hand-written list: `build`,
   `coverage`, `requests`, ...) or one part of a hyphenated name counts only where it is
   written as code: in backticks or quotes, or followed by a version specifier.
3. It must have a clause of six words or more with a causal cue (because, since, until, due
   to, breaks, fails, fix, requires, pinned ... to, ...) that is not a question. A list of names
   or pins, a title and "see also" have none.

**In-sample, stated plainly.** These rules were written after reading run 1's 30 rows, and run
2 is scored on the same three repos at the same commits. It shows the rules remove what they
were written to remove. It does not show they generalise. The cue list and the list of
everyday words are the parts most likely to be fitted to these repos.

The commands of run 1 with these budgets: `DT_GITHUB_MAX` 1200 (httpx), 700 (requests) and
1300 (fastapi, 2800 in run 1), and `--seed 912` for the sample. `--github` now sets
`DT_PR_REASONS=1` for its own run.

| | encode/httpx | psf/requests | fastapi/fastapi |
|---|---|---|---|
| With a reason: before → run 1 → run 2 | 165 → 172 → 169 | 22 → 25 → 24 | 226 → 247 → 230 |
| With a real reason: before → run 1 → run 2 | 32 → 46 → 35 (11.6% → 16.6% → 12.6%) | 19 → 22 → 21 (10.9% → 12.6% → 12.1%) | 96 → 119 → 101 (26.0% → 32.2% → 27.4%) |
| Thread reasons: run 1 → run 2 | 15 → 4 | 3 → 2 | 24 → 5 |
| ... from PR / PR review / issue (run 2) | 3 / 0 / 1 | 2 / 0 / 0 | 3 / 1 / 1 |
| Other sources in run 2: none / inline / commit | 108 / 18 / 147 | 150 / 2 / 20 | 139 / 34 / 191 |
| Pins that needed a lookup / answered | 240 / 240 | 152 / 152 | 200 / 200 |
| GitHub API calls (budget) | 439 (1200) | 35 (700) | 275 (1300) |

Thread reasons went from 42 to 11. 10 filled a pin with no reason and 1 replaced a bare bump
commit. Two now come from an issue: in run 1 a noise passage in the PR matched first and the
search stopped there.

**The sample check, run 2 (checked by Claude, not yet by a person).** Seed 912. Fewer than 30
are left, so all 11 were read; rows in [pr-reasons-sample.md](pr-reasons-sample.md).

| | yes | partly | no |
|---|---|---|---|
| Count (of 11) | 8 | 2 | 1 |
| Share | 73% | 18% | 9% |

Read this with care:
- 9% is under the spec's 20%, but it is 1 row of 11. One more "no" would be 18%.
- 7 of the 11 rows have the same text as a row of run 1 that the same reviewer had already
  judged, so they are not an independent read. Of the 4 new texts, 2 are yes, 1 partly, 1 no.
- The one "no" is a slice of documentation that names `chardet` in backticks, for the
  `types-chardet` pin: the "written as code" rule let a part of the name through.
- Of run 1's sample, all 6 "yes" rows are still found. Of its 4 "partly" rows one is kept, two
  are gone, and one pin (httpcore) now gets a better passage, from the issue.
- **The gain is small.** Across 820 pins the real-reason count rises by 10 (httpx 3, requests
  2, fastapi 5). The tightening makes the source mostly harmless on these repos; it does not
  make it useful for version pins.
- Stand-in assumptions: 22 / 7 / 36 pins, 7 / 0 / 11 STALE flags. Recall (0/31, 0/133, 6/161)
  is where it was without GitHub, and no strict precision hit was gained (0/7, n/a, 3/11).

**What stays as it is:** `DT_PR_REASONS` is opt-in. This result is not a reason to turn it on.
A person should redo both sample checks, and the rules should be tried on a repo nobody has
looked at (the same held-out test the top of this file asks for).

### After run 2: two more tightenings, not re-measured against GitHub

A review of the run 2 rule found two holes, and both were closed afterwards:
- **The name and the cause must be in the same clause.** Before, "I love `urllib3`… CI failed
  because my battery died" counted: one sentence named the package and another had a cue. Now
  one clause must do both. It may name the line by quoting its version constraint ("pinned it
  to `<0.16.0` until then") when the passage names the package elsewhere. A "fix" whose clause
  is about docs, a typo, wording or lint is not a cue.
- **The stored reason holds that clause.** A long passage was cut to 1,000 characters around
  the first mention, which could leave the sentence that says why outside it. The cut is now
  centred on that clause's cue (a clause longer than the cut is still not held whole). Run 2's one "no"
  row (`types-chardet`) is such a case.

**The GitHub benchmark was not run again after these changes.** They only take passages away,
so run 2's counts are an upper bound for the code as it is now. An **offline recount** over the
11 reasons stored in run 2's JSON (no API calls): 10 still pass the new rule as stored. The
11th is the `types-chardet` row, whose stored text does not hold the clause that matched, so
offline it can't be said whether that pin would keep a thread reason or which text it would
store. A pin that loses its passage could also pick up a later one in the same thread; the
recount can't see that either.

### How to read this, and limits

- **The mention test is too weak for thread text.** `_mentions_snippet` asks whether a passage
  names something on the line. Commit messages are short and about the change, so that mostly
  works. PR threads hold lists, logs and chatter that name packages all the time. Run 1 was
  not tuned; run 2 is the stricter test for thread passages (hard rule 5 allows stricter).
- **The yield is low even when it works.** 592 pins needed a lookup and all were answered. In
  run 1, 42 got a thread reason and by the sample about a fifth were good; in run 2, 11 did,
  8 of them judged "yes", for 749 API calls. Version pins in these repos are mostly bot bumps whose PRs
  say nothing, and bot text is skipped on purpose.
- **What still slips through the passage rule.** It is a substring test with a word list, not
  understanding. A clause that names the package and has a cue about something else still
  counts ("widget is fine, the build fails because of the runner"). "Since" as a time word is
  a cue. A fix about docs is only caught by a fixed list of words. A reason with no cue word
  ("widget 2 drops the API we call") is missed, and so is one whose name and cause sit in two
  sentences.
- **Small numbers.** Run 1's pool is 42 and its sample 30; run 2's pool is 11. requests
  contributes reasons from one PR. Run 1's 67% is clear of the 20% limit by a wide margin; run
  2's 9% is not clear of it by much. The split between yes and partly would shift with another
  reader.
- **One reader, and not a person.** See above. Several rows share a passage, so run 1's 30
  rows are 24 distinct texts.
- **In-sample still.** The same three repos as every table above. Only version pins. Only the
  deterministic path: the LLM pass over the thread (slice 04-3) was not run, and it may well
  read these threads better than a substring test does.
- **Coverage and rate limits.** Nothing was cut off: no run reached its `DT_GITHUB_MAX` or a
  rate limit (725 calls in run 1, 749 in run 2, authenticated limit 5,000 an hour). Run 2 asked
  GitHub again for everything; nothing was reused from run 1. The client reads the
  first page of each thread (100 review comments, 20 conversation comments), so a reason deep
  in a long thread is not seen. Squash merges are found by commit; a pin whose commit GitHub
  can't map to a PR counts as answered with nothing there.
- **Threads change.** PR text can be edited or deleted, so a rerun at the same commits can
  give slightly different numbers. The raw API answers are not kept in the repo.
