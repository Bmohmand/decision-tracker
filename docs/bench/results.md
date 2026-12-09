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

**Short version. It did not work well enough.** Every pin that needed a lookup got one, and
only 42 of 820 pins got a reason from a thread. Read one by one, 20 of a sample of 30 do not
say why the line exists. That is 67% "no" against the spec's limit of 20%, so by the spec's own
rule **the PR source should stay behind `DT_PR_REASONS=1` until it is fixed.** The default was
not changed in this PR; that is a call for a person. The "real reason" column goes up by 1.7 to
6.2 points, and most of that rise is noise that the column can't see.

```bash
git clone https://github.com/encode/httpx && git -C httpx checkout e347fb5
# token in the environment as GH_TOKEN or GITHUB_TOKEN; it is never printed or stored
DT_GITHUB_MAX=1200 PYTHONPATH=src python scripts/bench/replay.py httpx \
    --name encode/httpx --github --json httpx.json
# requests at 76dfda3d with DT_GITHUB_MAX=700, fastapi at 0124309ed with DT_GITHUB_MAX=2800
python scripts/bench/replay.py --sample 30 --seed 91 --sample-from httpx.json requests.json fastapi.json
```

With `--github` each pin's reason is found twice at the same commit, without and with GitHub,
so "before" and "after" come from one run. The "before" numbers equal the "with the range-pin
fix" table above, and a run without `--github` still prints exactly those.

### Before and after

| | encode/httpx | psf/requests | fastapi/fastapi |
|---|---|---|---|
| Pins found | 277 | 174 | 369 |
| With a reason, before → after | 165 → 172 (59.6% → 62.1%) | 22 → 25 (12.6% → 14.4%) | 226 → 247 (61.2% → 66.9%) |
| With a real reason, before → after | 32 → 46 (11.6% → 16.6%) | 19 → 22 (10.9% → 12.6%) | 96 → 119 (26.0% → 32.2%) |
| Pins that needed a GitHub lookup / answered | 240 / 240 | 152 / 152 | 200 / 200 |
| GitHub API calls (budget) | 433 (1200) | 35 (700) | 257 (2800) |

"Real" here is still only "the first line is not a bump subject" (`is_routine`). It counts 40
of the 42 thread reasons as real. The sample check below says about one in five is.

### Where reasons came from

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

### The 30-sample check (checked by Claude, not yet by a person)

30 of the 42 thread reasons, drawn with seed 91 (httpx 8, requests 2, fastapi 20). Each was
read against the question "does it actually say why this line exists?", strictly. All 30 rows,
with one line of justification each, are in [pr-reasons-sample.md](pr-reasons-sample.md).
**This is an AI reviewer's judgement. Issue #91 asks for a human hand check, which is still to
do.**

| | yes | partly | no |
|---|---|---|---|
| Count (of 30) | 6 | 4 | 20 |
| Share | 20% | 13% | 67% |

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

### Effect on the stand-in assumptions

More reasons means more text for the stand-in to find package names in. Pins with a stand-in
assumption went 20 → 23 (httpx), 5 → 7 (requests), 36 → 45 (fastapi). STALE flags went 5 → 6 on
httpx and stayed 0 and 11 on the others. STALE recall (0/31, 0/133, 6/161) and strict
precision (0, n/a, 3/11) did not move. Thread reasons bought nothing downstream on these repos.

### How to read this, and limits

- **The mention test is too weak for thread text.** `_mentions_snippet` asks whether a passage
  names something on the line. Commit messages are short and about the change, so that mostly
  works. PR threads hold lists, logs and chatter that name packages all the time. Fixing it
  means making the test stricter for thread passages (hard rule 5 allows stricter), for
  example skipping passages that are only a list, a code block or a `suggestion`. That needs its
  own issue and a rerun of this check; nothing was tuned here.
- **The yield is low even when it works.** 592 pins needed a lookup and all were answered; 42
  got a thread reason, and by the sample about a fifth of those are good. That is roughly 8
  useful reasons for 725 API calls. Version pins in these repos are mostly bot bumps whose PRs
  say nothing, and bot text is skipped on purpose.
- **Small numbers.** The pool is 42, the sample 30, and requests contributes 3 reasons from one
  PR. The 67% is clear of the 20% limit by a wide margin, but the split between yes and partly
  would shift with another reader.
- **One reader, and not a person.** See above. Several rows share a passage, so 30 rows are 24
  distinct texts.
- **In-sample still.** The same three repos as every table above. Only version pins. Only the
  deterministic path: the LLM pass over the thread (slice 04-3) was not run, and it may well
  read these threads better than a substring test does.
- **Coverage and rate limits.** Nothing was cut off: no run reached its `DT_GITHUB_MAX` or a
  rate limit (725 calls in total, authenticated limit 5,000 an hour). The client reads the
  first page of each thread (100 review comments, 20 conversation comments), so a reason deep
  in a long thread is not seen. Squash merges are found by commit; a pin whose commit GitHub
  can't map to a PR counts as answered with nothing there.
- **Threads change.** PR text can be edited or deleted, so a rerun at the same commits can
  give slightly different numbers. The raw API answers are not kept in the repo.
