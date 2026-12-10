from decision_tracker.detectors import detect_text
from decision_tracker.models import Decision, DecisionKind, Level


def kinds(path: str, text: str) -> list[DecisionKind]:
    return [d.kind for d in detect_text(path, text)]


def test_requirements_pins():
    text = "fastapi==0.115.0\nrequests>=2.31\nurllib3<2\n# comment==1\n-r other.txt\n"
    ds = detect_text("requirements.txt", text)
    assert [d.snippet for d in ds] == ["fastapi==0.115.0", "urllib3<2"]
    assert all(d.level is Level.REPO for d in ds)


def test_a_cap_after_a_floor_is_a_pin():
    # found by the replay benchmark (#42): fastapi's `starlette>=0.40.0,<0.47.0` was invisible
    reqs = "starlette>=0.40.0,<0.47.0\nrequests>=2.31\nhttpx >=0.23.0, <0.29.0  # cap\nx>=1,>0.5\n"
    ds = detect_text("requirements.txt", reqs)
    assert [d.snippet for d in ds] == [
        "starlette>=0.40.0,<0.47.0",
        "httpx >=0.23.0, <0.29.0  # cap",
    ]
    toml = (
        'dependencies = [\n  "starlette>=0.40.0,<0.47.0",\n  "pydantic>=1.7.4,!=1.8,<3.0.0",\n'
        '  "typing-extensions>=4.8.0",\n  "anyio >=3.6.2",\n]\nrequires-python = ">=3.8"\n'
    )
    assert [d.line for d in detect_text("pyproject.toml", toml)] == [2, 3]


def test_range_pins_get_an_undo_check():
    from decision_tracker.checks import build_check, evaluate

    [d] = detect_text("pyproject.toml", '  "starlette>=0.40.0,<0.47.0",\n')
    check = build_check(d)
    assert check is not None and check.params["package"] == "starlette"
    assert evaluate(check, '  "starlette>=0.40.0,<0.47.0",\n').passed
    raised = evaluate(check, '  "starlette>=0.40.0,<0.48.0",\n')
    assert not raised.passed and "<0.48.0" in raised.detail


def test_raising_only_the_floor_is_not_an_undo():
    # Dependabot-style floor bumps keep the cap, which is the decision
    from decision_tracker.checks import build_check, evaluate

    [d] = detect_text("requirements.txt", "starlette>=0.40.0,<0.47.0\n")
    check = build_check(d)
    assert check is not None
    assert evaluate(check, "starlette>=0.41.0,<0.47.0\n").passed
    assert evaluate(check, "starlette>=0.41.0,<0.47.0,!=0.45.1\n").passed  # tighter is fine
    assert not evaluate(check, "starlette>=0.40.0\n").passed  # cap dropped
    [exact] = detect_text("requirements.txt", "botocore==1.29.0\n")
    exact_check = build_check(exact)
    assert exact_check is not None
    assert not evaluate(exact_check, "botocore==1.31.0\n").passed


def test_check_targets_the_package_that_is_held_back():
    from decision_tracker.checks import build_check, evaluate

    line = 'deps = ["requests>=2", "b>=1,<2"]\n'
    [d] = detect_text("pyproject.toml", line)
    check = build_check(d)
    assert check is not None and check.params["package"] == "b"
    assert evaluate(check, line).passed
    assert not evaluate(check, 'deps = ["requests>=2", "b>=1,<3"]\n').passed


def test_exclusions_count_the_same_in_both_file_styles():
    assert kinds("requirements.txt", "a>=1,!=1.5\n") == [DecisionKind.VERSION_PIN]
    assert kinds("pyproject.toml", '  "a>=1,!=1.5",\n') == [DecisionKind.VERSION_PIN]


def test_continuation_line_still_gets_a_check():
    from decision_tracker.checks import build_check

    [d] = detect_text("requirements.txt", "a>=1,<2 \\\n")
    assert d.snippet == "a>=1,<2 \\"  # snippet (and so the id) unchanged
    check = build_check(d)
    assert check is not None and check.params["specifier"] == "<2,>=1"


def test_long_lines_do_not_backtrack():
    import time

    for path, line in [
        ("pyproject.toml", '"a>=1' + " " * 50_000),
        ("pyproject.toml", '"a<1' + " " * 50_000),
        ("requirements.txt", "a>=" + " " * 50_000 + "x"),
        ("requirements.txt", "a<" + " " * 50_000 + "x"),
    ]:
        start = time.perf_counter()
        list(detect_text(path, line + "\n"))
        assert time.perf_counter() - start < 1, path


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


def test_markers_and_suppressions_inside_strings_are_ignored():
    text = (
        'a = "# HACK: not a comment"\n'
        "b = re.compile(r'#\\s*noqa\\b')\n"
        'c = """\n# NOTE inside a docstring\n"""\n'
        'd = f"# FIXME {a} # type: ignore"\n'
    )
    assert kinds("a.py", text) == []


def test_skip_inside_string_or_comment_is_ignored():
    text = (
        "s = \"@pytest.mark.skip(reason='x')\"\n"
        'f = f"@pytest.mark.skip {s}"\n'
        "# a @pytest.mark.skip belongs to its test\n"
    )
    assert kinds("a.py", text) == []


def test_real_comment_after_string_still_counts_and_keeps_full_snippet():
    text = 'x = "# HACK"  # noqa: E501\n'
    plain = detect_text("a.py", "x = 1  # noqa: E501\n")
    (d,) = detect_text("a.py", text)
    assert d.kind is DecisionKind.LINT_SUPPRESSION
    assert d.snippet == 'x = "# HACK"  # noqa: E501'
    assert d.id == Decision.make_id(d.kind, "a.py", d.snippet) and d.id != plain[0].id


def test_strings_still_matched_outside_python():
    assert kinds("a.js", 'const s = "x"; // HACK: vendor bug\n') == [DecisionKind.MARKER_COMMENT]


def test_untokenizable_python_falls_back_to_raw_text():
    assert kinds("a.py", 'x = "unterminated\n# HACK: still seen\n') == [DecisionKind.MARKER_COMMENT]


def test_tuning_constant_inside_docstring_is_ignored():
    text = '"""\nMAX_RETRIES = 5\n"""\nMAX_RETRIES = 3\n'
    assert [(d.kind, d.line) for d in detect_text("a.py", text)] == [
        (DecisionKind.TUNING_CONSTANT, 4)
    ]


def test_scan_skips_what_git_ignores(tmp_path):
    import subprocess

    from decision_tracker.detectors import detect_repo

    repo = tmp_path / "repo"
    repo.mkdir()

    def git(*args: str) -> None:
        subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)

    git("init", "-q")
    (repo / ".gitignore").write_text("build-out/\n.next/\nsub/ign/\n")
    (repo / "app.py").write_text("x = 1  # HACK: tracked\n")
    (repo / "new.py").write_text("y = 2  # HACK: untracked, not ignored\n")
    (repo / "ünï code.py").write_text("w = 4  # HACK: non-ASCII name with a space\n")
    for path in ("build-out/gen.py", ".next/types/validator.ts", "sub/ok.py", "sub/ign/i.py"):
        (repo / path).parent.mkdir(parents=True, exist_ok=True)
        (repo / path).write_text("z = 3  # HACK: somewhere\n")
    git("add", "app.py", ".gitignore")
    assert sorted(d.path for d in detect_repo(repo)) == [
        "app.py",
        "new.py",
        "sub/ok.py",
        "ünï code.py",
    ]
    # a folder inside the checkout uses git too: its ignored files stay out
    assert [d.path for d in detect_repo(repo / "sub")] == ["ok.py"]
    # not a git checkout at all: every file outside SKIP_DIRS, as before
    plain = tmp_path / "plain"
    (plain / "build").mkdir(parents=True)
    (plain / "a.py").write_text("x = 1  # HACK: here\n")
    (plain / "build" / "b.py").write_text("x = 1  # HACK: skipped dir\n")
    assert [d.path for d in detect_repo(plain)] == ["a.py"]


def test_folder_manifests_and_conftest_are_module_level():
    # spec 03 section 5: these configure their folder; at the repo root they are repo level
    [pin] = detect_text("services/api/requirements.txt", "urllib3<2\n")
    assert pin.level is Level.MODULE
    [toml] = detect_text("services/api/pyproject.toml", '  "starlette>=0.40.0,<0.47.0",\n')
    assert toml.level is Level.MODULE

    conftest = "import pytest\n\npytestmark = pytest.mark.skip(reason='needs the sandbox')\n"
    [skip] = detect_text("tests/integration/conftest.py", conftest)
    assert (skip.kind, skip.level) == (DecisionKind.SKIPPED_TEST, Level.MODULE)
    [root] = detect_text("conftest.py", conftest)
    assert root.level is Level.REPO

    # only module scope configures the folder: a function keeps function level, and a class
    # body is not module scope either
    init = (
        "# HACK: patch the client at import time\nX = 1\n\ndef f():\n    y = 1  # noqa: F841\n"
        "\nclass C:\n    z = 1  # noqa: E501\n"
    )
    for path, top in (
        ("payments/__init__.py", Level.MODULE),
        ("tests/conftest.py", Level.MODULE),
        ("conftest.py", Level.REPO),
        ("__init__.py", Level.FILE),
    ):
        hack, in_function, in_class = detect_text(path, init)
        assert (hack.level, in_function.level, in_function.symbol, in_class.level) == (
            top,
            Level.FUNCTION,
            "f",
            Level.FILE,
        ), path

    # a leading `./` is not a folder
    [dotted] = detect_text("./requirements.txt", "urllib3<2\n")
    assert (dotted.path, dotted.level) == ("requirements.txt", Level.REPO)


def test_pytestmark_skips_alone_or_in_a_list():
    text = (
        "import sys\nimport pytest\n\n"
        "pytestmark = [\n"
        "    pytest.mark.slow,\n"
        "    pytest.mark.skipif(sys.platform == 'win32', reason='posix only'),\n"
        "]\n\n"
        "marks = [pytest.mark.skip(reason='not a module-wide skip')]\n"
    )
    [d] = detect_text("tests/test_x.py", text)
    assert (d.kind, d.line, d.level) == (DecisionKind.SKIPPED_TEST, 6, Level.FILE)
    one_line = "import pytest\npytestmark = [pytest.mark.slow, pytest.mark.skip(reason='x')]\n"
    assert [d.line for d in detect_text("tests/test_y.py", one_line)] == [2]
    assert detect_text("tests/test_z.py", "import pytest\npytestmark = pytest.mark.slow\n") == []


def test_pytestmark_tracker_is_bounded():
    from decision_tracker.detectors import detect_skipped_tests

    later = "marks = [pytest.mark.skip(reason='not module-wide')]\n"
    # a bracket in a trailing comment is not counted (raw text: what a file that doesn't
    # tokenize falls back to)
    commented = "pytestmark = pytest.mark.slow  # see [EP-2231\n" + later
    assert list(detect_skipped_tests("tests/test_a.py", commented)) == []
    # a list that never closes ends at the next statement at column 0
    unclosed = "pytestmark = [\n    pytest.mark.skip(reason='x'),\nimport os\n" + later
    assert [d.line for d in detect_skipped_tests("tests/test_b.py", unclosed)] == [2]
    # ... or after 50 lines
    long = "pytestmark = [\n" + "    pytest.mark.slow,\n" * 60 + "    pytest.mark.skip(),\n"
    assert list(detect_skipped_tests("tests/test_c.py", long)) == []
    # inside a triple-quoted string it is text, not a skip
    doc = '"""Example:\n\npytestmark = pytest.mark.skip(reason="x")\n"""\nimport pytest\n'
    assert detect_text("tests/test_d.py", doc) == []
