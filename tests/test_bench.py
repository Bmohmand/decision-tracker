"""The replay benchmark's own rules (scripts/bench/replay.py), on small cases and the demo repo."""

import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "bench" / "replay.py"
spec = importlib.util.spec_from_file_location("replay", SCRIPT)
assert spec and spec.loader
replay = importlib.util.module_from_spec(spec)
sys.modules["replay"] = replay
spec.loader.exec_module(replay)


@pytest.mark.parametrize(
    ("old", "new", "want"),
    [
        ("==1.29.0", "==1.31.0", "bump"),
        ("<0.47.0,>=0.40.0", "<0.48.0,>=0.40.0", "loosened"),
        ("==0.10.0", "~=0.10.0", "loosened"),
        ("<2", "==2.2.3", "cap_raised"),
        ("<0.28.0,>=0.27.0", "<0.29.0,>=0.28.0", "cap_raised"),
        ("<3", "<2", "tightened"),
        ("<3,>=1", "<3,>=2", "tightened"),
        ("<2,>=1", "<1.5,>=0.5", "other"),
    ],
)
def test_classify(old: str, new: str, want: str) -> None:
    assert replay.classify(old, new) == want


def test_routine_subjects_are_not_real_reasons() -> None:
    assert replay.is_routine("Bump mkdocs-material from 7.2.6 to 8.0.2 (#1958)")
    assert replay.is_routine("⬆️ Upgrade Starlette to 0.28.0 (#9636)")
    assert not replay.is_routine("TODO: remove this pin after upgrading Starlette 0.31.1")
    assert not replay.is_routine(None)


def test_replay_of_the_demo_repo_flags_the_urllib3_pin(demo_repo: Path, tmp_path: Path) -> None:
    repo = tmp_path / "r"
    subprocess.run(["git", "clone", "-q", str(demo_repo), str(repo)], check=True)
    subprocess.run(
        ["git", "-C", str(repo), "checkout", "-q", "origin/deps/bump-botocore"], check=True
    )
    got = replay.replay(repo)
    assert (got["pins"], got["pins_with_reason"], got["pins_with_check"]) == (4, 3, 4)
    assert got["changes"] == {"bump": 1} and got["undo_flags"] == {"bump": 1}
    # the pin's reason names botocore, so the stand-in assumes botocore stays ==1.29.0
    [flag] = got["stale_flag_list"]
    assert flag["pin"] == "requirements.txt: urllib3<2" and flag["assumed"] == "botocore==1.29.0"
    assert flag["pin_changed_within_window"] is False  # the demo stops before anyone unpins it
