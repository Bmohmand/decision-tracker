"""Push to main (spec 02 section 1, #36) on the scripted demo repo."""

import json
import subprocess
from pathlib import Path

import pytest

from decision_tracker import cli, git, main_sync, pipeline
from decision_tracker.models import Approval
from decision_tracker.store import Store

REPO = "acme/payments"
BOT = ["-c", "user.name=Merge Bot", "-c", "user.email=m@example.com"]


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *BOT, *args], check=True, capture_output=True, text=True
    ).stdout.strip()


def _pin(store: Store, decision_id: str, statement: str, spec: str, **kw):
    kind, params = cli.parse_check(spec)
    from decision_tracker import assumption_checks as ac

    return store.add_assumption(
        decision_id,
        statement,
        check_type=kind.value,
        check_params=params,
        reads=ac.reads(kind, params),
        commit=None,
        value=None,
        detail=None,
        **{"provenance": "human", "status": "approved", "actor_login": "Bmohmand", **kw},
    )


@pytest.fixture
def world(demo_repo: Path, tmp_path: Path):
    """A clone whose main is synced once, with "botocore is below 1.31" on the urllib3 pin,
    and PR #2 (deps/bump-botocore) checked, so it has open flags."""
    work = tmp_path / "work"
    subprocess.run(["git", "clone", "-q", str(demo_repo), str(work)], check=True)
    for b in ("deps/bump-botocore", "agent/dependency-cleanup"):
        _git(work, "branch", "-q", b, f"origin/{b}")
    store = Store(f"sqlite:///{(tmp_path / 's.db').as_posix()}")
    store.upsert_decisions(REPO, pipeline.scan(work))
    [pin] = [d for d in store.list_decisions(REPO) if d.snippet == "urllib3<2"]
    _pin(store, pin.id, "botocore is below 1.31", "dependency:botocore<1.31")
    main_sync.sync(store, work, REPO, "main")  # first sync: nothing to flag
    report = pipeline.check_pr(
        work, store.list_decisions(REPO), "main", "deps/bump-botocore", store.list_assumptions()
    )
    store.record_flags(REPO, 2, report, pr_title="Bump botocore to 1.31.0")
    return work, store, pin


def _merge(work: Path, branch: str) -> str:
    _git(work, "checkout", "-q", "main")
    _git(work, "merge", "-q", "--no-ff", "-m", f"Merge {branch}", branch)
    return git.resolve(work, "main")


def test_merging_the_botocore_bump_makes_the_pin_stale(world) -> None:
    work, store, pin = world
    to = _merge(work, "deps/bump-botocore")
    r = main_sync.sync(store, work, REPO, to, merged={2: "deps/bump-botocore"}, sender="Bmohmand")
    assert [s.decision.id for s in r.stale] == [pin.id]
    assert store.get(pin.id).status == "stale"  # type: ignore[union-attr]
    # the bumped pin is the same decision changed: superseded by the new one, by the merger
    [(old, new)] = r.superseded
    assert store.get(old).snippet == "botocore==1.29.0"  # type: ignore[union-attr]
    assert store.get(new).snippet == "botocore==1.31.0"  # type: ignore[union-attr]
    assert store.get(old).status == "superseded"  # type: ignore[union-attr]
    # PR #2's flags are answered by the merge
    assert r.closed_flags == 2 and {f.state for f in store.list_flags(REPO)} == {"resolved"}
    # the issue the Action opens
    body = main_sync.issue_body(r.stale[0], REPO)
    assert main_sync.ISSUE_MARKER.format(id=pin.id) in body
    assert "botocore is below 1.31" in body and f"/retire {pin.id}" in body
    # a second sync opens nothing new
    again = main_sync.sync(store, work, REPO, to, sender="Bmohmand")
    assert again.stale == [] and again.superseded == []


def test_a_skipped_push_is_caught_up_by_the_next_one(world) -> None:
    work, store, pin = world
    _merge(work, "deps/bump-botocore")  # this push's run never happened (schema behind, say)
    (work / "README.md").write_text("later work\n")
    _git(work, "add", "README.md")
    _git(work, "commit", "-qm", "Later work")
    r = main_sync.sync(store, work, REPO, "main", sender="Bmohmand")
    assert [s.decision.id for s in r.stale] == [pin.id]  # the flip wasn't lost


def test_promotion_needs_approval_truth_and_a_merged_branch(world) -> None:
    work, store, pin = world
    kw = {"provenance": "agent", "status": "pending", "actor_login": None}
    unapproved = _pin(store, pin.id, "fastapi stays 0.115", "dependency:fastapi==0.115.0", **kw)
    elsewhere = _pin(
        store, pin.id, "fastapi below 0.116", "dependency:fastapi<0.116", branch="agent/other", **kw
    )
    merged = _pin(
        store, pin.id, "fastapi below 0.116", "dependency:fastapi<0.116", branch="agent/tidy", **kw
    )
    false_on_main = _pin(store, pin.id, "fastapi 1.x", "dependency:fastapi>=1", **kw)
    for a in (elsewhere, merged, false_on_main):
        assert a is not None
        store.review_assumption(a.id, "NoahSabb", approve=True)
    (work / "notes.txt").write_text("x\n")
    _git(work, "add", "notes.txt")
    _git(work, "commit", "-qm", "Notes")
    r = main_sync.sync(store, work, REPO, "main", merged={9: "agent/tidy"}, sender="Bmohmand")
    assert merged is not None and r.promoted == [merged.id]
    status = {a.id: a.status for a in store.list_assumptions(pin.id)}
    assert unapproved is not None and status[unapproved.id] == "pending"  # nobody approved it
    assert elsewhere is not None and status[elsewhere.id] == "pending"  # branch never merged
    assert false_on_main is not None and status[false_on_main.id] == "pending"  # false on main


def test_a_push_that_adds_a_decision_records_it(world) -> None:
    work, store, _ = world
    reqs = work / "requirements.txt"
    reqs.write_text(reqs.read_text() + "pydantic<3  # v3 drops the v1 shim we still import\n")
    _git(work, "commit", "-qam", "Cap pydantic below 3")
    r = main_sync.sync(store, work, REPO, "main", sender="Bmohmand")
    [rid] = r.recorded
    d = store.get(rid)
    assert d is not None and d.snippet.startswith("pydantic<3") and d.status == "pending"
    assert d.reason and "v1 shim" in d.reason


def test_cli_writes_issues_and_answers(world, tmp_path: Path, monkeypatch) -> None:
    work, store, pin = world
    monkeypatch.setenv("DT_REPO_ID", REPO)
    to = _merge(work, "deps/bump-botocore")
    out = tmp_path / "sync.json"
    url = str(store.engine.url)
    argv = ["--db", url, "main-sync", str(work), "--to", to, "--merged-pr", "2:deps/bump-botocore"]
    assert cli.main([*argv, "--sender", "Bmohmand", "--out", str(out)]) == 0
    got = json.loads(out.read_text())
    [issue] = got["issues"]
    assert issue["decision_id"] == pin.id and "urllib3<2" in issue["title"]
    # someone answers in the dashboard; the next sync reports it so the issue can be closed
    store.resolve(pin.id, "retire", "NoahSabb")
    assert cli.main(["--db", url, "main-sync", str(work), "--to", to, "--out", str(out)]) == 0
    assert json.loads(out.read_text())["answered"][pin.id] == "retire by NoahSabb"


def test_an_unrelated_pr_after_the_merge_doesnt_undo_the_superseded_pin(world) -> None:
    work, store, _ = world
    to = _merge(work, "deps/bump-botocore")
    main_sync.sync(store, work, REPO, to, merged={2: "deps/bump-botocore"}, sender="Bmohmand")
    _git(work, "checkout", "-q", "-b", "docs", "main")
    (work / "README.md").write_text("docs only\n")
    _git(work, "add", "README.md")
    _git(work, "commit", "-qm", "Docs")
    report = pipeline.check_pr(
        work, store.list_decisions(REPO), "main", "docs", store.list_assumptions()
    )
    assert report.broken == []  # botocore==1.29.0 is superseded, not undone again


def test_every_stale_decision_is_listed_so_a_failed_issue_step_is_retried(
    world, tmp_path: Path, monkeypatch
) -> None:
    work, store, pin = world
    monkeypatch.setenv("DT_REPO_ID", REPO)
    to = _merge(work, "deps/bump-botocore")
    out = tmp_path / "s.json"
    url = str(store.engine.url)
    assert cli.main(["--db", url, "main-sync", str(work), "--to", to, "--out", str(out)]) == 0
    # the issue step failed; the next sync (nothing new) still lists the stale decision
    assert cli.main(["--db", url, "main-sync", str(work), "--to", to, "--out", str(out)]) == 0
    assert [i["decision_id"] for i in json.loads(out.read_text())["issues"]] == [pin.id]


def test_a_revert_brings_the_old_decision_back(world) -> None:
    work, store, _ = world
    to = _merge(work, "deps/bump-botocore")
    main_sync.sync(store, work, REPO, to, merged={2: "deps/bump-botocore"}, sender="Bmohmand")
    [(old, new)] = [
        (d.id, None) for d in store.list_decisions(REPO) if d.snippet == "botocore==1.29.0"
    ]
    _git(work, "revert", "-m", "1", "--no-edit", "HEAD")
    r = main_sync.sync(store, work, REPO, "main", sender="Bmohmand")
    assert old in r.reactivated
    d = store.get(old)
    assert d is not None and d.status == "pending"
    bumped = [d for d in store.list_decisions(REPO) if d.snippet == "botocore==1.31.0"]
    assert [d.status for d in bumped] == ["retired"]  # its line is gone again


def test_not_a_decision_survives_a_push_that_touches_its_file(world) -> None:
    """#75: a rejected decision's line is still there, so the sync must not call it a revert."""
    work, store, _ = world
    [fastapi] = [d for d in store.list_decisions(REPO) if d.snippet.startswith("fastapi==")]
    store.set_approval(fastapi.id, "NoahSabb", Approval.REJECTED)
    _git(work, "checkout", "-q", "main")
    req = work / "requirements.txt"
    req.write_text(req.read_text() + "# unrelated\n")
    _git(work, "commit", "-qam", "Unrelated edit to requirements.txt")

    r = main_sync.sync(store, work, REPO, "main", sender="Bmohmand")
    d = store.get(fastapi.id)
    assert d is not None and (d.status, d.approved_by) == ("retired", "NoahSabb")
    assert fastapi.id not in r.reactivated and fastapi.id not in r.recorded
    assert "decision.reactivated" not in {e.type for e in store.decision_events(fastapi.id)}


def test_not_a_decision_follows_its_line_through_renames(world) -> None:
    """A rename gives the line a new id; the rejection has to move with it, there and back."""
    work, store, _ = world

    def fastapi() -> dict[str, str]:
        ds = store.list_decisions(REPO)
        return {d.path: d.status for d in ds if d.snippet.startswith("fastapi==")}

    [first] = [d for d in store.list_decisions(REPO) if d.snippet.startswith("fastapi==")]
    store.set_approval(first.id, "NoahSabb", Approval.REJECTED)
    _git(work, "checkout", "-q", "main")
    _git(work, "mv", "requirements.txt", "requirements-prod.txt")
    _git(work, "commit", "-qm", "Rename the requirements file")
    r = main_sync.sync(store, work, REPO, "main", sender="Bmohmand")
    assert fastapi() == {"requirements.txt": "superseded", "requirements-prod.txt": "retired"}
    assert not r.reactivated

    req = work / "requirements-prod.txt"
    req.write_text(req.read_text() + "# unrelated\n")
    _git(work, "commit", "-qam", "Unrelated edit")
    r = main_sync.sync(store, work, REPO, "main", sender="Bmohmand")
    assert fastapi()["requirements-prod.txt"] == "retired" and not r.reactivated

    _git(work, "mv", "requirements-prod.txt", "requirements.txt")
    _git(work, "commit", "-qm", "Rename it back")
    r = main_sync.sync(store, work, REPO, "main", sender="Bmohmand")
    assert fastapi() == {"requirements.txt": "retired", "requirements-prod.txt": "superseded"}
    assert not r.reactivated and "pending" not in fastapi().values()


def test_editing_a_rejected_line_starts_a_fresh_pending_decision(world) -> None:
    """A rejection is about that line. A version bump is a new line (a new id), so it is asked
    about again; the rejected one stays retired (#98 review)."""
    work, store, _ = world
    [old] = [d for d in store.list_decisions(REPO) if d.snippet.startswith("fastapi==")]
    store.set_approval(old.id, "NoahSabb", Approval.REJECTED)
    _git(work, "checkout", "-q", "main")
    req = work / "requirements.txt"
    req.write_text(req.read_text().replace(old.snippet.strip(), "fastapi==0.116.0"))
    _git(work, "commit", "-qam", "Bump fastapi")

    r = main_sync.sync(store, work, REPO, "main", sender="Bmohmand")
    fastapi = {
        d.snippet.strip(): d
        for d in store.list_decisions(REPO)
        if d.snippet.startswith("fastapi==")
    }
    assert fastapi[old.snippet.strip()].status == "retired"
    new = fastapi["fastapi==0.116.0"]
    assert new.status == "pending" and new.approved_by is None
    assert new.id in r.recorded and old.id not in r.reactivated


def test_editing_only_the_comment_supersedes_instead_of_duplicating(world) -> None:
    work, store, _ = world
    client = work / "payments" / "client.py"
    text = client.read_text()
    client.write_text(text.replace("settlement windows", "settlement windows (EU too)"))
    _git(work, "commit", "-qam", "Note EU settlement")
    r = main_sync.sync(store, work, REPO, "main", sender="Bmohmand")
    [(old, new)] = r.superseded
    assert "settlement windows" in (store.get(old).snippet or "")  # type: ignore[union-attr]
    assert "(EU too)" in (store.get(new).snippet or "")  # type: ignore[union-attr]
    live = [
        d
        for d in store.list_decisions(REPO)
        if d.path == "payments/client.py"
        and d.kind.value == "tuning_constant"
        and d.status not in ("superseded", "retired")
    ]
    assert len(live) == 1  # the new RETRY_TIMEOUT_S only, not old and new side by side


def test_a_first_push_on_an_empty_store_records_everything(
    demo_repo: Path, tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setenv("DT_REPO_ID", REPO)
    url = f"sqlite:///{(tmp_path / 'e.db').as_posix()}"
    work = tmp_path / "w"
    subprocess.run(["git", "clone", "-q", str(demo_repo), str(work)], check=True)
    start = git.resolve(work, "main~1")
    # what the Action does on a push when the store is empty: scan the commit before, then sync
    assert cli.main(["--db", url, "scan", str(work), "--at", start, "--if-empty"]) == 0
    assert cli.main(["--db", url, "main-sync", str(work), "--to", "main", "--start", start]) == 0
    full = {d.snippet for d in pipeline.scan(work)}
    assert full <= {d.snippet for d in Store(url).list_decisions(REPO)}


def test_a_renamed_file_keeps_its_decisions_approval_and_assumptions(world) -> None:
    """#70: `git mv` used to leave the old decisions live with no anchor, next to pending copies."""
    work, store, pin = world
    store.set_approval(pin.id, "Bmohmand", Approval.APPROVED)
    _git(work, "checkout", "-q", "main")
    _git(work, "mv", "requirements.txt", "requirements-prod.txt")
    _git(work, "commit", "-q", "-m", "Rename the requirements file")
    r = main_sync.sync(store, work, REPO, git.resolve(work, "main"))  # no sender needed

    assert len(r.moved) == 3 and not r.retired and not r.superseded
    live = [d for d in store.list_decisions(REPO) if d.status not in ("superseded", "retired")]
    assert not [d for d in live if d.path == "requirements.txt"]
    [moved] = [d for d in live if d.snippet == "urllib3<2"]
    assert (moved.path, moved.status, moved.approved_by) == (
        "requirements-prod.txt",
        "approved",
        "Bmohmand",
    )
    assert {d.status for d in store.list_decisions(REPO) if d.id == pin.id} == {"superseded"}
    [a] = [a for a in store.list_assumptions() if a.statement == "botocore is below 1.31"]
    assert a.decision_id == moved.id and a.status == "approved"
    # PR #2's open STALE flag follows the decision
    assert {f.decision.id for f in store.list_flags(REPO, "open") if f.kind == "stale"} == {
        moved.id
    }
    assert "decision.moved" in {e.type for e in store.decision_events(moved.id)}

    # the done-when: a later botocore bump on the renamed file still makes the pin stale
    p = work / "requirements-prod.txt"
    p.write_text(p.read_text().replace("botocore==1.29.0", "botocore==1.31.0"))
    _git(work, "commit", "-qam", "Bump botocore")
    r = main_sync.sync(store, work, REPO, git.resolve(work, "main"), sender="Bmohmand")
    assert [s.decision.id for s in r.stale] == [moved.id]


def _live_pin(store: Store):
    [d] = [
        d
        for d in store.list_decisions(REPO)
        if d.snippet.startswith("urllib3") and d.status not in ("superseded", "retired")
    ]
    return d


def test_renaming_a_file_back_keeps_the_decision_whole(world) -> None:
    work, store, pin = world
    store.set_approval(pin.id, "Bmohmand", Approval.APPROVED)
    _git(work, "checkout", "-q", "main")
    for a, b in (
        ("requirements.txt", "requirements-prod.txt"),
        ("requirements-prod.txt", "requirements.txt"),
    ):
        _git(work, "mv", a, b)
        _git(work, "commit", "-q", "-m", f"Rename {a}")
        r = main_sync.sync(store, work, REPO, git.resolve(work, "main"), sender="Bmohmand")
        assert r.moved and not r.retired and not r.reactivated
    live = _live_pin(store)
    assert (live.id, live.path, live.status, live.approved_by) == (
        pin.id,
        "requirements.txt",
        "approved",
        "Bmohmand",
    )
    [a] = [a for a in store.list_assumptions() if a.statement == "botocore is below 1.31"]
    assert a.decision_id == pin.id


def test_a_rename_that_also_changes_the_pin_supersedes_it(world) -> None:
    work, store, pin = world
    _git(work, "checkout", "-q", "main")
    _git(work, "mv", "requirements.txt", "requirements-prod.txt")
    p = work / "requirements-prod.txt"
    p.write_text(p.read_text().replace("urllib3<2", "urllib3<2.1"))
    _git(work, "commit", "-qam", "Rename and loosen the pin")
    r = main_sync.sync(store, work, REPO, git.resolve(work, "main"), sender="Bmohmand")
    new = _live_pin(store)
    assert (pin.id, new.id) in r.superseded and pin.id not in r.retired
    assert new.path == "requirements-prod.txt"


def test_a_stale_decision_keeps_its_issue_when_its_file_is_renamed(world) -> None:
    work, store, pin = world
    _git(work, "checkout", "-q", "main")
    (work / "requirements.txt").write_text(
        (work / "requirements.txt").read_text().replace("botocore==1.29.0", "botocore==1.31.0")
    )
    _git(work, "commit", "-qam", "Bump botocore")
    r = main_sync.sync(store, work, REPO, git.resolve(work, "main"), sender="Bmohmand")
    assert [s.decision.id for s in r.stale] == [pin.id]
    _git(work, "mv", "requirements.txt", "requirements-prod.txt")
    _git(work, "commit", "-q", "-m", "Rename")
    main_sync.sync(store, work, REPO, git.resolve(work, "main"), sender="Bmohmand")
    moved = _live_pin(store)
    assert moved.status == "stale"
    assert [i.decision.id for i in main_sync.stale_items(store, REPO)] == [moved.id]


def test_a_deleted_file_retires_its_decisions(world) -> None:
    work, store, pin = world
    _git(work, "checkout", "-q", "main")
    _git(work, "rm", "-q", "requirements.txt")
    _git(work, "commit", "-q", "-m", "Drop requirements.txt")
    r = main_sync.sync(store, work, REPO, git.resolve(work, "main"), sender="Bmohmand")
    assert pin.id in r.retired and not r.moved


def test_lines_added_above_the_pins_move_their_line_numbers(world) -> None:
    work, store, pin = world
    before = {d.id: d.line for d in store.list_decisions(REPO) if d.path == "requirements.txt"}
    _git(work, "checkout", "-q", "main")
    req = work / "requirements.txt"
    req.write_text("# web\n# and the rest\n" + req.read_text())
    _git(work, "commit", "-qam", "Add a header to requirements.txt")

    result = main_sync.sync(store, work, REPO, "main", sender="NoahSabb")
    after = {d.id: d.line for d in store.list_decisions(REPO) if d.path == "requirements.txt"}
    assert after == {i: n + 2 for i, n in before.items()} and len(before) >= 2
    assert sorted(result.relined) == sorted(before)
    assert not (result.recorded or result.superseded or result.retired or result.stale)
    moved = [e for e in store.events(REPO) if e.type == "main.lines"]
    assert len(moved) == 1 and moved[0].payload == {"to": result.to, "lines": after}
    d = store.get(pin.id)
    assert d is not None and (d.status, d.snippet) == (pin.status, pin.snippet)
    # nothing moved since: no second event
    assert main_sync.sync(store, work, REPO, "main", sender="NoahSabb").relined == []
    assert len([e for e in store.events(REPO) if e.type == "main.lines"]) == 1


def test_a_moved_decision_keeps_its_anchor_check(world) -> None:
    """#105: the check of a renamed file's decision was validated at an origin commit where
    the new path didn't exist yet, so it was dropped. It now moves with the decision."""
    work, store, pin = world
    _git(work, "checkout", "-q", "main")
    _git(work, "mv", "requirements.txt", "requirements-prod.txt")
    _git(work, "commit", "-q", "-m", "Rename the requirements file")
    main_sync.sync(store, work, REPO, git.resolve(work, "main"))
    moved = _live_pin(store)
    assert moved.path == "requirements-prod.txt"
    assert moved.check is not None and moved.check.path == "requirements-prod.txt"
    assert pin.check is not None and moved.check.params == pin.check.params
    [ev] = [e for e in store.decision_events(moved.id) if e.type == "decision.moved"]
    assert ev.payload["check"]["path"] == "requirements-prod.txt"

    # a PR that loosens the pin on the new path is told it undoes the decision
    _git(work, "checkout", "-q", "-b", "loosen", "main")
    p = work / "requirements-prod.txt"
    p.write_text(p.read_text().replace("urllib3<2", "urllib3<3"))
    _git(work, "commit", "-qam", "Loosen urllib3")
    report = pipeline.check_pr(work, store.list_decisions(REPO), "main", "loosen")
    assert moved.id in {f.decision.id for f in report.broken}

    # and a new edge to the moved decision is accepted
    params = cli.resolve_decision_check(store, REPO, moved.id)
    assert params["decision_id"] == moved.id


def test_a_moved_check_that_fails_on_the_renamed_file_is_not_kept(world) -> None:
    """#114 review: the carried check is validated at the move commit (hard rule 4). Here the
    same commit adds `urllib3>=1.26` above the pin, so the moved check (which reads the first
    urllib3 line) fails there and must not be carried, or a later unrelated PR gets a false
    UNDO."""
    work, store, pin = world
    _git(work, "checkout", "-q", "main")
    _git(work, "mv", "requirements.txt", "requirements-prod.txt")
    p = work / "requirements-prod.txt"
    p.write_text("urllib3>=1.26\n" + p.read_text())
    _git(work, "commit", "-qam", "Rename and add a floor")
    r = main_sync.sync(store, work, REPO, git.resolve(work, "main"), sender="Bmohmand")
    [moved] = [
        d
        for d in store.list_decisions(REPO)
        if d.snippet == "urllib3<2" and d.status not in ("superseded", "retired")
    ]
    assert (pin.id, moved.id) in r.moved and moved.check is None
    [ev] = [e for e in store.decision_events(moved.id) if e.type == "decision.moved"]
    assert ev.payload["check"] is None

    # an unrelated PR on the renamed file is not told it undoes the pin
    _git(work, "checkout", "-q", "-b", "unrelated", "main")
    p.write_text(p.read_text() + "requests==2.31.0\n")
    _git(work, "commit", "-qam", "Add requests")
    report = pipeline.check_pr(work, store.list_decisions(REPO), "main", "unrelated")
    assert moved.id not in {f.decision.id for f in report.broken}
