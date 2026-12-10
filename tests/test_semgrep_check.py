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


STAGED = ("payments/api/refund.py", "payments/client.py")  # what PRESENT / ABSENT stage of TREE


def output(
    *hits: tuple[str, int],
    errors: list[Any] | None = None,
    code: int = 0,
    scanned: tuple[str, ...] = STAGED,
):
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
    doc = {
        "version": "1.188.0",
        "results": results,
        "errors": errors or [],
        "paths": {"scanned": sorted(scanned)},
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
            output(errors=[parse_warning("payments/api/refund.py")]),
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


def test_a_match_is_evidence_even_when_another_file_does_not_parse() -> None:
    """Review of #103: one broken file must not turn a real match into unknown, or a PR could
    hide its own STALE flag by adding it."""
    files = {**TREE._files, "payments/zz_broken.py": "def f(:\n"}
    r, fake = run(ABSENT, output(("payments/client.py", 2)), MemoryTree(files))
    assert (r.value, r.detail) == (
        Truth.FALSE,
        "semgrep matched at payments/client.py:2 (expect absent; 1 file(s) not checked)",
    )
    assert run(PRESENT, output(("payments/client.py", 2)), MemoryTree(files))[0].value is (
        Truth.TRUE
    )
    # the broken file is left out of the run; the others still go in
    [(_, staged)] = fake.calls
    assert sorted(staged) == list(STAGED)
    # no match anywhere: the broken file could have held one, so no answer
    r, _ = run(ABSENT, output(), MemoryTree(files))
    assert (r.value, r.detail) == (Truth.UNKNOWN, "payments/zz_broken.py does not parse")
    # a per-file error from Semgrep itself works the same way
    warned = output(("payments/client.py", 2), errors=[parse_warning("payments/api/refund.py")])
    assert run(ABSENT, warned)[0].value is Truth.FALSE
    assert run(PRESENT, warned)[0].value is Truth.TRUE


def test_several_unchecked_files_are_counted() -> None:
    files = {"payments/a.py": "def f(:\n", "payments/b.py": "def g(:\n"}
    r, fake = run(ABSENT, output(), MemoryTree(files))
    assert (r.value, r.detail, fake.calls) == (
        Truth.UNKNOWN,
        "payments/a.py does not parse and 1 more",
        [],
    )


def test_files_of_another_language_are_not_selected() -> None:
    """Review of #103: `payments/**` with a README in it used to be unknown forever."""
    files = {**TREE._files, "payments/README.md": "requests.get(url)\n", "payments/run": "x"}
    tree_ = MemoryTree(files)
    wide = {**PRESENT, "globs": ["payments/a.py", "payments/**"]}
    r, fake = run(wide, output(("payments/client.py", 2)), tree_)
    assert r.value is Truth.TRUE
    [(_, staged)] = fake.calls
    assert sorted(staged) == list(STAGED)
    sel = sg.select_files(tree_, ["payments/**"], "javascript")
    assert sel is not None and sel.files == {}
    # generic keeps every file
    sel = sg.select_files(tree_, ["payments/**"], "generic")
    assert sel is not None and "payments/README.md" in sel.files and "payments/run" in sel.files
    # nothing of the language under the globs: nothing to run, no match
    r, fake = run(PRESENT, output(), MemoryTree({"payments/README.md": "x"}))
    assert (r.value, fake.calls) == (Truth.FALSE, [])


def test_semgrep_stderr_tail_is_kept_in_the_unknown_detail() -> None:
    noisy = sg.RunOutput(2, "Traceback ...", stderr="fatal: rule exploded")
    r, _ = run(PRESENT, noisy)
    assert (r.value, r.detail) == (
        Truth.UNKNOWN,
        "semgrep gave no JSON output (exit 2); stderr: fatal: rule exploded",
    )
    assert sg._tail("x" * 2000 + "é" * 10 + "END") == ("x" * 477 + "é" * 10 + "END")
    assert len(sg._tail("é" * 1000).encode()) <= sg.STDERR_TAIL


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
    stderr_text: str | None = None
    hang = False
    check: Any = None

    def __init__(self, cmd: list[str], **kw: Any) -> None:
        target = Path(kw["cwd"])
        staged = sorted(p.relative_to(target).as_posix() for p in target.rglob("*") if p.is_file())
        rule = json.loads(Path(cmd[3]).read_text(encoding="utf-8"))
        type(self).seen = {"cmd": cmd, "kw": kw, "target": target, "staged": staged, "rule": rule}
        if self.check is not None:
            self.seen["checked"] = type(self).check(target)
        self.pid, self.returncode, self.killed = 2**22 + 12345, 0, False

    def communicate(self, timeout: float | None = None) -> tuple[str, str | None]:
        self.seen["timeout"] = timeout
        if self.hang and not self.killed:
            raise subprocess.TimeoutExpired(self.seen["cmd"], timeout or 0)
        return self.stdout_text, self.stderr_text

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
    for name in ("SEMGREP_RULES", "SEMGREP_EXCLUDE", "SEMGREP_APP_TOKEN", "SEMGREP_URL"):
        monkeypatch.setenv(name, "p/ci")
    for name in ("DATABASE_URL", "GH_TOKEN", "GITHUB_TOKEN", "ANTHROPIC_API_KEY"):
        monkeypatch.setenv(name, "secret")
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
        "--disable-nosem",
        ".",
    ]
    assert seen["staged"] == [".semgrepignore", "payments/api/refund.py", "payments/client.py"]
    assert seen["rule"] == sg.build_rule(sg.parse(PRESENT))
    # the rule file is local and outside the target; nothing goes through a shell
    assert Path(rule_file).name == "rule.json"
    assert not Path(rule_file).is_relative_to(seen["target"])
    assert seen["timeout"] == 7
    assert "shell" not in seen["kw"]
    env = seen["kw"]["env"]
    assert {k: v for k, v in env.items() if k.upper().startswith("SEMGREP_")} == {
        "SEMGREP_SEND_METRICS": "off",
        "SEMGREP_ENABLE_VERSION_CHECK": "0",
    }
    # the database URL and the tokens of the job never reach Semgrep (#113 review)
    assert not sg.SECRET_ENV & {k.upper() for k in env}
    assert env.get("PATH") == os.environ.get("PATH")  # the rest of the environment does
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


def test_subprocess_runner_keeps_the_end_of_stderr(popen: type[FakePopen]) -> None:
    popen.stdout_text = "not json"
    popen.stderr_text = "x" * 5000 + "\nError: the last line says why\n"
    r = sg.evaluate(ABSENT, TREE, sg.SubprocessRunner())
    assert r.value is Truth.UNKNOWN
    assert r.detail.startswith("semgrep gave no JSON output (exit 0); stderr: xxx")
    assert r.detail.endswith("Error: the last line says why")
    assert len(r.detail.split("; stderr: ")[1]) <= sg.STDERR_TAIL
    assert popen.seen["kw"]["stderr"] is subprocess.PIPE


def test_windows_refuses_a_semgrep_found_in_the_current_directory(
    monkeypatch: pytest.MonkeyPatch, popen: type[FakePopen], tmp_path: Path
) -> None:
    """Review of #103: on Windows `which()` looks in the current directory before PATH, so a
    checkout with semgrep.bat at its root would run it."""
    monkeypatch.delenv("DT_SEMGREP_BIN", raising=False)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sg.sys, "platform", "win32")
    monkeypatch.setattr(sg.shutil, "which", lambda name: str(tmp_path / f"{name}.bat"))
    r = sg.evaluate(ABSENT, TREE, sg.SubprocessRunner())
    assert r.value is Truth.UNKNOWN
    assert r.detail.startswith(f"refusing {tmp_path / 'semgrep.bat'}: found in the current")
    assert popen.seen == {}  # never started
    # the same binary is fine when someone chose it on purpose
    monkeypatch.setenv("DT_SEMGREP_BIN", "semgrep")
    popen.stdout_text = output(("payments/client.py", 2)).stdout
    assert sg.evaluate(ABSENT, TREE, sg.SubprocessRunner()).value is Truth.FALSE
    # and one on PATH elsewhere is used as before
    monkeypatch.delenv("DT_SEMGREP_BIN")
    monkeypatch.setattr(sg.shutil, "which", lambda name: str(tmp_path / "bin" / f"{name}.exe"))
    assert sg.evaluate(ABSENT, TREE, sg.SubprocessRunner()).value is Truth.FALSE
    assert popen.seen["cmd"][0] == str(tmp_path / "bin" / "semgrep.exe")
    # off Windows, which() never looks in the current directory, so nothing is refused
    monkeypatch.setattr(sg.sys, "platform", "linux")
    monkeypatch.setattr(sg.shutil, "which", lambda name: str(tmp_path / name))
    assert sg.evaluate(ABSENT, TREE, sg.SubprocessRunner()).value is Truth.FALSE


# ---------------------------------------------------------------- a GitTree on the demo repo


def _git(repo: Path, *args: str, stdin: bytes | None = None) -> str:
    who = ["-c", "user.name=Dana Reyes", "-c", "user.email=dana@example.com"]
    proc = subprocess.run(
        ["git", "-C", str(repo), *who, *args], input=stdin, capture_output=True, check=True
    )
    return proc.stdout.decode().strip()


def test_git_tree_with_a_symlink_and_a_binary_file(demo_repo: Path, tmp_path: Path) -> None:
    """A symlink is read as its link text (here not Python) and a binary file can't be read as
    UTF-8: neither is staged, neither hides the match in client.py, and with no match they
    make the answer unknown. Both go in through the index, so no symlink support is needed."""
    from decision_tracker.git import GitTree

    work = tmp_path / "work"
    subprocess.run(["git", "clone", "-q", str(demo_repo), str(work)], check=True)
    link = _git(work, "hash-object", "-w", "--stdin", stdin=b"../requirements.txt")
    blob = _git(work, "hash-object", "-w", "--stdin", stdin=b"\x89PNG\r\n\x1a\n\xff\x00")
    _git(work, "update-index", "--add", "--cacheinfo", f"120000,{link},payments/link.py")
    _git(work, "update-index", "--add", "--cacheinfo", f"100644,{blob},payments/logo.py")
    _git(work, "commit", "-q", "-m", "Add a symlink and a binary file under payments/")
    tree_ = GitTree(work, "HEAD")
    assert {"payments/link.py", "payments/logo.py"} <= set(tree_.paths())

    posts = {**ABSENT, "globs": ["payments/**"], "patterns": [{"pattern": "requests.post(...)"}]}
    hit = output(("payments/client.py", 7), scanned=("payments/client.py",))
    r, fake = run(posts, hit, tree_)
    assert (r.value, r.detail) == (
        Truth.FALSE,
        "semgrep matched at payments/client.py:7 (expect absent; 2 file(s) not checked)",
    )
    [(_, staged)] = fake.calls
    assert list(staged) == ["payments/client.py"]
    r, _ = run(posts, output(scanned=("payments/client.py",)), tree_)
    assert (r.value, r.detail) == (
        Truth.UNKNOWN,
        "payments/logo.py is not readable as UTF-8 text and 1 more",
    )


def test_a_path_outside_the_target_is_never_written(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sg.shutil, "which", lambda name: f"/opt/bin/{name}")
    with pytest.raises(sg.SemgrepUnavailable, match="unsafe path"):
        sg.SubprocessRunner().run({}, {"../escape.py": "x"})


# ---------------------------------------------------------------- review hardening (#103)


def test_a_file_semgrep_did_not_scan_is_unknown_unless_another_matched() -> None:
    # no match in a file it skipped proves nothing; a match elsewhere still does
    for params in (PRESENT, ABSENT):
        r, _ = run(params, output(scanned=("payments/client.py",)))
        assert (r.value, r.detail) == (
            Truth.UNKNOWN,
            "semgrep did not scan 1 file(s) (payments/api/refund.py)",
        )
    hit = output(("payments/client.py", 2), scanned=("payments/client.py",))
    assert run(PRESENT, hit)[0].value is Truth.TRUE
    assert run(ABSENT, hit)[0].value is Truth.FALSE
    no_paths = sg.RunOutput(0, json.dumps({"results": [], "errors": []}))
    assert run(ABSENT, no_paths)[0].detail == "semgrep did not say which files it scanned"


def test_a_match_in_a_file_we_did_not_stage_is_dropped() -> None:
    out = output(("payments/CLIENT.py", 2), scanned=(*STAGED, "payments/CLIENT.py"))
    assert run(PRESENT, out)[0].value is Truth.FALSE


def test_repo_semgrepignore_files_are_never_staged(popen: type[FakePopen]) -> None:
    files = {
        "a.py": "eval(x)\n",
        ".semgrepignore": "a.py\n",
        "src/b.py": "eval(x)\n",
        "src/.semgrepignore": "b.py\n",
    }
    params = {**PRESENT, "language": "generic", "globs": ["**"]}
    popen.stdout_text = output(("a.py", 1), scanned=("a.py", "src/b.py")).stdout
    popen.check = lambda target: (target / ".semgrepignore").read_text(encoding="utf-8")
    assert sg.evaluate(params, MemoryTree(files), sg.SubprocessRunner()).value is Truth.TRUE
    assert popen.seen["staged"] == [".semgrepignore", "a.py", "src/b.py"]
    assert popen.seen["checked"] == ""  # ours, and empty
    with pytest.raises(sg.SemgrepUnavailable, match="unsafe path"):
        sg.SubprocessRunner().run({}, {"src/.semgrepignore": "b.py\n"})


class RaisingTree(MemoryTree):
    def __init__(self, files: dict[str, str], exc: BaseException) -> None:
        super().__init__(files)
        self.exc = exc

    def read(self, path: str) -> str | None:
        raise self.exc


def test_nothing_raises_out_of_evaluate(
    monkeypatch: pytest.MonkeyPatch, popen: type[FakePopen]
) -> None:
    real = sg.SubprocessRunner()
    hit = output(("payments/client.py", 2))

    def unknown(params: Any, tree: Any, using: sg.SemgrepRunner | None = None) -> str:
        r = sg.evaluate(params, tree, using or sg.FakeRunner(hit))
        assert r.value is Truth.UNKNOWN
        return r.detail

    # a file that is not UTF-8 (GitTree raises on it), or that can't be read at all
    bad_bytes = UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid start byte")
    files = {"payments/client.py": "x"}
    assert "payments/client.py is not readable" in unknown(ABSENT, RaisingTree(files, bad_bytes))
    assert "RuntimeError: boom" in unknown(ABSENT, RaisingTree(files, RuntimeError("boom")))

    # the tree lists a path it can't give the text of: leaving it out could hide a match
    class Unreadable(MemoryTree):
        def read(self, path: str) -> str | None:
            return None

    assert "not readable" in unknown(ABSENT, Unreadable(files))
    # Python our own parser gives up on
    for exc in (RecursionError(), MemoryError()):
        with monkeypatch.context() as m:
            m.setattr(sg.ast, "parse", lambda text, exc=exc: (_ for _ in ()).throw(exc))
            assert unknown(ABSENT, TREE) == "payments/api/refund.py does not parse and 1 more"
    # staging: a file where a folder is needed, a name too long, a path that leaves the target,
    # text that can't be written
    assert "could not stage" in unknown(
        ABSENT, tree(payments__a="x = 1\n", **{"payments__a.py__b": ""}), real
    )
    assert "could not stage" in unknown(ABSENT, tree(**{"payments__" + "a" * 300: "x = 1\n"}), real)
    escape = MemoryTree({"payments/../../escape.py": "x = 1\n"})
    assert "unsafe path" in unknown({**ABSENT, "language": "generic"}, escape, real)
    lone = tree(payments__a="x = '\udcff'\n")
    assert "UnicodeEncodeError" in unknown({**ABSENT, "language": "generic"}, lone, real)
    # params that were never valid, or are not even an object
    assert "semgrep check" in unknown({"file": "a.py"}, TREE)
    assert "params must be an object" in unknown([1], TREE)

    # a runner that breaks in a way nobody planned for
    class Broken:
        def run(self, rule: Any, files: Any) -> sg.RunOutput:
            raise KeyError("surprise")

    assert "KeyError" in unknown(ABSENT, TREE, Broken())


def test_two_paths_that_are_one_file_here_are_unknown(
    monkeypatch: pytest.MonkeyPatch, popen: type[FakePopen]
) -> None:
    # as on a case-insensitive filesystem: A.py is already there when a.py is staged
    exists = Path.exists
    monkeypatch.setattr(Path, "exists", lambda self: self.name == "a.py" or exists(self))
    clash = tree(payments__A="eval(x)\n", payments__a="x = 1\n")
    r = sg.evaluate(ABSENT, clash, sg.SubprocessRunner())
    assert r.value is Truth.UNKNOWN
    assert "clashes with another file" in r.detail


@pytest.mark.parametrize(
    "globs",
    [
        ["a" * 10_000_000],
        ["a" * 201],
        ["*a" * 30 + "b"],
        ["*/*/*/*/*.py"],
        ["/etc/*"],
        ["../**/*.py"],
        ["payments/../../*.py"],
        ["C:/Users/*"],
        ["payments\\*.py"],
    ],
)
def test_slow_or_escaping_globs_are_rejected(globs: list[str]) -> None:
    started = time.monotonic()
    with pytest.raises(ValueError, match="semgrep check: .*glob"):
        ac.validate(CheckKind.SEMGREP, {**PRESENT, "globs": globs})
    assert sg.evaluate({**PRESENT, "globs": globs}, TREE, sg.FakeRunner(output())).value is (
        Truth.UNKNOWN
    )
    assert time.monotonic() - started < 2


@pytest.mark.parametrize("params", [None, [1], "semgrep", 3])
def test_params_that_are_not_an_object_are_a_value_error(params: Any) -> None:
    with pytest.raises(ValueError, match="params must be an object"):
        ac.validate(CheckKind.SEMGREP, params)
    assert ac.reads(CheckKind.SEMGREP, params) == []


def test_reads_never_raises() -> None:
    assert ac.reads(CheckKind.SEMGREP, {}) == []
    assert ac.reads(CheckKind.SEMGREP, {"globs": "ab"}) == []
    assert ac.reads(CheckKind.SEMGREP, {"globs": ["a/*.py", 3]}) == ["a/*.py"]


def test_a_relative_binary_is_made_absolute(
    monkeypatch: pytest.MonkeyPatch, popen: type[FakePopen]
) -> None:
    monkeypatch.setenv("DT_SEMGREP_BIN", "./tools/semgrep")
    monkeypatch.setattr(sg.shutil, "which", lambda name: name)
    popen.stdout_text = output().stdout
    sg.evaluate(PRESENT, TREE, sg.SubprocessRunner())
    assert popen.seen["cmd"][0] == os.path.abspath("./tools/semgrep")


# ---------------------------------------------------------------- the real binary

# DT_SEMGREP_BIN (how CI and the Action install it, in a venv of its own) or `semgrep` from
# PATH, the way SubprocessRunner looks it up
SEMGREP_BIN = shutil.which(os.environ.get("DT_SEMGREP_BIN") or "semgrep")
real_semgrep = pytest.mark.skipif(SEMGREP_BIN is None, reason="semgrep not installed")


@pytest.fixture
def real(monkeypatch: pytest.MonkeyPatch) -> sg.SubprocessRunner:
    assert SEMGREP_BIN is not None
    monkeypatch.setenv("DT_SEMGREP_BIN", SEMGREP_BIN)  # the binary the skip condition found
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
    js = {**PRESENT, "language": "javascript", "globs": ["web/*.js"], "pattern": "bar(...)"}
    # (bad.js names bar, so Semgrep's literal prefilter doesn't skip parsing it)
    files = {"web/ok.js": "foo(1)\n", "web/bad.js": "function f( {\n  foo(1)\n  bar\n"}
    r = sg.evaluate(js, MemoryTree(files), real)
    assert r.value is Truth.UNKNOWN
    assert r.detail.startswith("semgrep could not check every file (")
    assert r.detail.endswith(" web/bad.js)")  # no stderr for a run that worked
    # but a match in the file that did parse is still an answer
    js = {**js, "pattern": "foo(...)"}
    assert sg.evaluate(js, MemoryTree(files), real).value is Truth.TRUE
    assert sg.evaluate(js, MemoryTree({"web/ok.js": "foo(1)\n"}), real).value is Truth.TRUE
    # a pattern Semgrep cannot parse: exit 2 with a rule error
    bad_rule = {**PRESENT, "pattern": "requests.get((("}
    r = sg.evaluate(bad_rule, TREE, real)
    assert (r.value, "Rule parse error" in r.detail) == (Truth.UNKNOWN, True)
    assert "; stderr: " in r.detail  # the end of Semgrep's own report, to debug the rule
    assert len(r.detail.split("; stderr: ")[1].encode()) <= sg.STDERR_TAIL
    # globs that match no file in the tree
    nowhere = {**ABSENT, "globs": ["billing/**/*.py"]}
    assert sg.evaluate(nowhere, TREE, real).value is Truth.TRUE
    # globs that match only files of another language: nothing to scan, so no match
    r = sg.evaluate({**PRESENT, "globs": ["docs/*.md"]}, TREE, real)
    assert (r.value, r.detail) == (
        Truth.FALSE,
        "semgrep no match under docs/*.md (expect present)",
    )


@pytest.mark.semgrep
@real_semgrep
def test_real_semgrep_a_broken_file_does_not_hide_a_match(real: sg.SubprocessRunner) -> None:
    """The review's reproduction (#103): a file that doesn't parse, next to one that matches."""
    absent = {"language": "python", "globs": ["payments/**"], "expect": "absent"}
    absent["pattern"] = "requests.get(...)"
    ok = {"payments/a.py": 'import requests\nrequests.get("u")\n'}
    assert sg.evaluate(absent, MemoryTree(ok), real).value is Truth.FALSE
    broken = {**ok, "payments/zz_broken.py": "def f(:\n"}
    r = sg.evaluate(absent, MemoryTree(broken), real)
    assert (r.value, r.detail) == (
        Truth.FALSE,
        "semgrep matched at payments/a.py:2 (expect absent; 1 file(s) not checked)",
    )
    present = {**absent, "expect": "present"}
    assert sg.evaluate(present, MemoryTree(broken), real).value is Truth.TRUE
    # a glob wider than the language: the README is not selected, so the answer is definite
    wide = {**present, "globs": ["payments/a.py", "payments/README.md"]}
    readme = {**ok, "payments/README.md": "# Payments\n"}
    assert sg.evaluate(wide, MemoryTree(readme), real).value is Truth.TRUE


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


@pytest.mark.semgrep
@real_semgrep
def test_real_semgrep_cannot_be_told_to_look_away(
    monkeypatch: pytest.MonkeyPatch, real: sg.SubprocessRunner
) -> None:
    absent = {"language": "python", "globs": ["**"], "expect": "absent", "pattern": "eval(...)"}

    def check(files: dict[str, str], params: dict[str, Any] = absent) -> sg.Result:
        return sg.evaluate(params, MemoryTree(files), real)

    # nosemgrep comments
    for text in ("eval(x)  # nosemgrep\n", "# nosemgrep: dt-assumption\neval(x)\n"):
        assert check({"a.py": text}).detail.startswith("semgrep matched at a.py:")
    # the repo's own ignore files, at the root or nested
    hidden = {
        "a.py": "eval(x)\n",
        ".semgrepignore": "a.py\n:include .gitignore\n",
        ".gitignore": "*.py\n",
        "src/b.py": "eval(y)\n",
        "src/.semgrepignore": "b.py\n",
        "src/.gitignore": "b.py\n",
    }
    r = check(hidden, {**absent, "globs": ["**/*.py"]})
    assert r.detail == "semgrep matched at a.py:1, src/b.py:1 (expect absent)"
    # SEMGREP_* settings of whoever runs dt
    for name, value in (
        ("SEMGREP_EXCLUDE", "*.py"),
        ("SEMGREP_RULES", "p/ci"),
        ("SEMGREP_APP_TOKEN", "x"),
        ("SEMGREP_URL", "http://127.0.0.1:9"),
        ("SEMGREP_BASELINE_COMMIT", "HEAD"),
    ):
        monkeypatch.setenv(name, value)
    assert check({"a.py": "eval(x)\n"}).value is Truth.FALSE


@pytest.mark.semgrep
@real_semgrep
def test_real_semgrep_files_without_the_language_extension_are_left_out(
    real: sg.SubprocessRunner,
) -> None:
    scripts = {
        "language": "python",
        "globs": ["scripts/*"],
        "expect": "absent",
        "pattern": "eval(...)",
    }
    # Semgrep would not scan these for `python` (not even with a shebang), so they are not
    # selected: they can't hold a match, and they no longer make the check unknown
    for files in (
        {"scripts/run": "eval(x)\n"},
        {"scripts/run": "#!/usr/bin/env python3\neval(x)\n"},
        {"scripts/a.txt": "eval(x)\n"},
        {"scripts/ok.py": "x = 1\n", "scripts/run": "eval(x)\n"},
    ):
        r = sg.evaluate(scripts, MemoryTree(files), real)
        assert (r.value, r.detail) == (
            Truth.TRUE,
            "semgrep no match under scripts/* (expect absent)",
        )
    # every extension in the map is one Semgrep 1.188 scans for that language
    for lang, exts in sg.EXTENSIONS.items():
        files = {f"d/f{ext}": "{}\n" if lang == "json" else "\n" for ext in exts}
        out = real.run(sg.build_rule(sg.parse({**scripts, "language": lang})), files)
        scan = sg._scan(out, files)
        assert not isinstance(scan, str) and scan.unchecked == [], (lang, scan)
    # files it does scan, however plain: empty ones, and anything at all for `generic`
    assert sg.evaluate(
        scripts, MemoryTree({"scripts/a.py": "", "scripts/b.py": " \n"}), real
    ).value is (Truth.TRUE)
    generic = {**scripts, "language": "generic"}
    r = sg.evaluate(
        generic, MemoryTree({"scripts/run": "eval(x)\n", "scripts/.env": "A=1\n"}), real
    )
    assert r.detail == "semgrep matched at scripts/run:1 (expect absent)"
