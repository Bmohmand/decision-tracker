"""The `semgrep` check kind (spec 05 §1, slice 05-1): params, rule, staging, result mapping."""

import json
import os
import shutil
import subprocess
import sys
import time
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


def output(*hits: tuple[str, int], errors: list[Any] | None = None, code: int = 0):
    """Semgrep 1.188's `--json` output, cut down to the fields it always sends."""
    results = [
        {
            "check_id": sg.RULE_ID,
            "path": path,
            "start": {"line": line, "col": 1, "offset": 0},
            "end": {"line": line, "col": 18, "offset": 17},
            "extra": {"message": "match", "metadata": {}, "severity": "INFO"},
        }
        for path, line in hits
    ]
    scanned = sorted({path for path, _ in hits})
    doc = {
        "version": "1.188.0",
        "results": results,
        "errors": errors or [],
        "paths": {"scanned": scanned},
    }
    return sg.RunOutput(code, json.dumps(doc))


def parse_warning(path: str, kind: str = "PartialParsing") -> dict[str, Any]:
    """What a real run reports for a file it could not (fully) parse; the exit code stays 0."""
    span = {"start": {"line": 1, "col": 1, "offset": 0}, "end": {"line": 2, "col": 9, "offset": 22}}
    return {
        "code": 3,
        "level": "warn",
        # PartialParsing comes as [name, spans]; a plain syntax error as a string
        "type": [kind, [{"path": path, **span}]] if kind == "PartialParsing" else kind,
        "message": f"Syntax error at line {path}:1:\n `function f( {{` was unexpected",
        "path": path,
        "spans": [{"file": path, **span}],
    }


RULE_ERROR = {
    "code": 2,
    "level": "error",
    "type": "Rule parse error",
    "message": "Rule parse error in rule dt-assumption:\n Invalid pattern for Python",
}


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
            output(("payments/client.py", 2), errors=[parse_warning("payments/api/refund.py")]),
            "PartialParsing payments/api/refund.py",
        ),
        (
            output(errors=[parse_warning("payments/client.py", "Syntax error")]),
            "Syntax error payments/client.py",
        ),
        (output(errors=[RULE_ERROR], code=2), "Rule parse error"),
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


def test_a_warning_that_names_no_file_keeps_the_answer() -> None:
    note = {"code": 0, "level": "warn", "type": "Other", "message": "a note about the run"}
    assert run(PRESENT, output(("payments/client.py", 2), errors=[note]))[0].value is Truth.TRUE


def test_python_that_does_not_parse_is_unknown_and_semgrep_is_not_run() -> None:
    # Semgrep recovers from this one silently and would still report the call inside it
    broken = MemoryTree({"payments/client.py": "def f(:\n    requests.get(url)\n"})
    r, fake = run(ABSENT, output(("payments/client.py", 2)), broken)
    assert (r.value, r.detail, fake.calls) == (
        Truth.UNKNOWN,
        "payments/client.py does not parse",
        [],
    )
    # only Python is parsed by us; other languages rely on Semgrep's own report
    generic = {**PRESENT, "language": "generic"}
    assert run(generic, output(("payments/client.py", 2)), broken)[0].value is Truth.TRUE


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
    assert rule["pattern-either"] == [{"pattern": "a()"}, {"pattern": "b()"}]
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
        {**ABSENT, "patterns": [{"pattern-not": "f()"}]},  # Semgrep needs a positive term
        {**ABSENT, "patterns": [{"pattern-not": "f()"}, {"pattern-not-inside": "g()"}]},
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


class FakePopen:
    """Stands in for `subprocess.Popen`: records the call, then answers or times out."""

    seen: dict[str, Any] = {}
    stdout_text = ""
    hang = False

    def __init__(self, cmd: list[str], **kw: Any) -> None:
        target = Path(kw["cwd"])
        staged = sorted(p.relative_to(target).as_posix() for p in target.rglob("*") if p.is_file())
        rule = json.loads(Path(cmd[3]).read_text(encoding="utf-8"))
        type(self).seen = {"cmd": cmd, "kw": kw, "target": target, "staged": staged, "rule": rule}
        self.pid, self.returncode, self.killed = 2**22 + 12345, 0, False

    def communicate(self, timeout: float | None = None) -> tuple[str, None]:
        self.seen["timeout"] = timeout
        if self.hang and not self.killed:
            raise subprocess.TimeoutExpired(self.seen["cmd"], timeout or 0)
        return self.stdout_text, None

    def kill(self) -> None:
        self.killed = True
        self.seen["killed"] = True


@pytest.fixture
def popen(monkeypatch: pytest.MonkeyPatch) -> type[FakePopen]:
    class Popen(FakePopen):
        pass

    monkeypatch.setattr(sg.shutil, "which", lambda name: f"/opt/bin/{name}")
    monkeypatch.setattr(sg.subprocess, "Popen", Popen)
    monkeypatch.setattr(sg.os, "killpg", lambda pid, sig: None, raising=False)
    return Popen


def test_subprocess_runner_stages_only_the_files_and_cleans_up(
    monkeypatch: pytest.MonkeyPatch, popen: type[FakePopen]
) -> None:
    monkeypatch.setenv("DT_SEMGREP_BIN", "opengrep")
    popen.stdout_text = output(("payments/client.py", 2)).stdout
    r = sg.evaluate(PRESENT, TREE, sg.SubprocessRunner(timeout=7))
    seen = popen.seen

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
    assert seen["rule"] == sg.build_rule(sg.parse(PRESENT))
    # the rule file is local and outside the target; nothing goes through a shell
    assert Path(rule_file).name == "rule.json"
    assert not Path(rule_file).is_relative_to(seen["target"])
    assert seen["timeout"] == 7
    assert "shell" not in seen["kw"]
    assert seen["kw"]["env"]["SEMGREP_SEND_METRICS"] == "off"
    assert not seen["target"].exists()


def test_subprocess_runner_timeout_kills_and_is_unknown(popen: type[FakePopen]) -> None:
    popen.hang = True
    r = sg.evaluate(ABSENT, TREE, sg.SubprocessRunner())
    assert (r.value, r.detail) == (Truth.UNKNOWN, "semgrep timed out after 30 s")
    assert popen.seen["killed"] and not popen.seen["target"].exists()


def test_subprocess_runner_start_failure_is_unknown(monkeypatch: pytest.MonkeyPatch) -> None:
    def denied(cmd: list[str], **kw: Any) -> None:
        raise PermissionError("denied")

    monkeypatch.setattr(sg.shutil, "which", lambda name: f"/opt/bin/{name}")
    monkeypatch.setattr(sg.subprocess, "Popen", denied)
    r = sg.evaluate(ABSENT, TREE, sg.SubprocessRunner())
    assert (r.value, r.detail) == (Truth.UNKNOWN, "semgrep could not start: denied")


def test_a_path_outside_the_target_is_never_written(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sg.shutil, "which", lambda name: f"/opt/bin/{name}")
    with pytest.raises(sg.SemgrepUnavailable, match="unsafe path"):
        sg.SubprocessRunner().run({}, {"../escape.py": "x"})


# ---------------------------------------------------------------- the real binary

real_semgrep = pytest.mark.skipif(shutil.which("semgrep") is None, reason="semgrep not installed")


@pytest.fixture
def real(monkeypatch: pytest.MonkeyPatch) -> sg.SubprocessRunner:
    monkeypatch.delenv("DT_SEMGREP_BIN", raising=False)
    # nothing listens here, so a run that needed the network would fail or hang
    for var in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy"):
        monkeypatch.setenv(var, "http://127.0.0.1:9")
    return sg.SubprocessRunner()


def tree(**files: str) -> MemoryTree:
    return MemoryTree({name.replace("__", "/") + ".py": text for name, text in files.items()})


GET = "import requests\nrequests.get(url)\n"
GET_WITH_TIMEOUT = "import requests\nrequests.get(url, timeout=3)\n"


@pytest.mark.semgrep
@real_semgrep
def test_real_semgrep_every_get_has_a_timeout(real: sg.SubprocessRunner) -> None:
    r = sg.evaluate(ABSENT, TREE, real)
    assert (r.value, r.detail) == (
        Truth.FALSE,
        "semgrep matched at payments/client.py:2 (expect absent)",
    )
    assert sg.evaluate(ABSENT, tree(payments__client=GET_WITH_TIMEOUT), real).value is Truth.TRUE
    # Semgrep's default ignore list (tests/, vendor/, node_modules/) must not hide files
    hidden = tree(payments__tests__test_x=GET, payments__vendor__v=GET)
    r = sg.evaluate(ABSENT, hidden, real)
    assert r.detail == (
        "semgrep matched at payments/tests/test_x.py:2, payments/vendor/v.py:2 (expect absent)"
    )


@pytest.mark.semgrep
@real_semgrep
def test_real_semgrep_present_either_and_inside(real: sg.SubprocessRunner) -> None:
    assert sg.evaluate(PRESENT, TREE, real).value is Truth.TRUE
    assert sg.evaluate(PRESENT, tree(payments__a="x = 1\n"), real).value is Truth.FALSE

    either = {**without(PRESENT, "pattern"), "pattern-either": ["requests.post(...)", "old(...)"]}
    assert sg.evaluate(either, TREE, real).value is Truth.FALSE
    r = sg.evaluate(either, tree(payments__a="import requests\n\n\nold(1)\n"), real)
    assert (r.value, r.detail) == (
        Truth.TRUE,
        "semgrep matched at payments/a.py:4 (expect present)",
    )

    inside = {
        **without(PRESENT, "pattern"),
        "patterns": [{"pattern": "requests.get(...)"}, {"pattern-inside": "def refund(...): ..."}],
    }
    assert sg.evaluate(inside, TREE, real).value is Truth.FALSE
    wrapped = tree(payments__a="def refund(x):\n    return requests.get(x)\n")
    assert sg.evaluate(inside, wrapped, real).value is Truth.TRUE
    only_inside = {**inside, "patterns": [{"pattern-inside": "def refund(...): ..."}]}
    assert sg.evaluate(only_inside, wrapped, real).value is Truth.TRUE


@pytest.mark.semgrep
@real_semgrep
def test_real_semgrep_no_clean_answer_is_unknown(real: sg.SubprocessRunner) -> None:
    # Semgrep recovers from this without an error; our own parse of Python files catches it
    broken = tree(payments__client="def f(:\n    requests.get(url)\n")
    assert sg.evaluate(ABSENT, broken, real).value is Truth.UNKNOWN
    # and it reports this one itself, as a warning with exit code 0
    js = {**PRESENT, "language": "javascript", "globs": ["web/*.js"], "pattern": "foo(...)"}
    files = {"web/ok.js": "foo(1)\n", "web/bad.js": "function f( {\n  foo(1)\n"}
    r = sg.evaluate(js, MemoryTree(files), real)
    assert (r.value, r.detail) == (
        Truth.UNKNOWN,
        "semgrep could not check every file (PartialParsing web/bad.js)",
    )
    assert sg.evaluate(js, MemoryTree({"web/ok.js": "foo(1)\n"}), real).value is Truth.TRUE
    # a pattern Semgrep cannot parse: exit 2 with a rule error
    bad_rule = {**PRESENT, "pattern": "requests.get((("}
    r = sg.evaluate(bad_rule, TREE, real)
    assert (r.value, "Rule parse error" in r.detail) == (Truth.UNKNOWN, True)
    # globs that match no file in the tree
    nowhere = {**ABSENT, "globs": ["billing/**/*.py"]}
    assert sg.evaluate(nowhere, TREE, real).value is Truth.TRUE
    # globs that match only files Semgrep does not scan for this language
    assert sg.evaluate({**PRESENT, "globs": ["docs/*.md"]}, TREE, real).value is Truth.FALSE


@pytest.mark.semgrep
@real_semgrep
@pytest.mark.parametrize("timeout", [0.05, 0.7])
def test_real_semgrep_timeout_is_unknown_and_leaves_no_process(
    monkeypatch: pytest.MonkeyPatch, real: sg.SubprocessRunner, timeout: float
) -> None:
    started: list[subprocess.Popen[str]] = []
    popen = subprocess.Popen

    def recording(*args: Any, **kw: Any) -> subprocess.Popen[str]:
        started.append(popen(*args, **kw))
        return started[-1]

    monkeypatch.setattr(sg.subprocess, "Popen", recording)
    r = sg.evaluate(ABSENT, TREE, sg.SubprocessRunner(timeout=timeout))
    assert (r.value, r.detail) == (Truth.UNKNOWN, f"semgrep timed out after {timeout:g} s")
    [proc] = started
    assert proc.returncode is not None
    if sys.platform != "win32":
        # the run had its own process group; nothing in it may still be alive
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            try:
                os.killpg(proc.pid, 0)
            except ProcessLookupError:
                break
            time.sleep(0.05)
        else:
            pytest.fail("semgrep processes are still running after the timeout")
