# Semgrep on our own repo

Spec: `docs/specs/05-semgrep-checks.md` section 5. This is the CI side only. The `semgrep`
check kind of the product is a separate thing and never uses registry rules.

The `semgrep` job in `.github/workflows/ci.yml` runs three steps. To run them locally, install
Semgrep (`pip install "semgrep==1.188.0"`, in its own venv, it is not a project dependency; it
is pinned because the triage and `test.sh` were checked on that version only):

```
bash .semgrep/test.sh
semgrep scan --config .semgrep/rules.yml --error --metrics=off src scripts web/src
bash .semgrep/registry.sh
```

## Our rules (`rules.yml`)

| Rule | What it stops |
|---|---|
| `dt-llm-boundary-anthropic-import` | Hard rule 1: `anthropic` imported anywhere but `reasons.py` and `assumptions/compile.py` (those two are in the rule's `paths.exclude`) |
| `dt-origin-from-agent-text` | Hard rule 2: `approved_by` / `origin_login` (attribute or keyword argument) set from a parameter named like `text`, `body`, `payload` or `statement`. A heuristic on names: a reviewer prompt, not proof |
| `dt-no-subprocess-shell-true` | A command run through a shell: `subprocess.*(..., shell=True)`, `subprocess.getoutput` / `getstatusoutput`, `os.system`, `os.popen`, `asyncio.create_subprocess_shell` |
| `dt-no-unsafe-yaml-load` | `yaml.load` / `yaml.load_all` without a `SafeLoader` or `BaseLoader` (or their C versions), and `yaml.unsafe_load`, `yaml.full_load` and their `_all` forms |
| `dt-no-dangerously-set-inner-html` | `dangerouslySetInnerHTML` in `.tsx` / `.jsx` (only `web/` has any) |

All five are error severity, and the job fails on any finding in `src`, `scripts` or `web/src`.

### What the hard rule 2 rule misses

It only sees a direct assignment or keyword argument whose value is the suspect parameter, an
attribute or item of it, or a method call on it. It does **not** catch:

- an intermediate variable: `who = body.strip()` then `row.approved_by = who`;
- a dict key: `{"approved_by": body}` or `event["approved_by"] = body`;
- `setattr(row, "approved_by", body)`;
- a bare name: `approved_by = body` (no object, no keyword);
- a tuple assignment: `row.status, row.approved_by = "approved", body`;
- a parameter with any other name, such as `comment` or `msg`.

So zero findings does not mean hard rule 2 holds. A reviewer still has to check where a login
comes from.

## Tests (`tests/`)

Each rule has `tests/<rule id>.bad.<ext>` (every `# ruleid:` line must be flagged) and
`tests/<rule id>.good.<ext>` (no `# ok:` line may be flagged). The files hold deliberately bad
code. Nothing imports or runs them, and ruff, pyright and pytest do not look in `.semgrep/`.

`test.sh` runs `semgrep --test --config rules.yml <file>` once per file. It does not run
`semgrep --test .semgrep/`, the command the spec names, because that command tests nothing
here: Semgrep's test runner skips rule files in a folder whose name starts with a dot, prints
"No unit tests found" and exits 0 (seen on 1.188.0). The script also fails if a rule has no
test file, if a negative file has no `# ok:` line, or if Semgrep ran no test for a positive
file. A rule can have several files per kind, one per extension (`.tsx` and `.ts`). For a
positive file the script also runs a real `semgrep scan` and requires one finding per
`ruleid:` line, because `semgrep --test` ignores a rule's `paths:`: a `.ts` positive file
passes `--test` even when the rule's `paths.include` would make the CI scan skip it.

## Allow-list

Nothing in our own rules is allow-listed. For the registry rulesets:

| What | How | Why |
|---|---|---|
| `python.sqlalchemy.security.audit.avoid-sqlalchemy-text` at `src/decision_tracker/migrations/env.py:33` | `--exclude src/decision_tracker/migrations/env.py` on the registry step only (our own rules still scan the file) | False positive. The f-string in `text(...)` only holds the schema name, and `db.schema_name()` raises unless it is one of the two fixed names in `db.SCHEMAS` (`dt`, `dt_dev`). Excluding one 47-line file keeps the rule on for the rest of the repo, where a real `text()` injection could appear. |
| `python.lang.security.audit.dangerous-subprocess-use-tainted-env-args` (taint rule), first seen at `src/decision_tracker/semgrep_check.py:289` when #103 and #104 met on main | `--exclude-rule` on the registry step only | False positive by design. The "tainted" value is `DT_SEMGREP_BIN`: the operator's own setting for which Semgrep binary to run, the same trust as `PATH`. The command is an argument list (no shell, so nothing to inject into), the caller's `SEMGREP_*` variables are stripped, and on Windows a binary found in the current directory is refused. A per-file `--exclude` would switch off every registry rule on our most security-sensitive file, so the one rule is excluded instead. Our own `dt-no-subprocess-shell` rule still covers shell use everywhere. |
| `.semgrep/tests/` | `--exclude .semgrep/tests` on the registry step | Deliberately bad code. Semgrep's default ignore list already skips `tests/` folders; the flag keeps that true if we ever add a `.semgrepignore`. |

We use command-line exclusions, not `nosemgrep` comments: our own tool reads a suppression
comment as a decision, and these are CI plumbing.

The registry step (`registry.sh`) is separate from our own rules and comes after them.
Error-severity findings (Semgrep exit code 1) fail the job. An unreachable registry has been
seen to exit with both 2 (semgrep.dev blocked by a proxy) and 7 (a ruleset could not be
loaded). Exit 2 or 7 is only a warning when the log shows a network error
(`ConnectionError`, `ProxyError`, `HTTPSConnectionPool` or `Failed to download`), so an outage
cannot block a PR. Any other non-zero exit fails, including 2 or 7 without a network error:
exit 2 is also Semgrep's general fatal error (a crash, a flag an upgrade broke, a ruleset that
does not parse). `tests/test_semgrep_ci.py` runs the script against a stub `semgrep` for each
case.

Warnings do not fail the job. The ones seen at the first triage (2026-12-09, `docs/qa-log.md`
row 17: 20 findings, 1 error and 19 warnings) are 18 `github-actions-mutable-action-tag` (actions pinned by tag, not by commit SHA)
and one `insecure-hash-algorithm-sha1` in `models.py` (SHA-1 makes a short decision id, it is
not a security use). Semgrep's default ignore list also means the registry step does not scan
`tests/`.
