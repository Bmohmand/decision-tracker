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
from decision_tracker import checks, git, pipeline, reasons
from decision_tracker.detectors import detect_text
from decision_tracker.github import GitHub
from decision_tracker.models import Assumption, Decision, DecisionKind
from decision_tracker.store import Store

ISSUE_MARKER = "<!-- decision-tracker:stale {id} -->"


@dataclass
class StaleItem:
    decision: Decision
    assumption: Assumption
    before: str
    after: str
    # spec 03, a `decision` assumption: the decision it points at, what superseded that one on
    # main (if anything did), and the decisions that rely on the stale one (context only)
    depends_on: Decision | None = None
    replaced_by: Decision | None = None
    dependents: list[Decision] = field(default_factory=list)


@dataclass
class SyncResult:
    to: str
    start: str | None  # the commit compared against (None: last saved evaluations)
    recorded: list[str] = field(default_factory=list)
    superseded: list[tuple[str, str]] = field(default_factory=list)  # (old, new)
    retired: list[str] = field(default_factory=list)
    reactivated: list[str] = field(default_factory=list)
    moved: list[tuple[str, str]] = field(default_factory=list)  # (old, new): file renamed
    promoted: list[int] = field(default_factory=list)
    stale: list[StaleItem] = field(default_factory=list)
    relined: list[str] = field(default_factory=list)  # ids whose line number moved
    closed_flags: int = 0

    def summary(self) -> dict[str, Any]:
        return {
            "from": self.start,
            "to": self.to,
            "recorded": self.recorded,
            "superseded": [list(p) for p in self.superseded],
            "retired": self.retired,
            "reactivated": self.reactivated,
            "moved": [list(p) for p in self.moved],
            "promoted": self.promoted,
            "stale": [s.decision.id for s in self.stale],
            "relined": self.relined,
            "closed_flags": self.closed_flags,
        }


def _is_ancestor(repo: Path, a: str, b: str) -> bool:
    proc = subprocess.run(
        ["git", "-C", str(repo), "merge-base", "--is-ancestor", a, b], capture_output=True
    )
    return proc.returncode == 0


def _same_thing(old: Decision, new: Decision, renamed: dict[str, str] | None = None) -> bool:
    """Is `new` the same decision changed (urllib3<2 -> urllib3==2.2.3), not a different one?
    Pins match on package, tuning constants on name, the rest on enclosing symbol; a file- or
    module-level marker has none, so a changed one is retired rather than superseded."""
    # a file renamed in the same push counts as the same file
    same_file = old.path == new.path or (renamed or {}).get(old.path) == new.path
    if not same_file or old.kind is not new.kind:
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
    github: GitHub | None = None,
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
    # a rename shows up under its new path only: add the old one, or the decisions on it would
    # stay live with no anchor next to pending copies on the new path (#70)
    renamed = git.renames(repo, frm, to) if frm else {}
    changed += [old for old in renamed if old not in changed]

    # step 2: decisions the push added, and those whose anchor it removed or changed
    known = {d.id: d for d in store.list_decisions(repo_id)}
    new: list[Decision] = []
    seen: set[str] = set()  # ids detected at `to` on the changed paths
    lines: dict[str, int] = {}  # known decisions whose line moved (#74)
    rename_targets = set(renamed.values())
    revived: list[Decision] = []  # closed decisions back on a rename target: moved, see below
    rejected = store.rejected_ids(repo_id)  # "not a decision": still in the code, stays closed
    for path in changed:
        text = git.show_file(repo, to, path)
        if text is None:
            continue
        for d in detect_text(path, text):
            first = d.id not in seen  # two identical lines share an id: keep the first one's
            seen.add(d.id)
            old = known.get(d.id)
            if old is not None:
                if first and old.line != d.line:
                    lines[d.id] = d.line
                # a revert brings back a line whose decision was superseded or retired
                if old.status in ("superseded", "retired") and d.id not in rejected:
                    if path in rename_targets:
                        # renamed back (a -> b, then b -> a): the live decision on the other
                        # path moves onto this id below, rather than this one coming back bare
                        revived.append(old)
                    elif store.reactivate(d.id, to):
                        result.reactivated.append(d.id)
                continue
            reasons.find_reason(repo, d, text, rev=to, github=github)
            d.check = checks.build_and_validate(repo, d)
            new.append(d)
    if new:
        store.append_event(
            repo_id, "main.recorded", {"to": to, "decision_ids": [d.id for d in new]}
        )
        store.upsert_decisions(repo_id, new)
        result.recorded = [d.id for d in new]
    result.relined = store.update_lines(repo_id, to, lines)
    changed_set = set(changed)
    context = {"commit": to, "merged_prs": sorted(merged)}
    moved_onto: set[str] = set()
    for d in known.values():
        closed = d.status in ("superseded", "retired")
        # a "not a decision" follows its line through a rename too, or it would come back pending
        if d.path not in changed_set or (closed and d.id not in rejected):
            continue
        # the same line in a renamed file is the same decision: it keeps its status, approval
        # and assumptions under the new path. Bookkeeping, not an answer, so no login is needed
        same = next(
            (
                n
                for n in [*new, *revived]
                if n.path == renamed.get(d.path)
                and n.kind is d.kind
                and n.snippet.strip() == d.snippet.strip()
            ),
            None,
        )
        carried = None
        if same and same.check is None and d.check is not None:
            # the old anchor check, moved with its line (#105). Kept only if it holds on the
            # renamed file at this commit: the rename may have changed other lines it reads
            moved = d.check.model_copy(update={"path": same.path})
            if checks.evaluate(moved, git.show_file(repo, to, same.path)).passed:
                carried = moved
        if same and store.move_decision(d.id, same.id, to, carried):
            result.moved.append((d.id, same.id))
            moved_onto.add(same.id)
            continue
        if closed:  # closed, rejected, not renamed: nothing to retire or supersede
            continue
        # changed: its anchor check fails, or its line isn't there as it was (only the comment
        # on it changed, say), which would otherwise leave two decisions for one line
        gone = d.id not in seen
        if not gone and (
            d.check is None or checks.evaluate(d.check, git.show_file(repo, to, d.path)).passed
        ):
            continue
        if sender is None:
            continue  # no login to answer with: leave it for a human
        replacement = next((n for n in new if _same_thing(d, n, renamed)), None)
        if replacement:
            store.resolve(d.id, "supersede", sender, superseded_by=replacement.id, context=context)
            result.superseded.append((d.id, replacement.id))
        elif gone:
            store.resolve(d.id, "retire", sender, context=context)
            result.retired.append(d.id)

    for old in revived:
        if old.id not in moved_onto and store.reactivate(old.id, to):
            result.reactivated.append(old.id)

    def touched(a: Assumption) -> bool:
        """Has a check, and the push changed a file it reads (always, without a start)."""
        if not a.check_type or a.check_params is None:
            return False
        reads = a.reads or ac.reads(ac.CheckKind(a.check_type), a.check_params)
        return not frm or ac.touches(reads, changed)

    def batch(rows: list[Assumption]) -> dict[int, tuple[ac.CheckKind, dict[str, Any]]]:
        return {
            a.id: (ac.CheckKind(a.check_type), a.check_params)
            for a in rows
            if a.check_type and a.check_params is not None
        }

    # step 3: promote human-approved pending assumptions that hold on main and belong here
    heads = set(merged.values())
    tree_to = git.GitTree(repo, to)
    # this repo's assumptions only: the database may hold other repos, and their checks must
    # neither run on this repo's files nor share a Semgrep run with ours
    here = {d.id for d in store.list_decisions(repo_id)}
    rows = [a for a in store.list_assumptions() if a.decision_id in here]
    promotable = [
        a
        for a in rows
        if (a.decision_id in known or a.decision_id in result.recorded)
        and a.status == "pending"
        and a.approved_by
        and not (a.branch and a.branch not in heads)
    ]
    # one batch at `to` for this step and the next (what step 4 evaluates is approved now or
    # promoted here), so their semgrep checks share one Semgrep run: step 4 gets them from the
    # tree's result cache
    funnelled = [a for a in rows if a.status == "approved" and touched(a)]
    at_to = ac.evaluate_many(batch([*promotable, *funnelled]), tree_to)
    for a in promotable:
        if a.id in at_to:
            r = at_to[a.id]
            store.save_evaluation(a.id, to, r.value.value, r.detail)
            if r.value is not ac.Truth.TRUE:
                continue
        store.promote_assumption(a.id, to)
        result.promoted.append(a.id)

    # step 4: the funnel on main
    decisions = {d.id: d for d in store.list_decisions(repo_id)}
    live = [
        a
        for a in store.list_assumptions()
        if a.decision_id in decisions and a.status == "approved" and touched(a)
    ]
    at_from = ac.evaluate_many(batch(live), git.GitTree(repo, frm)) if frm else None
    at_to = ac.evaluate_many(batch(live), tree_to)
    for a in live:
        d = decisions[a.decision_id]
        if at_from is not None:
            before_value, before_detail = at_from[a.id].value.value, at_from[a.id].detail
        else:
            before_value, before_detail = a.value, a.detail or "last saved evaluation"
        after = at_to[a.id]
        store.save_evaluation(a.id, to, after.value.value, after.detail)
        if before_value == "true" and after.value is ac.Truth.FALSE:
            if store.mark_stale(d.id, a.id, to, before_detail, after.detail):
                result.stale.append(StaleItem(d, a, before_detail, after.detail))

    _add_edges(store, repo_id, result.stale)

    # step 5: the merged PRs' flags are answered by the merge
    for pr in merged:
        result.closed_flags += store.close_pr_flags(repo_id, pr, to)

    # step 7
    store.record_sync(repo_id, result.summary())
    return result


def stale_items(store: Store, repo_id: str) -> list[StaleItem]:
    """Every decision that is stale now, with what made it stale (its last `decision.stale`
    event). The Action opens an issue for each one that has none yet, so an issue step that
    failed is retried by the next sync instead of being lost."""
    assumptions = {a.id: a for a in store.list_assumptions()}
    last: dict[str, dict[str, Any]] = {}
    for e in store.events(repo_id):
        if e.type == "decision.stale":
            last[e.payload["id"]] = e.payload
        elif e.type == "decision.moved" and e.payload["id"] in last:
            # a stale decision whose file was renamed stays stale under its new id
            last[e.payload["superseded_by"]] = last[e.payload["id"]]
    out = []
    for d in store.list_decisions(repo_id):
        p = last.get(d.id)
        a = assumptions.get(p["assumption_id"]) if p else None
        if d.status == "stale" and p and a:
            out.append(StaleItem(d, a, p.get("before", ""), p.get("after", "")))
    return _add_edges(store, repo_id, out)


def _add_edges(store: Store, repo_id: str, items: list[StaleItem]) -> list[StaleItem]:
    """Fill in what the issue says about `decision` edges (spec 03 sections 2 and 3), from
    the store as it is now."""
    if not items:
        return items
    decisions = {d.id: d for d in store.list_decisions(repo_id)}
    assumptions = store.list_assumptions()
    replaced: dict[str, str] = {}
    for e in store.events(repo_id):
        if e.type == "decision.resolved" and e.payload.get("action") == "supersede":
            replaced[e.payload["id"]] = e.payload["superseded_by"]
    for item in items:
        target = pipeline.edge_target(item.assumption) or ""
        item.depends_on = decisions.get(target)
        if item.depends_on and item.depends_on.status == "superseded":
            item.replaced_by = decisions.get(replaced.get(target, ""))
        found = pipeline.dependents(item.decision.id, decisions, assumptions)
        item.dependents = [d for _, d in found]
    return items


def _edge_lines(item: StaleItem) -> list[str]:
    """What happened to the decision this one depends on, instead of the raw anchor detail."""
    b = item.depends_on
    if b is None:
        return [
            f"    - before: {pipeline.safe_text(item.before)}",
            f"    - now: {pipeline.safe_text(item.after)}",
        ]
    if item.replaced_by:
        what = f"which was superseded by {pipeline.decision_ref(item.replaced_by)}"
    elif b.status == "retired":
        what = "which was retired on main"
    else:
        what = "which changed on main"
    return [f"    - depends on {pipeline.decision_ref(b)}, {what}"]


def issue_title(item: StaleItem) -> str:
    return f"Stale decision: {item.decision.snippet[:80]} ({item.decision.path})"


def issue_body(item: StaleItem, repo_id: str) -> str:
    code_span, safe_text = pipeline.code_span, pipeline.safe_text
    d, a = item.decision, item.assumption
    why = safe_text(d.reason.splitlines()[0]) if d.reason else "unknown (no reason was recorded)"
    source = f" _({safe_text(d.reason_source)})_" if d.reason else ""
    where = code_span(f"{d.path}:{d.line}")
    return "\n".join(
        [
            ISSUE_MARKER.format(id=d.id),
            f"**{code_span(d.snippet)}** at {where} may no longer be needed.",
            "",
            f"- **Why it was made:** {why}{source}",
            f"- **Decided by:** {safe_text(d.origin) or 'unknown'}",
            f"- **It relied on:** {safe_text(a.statement)}",
            *_edge_lines(item),
            *pipeline.also_relies(item.dependents, "", "**Also relies on this**"),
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
