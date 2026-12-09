import os
import subprocess
from pathlib import Path

from conftest import ROOT, _bash


def test_demo_repo_builds_with_autocrlf_on(tmp_path: Path) -> None:
    """Git for Windows defaults to core.autocrlf=true. The demo script must still build every
    branch, including deps/bump-botocore, which edits a file after main is checked out again."""
    gitconfig = tmp_path / "gitconfig"
    gitconfig.write_text("[core]\n\tautocrlf = true\n")
    dest = tmp_path / "repo"
    script = ROOT / "scripts" / "make_demo_repo.sh"
    env = {**os.environ, "GIT_CONFIG_GLOBAL": gitconfig.as_posix()}
    proc = subprocess.run(
        [_bash(), script.as_posix(), dest.as_posix()], capture_output=True, text=True, env=env
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    reqs = subprocess.run(
        ["git", "-C", str(dest), "show", "deps/bump-botocore:requirements.txt"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    assert "botocore==1.31.0" in reqs
