# 0010: Semgrep as an optional dependency for `semgrep` checks

- Status: accepted
- Decided by: Bmohmand, choosing option A in #77 (NoahSabb agreed)
- Date: 2026-12-09

## Context
Spec 05 adds a fifth assumption check kind, `semgrep`, for assumptions about code structure
("every `requests.get` in `payments/` passes `timeout=`") that the line-regex `pattern` kind
either misses or over-matches. That needs the Semgrep engine, which is a new dependency, so it
went through a `needs-decision` issue (#77).

## Decision
Option A: Semgrep CE is an optional extra, `pip install "decision-tracker[semgrep]"`, and runs
as a subprocess (`semgrep` from `PATH`, or the binary named by `DT_SEMGREP_BIN`, which also
lets a team point it at Opengrep). It is never imported and never a core dependency.

- Without Semgrep, a `semgrep` check evaluates to `unknown`, and unknown never flags. `make
  check` is green on a machine without it; tests that need the real binary are marked
  `semgrep` and skipped.
- We build the rule from an allowlist of params; a user's rule is never passed through.
  Registry ids and `--config` URLs are rejected. Licensing isn't the reason (this is a class
  project on our own repo). The reasons are that a check needs no network at evaluation time,
  and that only rules a user, an agent or our compiler wrote run against a commit.
- The API's `AssumptionCheck` enum gains `"semgrep"` (additive, under decision 0007's rules).
  No new routes, tables or events.

## Assumptions (revisit if any stop being true)
- This stays a class project on our own repo, so Semgrep's licence terms don't constrain us.
- The Semgrep CLI keeps the flags we use (`scan --config <file> --json --metrics=off
  --disable-version-check --max-target-bytes=0`) and its JSON `results` / `errors` shape
  within the pinned range (`semgrep>=1.188,<2`; 1.188.0 is the version the flags and the
  output mapping were tested against).
- Starting Semgrep costs 1–2 s, which batching (slice 05-2) keeps to one run per tree.

## Alternatives considered
- **B. Opengrep (an LGPL fork).** The same engine with fewer licensing questions about rules,
  but a smaller ecosystem. `DT_SEMGREP_BIN` lets a team use it under A anyway.
- **C. Extend the regex `pattern` check.** No dependency, but it can't express structure
  (multi-line calls, keyword arguments, decorators) and it matches comments and strings.
- **D. Python `ast` matchers of our own.** No dependency, but Python only, and a worse Semgrep
  that we would have to maintain.
