"""scripts/bench/score_labels.py: dt's reasons and origins against a hand-labelled set."""

import importlib.util
import os
import subprocess
from pathlib import Path

import pytest

from decision_tracker import reasons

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
TIMEOUT_S = 30  # the gateway closes idle connections after 30 s
x = load(a)  # type: ignore[arg-type]
x = load(a)  # type: ignore[arg-type]
"""
COMMENT = "The relay drops one message in three under load, so a send is tried a few times"


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=repo, check=True, capture_output=True, text=True
    ).stdout.strip()


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, str]:
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "config", "user.name", "Committer")
    _git(tmp_path, "config", "user.email", "committer@example.com")
    (tmp_path / "limits.py").write_text(TEXT)
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "Add the limits")
    return tmp_path, _git(tmp_path, "rev-parse", "HEAD")


def _item(snippet: str, expected: str | None, **more: object) -> dict:
    return {"path": "limits.py", "snippet": snippet, "expected_reason": expected, **more}


def test_every_verdict_is_counted(repo: tuple[Path, str]) -> None:
    path, head = repo
    labels = {
        "head": head,
        "decisions": [
            # dt gives the inline comment: right
            _item(
                "TIMEOUT_S = 30  # the gateway closes idle connections after 30 s",
                "the gateway closes idle connections after 30 s",
                origin_follow_moves=head[:12],
            ),
            # no source, none given: right (none)
            _item("PAGE_SIZE = 100", None, origin_follow_moves="0000000"),
            # the expected reason is the whole comment; dt gives only part of it: wrong
            _item("MAX_TRIES = 5", COMMENT + " before it is set aside."),
            # dt gives a reason where there should be none: wrong (should be none)
            _item("TIMEOUT_S = 30  # the gateway closes idle connections after 30 s", None),
            # a reason exists but dt gives none: missing
            _item("PAGE_SIZE = 100", "the API pages at 100"),
            _item("GONE = 1", None),
        ],
    }
    counts, rows = score_labels.score(path, labels)
    assert counts["right (none)"] == 1
    assert counts["wrong (should be none)"] == 1
    assert counts["missing"] == 1
    assert counts["not detected"] == 1
    assert (counts["origin right"], counts["origin wrong"]) == (1, 1)
    assert ("not detected", "GONE = 1") in rows
    # MAX_TRIES: right once dt reads the whole comment block (#136 C), wrong until then
    assert counts["right"] + counts["wrong"] == 2


def test_a_repeated_snippet_is_matched_by_its_line(
    repo: tuple[Path, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    path, head = repo
    line = "x = load(a)  # type: ignore[arg-type]"
    seen: list[int] = []
    real = score_labels.reasons.find_reason

    def spy(repo_path: Path, d: object, *args: object, **kwargs: object) -> object:
        seen.append(d.line)  # type: ignore[attr-defined]
        return real(repo_path, d, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(score_labels.reasons, "find_reason", spy)
    labels = [_item(line, None, line=7), _item(line, None, line=99), _item(line, None)]
    counts, _ = score_labels.score(path, {"head": head, "decisions": labels})
    assert seen == [7]  # line 7's decision, not the first one with that snippet
    assert counts["not detected"] == 2  # no decision on line 99; no line given, two match


def test_the_llm_pass_is_off(repo: tuple[Path, str], monkeypatch: pytest.MonkeyPatch) -> None:
    """With a key in the environment, the reason finder would send the labelled code to the
    API. The script removes it, so the LLM pass (which checks for the key) never runs."""
    path, head = repo
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-not-a-real-key")
    keys: list[str | None] = []

    def spy(*args: object, **kwargs: object) -> None:
        # never the real pass: a regression would otherwise call the API before failing
        keys.append(os.environ.get("ANTHROPIC_API_KEY"))

    monkeypatch.setattr(reasons, "_llm_reason", spy)
    labels = {"head": head, "decisions": [_item("PAGE_SIZE = 100", None)]}
    counts, _ = score_labels.score(path, labels)
    assert keys and all(k is None for k in keys)
    assert counts["right (none)"] == 1


@pytest.mark.parametrize(
    ("labels", "message"),
    [
        ({"decisions": []}, "no 'head'"),
        ({"head": "0" * 40, "decisions": []}, "is not a commit"),
        ({"head": "HEAD", "decisions": [{"path": "limits.py"}]}, "needs a path and a snippet"),
    ],
)
def test_bad_labels_say_what_is_wrong(repo: tuple[Path, str], labels: dict, message: str) -> None:
    with pytest.raises(score_labels.LabelsError, match=message):
        score_labels.score(repo[0], labels)


def test_an_origin_that_cannot_be_blamed_is_unknown(
    repo: tuple[Path, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    path, head = repo
    real = score_labels.reasons.find_reason

    def no_blame(*args: object, **kwargs: object) -> object:
        return real(*args, **kwargs).model_copy(update={"commit": None})  # type: ignore[arg-type]

    monkeypatch.setattr(score_labels.reasons, "find_reason", no_blame)
    labels = {"head": head, "decisions": [_item("PAGE_SIZE = 100", None, origin_follow_moves="a")]}
    counts, _ = score_labels.score(path, labels)
    assert counts["origin unknown"] == 1
    assert counts["origin right"] == counts["origin wrong"] == 0
