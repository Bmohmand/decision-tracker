import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="session")
def demo_repo(tmp_path_factory: pytest.TempPathFactory) -> Path:
    dest = tmp_path_factory.mktemp("demo") / "repo"
    subprocess.run(
        ["bash", str(ROOT / "scripts" / "make_demo_repo.sh"), str(dest)],
        check=True,
        capture_output=True,
    )
    return dest
