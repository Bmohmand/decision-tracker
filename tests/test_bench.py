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
    assert replay.is_routine("build(deps): bump httpx from 0.27 to 0.28")
    assert not replay.is_routine("TODO: remove this pin after upgrading Starlette 0.31.1")
    assert not replay.is_routine(None)
    # real reasons that merely start with a bump-ish word
    assert not replay.is_routine("Pin urllib3<2: botocore 1.29 breaks on urllib3 2.0")
    assert not replay.is_routine("Pinning numpy until the C API settles")
    assert not replay.is_routine("Updated the cap because 0.47 broke streaming")


def _pin(name: str, changed: list[int], given_up: list[int]):
    from decision_tracker.models import Decision, DecisionKind

    d = Decision(id=name, kind=DecisionKind.VERSION_PIN, path="r.txt", line=1, snippet=name)
    pin = replay.Pin("r.txt", name, "<2", d, 0, "c0", None)
    pin.changed_at, pin.given_up_at = changed, given_up
    return pin


def test_score_windows_and_precision() -> None:
    # history of 200 commits (last index 199), window 50
    a = _pin("a", changed=[30], given_up=[30])  # flagged at 10, given up 20 later: strict hit
    b = _pin("b", changed=[80], given_up=[])  # flagged at 20, bumped 60 later: outside window
    c = _pin("c", changed=[], given_up=[])  # flagged at 170: too recent to score
    d = _pin("d", changed=[190], given_up=[])  # flagged at 160, changed 30 later: loose hit
    flags = [{"index": i, "_pin": p} for i, p in [(10, a), (20, b), (170, c), (160, d)]]
    events = [
        {"what": "unpinned", "undo_flag": True, "had_reason": True, "stale_before": True},
        {"what": "dropped", "undo_flag": True, "had_reason": False, "stale_before": False},
        {"what": "bump", "undo_flag": True, "had_reason": False, "stale_before": False},
    ]
    got = replay.score([a, b, c, d], events, flags, commits=200, touching=40, window=50)
    assert got["stale_flags"] == 4 and got["stale_flags_too_recent"] == 1
    assert got["stale_flags_followed_by_change"] == 2  # a and d, of 3 scored
    assert got["stale_flags_followed_by_give_up"] == 1  # a
    assert (got["stale_precision_pct"], got["stale_strict_precision_pct"]) == (66.7, 33.3)
    # dropped counts as given up, on the recall side too
    assert got["given_up"] == 2 and got["stale_recall_pct"] == 50.0
    assert got["undo_flags_on_bumps_pct"] == 33.3
    assert got["distinct_pins"] == 4


def test_replay_of_the_demo_repo_flags_the_urllib3_pin(
    demo_repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)  # no LLM pass in the reason finder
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
