# 0009: A dependency between decisions is an assumption with a `decision` check

- Status: accepted
- Decided by: Bmohmand, who merged spec 03 (`docs/specs/03-dependencies-and-levels.md`,
  PR #78), and NoahSabb, who labelled its slice 03-3 (#81) `agent:approved`
- Date: 2026-12-09

## Context
Decisions lean on each other (`RETRY_BACKOFF = 2.5` exists because of `TIMEOUT = 30`), and no
spec 01 check type can say "decision B is still in place". The API was frozen in #55, and
`Assumption.check_type` is an enum since decision 0007, so a fifth value needs this record.

## Decision
One new assumption check kind, `decision`. No new table, column, route or request shape.
- **Params:** `{"decision_id": <B>, "anchor": <B's anchor check as stored>}`. The anchor is a
  snapshot taken when the edge is pinned.
- **Reads:** `[anchor.path]`.
- **Evaluates:** B's anchor check against B's file at the commit. Passed is true, failed or a
  missing file is false (with the anchor check's detail), params without a valid anchor are
  unknown. So "B is in place" means exactly what an UNDO on B means, and B moving to another
  line does not break the edge.
- **One resolver:** `resolve_decision_check(store, repo_id, b_id)` builds the params from B's
  stored row. It refuses a B that is not in the same repo, is the decision the edge is pinned
  on, is superseded or retired, or has no anchor check. `decision:<id>` is the only spelling
  `parse_check` accepts; raw JSON params are refused for this kind.
- **API (additive):** `AssumptionCheck` gains `"decision"`; `docs/api/openapi.json` and
  `web/src/lib/schema.d.ts` are regenerated.
- **API (additive, slice 03-5, #83):** `GET /decisions/{id}` gains `dependents:
  [{assumption_id, decision_id, snippet, path, status}]`: the live decisions with an approved
  or pending `decision` assumption pointing at this one (`status` is the assumption's). It is
  computed on each read from the assumptions and never stored.

Spec 01's rules are unchanged: a human pin must be true at the pin commit (`--force`
overrides with a warning), pending never flags, unknown never flags.

## Assumptions (revisit if any stop being true)
- A decision's anchor check is enough to tell that the decision is still in place.
- Clients treat an unknown `check_type` as "some check" and don't fail on a new enum value.
- Edges are few enough per repo that the resolver can list a repo's decisions to find B.
- The snapshot can drift from B on purpose: if B is legitimately re-anchored later (answered
  still valid at a new value, then re-scanned), the edge goes false the next time B's file is
  touched, and A gets a STALE flag. That is intended: a human re-pins the edge with
  `--check decision:B` rather than the tool silently following B.

## Alternatives considered
- **Look B up in the store at evaluation time.** No snapshot to keep in step, but evaluation
  would need the store, and the result would depend on B's status instead of the code at the
  commit. Checks stop being repeatable over a `Tree`.
- **An edge table (`depends_on`).** A graph view becomes a direct query, but it is a new table
  and API shape that repeats the assumption lifecycle (pending, approval, events, flags).
