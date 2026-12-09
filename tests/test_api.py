import hashlib
import hmac
import json
from pathlib import Path

from fastapi.testclient import TestClient

from decision_tracker import api
from decision_tracker.store import Store


def client(tmp_path: Path) -> TestClient:
    api.set_store(Store(f"sqlite:///{tmp_path / 'api.db'}"))
    return TestClient(api.app)


def test_scan_list_approve_tree(demo_repo: Path, tmp_path: Path):
    c = client(tmp_path)
    r = c.post("/repos/acme/demo/scan", json={"path": str(demo_repo)})
    assert r.status_code == 200 and r.json()["found"] >= 5

    ds = c.get("/decisions", params={"path": "payments/client.py"}).json()
    assert any(d["kind"] == "tuning_constant" for d in ds)
    assert any(d["level"] == "repo" for d in ds)  # repo-level pins come along

    did = ds[0]["id"]
    r = c.post(f"/decisions/{did}/approve", json={"login": "NoahSabb"})
    assert r.json()["approval"] == "approved"

    tree = c.get("/repos/acme/demo/tree").json()
    assert tree["children"]["payments"]["count"] >= 2
    assert "decision-tracker" in c.get("/").text


def test_webhook_signature(tmp_path: Path, monkeypatch):
    c = client(tmp_path)
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "s3cret")
    body = json.dumps({"repository": {"full_name": "acme/demo"}}).encode()
    bad = c.post("/webhooks/github", content=body, headers={"X-Hub-Signature-256": "sha256=no"})
    assert bad.status_code == 401
    sig = "sha256=" + hmac.new(b"s3cret", body, hashlib.sha256).hexdigest()
    ok = c.post(
        "/webhooks/github",
        content=body,
        headers={
            "X-Hub-Signature-256": sig,
            "X-GitHub-Event": "pull_request",
            "Content-Type": "application/json",
        },
    )
    assert ok.status_code == 202 and ok.json()["event_id"] >= 1


def test_errors_and_rejection(demo_repo: Path, tmp_path: Path):
    c = client(tmp_path)
    not_git = c.post("/repos/acme/demo/scan", json={"path": str(tmp_path)})
    assert not_git.status_code == 400 and "not a git checkout" in not_git.json()["detail"]
    assert c.get("/decisions/nope").status_code == 404
    assert c.post("/decisions/nope/approve", json={"login": "NoahSabb"}).status_code == 404

    c.post("/repos/acme/demo/scan", json={"path": str(demo_repo)})
    everything = c.get("/decisions").json()
    in_refund = c.get("/decisions", params={"path": "payments/client.py", "symbol": "refund"})
    assert 0 < len(in_refund.json()) < len(everything)
    assert all(d["symbol"] in (None, "refund") for d in in_refund.json())

    did = everything[0]["id"]
    r = c.post(f"/decisions/{did}/approve", json={"login": "Bmohmand", "approve": False})
    assert (r.json()["approval"], r.json()["approved_by"]) == ("rejected", "Bmohmand")
    assert c.get(f"/decisions/{did}").json()["approval"] == "rejected"


def test_every_api_write_is_in_the_event_log(demo_repo: Path, tmp_path: Path):
    from decision_tracker import pipeline

    c = client(tmp_path)
    store = api.store()
    c.post("/repos/acme/demo/scan", json={"path": str(demo_repo)})
    did = c.get("/decisions").json()[0]["id"]
    c.post(f"/decisions/{did}/approve", json={"login": "NoahSabb"})
    # seed what the other write routes act on: an agent's pending proposal and a PR's flags
    proposal = store.add_assumption(
        did,
        "x",
        check_type=None,
        check_params=None,
        reads=None,
        provenance="agent",
        status="pending",
        actor_login=None,
        commit=None,
        value=None,
        detail=None,
    )
    assert proposal is not None
    report = pipeline.check_pr(
        demo_repo, store.list_decisions(), "main", "agent/dependency-cleanup"
    )
    undo = store.record_flags("acme/demo", 1, report)[0]
    store.mark_stale(did, proposal.id, "c0ffee", "was true", "now false")  # retire needs stale
    before = {e.id for e in store.events("acme/demo")}

    c.post(f"/assumptions/{proposal.id}/approve", json={"login": "NoahSabb"})
    c.post(f"/flags/{undo.id}/dismiss", json={"login": "Bmohmand"})
    c.post(f"/decisions/{did}/resolve", json={"login": "Bmohmand", "action": "retire"})
    c.post("/webhooks/github", json={"repository": {"full_name": "acme/demo"}})  # no secret set
    events = store.events("acme/demo")
    assert [e.type for e in events[:2]] == ["scan", "decision.approval"]
    assert events[0].payload["found"] == len(c.get("/decisions").json())
    assert events[1].actor_login == "NoahSabb"
    new = [(e.type, e.actor_login) for e in events if e.id not in before]
    assert new == [
        ("assumption.reviewed", "NoahSabb"),
        ("flag.dismissed", "Bmohmand"),
        ("decision.resolved", "Bmohmand"),
        ("unknown", None),
    ]
