"""MCP server for coding agents (FastMCP). Install with `pip install -e ".[mcp]"`, then add it
to Claude Code from the repo you want it to watch:

    claude mcp add decision-tracker -- python -m decision_tracker.mcp_server

It reads the same store as the `dt` CLI (`DATABASE_URL`, or `decisions.db` in the working
directory) and the git checkout in `DT_REPO` (default: the working directory). Run `dt scan`
there first.

Nothing here calls an LLM, and nothing here approves anything: `propose_assumption` saves a
pending row. It counts only once a human has approved it and it is true on main after the merge
(spec 01; that promotion runs on push to main, #36). Hard rule 2.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from fastmcp import FastMCP

from decision_tracker import assumption_checks as ac
from decision_tracker import cli, git, pipeline, rules
from decision_tracker.models import Decision
from decision_tracker.store import Store

mcp = FastMCP("decision-tracker")
_store: Store | None = None


def store() -> Store:
    global _store
    if _store is None:
        _store = Store()
    return _store


def set_store(s: Store | None) -> None:
    global _store
    _store = s


def _root() -> Path:
    return Path(os.environ.get("DT_REPO", "."))


def _known() -> list[Decision]:
    """Decisions for this checkout, under the same repo id the CLI stores them with."""
    return store().list_decisions(cli._repo_name(_root()))  # honours DT_REPO_ID


def _brief(d: Decision) -> dict[str, Any]:
    return {
        "id": d.id,
        "kind": d.kind.value,
        "path": d.path,
        "line": d.line,
        "snippet": d.snippet,
        "reason": d.reason,
        "reason_source": d.reason_source,
        "decided_by": d.origin,
    }


@mcp.tool
def get_decisions(path: str) -> list[dict[str, Any]]:
    """Decisions that apply to a file: ones in that file, module-level ones for its folder
    and repo-level ones. Call this before editing a file so you know which choices were
    deliberate."""
    out = []
    for d in _known():
        if pipeline.applies_to(d, path):
            out.append(
                {
                    **_brief(d),
                    "approval": d.approval.value,
                    "assumptions": [a.statement for a in store().list_assumptions(d.id)],
                }
            )
    return out


@mcp.tool
def explain_decision(id: str) -> dict[str, Any]:
    """Full record for one decision: reason, source, check, origin, approval, and the
    assumptions that have to stay true for it to be right."""
    d = store().get(id)
    if not d:
        return {"error": "no such decision"}
    return {
        **d.model_dump(mode="json"),
        "assumptions": [a.model_dump(mode="json") for a in store().list_assumptions(id)],
    }


@mcp.tool
def check_change(diff: str) -> dict[str, Any]:
    """Which past decisions would this change undo or make stale? Pass a unified diff against
    HEAD (the output of `git diff HEAD`). Nothing is written: the diff is applied to a scratch
    index, never to the working tree. Call this before committing.

    Returns the flags the PR check would raise. UNDO: the diff changes the line a decision
    lives on. STALE: the diff makes false something a decision relies on, so the decision
    itself may no longer be needed even though its line is untouched."""
    root = _root()
    known = _known()
    if not known:
        return {"error": "no decisions stored for this repo yet; run `dt scan` first"}
    try:
        tree, changed = git.diff_tree(root, diff if diff.endswith("\n") else diff + "\n")
    except git.GitError as e:
        return {"error": f"the diff does not apply to HEAD: {e}"}
    assumptions = [a for d in known for a in store().list_assumptions(d.id)]
    report = pipeline.check_tree(root, known, tree, changed, assumptions)
    return {
        "changed_files": changed,
        "undo": [{**_brief(f.decision), "what_changed": f.result.detail} for f in report.broken],
        "stale": [
            {
                **_brief(sf.decision),
                "assumption": sf.assumption.statement,
                "was": sf.before,
                "now": sf.after,
            }
            for sf in report.stale
        ],
        "ok": not report.broken and not report.stale,
        "summary": pipeline.render_comment(report, subject="this change"),
    }


@mcp.tool
def propose_assumption(
    decision_id: str, statement: str, check: str | None = None
) -> dict[str, Any]:
    """Record something that must stay true for a decision to be right, e.g. on the
    `urllib3<2` pin: "botocore is below 1.31", with check `dependency:botocore<1.31`.

    `check` is `dependency:<requirement>` (add `@<path>` for a subfolder manifest, e.g.
    `dependency:httpx<0.28@services/api/requirements.txt`), `decision:<id>` when this decision
    relies on another one staying in place (an id from `get_decisions`), or `<type>:{json
    params}` for the types pattern, config_value, symbol and semgrep. Leave it out for a
    prose-only assumption (kept, never flagged).

    Use semgrep for a fact about code structure (a call, a decorator, an argument, an import):
    `semgrep:{"language": "python", "globs": ["payments/**/*.py"], "expect": "absent",
    "patterns": [{"pattern": "requests.get(...)"}, {"pattern-not": "requests.get(...,
    timeout=$T, ...)"}]}`. Give exactly one of `pattern`, `patterns` (entries keyed `pattern`,
    `pattern-not`, `pattern-inside`, `pattern-not-inside`) or `pattern-either`; any other key
    is refused. Without Semgrep installed the check is unknown, and it is refused too.

    The proposal is saved as pending on the current branch, and pending never flags. It starts
    to count only after a human approves it and a push to main finds it true there (spec 01).
    A check that isn't true at the branch head is refused."""
    root = _root()
    if decision_id not in {d.id for d in _known()}:
        return {"error": f"no decision {decision_id} stored for this repo"}
    try:
        commit = git.resolve(root, "HEAD")
    except git.GitError as e:
        return {"error": f"not a git checkout with a commit: {e}"}
    kind = params = result = None
    if check:
        try:
            kind, params = cli.pinned_check(store(), cli._repo_name(root), decision_id, check)
        except ValueError as e:
            return {"error": f"bad check: {e}"}
        result = ac.evaluate(kind, params, git.GitTree(root, commit))
        if result.value is not ac.Truth.TRUE:
            return {
                "error": "not saved: an assumption must be true at the branch head",
                "value": result.value.value,
                "detail": result.detail,
                "warning": result.warning,
            }
    a = store().add_assumption(
        decision_id,
        statement,
        check_type=kind.value if kind else None,
        check_params=params,
        reads=ac.reads(kind, params) if kind and params is not None else None,
        provenance="agent",
        status="pending",
        # who proposed it is not something an agent gets to claim (hard rule 2); the author is
        # set from the commit or PR when the branch merges
        actor_login=None,
        commit=commit if result else None,
        value=result.value.value if result else None,
        detail=result.detail if result else None,
        branch=git.current_branch(root),
    )
    if a is None:  # deleted between the check above and the write
        return {"error": f"no decision {decision_id} stored for this repo"}
    return {
        "saved": a.model_dump(mode="json"),
        "note": "pending: it flags nothing until a human approves it and it is true on main",
    }


@mcp.tool
def team_rules() -> list[dict[str, Any]]:
    """The team's active rules (ADR / CLAUDE.md-style decisions) with why each exists. Read
    your change against every rule enforced by `review`, then call `review_rule`."""
    repo = cli._repo_name(_root())
    return [
        r.model_dump(mode="json", exclude={"reviews"})
        for r in rules.list_rules(store(), repo)
        if r.status == "active"
    ]


@mcp.tool
def review_rule(rule_id: str, pr: int, verdict: str, note: str) -> dict[str, Any]:
    """Record whether PR `pr` holds or breaks a team rule ("holds" / "breaks"), with a one-line
    note saying why. The reviewer is recorded as this MCP server's agent, not a name you give."""
    if verdict not in ("holds", "breaks"):
        return {"error": "verdict must be holds or breaks"}
    repo = cli._repo_name(_root())
    reviewer = os.environ.get("DT_AGENT_LOGIN", "coding-agent")
    try:
        review = rules.record_review(
            store(),
            repo,
            rule_id,
            pr=pr,
            verdict=verdict,  # type: ignore[arg-type]
            note=note,
            reviewer=reviewer,
        )
    except ValueError as e:
        return {"error": str(e)}
    return review.model_dump()


@mcp.tool
def propose_rule(
    title: str,
    why: str,
    enforced_by: str = "review",
    forbid: str | None = None,
    files: str = "*",
    supersedes: str | None = None,
) -> dict[str, Any]:
    """Propose a team rule you noticed while working: a decision that isn't one line of code
    (where data lives, how migrations ship, which service owns what). `why` is the reason, in
    the team's terms. Use enforced_by="check" with a `forbid` regex when an added line can
    decide it; otherwise "review" and an LLM reads each PR against it. Name the rule it replaces
    in `supersedes`. The rule stays pending, is never checked, and replaces nothing until a
    person approves it."""
    if enforced_by not in ("check", "review"):
        return {"error": "enforced_by must be check or review"}
    check = rules.RuleCheck(forbid=forbid, files=files) if forbid else None
    try:
        rule = rules.add_rule(
            store(),
            cli._repo_name(_root()),
            title=title,
            why=why,
            login=os.environ.get("DT_AGENT_LOGIN", "coding-agent"),
            enforced_by=enforced_by,  # type: ignore[arg-type]
            check=check,
            supersedes=supersedes,
            proposed=True,
        )
    except ValueError as e:
        return {"error": str(e)}
    return {"id": rule.id, "status": rule.status, "next": "a person approves it"}


@mcp.tool
def propose_decision(path: str, reason: str, assumption: str) -> dict[str, Any]:
    """(stub) Record a decision you are making. Not built yet: use `propose_assumption` to
    attach an assumption to a decision the scan already found."""
    return {"status": "not implemented"}


if __name__ == "__main__":
    mcp.run()
