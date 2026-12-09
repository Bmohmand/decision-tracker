"""The `semgrep` check kind (spec 05 §1): a structural pattern over the files at one commit.

Plain code, no LLM. We build the rule from a small allowlist of params; a user's rule is never
passed through. Semgrep runs as a subprocess behind `SemgrepRunner`, on a temporary directory
holding only the files the globs match, never on a checkout. No registry, no network.

Anything that is not a clean answer (Semgrep missing, a timeout, an error exit, a file it could
not parse, too many files) is `unknown`, and unknown never flags.

All the semgrep checks of one tree share one Semgrep run (`evaluate_many`, spec 05 §1.4): one
rule per assumption, each failure attributed to the rules it concerns, results cached per tree.
A run that fails as a whole (a timeout, an error exit, files that can't be staged together) is
no answer for any rule, so its rules are then run one by one, within a time budget per tree:
one rule or one file can't make the other checks unknown.
"""

from __future__ import annotations

import ast
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import warnings
import weakref
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Annotated, Any, Literal, Protocol

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    ValidationError,
    model_validator,
)

from decision_tracker.assumption_checks import Result, Tree, Truth
from decision_tracker.assumption_checks import _glob_re as glob_re

RULE_ID = "dt-assumption"
SEEN_ID = "dt-seen-"  # + language: our own rule that reports which files that language scanned
MAX_PATTERN_CHARS = 400
MAX_GLOB_CHARS = 200
MAX_GLOB_STARS = 4
IGNORE_FILE = ".semgrepignore"
MAX_FILES = 300
MAX_BYTES = 5_000_000
DEFAULT_TIMEOUT_S = 30.0
# after a batch run that failed as a whole, its rules run one by one for at most this many
# timeouts per tree; the rules not reached by then are unknown
FALLBACK_TIMEOUTS = 4
TOO_MANY = "too many files for a semgrep check; narrow the globs"

_STRICT = ConfigDict(extra="forbid", strict=True)
Pat = Annotated[str, StringConstraints(min_length=1, max_length=MAX_PATTERN_CHARS)]


class Clause(BaseModel):
    """One entry of `patterns`: a single-key object."""

    model_config = _STRICT
    pattern: Pat | None = None
    pattern_not: Pat | None = Field(default=None, alias="pattern-not")
    pattern_inside: Pat | None = Field(default=None, alias="pattern-inside")
    pattern_not_inside: Pat | None = Field(default=None, alias="pattern-not-inside")

    @model_validator(mode="after")
    def _one_key(self) -> Clause:
        if len(self.model_dump(exclude_none=True)) != 1:
            raise ValueError("each patterns entry needs exactly one key")
        return self


class SemgrepParams(BaseModel):
    """Everything a semgrep check may say. Any other key is rejected (`pattern-regex`,
    `metavariable-*`, `fix`, `paths`, a registry id or URL under `config`, ...). The hyphenated
    keys are aliases, so dump with `by_alias=True`."""

    model_config = _STRICT
    language: Literal["python", "javascript", "typescript", "go", "java", "yaml", "json", "generic"]
    globs: list[Annotated[str, StringConstraints(min_length=1, max_length=MAX_GLOB_CHARS)]] = Field(
        min_length=1, max_length=5
    )
    expect: Literal["present", "absent"]
    pattern: Pat | None = None
    patterns: list[Clause] | None = Field(default=None, min_length=1, max_length=8)
    pattern_either: list[Pat] | None = Field(
        default=None, alias="pattern-either", min_length=1, max_length=8
    )

    @model_validator(mode="after")
    def _shape(self) -> SemgrepParams:
        given = [x for x in (self.pattern, self.patterns, self.pattern_either) if x is not None]
        if len(given) != 1:
            raise ValueError("needs exactly one of pattern, patterns, pattern-either")
        if self.patterns is not None and not any(
            c.pattern is not None or c.pattern_inside is not None for c in self.patterns
        ):
            # Semgrep rejects such a rule, so the check would be unknown forever
            raise ValueError("patterns needs at least one pattern or pattern-inside")
        for g in self.globs:
            if g.count("**") > 1:
                raise ValueError("a glob may use ** at most once")
            if g.count("*") > MAX_GLOB_STARS:
                # each * can backtrack; a long run of them makes matching a path very slow
                raise ValueError(f"a glob may use * at most {MAX_GLOB_STARS} times")
            if g.startswith("/") or "\\" in g or ":" in g or ".." in g.split("/"):
                raise ValueError("globs are repo-relative paths with forward slashes, no ..")
        return self


def parse(params: Mapping[str, Any]) -> SemgrepParams:
    """The validated params, or ValueError naming the first problem."""
    if not isinstance(params, Mapping):
        raise ValueError("semgrep check: params must be an object")
    try:
        return SemgrepParams.model_validate(dict(params))
    except ValidationError as e:
        err = e.errors()[0]
        where = ".".join(str(part) for part in err["loc"])
        raise ValueError(f"semgrep check: {where + ': ' if where else ''}{err['msg']}") from e


def rule_id(assumption_id: int) -> str:
    return f"dt-a{assumption_id}"


_PLAIN_GLOB = re.compile(r"[A-Za-z0-9_.\-/*?]+\Z")


def include_for(globs: list[str]) -> list[str] | None:
    """A batched rule's `paths.include`: its globs, or None if Semgrep could read one of them
    more narrowly than `ac.matches` does (`[id].py` is a character class to it, `a**.py` stays
    in one folder) and so skip a file the check is about. With None the rule sees every staged
    file. Either way its matches are filtered by our own glob matcher afterwards."""
    for g in globs:
        if not _PLAIN_GLOB.match(g) or any("**" in part and part != "**" for part in g.split("/")):
            return None
    return list(globs)


def build_rule(
    p: SemgrepParams, rule: str = RULE_ID, include: list[str] | None = None
) -> dict[str, Any]:
    """The one-rule Semgrep config for `p`. Only the allowlisted pattern fields go in; `paths`
    is ours (a batched rule's own files), never the user's."""
    body = p.model_dump(
        by_alias=True, exclude_none=True, include={"pattern", "patterns", "pattern_either"}
    )
    if p.pattern_either is not None:
        # our params take plain strings; Semgrep's schema wants one object per alternative
        body["pattern-either"] = [{"pattern": alt} for alt in p.pattern_either]
    head = {"id": rule, "message": "match", "severity": "INFO", "languages": [p.language]}
    paths = {"paths": {"include": include}} if include else {}
    return {"rules": [{**head, **body, **paths}]}


def reads(params: Mapping[str, Any]) -> list[str]:
    """The globs, for the staleness funnel. Never raises: params that don't validate read
    whatever string globs they do have."""
    globs = params.get("globs") if isinstance(params, Mapping) else None
    return [g for g in globs if isinstance(g, str)] if isinstance(globs, list) else []


def select_files(tree: Tree, globs: list[str]) -> dict[str, str] | None:
    """The files under `globs`, or None past the caps (300 files / 5 MB). A matched file that
    can't be read as text raises SemgrepUnavailable: leaving it out could hide a match.

    A repo's own `.semgrepignore` files are never selected, at any level: Semgrep would obey
    them, and a PR could then hide the code a check is about."""
    pats = [glob_re(g) for g in globs]
    files: dict[str, str] = {}
    size = 0
    for path in sorted(tree.paths()):
        if path.rsplit("/", 1)[-1] == IGNORE_FILE or not any(rx.match(path) for rx in pats):
            continue
        try:
            text = tree.read(path)
        except UnicodeError:
            text = None
        if text is None:
            raise SemgrepUnavailable(f"{path} is not readable as UTF-8 text")
        size += len(text.encode("utf-8", "replace"))
        if len(files) >= MAX_FILES or size > MAX_BYTES:
            return None
        files[path] = text
    return files


# ---------------------------------------------------------------- runners


@dataclass(frozen=True)
class RunOutput:
    returncode: int
    stdout: str


class SemgrepUnavailable(Exception):
    """Semgrep gave no answer at all (not installed, timed out, could not start)."""


class SemgrepMissing(SemgrepUnavailable):
    """Semgrep can't run here at all (not installed, could not start): no other run would."""


class SemgrepRunner(Protocol):
    def run(self, rule: Mapping[str, Any], files: Mapping[str, str]) -> RunOutput:
        """Run the config (one rule, or a batch of them) over `files` (repo-relative path →
        text)."""
        ...


def _kill(proc: subprocess.Popen[str]) -> None:
    """Stop the process and, where the platform has sessions, everything it started."""
    if sys.platform != "win32":
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    proc.kill()
    proc.communicate()


class SubprocessRunner:
    """Runs `DT_SEMGREP_BIN`, or `semgrep` from PATH, on a fresh temporary directory."""

    def __init__(self, timeout: float = DEFAULT_TIMEOUT_S) -> None:
        self.timeout = timeout

    @staticmethod
    def command(binary: str, rule_file: Path) -> list[str]:
        return [
            binary,
            "scan",
            "--config",
            str(rule_file),
            "--json",
            "--metrics=off",
            "--disable-version-check",
            "--max-target-bytes=0",
            "--disable-nosem",
            ".",
        ]

    def run(self, rule: Mapping[str, Any], files: Mapping[str, str]) -> RunOutput:
        name = os.environ.get("DT_SEMGREP_BIN") or "semgrep"
        found = shutil.which(name)
        if found is None:
            raise SemgrepMissing(
                f"{name} is not installed (pip install 'decision-tracker[semgrep]')"
            )
        binary = os.path.abspath(found)  # the run changes directory
        with tempfile.TemporaryDirectory(prefix="dt-semgrep-") as tmp:
            root = Path(tmp).resolve()
            target = root / "target"
            target.mkdir()
            rule_file = root / "rule.json"
            try:
                for path, text in files.items():
                    dest = (target / path).resolve()
                    if dest.name == IGNORE_FILE or not dest.is_relative_to(target):
                        raise SemgrepUnavailable(f"semgrep check skipped: unsafe path {path!r}")
                    if dest.exists():
                        # e.g. A.py and a.py on a case-insensitive filesystem
                        raise SemgrepUnavailable(
                            f"semgrep check skipped: {path!r} clashes with another file here"
                        )
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    dest.write_text(text, encoding="utf-8", newline="")
                # ours and empty, so Semgrep's default ignore list (tests/, vendor/, ...)
                # doesn't apply
                (target / IGNORE_FILE).write_text("", encoding="utf-8")
                rule_file.write_text(json.dumps(rule), encoding="utf-8")
            except OSError as e:
                raise SemgrepUnavailable(
                    f"could not stage the files for semgrep ({type(e).__name__})"
                ) from e
            # no SEMGREP_* setting of the caller's (rules, excludes, tokens, URLs) reaches the run
            env = {k: v for k, v in os.environ.items() if not k.upper().startswith("SEMGREP_")}
            env |= {"SEMGREP_SEND_METRICS": "off", "SEMGREP_ENABLE_VERSION_CHECK": "0"}
            try:
                # its own session, so a timeout can stop Semgrep's worker processes too
                proc = subprocess.Popen(
                    self.command(binary, rule_file),
                    cwd=target,
                    env=env,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    start_new_session=True,
                )
            except OSError as e:
                raise SemgrepMissing(f"semgrep could not start: {e}") from e
            try:
                stdout, _ = proc.communicate(timeout=self.timeout)
            except subprocess.TimeoutExpired as e:
                _kill(proc)
                raise SemgrepUnavailable(f"semgrep timed out after {self.timeout:g} s") from e
        return RunOutput(proc.returncode, stdout)


@dataclass
class FakeRunner:
    """For tests: returns a canned output (or raises), and records what it was asked to run."""

    output: RunOutput | SemgrepUnavailable
    calls: list[tuple[dict[str, Any], dict[str, str]]] = field(default_factory=list)

    def run(self, rule: Mapping[str, Any], files: Mapping[str, str]) -> RunOutput:
        self.calls.append((dict(rule), dict(files)))
        if isinstance(self.output, SemgrepUnavailable):
            raise self.output
        return self.output


runner: SemgrepRunner = SubprocessRunner()


# ---------------------------------------------------------------- evaluate


def _path(raw: object) -> str:
    return str(raw).replace("\\", "/").removeprefix("./")


@dataclass
class _Job:
    """One rule of a run: its params and the files its globs select."""

    p: SemgrepParams
    files: dict[str, str]


def _rule_of(raw: object) -> str:
    # Semgrep may prefix a rule id with the dotted path of its config file
    return str(raw).rsplit(".", 1)[-1]


def _split(
    out: RunOutput, jobs: Mapping[str, _Job], by_language: bool
) -> tuple[dict[str, list[str] | str], set[str]]:
    """Per rule: its match locations (`path:line`), or a string saying why it has no answer.
    A failure makes unknown only the rules it concerns: those whose files include the path it
    names, or the rule it names. One that names neither concerns them all.

    Also the rules the run as a whole failed for (no output, an error exit or an error that
    names nothing of theirs): they have no answer from this run, but might have one alone."""
    try:
        data = json.loads(out.stdout)
    except ValueError:
        data = None
    if not isinstance(data, dict):
        no_json = f"semgrep gave no JSON output (exit {out.returncode})"
        return dict.fromkeys(jobs, no_json), set(jobs)
    staged = {f for job in jobs.values() for f in job.files}
    why: dict[str, str] = {}
    own: set[str] = set()
    for e in data.get("errors") or []:
        # a real run reports a (partly) unparsed target as level "warn" with its path, and a
        # rule it rejects as level "error" with its rule id; a warning that names neither says
        # nothing about ours
        err = e if isinstance(e, dict) else {"level": "error", "type": e}
        path = _path(err["path"]) if err.get("path") else None
        named = _rule_of(err.get("rule_id"))
        if path in staged:
            hit = [r for r, job in jobs.items() if path in job.files or r == named]
            own.update(hit)
        elif path is None and named in jobs:
            hit = [named]
            own.update(hit)
        elif path is None and err.get("level") == "warn":
            continue
        else:
            hit = list(jobs)
        kind = err.get("type")
        kind = kind[0] if isinstance(kind, list) and kind else kind
        what = " ".join(str(x) for x in (kind, err.get("path")) if x)
        for r in hit:
            why.setdefault(r, f"semgrep could not check every file ({what or 'error'})")
    found: dict[str, set[tuple[str, int]]] = {r: set() for r in jobs}
    seen: dict[str, set[str]] = {}
    for r in data.get("results") or []:
        rule, path = _rule_of(r.get("check_id")), _path(r.get("path", ""))
        if rule.startswith(SEEN_ID):
            seen.setdefault(rule.removeprefix(SEEN_ID), set()).add(path)
        elif rule in jobs and path in jobs[rule].files:
            # the post-filter: a rule's files are the ones its own globs select
            found[rule].add((path, int((r.get("start") or {}).get("line", 0))))
    paths = data.get("paths")
    scanned = paths.get("scanned") if isinstance(paths, dict) else None
    everyone = {_path(x) for x in scanned} if isinstance(scanned, list) else set()
    result: dict[str, list[str] | str] = {}
    whole: set[str] = set()
    for r, job in jobs.items():
        # `paths.scanned` covers the whole run; with several languages in it, our per-language
        # rule says which files this rule's language really looked at
        mine = everyone & seen.get(job.p.language, set()) if by_language else everyone
        missed = [f for f in job.files if f not in mine]
        if r in own:
            result[r] = why[r]
        elif r in why or out.returncode != 0 or not isinstance(scanned, list):
            whole.add(r)
            if r in why:
                result[r] = why[r]
            elif out.returncode != 0:
                result[r] = f"semgrep exited with {out.returncode}"
            else:
                result[r] = "semgrep did not say which files it scanned"
        elif missed:
            # skipped for its extension, size or an ignore rule: no match there proves nothing
            result[r] = f"semgrep did not scan {len(missed)} file(s) ({missed[0]})"
        else:
            result[r] = [f"{path}:{line}" for path, line in sorted(found[r])]
    return result, whole


def _unparsed_python(files: Mapping[str, str], known: dict[str, bool]) -> str | None:
    """The first `.py` file that is not valid Python, if any. `known`: path → parses, shared by
    the rules of one batch."""
    for path, text in files.items():
        if path.endswith((".py", ".pyi")):
            if path not in known:
                try:
                    with warnings.catch_warnings():
                        warnings.simplefilter("ignore")
                        ast.parse(text)
                    known[path] = True
                except (SyntaxError, ValueError, RecursionError, MemoryError):
                    known[path] = False
            if not known[path]:
                return path
    return None


def _result(p: SemgrepParams, found: list[str] | str) -> Result:
    if isinstance(found, str):
        return Result(Truth.UNKNOWN, found)
    value = Truth.TRUE if bool(found) == (p.expect == "present") else Truth.FALSE
    if found:
        more = f" and {len(found) - 3} more" if len(found) > 3 else ""
        where = f"matched at {', '.join(found[:3])}{more}"
    else:
        where = f"no match under {', '.join(p.globs)}"
    return Result(value, f"semgrep {where} (expect {p.expect})")


def _failed(e: Exception) -> str:
    if isinstance(e, SemgrepUnavailable):
        return str(e)
    return f"semgrep check failed ({type(e).__name__}: {e})"[:200]


@dataclass
class _Held:
    """What one tree object has cost and answered so far, with one runner."""

    using: SemgrepRunner
    results: dict[str, Result] = field(default_factory=dict)  # params → result
    fallback_s: float = 0.0  # spent running rules one by one after a failed batch


# weak, so an entry lives as long as the tree object does: one PR check or one push sync
_results: weakref.WeakKeyDictionary[Any, _Held] = weakref.WeakKeyDictionary()

clock: Callable[[], float] = time.monotonic


def _memo(tree: Tree, using: SemgrepRunner) -> _Held:
    try:
        held = _results.get(tree)
        if held is None or held.using is not using:
            held = _results[tree] = _Held(using)
        return held
    except TypeError:  # a tree that can't be a weak key: no cache
        return _Held(using)


def _run(
    using: SemgrepRunner,
    config: Mapping[str, Any],
    files: Mapping[str, str],
    jobs: Mapping[str, _Job],
    by_language: bool,
) -> tuple[dict[str, list[str] | str], set[str]]:
    """One Semgrep run, split per rule, and the rules it failed for as a whole. Never raises."""
    try:
        return _split(using.run(config, files), jobs, by_language)
    except SemgrepMissing as e:
        return dict.fromkeys(jobs, _failed(e)), set()
    except Exception as e:
        return dict.fromkeys(jobs, _failed(e)), set(jobs)


def _one_by_one(
    again: list[str],
    jobs: Mapping[str, _Job],
    found: dict[str, list[str] | str],
    held: _Held,
) -> None:
    """After a batch run that failed as a whole: each of its rules on its own (only its own
    files staged, its own run, its own timeout), so only the rules that really fail stay
    unknown. All of it takes at most FALLBACK_TIMEOUTS timeouts per tree: a rule starts only
    while a whole timeout is left, and the ones not reached keep no answer."""
    timeout = float(getattr(held.using, "timeout", DEFAULT_TIMEOUT_S))
    budget = FALLBACK_TIMEOUTS * timeout
    for rule in again:
        if held.fallback_s + timeout > budget:
            found[rule] = (
                f"not checked: the batch run failed ({found[rule]}) and the {budget:g} s "
                "for running its rules one by one ran out"
            )[:300]
            continue
        job = jobs[rule]
        start = clock()
        alone, _ = _run(held.using, build_rule(job.p, rule), job.files, {rule: job}, False)
        held.fallback_s += clock() - start
        found[rule] = alone[rule]


def _key(params: object) -> str | None:
    try:
        return json.dumps(params, sort_keys=True)
    except (TypeError, ValueError):
        return None


def _batch(
    rules: Mapping[str, Any], tree: Tree, using: SemgrepRunner, alone: bool = False
) -> dict[str, Result]:
    """Rule id → result, with one Semgrep run for every rule the tree has no result for yet
    (and, if that run fails as a whole, one run per rule within the tree's time budget). Never
    raises."""
    held = _memo(tree, using)
    memo = held.results
    out: dict[str, Result] = {}
    jobs: dict[str, _Job] = {}
    keys = {rule: _key(params) for rule, params in rules.items()}
    parsed: dict[str, bool] = {}
    for rule, params in rules.items():
        key = keys[rule]
        if key is not None and key in memo:
            out[rule] = memo[key]
            continue
        try:
            p = parse(params)
            files = select_files(tree, p.globs)
            broken = _unparsed_python(files, parsed) if files and p.language == "python" else None
            if files is None:
                out[rule] = Result(Truth.UNKNOWN, TOO_MANY)
            elif broken:
                # Semgrep's Python parser recovers from some syntax errors without reporting them
                out[rule] = Result(Truth.UNKNOWN, f"{broken} does not parse")
            elif not files:
                out[rule] = _result(p, [])
            else:
                jobs[rule] = _Job(p, files)
        except Exception as e:
            out[rule] = Result(Truth.UNKNOWN, _failed(e))
    if jobs:
        languages = sorted({job.p.language for job in jobs.values()})
        by_language = len(languages) > 1
        config: dict[str, Any] = {"rules": []}
        for rule, job in jobs.items():
            include = None if alone else include_for(job.p.globs)
            config["rules"] += build_rule(job.p, rule, include)["rules"]
        if by_language:
            config["rules"] += [
                {
                    "id": SEEN_ID + lang,
                    "message": "seen",
                    "severity": "INFO",
                    "languages": [lang],
                    "pattern-regex": r"\A",
                }
                for lang in languages
            ]
        union = {path: text for job in jobs.values() for path, text in job.files.items()}
        found, whole = _run(using, config, union, jobs, by_language)
        if len(jobs) > 1 and whole:
            _one_by_one([r for r in jobs if r in whole], jobs, found, held)
        for rule, job in jobs.items():
            out[rule] = _result(job.p, found[rule])
    for rule, key in keys.items():
        if key is not None:
            memo[key] = out[rule]
    return out


def evaluate(params: Mapping[str, Any], tree: Tree, using: SemgrepRunner | None = None) -> Result:
    """A batch of one. Never raises: whatever goes wrong is `unknown`, and unknown never
    flags."""
    return _batch({RULE_ID: params}, tree, using or runner, alone=True)[RULE_ID]


def evaluate_many(
    checks: Mapping[int, Mapping[str, Any]], tree: Tree, using: SemgrepRunner | None = None
) -> dict[int, Result]:
    """Assumption id → result, from one Semgrep run for the whole tree (rule ids
    `dt-a<assumption id>`). Each rule is limited to its own files, capped on its own, and made
    unknown only by a failure that concerns it: if the run fails as a whole, the rules are run
    one by one (`_one_by_one`). Results are kept for as long as the `tree`
    object lives, so a second caller at the same tree starts no second run. Never raises."""
    out = _batch({rule_id(i): params for i, params in checks.items()}, tree, using or runner)
    return {i: out[rule_id(i)] for i in checks}
