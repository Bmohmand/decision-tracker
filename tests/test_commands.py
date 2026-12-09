"""Comment commands (spec 02 section 2, #36), on the scripted demo repo."""

import json
import subprocess
from pathlib import Path

import pytest

from decision_tracker import cli, commands, pipeline
from decision_tracker.store import Store

REPO = "acme/payments"


@pytest.fixture
def world(demo_repo: Path, tmp_path: Path):
    store = Store(f"sqlite:///{(tmp_path / 'c.db').as_posix()}")
    store.upsert_decisions(REPO, pipeline.scan(demo_repo))
    [pin] = [d for d in store.list_decisions(REPO) if d.snippet == "urllib3<2"]
    return store, demo_repo, pin


def run(store, repo, text, login="NoahSabb", association="COLLABORATOR", at=None):
    return commands.run(store, repo, REPO, text, login, association, at)


def test_approve_is_an_event_with_the_commenters_login(world) -> None:
    store, repo, pin = world
    r = run(store, repo, f"/approve {pin.id}\nthanks!")
    assert r is not None and r.ok
    d = store.get(pin.id)
    assert d is not None and (d.status, d.approved_by) == ("approved", "NoahSabb")
    [e] = [e for e in store.events(REPO) if e.type == "decision.approval"]
    assert e.actor_login == "NoahSabb"


def test_outsiders_and_ordinary_comments_do_nothing(world) -> None:
    store, repo, pin = world
    for assoc in ("NONE", "CONTRIBUTOR", "FIRST_TIME_CONTRIBUTOR"):
        r = run(store, repo, f"/retire {pin.id}", login="stranger", association=assoc)
        assert r is not None and r.silent and not r.ok
    assert run(store, repo, "LGTM, /approve later") is None  # not on the first line
    assert store.events(REPO) == []


def test_the_login_in_the_text_is_ignored(world) -> None:
    store, repo, pin = world
    run(store, repo, f"/approve {pin.id} --as Bmohmand", login="NoahSabb")
    d = store.get(pin.id)
    assert d is None or d.approved_by != "Bmohmand"


def test_retire_and_supersede_only_answer_a_decision_stale_on_main(world) -> None:
    store, repo, pin = world
    r = run(store, repo, f"/retire {pin.id}")
    assert r is not None and not r.ok and "isn't stale on main" in r.message
    with store.session() as s, s.begin():  # stale on main, as a push sync would leave it
        from decision_tracker import db

        row = s.get(db.Decision, pin.id)
        assert row is not None
        row.status = "stale"
    r = run(store, repo, f"/retire {pin.id}", login="Bmohmand")
    assert r is not None and r.ok
    d = store.get(pin.id)
    assert d is not None and d.status == "retired"


def test_still_valid_on_a_pr_flag_closes_it_and_keeps_main(world) -> None:
    store, repo, pin = world
    r = run(store, repo, f"/still-valid {pin.id}")
    assert r is not None and not r.ok  # nothing to answer yet
    _assume(store, repo, pin)
    report = pipeline.check_pr(
        repo, store.list_decisions(REPO), "main", "deps/bump-botocore", store.list_assumptions()
    )
    store.record_flags(REPO, 2, report)
    r = run(store, repo, f"/retire {pin.id}")
    assert r is not None and not r.ok and f"/still-valid {pin.id}" in r.message
    r = run(store, repo, f"/still-valid {pin.id}")
    assert r is not None and r.ok
    assert all(f.state != "open" for f in store.list_flags(REPO) if f.kind == "stale")


def _assume(store, repo, pin):
    r = run(
        store, repo, f'/assume {pin.id} "botocore is below 1.31" --check dependency:botocore<1.31'
    )
    assert r is not None and r.ok, r.message


def test_assume_is_checked_at_the_given_commit(world) -> None:
    store, repo, pin = world
    _assume(store, repo, pin)
    [a] = store.list_assumptions(pin.id)
    assert (a.status, a.approved_by, a.value) == ("approved", "NoahSabb", "true")
    # at the PR's merge commit the same check is false: refused
    bump = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "deps/bump-botocore"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    r = run(store, repo, f'/assume {pin.id} "again" --check dependency:botocore<1.31', at=bump)
    assert r is not None and not r.ok and "false" in r.message


def test_bad_input_gets_a_usage_line(world) -> None:
    store, repo, _ = world
    for text in ("/approve", "/approve nothex", "/frobnicate", '/assume abc "unclosed'):
        r = run(store, repo, text)
        assert r is not None and not r.ok and r.message


def test_cli_prints_json(world, monkeypatch, capsys) -> None:
    store, repo, pin = world
    monkeypatch.setenv("DT_REPO_ID", REPO)
    url = str(store.engine.url)
    argv = ["--db", url, "command", str(repo), "--login", "NoahSabb"]
    assert cli.main([*argv, "--association", "MEMBER", "--text", f"/approve {pin.id}"]) == 0
    assert json.loads(capsys.readouterr().out)["ok"] is True


def test_pr_comment_lists_proposed_assumptions_to_approve(world) -> None:
    store, repo, pin = world
    a = store.add_assumption(
        pin.id,
        "S3 uploads still go through botocore",
        check_type=None,
        check_params=None,
        reads=None,
        provenance="llm",
        status="pending",
        actor_login=None,
        commit=None,
        value=None,
        detail=None,
    )
    assert a is not None
    report = pipeline.check_pr(
        repo, store.list_decisions(REPO), "main", "deps/bump-botocore", store.list_assumptions()
    )
    out = pipeline.render_comment(report)
    assert "proposed assumption(s) to approve" in out
    assert f"#{a.id} on `urllib3<2`: S3 uploads still go through botocore" in out
    assert "/approve-assumption" in out
    # once a human approved it, it waits for main and isn't listed again
    run(store, repo, f"/approve-assumption {a.id}")
    report = pipeline.check_pr(
        repo, store.list_decisions(REPO), "main", "deps/bump-botocore", store.list_assumptions()
    )
    assert report.to_approve == []
