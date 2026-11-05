"""End-to-end on the scripted demo repo: scan main, then check the agent's cleanup branch."""

from pathlib import Path

from decision_tracker import pipeline
from decision_tracker.models import CheckType, DecisionKind


def _by_kind(ds, kind):
    return [d for d in ds if d.kind is kind]


def test_scan_finds_decisions_with_reasons_and_checks(demo_repo: Path):
    ds = pipeline.scan(demo_repo)
    (pin,) = [d for d in ds if d.snippet == "urllib3<2"]
    assert pin.reason and "botocore" in pin.reason
    assert pin.reason_source and pin.reason_source.startswith("commit")
    assert pin.origin == "Alice Chen"
    assert pin.check and pin.check.type is CheckType.VERSION_CONSTRAINT

    (timeout,) = _by_kind(ds, DecisionKind.TUNING_CONSTANT)
    assert timeout.reason_source == "inline comment" and "p99" in (timeout.reason or "")
    assert timeout.origin == "Bob Okafor"

    (skip,) = _by_kind(ds, DecisionKind.SKIPPED_TEST)
    assert skip.symbol == "test_refund_roundtrip"
    assert "EP-2231" in (skip.reason or "")

    (hack,) = [d for d in _by_kind(ds, DecisionKind.MARKER_COMMENT) if "HACK" in d.snippet]
    assert hack.symbol == "refund"

    # success-metric style numbers for the demo repo
    assert sum(1 for d in ds if d.reason) / len(ds) >= 0.6
    assert sum(1 for d in ds if d.check) / len(ds) >= 0.4


def test_pr_check_flags_undone_decisions(demo_repo: Path, tmp_path: Path):
    from decision_tracker.store import Store

    store = Store(f"sqlite:///{tmp_path / 'd.db'}")
    store.upsert_decisions("demo", pipeline.scan(demo_repo))
    known = store.list_decisions("demo")

    report = pipeline.check_pr(demo_repo, known, "main", "agent/dependency-cleanup")
    broken = {f.decision.snippet: f.result.detail for f in report.broken}
    assert "urllib3<2" in broken and "==2.2.3" in broken["urllib3<2"]
    assert any("RETRY_TIMEOUT_S" in s for s in broken)
    # untouched decisions in other files are out of scope
    assert not any(f.decision.path.startswith("tests/") for f in report.broken)
    # the PR adds a new suppression + constant to approve
    assert any("MAX_BATCH_SIZE" in d.snippet for d in report.new_decisions)

    comment = pipeline.render_comment(report)
    assert "botocore" in comment and "new decision" in comment


def test_check_rejected_if_it_fails_at_origin(demo_repo: Path):
    from decision_tracker.checks import build_and_validate
    from decision_tracker.models import Decision

    d = Decision(
        id="x",
        kind=DecisionKind.VERSION_PIN,
        path="requirements.txt",
        line=1,
        snippet="urllib3<1.20",
        commit="HEAD",
    )
    assert build_and_validate(demo_repo, d) is None


def test_tree_counts():
    from decision_tracker.models import Decision

    ds = [
        Decision(id=str(i), kind=DecisionKind.MARKER_COMMENT, path=p, line=1, snippet=str(i))
        for i, p in enumerate(["a/b.py", "a/c.py", "d.py"])
    ]
    t = pipeline.build_tree(ds)
    assert t["count"] == 3 and t["children"]["a"]["count"] == 2


def test_approval_survives_rescan(demo_repo: Path, tmp_path: Path):
    from decision_tracker.models import Approval
    from decision_tracker.store import Store

    store = Store(f"sqlite:///{tmp_path / 'd.db'}")
    ds = pipeline.scan(demo_repo)
    store.upsert_decisions("demo", ds)
    store.set_approval(ds[0].id, "bmohmand", Approval.APPROVED)
    store.upsert_decisions("demo", pipeline.scan(demo_repo))
    got = store.get(ds[0].id)
    assert got and got.approval is Approval.APPROVED and got.approved_by == "bmohmand"
    assert any(e.type == "decision.approval" for e in store.events("demo"))
