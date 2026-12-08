# Dashboard prototype (issue #38)

Three screens for the dashboard that #39 builds: repo overview, decision detail and stale
inbox. This folder is the UI prototyping evidence for the report: the prompts, both versions,
and what changed between them.

**Status: draft for review.** The issue is done when both of us agree on the screens. Bahram
has not seen these yet.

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

## What #39 needs from the API (#33)

| Screen | Needs |
|---|---|
| Overview | `GET /repos/{owner}/{name}/stats` (decisions by kind and status, open flags, assumptions holding/broken/unknown), `GET /repos/{owner}/{name}/tree`. The tree rows need each decision's reason, origin and status, not only ids. |
| Decision | `GET /decisions/{id}` with assumptions, each one's latest evaluation at base and at the PR, and the event history. `POST` for approve, still valid, supersede, retire. |
| Inbox | `GET /flags?repo=&state=` with the PR number and title, the decision, and for STALE the assumption and both evaluation details. |

## Open questions for the two of us

1. Is "Retire the pin" the right primary action on a stale decision, or should no action be
   primary?
2. Should UNDO flags be in the "Stale inbox" at all, or does the inbox show only STALE and
   UNDO stays on the PR?
3. The mock labels a bump as "looks like an intended version bump". That needs #29.
4. No dark theme and no phone layout. Fine for the demo?
