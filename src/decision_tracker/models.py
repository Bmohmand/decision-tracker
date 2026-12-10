"""Core data shapes. Plain Pydantic so detectors, checks and the API share one schema."""

from __future__ import annotations

import hashlib
from datetime import datetime
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, Field

# the same values the spec 01 tables allow (db.py), so the API contract can't drift from them
DecisionStatus = Literal["pending", "approved", "stale", "superseded", "retired"]
AssumptionStatus = Literal["pending", "approved", "rejected"]
Provenance = Literal["human", "agent", "llm"]
Truth = Literal["true", "false", "unknown"]
FlagKind = Literal["undo", "stale"]
FlagState = Literal["open", "dismissed", "resolved"]
# the four spec 01 assumption check kinds plus spec 03's `decision` and spec 05's `semgrep`
# (assumption_checks.CheckKind)
AssumptionCheck = Literal["dependency", "pattern", "config_value", "symbol", "decision", "semgrep"]


class DecisionKind(StrEnum):
    VERSION_PIN = "version_pin"
    LINT_SUPPRESSION = "lint_suppression"
    SKIPPED_TEST = "skipped_test"
    TUNING_CONSTANT = "tuning_constant"
    MARKER_COMMENT = "marker_comment"


class Level(StrEnum):
    REPO = "repo"
    MODULE = "module"
    FILE = "file"
    FUNCTION = "function"


class CheckType(StrEnum):
    VERSION_CONSTRAINT = "version_constraint"  # package spec must still match
    CONFIG_VALUE = "config_value"  # NAME = value must still hold
    PATTERN_PRESENT = "pattern_present"  # a line pattern must still exist in the file


class Check(BaseModel):
    type: CheckType
    path: str
    params: dict[str, str] = Field(default_factory=dict)
    description: str


class CheckResult(BaseModel):
    passed: bool
    detail: str


class Approval(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"


class Decision(BaseModel):
    """A deliberate choice found in code, with the why and a check if we could build one."""

    id: str
    kind: DecisionKind
    path: str
    line: int
    snippet: str
    symbol: str | None = None  # enclosing function, if any
    level: Level = Level.FILE
    # filled by the reason finder
    reason: str | None = None
    reason_source: str | None = None  # e.g. "commit abc123", "inline comment", "llm"
    commit: str | None = None
    # origin comes from git (commit author), never from what an agent claims
    origin: str | None = None
    check: Check | None = None
    approval: Approval = Approval.PENDING
    # spec 01 status (pending, approved, stale, superseded, retired); `approval` is the alpha view
    status: DecisionStatus = "pending"
    approved_by: str | None = None

    @staticmethod
    def make_id(kind: DecisionKind, path: str, snippet: str) -> str:
        """Stable id: same decision text in the same file keeps its id across line moves."""
        raw = f"{kind}:{path}:{snippet.strip()}".encode()
        return hashlib.sha1(raw).hexdigest()[:12]


class Flag(BaseModel):
    decision: Decision
    result: CheckResult


class Assumption(BaseModel):
    """Something that must stay true for a decision to be right (spec 01)."""

    id: int
    decision_id: str
    statement: str
    check_type: AssumptionCheck | None = None  # none = prose only
    check_params: dict[str, Any] | None = None
    reads: list[str] | None = None
    provenance: Provenance
    status: AssumptionStatus
    branch: str | None = None  # set for an agent's pending proposal
    approved_by: str | None = None
    # latest evaluation we recorded
    commit: str | None = None
    value: Truth | None = None
    detail: str | None = None


class Dependent(BaseModel):
    """A `decision` assumption pointing at a decision (spec 03): who relies on it. Computed
    for `GET /decisions/{id}`, never stored."""

    assumption_id: int
    decision_id: str  # the decision that relies on this one
    snippet: str
    path: str
    status: AssumptionStatus  # of the assumption: approved, or pending (not counted yet)


class StaleFlag(BaseModel):
    """An approved assumption that was true at base and is false at the PR's merge commit."""

    decision: Decision
    assumption: Assumption
    before: str  # check detail at base
    after: str  # check detail at the merge commit
    # spec 03, a `decision` assumption: the decision it points at, and the decisions that in
    # turn rely on the flagged one (context for the comment, never flags)
    depends_on: Decision | None = None
    dependents: list[Decision] = Field(default_factory=list)


class PRReport(BaseModel):
    base: str
    head: str
    merge: str | None = None  # tree-ish the assumptions were evaluated at
    changed_files: list[str]
    in_scope: list[Decision]
    broken: list[Flag]  # UNDO: the anchor changed
    stale: list[StaleFlag] = Field(default_factory=list)
    new_decisions: list[Decision]
    # pending assumptions on the decisions in scope that no human has approved yet (spec 01:
    # shown for approval; they never flag)
    to_approve: list[Assumption] = Field(default_factory=list)
    # ids of approved assumptions the diff touches whose check was unknown at base or at the
    # merge commit: nothing to flag, and nothing to close either (spec 05 §2)
    unknown: list[int] = Field(default_factory=list)


class FlagDetail(BaseModel):
    """What a PR check recorded with a flag (`flags.detail`, written by Store.record_flags)."""

    pr_title: str | None = None
    base: str | None = None
    head: str | None = None
    merge: str | None = None  # the tree-ish assumptions were evaluated at
    detail: str | None = None  # UNDO: what the anchor check found
    before: str | None = None  # STALE: the check's detail at base
    after: str | None = None  # STALE: the check's detail at the merge commit


class FlagRecord(BaseModel):
    """A stored flag (spec 01 `flags`), what the dashboard inbox lists."""

    id: int
    repo: str
    pr_number: int
    kind: FlagKind
    state: FlagState
    resolved_by: str | None = None
    created_at: datetime
    decision: Decision
    assumption: Assumption | None = None  # stale flags only
    detail: FlagDetail = Field(default_factory=FlagDetail)


class EventRecord(BaseModel):
    id: int
    type: str
    actor_login: str | None = None
    received_at: datetime
    payload: dict[str, Any]
