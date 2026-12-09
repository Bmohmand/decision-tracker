# 0008: "Still valid" in the API answers one PR's flag

- Status: accepted
- Decided by: NoahSabb, choosing the proposal in #68 when asked in a Claude Code session on
  2026-12-08 (relayed on #68)
- Date: 2026-12-08

## Context
The dashboard's "Still valid" button (#57) calls `POST /decisions/{id}/resolve`, which ran
`Store.resolve(..., "still_valid")`. That closes the decision's open STALE flags on every PR and
marks the decision approved, even when only one open PR raised the flag. Spec 02 says a
still-valid answer on a PR-only flag closes that PR's flags and leaves main as it is, and the
`/still-valid` comment command (#67) already works that way through `Store.answer_pr_stale` and
`Store.answer_still_valid`. The API was frozen in #55, so the new field needed this record.

## Decision
`ResolveRequest` gets an optional `pr`. For `still_valid`:
- the decision is stale on main: `answer_still_valid` (approved again, the broken assumption set
  aside), whether or not `pr` is sent;
- otherwise, with `pr`: `answer_pr_stale` closes that PR's STALE flags on the decision. Main is
  untouched. `409` if that PR has no open STALE flag on it;
- otherwise, without `pr`: `409`. There is nothing on main to answer, and the old behaviour
  (closing every PR's STALE flags) is the bug #68 was opened for. The dashboard always sends
  `pr` in that case, and never sends it for a decision stale on main, where it would be ignored.

`pr` with `supersede` or `retire` is a `400`. The dashboard sends the PR of the flag its banner
shows. With flags from two PRs, answering one leaves the other in the banner.

## Assumptions (revisit if any stop being true)
- The dashboard and the comment commands are the only clients that answer STALE flags.
- A decision page shows one PR's STALE flag at a time in its banner.

## Alternatives considered
- **Leave it.** No API change, but the dashboard and `/still-valid` would disagree about what
  the same answer does.
- **A separate route for flags** (`POST /flags/{id}/answer`). Cleaner, but a bigger change to
  the frozen contract this close to the demo.
