"""Catching a change before it is committed: `dt check --staged/--worktree`, the MCP tools
and the Claude Code hook, all on a scratch clone of the demo repo."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from decision_tracker import cli, git, pipeline
from decision_tracker.store import Store

ROOT = Path(__file__).resolve().parents[1]
HOOK = ROOT / ".claude" / "hooks" / "dt-precommit.sh"


def _run(repo: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    )
    return proc.stdout


@pytest.fixture
def work(demo_repo: Path, tmp_path: Path) -> tuple[Path, str, Store, str]:
    """A clone on `main`, scanned, with "botocore is below 1.31" pinned on the urllib3 pin."""
    repo = tmp_path / "work"
    _run(tmp_path, "clone", "-q", str(demo_repo), str(repo))
    _run(repo, "config", "user.name", "Noah Sabbavarapu")
    _run(repo, "config", "user.email", "noah@example.com")
    url = f"sqlite:///{(tmp_path / 'w.db').as_posix()}"
    assert cli.main(["--db", url, "scan", "--json", str(repo)]) == 0
    store = Store(url)
    [pin] = [d for d in store.list_decisions() if d.snippet == "urllib3<2"]
    argv = ["--db", url, "assume", pin.id, "botocore is below 1.31", "--repo", str(repo)]
    assert cli.main([*argv, "--check", "dependency:botocore<1.31"]) == 0
    return repo, url, store, pin.id


def _bump_botocore(repo: Path) -> None:
    reqs = repo / "requirements.txt"
    reqs.write_text(reqs.read_text().replace("botocore==1.29.0", "botocore==1.31.0"))


# --- dt check --staged / --worktree ---------------------------------------------------


def test_staged_and_worktree_see_different_changes(
    work, capsys: pytest.CaptureFixture[str]
) -> None:
    repo, url, _, _ = work
    check = ["--db", url, "check", str(repo), "--fail-on-break"]
    assert cli.main([*check, "--staged"]) == 0  # nothing pending

    _bump_botocore(repo)
    capsys.readouterr()
    assert cli.main([*check, "--staged"]) == 0  # edited but not staged: a commit wouldn't have it
    assert "Nothing undone, nothing stale" in capsys.readouterr().out
    assert cli.main([*check, "--worktree"]) == 1
    out = capsys.readouterr().out
    assert "this commit makes stale" in out and "assumed: botocore is below 1.31" in out
    assert "this commit may undo (UNDO)" in out and "this PR" not in out

    _run(repo, "add", "requirements.txt")
    assert cli.main([*check, "--staged"]) == 1


def test_checking_leaves_the_index_and_working_tree_alone(work) -> None:
    repo, url, _, _ = work
    _bump_botocore(repo)
    (repo / "notes.txt").write_text("untracked\n")
    before = _run(repo, "status", "--porcelain")
    assert cli.main(["--db", url, "check", str(repo), "--worktree"]) == 0
    assert _run(repo, "status", "--porcelain") == before
    assert " M requirements.txt" in before and "?? notes.txt" in before  # still unstaged


def test_worktree_includes_untracked_files_but_not_ignored_ones(work) -> None:
    repo, _, _, _ = work
    (repo / ".gitignore").write_text("secret.txt\n")
    (repo / "secret.txt").write_text("x\n")
    (repo / "new.py").write_text("X = 1\n")
    tree, changed = git.worktree_tree(repo)
    assert sorted(changed) == [".gitignore", "new.py"]
    assert git.show_file(repo, tree, "new.py") == "X = 1\n"
    assert git.staged_tree(repo)[1] == []


# --- MCP tools ------------------------------------------------------------------------


@pytest.fixture
def mcp(work, monkeypatch: pytest.MonkeyPatch):
    pytest.importorskip("fastmcp")
    import decision_tracker.mcp_server as m

    repo, _, store, _ = work
    monkeypatch.setenv("DT_REPO", str(repo))
    m.set_store(store)
    yield m
    m.set_store(None)


def test_check_change_reports_what_a_diff_would_flag(work, mcp) -> None:
    repo, _, _, pin = work
    _bump_botocore(repo)
    diff = _run(repo, "diff", "HEAD")
    _run(repo, "checkout", "--", "requirements.txt")  # the tool works from the diff alone

    got = mcp.check_change(diff)
    assert got["ok"] is False and got["changed_files"] == ["requirements.txt"]
    [stale] = got["stale"]
    assert (stale["id"], stale["assumption"]) == (pin, "botocore is below 1.31")
    assert "botocore 1.29 breaks on urllib3 2.0" in stale["reason"]
    assert "==1.29.0" in stale["was"] and "==1.31.0" in stale["now"]
    [undo] = got["undo"]
    assert undo["snippet"] == "botocore==1.29.0" and "==1.31.0" in undo["what_changed"]
    assert _run(repo, "status", "--porcelain") == ""  # nothing was applied to the checkout


def test_check_change_on_a_harmless_or_broken_diff(work, mcp) -> None:
    repo, _, _, _ = work
    (repo / "README.md").write_text("hello\n")
    _run(repo, "add", "-N", "README.md")
    harmless = mcp.check_change(_run(repo, "diff", "HEAD"))
    assert harmless["ok"] is True and harmless["undo"] == [] and harmless["stale"] == []
    assert "does not apply" in mcp.check_change("not a diff")["error"]


def test_get_and_explain_include_assumptions(work, mcp) -> None:
    _, _, _, pin = work
    for_file = mcp.get_decisions("payments/client.py")
    assert {d["path"] for d in for_file} == {"payments/client.py", "requirements.txt"}
    [row] = [d for d in for_file if d["id"] == pin]
    assert row["assumptions"] == ["botocore is below 1.31"] and row["decided_by"] == "Alice Chen"
    full = mcp.explain_decision(pin)
    assert full["assumptions"][0]["check_params"] == {"package": "botocore", "specifier": "<1.31"}
    assert mcp.explain_decision("nope") == {"error": "no such decision"}


def test_propose_assumption_is_pending_on_the_branch_and_never_flags(work, mcp) -> None:
    repo, _, store, pin = work
    _run(repo, "checkout", "-q", "-b", "agent/tidy")
    got = mcp.propose_assumption(pin, "requests stays on 2.x", "dependency:urllib3<2")
    saved = got["saved"]
    assert (saved["status"], saved["provenance"], saved["branch"]) == (
        "pending",
        "agent",
        "agent/tidy",
    )
    assert saved["approved_by"] is None and saved["value"] == "true"
    [event] = [e for e in store.events(cli._repo_name(repo)) if e.payload.get("branch")]
    assert (event.type, event.actor_login) == ("assumption.pinned", None)  # no claimed author

    # break it: a pending assumption must not raise a STALE flag
    reqs = repo / "requirements.txt"
    reqs.write_text(reqs.read_text().replace("urllib3<2", "urllib3<3"))
    tree, changed = git.worktree_tree(repo)
    known = store.list_decisions()
    report = pipeline.check_tree(repo, known, tree, changed, store.list_assumptions())
    assert report.stale == []


def test_propose_assumption_refusals(work, mcp) -> None:
    _, _, store, pin = work
    n = len(store.list_assumptions())
    false_now = mcp.propose_assumption(pin, "botocore is new", "dependency:botocore>=1.31")
    assert "must be true at the branch head" in false_now["error"] and false_now["value"] == "false"
    assert "bad check" in mcp.propose_assumption(pin, "x", "lockfile:y")["error"]
    assert "no decision" in mcp.propose_assumption("nope", "x")["error"]
    assert len(store.list_assumptions()) == n
    prose = mcp.propose_assumption(pin, "S3 uploads still go through botocore")
    assert prose["saved"]["check_type"] is None and prose["saved"]["status"] == "pending"


# --- the Claude Code hook -------------------------------------------------------------


def _hook(
    repo: Path, url: str, command: str, cwd: Path | None = None
) -> subprocess.CompletedProcess[str]:
    from conftest import _bash

    event = {
        "hook_event_name": "PreToolUse",
        "tool_name": "Bash",
        "tool_input": {"command": command},
        "cwd": str(cwd or repo),
    }
    dt = f'"{sys.executable}" -m decision_tracker.cli'
    wrapper = repo.parent / "dt-for-hook"
    wrapper.write_text(f'#!/usr/bin/env bash\nexec {dt} "$@"\n')
    wrapper.chmod(0o755)
    env = {**os.environ, "DT_BIN": wrapper.as_posix(), "DT_DB": url}
    env["PYTHONPATH"] = os.pathsep.join([str(ROOT / "src"), env.get("PYTHONPATH", "")])
    return subprocess.run(
        [_bash(), HOOK.as_posix()], input=json.dumps(event), capture_output=True, text=True, env=env
    )


def test_hook_blocks_the_botocore_bump_and_says_why(work) -> None:
    repo, url, _, _ = work
    _bump_botocore(repo)
    blocked = _hook(repo, url, 'git add requirements.txt && git commit -m "Upgrade botocore"')
    assert blocked.returncode == 2 and blocked.stdout == ""
    for expected in (
        "decision-tracker blocked this commit",
        "STALE version pin",
        "`urllib3<2`",
        "assumed: botocore is below 1.31",
        "why it was made: Pin urllib3<2: botocore 1.29 breaks on urllib3 2.0",
        "DT_ACK=1",
    ):
        assert expected in blocked.stderr, expected


def test_hook_lets_everything_else_through(work) -> None:
    repo, url, _, _ = work
    _bump_botocore(repo)
    # edited but not staged, and the command doesn't stage it: this commit wouldn't include it
    assert _hook(repo, url, "git commit -m unrelated").returncode == 0
    for command in ("git status", "ls", "git log --grep commit", "git commit-tree HEAD^{tree}"):
        assert _hook(repo, url, command).returncode == 0, command
    _run(repo, "checkout", "--", "requirements.txt")
    (repo / "README.md").write_text("hello\n")
    assert _hook(repo, url, "git add -A && git commit -m docs").returncode == 0
    # fails open: a repo that was never scanned, or no dt at all
    empty = "sqlite:///" + (repo.parent / "empty.db").as_posix()
    _bump_botocore(repo)
    assert _hook(repo, empty, "git commit -am x").returncode == 0
    assert _hook(repo.parent, url, "git commit -m x").returncode == 0  # not a git checkout


def test_hook_asks_the_human_once_the_agent_acknowledges(work) -> None:
    repo, url, _, _ = work
    _bump_botocore(repo)
    asked = _hook(repo, url, 'DT_ACK=1 git commit -am "Upgrade botocore"')
    assert asked.returncode == 0 and asked.stderr == ""
    out = json.loads(asked.stdout)["hookSpecificOutput"]
    assert (out["hookEventName"], out["permissionDecision"]) == ("PreToolUse", "ask")
    assert "assumed: botocore is below 1.31" in out["permissionDecisionReason"]


def test_hook_fails_open_when_dt_crashes(work) -> None:
    repo, _, _, _ = work
    _bump_botocore(repo)
    # dt exits 1 on an uncaught exception too; with no report that must not block
    broken = "sqlite:///" + (repo.parent / "no" / "such" / "dir" / "x.db").as_posix()
    crashed = _hook(repo, broken, "git commit -am x")
    assert crashed.returncode == 0 and crashed.stderr == ""


def test_hook_reads_the_command_not_just_its_text(work) -> None:
    repo, url, _, _ = work
    _bump_botocore(repo)  # edited, not staged
    # an `-a` in another command isn't `git commit -a`
    assert _hook(repo, url, "ls -la && git commit -m unrelated").returncode == 0
    assert _hook(repo, url, 'git commit -m "a -a in the message"').returncode == 0
    # these commit the edited file, so they're checked against the working tree
    for command in (
        "git commit -m bump requirements.txt",
        "git commit -m bump -- requirements.txt",
        "git commit -qam bump",
        "/usr/bin/git commit -a -m bump",
        "(git commit --all -m bump)",
    ):
        assert _hook(repo, url, command).returncode == 2, command
    # `git -C <repo>` from somewhere else checks that repo
    blocked = _hook(repo, url, f'git -C "{repo.as_posix()}" commit -am bump', cwd=repo.parent)
    assert blocked.returncode == 2


def test_hook_marks_the_report_as_data(work) -> None:
    repo, url, _, _ = work
    _bump_botocore(repo)
    err = _hook(repo, url, "git commit -am bump").stderr
    start, end = err.index("<decision-tracker-report>"), err.index("</decision-tracker-report>")
    assert "why it was made" in err[start:end]
    assert "DT_ACK=1" in err[end:]  # the instructions sit outside the quoted data
