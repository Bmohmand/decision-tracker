"""Spec 03 slice 6: a rename on main re-points the `decision` edges at the moved decision
(spec 03 section 3, test 5). Supersede and retire leave them where they are."""

import subprocess
from pathlib import Path

import pytest

from decision_tracker import assumption_checks as ac
from decision_tracker import cli, git, main_sync, pipeline
from decision_tracker.models import Assumption, Decision
from decision_tracker.store import Store

REPO = "acme/payments"
OLD, NEW = "payments/config.py", "payments/settings.py"
World = tuple[Path, Store, Decision, Decision]


def _git(repo: Path, *args: str) -> None:
    who = ["-c", "user.name=Dana Reyes", "-c", "user.email=dana@example.com"]
    subprocess.run(["git", "-C", str(repo), *who, *args], check=True, capture_output=True)


def _commit(repo: Path, message: str, files: dict[str, str]) -> None:
    for path, text in files.items():
        (repo / path).write_text(text, encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", message)


def _sync(store: Store, work: Path, sender: str | None = None) -> main_sync.SyncResult:
    return main_sync.sync(store, work, REPO, git.resolve(work, "main"), sender=sender)


@pytest.fixture
def world(demo_repo: Path, tmp_path: Path) -> World:
    """A clone with a scratch commit adding TIMEOUT (B) and RETRY_BACKOFF (A), synced, and
    the approved edge "A relies on B"."""
    work = tmp_path / "work"
    subprocess.run(["git", "clone", "-q", str(demo_repo), str(work)], check=True)
    client = (work / "payments/client.py").read_text(encoding="utf-8")
    _commit(
        work,
        "Add a retry backoff tuned to the gateway timeout",
        {
            OLD: "TIMEOUT = 30\n",
            "payments/client.py": client.replace(
                "RETRY_TIMEOUT_S", "RETRY_BACKOFF = 2.5\nRETRY_TIMEOUT_S", 1
            ),
        },
    )
    store = Store(f"sqlite:///{(tmp_path / 'e.db').as_posix()}")
    store.upsert_decisions(REPO, pipeline.scan(work))
    by_snippet = {d.snippet: d for d in store.list_decisions(REPO)}
    a, b = by_snippet["RETRY_BACKOFF = 2.5"], by_snippet["TIMEOUT = 30"]
    kind, params = cli.pinned_check(store, REPO, a.id, f"decision:{b.id}")
    store.add_assumption(
        a.id,
        "relies on the timeout",
        check_type=kind.value,
        check_params=params,
        reads=ac.reads(kind, params),
        provenance="human",
        status="approved",
        actor_login="NoahSabb",
        commit=None,
        value=None,
        detail=None,
    )
    _sync(store, work)
    return work, store, a, b


def _edge(store: Store, a: Decision) -> Assumption:
    [edge] = store.list_assumptions(a.id)
    assert edge.check_params is not None
    return edge


def _live(store: Store, snippet: str) -> Decision:
    [d] = [
        d
        for d in store.list_decisions(REPO)
        if d.snippet == snippet and d.status not in ("superseded", "retired")
    ]
    return d


def _retargets(store: Store) -> list[tuple[str | None, dict[str, object]]]:
    events = store.events(REPO)
    return [(e.actor_login, e.payload) for e in events if e.type == "assumption.retargeted"]


def test_a_rename_retargets_the_edge_and_a_later_change_still_flags(world: World) -> None:
    work, store, a, b = world
    before = _edge(store, a)
    _git(work, "mv", OLD, NEW)
    _git(work, "commit", "-q", "-m", "Rename config to settings")
    r = _sync(store, work)  # bookkeeping: no login needed
    moved = _live(store, "TIMEOUT = 30")
    assert (b.id, moved.id) in r.moved and moved.path == NEW
    # a pure rename is not a change to B: A is not stale
    still = store.get(a.id)
    assert r.stale == [] and still is not None and still.status != "stale"

    # read back from the database: the rewritten JSON columns were saved
    edge = _edge(store, a)
    assert edge.check_params == {
        "decision_id": moved.id,
        "anchor": {**before.check_params["anchor"], "path": NEW},
    }
    assert edge.reads == [NEW] and edge.decision_id == a.id
    assert (edge.status, edge.value) == ("approved", "true")
    assert _retargets(store) == [(None, {"assumption_id": edge.id, "from": b.id, "to": moved.id})]
    # the event comes first (hard rule 3), in the move's transaction
    types = [e.type for e in store.events(REPO)]
    assert types.index("decision.moved") < types.index("assumption.retargeted")

    # test 5: a later change to TIMEOUT on the new path still flags A
    _commit(work, "Fail fast on the gateway", {NEW: "TIMEOUT = 5\n"})
    r = _sync(store, work, sender="NoahSabb")
    assert [s.decision.id for s in r.stale] == [a.id]
    [item] = r.stale
    assert (item.before, item.after) == ("TIMEOUT still 30", "TIMEOUT changed from 30 to 5")
    # B was answered by that push, which does not re-point the edge (a human decides)
    assert moved.id in [*r.retired, *(old for old, _ in r.superseded)]
    assert _edge(store, a).check_params == edge.check_params and len(_retargets(store)) == 1
    assert f"depends on `TIMEOUT = 30` (`{NEW}:1`), which was" in main_sync.issue_body(item, REPO)


def test_renaming_there_and_back_puts_the_edge_back(world: World) -> None:
    work, store, a, b = world
    original = _edge(store, a)
    for src, dst in ((OLD, NEW), (NEW, OLD)):
        _git(work, "mv", src, dst)
        _git(work, "commit", "-q", "-m", f"Rename {src}")
        r = _sync(store, work, sender="NoahSabb")
        assert r.moved and not r.stale and not r.retired and not r.reactivated
    edge = _edge(store, a)
    assert (edge.check_params, edge.reads) == (original.check_params, [OLD])
    assert _live(store, "TIMEOUT = 30").id == b.id
    assert [p["to"] for _, p in _retargets(store)] == [_retargets(store)[1][1]["from"], b.id]
    _commit(work, "Fail fast on the gateway", {OLD: "TIMEOUT = 5\n"})
    assert [s.decision.id for s in _sync(store, work, sender="NoahSabb").stale] == [a.id]


def test_renamed_and_changed_in_one_push_makes_the_dependent_stale(world: World) -> None:
    work, store, a, b = world
    original = _edge(store, a)
    # enough unchanged lines around the constant for git to see the next commit as a rename
    rest = "".join(f"# gateway setting {n}: see the runbook\n" for n in range(8))
    _commit(work, "Document the config", {OLD: "TIMEOUT = 30\n" + rest})
    assert not _sync(store, work).stale
    _git(work, "mv", OLD, NEW)
    _commit(work, "Move the config and fail fast", {NEW: "TIMEOUT = 5\n" + rest})
    assert git.renames(work, "HEAD~1", "HEAD") == {OLD: NEW}
    r = _sync(store, work, sender="NoahSabb")
    # not the same line any more, so not a move: B is answered and A goes stale as usual
    assert not r.moved and [s.decision.id for s in r.stale] == [a.id]
    assert _retargets(store) == [] and _edge(store, a).check_params == original.check_params
    # the acceptance criterion: a supersede of B leaves A's edge on B
    assert r.superseded == [(b.id, _live(store, "TIMEOUT = 5").id)]
    body = main_sync.issue_body(r.stale[0], REPO)
    assert f"which was superseded by `TIMEOUT = 5` (`{NEW}:1`)" in body


def test_only_edges_at_the_moved_decision_are_rewritten(world: World) -> None:
    work, store, a, b = world
    pin = _live(store, "urllib3<2")
    kind, params = cli.pinned_check(store, REPO, pin.id, f"decision:{a.id}")
    other = store.add_assumption(
        pin.id,
        "relies on the backoff",
        check_type=kind.value,
        check_params=params,
        reads=ac.reads(kind, params),
        provenance="agent",
        status="pending",
        actor_login=None,
        commit=None,
        value=None,
        detail=None,
    )
    assert other is not None
    _git(work, "mv", OLD, NEW)
    _git(work, "commit", "-q", "-m", "Rename config to settings")
    _sync(store, work)
    [kept] = store.list_assumptions(pin.id)
    assert (kept.check_params, kept.reads) == (params, ["payments/client.py"])
    assert [p["assumption_id"] for _, p in _retargets(store)] == [_edge(store, a).id]
    # a pending edge at a moved decision is re-pointed too, and a move onto itself is nothing
    assert store.move_decision(a.id, b.id, "c0ffee")
    [pending] = store.list_assumptions(pin.id)
    assert pending.check_params is not None and pending.check_params["decision_id"] == b.id
    assert not store.move_decision(a.id, a.id, "c0ffee")
