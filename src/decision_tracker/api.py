"""FastAPI entry point. The contract the dashboard (#39) and the Action (#34) build on is frozen
in docs/api/openapi.json (#33); `make openapi` regenerates it and a test fails if they drift.
Changing a route or a response shape after that needs a `needs-decision` issue."""

from __future__ import annotations

import hashlib
import hmac
import os
from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field

from decision_tracker import assumption_checks as ac
from decision_tracker import pipeline, rules, view
from decision_tracker.cli import pinned_check
from decision_tracker.models import (
    Approval,
    Assumption,
    Decision,
    DecisionStatus,
    Dependent,
    EventRecord,
    FlagRecord,
    FlagState,
)
from decision_tracker.store import NOTE_PREFIX, Store

app = FastAPI(title="decision-tracker", version="1.0.0")
# the dashboard's origin(s), comma-separated, e.g. https://dt.vercel.app,http://localhost:3000
_origins = [o.strip() for o in os.environ.get("DT_CORS_ORIGINS", "").split(",") if o.strip()]
if _origins:
    app.add_middleware(
        CORSMiddleware, allow_origins=_origins, allow_methods=["GET", "POST"], allow_headers=["*"]
    )
_store: Store | None = None
_bearer = HTTPBearer(auto_error=False)


def require_token(
    creds: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> None:
    """Write routes need `Authorization: Bearer $DT_API_TOKEN` when that env var is set (the
    deployed API, #43). Unset (local dev, tests): open. Reads are always open."""
    token = os.environ.get("DT_API_TOKEN")
    if token and (creds is None or not hmac.compare_digest(creds.credentials, token)):
        raise HTTPException(401, "missing or wrong API token")


def store() -> Store:
    global _store
    if _store is None:
        _store = Store()
    return _store


def set_store(s: Store) -> None:
    global _store
    _store = s


# --- webhooks ---------------------------------------------------------------


def _verify(secret: str, body: bytes, signature: str | None) -> bool:
    if not signature or not signature.startswith("sha256="):
        return False
    expected = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature)


# not part of the frozen contract: the Action (#34) replaced the GitHub App for now
@app.post("/webhooks/github", status_code=202, include_in_schema=False)
async def github_webhook(
    request: Request,
    x_github_event: str = Header(default="unknown"),
    x_hub_signature_256: str | None = Header(default=None),
) -> dict[str, Any]:
    body = await request.body()
    secret = os.environ.get("GITHUB_WEBHOOK_SECRET")
    if secret and not _verify(secret, body, x_hub_signature_256):
        raise HTTPException(401, "bad signature")
    payload = await request.json()
    repo = payload.get("repository", {}).get("full_name", "unknown")
    event_id = store().append_event(repo, x_github_event, payload)
    # TODO(backlog): enqueue a job on the Postgres queue instead of doing nothing
    return {"event_id": event_id, "queued": False}


# --- scan -------------------------------------------------------------------


class ScanRequest(BaseModel):
    path: str  # alpha: local checkout path. Later: clone through the GitHub App.


class ScanResult(BaseModel):
    repo: str
    found: int
    with_reason: int
    with_check: int


@app.post("/repos/{owner}/{name}/scan", dependencies=[Depends(require_token)])
def scan_repo(owner: str, name: str, req: ScanRequest) -> ScanResult:
    repo = f"{owner}/{name}"
    root = Path(req.path)
    if not (root / ".git").exists():
        raise HTTPException(400, f"{root} is not a git checkout")
    decisions = pipeline.scan(root)
    store().append_event(repo, "scan", {"path": str(root), "found": len(decisions)})
    store().upsert_decisions(repo, decisions)
    return ScanResult(
        repo=repo,
        found=len(decisions),
        with_reason=sum(1 for d in decisions if d.reason),
        with_check=sum(1 for d in decisions if d.check),
    )


# --- repos ------------------------------------------------------------------


class RepoSummary(BaseModel):
    full_name: str


@app.get("/repos")
def list_repos() -> list[RepoSummary]:
    return [RepoSummary(full_name=n) for n in store().list_repos()]


class DecisionSummary(BaseModel):
    """A tree row: enough to judge a decision without opening it (#38 critique 3)."""

    id: str
    kind: str
    line: int
    snippet: str
    symbol: str | None
    reason: str | None
    origin: str | None
    status: DecisionStatus


class TreeNode(BaseModel):
    name: str
    path: str
    count: int
    stale: int
    decisions: list[DecisionSummary]
    children: dict[str, TreeNode]


def _node(raw: dict[str, Any], by_id: dict[str, Decision]) -> TreeNode:
    children = {k: _node(v, by_id) for k, v in raw["children"].items()}
    rows = [by_id[i] for i in raw["decisions"]]
    return TreeNode(
        name=raw["name"],
        path=raw["path"],
        count=raw["count"],
        stale=sum(1 for d in rows if d.status == "stale") + sum(c.stale for c in children.values()),
        decisions=[
            DecisionSummary(
                id=d.id,
                kind=d.kind.value,
                line=d.line,
                snippet=d.snippet,
                symbol=d.symbol,
                reason=d.reason,
                origin=d.origin,
                status=d.status,
            )
            for d in sorted(rows, key=lambda d: d.line)
        ],
        children=children,
    )


@app.get("/repos/{owner}/{name}/tree")
def tree(owner: str, name: str) -> TreeNode:
    ds = store().list_decisions(f"{owner}/{name}")
    return _node(pipeline.build_tree(ds), {d.id: d for d in ds})


class AssumptionCounts(BaseModel):
    holding: int  # approved, true at its latest evaluation
    broken: int  # approved, false
    unknown: int  # approved, unknown or never evaluated (prose only)
    pending: int  # proposed by an agent/LLM, not counted above


class FlagCounts(BaseModel):
    undo: int
    stale: int


class RepoStats(BaseModel):
    decisions: int
    with_reason: int
    by_kind: dict[str, int]
    by_status: dict[str, int]
    assumptions: AssumptionCounts
    open_flags: FlagCounts


@app.get("/repos/{owner}/{name}/stats")
def stats(owner: str, name: str) -> RepoStats:
    return RepoStats.model_validate(store().stats(f"{owner}/{name}"))


# --- decisions --------------------------------------------------------------


@app.get("/decisions")
def list_decisions(
    repo: str | None = None,
    path: str | None = None,
    symbol: str | None = None,
    status: DecisionStatus | None = None,
) -> list[Decision]:
    """`repo` is owner/name. With `path`: decisions at that file (or function, with `symbol`)
    and every level above it, i.e. repo-level ones too."""
    # the docstring is the frozen OpenAPI description; "every level above" includes module-level
    # decisions for the path's folder (spec 03 section 5)
    ds = store().list_decisions(repo)
    if status is not None:
        ds = [d for d in ds if d.status == status]
    if path is None:
        return ds
    path = pipeline.query_path(path)
    return [
        d
        for d in ds
        if pipeline.applies_to(d, path)
        and (d.path != path or symbol is None or d.symbol in (None, symbol))
    ]


class DecisionDetail(Decision):
    assumptions: list[Assumption]  # each with its latest evaluation
    events: list[EventRecord]  # history, oldest first
    # who relies on this one: approved and pending `decision` assumptions pointing at it
    # (spec 03; computed on each read, never stored)
    dependents: list[Dependent]


@app.get("/decisions/{decision_id}")
def get_decision(decision_id: str) -> DecisionDetail:
    d = store().get(decision_id)
    if not d:
        raise HTTPException(404, "no such decision")
    return DecisionDetail(
        **d.model_dump(),
        assumptions=store().list_assumptions(decision_id),
        events=store().decision_events(decision_id),
        dependents=[
            Dependent(
                assumption_id=a.id,
                decision_id=o.id,
                snippet=o.snippet,
                path=o.path,
                status=a.status,
            )
            for a, o in store().dependents_of(decision_id)
        ],
    )


class ApproveRequest(BaseModel):
    # TODO(#43 follow-up): take the login from GitHub OAuth, not the body (hard rule 2)
    login: str
    approve: bool = True


@app.post("/decisions/{decision_id}/approve", dependencies=[Depends(require_token)])
def approve(decision_id: str, req: ApproveRequest) -> Decision:
    """Approve or reject a pending decision. Any other status is a 409 (a stale one is
    answered with /resolve), except repeating the answer it already has, which changes nothing."""
    current = store().get(decision_id)
    if not current:
        raise HTTPException(404, "no such decision")
    if current.status != "pending":
        if current.status == ("approved" if req.approve else "retired"):
            return current
        raise HTTPException(409, f"decision is {current.status}, not pending")
    d = store().set_approval(
        decision_id, req.login, Approval.APPROVED if req.approve else Approval.REJECTED
    )
    if not d:
        raise HTTPException(404, "no such decision")
    return d


class ResolveRequest(BaseModel):
    login: str
    action: Literal["still_valid", "supersede", "retire"]
    superseded_by: str | None = Field(default=None, description="required for supersede")
    pr: int | None = Field(
        default=None,
        description="still_valid only: answer this PR's STALE flag and leave main as it is",
    )


@app.post("/decisions/{decision_id}/resolve", dependencies=[Depends(require_token)])
def resolve(decision_id: str, req: ResolveRequest) -> Decision:
    """Answer a stale decision (spec 01). "Still valid" works like the `/still-valid` comment
    command (spec 02, decision 0008): on a decision stale on main it approves it again and sets
    the broken assumption aside; with `pr`, it answers only that PR's STALE flag. Retire and
    supersede only answer a decision that is stale on main: otherwise 409."""
    s = store()
    if req.pr is not None and req.action != "still_valid":
        raise HTTPException(400, "pr only applies to still_valid")
    if req.action == "still_valid":
        current = s.get(decision_id)
        if not current:
            raise HTTPException(404, "no such decision")
        if current.status == "stale":
            answered = s.answer_still_valid(decision_id, req.login)
            if answered is None:  # answered in between
                raise HTTPException(409, "decision is no longer stale")
            return answered
        if req.pr is None:
            raise HTTPException(409, "not stale on main; pass pr to answer a PR's STALE flag")
        if not s.answer_pr_stale(decision_id, req.pr, req.login):
            raise HTTPException(409, f"no open STALE flag on PR #{req.pr} for this decision")
        return current
    # retire and supersede only answer a decision that is stale on main (spec 02, #74)
    target = s.get(decision_id)
    if target and target.status != "stale":
        raise HTTPException(409, f"decision is {target.status}, not stale")
    try:
        d = s.resolve(decision_id, req.action, req.login, req.superseded_by)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    if not d:
        raise HTTPException(404, "no such decision")
    return d


class ReasonRequest(BaseModel):
    login: str
    reason: str = Field(min_length=3, max_length=2000, description="why the decision exists")


@app.post("/decisions/{decision_id}/reason", dependencies=[Depends(require_token)])
def write_reason(decision_id: str, req: ReasonRequest) -> Decision:
    """A person writes down why a decision exists (#127). Saved with source `note by <login>`,
    and a later scan that finds no reason keeps it. Only for a decision with no reason or with
    a person's note: a reason the scan found would come back on the next scan anyway (409)."""
    reason = req.reason.strip()
    if len(reason) < 3:
        raise HTTPException(422, "write a few words")
    s = store()
    current = s.get(decision_id)
    if current is None:
        raise HTTPException(404, "no such decision")
    if current.reason and not (current.reason_source or "").startswith(NOTE_PREFIX):
        raise HTTPException(409, "this decision already has a reason from its code or history")
    d = s.write_reason(decision_id, req.login, reason)
    if not d:
        raise HTTPException(404, "no such decision")
    return d


# --- assumptions ------------------------------------------------------------
# `dt assume` and the Action's `/assume` evaluate the check at a commit before pinning. The
# deployed API has no checkout of the repo, so an assumption added here with a check is saved
# pending, approved by the person who added it, and a push to main promotes it only if the
# check is true there (spec 01). One without a check has nothing to test and is approved now.


class AssumeRequest(BaseModel):
    login: str
    statement: str = Field(min_length=3, max_length=300)
    check: str | None = Field(
        default=None,
        description='same format as `dt assume --check`, e.g. "dependency:botocore<1.31"',
    )


@app.post("/decisions/{decision_id}/assumptions", dependencies=[Depends(require_token)])
def add_assumption(decision_id: str, req: AssumeRequest) -> Assumption:
    """Add an assumption to a decision from the dashboard (#127)."""
    s = store()
    repo = s.repo_of(decision_id)
    if repo is None:
        raise HTTPException(404, "no such decision")
    statement = req.statement.strip()
    spec = (req.check or "").strip()
    kind = params = None
    if spec:
        try:
            kind, params = pinned_check(s, repo, decision_id, spec)
        except ValueError as e:
            raise HTTPException(400, f"bad check: {e}") from e
    a = s.add_assumption(
        decision_id,
        statement,
        check_type=kind.value if kind else None,
        check_params=params,
        reads=ac.reads(kind, params) if kind and params is not None else None,
        provenance="human",
        status="pending" if kind else "approved",
        actor_login=req.login,
        approved_by=req.login,
        commit=None,
        value=None,
        detail=None,
    )
    if not a:
        raise HTTPException(404, "no such decision")
    return a


@app.post("/assumptions/{assumption_id}/approve", dependencies=[Depends(require_token)])
def review_assumption(assumption_id: int, req: ApproveRequest) -> Assumption:
    """Approve or reject a pending (agent/LLM) assumption. Approved ones stay pending, and never
    flag, until a push to main finds them true there (spec 01)."""
    try:
        a = store().review_assumption(assumption_id, req.login, req.approve)
    except ValueError as e:
        raise HTTPException(409, str(e)) from e
    if not a:
        raise HTTPException(404, "no such assumption")
    return a


# --- flags ------------------------------------------------------------------


@app.get("/flags")
def list_flags(
    repo: str | None = None,
    state: FlagState | None = None,
    decision_id: str | None = None,
) -> list[FlagRecord]:
    """Newest first. Written by the PR check (Store.record_flags, wired up in #34)."""
    return store().list_flags(repo, state, decision_id=decision_id)


class LoginRequest(BaseModel):
    login: str


@app.post("/flags/{flag_id}/dismiss", dependencies=[Depends(require_token)])
def dismiss_flag(flag_id: int, req: LoginRequest) -> FlagRecord:
    """Dismiss an open UNDO flag, e.g. an intended version bump. STALE flags are answered by
    resolving the decision."""
    try:
        f = store().dismiss_flag(flag_id, req.login)
    except ValueError as e:
        raise HTTPException(409, str(e)) from e
    if not f:
        raise HTTPException(404, "no such flag")
    return f


# --- team rules (demo branch) ---------------------------------------------


@app.get("/repos/{owner}/{name}/rules")
def list_rules(owner: str, name: str) -> list[rules.Rule]:
    """Team rules: decisions that are not one line of code (demo branch)."""
    return rules.list_rules(store(), f"{owner}/{name}")


class RuleRequest(BaseModel):
    login: str
    title: str = Field(min_length=3, max_length=200)
    why: str = Field(min_length=3, max_length=2000)
    enforced_by: rules.Enforcement
    check: rules.RuleCheck | None = None
    supersedes: str | None = None
    proposed: bool = Field(
        default=False, description="an agent's proposal: pending until a person answers it"
    )


class RuleAnswer(BaseModel):
    login: str
    approve: bool


@app.post("/repos/{owner}/{name}/rules/{rule_id}/answer", dependencies=[Depends(require_token)])
def answer_rule(owner: str, name: str, rule_id: str, req: RuleAnswer) -> rules.Rule:
    """A person approves or rejects a rule an agent proposed."""
    try:
        return rules.answer_proposal(store(), f"{owner}/{name}", rule_id, req.login, req.approve)
    except ValueError as e:
        raise HTTPException(409, str(e)) from e


@app.post("/repos/{owner}/{name}/rules", dependencies=[Depends(require_token)])
def add_rule(owner: str, name: str, req: RuleRequest) -> rules.Rule:
    try:
        return rules.add_rule(
            store(),
            f"{owner}/{name}",
            title=req.title,
            why=req.why,
            login=req.login,
            enforced_by=req.enforced_by,
            check=req.check,
            supersedes=req.supersedes,
            proposed=req.proposed,
        )
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


class RuleReviewRequest(BaseModel):
    login: str
    pr: int
    verdict: rules.Verdict
    note: str = Field(min_length=3, max_length=2000)


@app.post("/repos/{owner}/{name}/rules/{rule_id}/reviews", dependencies=[Depends(require_token)])
def review_rule(owner: str, name: str, rule_id: str, req: RuleReviewRequest) -> rules.Review:
    """An agent's verdict on a PR against an agent-enforced rule."""
    try:
        return rules.record_review(
            store(),
            f"{owner}/{name}",
            rule_id,
            pr=req.pr,
            verdict=req.verdict,
            note=req.note,
            reviewer=req.login,
        )
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


class RuleCheckRequest(BaseModel):
    pr: int
    diff: str


@app.post("/repos/{owner}/{name}/rules/check", dependencies=[Depends(require_token)])
def check_rules(owner: str, name: str, req: RuleCheckRequest) -> list[dict[str, Any]]:
    """Check rules run as plain code. Review rules go to one LLM pass when the API has
    ANTHROPIC_API_KEY; otherwise they come back `to_review` for the coding agent."""
    from decision_tracker import rules_review

    client = rules_review.default_client()
    return rules.check_pr(store(), f"{owner}/{name}", req.pr, req.diff, client)


# --- alpha web view ---------------------------------------------------------


@app.get("/", response_class=HTMLResponse, include_in_schema=False)
def index(path: str = "") -> str:
    return view.render_index(store().list_decisions(), path)
