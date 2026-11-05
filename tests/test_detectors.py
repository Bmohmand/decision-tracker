from decision_tracker.detectors import detect_text
from decision_tracker.models import DecisionKind, Level


def kinds(path: str, text: str) -> list[DecisionKind]:
    return [d.kind for d in detect_text(path, text)]


def test_requirements_pins():
    text = "fastapi==0.115.0\nrequests>=2.31\nurllib3<2\n# comment==1\n-r other.txt\n"
    ds = detect_text("requirements.txt", text)
    assert [d.snippet for d in ds] == ["fastapi==0.115.0", "urllib3<2"]
    assert all(d.level is Level.REPO for d in ds)


def test_pyproject_pins():
    text = 'dependencies = [\n  "pydantic<3",\n  "httpx>=0.27",\n]\n'
    assert kinds("pyproject.toml", text) == [DecisionKind.VERSION_PIN]


def test_suppressions_and_markers():
    text = "x = 1  # noqa: E501\ny = f()  # type: ignore\n# HACK: vendor bug\n# NOTES.md\n"
    assert kinds("a.py", text) == [
        DecisionKind.LINT_SUPPRESSION,
        DecisionKind.LINT_SUPPRESSION,
        DecisionKind.MARKER_COMMENT,
    ]  # "NOTES.md" is not a NOTE marker


def test_note_without_colon_is_matched():
    assert kinds("a.py", "# NOTE vendor p99 is 30s\n") == [DecisionKind.MARKER_COMMENT]


def test_skipped_test_is_function_level():
    text = "import pytest\n\n@pytest.mark.skip(reason='x')\ndef test_a():\n    pass\n"
    (d,) = detect_text("tests/test_a.py", text)
    assert d.kind is DecisionKind.SKIPPED_TEST
    assert d.symbol == "test_a" and d.level is Level.FUNCTION


def test_tuning_constant_only_for_knob_names():
    text = "RETRY_TIMEOUT_S = 37\nVERSION = 3\nMAX_BATCH_SIZE: int = 500\n"
    ds = detect_text("cfg.py", text)
    assert [d.snippet for d in ds] == ["RETRY_TIMEOUT_S = 37", "MAX_BATCH_SIZE: int = 500"]
    assert all(d.level is Level.FILE for d in ds)


def test_ids_stable_across_line_moves():
    a = detect_text("a.py", "# HACK: x y z\n")[0]
    b = detect_text("a.py", "\n\n# HACK: x y z\n")[0]
    assert a.id == b.id and a.line != b.line
