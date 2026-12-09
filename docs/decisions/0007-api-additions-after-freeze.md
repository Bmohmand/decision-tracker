# 0007: Three additive API changes after the freeze

- Status: accepted
- Decided by: Bmohmand, choosing option A of #56 when asked in a Claude Code session on
  2026-12-08 (relayed on #56), with input from NoahSabb on #56 about what the dashboard needs
- Date: 2026-12-08

## Context
#33 froze the API in `docs/api/openapi.json` (#55), and after that any change needs a
`needs-decision` issue. The review of the dashboard prototype (#49) found three gaps that the
dashboard (#39 / #57) works around:
- the decision page can't ask for one decision's flags;
- `FlagRecord.detail` is an untyped object, so the generated types say `Record<string, unknown>`
  and the dashboard read it through a string-keyed helper;
- `Assumption.check_type` is a free string, though only the four spec 01 kinds are ever stored.

## Decision
All three, as additive changes:
- `GET /flags` takes `decision_id`.
- `FlagRecord.detail` is a typed `FlagDetail` (`pr_title`, `base`, `head`, `merge`, `detail`,
  `before`, `after`, all optional). This matches what `Store.record_flags` writes, and the
  dashboard now reads the fields directly.
- `Assumption.check_type` is `dependency | pattern | config_value | symbol | null`.

What caused a decision to go stale on main (the commit and its `decision:stale` issue) is left
to #36, which writes that data. We don't add fields before something writes them.

Also fixed in the same PR, since it touches the same code: re-running a PR's check no longer
reopens a flag that a human answered. A flag reopens only if a re-run closed it, i.e. when
`resolved_by` is empty.

## Assumptions (revisit if any stop being true)
- Every client is generated from `openapi.json` (the dashboard via `npm run gen:api`), so a typed
  field shows up as a type error, not a silent break.
- `flags.detail` stays a JSON column. The typing lives in the API model, not in the database.

## Alternatives considered
- **Leave the contract as it is (B).** Cheaper now, but the dashboard keeps an untyped read
  helper, and a rename in the store fails only at runtime.
- **Also add the stale-on-main cause now (C).** No producer exists until #36, so those would be
  fields nobody writes.
