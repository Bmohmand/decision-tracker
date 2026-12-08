"""Store on the spec 01 tables: alpha Decisions round-trip through the spec columns."""

from pathlib import Path

from sqlalchemy import inspect

from decision_tracker.models import Approval, Check, CheckType, Decision, DecisionKind, Level
from decision_tracker.store import Store


def _decision() -> Decision:
    return Decision(
        id="abc123",
        kind=DecisionKind.VERSION_PIN,
        path="requirements.txt",
        line=3,
        snippet="urllib3<2",
        symbol=None,
        level=Level.REPO,
        reason="botocore 1.29 breaks on urllib3 2.0",
        reason_source="commit 064c8c2",
        commit="064c8c2" + "0" * 33,
        origin="Alice Chen",
        check=Check(
            type=CheckType.VERSION_CONSTRAINT,
            path="requirements.txt",
            params={"package": "urllib3", "spec": "<2"},
            description="urllib3 stays <2",
        ),
    )


def test_round_trip_and_spec_tables_only(tmp_path: Path) -> None:
    url = f"sqlite:///{(tmp_path / 's.db').as_posix()}"
    store = Store(url)
    store.upsert_decisions("demo", [_decision()])
    assert store.list_decisions("demo") == [_decision()]
    assert store.list_decisions("other") == []
    assert "data" not in {c["name"] for c in inspect(store.engine).get_columns("decisions")}


def test_approval_survives_rescan_and_rejected_round_trips(tmp_path: Path) -> None:
    store = Store(f"sqlite:///{(tmp_path / 's.db').as_posix()}")
    store.upsert_decisions("demo", [_decision()])
    store.set_approval("abc123", "Bmohmand", Approval.REJECTED)
    store.upsert_decisions("demo", [_decision()])  # rescan
    d = store.get("abc123")
    assert d is not None
    assert (d.approval, d.approved_by) == (Approval.REJECTED, "Bmohmand")
    [event] = store.events("demo")
    assert (event.type, event.actor_login) == ("decision.approval", "Bmohmand")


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
    assert store.events("demo") == [] and store.list_assumptions() == []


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
