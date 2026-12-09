"""The `semgrep` check kind (spec 05 §1): a structural pattern over the files at one commit.

Plain code, no LLM. We build the rule from a small allowlist of params; a user's rule is never
passed through. Semgrep runs as a subprocess behind `SemgrepRunner`, on a temporary directory
holding only the files the globs match, never on a checkout. No registry, no network.

A match is positive evidence: if any file matches, the answer comes from the matches even when
other files could not be checked. Otherwise anything that is not a clean answer (Semgrep
missing, a timeout, an error exit, a file that could not be checked, too many files) is
`unknown`, and unknown never flags.
"""

from __future__ import annotations

import ast
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import warnings
from collections.abc import Mapping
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
MAX_PATTERN_CHARS = 400
MAX_GLOB_CHARS = 200
MAX_GLOB_STARS = 4
IGNORE_FILE = ".semgrepignore"
MAX_FILES = 300
MAX_BYTES = 5_000_000
DEFAULT_TIMEOUT_S = 30.0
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


def build_rule(p: SemgrepParams) -> dict[str, Any]:
    """The one-rule Semgrep config for `p`. Only the allowlisted pattern fields go in."""
    body = p.model_dump(
        by_alias=True, exclude_none=True, include={"pattern", "patterns", "pattern_either"}
    )
    if p.pattern_either is not None:
        # our params take plain strings; Semgrep's schema wants one object per alternative
        body["pattern-either"] = [{"pattern": alt} for alt in p.pattern_either]
    rule = {"id": RULE_ID, "message": "match", "severity": "INFO", "languages": [p.language]}
    return {"rules": [{**rule, **body}]}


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


class SemgrepRunner(Protocol):
    def run(self, rule: Mapping[str, Any], files: Mapping[str, str]) -> RunOutput:
        """Run the one-rule config over `files` (repo-relative path → text)."""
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
        configured = os.environ.get("DT_SEMGREP_BIN")
        name = configured or "semgrep"
        found = shutil.which(name)
        if found is None:
            raise SemgrepUnavailable(
                f"{name} is not installed (pip install 'decision-tracker[semgrep]')"
            )
        binary = os.path.abspath(found)  # the run changes directory
        if not configured and sys.platform == "win32" and _in_cwd(binary):
            # Windows' which() looks in the current directory before PATH: inside a checkout,
            # a PR could add semgrep.bat at the root and have it run
            raise SemgrepUnavailable(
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
                    stderr=subprocess.PIPE,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    start_new_session=True,
                )
            except OSError as e:
                raise SemgrepUnavailable(f"semgrep could not start: {e}") from e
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
class Scan:
    """What one run says: match locations (`path:line`), and the staged files it did not check
    (or that it reported an error for)."""

    found: list[str]
    unchecked: list[str]


def _scan(out: RunOutput, files: Mapping[str, str]) -> Scan | str:
    """The matches and the gaps, or a string saying why the run gives no answer at all."""
    try:
        data = json.loads(out.stdout)
    except ValueError:
        data = None
    if not isinstance(data, dict):
        return f"semgrep gave no JSON output (exit {out.returncode})"
    unchecked: list[str] = []
    for e in data.get("errors") or []:
        # a real run reports a (partly) unparsed target as level "warn" with its path, and a
        # rule it rejects as level "error"; a warning that names no file says nothing about ours
        err = e if isinstance(e, dict) else {"level": "error", "type": e}
        kind = err.get("type")
        kind = kind[0] if isinstance(kind, list) and kind else kind
        what = " ".join(str(x) for x in (kind, err.get("path")) if x)
        if err.get("path"):
            unchecked.append(f"semgrep could not check every file ({what})")
        elif err.get("level") != "warn":
            # nothing tied to one file: the whole run is suspect
            return f"semgrep could not check every file ({what or 'error'})"
    if out.returncode != 0:
        return f"semgrep exited with {out.returncode}"
    paths = data.get("paths")
    scanned = paths.get("scanned") if isinstance(paths, dict) else None
    if not isinstance(scanned, list):
        return "semgrep did not say which files it scanned"
    seen = {_path(s) for s in scanned}
    missed = [f for f in files if f not in seen]
    if missed:
        # skipped for its size or an ignore rule: no match there proves nothing
        unchecked.append(f"semgrep did not scan {len(missed)} file(s) ({missed[0]})")
    found: set[tuple[str, int]] = set()
    for r in data.get("results") or []:
        path = _path(r.get("path", ""))
        if path in files:
            found.add((path, int((r.get("start") or {}).get("line", 0))))
    return Scan([f"{path}:{line}" for path, line in sorted(found)], unchecked)


def _unparsed_python(files: Mapping[str, str]) -> list[str]:
    """The `.py` / `.pyi` files that are not valid Python.

    This parses with the grammar of the Python running `dt`, not a fixed version: code that
    uses syntax newer than the host's reads as "does not parse", so it is left out of the run
    (unknown unless another file matches)."""
    broken: list[str] = []
    for path, text in files.items():
        if path.endswith((".py", ".pyi")):
            try:
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore")
                    ast.parse(text)
            except (SyntaxError, ValueError, RecursionError, MemoryError):
                broken.append(path)
    return broken


def evaluate(params: Mapping[str, Any], tree: Tree, using: SemgrepRunner | None = None) -> Result:
    """Never raises: whatever goes wrong is `unknown`, and unknown never flags."""
    try:
        return _evaluate(parse(params), tree, using or runner)
    except SemgrepUnavailable as e:
        return Result(Truth.UNKNOWN, str(e))
    except Exception as e:
        return Result(Truth.UNKNOWN, f"semgrep check failed ({type(e).__name__}: {e})"[:200])


def _with_stderr(detail: str, out: RunOutput) -> str:
    """For a run that failed as a whole: the end of Semgrep's stderr says why."""
    return f"{detail}; stderr: {out.stderr}" if out.stderr else detail


def _evaluate(p: SemgrepParams, tree: Tree, using: SemgrepRunner) -> Result:
    sel = select_files(tree, p.globs, p.language)
    if sel is None:
        return Result(Truth.UNKNOWN, TOO_MANY)
    unchecked = list(sel.unchecked)
    files = sel.files
    if p.language == "python":
        # Semgrep's Python parser recovers from some syntax errors without reporting them, so
        # we leave such files out of the run rather than trust a partial parse
        broken = _unparsed_python(files)
        unchecked += [f"{path} does not parse" for path in broken]
        files = {k: v for k, v in files.items() if k not in broken}
    found: list[str] = []
    if files:
        out = using.run(build_rule(p), files)
        scan = _scan(out, files)
        if isinstance(scan, str):
            return Result(Truth.UNKNOWN, _with_stderr(scan, out))
        found = scan.found
        unchecked += scan.unchecked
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
