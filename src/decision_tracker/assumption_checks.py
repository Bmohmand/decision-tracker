"""The four spec 01 check types (`dependency`, `pattern`, `config_value`, `symbol`) and spec
03's `decision` ("decision B is still in place") as pure functions over a file tree at one
commit. Plain code, no LLM, no git, no database. The sixth, `semgrep` (spec 05), lives in
`semgrep_check.py`; its subprocess is behind a runner Protocol.

A check evaluates to true / false / unknown. Unknown never flags. Each check's `reads` (the
paths it looks at) is derived from its type + params, never typed by hand; the staleness funnel
uses it to pick the assumptions a diff can affect.

Not wired into anything yet: callers pass a `Tree` (e.g. files at a git commit).
"""

from __future__ import annotations

import ast
import configparser
import re
import tomllib
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Protocol

from packaging.requirements import InvalidRequirement, Requirement
from packaging.specifiers import InvalidSpecifier, SpecifierSet
from packaging.utils import canonicalize_name
from packaging.version import InvalidVersion, Version
from pydantic import ValidationError

from decision_tracker import checks
from decision_tracker.models import Check, CheckType


class CheckKind(StrEnum):
    DEPENDENCY = "dependency"
    PATTERN = "pattern"
    CONFIG_VALUE = "config_value"
    SYMBOL = "symbol"
    DECISION = "decision"
    SEMGREP = "semgrep"


class Truth(StrEnum):
    TRUE = "true"
    FALSE = "false"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class Result:
    value: Truth
    detail: str
    warning: str | None = None


class Tree(Protocol):
    """Files at one commit. Paths are repo-relative with forward slashes."""

    def read(self, path: str) -> str | None: ...

    def paths(self) -> Iterable[str]: ...


class MemoryTree:
    """A `Tree` backed by a dict, for tests and callers that already hold the files."""

    def __init__(self, files: Mapping[str, str]) -> None:
        self._files = dict(files)

    def read(self, path: str) -> str | None:
        return self._files.get(path)

    def paths(self) -> Iterable[str]:
        return list(self._files)


_DEP_FILES = ("requirements*.txt", "pyproject.toml", "setup.cfg")


def _repo_relative(path: str) -> list[str] | None:
    """The `/`-separated parts of `path` if it stays inside the repo, else None: not empty, not
    absolute, no drive letter, no `.` or `..` part. `\\` counts as a separator. The one "inside
    the repo" rule, shared by the `dependency` check's `file` and the `decision` anchor path."""
    parts = path.replace("\\", "/").split("/")
    if not path or parts[0] == "" or ":" in parts[0] or ".." in parts or "." in parts:
        return None
    return parts


def is_manifest(path: str) -> bool:
    """A dependency manifest the `dependency` check can read, in any folder: its `file` param.
    One literal repo-relative path (`_repo_relative`), and stricter still: no globs, no `\\`
    or `:` anywhere, no empty or padded parts."""
    parts = _repo_relative(path)
    return (
        parts is not None
        and not re.search(r"[*?\[\\:]", path)
        and not any(p == "" or p != p.strip() for p in parts)
        and any(matches(g, parts[-1]) for g in _DEP_FILES)
    )


# ---------------------------------------------------------------- params + reads


def validate(kind: CheckKind, params: Mapping[str, Any]) -> None:
    """Raise ValueError if `params` don't fit `kind`."""

    def need(*keys: str) -> None:
        # missing means absent or empty, not falsy: `value: 0` / `False` are fine config values
        missing = [k for k in keys if params.get(k) in (None, "", [])]
        if missing:
            raise ValueError(f"{kind} check needs {', '.join(missing)}")

    def text(*keys: str) -> None:
        # typed JSON can put a number or a list where a string belongs: refuse it here, so
        # nothing downstream (re.compile, SpecifierSet, a path lookup) raises a TypeError
        wrong = [k for k in keys if not isinstance(params.get(k), str)]
        if wrong:
            raise ValueError(f"{kind} check needs text for {', '.join(wrong)}")

    if kind is CheckKind.DEPENDENCY:
        need("package", "specifier")
        text("package", "specifier")
        try:
            SpecifierSet(params["specifier"])
        except InvalidSpecifier as e:
            raise ValueError(f"bad specifier {params['specifier']!r}") from e
        file = params.get("file")
        if file is not None and not (isinstance(file, str) and is_manifest(file)):
            raise ValueError(
                f"file must be a repo-relative path to one of {', '.join(_DEP_FILES)}, not {file!r}"
            )
    elif kind is CheckKind.PATTERN:
        need("regex", "globs")
        text("regex")
        globs = params["globs"]
        if not isinstance(globs, str) and not (
            isinstance(globs, list) and all(isinstance(g, str) for g in globs)
        ):
            raise ValueError("pattern check needs globs as text or a list of text")
        if params.get("expect", "present") not in ("present", "absent"):
            raise ValueError("expect must be 'present' or 'absent'")
        try:
            re.compile(params["regex"])
        except re.error as e:
            raise ValueError(f"bad regex: {e}") from e
    elif kind is CheckKind.CONFIG_VALUE:
        need("file", "name", "value")
        text("file", "name")
    elif kind is CheckKind.SYMBOL:
        need("file", "qualname")
        text("file", "qualname")
    elif kind is CheckKind.DECISION:
        need("decision_id", "anchor")
        if not isinstance(params["decision_id"], str):
            raise ValueError("decision check's decision_id must be a string")
        _anchor(params)
    elif kind is CheckKind.SEMGREP:
        from decision_tracker import semgrep_check

        semgrep_check.parse(params)
    else:
        raise ValueError(f"no validation for check type {kind!r}")


def _globs(params: Mapping[str, Any]) -> list[str]:
    g = params["globs"]
    return [g] if isinstance(g, str) else list(g)


def reads(kind: CheckKind, params: Mapping[str, Any]) -> list[str]:
    """Paths / globs the check looks at, derived from type + params."""
    if kind is CheckKind.DEPENDENCY:
        # the root manifests, or the one subfolder manifest named by `file` (spec 03 section 5)
        return [params["file"]] if params.get("file") else list(_DEP_FILES)
    if kind is CheckKind.PATTERN:
        return _globs(params)
    if kind in (CheckKind.CONFIG_VALUE, CheckKind.SYMBOL):
        return [params["file"]]
    if kind is CheckKind.DECISION:
        # the other decision's file: the path lives in the anchor snapshot, not stored twice
        # (malformed params read nothing, so a bad row can't break the funnel for its repo)
        try:
            return [_anchor(params).path]
        except ValueError:
            return []
    if kind is CheckKind.SEMGREP:
        from decision_tracker import semgrep_check

        return semgrep_check.reads(params)
    raise ValueError(f"no reads for check type {kind!r}")


def _glob_re(glob: str) -> re.Pattern[str]:
    out, i = "", 0
    while i < len(glob):
        if glob.startswith("**/", i):
            out, i = out + "(?:.*/)?", i + 3
        elif glob.startswith("**", i):
            out, i = out + ".*", i + 2
        elif glob[i] == "*":
            out, i = out + "[^/]*", i + 1
        elif glob[i] == "?":
            out, i = out + "[^/]", i + 1
        else:
            out, i = out + re.escape(glob[i]), i + 1
    return re.compile(out + r"\Z")


def matches(glob: str, path: str) -> bool:
    """Whole-path glob match: `*` stays inside one directory, `**/` spans any number."""
    return _glob_re(glob).match(path) is not None


def touches(read_globs: Iterable[str], changed: Iterable[str]) -> bool:
    """True if any changed path falls under the check's `reads`."""
    pats = [_glob_re(g) for g in read_globs]
    return any(p.match(c) for c in changed for p in pats)


# ---------------------------------------------------------------- evaluate


def evaluate(kind: CheckKind, params: Mapping[str, Any], tree: Tree) -> Result:
    if kind is CheckKind.DEPENDENCY:
        return _dependency(params["package"], params["specifier"], tree, params.get("file"))
    if kind is CheckKind.PATTERN:
        return _pattern(params["regex"], _globs(params), params.get("expect", "present"), tree)
    if kind is CheckKind.CONFIG_VALUE:
        return _config_value(params["file"], params["name"], str(params["value"]), tree)
    if kind is CheckKind.SYMBOL:
        return _symbol(params["file"], params["qualname"], tree)
    if kind is CheckKind.DECISION:
        return _decision(params, tree)
    if kind is CheckKind.SEMGREP:
        from decision_tracker import semgrep_check

        return semgrep_check.evaluate(params, tree)
    raise ValueError(f"no evaluation for check type {kind!r}")


def evaluate_many(
    checks: Mapping[int, tuple[CheckKind, Mapping[str, Any]]], tree: Tree
) -> dict[int, Result]:
    """Several assumptions' checks (keyed by assumption id) at one tree. All the `semgrep` ones
    share one Semgrep run (spec 05 §1.4); the other kinds are evaluated one by one."""
    out: dict[int, Result] = {}
    batch: dict[int, Mapping[str, Any]] = {}
    for key, (kind, params) in checks.items():
        if kind is CheckKind.SEMGREP:
            batch[key] = params
        else:
            out[key] = evaluate(kind, params, tree)
    if batch:
        from decision_tracker import semgrep_check

        out |= semgrep_check.evaluate_many(batch, tree)
    return out


# dependency ------------------------------------------------------------------

Bound = tuple[Version, bool]  # (version, inclusive)


def _declared(package: str, tree: Tree, file: str | None = None) -> list[tuple[str, Requirement]]:
    """Where `package` is declared: in the root manifests, or only in `file` when given."""
    want = canonicalize_name(package)
    lines: list[tuple[str, str]] = []
    for path in sorted(tree.paths()) if file is None else [file]:
        text = tree.read(path)
        if text is None:
            continue
        name = path if file is None else path.rsplit("/", 1)[-1]
        if matches("requirements*.txt", name):
            lines += [(path, ln.split("#", 1)[0].strip()) for ln in text.splitlines()]
        elif name == "pyproject.toml":
            try:
                proj = tomllib.loads(text).get("project", {})
            except tomllib.TOMLDecodeError:
                continue
            deps = list(proj.get("dependencies", []))
            for extra in proj.get("optional-dependencies", {}).values():
                deps += extra
            lines += [(path, d) for d in deps]
        elif name == "setup.cfg":
            cfg = configparser.ConfigParser()
            try:
                cfg.read_string(text)
            except configparser.Error:
                continue
            raw = cfg.get("options", "install_requires", fallback="")
            lines += [(path, ln.strip()) for ln in raw.splitlines()]
    found: list[tuple[str, Requirement]] = []
    for path, ln in lines:
        if not ln or ln.startswith("-"):
            continue
        try:
            req = Requirement(ln)
        except InvalidRequirement:
            continue
        if canonicalize_name(req.name) == want:
            found.append((path, req))
    return found


def declares(package: str, tree: Tree, file: str | None = None) -> bool:
    """Is `package` declared at all, in the root manifests or in `file`?"""
    return bool(_declared(package, tree, file))


def _ver(text: str) -> Version | None:
    try:
        return Version(text)
    except InvalidVersion:
        return None


def _range(spec: SpecifierSet) -> tuple[Bound | None, Bound | None]:
    """The specifier set as one interval [lo, hi]. `!=` holes are ignored."""
    lo: Bound | None = None
    hi: Bound | None = None

    def raise_lo(b: Bound) -> None:
        nonlocal lo
        if lo is None or b[0] > lo[0] or (b[0] == lo[0] and not b[1]):
            lo = b

    def lower_hi(b: Bound) -> None:
        nonlocal hi
        if hi is None or b[0] < hi[0] or (b[0] == hi[0] and not b[1]):
            hi = b

    for s in spec:
        op, text = s.operator, s.version
        if op == "!=":
            continue
        if op == "==" and text.endswith(".*"):
            base = _ver(text[:-2])
            if base is None:
                continue
            rel = list(base.release)
            rel[-1] += 1
            raise_lo((base, True))
            lower_hi((Version(".".join(map(str, rel))), False))
            continue
        v = _ver(text)
        if v is None:
            continue
        if op in ("==", "==="):
            raise_lo((v, True))
            lower_hi((v, True))
        elif op == ">=":
            raise_lo((v, True))
        elif op == ">":
            raise_lo((v, False))
        elif op == "<=":
            lower_hi((v, True))
        elif op == "<":
            lower_hi((v, False))
        elif op == "~=":
            rel = list(v.release[:-1])
            rel[-1] += 1
            raise_lo((v, True))
            lower_hi((Version(".".join(map(str, rel))), False))
    return lo, hi


def _fmt(lo: Bound | None, hi: Bound | None) -> str:
    left = "(-inf" if lo is None else ("[" if lo[1] else "(") + str(lo[0])
    right = "inf)" if hi is None else str(hi[0]) + ("]" if hi[1] else ")")
    return f"{left}, {right}"


def _dependency(package: str, specifier: str, tree: Tree, file: str | None = None) -> Result:
    found = _declared(package, tree, file)
    if not found:
        return Result(Truth.UNKNOWN, f"{package} is not declared" + (f" in {file}" if file else ""))
    declared = SpecifierSet()
    for _, req in found:
        declared &= req.specifier
    where = ", ".join(sorted({p for p, _ in found}))
    lo, hi = _range(declared)
    shown = f"{package} declared {declared or '(any)'} in {where}"

    # exact pin: test the one version against the full assumption, `!=` included
    if lo is not None and hi is not None and lo == hi and lo[1]:
        ok = SpecifierSet(specifier).contains(lo[0], prereleases=True)
        return Result(Truth.TRUE if ok else Truth.FALSE, f"{shown}; assumption {specifier}")

    alo, ahi = _range(SpecifierSet(specifier))
    open_ends: list[str] = []
    if ahi is not None and hi is None:
        open_ends.append("a newer")
    if alo is not None and lo is None:
        open_ends.append("an older")
    if open_ends:
        return Result(
            Truth.UNKNOWN,
            f"{shown}; assumption {specifier}",
            warning=f"{package} could install {' or '.join(open_ends)} version than {specifier}",
        )
    ok_hi = (
        ahi is None or hi is None or hi[0] < ahi[0] or (hi[0] == ahi[0] and (ahi[1] or not hi[1]))
    )
    ok_lo = (
        alo is None or lo is None or lo[0] > alo[0] or (lo[0] == alo[0] and (alo[1] or not lo[1]))
    )
    value = Truth.TRUE if ok_hi and ok_lo else Truth.FALSE
    return Result(value, f"{shown} {_fmt(lo, hi)}; assumption {specifier} {_fmt(alo, ahi)}")


# pattern ---------------------------------------------------------------------


def _pattern(regex: str, globs: list[str], expect: str, tree: Tree) -> Result:
    rx = re.compile(regex, re.MULTILINE)
    pats = [_glob_re(g) for g in globs]
    hit: str | None = None
    for path in sorted(tree.paths()):
        if not any(p.match(path) for p in pats):
            continue
        text = tree.read(path)
        if text is not None and rx.search(text):
            hit = path
            break
    present = hit is not None
    value = Truth.TRUE if present == (expect == "present") else Truth.FALSE
    where = f"found in {hit}" if hit else f"not found under {', '.join(globs)}"
    return Result(value, f"/{regex}/ {where} (expect {expect})")


# config_value ----------------------------------------------------------------

_LINE = r"^\s*{name}\s*(?::\s*[\w\[\], .]+?\s*)?[=:]\s*(.+?)\s*(?:#.*)?$"


def _same(a: str, b: str) -> bool:
    try:
        return ast.literal_eval(a) == ast.literal_eval(b)
    except (ValueError, SyntaxError, TypeError, MemoryError, RecursionError):
        return a.strip().strip("\"'") == b.strip().strip("\"'")


def _config_value(file: str, name: str, value: str, tree: Tree) -> Result:
    text = tree.read(file)
    if text is None:
        return Result(Truth.FALSE, f"{file} does not exist")
    now: str | None = None
    if file.endswith(".py"):
        try:
            mod = ast.parse(text)
        except SyntaxError:
            return Result(Truth.UNKNOWN, f"{file} does not parse")
        for node in mod.body:
            if isinstance(node, ast.Assign) and any(
                isinstance(t, ast.Name) and t.id == name for t in node.targets
            ):
                now = ast.unparse(node.value)
            elif (
                isinstance(node, ast.AnnAssign)
                and isinstance(node.target, ast.Name)
                and node.target.id == name
                and node.value is not None
            ):
                now = ast.unparse(node.value)
    else:
        rx = re.compile(_LINE.format(name=re.escape(name)))
        for ln in text.splitlines():
            m = rx.match(ln)
            if m:
                now = m.group(1)
    if now is None:
        return Result(Truth.FALSE, f"{name} is not set in {file}")
    if _same(now, value):
        return Result(Truth.TRUE, f"{name} = {now} in {file}")
    return Result(Truth.FALSE, f"{name} = {now} in {file}, expected {value}")


# symbol ----------------------------------------------------------------------

_DEFS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)


def _symbol(file: str, qualname: str, tree: Tree) -> Result:
    text = tree.read(file)
    if text is None:
        return Result(Truth.FALSE, f"{file} does not exist")
    try:
        body: list[ast.stmt] = ast.parse(text).body
    except SyntaxError:
        return Result(Truth.UNKNOWN, f"{file} does not parse")
    for part in qualname.split("."):
        node = next((n for n in body if isinstance(n, _DEFS) and n.name == part), None)
        if node is None:
            return Result(Truth.FALSE, f"{qualname} not found in {file}")
        body = node.body
    return Result(Truth.TRUE, f"{qualname} defined in {file}")


# decision --------------------------------------------------------------------


# what `checks.evaluate` reads from an anchor check's params, per type
_ANCHOR_KEYS = {
    CheckType.VERSION_CONSTRAINT: ("package", "specifier"),
    CheckType.CONFIG_VALUE: ("name", "value"),
    CheckType.PATTERN_PRESENT: ("line",),
}


def _anchor(params: Mapping[str, Any]) -> Check:
    """The anchor snapshot of a `decision` check, or ValueError if `checks.evaluate` couldn't
    run it: not a `Check`, a path outside the repo, or its own params missing or malformed."""
    try:
        anchor = Check.model_validate(params.get("anchor"))
    except ValidationError as e:
        raise ValueError("decision check's anchor is not a stored anchor check") from e
    if _repo_relative(anchor.path) is None:
        raise ValueError(f"decision check's anchor path {anchor.path!r} is not inside the repo")
    missing = [k for k in _ANCHOR_KEYS[anchor.type] if k not in anchor.params]
    if missing:
        raise ValueError(f"decision check's anchor needs {', '.join(missing)}")
    if anchor.type is CheckType.VERSION_CONSTRAINT:
        try:
            SpecifierSet(anchor.params["specifier"])
        except InvalidSpecifier as e:
            raise ValueError(f"decision check's anchor has a bad specifier: {e}") from e
    return anchor


def _decision(params: Mapping[str, Any], tree: Tree) -> Result:
    """Decision B is still in place: B's anchor check, as snapshotted when the edge was pinned,
    against B's file at this commit. No store lookup, so it means what an UNDO on B means and
    gives the same answer for the same tree. Params that can't be evaluated are unknown."""
    try:
        anchor = _anchor(params)
    except ValueError as e:
        return Result(Truth.UNKNOWN, str(e))
    found = checks.evaluate(anchor, tree.read(anchor.path))
    return Result(Truth.TRUE if found.passed else Truth.FALSE, found.detail)
