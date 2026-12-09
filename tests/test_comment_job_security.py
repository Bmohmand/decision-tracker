"""Spec 02's security property: the comment-command job never runs PR code.

issue_comment runs get the repo's secrets even for a comment on a fork's PR, so the job must
install and run the tool from the default branch and treat the PR only as git data.
"""

import os
import re
import subprocess
from pathlib import Path

import yaml

from decision_tracker import git

ROOT = Path(__file__).resolve().parents[1]


def _comment_step() -> dict:
    action = yaml.safe_load((ROOT / "action.yml").read_text())
    [step] = [s for s in action["runs"]["steps"] if s.get("name") == "Run the comment command"]
    return step


def test_the_workflow_checks_out_the_default_branch_only() -> None:
    wf = yaml.safe_load((ROOT / ".github/workflows/decision-tracker-commands.yml").read_text())
    steps = wf["jobs"]["command"]["steps"]
    checkout = next(s for s in steps if str(s.get("uses", "")).startswith("actions/checkout"))
    assert checkout["with"]["ref"] == "${{ github.event.repository.default_branch }}"
    assert any(s.get("uses") == "./" for s in steps)  # the action from that checkout


def test_the_comment_step_reads_the_pr_as_data_only() -> None:
    run = _comment_step()["run"]
    assert re.search(r"git fetch .*refs/pull/\$NUMBER/merge", run)
    for forbidden in (
        "git checkout",
        "git switch",
        "pip install",
        "git worktree",
        "bash ",
        "source ",
    ):
        assert forbidden not in run, forbidden


def test_a_hostile_pr_merge_commit_runs_nothing(tmp_path: Path) -> None:
    """Run the step's script for real against a repo whose PR merge ref carries payloads in
    every place something might be executed from. None may write the marker."""
    marker = tmp_path / "PWNED"
    origin = tmp_path / "origin"
    subprocess.run(
        ["bash", str(ROOT / "scripts" / "make_demo_repo.sh"), origin.as_posix()],
        check=True,
        capture_output=True,
    )

    def g(*args: str, repo: Path = origin) -> str:
        return subprocess.run(
            ["git", "-C", str(repo), "-c", "user.name=x", "-c", "user.email=x@x", *args],
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()

    g("checkout", "-q", "-b", "evil", "main")
    payload = f"#!/bin/bash\ntouch {marker.as_posix()}\n"
    for path in ("action.yml", "setup.py", "conftest.py", "sitecustomize.py", ".envrc", "dt"):
        (origin / path).write_text(
            payload if not path.endswith(".py") else f"open({str(marker)!r}, 'w')\n"
        )
    (origin / "dt").chmod(0o755)
    g("add", "-A")
    g("commit", "-qm", "evil")
    g("update-ref", "refs/pull/7/merge", "evil")
    g("checkout", "-q", "main")
    ws = tmp_path / "ws"
    subprocess.run(["git", "clone", "-q", str(origin), str(ws)], check=True)

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "gh").write_text("#!/bin/bash\nexit 0\n")  # no GitHub here
    (bin_dir / "gh").chmod(0o755)
    run = re.sub(r"\$\{\{[^}]*\}\}", "", _comment_step()["run"])
    env = {
        **os.environ,
        "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        "GITHUB_WORKSPACE": str(ws),
        "RUNNER_TEMP": str(tmp_path / "rt"),
        "HOME": str(tmp_path),
        "DATABASE_URL": f"sqlite:///{(tmp_path / 'c.db').as_posix()}",
        "DT_REPO_ID": "acme/payments",
        "REPO": "acme/payments",
        "NUMBER": "7",
        "IS_PR": "true",
        "COMMENT_ID": "1",
        "BODY": "/approve 000000000000",
        "LOGIN": "NoahSabb",
        "ASSOCIATION": "COLLABORATOR",
        "AUTHOR": "github-actions[bot]",
    }
    proc = subprocess.run([git.bash(), "-c", run], cwd=ws, env=env, capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr
    assert not marker.exists()
    # the merge commit was fetched, as data
    assert g("rev-parse", "refs/dt/pr-merge", repo=ws) == g("rev-parse", "evil")
