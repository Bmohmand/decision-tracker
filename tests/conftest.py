import subprocess
from pathlib import Path

import pytest

from decision_tracker import git

ROOT = Path(__file__).resolve().parents[1]


def _bash() -> str:
    return git.bash()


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
