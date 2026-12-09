"""The `semgrep` check kind (spec 05 §1, slice 05-1): params, rule, staging, result mapping."""

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

from decision_tracker import assumption_checks as ac
from decision_tracker import semgrep_check as sg
from decision_tracker.assumption_checks import CheckKind, MemoryTree, Truth

TREE = MemoryTree(
    {
        "payments/client.py": "import requests\nrequests.get(url)\n",
        "payments/api/refund.py": "requests.get(url, timeout=3)\n",
        "docs/readme.md": "requests.get(url)\n",
    }
)
ABSENT: dict[str, Any] = {
    "language": "python",
    "globs": ["payments/**/*.py"],
    "expect": "absent",
    "patterns": [
        {"pattern": "requests.get(...)"},
        {"pattern-not": "requests.get(..., timeout=$T, ...)"},
    ],
}
PRESENT: dict[str, Any] = {
    "language": "python",
    "globs": ["payments/**/*.py"],
    "expect": "present",
    "pattern": "requests.get(...)",
}


def output(*hits: tuple[str, int], errors: list[dict[str, Any]] | None = None, code: int = 0):
    results = [
        {"check_id": f"tmp.{sg.RULE_ID}", "path": path, "start": {"line": line, "col": 1}}
        for path, line in hits
    ]
    return sg.RunOutput(code, json.dumps({"results": results, "errors": errors or []}))


def run(params: dict[str, Any], out: sg.RunOutput | sg.SemgrepUnavailable, tree=TREE):
    fake = sg.FakeRunner(out)
    return sg.evaluate(params, tree, fake), fake


# ---------------------------------------------------------------- fake runner: result mapping


def test_match_is_true_for_present_and_false_for_absent() -> None:
    hit = output(("payments/client.py", 2))
    r, fake = run(PRESENT, hit)
    assert r.value is Truth.TRUE
    assert r.detail == "semgrep matched at payments/client.py:2 (expect present)"
    assert run(ABSENT, hit)[0].value is Truth.FALSE
    # only the files under the globs were handed to the runner
    [(rule, files)] = fake.calls
    assert sorted(files) == ["payments/api/refund.py", "payments/client.py"]
    assert rule == sg.build_rule(sg.parse(PRESENT))


def test_no_match_is_false_for_present_and_true_for_absent() -> None:
    r, _ = run(PRESENT, output())
    assert (r.value, r.detail) == (
        Truth.FALSE,
        "semgrep no match under payments/**/*.py (expect present)",
    )
    assert run(ABSENT, output())[0].value is Truth.TRUE


def test_detail_names_at_most_three_locations() -> None:
    hits = [("payments/client.py", n) for n in (9, 1, 5, 7, 3)]
    r, _ = run(ABSENT, output(*hits))
    assert r.detail == (
        "semgrep matched at payments/client.py:1, payments/client.py:3, payments/client.py:5"
        " and 2 more (expect absent)"
    )


def test_matches_outside_the_globs_are_dropped() -> None:
    r, _ = run(PRESENT, output(("docs/readme.md", 1), ("./payments/client.py", 2)))
    assert r.detail == "semgrep matched at payments/client.py:2 (expect present)"
    assert run(PRESENT, output(("docs/readme.md", 1)))[0].value is Truth.FALSE


@pytest.mark.parametrize(
    ("out", "says"),
    [
        (sg.SemgrepUnavailable("semgrep is not installed"), "not installed"),
        (sg.SemgrepUnavailable("semgrep timed out after 30 s"), "timed out"),
        (
            output(
                ("payments/client.py", 2),
                errors=[
                    {"type": "Syntax error", "path": "payments/api/refund.py", "level": "warn"}
                ],
            ),
            "Syntax error payments/api/refund.py",
        ),
        (output(errors=["boom"], code=2), "could not check"),
        (output(("payments/client.py", 2), code=2), "exited with 2"),
        (sg.RunOutput(2, "Traceback ..."), "no JSON output (exit 2)"),
        (sg.RunOutput(0, "[]"), "no JSON output"),
    ],
)
def test_no_clean_answer_is_unknown(out: sg.RunOutput | sg.SemgrepUnavailable, says: str) -> None:
    for params in (PRESENT, ABSENT):
        r, _ = run(params, out)
        assert r.value is Truth.UNKNOWN
        assert says in r.detail


def test_too_many_files_is_unknown_and_semgrep_is_not_run(monkeypatch: pytest.MonkeyPatch) -> None:
    many = MemoryTree({f"payments/f{i}.py": "x = 1\n" for i in range(sg.MAX_FILES + 1)})
    r, fake = run(PRESENT, output(), many)
    assert (r.value, r.detail, fake.calls) == (Truth.UNKNOWN, sg.TOO_MANY, [])
    monkeypatch.setattr(sg, "MAX_BYTES", 10)
    r, fake = run(PRESENT, output())
    assert (r.value, r.detail, fake.calls) == (Truth.UNKNOWN, sg.TOO_MANY, [])


def test_no_files_under_the_globs_needs_no_run() -> None:
    empty = MemoryTree({"docs/readme.md": "x"})
    r, fake = run(ABSENT, sg.SemgrepUnavailable("missing"), empty)
    assert (r.value, fake.calls) == (Truth.TRUE, [])
    assert run(PRESENT, sg.SemgrepUnavailable("missing"), empty)[0].value is Truth.FALSE


# ---------------------------------------------------------------- the three ac branches


def test_assumption_checks_has_semgrep_branches(monkeypatch: pytest.MonkeyPatch) -> None:
    ac.validate(CheckKind.SEMGREP, ABSENT)
    assert ac.reads(CheckKind.SEMGREP, ABSENT) == ["payments/**/*.py"]
    monkeypatch.setattr(sg, "runner", sg.FakeRunner(output(("payments/client.py", 2))))
    assert ac.evaluate(CheckKind.SEMGREP, ABSENT, TREE).value is Truth.FALSE
    # not the symbol rules it used to fall through to
    with pytest.raises(ValueError, match="semgrep check: language"):
        ac.validate(CheckKind.SEMGREP, {"file": "a.py", "qualname": "f"})


# ---------------------------------------------------------------- params + rule


def test_rule_is_built_by_us_with_hyphenated_keys() -> None:
    assert sg.build_rule(sg.parse(ABSENT)) == {
        "rules": [
            {
                "id": "dt-assumption",
                "message": "match",
                "severity": "INFO",
                "languages": ["python"],
                "patterns": ABSENT["patterns"],
            }
        ]
    }
    either = {**PRESENT, "pattern-either": ["a()", "b()"]}
    del either["pattern"]
    [rule] = sg.build_rule(sg.parse(either))["rules"]
    assert rule["pattern-either"] == ["a()", "b()"]
    assert "pattern" not in rule and "globs" not in rule and "expect" not in rule


def test_allowed_shapes_validate() -> None:
    clauses = [
        {"pattern-inside": "def $F(...): ..."},
        {"pattern-not-inside": "with lock: ..."},
        {"pattern": "x" * sg.MAX_PATTERN_CHARS},
    ]
    sg.parse({**ABSENT, "patterns": clauses, "language": "generic", "globs": ["a", "b/**"]})


DISALLOWED_KEYS = [
    "pattern-regex",
    "pattern-not-regex",
    "metavariable-regex",
    "metavariable-pattern",
    "metavariable-comparison",
    "fix",
    "mode",
    "pattern-sources",
    "pattern-sinks",
    "include",
    "exclude",
    "paths",
    "id",
    "message",
    "severity",
    "rules",
    "config",
    "pattern_either",
    "pattern_not",
]


@pytest.mark.parametrize("key", DISALLOWED_KEYS)
def test_every_disallowed_key_is_rejected(key: str) -> None:
    with pytest.raises(ValueError, match="semgrep check"):
        ac.validate(CheckKind.SEMGREP, {**PRESENT, key: "x"})
    with pytest.raises(ValueError, match="semgrep check"):
        ac.validate(CheckKind.SEMGREP, {**ABSENT, "patterns": [{"pattern": "f()", key: "x"}]})
    with pytest.raises(ValueError, match="semgrep check"):
        ac.validate(CheckKind.SEMGREP, {**ABSENT, "patterns": [{key: "x"}]})


def without(params: dict[str, Any], *keys: str) -> dict[str, Any]:
    return {k: v for k, v in params.items() if k not in keys}


@pytest.mark.parametrize(
    "params",
    [
        {**PRESENT, "config": "p/python"},  # a registry id
        {**PRESENT, "config": "https://semgrep.dev/c/p/python"},  # a URL
        {**without(PRESENT, "pattern"), "patterns": ["p/python"]},
        {**PRESENT, "pattern": "x" * (sg.MAX_PATTERN_CHARS + 1)},
        {**ABSENT, "patterns": [{"pattern-not": "x" * (sg.MAX_PATTERN_CHARS + 1)}]},
        {**ABSENT, "patterns": [{"pattern": "f()"}] * 9},
        {**ABSENT, "patterns": []},
        {**ABSENT, "patterns": [{}]},
        {**ABSENT, "patterns": [{"pattern": None}]},
        {**without(PRESENT, "pattern"), "pattern-either": ["f()"] * 9},
        {**without(PRESENT, "pattern"), "pattern-either": [{"pattern": "f()"}]},
        {**PRESENT, "patterns": [{"pattern": "f()"}]},  # two of the three
        without(PRESENT, "pattern"),  # none of the three
        {**PRESENT, "pattern": ""},
        {**PRESENT, "language": "ruby"},
        {**PRESENT, "expect": "maybe"},
        without(PRESENT, "expect"),
        {**PRESENT, "globs": []},
        {**PRESENT, "globs": "payments/*.py"},
        {**PRESENT, "globs": [f"d{i}/*.py" for i in range(6)]},
        {**PRESENT, "globs": ["a/**/b/**/*.py"]},
        {**PRESENT, "globs": [""]},
        {**PRESENT, "pattern": 3},
    ],
)
def test_bad_params_are_rejected(params: dict[str, Any]) -> None:
    with pytest.raises(ValueError, match="semgrep check"):
        ac.validate(CheckKind.SEMGREP, params)


# ---------------------------------------------------------------- the subprocess runner


def test_missing_binary_is_unknown(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DT_SEMGREP_BIN", "no-such-semgrep-binary")
    r = sg.evaluate(PRESENT, TREE, sg.SubprocessRunner())
    assert r.value is Truth.UNKNOWN
    assert "no-such-semgrep-binary is not installed" in r.detail


def test_subprocess_runner_stages_only_the_files_and_cleans_up(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: dict[str, Any] = {}

    def fake_run(cmd: list[str], **kw: Any) -> subprocess.CompletedProcess[str]:
        target = Path(kw["cwd"])
        seen.update(cmd=cmd, kw=kw, target=target)
        seen["staged"] = sorted(
            p.relative_to(target).as_posix() for p in target.rglob("*") if p.is_file()
        )
        seen["rule"] = json.loads(Path(cmd[3]).read_text(encoding="utf-8"))
        seen["text"] = (target / "payments/client.py").read_text(encoding="utf-8")
        return subprocess.CompletedProcess(cmd, 0, output(("payments/client.py", 2)).stdout, "")

    monkeypatch.setenv("DT_SEMGREP_BIN", "opengrep")
    monkeypatch.setattr(sg.shutil, "which", lambda name: f"/opt/bin/{name}")
    monkeypatch.setattr(sg.subprocess, "run", fake_run)
    r = sg.evaluate(PRESENT, TREE, sg.SubprocessRunner(timeout=7))

    assert r.value is Truth.TRUE
    rule_file = seen["cmd"][3]
    assert seen["cmd"] == [
        "/opt/bin/opengrep",
        "scan",
        "--config",
        rule_file,
        "--json",
        "--metrics=off",
        "--disable-version-check",
        "--max-target-bytes=0",
        ".",
    ]
    assert seen["staged"] == [".semgrepignore", "payments/api/refund.py", "payments/client.py"]
    assert seen["text"] == "import requests\nrequests.get(url)\n"
    assert seen["rule"] == sg.build_rule(sg.parse(PRESENT))
    # the rule file is local and outside the target; nothing goes through a shell
    assert Path(rule_file).name == "rule.json"
    assert not Path(rule_file).is_relative_to(seen["target"])
    assert seen["kw"]["timeout"] == 7
    assert "shell" not in seen["kw"]
    assert seen["kw"]["env"]["SEMGREP_SEND_METRICS"] == "off"
    assert not seen["target"].exists()


def test_subprocess_runner_timeout_and_start_failure_are_unknown(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def boom(exc: Exception):
        def fake_run(cmd: list[str], **kw: Any) -> subprocess.CompletedProcess[str]:
            raise exc

        return fake_run

    monkeypatch.setattr(sg.shutil, "which", lambda name: f"/opt/bin/{name}")
    monkeypatch.setattr(sg.subprocess, "run", boom(subprocess.TimeoutExpired("semgrep", 30)))
    r = sg.evaluate(ABSENT, TREE, sg.SubprocessRunner())
    assert (r.value, r.detail) == (Truth.UNKNOWN, "semgrep timed out after 30 s")
    monkeypatch.setattr(sg.subprocess, "run", boom(PermissionError("denied")))
    r = sg.evaluate(ABSENT, TREE, sg.SubprocessRunner())
    assert (r.value, r.detail) == (Truth.UNKNOWN, "semgrep could not start: denied")


def test_a_path_outside_the_target_is_never_written(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sg.shutil, "which", lambda name: f"/opt/bin/{name}")
    with pytest.raises(sg.SemgrepUnavailable, match="unsafe path"):
        sg.SubprocessRunner().run({}, {"../escape.py": "x"})


# ---------------------------------------------------------------- the real binary


@pytest.mark.semgrep
@pytest.mark.skipif(shutil.which("semgrep") is None, reason="semgrep is not installed")
def test_real_semgrep_every_get_has_a_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DT_SEMGREP_BIN", raising=False)
    real = sg.SubprocessRunner()
    r = sg.evaluate(ABSENT, TREE, real)
    assert (r.value, r.detail) == (
        Truth.FALSE,
        "semgrep matched at payments/client.py:2 (expect absent)",
    )
    fixed = MemoryTree({"payments/client.py": "import requests\nrequests.get(url, timeout=3)\n"})
    assert sg.evaluate(ABSENT, fixed, real).value is Truth.TRUE
    broken = MemoryTree({"payments/client.py": "def f(:\n    requests.get(url)\n"})
    assert sg.evaluate(ABSENT, broken, real).value is Truth.UNKNOWN
    in_tests = MemoryTree({"payments/tests/test_x.py": "requests.get(url)\n"})
    assert sg.evaluate(ABSENT, in_tests, real).value is Truth.FALSE
