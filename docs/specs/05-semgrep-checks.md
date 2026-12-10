# Spec 05: Semgrep checks, in the product and on our own repo (#11)

Status: **proposed**, for review before code. Adds a fifth assumption check kind (spec 01 has
four) and a Semgrep job to our CI, both from the original plan (`docs/specs/00-architecture.md`:
"Assumptions become checks where possible (version constraint, config value, **Semgrep
pattern**)" and "CI runs … Semgrep …"). Semgrep as an optional dependency was approved in #77.

## Why
The `pattern` check is a line regex, and many real assumptions are about code *structure*:
- "every `requests.get` in `payments/` passes `timeout=`";
- "`refund()` is still wrapped in `@retry`";
- "nothing calls `client.legacy_upload` any more";
- "the `verify=False` workaround is only in `dev_client.py`".

A regex either misses these (multi-line calls, keyword order, aliases) or matches comments and
strings. Semgrep matches syntax, so the check means what the statement says, and it stays plain
code: no LLM at evaluation time (hard rule 1).

## 1. The `semgrep` check kind

**Params** (validated by a strict Pydantic model; anything else is rejected):

```json
{
  "language": "python",
  "globs": ["payments/**/*.py"],
  "expect": "present",
  "pattern": "requests.get(..., timeout=$T, ...)"
}
```

- `language` is one of a short allowlist (`python`, `javascript`, `typescript`, `go`, `java`,
  `yaml`, `json`, `generic`).
- `globs`: 1 to 5 globs, at most one `**` each. Enforced in `ac.validate`, so it holds for every
  entry point; today the `pattern` kind enforces it on the LLM path only.
- `expect`: `present` (true if at least one match) or `absent` (true if none). "Every X does
  Y" is written as `absent` over a `patterns` list: match X, then `pattern-not` X-with-Y. So any
  match is a violation.
- Exactly one of:
  - `pattern`: a string;
  - `patterns`: a list of 1 to 8 single-key objects, keys from `pattern`, `pattern-not`,
    `pattern-inside` and `pattern-not-inside`;
  - `pattern-either`: a list of 1 to 8 strings.
- Each pattern string is at most 400 characters.
- **Not allowed:** `pattern-regex`, `metavariable-*`, taint mode, `fix`, `include`/`exclude`,
  registry ids, `--config` URLs. The `pattern` kind already covers regexes, and every extra
  feature is more surface for rules written by an LLM or a stranger.

**Pydantic and the hyphenated keys.** `pattern-not`, `pattern-either` and the rest are not
valid Python names. The params model uses field aliases, and the compiler's `_params` must dump
with `by_alias=True` (it uses a plain `model_dump()` today). Otherwise the stored keys silently
become `pattern_not`.

**`assumption_checks.py` gets explicit `semgrep` branches in `validate`, `reads` and
`evaluate`.** Today an unknown kind falls through to the `symbol` rules (it demands
`file`/`qualname`) and `reads` raises `KeyError`. Spec 03 adds the same guard test: every
`CheckKind` has a branch in all three.

**We build the rule; it is never passed through.** `id: dt-assumption`, `message: "match"`,
`severity: INFO`, plus the allowed fields above. Then we run it against a temporary
directory (below), never against the user's checkout.

**Reads:** `globs`, as for `pattern`, so the staleness funnel's `reads ∩ diff` works
unchanged.

**Evaluation** (`assumption_checks.py` stays pure over a `Tree`; the subprocess is behind a
small `SemgrepRunner` Protocol so tests can fake it):
1. Copy the files that match `globs` from the `Tree` (a `GitTree` at the commit) into a fresh
   temporary directory. At most 300 files and 5 MB. Past that, the result is `unknown`
   ("too many files for a semgrep check; narrow the globs").
2. Run Semgrep:
   - with the built rule from a local JSON file, on that directory only, with JSON output;
   - with metrics and the version check off, and a per-run timeout (default 30 s);
   - with no network: no registry, no login. The exact flags are pinned and tested in slice
     05-1 against the version we pin.
3. Map the result:
   - **a match is positive evidence:** any match → `true` (`present`) or `false` (`absent`),
     and the detail names up to 3 match locations. That holds even if other files could not be
     checked. Those are files that don't parse, aren't UTF-8 text, or that Semgrep skipped or
     reported a per-file error for. Files that parse are still staged and run, so one broken
     file can't hide a match in another (review of #103);
   - no match, and every staged file was checked → `false` (`present`) or `true` (`absent`);
   - no match, and some file was not checked → **`unknown`**;
   - Semgrep missing, a timeout, a non-zero exit, no JSON, or an error that names no file
     (e.g. a rule Semgrep rejects) → **`unknown`**, with the last ~500 bytes of Semgrep's
     stderr in the detail.

   Only files with one of the language's extensions are selected (`generic` takes every
   file). A glob wider than the language, like `payments/**`, therefore doesn't make the check
   unknown forever.

   Unknown never flags (spec 01), so a machine without Semgrep never gets a wrong flag, only
   no flag.
4. **Batching.** A PR check evaluates each touched assumption at base and at the merge commit.
   Starting Semgrep costs 1–2 s, so the funnel groups all `semgrep` assumptions into **one run
   per tree**. That is `ac.evaluate_many`, and `evaluate` is a batch of one. Batching needs
   three things:
   - **Per-rule paths.** The staged directory holds the union of every rule's files. Each rule
     gets its own `paths.include` from its globs, and matches are also post-filtered with
     `ac.matches`, so a rule never sees another rule's files.
   - **Per-rule failure.** A parse error is attributed by path: only rules whose globs cover the
     failing file can become unknown, and then only if they have no match (step 3). Step 3
     holds for each rule of a batch and for each rule run alone after a failed batch: its own
     files by its language's extensions, its own matches, its own unchecked files. The file cap
     is counted per rule too, so one rule with broad globs can't make every other rule unknown.
   - **A run that fails as a whole falls back to one run per rule.** A timeout, an error exit
     that doesn't name the rule, no output, or files that can't be staged together are no
     answer for any rule of the batch. Each rule is then run on its own (its own files, its own
     timeout), so one bad rule or one hostile file leaves the other checks their answers. The
     fallback takes at most 4 timeouts per tree; rules not reached by then are unknown.
   - **One run per tree, even across callers.** `main_sync` evaluates at `to` twice (promotion
     in step 3, the funnel in step 4). A per-tree result cache shares one Semgrep run between
     them.

   Rule ids are `dt-a<assumption_id>`, and matches are split back out by rule id.

   **Known divergence, one way only.** A batch that mixes languages adds one `dt-seen-<lang>`
   rule per language (a `pattern-regex` that matches every file) to learn which files each
   language scanned. That rule makes Semgrep parse files its prefilter would otherwise skip, so
   a file that doesn't parse (e.g. broken JavaScript) can show up as a gap for a rule that,
   alone, never looked at it. A batched rule can then be **unknown where the same rule alone
   has an answer** (3 of ~42 comparisons with the real binary in the review of #111). It never
   goes the other way: a batch never answers where the rule alone is unknown, and never answers
   true where the rule alone says false or the reverse (a fake-runner test holds this). Unknown
   never flags, so the cost is a missed flag, never a wrong one.

**Validity** (spec 01's rules, unchanged): a human's check must be true at the pin commit, an
agent's at the branch head, and the LLM's at the decision's origin commit, or it is kept as prose
only (hard rule 4).

**Engine.** It runs on `semgrep` from `PATH`, or `DT_SEMGREP_BIN`. That lets a team point it at
**Opengrep** (an LGPL fork of the same engine) if they prefer. It ships as an optional extra,
`pip install "decision-tracker[semgrep]"`, for a local install where sharing one environment is
fine. Semgrep pins some of its dependencies (`click`, `opentelemetry-*`) and can downgrade dt's
own, so the Action and CI never use the extra: they install Semgrep into a venv of its own and
point `DT_SEMGREP_BIN` at it (section 2). That is the recommended setup anywhere dt and Semgrep
would otherwise share an interpreter.

## 2. Where it runs
- **PR check and push sync:** through the existing funnel. No new step.
- **The Action:** installs Semgrep **only if the repo has any `semgrep`
  assumptions**, in **every mode that evaluates checks**: PR, push, and the comment job's
  re-render, which runs `dt check --pr` again. A new `dt check-kinds` prints the check kinds in
  use by assumptions that can be evaluated (`approved` or `pending`), so the step can decide.
  That keeps the common case fast. If `dt check-kinds` fails (e.g. the database can't be read
  yet), the log gets a `::notice` and nothing is installed. If it can't install, those checks
  are unknown and the job summary says so.
  - **Its own venv.** The step runs `python -I -m venv "$RUNNER_TEMP/semgrep"`, installs
    `semgrep==1.188.0` there with that venv's own pip (`-I`, from `$RUNNER_TEMP`), and writes
    `DT_SEMGREP_BIN=$RUNNER_TEMP/semgrep/bin/semgrep` to `$GITHUB_ENV` for the later steps. dt's
    interpreter is never touched: installing the extra next to dt downgraded `click` and
    `opentelemetry-api` under it (review of #111, the same coupling as #103).
  - **The pin** is the same as the `semgrep` CI job's (section 5): the runner's flags and the
    extension map were checked on that version. CI's `check` job installs the same pin the same
    way, so the real-binary tests run on every PR (their skip condition honours
    `DT_SEMGREP_BIN`).
- **Windows (`make check` on Bahram's machine):** Semgrep says its CLI now runs natively on
  Windows. Tests that need the real binary are marked and skipped when it's missing; every other
  test uses the fake runner.

- **Unknown must not close a flag.** Today `record_flags` resolves any open flag that a re-run
  doesn't raise again. So a semgrep STALE flag would close silently the first time Semgrep is
  missing or times out. That contradicts spec 01 ("unknown is nothing"). Slice 05-2 makes the
  funnel report assumptions that evaluated `unknown`, and `record_flags` leaves their open
  flags as they are. This fixes the same latent problem for the other kinds, e.g. a dependency
  that became undeclared.

## 3. Pinning one
- **CLI:** "every GET in payments passes a timeout" is written as "no GET without one":

  ```
  dt assume A "every payments GET has a timeout" --check 'semgrep:{"language": "python",
    "globs": ["payments/**/*.py"], "expect": "absent", "patterns": [
    {"pattern": "requests.get(...)"},
    {"pattern-not": "requests.get(..., timeout=$T, ...)"}]}'
  ```

  This uses the existing `<type>:{json}` form, and there's no YAML, so no new parser
  dependency.
- **Comment command:** `/assume A "…" --check '<type>:{…}'` on one line, as spec 02 requires.
  The JSON **must be single-quoted**: `commands.py` splits the line with `shlex`, which would
  otherwise strip the inner double quotes and split on spaces. The reply to a parse error says
  so. A `'` inside the pattern would end the quoting, so it is written as the JSON escape
  `'` (`"os.environ['X']"`); a single-quoted check that shlex did not keep
  character for character is refused with a reply that says this, never pinned as changed.
  Long rules are for the CLI or the dashboard.
- **MCP:** `propose_assumption(..., check='semgrep:{...}')`. The tool takes `check` as a
  `<type>:<params>` string, as it does today. Pending, and must be true at the branch head.
- **LLM compiler** (`compile.py`): a strict `SemgrepParams` model, with the same caps and
  allowlist. The prompt says: use `semgrep` for facts about calls, decorators, arguments and
  imports; use `pattern` for plain text; use `dependency` for versions. It is pending and must
  be true at the origin commit.

## 4. Why registry rules stay out of the product
Licensing isn't a constraint for this project (decision #77: a class project on our own repo).
The allowlist still rejects registry ids and `--config` URLs, for two other reasons:
- **No network at evaluation time**, so a check gives the same answer offline, in CI and on a
  laptop;
- **only rules a user, an agent or our compiler wrote** run against a commit, never a ruleset
  that changes underneath us.

Our own CI (section 5) uses registry rulesets freely.

## 5. Semgrep on our own repo (CI)
A `semgrep` job in `.github/workflows/ci.yml`:
1. **Registry rulesets** for Python and GitHub Actions security. Findings at error severity
   fail the job. Existing findings are triaged once, fixed or allow-listed with a reason in
   `.semgrep/README.md`, and the triage is logged in `docs/qa-log.md`.
2. **Our own hard rules as Semgrep rules** in `.semgrep/rules.yml`. This dogfoods the product
   idea: a decision written down as a check.
   - **Hard rule 1:** `anthropic` is imported only in `reasons.py` and
     `assumptions/compile.py`.
   - **Hard rule 2:** `approved_by` and `origin_login` are never assigned from a function
     parameter named like `text`, `body`, `payload` or `statement`. This is a heuristic: a
     reviewer prompt, not proof.
   - No `subprocess` with `shell=True`, no `yaml.load` without a safe loader, no
     `dangerouslySetInnerHTML` in `web/`.

   Each rule has a positive and a negative test file under `.semgrep/tests/`, run by
   `bash .semgrep/test.sh` (it calls `semgrep --test` once per file;
   `semgrep --test .semgrep/` tests nothing, because Semgrep skips rule files in a dot folder).

## Events
None new. Pins, evaluations and flags use spec 01's existing events. `check_type:
"semgrep"` appears in their payloads.

## API (additive, decision 0007 rules; decision record `0010` records #77)
- `AssumptionCheck` gains `"semgrep"`, and the OpenAPI enum and `schema.d.ts` are regenerated.
- The dashboard renders a semgrep check's patterns as a code block (JSX-escaped). There are no
  new routes.

## Tests
- **Fake runner:** match, no match, `absent`, timeout, missing binary and parse error
  mapped to true, false or unknown. Batch output is split back per assumption.
- **Params:** every disallowed key is rejected, as are an oversized pattern, too many clauses,
  a registry id and a URL.
- **Real binary** (marked, skipped if missing): on the demo repo, a `requests.get(...)` call
  without `timeout=` is added on a branch. An approved `expect: absent` assumption ("every GET
  has a timeout", written with `pattern-not`) goes true → false, and the PR gets one STALE flag.
- **Funnel:** one Semgrep process per tree, whatever the number of semgrep assumptions.
- **LLM compiler:** a recorded fake proposes a semgrep check. It is kept if true at the origin
  and dropped to prose if false there.
- **CI rules:** `bash .semgrep/test.sh` (not `semgrep --test .semgrep/`, which finds no tests).

## Slices
| # | Slice | Depends on |
|---|---|---|
| 05-1 | Check kind: params model (with aliases), the `validate`/`reads`/`evaluate` branches, rule builder, runner Protocol and real runner, file staging, unknown mapping, `[semgrep]` extra, `CheckKind` plus the API enum, `openapi.json` and `schema.d.ts` (the contract test requires them in the same PR), decision 0010; unit tests with the fake | none (#77 approved) |
| 05-2 | Batching (per-rule paths and failures, per-tree cache) in the funnel and the push sync; unknown keeps flags open in `record_flags`; `dt check-kinds` and the conditional install in every Action mode; the real-binary test on a scratch branch of the demo repo | 05-1 |
| 05-3 | CLI, `/assume` (the quoting rule and its error reply), MCP; dashboard rendering | 05-1 |
| 05-4 | LLM compiler proposes semgrep checks | 05-1 |
| 05-5 | Our CI: registry rulesets plus `.semgrep/rules.yml` with tests; triage logged in `qa-log.md` | none, can go first |

## Done when
- A PR on the demo repo gets a STALE flag from a semgrep assumption, in a real comment from the
  Action.
- Our CI runs the Semgrep job, with registry findings triaged and our hard-rule rules tested,
  and it is green.
- On a machine without Semgrep, `make check` is green, and no semgrep flag opens or closes.

## Open questions for review
1. **Installing in the Action:** conditional (recommended), or always, which is simpler but adds
   install time to every run?
2. **Registry findings in our CI:** fail on errors only (recommended), or warn only for the first
   week?
