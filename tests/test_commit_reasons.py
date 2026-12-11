"""#134: a commit message names the line only where it really names something on it."""

import subprocess
from pathlib import Path

import pytest

from decision_tracker import reasons
from decision_tracker.detectors import detect_text

SUPPRESSED = 'assert doc.find("x").status == "done"  # type: ignore[union-attr]'
SQUASH = """feat: add the store, the parser and the CLI (#2)

* the store keeps every item in one table
* the parser reads the file so the CLI can find what changed
* tests for the parser; everything is done in one place
"""


@pytest.mark.parametrize(
    ("snippet", "message"),
    [
        (SUPPRESSED, SQUASH),  # "find", "done" as ordinary words in prose
        (SUPPRESSED, "Tidy the status page"),
        # a comparison isn't a pin: `status` here is a plain word, not a package name
        ("assert x.status == 2  # type: ignore[union-attr]", "Tidy the status page"),
        ("x = items.find(key)  # noqa: E501", "Find the slow path and fix it"),
        # prose between two code spans isn't a code span (#137 review)
        (SUPPRESSED, "Use `parse` so we can find the item; see `load`"),
        (SUPPRESSED, 'Rename "parse"; now we find it faster, see "load"'),
    ],
)
def test_a_plain_word_in_prose_does_not_name_the_line(snippet: str, message: str) -> None:
    assert not reasons._mentions_snippet(snippet, message)


@pytest.mark.parametrize(
    ("snippet", "message"),
    [
        # a plain word written as code
        (SUPPRESSED, "Silence pyright on `doc.find` until the stubs know it can't be None"),
        (SUPPRESSED, "doc.find returns Optional; the test knows the item exists"),
        (SUPPRESSED, "find() returns Optional here, the test knows the item is there"),
        (SUPPRESSED, 'The "status" field is optional in the stub'),
        # identifiers that aren't plain words count as before
        ("MAX_TRIES = 5", "Raise MAX_TRIES: the relay drops one message in three"),
        ("items = parse_items(text)  # noqa: E501", "parse_items: keep long lines readable"),
        ("client = Session()  # noqa: F841", "Keep the Session alive for the pool"),
        # a pin's package name, and each part of it, counts as before
        ("requests==2.31.0", "Pin requests: 2.32 breaks the proxy auth"),
        ("pre-commit >=2.17.0", "Docs preview for commit 91bae19"),
        # a pin needs no digit after the operator, as in the detector
        ("widget==dev", "Pin widget to the dev build"),
        ('    "types-widget ==3.6.0",', "types widget stubs for the new release"),
    ],
)
def test_names_that_read_as_code_still_count(snippet: str, message: str) -> None:
    assert reasons._mentions_snippet(snippet, message)


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=repo, check=True, capture_output=True, text=True
    ).stdout.strip()


def test_a_squash_merge_is_not_the_reason_for_a_suppression(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)  # the reason finder, no LLM pass
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "config", "user.name", "Committer")
    _git(tmp_path, "config", "user.email", "committer@example.com")
    text = f"def test_store(doc):\n    {SUPPRESSED}\n"
    (tmp_path / "test_store.py").write_text(text)
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", SQUASH)
    [d] = [d for d in detect_text("test_store.py", text) if "type: ignore" in d.snippet]
    found = reasons.find_reason(tmp_path, d, text)
    assert found.reason is None and found.reason_source is None
