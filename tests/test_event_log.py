"""The append-only event log: every write lands there first (hard rule 3)."""

from pathlib import Path

from decision_tracker.models import Approval, Decision, DecisionKind, Level
from decision_tracker.store import Store


def _decision() -> Decision:
    return Decision(
        id="abc123",
        kind=DecisionKind.VERSION_PIN,
        path="requirements.txt",
        line=3,
        snippet="urllib3<2",
        level=Level.REPO,
    )


def test_event_log_is_append_only_and_per_repo(tmp_path: Path) -> None:
    store = Store(f"sqlite:///{(tmp_path / 's.db').as_posix()}")
    first = store.append_event("acme/a", "scan", {"found": 1})
    second = store.append_event("acme/a", "pull_request", {"number": 7})
    store.append_event("acme/b", "scan", {"found": 0})
    assert second > first
    assert [(e.id, e.type, e.payload) for e in store.events("acme/a")] == [
        (first, "scan", {"found": 1}),
        (second, "pull_request", {"number": 7}),
    ]
    assert store.events("acme/none") == []


def test_writes_to_a_missing_decision_leave_no_event(tmp_path: Path) -> None:
    store = Store(f"sqlite:///{(tmp_path / 's.db').as_posix()}")
    store.upsert_decisions("demo", [_decision()])
    assert store.set_approval("nope", "NoahSabb", Approval.APPROVED) is None
    before = len(store.events("demo"))
    pinned = store.add_assumption(
        "nope",
        "botocore is below 1.31",
        check_type=None,
        check_params=None,
        reads=None,
        provenance="human",
        status="approved",
        actor_login="NoahSabb",
        commit=None,
        value=None,
        detail=None,
    )
    assert pinned is None
    assert len(store.events("demo")) == before and store.list_assumptions() == []


def test_assumption_event_carries_what_the_projection_shows(tmp_path: Path) -> None:
    store = Store(f"sqlite:///{(tmp_path / 's.db').as_posix()}")
    store.upsert_decisions("demo", [_decision()])
    a = store.add_assumption(
        "abc123",
        "botocore is below 1.31",
        check_type="dependency",
        check_params={"package": "botocore", "specifier": "<1.31"},
        reads=["requirements*.txt"],
        provenance="agent",
        status="pending",
        actor_login="claude-noah",
        commit="f" * 40,
        value="true",
        detail="botocore declared ==1.29.0",
    )
    assert a is not None
    assert (a.status, a.approved_by, a.value) == ("pending", None, "true")  # pending: no approver
    [event] = store.events("demo")
    assert (event.type, event.actor_login) == ("assumption.pinned", "claude-noah")
    for key in ("statement", "check_type", "check_params", "reads", "provenance", "status"):
        assert event.payload[key] == getattr(a, key), key
    assert store.list_assumptions("abc123") == [a]
