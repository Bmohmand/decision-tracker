"""Install scan and PR check, wired from the pieces above."""

from __future__ import annotations

from collections import defaultdict
from pathlib import Path
from typing import Any

from decision_tracker import checks, git, reasons
from decision_tracker.detectors import detect_repo, detect_text
from decision_tracker.models import Decision, DecisionKind, Flag, Level, PRReport

# --- install scan -----------------------------------------------------------


def scan(repo: Path) -> list[Decision]:
    """Detect decisions in the working tree, find reasons, build validated checks."""
    out: list[Decision] = []
    for d in detect_repo(repo):
        text = (repo / d.path).read_text()
        reasons.find_reason(repo, d, text)
        d.check = checks.build_and_validate(repo, d)
        out.append(d)
    return out


# --- decision tree ----------------------------------------------------------


def in_scope(decisions: list[Decision], changed: list[str]) -> list[Decision]:
    """Decisions on the changed files plus the levels above them.

    Repo-level decisions (dependency pins) are always in scope. Module-level ones apply
    when the changed file is inside that module's directory.
    """
    changed_set = set(changed)
    picked: list[Decision] = []
    for d in decisions:
        if d.level is Level.REPO or d.path in changed_set:
            picked.append(d)
        elif d.level is Level.MODULE and any(
            c.startswith(d.path.rstrip("/") + "/") for c in changed
        ):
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


# --- PR check ---------------------------------------------------------------


def check_pr(repo: Path, known: list[Decision], base: str, head: str) -> PRReport:
    changed = git.changed_files(repo, base, head)
    scoped = in_scope(known, changed)

    broken: list[Flag] = []
    for d in scoped:
        if d.check is None:
            continue
        result = checks.evaluate(d.check, git.show_file(repo, head, d.check.path))
        if not result.passed:
            broken.append(Flag(decision=d, result=result))

    # new decisions introduced by this PR: detected at head in changed files, unknown before
    known_ids = {d.id for d in known}
    new: list[Decision] = []
    for path in changed:
        text = git.show_file(repo, head, path)
        if text is None:
            continue
        for d in detect_text(path, text):
            if d.id not in known_ids:
                new.append(d)

    return PRReport(
        base=base,
        head=head,
        changed_files=changed,
        in_scope=scoped,
        broken=broken,
        new_decisions=new,
    )


# --- comment writer ---------------------------------------------------------

_KIND_LABEL = {
    DecisionKind.VERSION_PIN: "version pin",
    DecisionKind.LINT_SUPPRESSION: "lint suppression",
    DecisionKind.SKIPPED_TEST: "skipped test",
    DecisionKind.TUNING_CONSTANT: "tuning constant",
    DecisionKind.MARKER_COMMENT: "marker comment",
}


def render_comment(report: PRReport) -> str:
    """The one PR comment. Deterministic template for the alpha; LLM wording is backlog."""
    lines = ["### decision-tracker", ""]
    if not report.broken and not report.new_decisions:
        lines.append(
            f"Checked {len(report.in_scope)} past decisions on the code this PR touches. "
            "Nothing broken, nothing new to approve."
        )
        return "\n".join(lines)

    if report.broken:
        lines.append(f"**{len(report.broken)} past decision(s) this PR may undo**")
        lines.append("")
        for f in report.broken:
            d = f.decision
            where = f"`{d.path}:{d.line}`" + (f" in `{d.symbol}`" if d.symbol else "")
            lines.append(f"- **{_KIND_LABEL[d.kind]}** at {where}: {f.result.detail}")
            lines.append(f"    - was: `{d.snippet}`")
            if d.reason:
                first = d.reason.splitlines()[0]
                lines.append(f"    - why it was made: {first} _({d.reason_source})_")
            else:
                lines.append("    - why it was made: unknown, please confirm it no longer applies")
            if d.origin:
                lines.append(f"    - decided by: {d.origin}")
        lines.append("")

    if report.new_decisions:
        by_kind: dict[str, list[Decision]] = defaultdict(list)
        for d in report.new_decisions:
            by_kind[_KIND_LABEL[d.kind]].append(d)
        lines.append(f"**{len(report.new_decisions)} new decision(s) to approve**")
        lines.append("")
        for kind, ds in by_kind.items():
            for d in ds:
                lines.append(f"- {kind} at `{d.path}:{d.line}`: `{d.snippet}`")
        lines.append("")
        lines.append("_Reply `/approve <id>` or approve in the web view._")
    return "\n".join(lines)
