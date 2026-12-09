"""Edge cases of the assumption checks, written to fill coverage (#37); none found a bug."""

import pytest

from decision_tracker.assumption_checks import CheckKind, MemoryTree, Truth, evaluate, matches

DEP = CheckKind.DEPENDENCY


def dep(declared: str, assumption: str, file: str = "requirements.txt"):
    tree = MemoryTree({file: declared})
    return evaluate(DEP, {"package": "botocore", "specifier": assumption}, tree)


@pytest.mark.parametrize(
    ("declared", "assumption", "want"),
    [
        ("botocore>=1.29,!=1.30.0,<1.31\n", "<1.31", Truth.TRUE),  # a `!=` hole isn't a bound
        ("botocore>=1.29,<1.31\n", "!=1.30.0", Truth.TRUE),  # `!=` alone bounds nothing
        ("botocore==1.29.5\n", "~=1.29.0", Truth.TRUE),
        ("botocore>=1.29,<1.31\n", "~=1.29", Truth.TRUE),  # assumption [1.29, 2)
        ("botocore>=1.28,<1.31\n", "~=1.29", Truth.FALSE),
        ("botocore>1.28,<=1.30\n", ">1.28,<=1.30", Truth.TRUE),
        ("botocore>=1.28,<=1.30\n", ">1.28", Truth.FALSE),  # 1.28 itself is allowed
    ],
)
def test_dependency_operators(declared: str, assumption: str, want: Truth) -> None:
    assert dep(declared, assumption).value is want


def test_open_lower_bound_is_unknown_with_warning() -> None:
    r = dep("botocore<1.31\n", ">=1.28")
    assert r.value is Truth.UNKNOWN
    assert r.warning and "older" in r.warning and "newer" not in r.warning


def test_dependency_skips_lines_and_files_it_cannot_read() -> None:
    reqs = "-r base.txt\n--index-url https://example.com\nnot a requirement!!\nbotocore==1.29.0\n"
    assert dep(reqs, "<1.31").value is Truth.TRUE
    assert dep("[project\n", "<1.31", "pyproject.toml").value is Truth.UNKNOWN  # broken TOML
    assert dep("no section header\n", "<1.31", "setup.cfg").value is Truth.UNKNOWN
    extras = '[project.optional-dependencies]\naws = ["botocore==1.31.0"]\n'
    assert dep(extras, "<1.31", "pyproject.toml").value is Truth.FALSE


def test_glob_question_mark_and_double_star() -> None:
    assert matches("v?.py", "v1.py") and not matches("v?.py", "v10.py")
    assert not matches("v?.py", "v/.py")  # ? stays inside one directory, like *
    assert matches("app/**", "app/sub/util.py") and not matches("app/**", "lib/util.py")


def test_config_value_compares_literals_then_falls_back_to_text() -> None:
    tree = MemoryTree({"s.py": "MODE = 'fast'\nLIMIT = 1_000\n", "c.ini": "mode = fast  # tuned\n"})
    for file, name, value, want in [
        ("s.py", "MODE", '"fast"', Truth.TRUE),  # quote style doesn't matter
        ("s.py", "LIMIT", "1000", Truth.TRUE),  # nor does 1_000 vs 1000
        ("c.ini", "mode", "fast", Truth.TRUE),  # not a Python literal: compared as text
        ("c.ini", "mode", "slow", Truth.FALSE),
    ]:
        params = {"file": file, "name": name, "value": value}
        assert evaluate(CheckKind.CONFIG_VALUE, params, tree).value is want, (file, name, value)


def test_symbol_in_a_file_that_does_not_parse_is_unknown() -> None:
    tree = MemoryTree({"m.py": "def f(:\n"})
    assert (
        evaluate(CheckKind.SYMBOL, {"file": "m.py", "qualname": "f"}, tree).value is Truth.UNKNOWN
    )
