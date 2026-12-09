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


def test_source_kinds() -> None:
    kinds = [
        (None, "none"),
        ("inline comment", "inline"),
        ("commit abc1234", "commit"),
        ("PR #12", "PR"),
        ("PR #12 review", "PR review"),
        ("issue #7 via PR #12", "issue"),
    ]
    for source, want in kinds:
        assert replay.source_kind(source) == want


def _fake_for(repo: Path, **kwargs):
    """A FakeGitHub where PR #7 (closing issue #3) is behind the demo's first commit, which
    pins fastapi and says nothing about it ("Initial payments client")."""
    from decision_tracker.github import FakeGitHub

    sha = subprocess.run(
        ["git", "-C", str(repo), "rev-list", "--max-parents=0", "HEAD"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    pr = {
        "number": 7,
        "title": "Dependency cap",
        "body": "Closes #3",
        "merged_at": "2024-01-01T00:00:00Z",
        "user": {"login": "alice"},
        "base": {"ref": "main", "repo": {"default_branch": "main"}},
    }
    issue = {
        "title": "Docs build fails",
        "body": "fastapi 0.116 changes the OpenAPI output, so it stays on 0.115 for now.",
        "user": {"login": "bob"},
    }
    return FakeGitHub(pulls={sha: [pr]}, issues={3: issue}, **kwargs)


def _demo_clone(demo_repo: Path, tmp_path: Path) -> Path:
    repo = tmp_path / "r"
    subprocess.run(["git", "clone", "-q", str(demo_repo), str(repo)], check=True)
    return repo


def test_replay_with_github_reports_before_and_after(
    demo_repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    repo = _demo_clone(demo_repo, tmp_path)
    plain = replay.replay(repo)
    assert "before" not in plain and "thread_reason_list" not in plain  # no GitHub: as it was
    got = replay.replay(repo, github=_fake_for(repo))
    # "before" is the run without GitHub, pin for pin
    assert got["before"]["reason_sources"] == plain["reason_sources"]
    assert got["before"]["pins_with_real_reason"] == plain["pins_with_real_reason"]
    assert got["pins"] == plain["pins"]
    [row] = got["thread_reason_list"]
    assert (row["pin"], row["source"]) == ("fastapi==0.115.0", "issue #3 via PR #7")
    assert row["reason"].startswith("fastapi 0.116 changes the OpenAPI output")
    assert got["reason_sources"]["issue"] == 1
    assert got["pins_with_real_reason"] == plain["pins_with_real_reason"] + 1
    # only the pin with no reason asked GitHub: a commit message that says why keeps priority
    assert (got["pins_needing_lookup"], got["pins_lookup_answered"]) == (1, 1)
    assert got["thread_reasons_replacing"] == {"none": 1} and got["thread_reasons_real"] == 1


def test_replay_counts_pins_the_budget_did_not_reach(
    demo_repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    repo = _demo_clone(demo_repo, tmp_path)
    plain = replay.replay(repo)
    got = replay.replay(repo, github=_fake_for(repo, max_calls=0))
    assert (got["pins_needing_lookup"], got["pins_lookup_answered"]) == (1, 0)
    # nothing was reached, so nothing changed
    assert got["reason_sources"] == plain["reason_sources"] == got["before"]["reason_sources"]
    assert got["thread_reason_list"] == []


def test_github_score_and_sample() -> None:
    def pin(name: str, source: str | None, reason: str | None, answered: bool | None):
        p = _pin(name, [], [])
        p.before = p.decision.model_copy()
        p.decision.reason, p.decision.reason_source = reason, source
        p.answered = answered
        return p

    a = pin("a", "PR #5", "a 2.0 breaks uploads", True)
    b = pin("b", "PR #5 review", "Bump b from 1 to 2", True)  # from a thread, still routine
    c = pin("c", "issue #2 via PR #5", "c must stay below 2 for py3.8", True)
    d = pin("d", None, None, False)  # the budget ran out
    e = pin("e", "inline comment", "pinned until the fix ships", None)
    e.before = e.decision.model_copy()
    b.before.reason, b.before.reason_source = "Bump b from 1 to 2", "commit abc1234"
    got = replay.github_score([a, b, c, d, e])
    assert got["before"]["reason_sources"] == {"none": 3, "commit": 1, "inline": 1}
    assert got["before"]["pins_with_real_reason"] == 1
    assert (got["pins_needing_lookup"], got["pins_lookup_answered"]) == (4, 3)
    assert got["thread_reasons_replacing"] == {"none": 2, "commit": 1}
    assert got["thread_reasons_real"] == 2
    assert [r["source"] for r in got["thread_reason_list"]] == [
        "PR #5",
        "PR #5 review",
        "issue #2 via PR #5",
    ]
    assert replay.github_score([_pin("z", [], [])]) == {}

    runs = [{"repo": "o/r", **got}, {"repo": "o/s", **got}, {"repo": "o/t"}]
    first = replay.draw_sample(runs, 4, seed=7)
    assert first == replay.draw_sample(list(reversed(runs)), 4, seed=7)  # order-independent
    assert len(first) == 4 and {r["repo"] for r in first} <= {"o/r", "o/s"}
    assert len(replay.draw_sample(runs, 30, seed=7)) == 6  # never more than there are
