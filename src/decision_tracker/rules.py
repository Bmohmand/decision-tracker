"""Team rules (demo branch, not on main): decisions that are not one line of code.

A rule is written by a person (an ADR, a CLAUDE.md line): a title, the why, who decided it.
It lives only in the event log (`rule.added`, `rule.superseded`, `rule.reviewed`); the
projection below folds those events, so there is no new table.

Each rule is enforced one of two ways:
- `check`: plain code. A regex that added lines must not match, in files outside `allowed`.
- `agent`: a coding agent reads the PR against the rule and its why (via MCP) and records a
  verdict. Our code never calls an LLM here; the reviewer is the agent already working on the
  PR, and the verdict is recorded with the login that the API/MCP caller is, not text it wrote.

A rule is superseded by writing a new rule that names it.
"""

from __future__ import annotations

import fnmatch
import re
from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from decision_tracker.store import Store

Enforcement = Literal["check", "agent"]
Verdict = Literal["holds", "breaks"]


class RuleCheck(BaseModel):
    forbid: str = Field(description="regex that no added line may match")
    files: str = Field(default="*", description="glob of files the rule covers")
    allowed: list[str] = Field(default_factory=list, description="globs exempt from the rule")


class Review(BaseModel):
    pr: int
    verdict: Verdict
    note: str
    reviewer: str
    by: Enforcement
    at: str


class Rule(BaseModel):
    id: str
    title: str
    why: str
    decided_by: str
    decided_at: str
    enforced_by: Enforcement
    check: RuleCheck | None = None
    status: Literal["active", "superseded"] = "active"
    supersedes: str | None = None
    superseded_by: str | None = None
    reviews: list[Review] = Field(default_factory=list)


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def list_rules(store: Store, repo: str) -> list[Rule]:
    rules: dict[str, Rule] = {}
    for event in store.events(repo):
        p = event.payload
        if event.type == "rule.added":
            rule = Rule.model_validate(p)
            rules[rule.id] = rule
            old = rules.get(rule.supersedes or "")
            if old:
                old.status = "superseded"
                old.superseded_by = rule.id
        elif event.type == "rule.reviewed" and p["rule_id"] in rules:
            reviews = rules[p["rule_id"]].reviews
            reviews[:] = [r for r in reviews if r.pr != p["pr"]]  # latest verdict per PR wins
            reviews.append(Review.model_validate(p))
    return list(rules.values())


def add_rule(
    store: Store,
    repo: str,
    *,
    title: str,
    why: str,
    login: str,
    enforced_by: Enforcement,
    check: RuleCheck | None = None,
    supersedes: str | None = None,
) -> Rule:
    existing = list_rules(store, repo)
    if enforced_by == "check" and check is None:
        raise ValueError("a check rule needs a check")
    if supersedes and not any(r.id == supersedes and r.status == "active" for r in existing):
        raise ValueError(f"no active rule {supersedes} to supersede")
    rule = Rule(
        id=f"R-{len(existing) + 1}",
        title=title,
        why=why,
        decided_by=login,
        decided_at=_now(),
        enforced_by=enforced_by,
        check=check,
        supersedes=supersedes,
    )
    store.append_event(repo, "rule.added", rule.model_dump(mode="json", exclude={"reviews"}))
    return rule


def record_review(
    store: Store,
    repo: str,
    rule_id: str,
    *,
    pr: int,
    verdict: Verdict,
    note: str,
    reviewer: str,
    by: Enforcement = "agent",
) -> Review:
    if not any(r.id == rule_id and r.status == "active" for r in list_rules(store, repo)):
        raise ValueError(f"no active rule {rule_id}")
    review = Review(pr=pr, verdict=verdict, note=note, reviewer=reviewer, by=by, at=_now())
    store.append_event(repo, "rule.reviewed", {"rule_id": rule_id, **review.model_dump()})
    return review


def added_lines(diff: str) -> list[tuple[str, str]]:
    """(path, line) for every added line of a unified diff."""
    out: list[tuple[str, str]] = []
    path = ""
    for line in diff.splitlines():
        if line.startswith("+++ "):
            path = line[4:].removeprefix("b/").strip()
        elif line.startswith("+") and not line.startswith("+++"):
            out.append((path, line[1:]))
    return out


def run_check(check: RuleCheck, diff: str) -> tuple[Verdict, str]:
    pattern = re.compile(check.forbid)
    for path, line in added_lines(diff):
        if not fnmatch.fnmatch(path, check.files):
            continue
        if any(fnmatch.fnmatch(path, g) for g in check.allowed):
            continue
        if pattern.search(line):
            return "breaks", f"{path}: {line.strip()[:120]}"
    return "holds", "no added line breaks it"


def check_pr(store: Store, repo: str, pr: int, diff: str) -> list[dict[str, Any]]:
    """Run every active check rule on a PR diff and record the verdicts. Agent rules are
    returned as `to_review` so the reviewing agent reads the PR against them."""
    out: list[dict[str, Any]] = []
    for rule in list_rules(store, repo):
        if rule.status != "active":
            continue
        if rule.enforced_by == "check" and rule.check:
            verdict, note = run_check(rule.check, diff)
            record_review(
                store,
                repo,
                rule.id,
                pr=pr,
                verdict=verdict,
                note=note,
                reviewer="decision-tracker",
                by="check",
            )
            out.append({"rule": rule.id, "verdict": verdict, "note": note})
        else:
            out.append(
                {"rule": rule.id, "verdict": "to_review", "title": rule.title, "why": rule.why}
            )
    return out
