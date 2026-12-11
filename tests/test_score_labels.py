"""scripts/bench/score_labels.py: dt's reasons and origins against a hand-labelled set."""

import importlib.util
import subprocess
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/bench/score_labels.py"
spec = importlib.util.spec_from_file_location("score_labels", SCRIPT)
assert spec and spec.loader
score_labels = importlib.util.module_from_spec(spec)
spec.loader.exec_module(score_labels)

TEXT = """\
# The relay drops one message in three under load,
# so a send is tried a few times before it is set aside.
MAX_TRIES = 5
PAGE_SIZE = 100
"""


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=repo, check=True, capture_output=True, text=True
    ).stdout.strip()


def test_reasons_and_origins_are_scored(tmp_path: Path) -> None:
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "config", "user.name", "Committer")
    _git(tmp_path, "config", "user.email", "committer@example.com")
    (tmp_path / "limits.py").write_text(TEXT)
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "Add the limits")
    head = _git(tmp_path, "rev-parse", "HEAD")
    why = "The relay drops one message in three under load, so a send is tried a few times before"
    labels = {
        "head": head,
        "decisions": [
            {  # the whole comment block above: right
                "path": "limits.py",
                "snippet": "MAX_TRIES = 5",
                "expected_reason": why + " it is set aside.",
                "origin_follow_moves": head[:12],
            },
            {  # no source for a reason, and dt gives none: right
                "path": "limits.py",
                "snippet": "PAGE_SIZE = 100",
                "expected_reason": None,
                "origin_follow_moves": "0000000",
            },
            {"path": "limits.py", "snippet": "GONE = 1", "expected_reason": None},
        ],
    }
    counts, rows = score_labels.score(tmp_path, labels)
    assert counts["right (none)"] == 1
    assert counts["not detected"] == 1
    # today the reason is the comment's last line only (#136 C), so it counts as wrong
    assert counts["right"] + counts["wrong"] == 1
    assert (counts["origin right"], counts["origin wrong"]) == (1, 1)
    assert ("not detected", "GONE = 1") in rows
