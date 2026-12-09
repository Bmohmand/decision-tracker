"""Push to main (spec 02, section 1; #36): record what the push added, retire or supersede
decisions whose anchor it removed, promote approved pending assumptions that hold on main,
mark decisions stale when an approved assumption flips true -> false, close the merged PRs'
flags. Plain code, no LLM. The GitHub issue for each new stale decision is opened by the Action
from what this returns (`issue_body`).
"""

from __future__ import annotations

import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from decision_tracker import assumption_checks as ac
from decision_tracker import checks, git, reasons
from decision_tracker.detectors import detect_text
from decision_tracker.models import Assumption, Decision, DecisionKind
from decision_tracker.store import Store

ISSUE_MARKER = "<!-- decision-tracker:stale {id} -->"


@dataclass
class StaleItem:
    decision: Decision
    assumption: Assumption
    before: str
    after: str


@dataclass
class SyncResult:
    to: str
    start: str | None  # the commit compared against (None: last saved evaluations)
    recorded: list[str] = field(default_factory=list)
    superseded: list[tuple[str, str]] = field(default_factory=list)  # (old, new)
    retired: list[str] = field(default_factory=list)
    promoted: list[int] = field(default_factory=list)
    stale: list[StaleItem] = field(default_factory=list)
    closed_flags: int = 0

    def summary(self) -> dict[str, Any]:
        return {
            "from": self.start,
            "to": self.to,
            "recorded": self.recorded,
            "superseded": [list(p) for p in self.superseded],
            "retired": self.retired,
            "promoted": self.promoted,
            "stale": [s.decision.id for s in self.stale],
            "closed_flags": self.closed_flags,
        }


def _is_ancestor(repo: Path, a: str, b: str) -> bool:
    proc = subprocess.run(
        ["git", "-C", str(repo), "merge-base", "--is-ancestor", a, b], capture_output=True
    )
    return proc.returncode == 0


def _same_thing(old: Decision, new: Decision) -> bool:
    """Is `new` the same decision changed (urllib3<2 -> urllib3==2.2.3), not a different one?"""
    if old.path != new.path or old.kind is not new.kind:
        return False
    if old.kind is DecisionKind.VERSION_PIN and old.check and new.check:
        return old.check.params.get("package") == new.check.params.get("package")
    if old.kind is DecisionKind.TUNING_CONSTANT and old.check and new.check:
        return old.check.params.get("name") == new.check.params.get("name")
    return old.symbol == new.symbol and old.symbol is not None


def sync(
    store: Store,
    repo: Path,
    repo_id: str,
    to: str,
    start: str | None = None,
    merged: dict[int, str] | None = None,
    sender: str | None = None,
) -> SyncResult:
    """Steps 0-5 and 7 of spec 02 section 1. `start`: github.event.before, used only if no sync
    ran before; `merged`: {PR number: head branch} for the PRs this push merged; `sender`: the
    login that pushed (from the event, hard rule 2)."""
    merged = merged or {}
    to = git.resolve(repo, to)
    # step 0: from the last synced commit, so a skipped or failed run is caught up
    frm = store.last_synced(repo_id) or start
    if frm and (set(frm) == {"0"} or not _is_ancestor(repo, frm, to)):
        frm = None  # force push or no usable start: compare with last saved evaluations
    result = SyncResult(to=to, start=frm)
    changed = git.changed_files(repo, frm, to) if frm else git.ls_files(repo, to)

    # step 2: decisions the push added, and those whose anchor it removed or changed
    known = {d.id: d for d in store.list_decisions(repo_id)}
    new: list[Decision] = []
    for path in changed:
        text = git.show_file(repo, to, path)
        if text is None:
            continue
        for d in detect_text(path, text):
            if d.id in known:
                continue
            reasons.find_reason(repo, d, text, rev=to)
            d.check = checks.build_and_validate(repo, d)
            new.append(d)
    if new:
        store.append_event(
            repo_id, "main.recorded", {"to": to, "decision_ids": [d.id for d in new]}
        )
        store.upsert_decisions(repo_id, new)
        result.recorded = [d.id for d in new]
    changed_set = set(changed)
    for d in known.values():
        if d.path not in changed_set or d.status in ("superseded", "retired") or d.check is None:
            continue
        if checks.evaluate(d.check, git.show_file(repo, to, d.path)).passed:
            continue
        if sender is None:
            continue  # no login to answer with: leave it for a human
        replacement = next((n for n in new if _same_thing(d, n)), None)
        if replacement:
            store.resolve(d.id, "supersede", sender, superseded_by=replacement.id)
            result.superseded.append((d.id, replacement.id))
        else:
            store.resolve(d.id, "retire", sender)
            result.retired.append(d.id)

    # step 3: promote human-approved pending assumptions that hold on main and belong here
    heads = set(merged.values())
    tree_to = git.GitTree(repo, to)
    for a in store.list_assumptions():
        if a.decision_id not in known and a.decision_id not in result.recorded:
            continue
        if a.status != "pending" or not a.approved_by or (a.branch and a.branch not in heads):
            continue
        if a.check_type and a.check_params is not None:
            r = ac.evaluate(ac.CheckKind(a.check_type), a.check_params, tree_to)
            store.save_evaluation(a.id, to, r.value.value, r.detail)
            if r.value is not ac.Truth.TRUE:
                continue
        store.promote_assumption(a.id, to)
        result.promoted.append(a.id)

    # step 4: the funnel on main
    decisions = {d.id: d for d in store.list_decisions(repo_id)}
    tree_from = git.GitTree(repo, frm) if frm else None
    for a in store.list_assumptions():
        d = decisions.get(a.decision_id)
        if d is None or a.status != "approved" or not a.check_type or a.check_params is None:
            continue
        kind = ac.CheckKind(a.check_type)
        if frm and not ac.touches(a.reads or ac.reads(kind, a.check_params), changed):
            continue
        if tree_from is not None:
            b = ac.evaluate(kind, a.check_params, tree_from)
            before_value, before_detail = b.value.value, b.detail
        else:
            before_value, before_detail = a.value, a.detail or "last saved evaluation"
        after = ac.evaluate(kind, a.check_params, tree_to)
        store.save_evaluation(a.id, to, after.value.value, after.detail)
        if before_value == "true" and after.value is ac.Truth.FALSE:
            if store.mark_stale(d.id, a.id, to, before_detail, after.detail):
                result.stale.append(StaleItem(d, a, before_detail, after.detail))

    # step 5: the merged PRs' flags are answered by the merge
    for pr in merged:
        result.closed_flags += store.close_pr_flags(repo_id, pr, to)

    # step 7
    store.record_sync(repo_id, result.summary())
    return result


def issue_title(item: StaleItem) -> str:
    return f"Stale decision: {item.decision.snippet[:80]} ({item.decision.path})"


def issue_body(item: StaleItem, repo_id: str) -> str:
    from decision_tracker.pipeline import _code, _text

    d, a = item.decision, item.assumption
    why = _text(d.reason.splitlines()[0]) if d.reason else "unknown (no reason was recorded)"
    source = f" _({_text(d.reason_source)})_" if d.reason else ""
    return "\n".join(
        [
            ISSUE_MARKER.format(id=d.id),
            f"**{_code(d.snippet)}** at {_code(f'{d.path}:{d.line}')} may no longer be needed.",
            "",
            f"- **Why it was made:** {why}{source}",
            f"- **Decided by:** {_text(d.origin) or 'unknown'}",
            f"- **It relied on:** {_text(a.statement)}",
            f"    - before: {_text(item.before)}",
            f"    - now: {_text(item.after)}",
            "",
            "**Answer it** in a comment here (owners and collaborators):",
            f"- `/still-valid {d.id}`: it's still needed (the broken assumption is retired)",
            f"- `/supersede {d.id} <other id>`: something else replaces it",
            f"- `/retire {d.id}`: remove it (and the line it lives on, in a PR)",
            "",
            "An answer given in the dashboard closes this issue on the next push to main.",
            f"<sub>decision `{d.id}` · {repo_id}</sub>",
        ]
    )
