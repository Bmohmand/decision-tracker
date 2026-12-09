"""The alpha UNDO checks in `checks.py`: built from the anchor line, evaluated on file text."""

from decision_tracker.checks import build_check, evaluate
from decision_tracker.models import CheckType, Decision, DecisionKind


def _d(kind: DecisionKind, snippet: str, path: str = "requirements.txt") -> Decision:
    return Decision(id="x", kind=kind, path=path, line=1, snippet=snippet)


def test_version_pin_check_reads_quoted_pyproject_lines() -> None:
    check = build_check(
        _d(DecisionKind.VERSION_PIN, '  "Urllib3<2",  # botocore', "pyproject.toml")
    )
    assert check is not None and check.type is CheckType.VERSION_CONSTRAINT
    assert check.params == {"package": "urllib3", "specifier": "<2"}
    assert evaluate(check, 'dependencies = [\n  "urllib3<2",\n]\n').passed


def test_no_check_when_the_line_does_not_parse() -> None:
    assert build_check(_d(DecisionKind.VERSION_PIN, "-r base.txt")) is None
    assert build_check(_d(DecisionKind.TUNING_CONSTANT, "timeout = 5", "a.py")) is None  # not CAPS


def test_version_pin_changed_removed_or_unpinned() -> None:
    check = build_check(_d(DecisionKind.VERSION_PIN, "urllib3<2"))
    assert check is not None
    assert evaluate(check, "requests>=2.31\nurllib3<2\n").passed
    changed = evaluate(check, "urllib3==2.2.3\n")
    assert not changed.passed and "from `<2` to `==2.2.3`" in changed.detail
    unpinned = evaluate(check, "urllib3\n")
    assert not unpinned.passed and "unpinned" in unpinned.detail
    removed = evaluate(check, "requests>=2.31\n")
    assert not removed.passed and "was removed from requirements.txt" in removed.detail
    gone = evaluate(check, None)
    assert not gone.passed and "no longer exists" in gone.detail


def test_tuning_constant_changed_or_removed() -> None:
    check = build_check(
        _d(DecisionKind.TUNING_CONSTANT, "RETRY_TIMEOUT_S: int = 37  # p99", "a.py")
    )
    assert check is not None and check.params == {"name": "RETRY_TIMEOUT_S", "value": "37"}
    assert evaluate(check, "X = 1\nRETRY_TIMEOUT_S = 37  # other comment\n").passed
    changed = evaluate(check, "RETRY_TIMEOUT_S = 5\n")
    assert not changed.passed and "from 37 to 5" in changed.detail
    removed = evaluate(check, "X = 1\n")
    assert not removed.passed and "was removed" in removed.detail


def test_other_kinds_check_that_the_line_is_still_there() -> None:
    check = build_check(
        _d(DecisionKind.MARKER_COMMENT, "    time.sleep(2)  # HACK: rate limit", "a.py")
    )
    assert check is not None and check.type is CheckType.PATTERN_PRESENT
    reindented = evaluate(check, "def f():\n        time.sleep(2)  # HACK: rate limit\n")
    assert reindented.passed  # a change of indent alone is not an undo
    assert not evaluate(check, "def f():\n    pass\n").passed
