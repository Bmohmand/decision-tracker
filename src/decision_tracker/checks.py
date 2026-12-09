"""Check builder + evaluator. Turning a decision into a check is plain code for the
three alpha check types; the LLM only proposes checks for prose assumptions (backlog).

A check is kept only if it passes on the commit where the decision was made.
"""

from __future__ import annotations

import re
from pathlib import Path

from packaging.requirements import InvalidRequirement, Requirement
from packaging.specifiers import SpecifierSet

from decision_tracker import git
from decision_tracker.models import Check, CheckResult, CheckType, Decision, DecisionKind

_CONST = re.compile(r"^\s*([A-Z][A-Z0-9_]*)\s*(?::\s*\w+\s*)?=\s*([^#\n]+?)\s*(?:#.*)?$")
_QUOTED = re.compile(r"""["']([^"']+)["']""")


# specifier operators that hold a version back; a floor (>=, >) alone doesn't
_HOLDING_OPS = {"==", "===", "~=", "!=", "<", "<="}


def _parse_reqs(line: str) -> list[Requirement]:
    """Every requirement on a line: the bare one in requirements.txt, or each quoted one in
    pyproject.toml / setup.cfg (`deps = ["a>=1", "b>=1,<2"]` gives both)."""
    text = line.split("#", 1)[0].strip()
    quoted = _QUOTED.findall(text)
    out = []
    for candidate in quoted or [text.rstrip(",\\ ")]:
        try:
            out.append(Requirement(candidate))
        except InvalidRequirement:
            continue
    return out


def _holding(req: Requirement) -> set[str]:
    return {str(s) for s in req.specifier if s.operator in _HOLDING_OPS}


def _parse_req(snippet: str) -> Requirement | None:
    """The requirement a pin decision is about: the first one on the line that holds a version
    back (so a cap on the second quoted package isn't anchored to the first)."""
    reqs = _parse_reqs(snippet)
    return next((r for r in reqs if _holding(r)), reqs[0] if reqs else None)


def _norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def build_check(d: Decision) -> Check | None:
    if d.kind is DecisionKind.VERSION_PIN:
        req = _parse_req(d.snippet)
        if req is None:
            return None
        return Check(
            type=CheckType.VERSION_CONSTRAINT,
            path=d.path,
            params={"package": _norm(req.name), "specifier": str(req.specifier)},
            description=f"{req.name} stays constrained to {req.specifier}",
        )
    if d.kind is DecisionKind.TUNING_CONSTANT:
        m = _CONST.match(d.snippet)
        if not m:
            return None
        return Check(
            type=CheckType.CONFIG_VALUE,
            path=d.path,
            params={"name": m.group(1), "value": m.group(2).strip()},
            description=f"{m.group(1)} stays {m.group(2).strip()}",
        )
    return Check(
        type=CheckType.PATTERN_PRESENT,
        path=d.path,
        params={"line": d.snippet},
        description="this line is still present",
    )


def evaluate(check: Check, text: str | None) -> CheckResult:
    if text is None:
        return CheckResult(passed=False, detail=f"{check.path} no longer exists")
    lines = text.splitlines()
    if check.type is CheckType.VERSION_CONSTRAINT:
        pkg, spec = check.params["package"], check.params["specifier"]
        # the decision is what holds the version back: raising only the floor of a capped range
        # (>=0.40,<0.47 -> >=0.41,<0.47) keeps the cap, so it isn't an undo
        held = {str(s) for s in SpecifierSet(spec) if s.operator in _HOLDING_OPS}
        for ln in lines:
            for req in _parse_reqs(ln):
                if _norm(req.name) != pkg:
                    continue
                now = str(req.specifier)
                if now == spec or (held and held <= _holding(req)):
                    return CheckResult(passed=True, detail=f"{pkg} still {now}")
                return CheckResult(
                    passed=False, detail=f"{pkg} changed from `{spec}` to `{now or 'unpinned'}`"
                )
        return CheckResult(passed=False, detail=f"{pkg} was removed from {check.path}")
    if check.type is CheckType.CONFIG_VALUE:
        name, value = check.params["name"], check.params["value"]
        for ln in lines:
            m = _CONST.match(ln)
            if m and m.group(1) == name:
                now = m.group(2).strip()
                if now == value:
                    return CheckResult(passed=True, detail=f"{name} still {value}")
                return CheckResult(passed=False, detail=f"{name} changed from {value} to {now}")
        return CheckResult(passed=False, detail=f"{name} was removed")
    # PATTERN_PRESENT
    target = check.params["line"].strip()
    if any(ln.strip() == target for ln in lines):
        return CheckResult(passed=True, detail="line still present")
    return CheckResult(passed=False, detail="line was removed or changed")


def build_and_validate(repo: Path, d: Decision) -> Check | None:
    """Build a check and keep it only if it passes at the decision's origin commit."""
    check = build_check(d)
    if check is None:
        return None
    rev = d.commit or "HEAD"
    if not evaluate(check, git.show_file(repo, rev, d.path)).passed:
        return None
    return check
