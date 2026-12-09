# Replay benchmark: results

> **Rerun before quoting these numbers.** The tables below were produced at `d5612d9`. Since
> then, review fixes changed what the script measures:
> - `is_routine` matches whole words and no longer treats "Pin …" subjects as routine, so the
>   real-reason rows go up.
> - `dropped` counts as given up on both the recall and the precision side.
> - true → unknown → false no longer raises a STALE flag, matching `pipeline.stale_assumptions`.
> - STALE flags too close to the end of history to be scored are counted apart.
> - There is a new `distinct_pins` row.
>
> Separately, #54 now treats raising only the floor of a capped range as not an undo, which
> changes the UNDO rows. To refresh, rerun the three repos at the commits below, on `main` after
> #53 and #54 merge.

Issue #42. Run on 2026-12-08 with `scripts/bench/replay.py`, which walks a repo's first-parent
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
plumbing rather than a result, and most of those flags are routine version bumps. The tool almost
never knew *why* a pin existed in a way that could predict it being given up: with the
range-pin fix (#54), the stand-in for assumptions flagged 4 of fastapi's 128 given-up pins ahead
of time (0 of 30 on the code as merged). The run also found a detector bug that hid more than half of fastapi's pins. Those are
the honest numbers; the sections below say what each one means.

## What was measured

- **Ground truth** comes from history alone. A pin is *given up* when its specifier is later
  loosened (`<0.47` to `<0.48`), its cap is raised past the old one (`<2` to `==2.2.3`), or the
  package stays but the pin goes. Exact-to-exact changes are *bumps*. A package that leaves the
  file is *dropped*, or *moved* if the same commit pins it in another file.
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
| With a reason (spec target 60%) | 60.3% | 11.2% | 70.5% |
| With a real reason | 9.7% | 8.8% | 24.9% |
| With an UNDO check (spec target 40%) | 100% | 100% | 99.4% |
| Pins given up | 4 | 10 | 30 |
| UNDO recall on those | 4/4 | 10/10 | 29/30 |
| UNDO flags in total | 248 | 155 | 172 |
| ... that were routine bumps | 89.1% | 18.1% | 63.4% |
| ... that were pins moved between files | 0 | 0 | 31 |
| STALE flags (stand-in assumptions) | 5 | 0 | 1 |
| STALE recall | 0/4 | 0/10 | 0/30 |
| STALE precision, any change / strict | 5/5, 0/5 | n/a | 0/1, 0/1 |

## What the run found wrong with the tool

1. **Range pins were invisible.** The detector wanted the capping operator first, so
   `starlette>=0.40.0,<0.47.0`, the most common hand-written cap, was not a decision. fastapi
   raises that cap every few weeks and the tool saw none of it. Fixed in #54, with the
   numbers below.
2. **The 60% reason target is met by noise.** httpx reaches 60% only because dependabot's
   "Bump x from 1 to 2" names the package. Counting reasons that say *why*, no repo passed 25%
   (measured with the old, too-broad `is_routine`, which also discarded some real reasons; see
   the note at the top).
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
   is dropped. That is the one miss in "29/30".

## With the range-pin fix (#54, before its floor-bump change)

| | encode/httpx | psf/requests | fastapi/fastapi |
|---|---|---|---|
| Pins found | 277 | 173 | 368 |
| With a reason / a real reason | 59.6% / 10.1% | 12.7% / 9.2% | 61.4% / 25.3% |
| With an UNDO check | 100% | 100% | 98.6% |
| Pins given up | 10 | 15 | 128 |
| UNDO recall on those | 10/10 | 15/15 | 128/128 |
| UNDO flags in total / routine bumps | 256 / 86.3% | 163 / 17.2% | 352 / 31.8% |
| Pins with a stand-in assumption | 20 | 5 | 36 |
| STALE flags | 5 | 0 | 11 |
| STALE recall | 0/10 | 0/15 | 4/128 (3.1%) |
| STALE precision, any change / strict | 5/5, 0/5 | n/a | 5/11, 3/11 |

fastapi's ground truth goes from 30 to 128 pins given up, because its caps are now seen.

## The one flag that was exactly right

fastapi `pyproject.toml`, 2023:

```
# TODO: remove this pin after upgrading Starlette 0.31.1
"anyio>=3.7.1,<4.0.0",
```

The reason names Starlette, so the stand-in assumed `starlette>=0.27.0,<0.28.0`. Commit
`d633953f` ("Upgrade Starlette to 0.28.0") touched only the Starlette line. The replay raised a
STALE flag on the anyio pin at that commit, and fastapi removed the pin three commits later
(`c55f90df`). That is the product's whole idea, on real history, from one comment. The
assumption came from the stand-in, not a human; in the product a person, an agent or the LLM
compiler would pin it and a human would approve it.

It is also 1 of only 3 strict hits. The other flags came from reasons like "Upgrade test
dependencies: Black, HTTPX, databases", which name packages without depending on them.

## How to read these numbers

- **UNDO works and is too loud.** Recall is near 100% because the check is mechanical. Its
  value depends on separating "gave up a constraint" from "bumped a version".
- **STALE is limited by reasons, not by checks.** Of the 128 pins fastapi gave up, 26 had a
  real reason and 9 had an assumption, and 4 of those 9 were flagged ahead of time. (These two
  counts come from the per-pin list in the JSON output, not the printed summary.) So the funnel
  is not the main limit, though it missed 5 of 9. The bigger gap is upstream: most pins have no recorded why, in the commit or anywhere the tool
  reads. Linked PR threads (#10) and the LLM compiler (#40) are the two ways to close it.
- **Precision by "any change" is not informative** on repos where bots bump everything
  monthly: 5/5 on httpx is all coincidence. Use the strict column.
- **Limits.** Three repos, all Python libraries. Only version pins, not the other four
  decision kinds. First-parent history only. Reverts are not counted separately. Nobody
  labelled the ground truth by hand; "given up" is a rule, and a cap raised on schedule and a
  cap removed because its reason went away look the same to it. STALE flags in the last
  `--window` commits can't come true inside the window, and pins still live at HEAD are never
  scored as given up, so recent history counts against recall.
