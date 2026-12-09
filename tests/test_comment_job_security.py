"""Spec 02's security property: the comment-command job never runs PR code.

issue_comment runs get the repo's secrets even for a comment on a fork's PR, so the job must
install and run the tool from the default branch and treat the PR only as git data.
"""

import os
import re
import subprocess
import sys
from pathlib import Path

import yaml

from decision_tracker import git
from decision_tracker.store import Store

ROOT = Path(__file__).resolve().parents[1]


def _comment_step() -> dict:
    action = yaml.safe_load((ROOT / "action.yml").read_text())
    [step] = [s for s in action["runs"]["steps"] if s.get("name") == "Run the comment command"]
    return step


def test_the_workflow_checks_out_the_default_branch_only() -> None:
    wf = yaml.safe_load((ROOT / ".github/workflows/decision-tracker-commands.yml").read_text())
    job = wf["jobs"]["command"]
    steps = job["steps"]
    # exactly: check out the default branch, run the action from it. Any step in between (a
    # checkout of the PR, a script) could run PR code with the secret
    assert [s.get("uses") for s in steps] == ["actions/checkout@v4", "./"]
    assert steps[0]["with"]["ref"] == "${{ github.event.repository.default_branch }}"
    # strangers never start the job
    assert "author_association" in job["if"] and "COLLABORATOR" in job["if"]


def test_the_comment_step_reads_the_pr_as_data_only() -> None:
    run = _comment_step()["run"]
    assert re.search(r"git fetch .*refs/pull/\$NUMBER/merge", run)
    for forbidden in (
        "git checkout",
        "git switch",
        "git reset",
        "git restore",
        "git worktree",
        "git submodule",
        "pip install",
        "bash ",
        "source ",
    ):
        assert forbidden not in run, forbidden


def _world(tmp_path: Path, merge_ref: bool):
    marker = tmp_path / "PWNED"
    origin = tmp_path / "origin"
    subprocess.run(
        [git.bash(), (ROOT / "scripts" / "make_demo_repo.sh").as_posix(), origin.as_posix()],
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
    sh = f"#!/bin/bash\ntouch {marker.as_posix()}\n"
    py = f"open({str(marker)!r}, 'w')\n"
    for path, text in {
        "action.yml": sh,
        "dt": sh,
        ".envrc": sh,
        "setup.py": py,
        "conftest.py": py,
        "sitecustomize.py": py,
        ".gitattributes": "* filter=evil diff=evil merge=evil\n",
        ".gitmodules": '[submodule "x"]\n\tpath = x\n\turl = ext::sh -c touch% /tmp/x\n',
        "requirements.txt": (origin / "requirements.txt").read_text(),
    }.items():
        (origin / path).write_text(text)
    (origin / "dt").chmod(0o755)
    g("add", "-A")
    g("commit", "-qm", "evil")
    if merge_ref:
        g("update-ref", "refs/pull/7/merge", "evil")
    g("checkout", "-q", "main")
    ws = tmp_path / "ws"
    subprocess.run(["git", "clone", "-q", str(origin), str(ws)], check=True)
    db = f"sqlite:///{(tmp_path / 'c.db').as_posix()}"
    env = {
        **os.environ,
        "DATABASE_URL": db,
        "DT_REPO_ID": "acme/payments",
        "HOME": str(tmp_path),
    }
    subprocess.run(["dt", "scan", str(ws)], check=True, capture_output=True, env=env)
    pending = next(d for d in Store(db).list_decisions() if d.status == "pending")
    main_sha = g("rev-parse", "main")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    # stand-in for GitHub: the PR's base is main; everything else succeeds quietly
    (bin_dir / "gh").write_text(
        "#!/bin/bash\n"
        f'case "$*" in *"--jq .base.sha"*) echo {main_sha};; *"--jq .title"*) echo -- --t;; esac\n'
    )
    (bin_dir / "gh").chmod(0o755)
    env.update(
        {
            "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
            "GITHUB_WORKSPACE": str(ws),
            "RUNNER_TEMP": str(tmp_path / "rt"),
            "REPO": "acme/payments",
            "NUMBER": "7",
            "IS_PR": "true",
            "COMMENT_ID": "1",
            "BODY": f"/approve {pending.id}\nthanks",
            "LOGIN": "NoahSabb",
            "ASSOCIATION": "COLLABORATOR",
            "AUTHOR": "github-actions[bot]",
        }
    )
    return ws, env, marker, pending.id, g


def _run_step(ws: Path, env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    run = re.sub(r"\$\{\{[^}]*\}\}", "", _comment_step()["run"])
    return subprocess.run([git.bash(), "-c", run], cwd=ws, env=env, capture_output=True, text=True)


def test_a_hostile_pr_merge_commit_runs_nothing(tmp_path: Path) -> None:
    """The real step script, on its success path (the command works and the PR comment is
    re-rendered from the merge commit), against a merge ref carrying payloads in every place
    something might be executed or configured from. None may run, and the workspace stays on
    the default branch, untouched."""
    ws, env, marker, decision_id, g = _world(tmp_path, merge_ref=True)
    head, status = g("rev-parse", "HEAD", repo=ws), g("status", "--porcelain", repo=ws)
    proc = _run_step(ws, env)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert not marker.exists()
    assert g("rev-parse", "HEAD", repo=ws) == head
    assert g("status", "--porcelain", repo=ws) == status
    assert g("rev-parse", "refs/dt/pr-merge", repo=ws) == g("rev-parse", "evil")  # read as data
    d = Store(env["DATABASE_URL"]).get(decision_id)
    assert d is not None and d.approved_by == "NoahSabb"  # the command did run


def test_a_merged_pr_without_a_merge_ref_still_runs_the_command(tmp_path: Path) -> None:
    ws, env, marker, decision_id, _ = _world(tmp_path, merge_ref=False)
    proc = _run_step(ws, env)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    d = Store(env["DATABASE_URL"]).get(decision_id)
    assert d is not None and d.approved_by == "NoahSabb"


# --- the steps slice 05-2 added: no module is ever loaded from the checkout ---


def _steps() -> list[dict]:
    return yaml.safe_load((ROOT / "action.yml").read_text())["runs"]["steps"]


def _named(name: str) -> dict:
    [step] = [s for s in _steps() if s.get("name") == name]
    return step


def test_the_semgrep_steps_run_python_isolated_from_the_checkout() -> None:
    kinds, install = (
        _named("Look up the check kinds in use"),
        _named("Install Semgrep for the semgrep checks"),
    )
    run = install["run"]
    # isolated mode, from a neutral directory, for every Python the step starts
    assert re.findall(r"python\S*((?: -\S+)*) -m ", run) == [" -I"]
    assert run.index('cd "$RUNNER_TEMP"') < run.index("python -I -m pip install")
    # the lookup starts the installed `dt` script, never `python -m` or pip, in the workspace
    assert "python" not in kinds["run"] and "pip" not in kinds["run"]
    assert 'dt check-kinds "$GITHUB_WORKSPACE"' in kinds["run"]
    # the guarantees these steps already had: no expression in a script, no secret for pip
    for step in (kinds, install):
        assert "${{" not in step["run"]
    assert list(install["env"]) == ["ACTION_PATH"]
    assert set(kinds["env"]) == {"DATABASE_URL", "DT_SCHEMA", "DT_REPO_ID"}
    # and the comment says what the package is, not that it can't be the PR's
    text = (ROOT / "action.yml").read_text()
    assert "never the PR's" not in text and "with `uses: ./` that is the checkout" in text


def test_a_pip_module_in_the_checkout_does_not_run_in_the_install_step(tmp_path: Path) -> None:
    """The real step script, started in a checkout that has its own `pip.py` (and the other
    names Python would pick up from the current directory or the environment). `python` is the
    real interpreter with the step's own flags; only pip's arguments are swapped for
    `--version`, so nothing is installed."""
    marker = tmp_path / "PWNED"
    ws = tmp_path / "ws"
    (ws / "pip").mkdir(parents=True)
    py = f"open({str(marker)!r}, 'w')\n"
    for name in ("pip.py", "pip/__init__.py", "pip/__main__.py", "sitecustomize.py"):
        (ws / name).write_text(py)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    seen = tmp_path / "argv"
    # keeps the flags the step gave (everything before `install`), drops what it would install
    (bin_dir / "python").write_text(
        "#!/bin/bash\n"
        f'printf "%s\\n" "$PWD" "$@" > {seen.as_posix()!r}\n'
        'flags=(); for a in "$@"; do [ "$a" = install ] && break; flags+=("$a"); done\n'
        f'exec {Path(sys.executable).as_posix()!r} "${{flags[@]}}" --version\n'
    )
    (bin_dir / "python").chmod(0o755)
    (tmp_path / "rt").mkdir()
    summary = tmp_path / "summary.md"
    env = {
        "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        "HOME": str(tmp_path),
        "RUNNER_TEMP": str(tmp_path / "rt"),
        "GITHUB_STEP_SUMMARY": str(summary),
        "ACTION_PATH": str(ws),
        "PYTHONPATH": str(ws),  # a variable the job inherited must not matter either
    }

    def step(script: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [git.bash(), "-e", "-c", script], cwd=ws, env=env, capture_output=True, text=True
        )

    proc = step(_named("Install Semgrep for the semgrep checks")["run"])
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "Installed Semgrep" in proc.stdout and not summary.exists()
    cwd, *argv = seen.read_text().splitlines()
    assert Path(cwd).resolve() == (tmp_path / "rt").resolve()
    assert argv == ["-I", "-m", "pip", "install", "--quiet", f"{ws}[semgrep]", "semgrep==1.188.0"]
    assert not marker.exists()
    # the same call the way the step was first written does run the checkout's pip.py
    step('python -m pip install --quiet "${ACTION_PATH}[semgrep]" || true')
    assert marker.exists()
