"""The `semgrep` check kind (spec 05 §1): a structural pattern over the files at one commit.

Plain code, no LLM. We build the rule from a small allowlist of params; a user's rule is never
passed through. Semgrep runs as a subprocess behind `SemgrepRunner`, on a temporary directory
holding only the files the globs match, never on a checkout. No registry, no network.

Anything that is not a clean answer (Semgrep missing, a timeout, an error exit, a file it could
not parse, too many files) is `unknown`, and unknown never flags.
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

from decision_tracker.assumption_checks import Result, Tree, Truth, matches

RULE_ID = "dt-assumption"
MAX_PATTERN_CHARS = 400
MAX_FILES = 300
MAX_BYTES = 5_000_000
DEFAULT_TIMEOUT_S = 30.0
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
    globs: list[Annotated[str, StringConstraints(min_length=1)]] = Field(min_length=1, max_length=5)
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
        if any(g.count("**") > 1 for g in self.globs):
            raise ValueError("a glob may use ** at most once")
        return self


def parse(params: Mapping[str, Any]) -> SemgrepParams:
    """The validated params, or ValueError naming the first problem."""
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


def select_files(tree: Tree, globs: list[str]) -> dict[str, str] | None:
    """The text files under `globs`, or None past the caps (300 files / 5 MB)."""
    files: dict[str, str] = {}
    size = 0
    for path in sorted(tree.paths()):
        if not any(matches(g, path) for g in globs):
            continue
        text = tree.read(path)
        if text is None:
            continue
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
            ".",
        ]

    def run(self, rule: Mapping[str, Any], files: Mapping[str, str]) -> RunOutput:
        name = os.environ.get("DT_SEMGREP_BIN") or "semgrep"
        binary = shutil.which(name)
        if binary is None:
            raise SemgrepUnavailable(
                f"{name} is not installed (pip install 'decision-tracker[semgrep]')"
            )
        with tempfile.TemporaryDirectory(prefix="dt-semgrep-") as tmp:
            root = Path(tmp).resolve()
            target = root / "target"
            target.mkdir()
            for path, text in files.items():
                dest = (target / path).resolve()
                if not dest.is_relative_to(target):
                    raise SemgrepUnavailable(f"semgrep check skipped: unsafe path {path!r}")
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_text(text, encoding="utf-8", newline="")
            ignore = target / ".semgrepignore"
            if not ignore.exists():
                # empty, so Semgrep's default ignore list (tests/, vendor/, ...) doesn't apply
                ignore.write_text("", encoding="utf-8")
            rule_file = root / "rule.json"
            rule_file.write_text(json.dumps(rule), encoding="utf-8")
            env = {**os.environ, "SEMGREP_SEND_METRICS": "off", "SEMGREP_ENABLE_VERSION_CHECK": "0"}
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
                raise SemgrepUnavailable(f"semgrep could not start: {e}") from e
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


def _locations(out: RunOutput, globs: list[str]) -> list[str] | str:
    """Match locations (`path:line`), or a string saying why there is no answer."""
    try:
        data = json.loads(out.stdout)
    except ValueError:
        data = None
    if not isinstance(data, dict):
        return f"semgrep gave no JSON output (exit {out.returncode})"
    for e in data.get("errors") or []:
        # a real run reports a (partly) unparsed target as level "warn" with its path, and a
        # rule it rejects as level "error"; a warning that names no file says nothing about ours
        err = e if isinstance(e, dict) else {"level": "error", "type": e}
        if err.get("path") or err.get("level") != "warn":
            kind = err.get("type")
            kind = kind[0] if isinstance(kind, list) and kind else kind
            what = " ".join(str(x) for x in (kind, err.get("path")) if x)
            return f"semgrep could not check every file ({what or 'error'})"
    if out.returncode != 0:
        return f"semgrep exited with {out.returncode}"
    found: set[tuple[str, int]] = set()
    for r in data.get("results") or []:
        path = str(r.get("path", "")).replace("\\", "/").removeprefix("./")
        if any(matches(g, path) for g in globs):
            found.add((path, int((r.get("start") or {}).get("line", 0))))
    return [f"{path}:{line}" for path, line in sorted(found)]


def _unparsed_python(files: Mapping[str, str]) -> str | None:
    """The first `.py` file that is not valid Python, if any."""
    for path, text in files.items():
        if path.endswith((".py", ".pyi")):
            try:
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore")
                    ast.parse(text)
            except (SyntaxError, ValueError):
                return path
    return None


def evaluate(params: Mapping[str, Any], tree: Tree, using: SemgrepRunner | None = None) -> Result:
    p = parse(params)
    files = select_files(tree, p.globs)
    if files is None:
        return Result(Truth.UNKNOWN, TOO_MANY)
    found: list[str] | str = []
    broken = _unparsed_python(files) if p.language == "python" else None
    if broken:
        # Semgrep's Python parser recovers from some syntax errors without reporting them
        found = f"{broken} does not parse"
    elif files:
        try:
            found = _locations((using or runner).run(build_rule(p), files), p.globs)
        except SemgrepUnavailable as e:
            found = str(e)
    if isinstance(found, str):
        return Result(Truth.UNKNOWN, found)
    value = Truth.TRUE if bool(found) == (p.expect == "present") else Truth.FALSE
    if found:
        more = f" and {len(found) - 3} more" if len(found) > 3 else ""
        where = f"matched at {', '.join(found[:3])}{more}"
    else:
        where = f"no match under {', '.join(p.globs)}"
    return Result(value, f"semgrep {where} (expect {p.expect})")
