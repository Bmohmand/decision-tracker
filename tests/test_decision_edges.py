"""`decision` edges from `/assume` and MCP, and the edge end to end (spec 03 tests 1 and 2)."""

import json
import subprocess
from pathlib import Path

import pytest

from decision_tracker import cli, commands, git, main_sync, pipeline
from decision_tracker.models import Decision
from decision_tracker.store import Store

REPO = "acme/payments"
PR_BRANCH = "agent/shorter-timeout"


def _git(repo: Path, *args: str) -> None:
    who = ["-c", "user.name=Dana Reyes", "-c", "user.email=dana@example.com"]
    subprocess.run(["git", "-C", str(repo), *who, *args], check=True, capture_output=True)


def _commit(repo: Path, message: str, files: dict[str, str]) -> None:
    for path, text in files.items():
        (repo / path).write_text(text, encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", message)


@pytest.fixture
def world(demo_repo: Path, tmp_path: Path) -> tuple[Path, Store, Decision, Decision]:
    """Spec 03 test 1: a clone with a scratch commit on main adding TIMEOUT (B) and
    RETRY_BACKOFF (A), scanned, plus a PR branch that changes TIMEOUT."""
    work = tmp_path / "work"
    subprocess.run(["git", "clone", "-q", str(demo_repo), str(work)], check=True)
    client = (work / "payments/client.py").read_text(encoding="utf-8")
    _commit(
        work,
        "Add a retry backoff tuned to the gateway timeout",
        {
            "payments/config.py": "TIMEOUT = 30\n",
            "payments/client.py": client.replace(
                "RETRY_TIMEOUT_S", "RETRY_BACKOFF = 2.5\nRETRY_TIMEOUT_S", 1
            ),
        },
    )
    store = Store(f"sqlite:///{(tmp_path / 'e.db').as_posix()}")
    store.upsert_decisions(REPO, pipeline.scan(work))
    _git(work, "checkout", "-q", "-b", PR_BRANCH)
    _commit(work, "Fail fast on the gateway", {"payments/config.py": "TIMEOUT = 5\n"})
    _git(work, "checkout", "-q", "main")
    by_snippet = {d.snippet: d for d in store.list_decisions(REPO)}
    return work, store, by_snippet["RETRY_BACKOFF = 2.5"], by_snippet["TIMEOUT = 30"]


def _comment(store: Store, work: Path, text: str, at: str | None = None) -> commands.Reply:
    reply = commands.run(store, work, REPO, text, "NoahSabb", "COLLABORATOR", at)
    assert reply is not None
    return reply


def _edge_params(b: Decision) -> dict[str, object]:
    assert b.check is not None
    return {"decision_id": b.id, "anchor": b.check.model_dump(mode="json")}


def test_a_change_to_timeout_is_one_undo_and_one_stale_then_stale_on_main(world) -> None:
    work, store, a, b = world
    assert b.status == "pending"  # B needn't be approved for A to rely on it
    main_sync.sync(store, work, REPO, "main")
    reply = _comment(store, work, f'/assume {a.id} "relies on the timeout" --check decision:{b.id}')
    assert reply.ok, reply.message
    [edge] = store.list_assumptions(a.id)
    assert (edge.check_type, edge.status, edge.approved_by) == ("decision", "approved", "NoahSabb")
    assert edge.check_params == _edge_params(b) and edge.reads == ["payments/config.py"]

    report = pipeline.check_pr(
        work, store.list_decisions(REPO), "main", PR_BRANCH, store.list_assumptions()
    )
    assert [f.decision.id for f in report.broken] == [b.id]
    [stale] = report.stale
    assert (stale.decision.id, stale.assumption.id) == (a.id, edge.id)
    assert (stale.before, stale.after) == ("TIMEOUT still 30", "TIMEOUT changed from 30 to 5")

    _git(work, "merge", "-q", "--no-ff", "-m", f"Merge {PR_BRANCH}", PR_BRANCH)
    result = main_sync.sync(store, work, REPO, "main", merged={7: PR_BRANCH}, sender="NoahSabb")
    assert [s.decision.id for s in result.stale] == [a.id]
    after = store.get(a.id)
    assert after is not None and after.status == "stale"


def test_assume_command_refuses_what_the_resolver_refuses(world) -> None:
    work, store, a, b = world
    pin = next(d for d in store.list_decisions(REPO) if d.snippet == "urllib3<2")
    store.resolve(pin.id, "retire", "NoahSabb")
    store.upsert_decisions("other/repo", [b.model_copy(update={"id": "feedfacecafe"})])
    # no spaces, and quoted in the comment, so shlex keeps it as one word
    typed = json.dumps({"decision_id": b.id, "anchor": {}}, separators=(",", ":"))
    for check, why in [
        (f"decision:{pin.id}", "is retired"),
        ("decision:feedfacecafe", "no decision feedfacecafe"),
        (f"decision:{a.id}", "can't depend on itself"),
        (f"'decision:{typed}'", "take a decision id"),
    ]:
        reply = _comment(store, work, f'/assume {a.id} "relies on it" --check {check}')
        assert not reply.ok and reply.message.startswith("Bad check:") and why in reply.message
    # true on main, false at the PR's merge commit (a real --no-ff merge, as the Action
    # checks out): not pinned from that PR
    _git(work, "checkout", "-q", "--detach", "main")
    _git(work, "merge", "-q", "--no-ff", "-m", f"Merge {PR_BRANCH}", PR_BRANCH)
    merge = git.resolve(work, "HEAD")
    _git(work, "checkout", "-q", "main")
    assert merge not in (git.resolve(work, "main"), git.resolve(work, PR_BRANCH))
    reply = _comment(store, work, f'/assume {a.id} "relies on it" --check decision:{b.id}', merge)
    assert not reply.ok and "TIMEOUT changed from 30 to 5" in reply.message
    assert store.list_assumptions(a.id) == []


def _flags(work: Path, store: Store, head: str) -> tuple[list[str], list[str]]:
    report = pipeline.check_pr(
        work, store.list_decisions(REPO), "main", head, store.list_assumptions()
    )
    return [f.decision.id for f in report.broken], [f.decision.id for f in report.stale]


def test_moving_b_flags_nothing_and_deleting_b_flags_both(world) -> None:
    work, store, a, b = world
    assert _comment(store, work, f'/assume {a.id} "relies on it" --check decision:{b.id}').ok
    _git(work, "checkout", "-q", "-b", "docs/config")
    _commit(work, "Document the config", {"payments/config.py": '"""Gateway."""\n\nTIMEOUT = 30\n'})
    assert _flags(work, store, "docs/config") == ([], [])
    _git(work, "checkout", "-q", "-b", "agent/drop-config", "main")
    _git(work, "rm", "-q", "payments/config.py")
    _git(work, "commit", "-q", "-m", "Drop the unused config module")
    assert _flags(work, store, "agent/drop-config") == ([b.id], [a.id])


def test_the_same_edge_is_pinned_once_and_wrong_typed_params_are_a_bad_check(world, mcp) -> None:
    work, store, a, b = world
    edge = f'/assume {a.id} "relies on it" --check decision:{b.id}'
    assert _comment(store, work, edge).ok
    again = _comment(store, work, edge)
    [pinned] = store.list_assumptions(a.id)
    assert not again.ok and "already relies on" in again.message
    assert f"approved assumption #{pinned.id}" in again.message and "/still-valid" in again.message
    assert "already relies on" in mcp.propose_assumption(a.id, "x", f"decision:{b.id}")["error"]
    with pytest.raises(ValueError, match="already relies on"):
        cli.pinned_check(store, REPO, a.id, f"decision:{b.id}")
    assert len(store.list_assumptions(a.id)) == 1
    # other kinds are not deduplicated
    for _ in range(2):
        assert _comment(store, work, f'/assume {a.id} "x" --check dependency:botocore<1.31').ok
    for typed in (
        'pattern:{"regex":5,"globs":"x"}',
        'pattern:{"regex":"x","globs":[5]}',
        'pattern:{"regex":"x","globs":{"a":1}}',
        'dependency:{"package":"botocore","specifier":5}',
        'symbol:{"file":["a.py"],"qualname":"f"}',
        'config_value:{"file":"a.py","name":{"x":1},"value":1}',
        "pattern:[1]",
    ):
        reply = _comment(store, work, f"/assume {a.id} \"x\" --check '{typed}'")
        assert not reply.ok and reply.message.startswith("Bad check:"), typed
        assert "bad check" in mcp.propose_assumption(a.id, "x", typed)["error"], typed


@pytest.fixture
def mcp(world, monkeypatch: pytest.MonkeyPatch):
    pytest.importorskip("fastmcp")
    import decision_tracker.mcp_server as m

    monkeypatch.setenv("DT_REPO", str(world[0]))
    monkeypatch.setenv("DT_REPO_ID", REPO)
    m.set_store(world[1])
    yield m
    m.set_store(None)


def test_mcp_proposes_the_same_edge_pending_on_the_branch(world, mcp) -> None:
    work, store, a, b = world
    _git(work, "checkout", "-q", "-b", "agent/tidy")
    saved = mcp.propose_assumption(a.id, "relies on the timeout", f"decision:{b.id}")["saved"]
    assert (saved["check_type"], saved["status"], saved["provenance"], saved["branch"]) == (
        "decision",
        "pending",
        "agent",
        "agent/tidy",
    )
    assert saved["check_params"] == _edge_params(b) and saved["value"] == "true"
    assert saved["approved_by"] is None
    # pending never flags
    report = pipeline.check_pr(
        work, store.list_decisions(REPO), "main", PR_BRANCH, store.list_assumptions()
    )
    assert [f.decision.id for f in report.broken] == [b.id] and report.stale == []


def test_a_pending_proposal_never_blocks_the_edge_but_an_approved_one_does(world, mcp) -> None:
    work, store, a, b = world
    # an agent proposes A->B on a branch that is then abandoned (never merged)
    _git(work, "checkout", "-q", "-b", "agent/abandoned")
    assert mcp.propose_assumption(a.id, "relies on it", f"decision:{b.id}")["saved"]
    _git(work, "checkout", "-q", "main")
    # another agent on another branch may propose it too
    _git(work, "checkout", "-q", "-b", "agent/other")
    assert mcp.propose_assumption(a.id, "relies on it", f"decision:{b.id}")["saved"]
    _git(work, "checkout", "-q", "main")
    # and a human can still pin it
    edge = f'/assume {a.id} "relies on it" --check decision:{b.id}'
    reply = _comment(store, work, edge)
    assert reply.ok, reply.message
    [approved] = [x for x in store.list_assumptions(a.id) if x.status == "approved"]
    # once approved, it does block, naming the assumption that holds it
    again = _comment(store, work, edge)
    assert not again.ok and f"approved assumption #{approved.id}" in again.message
    refused = mcp.propose_assumption(a.id, "x", f"decision:{b.id}")["error"]
    assert f"approved assumption #{approved.id}" in refused


def test_dt_assume_and_mcp_store_the_same_edge(
    world, mcp, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    work, store, a, b = world
    _git(work, "checkout", "-q", "-b", "agent/tidy")
    proposed = mcp.propose_assumption(a.id, "relies on it", f"decision:{b.id}")["saved"]
    _git(work, "checkout", "-q", "main")
    _git(work, "config", "user.name", "Dana Reyes")
    db = f"sqlite:///{(tmp_path / 'e.db').as_posix()}"
    argv = ["--db", db, "assume", a.id, "relies on it", "--check", f"decision:{b.id}"]
    assert cli.main([*argv, "--repo", str(work)]) == 0
    [pinned] = [x for x in store.list_assumptions(a.id) if x.provenance == "human"]
    assert pinned.check_params == proposed["check_params"]
    assert pinned.reads == proposed["reads"] == ["payments/config.py"]


def test_mcp_refuses_what_the_resolver_refuses(world, mcp) -> None:
    work, store, a, b = world
    store.upsert_decisions(REPO, [b.model_copy(update={"check": None})])
    no_check = mcp.propose_assumption(a.id, "x", f"decision:{b.id}")
    assert "bad check" in no_check["error"] and "has no check" in no_check["error"]
    assert "itself" in mcp.propose_assumption(a.id, "x", f"decision:{a.id}")["error"]
    typed = mcp.propose_assumption(a.id, "x", 'decision:{"decision_id": "x", "anchor": {}}')
    assert "take a decision id" in typed["error"]
    # false at the branch head: refused, with the anchor's detail
    store.upsert_decisions(REPO, [b])
    _git(work, "checkout", "-q", PR_BRANCH)
    false_now = mcp.propose_assumption(a.id, "x", f"decision:{b.id}")
    assert false_now["value"] == "false" and "TIMEOUT changed" in false_now["detail"]
    assert store.list_assumptions(a.id) == []
