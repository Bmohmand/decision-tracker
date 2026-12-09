"""CLI pieces the GitHub Action (#34) drives: DT_REPO_ID, scan --if-empty, check --pr."""

import json
import subprocess
from pathlib import Path

import pytest

from decision_tracker import cli
from decision_tracker.store import Store

REPO = "acme/payments"


@pytest.fixture
def action_env(demo_repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("DT_REPO_ID", REPO)
    url = f"sqlite:///{(tmp_path / 'a.db').as_posix()}"
    work = tmp_path / "work"
    subprocess.run(["git", "clone", "-q", str(demo_repo), str(work)], check=True)
    for b in ("deps/bump-botocore", "agent/dependency-cleanup"):
        subprocess.run(["git", "-C", str(work), "branch", "-q", b, f"origin/{b}"], check=True)
    return url, work


def test_scan_stores_under_dt_repo_id_and_if_empty_skips(action_env, capsys) -> None:
    url, work = action_env
    assert cli.main(["--db", url, "scan", str(work)]) == 0
    found = len(Store(url).list_decisions(REPO))
    assert found >= 5 and Store(url).list_decisions(f"local/{work.name}") == []
    capsys.readouterr()
    assert cli.main(["--db", url, "scan", str(work), "--if-empty"]) == 0
    assert "not rescanning" in capsys.readouterr().out
    scans = [e for e in Store(url).events(REPO) if e.type == "scan"]
    assert len(scans) == 1 and len(Store(url).list_decisions(REPO)) == found


def test_check_with_pr_records_flags_and_counts(action_env, tmp_path: Path, capsys) -> None:
    url, work = action_env
    assert cli.main(["--db", url, "scan", str(work)]) == 0
    counts = tmp_path / "counts.json"
    argv = ["--db", url, "check", str(work), "--base", "main", "--head", "agent/dependency-cleanup"]
    rc = cli.main([*argv, "--pr", "7", "--pr-title", "Dependency cleanup", "--counts", str(counts)])
    assert rc == 0
    assert "### decision-tracker" in capsys.readouterr().out
    c = json.loads(counts.read_text())
    assert c["undo"] >= 2 and c["stale"] == 0
    flags = Store(url).list_flags(REPO, pr_number=7)
    assert len(flags) == c["undo"] and {f.kind for f in flags} == {"undo"}
    assert flags[0].detail.pr_title == "Dependency cleanup"
    # the same PR checked again (a second push) updates the rows instead of adding more
    assert cli.main([*argv, "--pr", "7", "--pr-title", "Dependency cleanup"]) == 0
    assert len(Store(url).list_flags(REPO, pr_number=7)) == c["undo"]


def test_check_without_stored_decisions(action_env, tmp_path: Path) -> None:
    url, work = action_env
    argv = ["--db", url, "check", str(work), "--base", "main", "--head", "deps/bump-botocore"]
    # the CLI and the pre-commit hook: not scanned
    assert cli.main(argv) == 2
    # a PR check still reports what the PR introduces, on a repo with no decisions yet
    counts = tmp_path / "c.json"
    assert cli.main([*argv, "--pr", "1", "--counts", str(counts)]) == 0
    assert json.loads(counts.read_text())["new"] >= 1


def test_scan_at_a_commit_and_if_empty_on_a_repo_with_nothing(
    action_env, tmp_path: Path, capsys
) -> None:
    url, work = action_env
    empty = tmp_path / "empty"
    subprocess.run(["git", "init", "-q", str(empty)], check=True)
    (empty / "README.md").write_text("no decisions here\n")
    subprocess.run(["git", "-C", str(empty), "add", "."], check=True)
    subprocess.run(
        [
            "git",
            "-C",
            str(empty),
            "-c",
            "user.name=t",
            "-c",
            "user.email=t@t",
            "commit",
            "-qm",
            "x",
        ],
        check=True,
    )
    argv = ["--db", url, "scan", str(empty), "--at", "HEAD", "--if-empty"]
    for _ in range(3):  # three Action runs on a repo with no decisions
        assert cli.main(argv) == 0
    assert len([e for e in Store(url).events(REPO) if e.type == "scan"]) == 1
    assert "was already scanned" in capsys.readouterr().out
    # --at leaves no worktree behind
    out = subprocess.run(
        ["git", "-C", str(empty), "worktree", "list"], capture_output=True, text=True
    ).stdout
    assert len(out.splitlines()) == 1


def test_scan_at_records_the_base_not_the_working_tree(action_env) -> None:
    url, work = action_env
    subprocess.run(
        ["git", "-C", str(work), "checkout", "-q", "agent/dependency-cleanup"], check=True
    )
    assert cli.main(["--db", url, "scan", str(work), "--at", "main"]) == 0
    snippets = {d.snippet for d in Store(url).list_decisions(REPO)}
    assert "urllib3<2" in snippets and "urllib3==2.2.3" not in snippets


def test_check_rejects_flag_combinations_it_would_ignore(action_env) -> None:
    url, work = action_env
    with pytest.raises(SystemExit):
        cli.main(["--db", url, "check", str(work), "--pr-title", "x"])
    with pytest.raises(SystemExit):
        cli.main(["--db", url, "check", str(work), "--pr", "1", "--staged"])


def test_db_status_on_sqlite(action_env, capsys) -> None:
    url, _ = action_env
    assert cli.main(["--db", url, "db-status"]) == 0
    assert "sqlite" in capsys.readouterr().out
