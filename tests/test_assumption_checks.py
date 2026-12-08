import pytest

from decision_tracker.assumption_checks import (
    CheckKind,
    MemoryTree,
    Truth,
    evaluate,
    matches,
    reads,
    touches,
    validate,
)

DEP = CheckKind.DEPENDENCY


def dep(declared: str, assumption: str, file: str = "requirements.txt"):
    tree = MemoryTree({file: declared})
    return evaluate(DEP, {"package": "botocore", "specifier": assumption}, tree)


# dependency: both bounds ---------------------------------------------------------


@pytest.mark.parametrize(
    ("declared", "assumption", "want"),
    [
        ("botocore==1.29.0\nurllib3<2\n", "<1.31", Truth.TRUE),
        ("botocore==1.31.0\n", "<1.31", Truth.FALSE),
        ("botocore>=1.29,<1.31\n", "<1.31", Truth.TRUE),
        ("botocore>=1.29,<=1.31\n", "<1.31", Truth.FALSE),
        ("botocore>=1.29,<1.32\n", "<1.31", Truth.FALSE),
        ("botocore~=1.29.0\n", "<1.31", Truth.TRUE),  # [1.29.0, 1.30)
        ("botocore~=1.29\n", "<1.31", Truth.FALSE),  # [1.29, 2)
        ("botocore==1.29.*\n", "<1.31", Truth.TRUE),
        ("botocore>=1.29,<1.31\n", ">=1.28,<1.31", Truth.TRUE),
        ("botocore>=1.27,<1.31\n", ">=1.28,<1.31", Truth.FALSE),
        ("botocore==1.29.0\n", "!=1.29.0", Truth.FALSE),  # exact pin uses the full specifier
        ("Botocore == 1.29.0  # pinned\n", "<1.31", Truth.TRUE),  # name + comment normalised
    ],
)
def test_dependency_bounds(declared: str, assumption: str, want: Truth) -> None:
    assert dep(declared, assumption).value is want


def test_open_upper_bound_is_unknown_with_warning() -> None:
    r = dep("botocore>=1.29\n", "<1.31")
    assert r.value is Truth.UNKNOWN
    assert r.warning and "newer" in r.warning


def test_unbounded_declaration_is_unknown() -> None:
    r = dep("botocore\n", ">=1.28,<1.31")
    assert r.value is Truth.UNKNOWN
    assert r.warning and "newer" in r.warning and "older" in r.warning


def test_open_upper_bound_ok_when_assumption_has_none() -> None:
    assert dep("botocore>=1.29\n", ">=1.28").value is Truth.TRUE


def test_undeclared_is_unknown() -> None:
    r = dep("urllib3<2\n", "<1.31")
    assert r.value is Truth.UNKNOWN
    assert r.warning is None


def test_dependency_from_pyproject_and_setup_cfg() -> None:
    pyproject = '[project]\ndependencies = ["botocore>=1.29,<1.31"]\n'
    assert dep(pyproject, "<1.31", "pyproject.toml").value is Truth.TRUE
    setup = "[options]\ninstall_requires =\n    botocore==1.31.0\n"
    assert dep(setup, "<1.31", "setup.cfg").value is Truth.FALSE


def test_dependency_intersects_all_declarations() -> None:
    tree = MemoryTree(
        {"requirements.txt": "botocore>=1.29\n", "requirements-dev.txt": "botocore<1.31\n"}
    )
    r = evaluate(DEP, {"package": "botocore", "specifier": "<1.31"}, tree)
    assert r.value is Truth.TRUE


# pattern ---------------------------------------------------------------------------

TREE = MemoryTree(
    {
        "app/client.py": "import requests\nsession.verify = False  # HACK\n",
        "app/sub/util.py": "def helper():\n    return 1\n",
        "README.md": "verify = False\n",
        "settings.py": (
            "TIMEOUT: int = 30\nRETRIES = 3  # tuned\nclass Client:\n    def retry(self): ...\n"
        ),
        "config.ini": "pool_size = 10\n",
    }
)


def test_pattern_present_and_absent() -> None:
    present = {"regex": r"verify\s*=\s*False", "globs": ["app/**/*.py"], "expect": "present"}
    assert evaluate(CheckKind.PATTERN, present, TREE).value is Truth.TRUE
    absent = {**present, "expect": "absent"}
    assert evaluate(CheckKind.PATTERN, absent, TREE).value is Truth.FALSE
    elsewhere = {"regex": "^def helper", "globs": "app/*.py"}  # * doesn't cross directories
    assert evaluate(CheckKind.PATTERN, elsewhere, TREE).value is Truth.FALSE


# config_value ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("file", "name", "value", "want"),
    [
        ("settings.py", "TIMEOUT", "30", Truth.TRUE),
        ("settings.py", "RETRIES", "3", Truth.TRUE),
        ("settings.py", "RETRIES", "5", Truth.FALSE),
        ("settings.py", "MISSING", "1", Truth.FALSE),
        ("config.ini", "pool_size", "10", Truth.TRUE),
        ("gone.py", "X", "1", Truth.FALSE),
        ("broken.py", "X", "1", Truth.UNKNOWN),
    ],
)
def test_config_value(file: str, name: str, value: str, want: Truth) -> None:
    tree = MemoryTree({**{p: TREE.read(p) or "" for p in TREE.paths()}, "broken.py": "X = (\n"})
    params = {"file": file, "name": name, "value": value}
    assert evaluate(CheckKind.CONFIG_VALUE, params, tree).value is want


# symbol ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("qualname", "want"),
    [("Client", Truth.TRUE), ("Client.retry", Truth.TRUE), ("Client.nope", Truth.FALSE)],
)
def test_symbol(qualname: str, want: Truth) -> None:
    params = {"file": "settings.py", "qualname": qualname}
    assert evaluate(CheckKind.SYMBOL, params, TREE).value is want


def test_symbol_missing_file_is_false() -> None:
    params = {"file": "nope.py", "qualname": "f"}
    assert evaluate(CheckKind.SYMBOL, params, TREE).value is Truth.FALSE


# reads + validation ----------------------------------------------------------------


def test_reads_derived_from_type_and_params() -> None:
    assert reads(DEP, {"package": "x", "specifier": "<1"}) == [
        "requirements*.txt",
        "pyproject.toml",
        "setup.cfg",
    ]
    assert reads(CheckKind.PATTERN, {"regex": "x", "globs": ["a/**/*.py"]}) == ["a/**/*.py"]
    assert reads(CheckKind.CONFIG_VALUE, {"file": "s.py", "name": "A", "value": "1"}) == ["s.py"]
    assert reads(CheckKind.SYMBOL, {"file": "m.py", "qualname": "f"}) == ["m.py"]


def test_touches() -> None:
    dep_reads = reads(DEP, {"package": "botocore", "specifier": "<1.31"})
    assert touches(dep_reads, ["requirements.txt"])
    assert touches(dep_reads, ["requirements-dev.txt"])
    assert not touches(dep_reads, ["app/requirements.txt", "app/client.py"])
    assert matches("app/**/*.py", "app/client.py")
    assert matches("app/**/*.py", "app/sub/util.py")


@pytest.mark.parametrize(
    ("kind", "params"),
    [
        (DEP, {"package": "botocore"}),
        (DEP, {"package": "botocore", "specifier": "<<1"}),
        (CheckKind.PATTERN, {"regex": "(", "globs": ["*"]}),
        (CheckKind.PATTERN, {"regex": "x", "globs": ["*"], "expect": "maybe"}),
        (CheckKind.CONFIG_VALUE, {"file": "s.py", "name": "A"}),
        (CheckKind.SYMBOL, {"file": "s.py"}),
    ],
)
def test_validate_rejects_bad_params(kind: CheckKind, params: dict[str, str]) -> None:
    with pytest.raises(ValueError):
        validate(kind, params)


# edge cases found while filling coverage (T6) ---------------------------------------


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
