import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _bash() -> str:
    """On Windows, `bash` on PATH is often WSL's (C:\\Windows\\System32\\bash.exe), which can't
    read Windows paths. Use the bash that ships with Git for Windows instead."""
    if os.name == "nt":
        git = shutil.which("git")
        if git:
            for parent in Path(git).resolve().parents:
                candidate = parent / "bin" / "bash.exe"
                if candidate.exists():
                    return str(candidate)
    return "bash"


@pytest.fixture(scope="session")
def demo_repo(tmp_path_factory: pytest.TempPathFactory) -> Path:
    dest = tmp_path_factory.mktemp("demo") / "repo"
    script = ROOT / "scripts" / "make_demo_repo.sh"
    # forward slashes work in Git Bash and on POSIX; backslashes don't survive bash
    proc = subprocess.run(
        [_bash(), script.as_posix(), dest.as_posix()],
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        pytest.fail(
            f"make_demo_repo.sh failed (exit {proc.returncode}) using {_bash()}\n"
            f"--- stdout ---\n{proc.stdout}\n--- stderr ---\n{proc.stderr}",
            pytrace=False,
        )
    return dest
