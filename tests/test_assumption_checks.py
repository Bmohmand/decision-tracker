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


def test_falsy_config_values_are_valid_and_compare() -> None:
    tree = MemoryTree({"s.py": "DEBUG = False\nRETRIES = 0\n"})
    for name, value in (("DEBUG", False), ("RETRIES", 0)):
        params = {"file": "s.py", "name": name, "value": value}
        validate(CheckKind.CONFIG_VALUE, params)
        assert evaluate(CheckKind.CONFIG_VALUE, params, tree).value is Truth.TRUE


# dependency: a subfolder manifest (`file`, spec 03 slice 03-2) ------------------------


def test_dependency_file_reads_only_that_manifest():
    tree = MemoryTree(
        {
            "requirements.txt": "botocore==1.31.0\n",
            "services/api/requirements.txt": "botocore==1.29.0\n",
            "services/web/pyproject.toml": '[project]\ndependencies = ["botocore>=1.33,<2"]\n',
            "services/job/setup.cfg": "[options]\ninstall_requires =\n    botocore==1.30.0\n",
        }
    )

    def at(file: str | None, specifier: str = "<1.31") -> Truth:
        params = {"package": "botocore", "specifier": specifier}
        return evaluate(DEP, params if file is None else {**params, "file": file}, tree).value

    assert at(None) is Truth.FALSE  # without `file`: the root manifests, as before
    assert at("services/api/requirements.txt") is Truth.TRUE
    assert at("services/web/pyproject.toml") is Truth.FALSE
    assert at("services/job/setup.cfg") is Truth.TRUE
    missing = evaluate(
        DEP, {"package": "botocore", "specifier": "<2", "file": "nope/requirements.txt"}, tree
    )
    assert missing.value is Truth.UNKNOWN and "nope/requirements.txt" in missing.detail

    params = {"package": "botocore", "specifier": "<1.31", "file": "services/api/requirements.txt"}
    assert reads(DEP, params) == ["services/api/requirements.txt"]
    assert touches(reads(DEP, params), ["services/api/requirements.txt"])
    assert not touches(reads(DEP, params), ["requirements.txt"])


@pytest.mark.parametrize(
    "file",
    [
        "../requirements.txt",
        "/etc/requirements.txt",
        "a/../requirements.txt",
        "services/api/x.py",
        "services/api/",
        "./requirements.txt",
        "a//setup.cfg",
        "",
        3,
        "services/*/requirements.txt",
        "a/requirements?.txt",
        "a/[ab]/setup.cfg",
        " a/setup.cfg",
        "a /setup.cfg",
        "a/setup.cfg ",
        "C:/repo/requirements.txt",
        "..\\requirements.txt",
        "a\\requirements.txt",
    ],
)
def test_dependency_file_must_be_a_manifest_inside_the_repo(file):
    with pytest.raises(ValueError, match="file must be"):
        validate(DEP, {"package": "botocore", "specifier": "<1.31", "file": file})


def test_one_inside_the_repo_rule_for_manifests_and_anchors():
    # `is_manifest` and the `decision` anchor share `_repo_relative`: what it rejects, both reject
    from decision_tracker.assumption_checks import _repo_relative, is_manifest

    for path in (
        "",
        "/x/setup.cfg",
        "C:/setup.cfg",
        "../setup.cfg",
        "a/./setup.cfg",
        "a\\..\\setup.cfg",
    ):
        assert _repo_relative(path) is None and not is_manifest(path)
    assert _repo_relative("a\\b/setup.cfg") == ["a", "b", "setup.cfg"]
    assert _repo_relative("a/setup.cfg") == ["a", "setup.cfg"] and is_manifest("a/setup.cfg")


def test_dependency_file_accepts_known_manifests():
    for file in ("requirements-dev.txt", "services/api/pyproject.toml", "a/b/setup.cfg"):
        validate(DEP, {"package": "botocore", "specifier": "<1.31", "file": file})
