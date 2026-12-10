"""Spec 03 slice 5: how a `decision` edge reads in the PR comment and the stale issue, the
"also relies on this" list, and `dependents` on `GET /decisions/{id}` (spec 03 test 3)."""

import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event

from decision_tracker import api, cli, main_sync, pipeline
from decision_tracker import assumption_checks as ac
from decision_tracker.models import Assumption, Decision, DecisionKind, PRReport, StaleFlag
from decision_tracker.store import Store

REPO = "acme/payments"
PR_BRANCH = "agent/shorter-timeout"
World = tuple[Path, Store, Decision, Decision, Decision]


def _git(repo: Path, *args: str) -> None:
    who = ["-c", "user.name=Dana Reyes", "-c", "user.email=dana@example.com"]
    subprocess.run(["git", "-C", str(repo), *who, *args], check=True, capture_output=True)


def _commit(repo: Path, message: str, files: dict[str, str]) -> None:
    for path, text in files.items():
        (repo / path).write_text(text, encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", message)


def _pin(store: Store, a: Decision, b: Decision, status: str = "approved") -> Assumption:
    """The edge "a relies on b", saved the way the entry points save it."""
    kind, params = cli.pinned_check(store, REPO, a.id, f"decision:{b.id}")
    saved = store.add_assumption(
        a.id,
        f"relies on {b.snippet}",
        check_type=kind.value,
        check_params=params,
        reads=ac.reads(kind, params),
        provenance="human" if status == "approved" else "agent",
        status=status,
        actor_login="NoahSabb" if status == "approved" else None,
        commit=None,
        value="true",
        detail=None,
    )
    assert saved is not None
    return saved


@pytest.fixture
def world(demo_repo: Path, tmp_path: Path) -> World:
    """A clone with a scratch commit: MAX_RETRIES (C) relies on RETRY_BACKOFF (A), which
    relies on TIMEOUT (B). A PR branch changes TIMEOUT."""
    work = tmp_path / "work"
    subprocess.run(["git", "clone", "-q", str(demo_repo), str(work)], check=True)
    client = (work / "payments/client.py").read_text(encoding="utf-8")
    _commit(
        work,
        "Add a retry backoff tuned to the gateway timeout",
        {
            "payments/config.py": "TIMEOUT = 30\n",
            "payments/retry.py": "MAX_RETRIES = 4\n",
            "payments/client.py": client.replace(
                "RETRY_TIMEOUT_S", "RETRY_BACKOFF = 2.5\nRETRY_TIMEOUT_S", 1
            ),
        },
    )
    store = Store(f"sqlite:///{(tmp_path / 'e.db').as_posix()}")
    store.upsert_decisions(REPO, pipeline.scan(work))
    main_sync.sync(store, work, REPO, "main")
    _git(work, "checkout", "-q", "-b", PR_BRANCH)
    _commit(work, "Fail fast on the gateway", {"payments/config.py": "TIMEOUT = 5\n"})
    _git(work, "checkout", "-q", "main")
    by_snippet = {d.snippet: d for d in store.list_decisions(REPO)}
    a, b, c = (by_snippet[s] for s in ("RETRY_BACKOFF = 2.5", "TIMEOUT = 30", "MAX_RETRIES = 4"))
    _pin(store, a, b)
    _pin(store, c, a)
    return work, store, a, b, c


DEPENDS = "depends on `TIMEOUT = 30` (`payments/config.py:1`), which "
ALSO = "    - `MAX_RETRIES = 4` (`payments/retry.py:1`)"


def test_a_third_decision_is_listed_under_also_relies_on_this_and_not_flagged(world: World) -> None:
    work, store, a, b, c = world
    report = pipeline.check_pr(
        work, store.list_decisions(REPO), "main", PR_BRANCH, store.list_assumptions()
    )
    assert [f.decision.id for f in report.broken] == [b.id]
    assert [s.decision.id for s in report.stale] == [a.id]  # C is context, not a flag
    comment = pipeline.render_comment(report).splitlines()
    assert f"    - {DEPENDS}this PR changes" in comment
    at = comment.index("    - also relies on this (listed for context, not flagged):")
    assert comment[at + 1] == "    " + ALSO
    assert not any(line.startswith("    - now:") for line in comment)  # no raw anchor detail
    assert sum("MAX_RETRIES" in line for line in comment) == 1

    # merged by a known login: B is superseded by the new TIMEOUT line, and the issue says so
    _git(work, "merge", "-q", "--no-ff", "-m", f"Merge {PR_BRANCH}", PR_BRANCH)
    result = main_sync.sync(store, work, REPO, "main", merged={7: PR_BRANCH}, sender="NoahSabb")
    [item] = result.stale
    assert item.decision.id == a.id and [d.id for d in item.dependents] == [c.id]
    body = main_sync.issue_body(item, REPO).splitlines()
    assert f"    - {DEPENDS}was superseded by `TIMEOUT = 5` (`payments/config.py:1`)" in body
    at = body.index("- **Also relies on this** (listed for context, not flagged):")
    assert body[at + 1] == ALSO and not any(line.startswith("    - now:") for line in body)
    still_c = store.get(c.id)
    assert still_c is not None and still_c.status != "stale"
    # the Action builds the same issue from the store on a later run
    [again] = main_sync.stale_items(store, REPO)
    assert main_sync.issue_body(again, REPO).splitlines() == body


def test_the_issue_says_what_happened_to_the_other_decision_on_main(world: World) -> None:
    work, store, a, b, _ = world
    _commit(work, "Fail fast on the gateway", {"payments/config.py": "TIMEOUT = 5\n"})
    # no login came with the push, so nothing answers for B: it only changed
    [item] = main_sync.sync(store, work, REPO, "main").stale
    assert f"    - {DEPENDS}changed on main" in main_sync.issue_body(item, REPO).splitlines()
    store.resolve(b.id, "retire", "NoahSabb")
    [item] = main_sync.stale_items(store, REPO)
    assert f"    - {DEPENDS}was retired on main" in main_sync.issue_body(item, REPO).splitlines()


def _decision(n: int, snippet: str = "", status: str = "approved") -> Decision:
    return Decision.model_validate(
        {
            "id": f"d{n}",
            "kind": DecisionKind.TUNING_CONSTANT,
            "path": f"m{n}.py",
            "line": n,
            "snippet": snippet or f"LIMIT_{n} = {n}",
            "status": status,
        }
    )


def _edge(n: int, a: int, b: int, status: str = "approved", kind: str = "decision") -> Assumption:
    return Assumption.model_validate(
        {
            "id": n,
            "decision_id": f"d{a}",
            "statement": f"d{a} relies on d{b}",
            "check_type": kind,
            "check_params": {"decision_id": f"d{b}", "anchor": {}},
            "provenance": "human",
            "status": status,
        }
    )


def _listed(start: int, decisions: list[Decision], edges: list[Assumption]) -> list[str]:
    by_id = {d.id: d for d in decisions}
    return [d.id for _, d in pipeline.dependents(f"d{start}", by_id, edges)]


def test_also_relies_stops_at_two_hops_ten_entries_and_cycles() -> None:
    chain = [_decision(n) for n in range(4)]
    # d3 -> d2 -> d1 -> d0: two hops from d0 reach d1 and d2, nearest first, not d3
    assert _listed(0, chain, [_edge(1, 3, 2), _edge(2, 2, 1), _edge(3, 1, 0)]) == ["d1", "d2"]
    # a cycle ends: every decision once, never the one that is flagged
    loop = [_edge(1, 1, 0), _edge(2, 0, 1), _edge(3, 2, 1), _edge(4, 1, 2), _edge(5, 0, 0)]
    assert _listed(0, chain, loop) == ["d1", "d2"]
    many = [_decision(n) for n in range(14)]
    direct = [_edge(n, n, 0) for n in range(1, 13)]
    assert _listed(0, many, [*direct, _edge(20, 13, 1)]) == [f"d{n}" for n in range(1, 11)]
    # only approved edges of live decisions count, and only `decision` checks are edges
    others = [_decision(0), _decision(1), _decision(2, status="retired"), _decision(3)]
    quiet = [_edge(1, 1, 0, status="pending"), _edge(2, 2, 0), _edge(3, 3, 0, kind="symbol")]
    assert _listed(0, others, [*quiet, _edge(4, 9, 0)]) == []
    assert pipeline.edge_target(_edge(1, 1, 0).model_copy(update={"check_params": {}})) is None
    odd = _edge(1, 1, 0).model_copy(update={"check_params": {"decision_id": 7}})
    assert pipeline.edge_target(odd) is None


def test_repo_text_in_the_edge_wording_is_escaped() -> None:
    hostile = "LIMIT = 1  # `x` @everyone <img src=x>"
    a, b, c = _decision(1), _decision(2, hostile), _decision(3, hostile)
    edge = _edge(1, 1, 2)
    flag = StaleFlag(
        decision=a, assumption=edge, before="b", after="n", depends_on=b, dependents=[c]
    )
    report = PRReport(
        base="main", head="pr", changed_files=[], in_scope=[a], broken=[], new_decisions=[]
    )
    report.stale.append(flag)
    item = main_sync.StaleItem(a, edge, "b", "n", depends_on=b, replaced_by=c, dependents=[c])
    span = pipeline.code_span(hostile)
    assert span.startswith("``") and pipeline.decision_ref(b) == f"{span} (`m2.py:2`)"
    for text in (pipeline.render_comment(report), main_sync.issue_body(item, REPO)):
        # every copy of the hostile line sits inside a code span, so nothing in it is live
        assert text.count(hostile) == text.count(span) >= 2


def test_decision_detail_lists_its_dependents(world: World) -> None:
    _, store, a, b, c = world
    pending = _pin(store, c, b, status="pending")
    pin = next(d for d in store.list_decisions(REPO) if d.snippet == "urllib3<2")
    _pin(store, pin, b)
    store.resolve(pin.id, "retire", "NoahSabb")  # a closed decision relies on nothing
    api.set_store(store)
    client = TestClient(api.app)
    [edge] = store.list_assumptions(a.id)
    assert client.get(f"/decisions/{b.id}").json()["dependents"] == [
        {
            "assumption_id": edge.id,
            "decision_id": a.id,
            "snippet": "RETRY_BACKOFF = 2.5",
            "path": "payments/client.py",
            "status": "approved",
        },
        {
            "assumption_id": pending.id,
            "decision_id": c.id,
            "snippet": "MAX_RETRIES = 4",
            "path": "payments/retry.py",
            "status": "pending",
        },
    ]
    # one hop only: C relies on A, not on B's dependents' dependents
    assert [d["decision_id"] for d in client.get(f"/decisions/{a.id}").json()["dependents"]] == [
        c.id
    ]
    assert client.get(f"/decisions/{c.id}").json()["dependents"] == []


def _queries(store: Store, client: TestClient, decision_id: str) -> int:
    seen: list[str] = []

    def count(conn, cursor, statement, parameters, context, executemany) -> None:
        seen.append(statement)

    event.listen(store.engine, "before_cursor_execute", count)
    try:
        assert client.get(f"/decisions/{decision_id}").status_code == 200
    finally:
        event.remove(store.engine, "before_cursor_execute", count)
    return len(seen)


def test_dependents_stay_in_the_repo_and_cost_one_query(world: World) -> None:
    _, store, a, b, c = world
    # a row no entry point would write: another repo's decision pointing at B
    foreign = c.model_copy(update={"id": "feedfacecafe", "snippet": "SECRET_LIMIT = 9"})
    store.upsert_decisions("other/repo", [foreign])
    assert b.check is not None
    params = {"decision_id": b.id, "anchor": b.check.model_dump(mode="json")}
    leaked = store.add_assumption(
        foreign.id,
        "relies on their timeout",
        check_type="decision",
        check_params=params,
        reads=[b.path],
        provenance="human",
        status="approved",
        actor_login="someone",
        commit=None,
        value=None,
        detail=None,
    )
    assert leaked is not None
    api.set_store(store)
    client = TestClient(api.app)
    assert [d["decision_id"] for d in client.get(f"/decisions/{b.id}").json()["dependents"]] == [
        a.id
    ]
    assert store.dependents_of(foreign.id) == [] and store.dependents_of("nope") == []

    # the page costs the same however many assumptions the store holds
    before = _queries(store, client, b.id)
    for n in range(25):
        store.add_assumption(
            c.id,
            f"prose only {n}",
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
    assert _queries(store, client, b.id) == before


def test_a_multi_line_snippet_or_path_stays_on_one_line() -> None:
    assert pipeline.code_span("X = 1\n- **UNDO** fake\r\n  ## heading") == (
        "`X = 1 - **UNDO** fake ## heading`"
    )
    b = _decision(2, "LIMIT = 1\n\n### decision-tracker").model_copy(update={"path": "a\nb.py"})
    assert pipeline.decision_ref(b) == "`LIMIT = 1 ### decision-tracker` (`a b.py:2`)"
