# Dashboard prototype (issue #38)

Three screens for the dashboard that #39 builds: repo overview, decision detail and stale
inbox. This folder is the UI prototyping evidence for the report: the prompts, both versions,
and what changed between them.

**Status: v2 revised after an automated review (round 3 below).** The issue is done when both
of us agree on the screens.

## How it was made

- **Tool:** Claude Code (Fable 5.2), in a local session on 2026-12-08. It wrote each version
  as one static HTML file and took the screenshots with headless Chrome. No design tool with a
  canvas was used, so this is "AI writes the prototype as code", not "AI in Figma".
- **Data:** mocked by hand from the demo repo (`scripts/make_demo_repo.sh`): the same 7
  decisions, the urllib3 pin, the botocore assumption and the two demo branches shown as PR #1
  and PR #2. Approvals, dates and the agent's proposal are invented for the mock.
- **Open the prototype:** `docs/design/prototype/v2.html#overview`, `#decision`, `#inbox`.

## Prompt 1: the brief

The first version was built from the issue text, unchanged:

> Prototype three screens:
> 1. **Repo overview:** stats cards plus a decision tree mirroring the file tree, with counts.
> 2. **Decision detail:** what, where, why and its source, who decided, assumptions with
>    holding/broken/unknown badges, a history timeline, Approve/Retire.
> 3. **Stale inbox:** open STALE/UNDO flags, newest first, each linking to its PR or commit.

| Overview | Decision | Inbox |
|---|---|---|
| ![v1 overview](screens/v1-overview.png) | ![v1 decision](screens/v1-decision.png) | ![v1 inbox](screens/v1-inbox.png) |

v1 has everything the brief lists and none of the point. It is a database viewer.

## Prompt 2: the critique

The second prompt was a review of the v1 screenshots against one line from #39: *"The STALE
badge should be the most visible thing on the page, since it's the core idea."* Claude wrote
the review after looking at its own screenshots; the list below is that review.

1. **Overview:** the one stale decision is a small pink pill in the middle of a list. You
   could load the page and miss it.
2. **Overview:** the cards count things ("1 assumptions") without saying if the number is good
   or bad. Nothing shows holding / broken / unknown.
3. **Overview:** the tree mixes folders and files on one level and shows no reason, so you have
   to open every decision to learn anything.
4. **Decision:** the page says "stale" and never says why, or what to do. The primary button
   is Approve, on a decision whose real question is whether it should still exist. Spec 01
   gives three answers (still valid, supersede, retire) and v1 offers one of them.
5. **Decision:** the broken assumption shows "broken" with no evidence. Before and after is
   the whole argument and it is missing.
6. **Decision:** the agent's pending assumption can't be approved or rejected from the page.
7. **Inbox:** STALE and UNDO rows look the same, and a row doesn't say why the decision
   existed. Every row needs a click to judge.
8. **Inbox:** flags from one PR are separate rows with nothing tying them together, and no row
   links anywhere.

## Version 2

| Overview | Decision | Inbox |
|---|---|---|
| ![v2 overview](screens/v2-overview.png) | ![v2 decision](screens/v2-decision.png) | ![v2 inbox](screens/v2-inbox.png) |

What changed, by critique number:

| # | Change |
|---|---|
| 1 | A red banner at the top of the overview says what went stale in one sentence, with a button to the decision. The nav shows a count on "Stale inbox". The stale row in the tree is tinted and its file shows "1 stale". Red is used for nothing else. |
| 2 | Cards say what the number means: reasons known 5 of 7 with a bar, assumptions split into holding / broken / unknown. |
| 3 | The tree is folder, file, decision. Each decision row shows its reason and author inline, or "no reason recorded" in amber. |
| 4 | The decision page opens with "This pin may no longer be needed", the cause, and the three spec 01 actions. Approve is gone from the top of a stale decision. |
| 5 | Each assumption is a card with its check, what it reads, and the value on main next to the value in the PR. |
| 6 | A pending assumption has Approve and Reject, and says it doesn't count until a person approves it. |
| 7 | Inbox items are cards. STALE gets a red edge, the assumption and its before and after. Every item shows why the decision was made and who made it. |
| 8 | Flags are grouped under their PR with a link to it, and each has "View decision". An UNDO that is a plain version bump is labelled as one (issue #29). |

Also new in v2: the reason is shown as a quote with its source commit, the history is a
vertical timeline with who did each step, and UNDO flags can be dismissed.

## Round 3: review fixes

An automated review checked v2 against spec 01 and the frozen API (`docs/api/openapi.json`).
v2 was edited in place and the v2 screenshots retaken. What changed:

| Finding | Change |
|---|---|
| v2 called the urllib3 pin **stale** while PR #2 was still open. Spec 01 marks a decision stale only when the breaking change lands on main; an open PR only raises a STALE *flag*. | The banner reads "PR #2 would make 1 decision stale". The decision keeps its main status (approved) next to a "STALE in PR #2" badge. The history says "Flagged STALE by PR #2 (open)". |
| The assumption card counted the agent's pending proposal as UNKNOWN. | Shows "1 holding · 0 broken · 0 unknown · 1 pending proposal", and the proposal has a PENDING badge. |
| The decision page said the undo check holds, while the inbox had an open UNDO on it from PR #1. | The decision page lists its open flags from every PR, and its history includes the UNDO. |
| "Retire the pin" was the red primary action. | Still valid / Supersede / Retire have equal weight (open question 1). |
| The inbox only had PR flags; issue #38 asked for commits too. | New "Stale on main" group, shown empty, for decisions that went stale after a merge. |
| "looks like an intended version bump" has no data behind it (#29). | Removed (open question 3). |
| The page was blank with no URL hash; "Open PR" links went to `#`. | Opens on the overview; the links point at the PR. |

## What #39 gets from the API (#33)

Routes as frozen in `docs/api/openapi.json`. The items marked *gap* are proposed in #56.

| Screen | Data |
|---|---|
| Overview | `GET /repos/{owner}/{name}/stats` for the cards (`with_reason` for "5 of 7"; `assumptions.holding/broken/unknown/pending`; `open_flags.undo/stale`). `GET /repos/{owner}/{name}/tree` for the tree: each row has reason, origin and status, and each node a `stale` count (stale on main). The "STALE in PR #2" / "PR #1 changes it" row badges come from joining `GET /flags?repo=&state=open` on `decision.id` in the client. |
| Decision | `GET /decisions/{id}`: the decision, its assumptions with the latest evaluation (the value on main), and the event history. The "PR #2: false" side comes from the STALE flag's `detail.before` / `detail.after`. Open flags for this decision: *gap*, no `decision_id` filter on `/flags` yet (#56). Actions: `POST /decisions/{id}/resolve` (`still_valid` / `supersede` + `superseded_by` / `retire`); `POST /assumptions/{id}/approve` with `approve: true/false` for the pending proposal. Supersede needs a picker for the replacing decision. |
| Inbox | `GET /flags?repo=&state=`: PR number, the decision, and for STALE the assumption. `detail.pr_title`, `detail.before`, `detail.after` are an untyped object for now (*gap*, typed in #56). The PR's branch and opened date aren't served, so the mock drops them. Stale on main: `GET /decisions?repo=&status=stale`; the link to the commit and its issue comes with #36. UNDO: `POST /flags/{id}/dismiss`. |

The mock's `<span class="btn">` actions should be real `<button>`/`<a>` elements in #39, for
keyboard access and Playwright.

## Open questions for the two of us

Each has the review's recommendation. Nothing here is decided until both of us agree.

1. **Is "Retire the pin" the right primary action on a stale decision?** *Recommendation:* no
   destructive primary. Three equal actions, scoped to the PR while the STALE comes from a PR
   (done in round 3).
2. **Should UNDO flags be in the inbox?** *Recommendation:* yes. The API lists both kinds and can
   dismiss UNDO. Call it "Inbox", count only STALE in the nav pill, and make Stale the default
   tab.
3. **"Looks like an intended version bump"?** *Recommendation:* drop it until #29 gives it data
   (done in round 3).
4. **No dark theme and no phone layout. Fine for the demo?** *Recommendation:* yes; set a
   min-width of about 1024px in #39.
5. **Does AI-written HTML count as "an AI design tool" for #38's rubric line?** The issue named
   Claude Design artifacts or v0. If it doesn't count, run the v2 brief through one of them once.
