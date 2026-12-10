# 0011: GitHub sign-in on the dashboard, and writing reasons and assumptions from it

- Status: accepted
- Decided by: Bmohmand, choosing Auth.js over the hand-written flow in #127 (PR #128)
- Date: 2026-12-10

## Context
The deployed dashboard couldn't tell who was clicking, so every write happened in PR comments
or the CLI. Two of the things people most need to do had no dashboard path at all: writing
down why a decision exists when the scan found nothing (most decisions in the replay
benchmark), and adding an assumption.

## Decision
- Sign-in uses Auth.js (`next-auth` 5, GitHub provider), not our own OAuth code. Bahram asked
  for widely used tools over hand-written ones (Dec 10), and an independent review found an open
  redirect in the first, hand-written version.
- `next-auth` is pinned to exactly `5.0.0-beta.32`: no `^`, since v5 is still a beta and
  its API can change between betas. It pins `@auth/core` to exactly `0.41.3` itself, and CI
  installs from the lockfile (`npm ci`). `tests/test_web_pins.py` fails if the pin is loosened.
  Moving to another beta or to a stable 5.x is a deliberate change, made together with its
  sign-in tests (`web/e2e/4-writes.spec.ts`).
- Before any write, the dashboard asks GitHub whether the signed-in person can push to the repo,
  checks that the target belongs to that repo, and sends the login from the session (hard
  rule 2).
- `POST /decisions/{id}/reason` records a person's reason with source `note by <login>`. It
  refuses (409) when the scan already found one, and a later scan that finds none keeps the
  note.
- `POST /decisions/{id}/assumptions`: without a check, approved now. With a check, pending and
  approved by that login (recorded in the event), because the API has no checkout to evaluate
  it. The next push to main promotes it only if true there; otherwise the dashboard shows it as
  FALSE ON MAIN with a Withdraw button. Spec 01's table has this as its own row.

## Assumptions (revisit if any stop being true)
- `next-auth` 5.0.0-beta.32 supports our Next major (its peer range is `^14 || ^15 || ^16`).
- The API is only reachable with `DT_API_TOKEN`, which only the dashboard server holds. The API
  still takes the login as text from that caller (the rest of #55).
- Our repos are public. `GET /repos/{repo}` shows push access with the default scopes; private
  repos would need the `repo` scope.

## Alternatives considered
- Hand-written OAuth with a sealed cookie: no dependency, but security code we'd own; removed.
- Keep the dashboard read-only and add a `/reason` comment command instead.
- Evaluate a dashboard check right away by reading the file through GitHub's contents API: a
  second way to read a repo, for one case.
