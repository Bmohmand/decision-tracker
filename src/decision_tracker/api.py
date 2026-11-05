"""FastAPI entry point. Endpoints follow the tech spec's API design."""

from __future__ import annotations

import hashlib
import hmac
import os
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

from decision_tracker import pipeline, view
from decision_tracker.models import Approval, Decision, Level
from decision_tracker.store import Store

app = FastAPI(title="decision-tracker", version="0.1.0a1")
_store: Store | None = None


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


@app.post("/webhooks/github", status_code=202)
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


@app.post("/repos/{owner}/{name}/scan")
def scan_repo(owner: str, name: str, req: ScanRequest) -> dict[str, Any]:
    repo = f"{owner}/{name}"
    root = Path(req.path)
    if not (root / ".git").exists():
        raise HTTPException(400, f"{root} is not a git checkout")
    decisions = pipeline.scan(root)
    store().append_event(repo, "scan", {"path": str(root), "found": len(decisions)})
    store().upsert_decisions(repo, decisions)
    return {
        "repo": repo,
        "found": len(decisions),
        "with_reason": sum(1 for d in decisions if d.reason),
        "with_check": sum(1 for d in decisions if d.check),
    }


# --- decisions --------------------------------------------------------------


@app.get("/decisions")
def list_decisions(path: str | None = None, symbol: str | None = None) -> list[Decision]:
    ds = store().list_decisions()
    if path is None:
        return ds
    # this level and above: same file (optionally same function) + repo-level
    out = []
    for d in ds:
        if d.level is Level.REPO:
            out.append(d)
        elif d.path == path and (symbol is None or d.symbol in (None, symbol)):
            out.append(d)
    return out


@app.get("/decisions/{decision_id}")
def get_decision(decision_id: str) -> Decision:
    d = store().get(decision_id)
    if not d:
        raise HTTPException(404, "no such decision")
    return d


class ApproveRequest(BaseModel):
    login: str
    approve: bool = True


@app.post("/decisions/{decision_id}/approve")
def approve(decision_id: str, req: ApproveRequest) -> Decision:
    # TODO(backlog): login must come from GitHub OAuth / the PR comment author, not the body
    d = store().set_approval(
        decision_id, req.login, Approval.APPROVED if req.approve else Approval.REJECTED
    )
    if not d:
        raise HTTPException(404, "no such decision")
    return d


@app.get("/repos/{owner}/{name}/tree")
def tree(owner: str, name: str) -> dict[str, Any]:
    return pipeline.build_tree(store().list_decisions(f"{owner}/{name}"))


# --- alpha web view ---------------------------------------------------------


@app.get("/", response_class=HTMLResponse)
def index(path: str = "") -> str:
    return view.render_index(store().list_decisions(), path)
