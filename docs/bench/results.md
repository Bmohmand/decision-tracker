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
