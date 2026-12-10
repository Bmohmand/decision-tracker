"""The `semgrep` check kind (spec 05 §1): a structural pattern over the files at one commit.

Plain code, no LLM. We build the rule from a small allowlist of params; a user's rule is never
passed through. Semgrep runs as a subprocess behind `SemgrepRunner`, on a temporary directory
holding only the files the globs match, never on a checkout. No registry, no network.

A match is positive evidence: if any file matches, the answer comes from the matches even when
other files could not be checked. Otherwise anything that is not a clean answer (Semgrep
missing, a timeout, an error exit, a file that could not be checked, too many files) is
`unknown`, and unknown never flags.

All the semgrep checks of one tree share one Semgrep run (`evaluate_many`, spec 05 §1.4): one
rule per assumption, each with its own files, its own matches and its own unchecked files, so
a rule's result is mapped as in a run of its own. Results are cached per tree. A run that fails as
a whole (a timeout, an error exit, files that can't be staged together) is no answer for any
rule, so its rules are then run one by one, within a time budget per tree: one rule or one file
can't make the other checks unknown.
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
STDERR_TAIL = 500
# the extensions Semgrep (1.188) scans for each language; `generic` takes every file
EXTENSIONS: dict[str, tuple[str, ...]] = {
    "python": (".py", ".pyi"),
    "javascript": (".js", ".jsx", ".mjs", ".cjs"),
    "typescript": (".ts", ".tsx"),
    "go": (".go",),
    "java": (".java",),
    "yaml": (".yaml", ".yml"),
    "json": (".json",),
}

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


# what the Action and dt read secrets from; never passed on to Semgrep (#113 review)
SECRET_ENV = frozenset({"DATABASE_URL", "GH_TOKEN", "GITHUB_TOKEN", "ANTHROPIC_API_KEY"})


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


@dataclass
class Selection:
    """The files to stage (path → text), and why each other matched file was left out."""

    files: dict[str, str] = field(default_factory=dict)
    unchecked: list[str] = field(default_factory=list)


def select_files(tree: Tree, globs: list[str], language: str = "generic") -> Selection | None:
    """The files under `globs` with one of `language`'s extensions (any file for `generic`), or
    None past the caps (300 files / 5 MB). A matched file that can't be read as UTF-8 text is
    not staged but listed in `unchecked`: no match there would prove nothing.

    A repo's own `.semgrepignore` files are never selected, at any level: Semgrep would obey
    them, and a PR could then hide the code a check is about."""
    pats = [glob_re(g) for g in globs]
    exts = EXTENSIONS.get(language)
    sel = Selection()
    size = 0
    for path in sorted(tree.paths()):
        name = path.rsplit("/", 1)[-1]
        if name == IGNORE_FILE or not any(rx.match(path) for rx in pats):
            continue
        if exts is not None and not name.endswith(exts):
            continue  # Semgrep would skip it for this language, so it can't hold a match
        try:
            text = tree.read(path)
        except UnicodeError:
            text = None
        if text is None:
            sel.unchecked.append(f"{path} is not readable as UTF-8 text")
            continue
        size += len(text.encode("utf-8", "replace"))
        if len(sel.files) >= MAX_FILES or size > MAX_BYTES:
            return None
        sel.files[path] = text
    return sel


# ---------------------------------------------------------------- runners


@dataclass(frozen=True)
class RunOutput:
    returncode: int
    stdout: str
    stderr: str = ""  # only the last STDERR_TAIL bytes are kept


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

    def available(self) -> bool:
        return shutil.which(os.environ.get("DT_SEMGREP_BIN") or "semgrep") is not None

    def run(self, rule: Mapping[str, Any], files: Mapping[str, str]) -> RunOutput:
        configured = os.environ.get("DT_SEMGREP_BIN")
        name = configured or "semgrep"
        found = shutil.which(name)
        if found is None:
            raise SemgrepMissing(
                f"{name} is not installed (install Semgrep in its own venv and set "
                "DT_SEMGREP_BIN, or pip install 'decision-tracker[semgrep]')"
            )
        binary = os.path.abspath(found)  # the run changes directory
        if not configured and sys.platform == "win32" and _in_cwd(binary):
            # Windows' which() looks in the current directory before PATH: inside a checkout,
            # a PR could add semgrep.bat at the root and have it run
            # (SemgrepMissing: every other run here would find the same file)
            raise SemgrepMissing(
                f"refusing {binary}: found in the current directory, not on PATH "
                "(set DT_SEMGREP_BIN to use it)"
            )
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
            # no SEMGREP_* setting of the caller's (rules, excludes, tokens, URLs) reaches the run,
            # and none of dt's secrets either: Semgrep needs neither the database nor a token
            env = {
                k: v
                for k, v in os.environ.items()
                if not k.upper().startswith("SEMGREP_") and k.upper() not in SECRET_ENV
            }
            env |= {"SEMGREP_SEND_METRICS": "off", "SEMGREP_ENABLE_VERSION_CHECK": "0"}
            try:
                # its own session, so a timeout can stop Semgrep's worker processes too
                proc = subprocess.Popen(
                    self.command(binary, rule_file),
                    cwd=target,
                    env=env,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    start_new_session=True,
                )
            except OSError as e:
                raise SemgrepMissing(f"semgrep could not start: {e}") from e
            try:
                stdout, stderr = proc.communicate(timeout=self.timeout)
            except subprocess.TimeoutExpired as e:
                _kill(proc)
                raise SemgrepUnavailable(f"semgrep timed out after {self.timeout:g} s") from e
        return RunOutput(proc.returncode, stdout or "", _tail(stderr or ""))


def _tail(text: str, limit: int = STDERR_TAIL) -> str:
    """The last `limit` bytes of `text` (UTF-8), stripped."""
    raw = text.encode("utf-8", "replace")[-limit:]
    return raw.decode("utf-8", "ignore").strip()


def _in_cwd(binary: str) -> bool:
    try:
        return Path(binary).resolve().parent == Path.cwd().resolve()
    except OSError:
        return True  # can't tell: refuse


@dataclass
class FakeRunner:
    """For tests: returns a canned output (or raises), and records what it was asked to run."""

    output: RunOutput | SemgrepUnavailable
    calls: list[tuple[dict[str, Any], dict[str, str]]] = field(default_factory=list)

    def available(self) -> bool:
        return not isinstance(self.output, SemgrepUnavailable)

    def run(self, rule: Mapping[str, Any], files: Mapping[str, str]) -> RunOutput:
        self.calls.append((dict(rule), dict(files)))
        if isinstance(self.output, SemgrepUnavailable):
            raise self.output
        return self.output


runner: SemgrepRunner = SubprocessRunner()


def available(using: SemgrepRunner | None = None) -> bool:
    """Can the runner give an answer at all here? A cheap look (is the binary there), no run.
    A runner that cannot say is taken to be available."""
    probe = getattr(using or runner, "available", None)
    return bool(probe()) if callable(probe) else True


# ---------------------------------------------------------------- evaluate


def _path(raw: object) -> str:
    return str(raw).replace("\\", "/").removeprefix("./")


@dataclass
class Scan:
    """What one run says for one rule: match locations (`path:line`), and the rule's staged
    files the run did not check (or that it reported an error for)."""

    found: list[str]
    unchecked: list[str]


@dataclass
class _Job:
    """One rule of a run: its params, the files of its own that are staged, and why each other
    file its globs select was left out (not UTF-8 text, Python that does not parse)."""

    p: SemgrepParams
    files: dict[str, str]
    unchecked: list[str] = field(default_factory=list)


def _rule_of(raw: object) -> str:
    # Semgrep may prefix a rule id with the dotted path of its config file
    return str(raw).rsplit(".", 1)[-1]


def _with_stderr(detail: str, out: RunOutput) -> str:
    """For a run that failed as a whole: the end of Semgrep's stderr says why."""
    return f"{detail}; stderr: {out.stderr}" if out.stderr else detail


def _split(
    out: RunOutput,
    files: Mapping[str, Mapping[str, str]],
    languages: Mapping[str, str] | None = None,
) -> tuple[dict[str, Scan | str], set[str]]:
    """Per rule (`files`: rule id → its staged files): its matches and its gaps, or a string
    saying why the run gives it no answer at all.

    An error that names a file is a gap for the rules whose files include it, and for no other
    rule; like a file the run did not scan, it only matters to a rule with no match (a match is
    positive evidence). An error that names a rule and no file is no answer for that rule. An
    error that names neither, an error exit or no output is no answer for any rule.

    `languages` (rule id → language) is given when the run mixes languages: our per-language
    rule then says which files each language really scanned.

    Also the rules the run as a whole failed for: they have no answer from this run, but might
    have one alone."""
    try:
        data = json.loads(out.stdout)
    except ValueError:
        data = None
    if not isinstance(data, dict):
        no_json = _with_stderr(f"semgrep gave no JSON output (exit {out.returncode})", out)
        return dict.fromkeys(files, no_json), set(files)
    staged = {f for own_files in files.values() for f in own_files}
    unchecked: dict[str, list[str]] = {r: [] for r in files}
    errored: set[str] = set()  # the files of ours an error names
    rejected: dict[str, str] = {}  # rule → the error that names it and no file
    failed: str | None = None  # the error that names neither a file nor one of our rules
    for e in data.get("errors") or []:
        # a real run reports a (partly) unparsed target as level "warn" with its path, and a
        # rule it rejects as level "error" with its rule id; a warning that names neither says
        # nothing about ours
        err = e if isinstance(e, dict) else {"level": "error", "type": e}
        path = _path(err["path"]) if err.get("path") else None
        named = _rule_of(err.get("rule_id"))
        kind = err.get("type")
        kind = kind[0] if isinstance(kind, list) and kind else kind
        what = " ".join(str(x) for x in (kind, err.get("path")) if x)
        why = f"semgrep could not check every file ({what or 'error'})"
        if path is not None:
            # a file of ours: a gap for the rules it belongs to (and the rule the error names).
            # A path that is not ours can't be attributed, so it is a gap for every rule
            hit = [r for r in files if path in files[r] or r == named or path not in staged]
            errored.add(path)
            for r in hit:
                if why not in unchecked[r]:  # several rules of a batch report the same file
                    unchecked[r].append(why)
        elif named in files:
            rejected.setdefault(named, why)
        elif err.get("level") != "warn":
            # nothing tied to one file or rule: the whole run is suspect
            failed = failed or why
    found: dict[str, set[tuple[str, int]]] = {r: set() for r in files}
    seen: dict[str, set[str]] = {}
    for r in data.get("results") or []:
        rule, path = _rule_of(r.get("check_id")), _path(r.get("path", ""))
        if rule.startswith(SEEN_ID):
            seen.setdefault(rule.removeprefix(SEEN_ID), set()).add(path)
        elif rule in files and path in files[rule]:
            # the post-filter: a rule's files are the ones its own globs select
            found[rule].add((path, int((r.get("start") or {}).get("line", 0))))
    paths = data.get("paths")
    scanned = paths.get("scanned") if isinstance(paths, dict) else None
    everyone = {_path(x) for x in scanned} if isinstance(scanned, list) else set()
    if failed is None and out.returncode != 0:
        failed = f"semgrep exited with {out.returncode}"
    if failed is None and not isinstance(scanned, list):
        failed = "semgrep did not say which files it scanned"
    result: dict[str, Scan | str] = {}
    whole: set[str] = set()
    for r, own_files in files.items():
        if r in rejected:
            result[r] = _with_stderr(rejected[r], out)
        elif failed is not None:
            whole.add(r)
            result[r] = _with_stderr(failed, out)
        else:
            # `paths.scanned` covers the whole run; with several languages in it, our
            # per-language rule says which files this rule's language really looked at
            mine = everyone & seen.get(languages[r], set()) if languages else everyone
            # (a file with an error of its own is already a gap: Semgrep drops its results)
            missed = [f for f in own_files if f not in mine and f not in errored]
            if missed:
                # skipped for its size or an ignore rule: no match there proves nothing
                unchecked[r].append(f"semgrep did not scan {len(missed)} file(s) ({missed[0]})")
            result[r] = Scan([f"{path}:{line}" for path, line in sorted(found[r])], unchecked[r])
    return result, whole


def _scan(out: RunOutput, files: Mapping[str, str]) -> Scan | str:
    """One rule's run (`build_rule` with its default id): the matches and the gaps, or a string
    saying why the run gives no answer at all."""
    return _split(out, {RULE_ID: files})[0][RULE_ID]


def _unparsed_python(files: Mapping[str, str], known: dict[str, bool] | None = None) -> list[str]:
    """The `.py` / `.pyi` files that are not valid Python. `known`: path → parses, shared by
    the rules of one batch.

    This parses with the grammar of the Python running `dt`, not a fixed version: code that
    uses syntax newer than the host's reads as "does not parse", so it is left out of the run
    (unknown unless another file matches)."""
    known = {} if known is None else known
    broken: list[str] = []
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
                broken.append(path)
    return broken


def _result(p: SemgrepParams, scan: Scan | str, left_out: list[str]) -> Result:
    """One rule's answer. `left_out`: the files of its own that were never staged."""
    if isinstance(scan, str):
        return Result(Truth.UNKNOWN, scan)
    found = scan.found
    unchecked = left_out + scan.unchecked
    if not found and unchecked:
        # no match, but not every file was checked: that proves nothing. (No stderr here:
        # a run that worked writes only its progress report there.)
        more = f" and {len(unchecked) - 1} more" if len(unchecked) > 1 else ""
        return Result(Truth.UNKNOWN, unchecked[0] + more)
    value = Truth.TRUE if bool(found) == (p.expect == "present") else Truth.FALSE
    if found:
        more = f" and {len(found) - 3} more" if len(found) > 3 else ""
        where = f"matched at {', '.join(found[:3])}{more}"
    else:
        where = f"no match under {', '.join(p.globs)}"
    skipped = f"; {len(unchecked)} file(s) not checked" if unchecked else ""
    return Result(value, f"semgrep {where} (expect {p.expect}{skipped})")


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
    jobs: Mapping[str, _Job],
    by_language: bool,
) -> tuple[dict[str, Scan | str], set[str]]:
    """One Semgrep run over the files of `jobs`, split per rule, and the rules it failed for as
    a whole. Never raises."""
    try:
        union = {path: text for job in jobs.values() for path, text in job.files.items()}
        languages = {r: job.p.language for r, job in jobs.items()} if by_language else None
        own = {r: job.files for r, job in jobs.items()}
        return _split(using.run(config, union), own, languages)
    except SemgrepMissing as e:
        return dict.fromkeys(jobs, _failed(e)), set()
    except Exception as e:
        return dict.fromkeys(jobs, _failed(e)), set(jobs)


def _one_by_one(
    again: list[str],
    jobs: Mapping[str, _Job],
    found: dict[str, Scan | str],
    held: _Held,
) -> None:
    """After a batch run that failed as a whole: each of its rules on its own (only its own
    files staged, its own run, its own timeout), so only the rules that really fail stay
    unknown. All of it takes at most FALLBACK_TIMEOUTS timeouts per tree: a rule starts only
    while a whole timeout is left, and the ones not reached keep no answer. That budget is on
    top of the failed batch run's own timeout, so the worst case is FALLBACK_TIMEOUTS + 1 = 5
    timeouts per tree (150 s at the default 30 s). A PR check evaluates two trees (base and the
    merge commit), about 300 s, which fits the comment job's 10-minute limit."""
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
        alone, _ = _run(held.using, build_rule(job.p, rule), {rule: job}, False)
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
            sel = select_files(tree, p.globs, p.language)
            if sel is None:
                out[rule] = Result(Truth.UNKNOWN, TOO_MANY)
                continue
            job = _Job(p, sel.files, list(sel.unchecked))
            if p.language == "python":
                # Semgrep's Python parser recovers from some syntax errors without reporting
                # them, so we leave such files out of the run rather than trust a partial parse
                broken = _unparsed_python(job.files, parsed)
                job.unchecked += [f"{path} does not parse" for path in broken]
                job.files = {k: v for k, v in job.files.items() if k not in broken}
            if job.files:
                jobs[rule] = job
            else:
                out[rule] = _result(p, Scan([], []), job.unchecked)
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
        found, whole = _run(using, config, jobs, by_language)
        if len(jobs) > 1 and whole:
            _one_by_one([r for r in jobs if r in whole], jobs, found, held)
        for rule, job in jobs.items():
            out[rule] = _result(job.p, found[rule], job.unchecked)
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
    one by one (`_one_by_one`). A match is positive evidence per rule, as in a run of its own.
    Results are kept for as long as the `tree` object lives, so a second caller at the same
    tree starts no second run. Never raises."""
    out = _batch({rule_id(i): params for i, params in checks.items()}, tree, using or runner)
    return {i: out[rule_id(i)] for i in checks}
