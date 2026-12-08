"""Core data shapes. Plain Pydantic so detectors, checks and the API share one schema."""

from __future__ import annotations

import hashlib
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field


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
    check_type: str | None = None  # none = prose only
    check_params: dict[str, Any] | None = None
    reads: list[str] | None = None
    provenance: str
    status: str
    branch: str | None = None  # set for an agent's pending proposal
    approved_by: str | None = None
    # latest evaluation we recorded
    commit: str | None = None
    value: str | None = None
    detail: str | None = None


class StaleFlag(BaseModel):
    """An approved assumption that was true at base and is false at the PR's merge commit."""

    decision: Decision
    assumption: Assumption
    before: str  # check detail at base
    after: str  # check detail at the merge commit


class PRReport(BaseModel):
    base: str
    head: str
    merge: str | None = None  # tree-ish the assumptions were evaluated at
    changed_files: list[str]
    in_scope: list[Decision]
    broken: list[Flag]  # UNDO: the anchor changed
    stale: list[StaleFlag] = Field(default_factory=list)
    new_decisions: list[Decision]
