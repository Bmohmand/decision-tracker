"""MCP server for coding agents (FastMCP). Install with `pip install -e ".[mcp]"`, then run
`python -m decision_tracker.mcp_server` and add it to Claude Code with `claude mcp add`.

Alpha: get_decisions and explain_decision work against the store. check_change and
propose_decision are stubs (see backlog).
"""

from __future__ import annotations

from typing import Any

from fastmcp import FastMCP

from decision_tracker.models import Level
from decision_tracker.store import Store

mcp = FastMCP("decision-tracker")
_store = Store()


@mcp.tool
def get_decisions(path: str) -> list[dict[str, Any]]:
    """Decisions that apply to a file: ones in that file plus repo-level ones. Call this
    before editing a file so you know which choices were deliberate."""
    out = []
    for d in _store.list_decisions():
        if d.path == path or d.level is Level.REPO:
            out.append(
                {
                    "id": d.id,
                    "kind": d.kind,
                    "line": d.line,
                    "snippet": d.snippet,
                    "reason": d.reason,
                    "approval": d.approval,
                }
            )
    return out


@mcp.tool
def explain_decision(id: str) -> dict[str, Any]:
    """Full record for one decision: reason, source, check, origin, approval."""
    d = _store.get(id)
    return d.model_dump(mode="json") if d else {"error": "no such decision"}


@mcp.tool
def check_change(diff: str) -> dict[str, Any]:
    """(stub) Which decisions would this diff break? Backlog: apply diff to a temp worktree
    and run pipeline.check_pr."""
    return {"status": "not implemented in alpha"}


@mcp.tool
def propose_decision(path: str, reason: str, assumption: str) -> dict[str, Any]:
    """(stub) Record a decision you are making. Backlog: write .decisions/<id>.yml on the
    branch; origin is taken from the commit author, not from this call."""
    return {"status": "not implemented in alpha"}


if __name__ == "__main__":
    mcp.run()
