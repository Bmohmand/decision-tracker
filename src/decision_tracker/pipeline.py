"""Install scan and PR check, wired from the pieces above."""

from __future__ import annotations

import posixpath
import re
from collections import defaultdict
from collections.abc import Collection, Mapping
from pathlib import Path
from typing import Any

from decision_tracker import assumption_checks as ac
from decision_tracker import checks, git, reasons
from decision_tracker.detectors import detect_repo, detect_text, norm_path
from decision_tracker.github import GitHub
from decision_tracker.models import (
    Assumption,
    Decision,
    DecisionKind,
    Flag,
    Level,
    PRReport,
    StaleFlag,
)

# --- install scan -----------------------------------------------------------


def plural(n: int, noun: str) -> str:
    """`1 past decision`, `2 past decisions`: for the counts in the comment and the CLI."""
    return f"{n} {noun}" if n == 1 else f"{n} {noun}s"


def scan(repo: Path, github: GitHub | None = None) -> list[Decision]:
    """Detect decisions in the working tree, find reasons, build validated checks. With
    `github`, reasons can also come from the PR behind a line (spec 04)."""
    out: list[Decision] = []
    for d in detect_repo(repo):
        text = (repo / d.path).read_text()
        reasons.find_reason(repo, d, text, github=github)
        d.check = checks.build_and_validate(repo, d)
        out.append(d)
    return out


# --- decision tree ----------------------------------------------------------


def query_path(path: str) -> str:
    """A file path as a caller (API, MCP agent) spelled it, in the form the scan stores:
    `./a/b.py` and `a\\b.py` (Windows) both become `a/b.py`. Scanned paths come from git and
    never need the backslash step, so this is for lookups only."""
    return norm_path(path.replace("\\", "/"))


def applies_to(d: Decision, path: str) -> bool:
    """Does `d` apply to the file at `path`? Its own file always; repo-level ones everywhere;
    module-level ones anywhere under their folder, `dirname(d.path)` (spec 03 section 5).
    The one rule behind `in_scope`, `GET /decisions?path=` and MCP `get_decisions`.
    `path` goes through `query_path` first, so `./x` or `a\\b` can't drop module-level pins."""
    path = query_path(path)
    if d.level is Level.REPO or d.path == path:
        return True
    return d.level is Level.MODULE and path.startswith(posixpath.dirname(d.path) + "/")


def in_scope(decisions: list[Decision], changed: list[str]) -> list[Decision]:
    """Decisions on the changed files plus the levels above them.

    Repo-level decisions (dependency pins) are always in scope. Module-level ones apply
    when the changed file is inside that module's directory.
    """
    picked: list[Decision] = []
    for d in decisions:
        if d.status in ("superseded", "retired"):
            continue  # answered: its line may be gone or replaced, so it can't be undone
        if any(applies_to(d, c) for c in changed):
            picked.append(d)
    return picked


def build_tree(decisions: list[Decision]) -> dict[str, Any]:
    """Nested dict mirroring the file tree, with decision counts at every node."""
    root: dict[str, Any] = {"name": "/", "path": "", "count": 0, "decisions": [], "children": {}}
    for d in decisions:
        node = root
        node["count"] += 1
        parts = d.path.split("/")
        for i, part in enumerate(parts):
            node = node["children"].setdefault(
                part,
                {
                    "name": part,
                    "path": "/".join(parts[: i + 1]),
                    "count": 0,
                    "decisions": [],
                    "children": {},
                },
            )
            node["count"] += 1
        node["decisions"].append(d.id)
    return root


# --- decision-to-decision edges (spec 03) ------------------------------------

ALSO_HOPS = 2
ALSO_LIMIT = 10


def edge_target(a: Assumption) -> str | None:
    """The id of the decision a `decision` assumption points at; None for every other kind."""
    if a.check_type != "decision" or not a.check_params:
        return None
    target = a.check_params.get("decision_id")
    return target if isinstance(target, str) else None


def dependents(
    decision_id: str,
    decisions: Mapping[str, Decision],
    assumptions: list[Assumption],
    statuses: Collection[str] = ("approved",),
    hops: int = ALSO_HOPS,
    limit: int = ALSO_LIMIT,
) -> list[tuple[Assumption, Decision]]:
    """Who relies on this decision: live decisions with a `decision` assumption pointing at
    it, then at those, nearest first. Read-only context, never a flag. Each decision is
    listed once and the start never is, so a cycle ends."""
    seen = {decision_id}
    frontier = [decision_id]
    out: list[tuple[Assumption, Decision]] = []
    for _ in range(hops):
        reached: list[str] = []
        for a in assumptions:
            d = decisions.get(a.decision_id)
            if d is None or d.id in seen or d.status in ("superseded", "retired"):
                continue
            if a.status not in statuses or edge_target(a) not in frontier:
                continue
            if len(out) == limit:
                return out
            seen.add(d.id)
            reached.append(d.id)
            out.append((a, d))
        frontier = reached
    return out


# --- PR check ---------------------------------------------------------------


def stale_assumptions(
    repo: Path,
    known: list[Decision],
    assumptions: list[Assumption],
    changed: list[str],
    base: str,
    merge: str,
) -> list[StaleFlag]:
    """Staleness funnel (spec 01): approved assumptions whose `reads` meet the diff, evaluated
    at base and at the merge commit. Only true -> false flags; false at base is already stale,
    unknown on either side is nothing. Pending assumptions never flag."""
    return funnel(repo, known, assumptions, changed, base, merge)[0]


def funnel(
    repo: Path,
    known: list[Decision],
    assumptions: list[Assumption],
    changed: list[str],
    base: str,
    merge: str,
) -> tuple[list[StaleFlag], list[int]]:
    """The staleness funnel, plus the ids of the assumptions it could not judge (unknown at
    base or at the merge commit): a flag one of those raised earlier must stay as it is. Each
    tree is evaluated in one batch, so all the semgrep checks share one run per tree."""
    by_id = {d.id: d for d in known}
    picked: dict[int, tuple[Decision, Assumption, ac.CheckKind, dict[str, Any]]] = {}
    for a in assumptions:
        d = by_id.get(a.decision_id)
        if d is None or a.status != "approved" or not a.check_type or a.check_params is None:
            continue
        kind = ac.CheckKind(a.check_type)
        if ac.touches(a.reads or ac.reads(kind, a.check_params), changed):
            picked[a.id] = (d, a, kind, a.check_params)
    before = ac.evaluate_many(
        {i: (kind, params) for i, (_, _, kind, params) in picked.items()},
        git.GitTree(repo, base),
    )
    held = [i for i in picked if before[i].value is ac.Truth.TRUE]
    after = ac.evaluate_many(
        {i: (picked[i][2], picked[i][3]) for i in held}, git.GitTree(repo, merge)
    )
    stale = [
        StaleFlag(
            decision=picked[i][0],
            assumption=picked[i][1],
            before=before[i].detail,
            after=after[i].detail,
            depends_on=by_id.get(edge_target(picked[i][1]) or ""),
            dependents=[o for _, o in dependents(picked[i][0].id, by_id, assumptions)],
        )
        for i in held
        if after[i].value is ac.Truth.FALSE
    ]
    results = [*before.items(), *after.items()]
    return stale, sorted({i for i, r in results if r.value is ac.Truth.UNKNOWN})


def check_pr(
    repo: Path,
    known: list[Decision],
    base: str,
    head: str,
    assumptions: list[Assumption] | None = None,
) -> PRReport:
    changed = git.changed_files(repo, base, head)
    # assumptions are judged at the merge commit, so the result includes what's already on base
    merge, _ = git.merge_tree(repo, base, head)
    return _report(repo, known, base, head, merge, changed, assumptions or [])


def check_tree(
    repo: Path,
    known: list[Decision],
    tree: str,
    changed: list[str],
    assumptions: list[Assumption] | None = None,
    base: str = "HEAD",
) -> PRReport:
    """The PR check for a change that isn't a commit yet: staged files, the working tree or a
    diff (see `git.staged_tree` and friends). `tree` sits directly on `base`, so it is its own
    merge result."""
    return _report(repo, known, base, tree, tree, changed, assumptions or [])


def _report(
    repo: Path,
    known: list[Decision],
    base: str,
    head: str,
    merge: str,
    changed: list[str],
    assumptions: list[Assumption],
) -> PRReport:
    scoped = in_scope(known, changed)

    broken: list[Flag] = []
    for d in scoped:
        if d.check is None:
            continue
        result = checks.evaluate(d.check, git.show_file(repo, head, d.check.path))
        if not result.passed:
            broken.append(Flag(decision=d, result=result))

    # new decisions introduced by this change: detected at head in changed files, unknown before
    known_ids = {d.id for d in known}
    new: list[Decision] = []
    for path in changed:
        text = git.show_file(repo, head, path)
        if text is None:
            continue
        for d in detect_text(path, text):
            if d.id not in known_ids:
                new.append(d)

    stale, unknown = funnel(repo, known, assumptions, changed, base, merge)
    scoped_ids = {d.id for d in scoped}
    to_approve = [
        a
        for a in assumptions or []
        if a.status == "pending" and not a.approved_by and a.decision_id in scoped_ids
    ]

    return PRReport(
        base=base,
        head=head,
        merge=merge,
        changed_files=changed,
        in_scope=scoped,
        broken=broken,
        stale=stale,
        new_decisions=new,
        to_approve=to_approve,
        unknown=unknown,
    )


# --- comment writer ---------------------------------------------------------

_KIND_LABEL = {
    DecisionKind.VERSION_PIN: "version pin",
    DecisionKind.LINT_SUPPRESSION: "lint suppression",
    DecisionKind.SKIPPED_TEST: "skipped test",
    DecisionKind.TUNING_CONSTANT: "tuning constant",
    DecisionKind.MARKER_COMMENT: "marker comment",
}


def code_span(s: str) -> str:
    """An inline code span that survives backticks in repo text (a fence one longer). Line
    breaks become spaces, so repo text can never start a line of the comment."""
    s = re.sub(r"\s*[\r\n]+\s*", " ", s)
    fence = "`" * (max((len(r) for r in re.findall(r"`+", s)), default=0) + 1)
    pad = " " if s.startswith("`") or s.endswith("`") else ""
    return f"{fence}{pad}{s}{pad}{fence}"


def safe_text(s: str | None) -> str:
    """Repo-controlled prose (reasons, authors, statements) going into a public comment: no
    live @mentions, and no HTML tags (`<2` stays, `<img` doesn't)."""
    s = s or ""
    return re.sub(r"<(?=[A-Za-z/!?])", "&lt;", s).replace("@", "@\u200b")


def decision_ref(d: Decision) -> str:
    """A decision named in a sentence: its snippet and where it lives, both as code."""
    return f"{code_span(d.snippet)} ({code_span(f'{d.path}:{d.line}')})"


def also_relies(ds: list[Decision], indent: str, title: str = "also relies on this") -> list[str]:
    """The "also relies on this" list under a flagged decision (spec 03 section 2)."""
    if not ds:
        return []
    head = f"{indent}- {title} (listed for context, not flagged):"
    return [head, *(f"{indent}    - {decision_ref(d)}" for d in ds)]


def _why(d: Decision) -> str:
    if d.reason:
        reason = safe_text(d.reason.splitlines()[0])
        return f"    - why it was made: {reason} _({safe_text(d.reason_source)})_"
    return "    - why it was made: unknown, please confirm it no longer applies"


def render_comment(report: PRReport, subject: str = "this PR") -> str:
    """The one PR comment. Deterministic template for the alpha; LLM wording is backlog.
    `subject` is what is being checked: "this PR", or "this commit" for the pre-commit hook."""
    lines = ["### decision-tracker", ""]
    if (
        not report.broken
        and not report.stale
        and not report.new_decisions
        and not report.to_approve
    ):
        lines.append(
            f"Checked {plural(len(report.in_scope), 'past decision')} on the code {subject} "
            "touches. Nothing undone, nothing stale, nothing new to approve."
        )
        return "\n".join(lines)

    if report.broken:
        lines.append(f"**{plural(len(report.broken), 'past decision')} {subject} may undo (UNDO)**")
        lines.append("")
        for f in report.broken:
            d = f.decision
            where = code_span(f"{d.path}:{d.line}") + (
                f" in {code_span(d.symbol)}" if d.symbol else ""
            )
            lines.append(f"- **{_KIND_LABEL[d.kind]}** at {where}: {f.result.detail}")
            lines.append(f"    - was: {code_span(d.snippet)}")
            lines.append(_why(d))
            if d.origin:
                lines.append(f"    - decided by: {safe_text(d.origin)}")
        lines.append("")

    if report.stale:
        lines.append(f"**{plural(len(report.stale), 'past decision')} {subject} makes stale**")
        lines.append("")
        for sf in report.stale:
            d, a = sf.decision, sf.assumption
            where = code_span(f"{d.path}:{d.line}") + (
                f" in {code_span(d.symbol)}" if d.symbol else ""
            )
            lines.append(f"- **STALE {_KIND_LABEL[d.kind]}** at {where}: {code_span(d.snippet)}")
            lines.append(f"    - assumed: {safe_text(a.statement)}")
            if sf.depends_on:
                target = decision_ref(sf.depends_on)
                lines.append(f"    - depends on {target}, which {subject} changes")
            else:
                lines.append(f"    - was: {safe_text(sf.before)}")
                lines.append(f"    - now: {safe_text(sf.after)}")
            lines.append(_why(d))
            if d.origin:
                lines.append(f"    - decided by: {safe_text(d.origin)}")
            lines.append("    - the decision may no longer be needed: keep, supersede or retire it")
            lines.extend(also_relies(sf.dependents, "    "))
        lines.append("")

    if report.new_decisions:
        by_kind: dict[str, list[Decision]] = defaultdict(list)
        for d in report.new_decisions:
            by_kind[_KIND_LABEL[d.kind]].append(d)
        lines.append(f"**{plural(len(report.new_decisions), 'new decision')} to approve**")
        lines.append("")
        for kind, ds in by_kind.items():
            for d in ds:
                lines.append(
                    f"- {kind} at {code_span(f'{d.path}:{d.line}')}: {code_span(d.snippet)}"
                )
        lines.append("")
        lines.append("_Reply `/approve <id>` or approve in the web view._")
        lines.append("")

    if report.to_approve:
        by_id = {d.id: d for d in report.in_scope}
        lines.append(f"**{plural(len(report.to_approve), 'proposed assumption')} to approve**")
        lines.append("")
        for a in report.to_approve:
            d = by_id.get(a.decision_id)
            on = f" on {code_span(d.snippet)}" if d else ""
            who = {"llm": "the LLM compiler", "agent": "an agent"}.get(a.provenance, a.provenance)
            lines.append(f"- assumption {a.id}{on}: {safe_text(a.statement)} _(proposed by {who})_")
        lines.append("")
        lines.append("_Reply `/approve-assumption <n>`. It counts once it is also true on main._")
    return "\n".join(lines).rstrip() + "\n"
