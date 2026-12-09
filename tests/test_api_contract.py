"""The #33 routes, driven by the demo repo's real STALE scenario (botocore bump, PR #2)."""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from decision_tracker import api, cli, pipeline
from decision_tracker import assumption_checks as ac
from decision_tracker.store import Store

REPO = "acme/demo"


def _assume(store: Store, decision_id: str, statement: str, check: str, **kw):
    kind, params = cli.parse_check(check)
    return store.add_assumption(
        decision_id,
        statement,
        check_type=kind.value,
        check_params=params,
        reads=ac.reads(kind, params),
        commit="c0ffee",
        detail=None,
        **kw,
    )


@pytest.fixture
def seeded(demo_repo: Path, tmp_path: Path):
    store = Store(f"sqlite:///{(tmp_path / 'api.db').as_posix()}")
    store.upsert_decisions(REPO, pipeline.scan(demo_repo))
    [pin] = [d for d in store.list_decisions(REPO) if d.snippet == "urllib3<2"]
    held = _assume(
        store,
        pin.id,
        "botocore is below 1.31",
        "dependency:botocore<1.31",
        provenance="human",
        status="approved",
        actor_login="Bmohmand",
        value="true",
    )
    proposed = _assume(
        store,
        pin.id,
        "requests stays on 2.x",
        "dependency:requests<3",
        provenance="agent",
        status="pending",
        actor_login=None,
        value="unknown",
    )
    report = pipeline.check_pr(
        demo_repo,
        store.list_decisions(REPO),
        "main",
        "deps/bump-botocore",
        store.list_assumptions(),
    )
    store.record_flags(REPO, 2, report, pr_title="Bump botocore to 1.31.0")
    api.set_store(store)
    return TestClient(api.app), store, pin, held, proposed


def test_repos_stats_and_tree(seeded):
    c, _, pin, _, _ = seeded
    assert c.get("/repos").json() == [{"full_name": REPO}]

    stats = c.get(f"/repos/{REPO}/stats").json()
    assert stats["decisions"] >= 5 and 0 < stats["with_reason"] <= stats["decisions"]
    assert stats["assumptions"] == {"holding": 1, "broken": 0, "unknown": 0, "pending": 1}
    assert stats["open_flags"] == {"undo": 1, "stale": 1}

    tree = c.get(f"/repos/{REPO}/tree").json()
    [row] = [r for r in tree["children"]["requirements.txt"]["decisions"] if r["id"] == pin.id]
    assert row["reason"] and row["origin"] == "Alice Chen" and row["status"] == "pending"


def test_inbox_flags_carry_pr_and_before_after(seeded):
    c, _, pin, held, _ = seeded
    flags = c.get("/flags", params={"repo": REPO, "state": "open"}).json()
    stale = next(f for f in flags if f["kind"] == "stale")
    assert stale["pr_number"] == 2 and stale["detail"]["pr_title"] == "Bump botocore to 1.31.0"
    assert stale["decision"]["id"] == pin.id and stale["assumption"]["id"] == held.id
    assert "==1.29.0" in stale["detail"]["before"] and "==1.31.0" in stale["detail"]["after"]
    undo = next(f for f in flags if f["kind"] == "undo")
    assert undo["decision"]["snippet"].startswith("botocore") and undo["detail"]["detail"]


def test_rerunning_a_pr_check_updates_flags_in_place(seeded, demo_repo: Path):
    _, store, _, _, _ = seeded
    report = pipeline.check_pr(
        demo_repo,
        store.list_decisions(REPO),
        "main",
        "deps/bump-botocore",
        store.list_assumptions(),
    )
    store.record_flags(REPO, 2, report, pr_title="Bump botocore to 1.31.0")
    assert len(store.list_flags(REPO)) == 2  # no duplicates
    # the PR changes again and no longer bumps botocore: its flags close
    report.broken, report.stale = [], []
    store.record_flags(REPO, 2, report)
    assert {f.state for f in store.list_flags(REPO)} == {"resolved"}
    # and a later push raises them again: what the re-run closed reopens
    raised = pipeline.check_pr(
        demo_repo,
        store.list_decisions(REPO),
        "main",
        "deps/bump-botocore",
        store.list_assumptions(),
    )
    store.record_flags(REPO, 2, raised, pr_title="Bump botocore to 1.31.0")
    assert {(f.state, f.resolved_by) for f in store.list_flags(REPO)} == {("open", None)}


def test_decision_detail_and_resolve_still_valid(seeded):
    c, _, pin, held, proposed = seeded
    d = c.get(f"/decisions/{pin.id}").json()
    assert [a["id"] for a in d["assumptions"]] == [held.id, proposed.id]
    assert d["assumptions"][0]["value"] == "true"
    assert {"assumption.pinned", "pr.flags"} <= {e["type"] for e in d["events"]}

    # not stale on main and no pr: nothing to answer (the #68 bug closed every PR's flags)
    r = c.post(f"/decisions/{pin.id}/resolve", json={"login": "Bmohmand", "action": "still_valid"})
    assert r.status_code == 409
    assert c.get(f"/decisions/{pin.id}").json()["status"] == "pending"
    assert "stale" in {
        f["kind"] for f in c.get("/flags", params={"repo": REPO, "state": "open"}).json()
    }


def test_still_valid_with_pr_answers_only_that_prs_flag(seeded, demo_repo: Path):
    c, store, pin, _, _ = seeded
    # a second open PR raises the same STALE flag
    report = pipeline.check_pr(
        demo_repo,
        store.list_decisions(REPO),
        "main",
        "deps/bump-botocore",
        store.list_assumptions(),
    )
    store.record_flags(REPO, 7, report, pr_title="Another botocore bump")
    body = {"login": "NoahSabb", "action": "still_valid", "pr": 2}
    before = store.get(pin.id)
    assert before is not None and before.status == "pending"
    r = c.post(f"/decisions/{pin.id}/resolve", json=body)
    assert r.status_code == 200 and r.json()["status"] == "pending"  # main is untouched
    stale = [
        f
        for f in c.get("/flags", params={"repo": REPO, "decision_id": pin.id}).json()
        if f["kind"] == "stale"
    ]
    assert {(f["pr_number"], f["state"], f["resolved_by"]) for f in stale} == {
        (2, "resolved", "NoahSabb"),
        (7, "open", None),
    }
    last = c.get(f"/decisions/{pin.id}").json()["events"][-1]
    assert last["type"] == "flag.answered" and last["actor_login"] == "NoahSabb"
    # nothing left to answer on PR 2, and pr is for still_valid only
    assert c.post(f"/decisions/{pin.id}/resolve", json=body).status_code == 409
    bad = {"login": "x", "action": "retire", "pr": 2}
    assert c.post(f"/decisions/{pin.id}/resolve", json=bad).status_code == 400


def test_still_valid_on_a_decision_stale_on_main_sets_the_broken_assumption_aside(seeded):
    c, store, pin, held, _ = seeded
    store.save_evaluation(held.id, "c0ffee", "false", "botocore declared ==1.31.0")
    assert store.mark_stale(pin.id, held.id, "c0ffee", "was true", "now false")
    # pr is ignored once the decision is stale on main: the answer is about main
    body = {"login": "NoahSabb", "action": "still_valid", "pr": 2}
    r = c.post(f"/decisions/{pin.id}/resolve", json=body)
    assert r.status_code == 200 and r.json()["status"] == "approved"
    d = c.get(f"/decisions/{pin.id}").json()
    assert next(a for a in d["assumptions"] if a["id"] == held.id)["status"] == "rejected"
    assert not c.get("/flags", params={"repo": REPO, "decision_id": pin.id, "state": "open"}).json()


def test_resolve_supersede_and_retire(seeded):
    c, store, pin, held, _ = seeded
    other = next(d for d in store.list_decisions(REPO) if d.id != pin.id)
    for d in (pin, other):  # retire and supersede only answer a stale decision (#74)
        assert c.post(
            f"/decisions/{d.id}/resolve", json={"login": "x", "action": "retire"}
        ).status_code == (409)
        assert store.mark_stale(d.id, held.id, "c0ffee", "was true", "now false")
    bad = c.post(f"/decisions/{pin.id}/resolve", json={"login": "x", "action": "supersede"})
    assert bad.status_code == 400
    r = c.post(
        f"/decisions/{pin.id}/resolve",
        json={"login": "x", "action": "supersede", "superseded_by": other.id},
    )
    assert r.json()["status"] == "superseded"
    assert c.get("/decisions", params={"repo": REPO, "status": "superseded"}).json()[0]["id"] == (
        pin.id
    )
    r = c.post(f"/decisions/{other.id}/resolve", json={"login": "x", "action": "retire"})
    assert r.json()["status"] == "retired"
    assert c.post(
        "/decisions/nope/resolve", json={"login": "x", "action": "retire"}
    ).status_code == (404)


def test_approve_only_answers_a_pending_decision(seeded):
    c, store, pin, held, _ = seeded
    other = next(d for d in store.list_decisions(REPO) if d.id != pin.id)
    ok = c.post(f"/decisions/{pin.id}/approve", json={"login": "NoahSabb"})
    assert ok.status_code == 200 and ok.json()["status"] == "approved"
    events = len(store.events(REPO))
    again = c.post(f"/decisions/{pin.id}/approve", json={"login": "Bmohmand"})
    assert again.status_code == 200 and again.json()["approved_by"] == "NoahSabb"
    assert len(store.events(REPO)) == events  # repeating the answer writes nothing

    store.mark_stale(pin.id, held.id, "c0ffee", "was true", "now false")
    r = c.post(f"/decisions/{pin.id}/approve", json={"login": "NoahSabb"})
    assert r.status_code == 409 and "stale" in r.json()["detail"]
    store.resolve(pin.id, "supersede", "NoahSabb", superseded_by=other.id)
    for approve in (True, False):
        r = c.post(f"/decisions/{pin.id}/approve", json={"login": "x", "approve": approve})
        assert r.status_code == 409
    d = store.get(pin.id)
    assert d is not None and d.status == "superseded"


def test_review_pending_assumption(seeded):
    c, _, _, held, proposed = seeded
    r = c.post(f"/assumptions/{proposed.id}/approve", json={"login": "NoahSabb"})
    # approved by a human, but still pending until a push to main finds it true (spec 01)
    assert r.json()["status"] == "pending" and r.json()["approved_by"] == "NoahSabb"
    # only pending ones can be reviewed
    assert c.post(f"/assumptions/{held.id}/approve", json={"login": "x"}).status_code == 409
    r = c.post(f"/assumptions/{proposed.id}/approve", json={"login": "x", "approve": False})
    assert r.json()["status"] == "rejected"


def test_dismiss_only_undo(seeded):
    c, _, _, _, _ = seeded
    flags = c.get("/flags", params={"repo": REPO}).json()
    undo = next(f for f in flags if f["kind"] == "undo")
    stale = next(f for f in flags if f["kind"] == "stale")
    assert c.post(f"/flags/{stale['id']}/dismiss", json={"login": "x"}).status_code == 409
    r = c.post(f"/flags/{undo['id']}/dismiss", json={"login": "Bmohmand"})
    assert r.json()["state"] == "dismissed" and r.json()["resolved_by"] == "Bmohmand"


def test_writes_need_the_token_when_set(seeded, monkeypatch: pytest.MonkeyPatch):
    c, _, pin, _, _ = seeded
    monkeypatch.setenv("DT_API_TOKEN", "t0ken")
    body = {"login": "x", "action": "still_valid", "pr": 2}
    assert c.post(f"/decisions/{pin.id}/resolve", json=body).status_code == 401
    wrong = {"Authorization": "Bearer nope"}
    assert c.post(f"/decisions/{pin.id}/resolve", json=body, headers=wrong).status_code == 401
    ok = {"Authorization": "Bearer t0ken"}
    assert c.post(f"/decisions/{pin.id}/resolve", json=body, headers=ok).status_code == 200
    assert c.get(f"/decisions/{pin.id}").status_code == 200  # reads stay open


def test_flags_filter_by_decision(seeded):
    c, _, pin, _, _ = seeded
    mine = c.get("/flags", params={"repo": REPO, "decision_id": pin.id}).json()
    assert [f["kind"] for f in mine] == ["stale"]
    assert all(f["decision"]["id"] == pin.id for f in mine)


def test_a_humans_answer_survives_a_rerun_of_the_pr_check(seeded, demo_repo: Path):
    c, store, pin, _, _ = seeded
    c.post(
        f"/decisions/{pin.id}/resolve", json={"login": "Bmohmand", "action": "still_valid", "pr": 2}
    )
    # the PR gets a new push and its check runs again with the same STALE flag
    report = pipeline.check_pr(
        demo_repo,
        store.list_decisions(REPO),
        "main",
        "deps/bump-botocore",
        store.list_assumptions(),
    )
    store.record_flags(REPO, 2, report, pr_title="Bump botocore to 1.31.0")
    [stale] = [f for f in store.list_flags(REPO) if f.kind == "stale"]
    assert (stale.state, stale.resolved_by) == ("resolved", "Bmohmand")


def test_assumption_check_literal_matches_the_check_kinds():
    from typing import get_args

    from decision_tracker.models import AssumptionCheck

    assert set(get_args(AssumptionCheck)) == {k.value for k in ac.CheckKind}
