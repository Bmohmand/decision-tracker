"""Team rules (demo branch, not on main): decisions that are not one line of code.

A rule is written by a person (an ADR, a CLAUDE.md line): a title, the why, who decided it.
It lives only in the event log (`rule.added`, `rule.superseded`, `rule.reviewed`); the
projection below folds those events, so there is no new table.

Each rule is enforced one of two ways:
- `check`: plain code. A regex that added lines must not match, in files outside `allowed`.
- `review`: the rule is plain words that need judgment. An LLM pass (rules_review.py) reads the
  PR diff against these rules and their why; without an API key, the coding agent working on
  the PR can record a verdict over MCP instead. Either way the verdict is advisory.

A rule is superseded by writing a new rule that names it.
"""

from __future__ import annotations

import fnmatch
import re
from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from decision_tracker.store import Store

# check: plain code decides. review: an LLM reads the PR against the rule's words (rules_review),
# or the coding agent records a verdict over MCP when no LLM pass runs.
Enforcement = Literal["check", "review"]
ReviewedBy = Literal["check", "llm", "agent"]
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
    by: ReviewedBy
    at: str
    evidence: str = ""


class Rule(BaseModel):
    id: str
    title: str
    why: str
    decided_by: str
    decided_at: str
    enforced_by: Enforcement
    check: RuleCheck | None = None
    # pending: proposed by an agent, does nothing until a person approves it
    status: Literal["pending", "active", "superseded", "rejected"] = "active"
    proposed_by: str | None = None  # the agent that proposed it; decided_by is the approver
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
            if rule.status == "active":
                _supersede(rules, rule)
        elif event.type in ("rule.approved", "rule.rejected") and p["rule_id"] in rules:
            rule = rules[p["rule_id"]]
            if event.type == "rule.rejected":
                rule.status = "rejected"
                continue
            rule.status = "active"
            rule.decided_by = p["login"]
            rule.decided_at = p["at"]
            _supersede(rules, rule)
        elif event.type == "rule.reviewed" and p["rule_id"] in rules:
            reviews = rules[p["rule_id"]].reviews
            reviews[:] = [r for r in reviews if r.pr != p["pr"]]  # latest verdict per PR wins
            reviews.append(Review.model_validate(p))
    return list(rules.values())


def _supersede(rules: dict[str, Rule], rule: Rule) -> None:
    old = rules.get(rule.supersedes or "")
    if old and old.status == "active":
        old.status = "superseded"
        old.superseded_by = rule.id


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
    proposed: bool = False,
) -> Rule:
    """A person's rule is active at once. A proposed one (an agent's) is pending: never checked
    or reviewed, and supersedes nothing, until a person approves it."""
    existing = list_rules(store, repo)
    if enforced_by == "check" and check is None:
        raise ValueError("a check rule needs a check")
    if supersedes and not any(r.id == supersedes and r.status == "active" for r in existing):
        raise ValueError(f"no active rule {supersedes} to supersede")
    rule = Rule(
        id=f"R-{len(existing) + 1}",
        title=title,
        why=why,
        decided_by="" if proposed else login,
        decided_at=_now(),
        enforced_by=enforced_by,
        check=check,
        supersedes=supersedes,
        status="pending" if proposed else "active",
        proposed_by=login if proposed else None,
    )
    store.append_event(repo, "rule.added", rule.model_dump(mode="json", exclude={"reviews"}))
    return rule


def answer_proposal(store: Store, repo: str, rule_id: str, login: str, approve: bool) -> Rule:
    """A person approves or rejects an agent's proposed rule. The login comes from the caller
    (the API token holder or the GitHub comment author), never from the proposal."""
    rule = next((r for r in list_rules(store, repo) if r.id == rule_id), None)
    if rule is None or rule.status != "pending":
        raise ValueError(f"no pending rule {rule_id}")
    kind = "rule.approved" if approve else "rule.rejected"
    store.append_event(repo, kind, {"rule_id": rule_id, "login": login, "at": _now()})
    return next(r for r in list_rules(store, repo) if r.id == rule_id)


def record_review(
    store: Store,
    repo: str,
    rule_id: str,
    *,
    pr: int,
    verdict: Verdict,
    note: str,
    reviewer: str,
    by: ReviewedBy = "agent",
    evidence: str = "",
) -> Review:
    if not any(r.id == rule_id and r.status == "active" for r in list_rules(store, repo)):
        raise ValueError(f"no active rule {rule_id}")
    review = Review(
        pr=pr, verdict=verdict, note=note, reviewer=reviewer, by=by, at=_now(), evidence=evidence
    )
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


def check_pr(
    store: Store, repo: str, pr: int, diff: str, client: Any | None = None
) -> list[dict[str, Any]]:
    """Deterministic first: every active check rule runs as plain code. Rules enforced by
    review go to one LLM pass when `client` is given; otherwise they come back `to_review`
    for the coding agent. Every verdict is recorded on its rule."""
    from decision_tracker import rules_review  # local: the LLM module stays optional

    out: list[dict[str, Any]] = []
    to_review: list[Rule] = []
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
            out.append({"rule": rule.id, "by": "check", "verdict": verdict, "note": note})
        else:
            to_review.append(rule)
    verdicts = rules_review.review(client, to_review, diff) if client and to_review else None
    decided = {v.rule: v for v in verdicts or []}
    for rule in to_review:
        v = decided.get(rule.id)
        if v is None:
            out.append(
                {
                    "rule": rule.id,
                    "by": "agent",
                    "verdict": "to_review",
                    "title": rule.title,
                    "why": rule.why,
                }
            )
            continue
        verdict: Verdict = "breaks" if v.verdict == "breaks" else "holds"
        note = v.note if v.verdict != "not_relevant" else f"Doesn't touch this rule. {v.note}"
        record_review(
            store,
            repo,
            rule.id,
            pr=pr,
            verdict=verdict,
            note=note,
            reviewer="llm-review",
            by="llm",
            evidence=v.evidence,
        )
        out.append(
            {"rule": rule.id, "by": "llm", "verdict": verdict, "note": note, "evidence": v.evidence}
        )
    return out
