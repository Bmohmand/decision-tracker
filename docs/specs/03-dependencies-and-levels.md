# Spec 03: Decisions that depend on decisions, and the module level (#15)

Status: **proposed**, for review before code. Builds on spec 01 (assumptions, checks, the
staleness funnel) and spec 02 (push to main, answers). Implements MVP 4 of the original proposal
(`docs/specs/00-architecture.md`): "replacing a decision flags the ones that depend on it", and
the module level, which the model already has but nothing produces.

## Why
Two promises from the proposal aren't kept today.

1. **Decisions lean on each other, and nothing records it.** The demo's own example:
   `urllib3<2` exists *because of* `botocore==1.29.0`. Spec 01 handles this with a
   `dependency` assumption ("botocore is below 1.31"), which works for packages. It doesn't
   work for anything else:
   - `RETRY_BACKOFF = 2.5` in `client.py` exists because of `TIMEOUT = 30` in `config.py`;
   - a skipped test exists because of a HACK in the code it tests;
   - a `# noqa: E501` exists because of a pinned formatter version.

   In each case the second decision being replaced (UNDO, or superseded on main) should flag
   the first. No check type can say "decision B is still in place".
2. **Every decision is repo, file or function level.** A pin in `services/api/requirements.txt`
   is repo level, so a PR that only touches `web/` is checked against it. A `pytestmark` skip in
   `tests/integration/conftest.py` applies to the whole folder, but today it isn't even
   detected (the skip detector only knows `@pytest.mark.skip` and `pytest.skip(`), and a
   file-level placement would hide it from changes elsewhere in that folder. `in_scope` already has a module branch, but nothing
   sets `Level.MODULE`. The branch is also wrong: it compares changed paths with the decision's
   *file* path plus `/`, not its folder.

## Design in one line
**A dependency is an assumption whose check is "decision B is still in place".** That is one new
check kind, `decision`. No new table and no new column. Edges get pending/approved, provenance,
events, evaluations, STALE flags, the PR comment, the stale issue, comment commands and the
dashboard for free, because all of these already work on assumptions.

## 1. The `decision` check kind

| | |
|---|---|
| **Params** | `{"decision_id": str, "anchor": {Check, as stored on B}}`. The anchor (type, `path`, params) is a **snapshot** of B's anchor check at pin time. The path is `anchor.path`, not stored twice. |
| **Reads** | `[anchor.path]` (B's file) |
| **Evaluates** | B's anchor check (`checks.evaluate`) against `tree.read(anchor.path)`. Passed → `true`. Failed → `false`, with the anchor check's detail (e.g. "botocore changed from `==1.29.0` to `==1.31.0`"). File missing → `false`. |
| **Unknown** | Params that don't parse as a `Check`. The resolver below never writes those. |

`assumption_checks.py` gets explicit `decision` branches in **`validate`, `reads` and
`evaluate`**. Today `validate` treats every kind it doesn't know as `symbol` (it demands
`file`/`qualname`), and `reads` falls back to `params["file"]`, which raises `KeyError`. Both
have to name the new kind; a test pins that every `CheckKind` has a branch in all three. Its
module docstring ("no git") stays true: `checks` imports only `git` helpers that this path
doesn't call, and `models`, so there is no import cycle.

**Why a snapshot and not a lookup.** `assumption_checks.evaluate` is pure over a `Tree`. It
needs no store, no git and no network, and that is what makes checks repeatable (hard rule 1)
and testable with `MemoryTree`. Looking B up in the store at evaluation time would break that,
and would make the result depend on B's *status* rather than on the code at the commit. Under
the snapshot, "B is in place" means exactly what an UNDO on B means: B's anchor holds.

**Pinning rules** (spec 01's three ways, unchanged):
- B must exist in the same repo, must not be A, must not be superseded or retired, and must
  have an anchor check. Almost every decision has one (markers, skips and suppressions get a
  line-present check). The exception is a decision whose check was discarded because it failed
  at its origin commit (hard rule 4). That edge is refused with "decision B has no check, so
  nothing could tell when it changes".
- The check must be true where spec 01 says (human: at the pin commit; agent: at the branch
  head; LLM: at A's origin commit). Same rule 4 as every other check.
- Cycles are allowed and harmless: evaluation reads B's *anchor*, never B's assumptions, so
  nothing recurses.

**One resolver for every entry point.** `cli.parse_check` is pure and can't reach the store,
so a new `resolve_decision_check(store, repo_id, b_id) -> params` does the lookup. It reads B,
applies the rules above, and builds the snapshot. `parse_check` returns
`(DECISION, {"decision_id": b})` for `decision:<id>`, and each entry point calls the resolver
before saving:
- `dt assume A "relies on the timeout" --check decision:B` (`cmd_assume`);
- `/assume A "…" --check decision:B` in a PR comment (`commands.py`). A 12-hex id survives
  `shlex`, and it is one line, so it fits spec 02's first-line rule;
- MCP `propose_assumption(..., check="decision:B")`. The tool takes `check` as a
  `<type>:<params>` string, as it does today.

Raw JSON params are refused for this kind: the snapshot must come from B's stored row, not
from typed text.

**An edge is pinned once.** The resolver refuses A→B when an **approved** `decision`
assumption A→B already exists, and the refusal names that assumption's id. Pending proposals
never block: they are promoted only from branches that merge, so one on an abandoned branch
must not lock the human path out.

## 2. What a PR and a push do with it
Nothing new is needed. The staleness funnel (spec 01) already does this:
1. The PR changes `B.path`, so A's `decision` assumption is touched (`reads ∩ diff`).
2. At base, B's anchor holds (true). At the merge commit it doesn't (false). A gets a
   **STALE** flag in the same comment where B gets its **UNDO** flag.
3. On merge, spec 02's push sync marks A `stale`, opens A's `decision:stale` issue, and
   supersedes or retires B.

**Comment wording.** When A's stale assumption is a `decision` check, the comment says "depends
on `B.snippet` (`B.path:line`), which this PR changes", not the raw anchor detail. That is a
wording-only change in `render_comment` and `issue_body`.

**Transitive dependents are listed, not flagged.** If C depends on A and A goes stale, C's
`decision` check still passes, because A's anchor line didn't change. Flagging C too would turn
one change into a cascade of flags nobody asked for. Instead, the comment and the stale issue
list A's dependents under "also relies on this", at most 2 hops and 10 entries. The list is
built from the store (approved `decision` assumptions pointing at the flagged decision). It is
read-only context and never a flag.

Options considered:

| Option | For | Against |
|---|---|---|
| **A. Direct dependents flag; transitive ones are listed (recommended)** | Every flag has a concrete code change behind it. No flag storms. | A reader has to follow the list by hand. |
| B. Transitive dependents flag too | Matches "cascading" literally | One pin bump flags a chain; most links are fine. Erodes trust in flags (spec 00 target: ≤10% dismissed). |
| C. Edge table with `depends_on`/`supersedes` and cascade on supersede events | A graph view is a direct query | New table and API shape. Duplicates assumptions' lifecycle (approval, pending, events). Supersede edges already exist as `decision.resolved` events. |

## 3. Renames, supersedes and answers
- **Rename (`decision.moved`, #71):** in the same transaction, `move_decision` also rewrites
  every `decision` assumption whose `decision_id` is the old id: `decision_id`, `anchor.path`,
  **and the stored `reads` column**. The funnel uses stored `reads` first
  (`pipeline.stale_assumptions`, `main_sync`), so a later change on the new path would
  otherwise never flag. This is bookkeeping (event `assumption.retargeted`, no login), like the
  move itself. It happens in sync step 2, before the funnel runs.
- **Supersede (B → B′ on main):** A's assumption is **not** re-pointed automatically. B′ is a
  new decision that a human hasn't confirmed A still relies on. A goes stale (section 2), and
  its stale issue says "B was superseded by B′". The answers:
  - `/still-valid A` sets the assumption aside (spec 02);
  - `/assume A "…" --check decision:B′` re-pins it to B′;
  - `/retire A` or `/supersede A …` retires or replaces A.

  Nothing new is needed for this.
- **Retire B:** same as supersede, minus the B′ hint.

## 4. LLM-proposed edges
`assumptions/compile.py` (one of the two modules allowed to call the LLM) gets the repo's other
decisions as candidates: up to 30, nearest first (same file, then same folder, then repo-level
pins), each as `id · kind · path:line · snippet`. It goes inside the untrusted data tag, like the
rest of the evidence. The model may return `check_type: "decision"` with
`{"decision_id": <one of the candidate ids>}`.
- An id that isn't a listed candidate is rejected (Pydantic validator, before saving).
- The snapshot is filled from the store, never from model output.
- It is saved **pending**, provenance `llm`, and must be true at A's origin. Unchanged rules:
  pending never flags; it is shown for approval; it is promoted on main only if a human
  approved it and it holds there.
- **Prefer `dependency` over `decision`** when the evidence is about a package version. The
  prompt says so: a `dependency` check survives the pin being rewritten (`==1.29.0` →
  `<1.30`), while a `decision` edge goes stale whenever B's anchor check fails, as it does for
  that rewrite. (Raising only the floor of a capped range, or changing only a comment, keeps
  the anchor passing.)

## 5. The module level
`detectors.place()` sets `Level.MODULE` for decisions that configure their folder, with
`module = dirname(path)`:

| File | Module level when | Example |
|---|---|---|
| `requirements*.txt`, `pyproject.toml`, `setup.cfg` | not at the repo root | `services/api/requirements.txt` → `services/api/` |
| `conftest.py` | not at the repo root (pytest applies it to the folder) | `pytestmark = pytest.mark.skip(...)` |
| `__init__.py` | not at the repo root, and the decision is at module scope (not in a function) | a HACK on an import-time patch |

Root-level files stay repo level. A root `conftest.py` would otherwise get the module `""`,
which matches nothing. Everything else keeps today's rules. Per-folder lint configs (`.flake8`,
`.pylintrc`) aren't scanned today, so they're out of scope here.

**Detector change.** The skip detector learns module-wide skips:
`pytestmark = pytest.mark.skip(...)` and `skipif(...)`, alone or in a list. Without this, the
conftest row would never fire.

**Every reader of "what applies to this path" learns the rule.** Besides `in_scope`, that is
`GET /decisions?path=` (`api.py`) and MCP `get_decisions` (`mcp_server.py`). Both include only
repo-level decisions plus the same path today. If they don't change, pins that move from repo
to module level would vanish from both.

**Dependency checks and subfolder manifests.** `dependency` assumptions only read root
manifests today (`_declared` matches whole paths, and `reads` lists root file names). So a
module-level pin's `dependency` assumption would always be unknown and never touched. Slice
03-2 adds an optional `file` param to `dependency`: read that manifest instead, and derive
`reads` from it. The LLM compiler fills it in for a module-level decision, in code and never
from the model's answer, and only when that subfolder manifest declares the package at the
decision's origin commit; otherwise the check reads the root manifests, as before (a pin in
`services/api/requirements.txt` whose assumption is about a root-only package like `botocore`).

**Storage.** No new column. The module is `dirname(scope_path)`, derived wherever it's needed.
`in_scope` changes from `c.startswith(d.path + "/")` to
`c.startswith(dirname(d.path) + "/")`. That is the bug fix noted in Why.

**Re-placement, and a rule 3 gap this exposes.** Re-running `dt scan` already overwrites
`level`, `reason` and the anchor of stored decisions (`upsert_decisions` → `_fill`), and it
writes **no event**. That breaks rule 3 today, independent of this spec. Slice 03-1 fixes it:
`upsert_decisions` writes one `decision.rescanned` event per decision whose stored fields
change, with payload `{id, changed: {field: [before, after]}}` (reason text truncated). After
that, re-placing levels is just a re-scan, and no extra command is needed.

## 6. Dashboard
- The decision page gets two lists:
  - "Relies on": its `decision` assumptions, with each target's status;
  - "Relied on by": approved and pending `decision` assumptions pointing at this decision.

  Both come from `GET /decisions/{id}` (see API below).
- The tree shows module-level decisions on the folder node, not the file node.
- **Not in this spec:** a graph view. It was a stretch goal in spec 00; the two lists are
  enough to follow an edge.

## API (additive, decision 0007 rules; new decision record `0009`)
- `AssumptionCheck` gains `"decision"` (OpenAPI enum and `schema.d.ts` regenerated).
- `GET /decisions/{id}` gains `dependents: [{assumption_id, decision_id, snippet, path,
  status}]`. It is computed and never stored.
- No new routes. No change to request shapes.

## Events (rule 3: the event comes first, in the same transaction)
| Event | When |
|---|---|
| `assumption.pinned` (existing) | an edge is created; `check_type: "decision"` in the payload |
| `assumption.retargeted` (new) | a rename moves an edge's target; payload `{assumption_id, from, to}` |
| `decision.rescanned` (new) | a re-scan changes a stored decision's level, reason or anchor; payload `{id, changed}` |

## Tests (on the scripted demo repo, `scripts/make_demo_repo.sh`)
1. On top of the demo repo, a scratch commit made by the test (not by
   `make_demo_repo.sh`, so `make demo` stays unchanged) adds `TIMEOUT = 30` in
   `payments/config.py` and `RETRY_BACKOFF = 2.5` in `payments/client.py`. Pin the edge
   "RETRY_BACKOFF relies on TIMEOUT".
2. A branch that changes `TIMEOUT` gives exactly one UNDO (TIMEOUT) and one STALE
   (RETRY_BACKOFF, "depends on `TIMEOUT = 30`…").
3. A third decision relying on RETRY_BACKOFF is listed under "also relies on this" and is not
   flagged.
4. Refusals:
   - an edge to a decision with no check;
   - an edge to another repo's decision, or a retired one;
   - raw JSON params on the CLI;
   - an edge false at the pin commit (without `--force`).

   The LLM-proposed id outside the candidates is tested in 03-7.
5. A rename of `config.py` retargets the edge, and a later change still flags.
6. Module level:
   - `services/api/requirements.txt` is module level;
   - a PR touching only `web/` doesn't include it, and one touching `services/api/x.py` does;
   - `GET /decisions?path=services/api/x.py` and MCP `get_decisions` include it;
   - a `pytestmark` skip in `tests/integration/conftest.py` is detected, and is in scope for a
     sibling test file;
   - a root `conftest.py` stays repo level;
   - a re-scan that changes a level writes `decision.rescanned`.
6b. A `dependency` assumption with `file: services/api/requirements.txt` reads that file, and a
   bump there flags it.
7. `make demo DEMO_HEAD=deps/bump-botocore` output is unchanged (regression).

## Slices (each a PR under ~400 lines; order matters)
| # | Slice | Depends on |
|---|---|---|
| 03-1 | Module level: `place()` rules, `pytestmark` detection, `in_scope`, `GET /decisions?path=` and MCP `get_decisions`, the `decision.rescanned` event; test 6 | none |
| 03-2 | `dependency` check's optional `file` param (subfolder manifests); test 6b | 03-1 |
| 03-3 | `decision` check kind: `validate`/`reads`/`evaluate` branches, `CheckKind`, the API enum, `openapi.json` and `schema.d.ts` (the contract test requires them in the same PR), decision 0009, the resolver and `dt assume`; unit tests and refusals (test 4) | none |
| 03-4 | `/assume` and MCP entry points through the resolver; end-to-end tests 1 and 2 | 03-3 |
| 03-5 | Comment and issue wording, the "also relies on this" list, `dependents` in the API; test 3 | 03-4 |
| 03-6 | Rename retargeting in `move_decision` (params and `reads`); test 5 | 03-3 |
| 03-7 | LLM-proposed edges in `compile.py`; refusal test for an id outside the candidates | 03-3 |
| 03-8 | Dashboard: "Relies on" and "Relied on by", module nodes in the tree | 03-1, 03-5 |

## Done when
- The demo repo shows a decision-to-decision STALE flag in a real PR comment from the Action.
- A monorepo-style pin is module level and only checked for its folder.
- `make check` is green, and spec 01's and 02's behaviour is unchanged (existing tests pass
  unmodified, apart from the module-level fix).

## Open questions for review
1. Is the 2-hop / 10-entry limit on the "also relies on this" list right, or should it be
   1 hop?
2. After 03-1, existing rows get their new level on the next full `dt scan`. Should the Action
   run one on the next push, or do we run it by hand once? Recommended: by hand. The Action
   shouldn't do surprises.
