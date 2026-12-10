"""Writing a reason and adding an assumption from the dashboard (#127)."""

import subprocess
from pathlib import Path

from fastapi.testclient import TestClient

from decision_tracker import api, git, main_sync, pipeline
from decision_tracker.store import Store

REPO = "acme/payments"


def _setup(demo_repo: Path, tmp_path: Path) -> tuple[TestClient, Store, dict[str, str]]:
    store = Store(f"sqlite:///{tmp_path / 'api.db'}")
    api.set_store(store)
    c = TestClient(api.app)
    assert c.post(f"/repos/{REPO}/scan", json={"path": str(demo_repo)}).status_code == 200
    ids = {d.snippet: d.id for d in store.list_decisions(REPO)}
    return c, store, ids


def test_a_written_reason_is_an_event_and_survives_a_rescan(demo_repo: Path, tmp_path: Path):
    c, store, ids = _setup(demo_repo, tmp_path)
    fastapi = ids["fastapi==0.115.0"]
    assert store.get(fastapi).reason is None  # type: ignore[union-attr]

    r = c.post(
        f"/decisions/{fastapi}/reason",
        json={"login": "Bmohmand", "reason": "  0.116 changed the lifespan API we rely on  "},
    )
    assert r.status_code == 200
    assert r.json()["reason"] == "0.116 changed the lifespan API we rely on"
    assert r.json()["reason_source"] == "note by Bmohmand"

    [event] = [e for e in store.decision_events(fastapi) if e.type == "decision.reason_written"]
    assert event.actor_login == "Bmohmand" and event.payload["before"] is None

    # the scan still finds no reason on the line, and keeps the person's note
    assert c.post(f"/repos/{REPO}/scan", json={"path": str(demo_repo)}).status_code == 200
    kept = store.get(fastapi)
    assert kept is not None and kept.reason == "0.116 changed the lifespan API we rely on"


def test_a_reason_the_scan_found_is_not_overwritten(demo_repo: Path, tmp_path: Path):
    # the next scan would bring the scanned reason back without telling anyone (#128 review)
    c, store, ids = _setup(demo_repo, tmp_path)
    pin = ids["urllib3<2"]
    scanned = store.get(pin).reason  # type: ignore[union-attr]
    assert scanned
    r = c.post(f"/decisions/{pin}/reason", json={"login": "Bmohmand", "reason": "a note"})
    assert r.status_code == 409
    assert store.get(pin).reason == scanned  # type: ignore[union-attr]

    # a person's own note can be corrected
    fastapi = ids["fastapi==0.115.0"]
    c.post(f"/decisions/{fastapi}/reason", json={"login": "Bmohmand", "reason": "first try"})
    r = c.post(f"/decisions/{fastapi}/reason", json={"login": "NoahSabb", "reason": "better"})
    assert r.status_code == 200 and r.json()["reason_source"] == "note by NoahSabb"


def test_reason_errors(demo_repo: Path, tmp_path: Path):
    c, _, ids = _setup(demo_repo, tmp_path)
    fastapi = ids["fastapi==0.115.0"]
    assert c.post("/decisions/nope/reason", json={"login": "x", "reason": "why"}).status_code == 404
    assert (
        c.post(f"/decisions/{fastapi}/reason", json={"login": "x", "reason": "  a  "}).status_code
        == 422
    )


def test_an_assumption_without_a_check_is_approved_now(demo_repo: Path, tmp_path: Path):
    c, store, ids = _setup(demo_repo, tmp_path)
    pin = ids["urllib3<2"]
    r = c.post(
        f"/decisions/{pin}/assumptions",
        json={"login": "NoahSabb", "statement": "S3 uploads still go through botocore"},
    )
    assert r.status_code == 200
    a = r.json()
    assert a["status"] == "approved" and a["approved_by"] == "NoahSabb"
    assert a["check_type"] is None and a["provenance"] == "human"
    [event] = [e for e in store.decision_events(pin) if e.type == "assumption.pinned"]
    assert event.actor_login == "NoahSabb"


def test_an_assumption_with_a_check_waits_for_main_then_counts(demo_repo: Path, tmp_path: Path):
    c, store, ids = _setup(demo_repo, tmp_path)
    pin = ids["urllib3<2"]
    r = c.post(
        f"/decisions/{pin}/assumptions",
        json={
            "login": "Bmohmand",
            "statement": "botocore is below 1.31",
            "check": "dependency:botocore<1.31",
        },
    )
    assert r.status_code == 200
    a = r.json()
    # the API has no checkout: approved by the person, pending until main confirms it
    assert a["status"] == "pending" and a["approved_by"] == "Bmohmand"
    assert a["check_type"] == "dependency" and a["reads"]
    [event] = [e for e in store.decision_events(pin) if e.type == "assumption.pinned"]
    assert event.payload["approved_by"] == "Bmohmand"  # the approval is in the event log

    work = tmp_path / "work"
    subprocess.run(["git", "clone", "-q", str(demo_repo), str(work)], check=True)
    result = main_sync.sync(store, work, REPO, git.resolve(work, "main"))
    assert result.promoted == [a["id"]]
    [promoted] = [x for x in store.list_assumptions(pin) if x.id == a["id"]]
    assert promoted.status == "approved"

    # and from then on it flags: PR #2 bumps botocore past 1.31
    subprocess.run(
        ["git", "-C", str(work), "branch", "-q", "bump", "origin/deps/bump-botocore"], check=True
    )
    report = pipeline.check_pr(
        work, store.list_decisions(REPO), "main", "bump", store.list_assumptions()
    )
    assert [s.decision.id for s in report.stale] == [pin]


def test_assumption_errors(demo_repo: Path, tmp_path: Path):
    c, _, ids = _setup(demo_repo, tmp_path)
    pin = ids["urllib3<2"]
    body = {"login": "x", "statement": "botocore is old"}
    assert c.post("/decisions/nope/assumptions", json=body).status_code == 404
    bad = c.post(f"/decisions/{pin}/assumptions", json={**body, "check": "nonsense"})
    assert bad.status_code == 400 and bad.json()["detail"].startswith("bad check")
    assert (
        c.post(f"/decisions/{pin}/assumptions", json={**body, "statement": "x"}).status_code == 422
    )


def test_a_check_that_is_false_on_main_stays_pending_and_says_so(demo_repo: Path, tmp_path: Path):
    # found in review of #128: it must not sit pending forever with nothing to show for it
    c, store, ids = _setup(demo_repo, tmp_path)
    pin = ids["urllib3<2"]
    a = c.post(
        f"/decisions/{pin}/assumptions",
        json={
            "login": "Bmohmand",
            "statement": "botocore is ancient",
            "check": "dependency:botocore<1.0",
        },
    ).json()
    work = tmp_path / "work"
    subprocess.run(["git", "clone", "-q", str(demo_repo), str(work)], check=True)
    result = main_sync.sync(store, work, REPO, git.resolve(work, "main"))
    assert result.promoted == []
    shown = c.get(f"/decisions/{pin}").json()["assumptions"]
    [mine] = [x for x in shown if x["id"] == a["id"]]
    # the dashboard shows this as false on main (decisions/[id]/page.tsx)
    assert mine["status"] == "pending" and mine["value"] == "false"
