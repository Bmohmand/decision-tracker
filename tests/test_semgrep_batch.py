"""Spec 05, slice 05-2: one Semgrep run per tree, failures attributed per rule, unknown keeps
flags open, `dt check-kinds`, and the Action's conditional install."""

import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest
import yaml

from decision_tracker import assumption_checks as ac
from decision_tracker import cli, git, main_sync, pipeline
from decision_tracker import semgrep_check as sg
from decision_tracker.assumption_checks import CheckKind, MemoryTree, Truth
from decision_tracker.store import Store

ROOT = Path(__file__).resolve().parents[1]
REPO = "acme/payments"
GET = "requests.get(...)"


def check(globs: str, expect: str = "absent", language: str = "python") -> dict[str, Any]:
    return {"language": language, "globs": [globs], "expect": expect, "pattern": GET}


EVERY_GET_HAS_A_TIMEOUT: dict[str, Any] = {
    "language": "python",
    "globs": ["payments/**/*.py"],
    "expect": "absent",
    "patterns": [{"pattern": GET}, {"pattern-not": "requests.get(..., timeout=$T, ...)"}],
}


def files() -> dict[str, str]:
    return {
        "payments/client.py": "import requests\nrequests.get(url)\n",
        "billing/job.py": "x = 1\n",
        "web/app.js": "f(1)\n",
        "bin/deploy": "requests.get(url)\n",
    }


def output(
    hits: dict[int | str, list[tuple[str, int]]],
    scanned: list[str],
    errors: list[dict[str, Any]] | None = None,
    seen: dict[str, list[str]] | None = None,
) -> sg.RunOutput:
    """A batch run's JSON: `hits` by assumption id, `seen` by language (our per-language rule)."""
    results = [
        {"check_id": sg.rule_id(k) if isinstance(k, int) else k, "path": p, "start": {"line": n}}
        for k, where in hits.items()
        for p, n in where
    ]
    for lang, paths in (seen or {}).items():
        results += [{"check_id": sg.SEEN_ID + lang, "path": p, "start": {"line": 1}} for p in paths]
    doc = {"results": results, "errors": errors or [], "paths": {"scanned": scanned}}
    return sg.RunOutput(0, json.dumps(doc))


# ---------------------------------------------------------------- fake runner: the batch


def test_one_run_is_split_back_per_assumption() -> None:
    tree = MemoryTree({**files(), "src/[id].py": "x = 1\n"})
    checks = {
        1: check("payments/**/*.py"),
        2: check("billing/*.py", "present"),
        11: check("payments/*.py", "present"),
        4: check("src/[id].py"),
        5: check("nothing/here/*.py"),
    }
    scanned = ["billing/job.py", "payments/client.py", "src/[id].py"]
    # rule 2 "matches" in a file of rule 1: a rule never sees another rule's files
    hit = [("payments/client.py", 2)]
    fake = sg.FakeRunner(output({1: hit, 2: hit, 11: hit}, scanned))
    got = sg.evaluate_many(checks, tree, fake)
    assert {k: r.value for k, r in got.items()} == {
        1: Truth.FALSE,
        2: Truth.FALSE,
        11: Truth.TRUE,
        4: Truth.TRUE,
        5: Truth.TRUE,  # no files under its globs: needs no rule
    }
    assert got[1].detail == "semgrep matched at payments/client.py:2 (expect absent)"
    [(config, staged)] = fake.calls
    assert sorted(staged) == scanned  # the union of every rule's files, nothing else
    rules = {r["id"]: r for r in config["rules"]}
    assert list(rules) == ["dt-a1", "dt-a2", "dt-a11", "dt-a4"]
    assert rules["dt-a1"]["paths"] == {"include": ["payments/**/*.py"]}
    assert rules["dt-a2"]["paths"] == {"include": ["billing/*.py"]}
    # Semgrep reads [id] as a character class and would skip the file: no include for this one
    assert "paths" not in rules["dt-a4"]
    assert sg.include_for(["src/a**.py"]) is None and sg.include_for(["**/a?.py"]) == ["**/a?.py"]


def test_a_failure_makes_unknown_only_the_rules_it_concerns() -> None:
    tree = MemoryTree(files())
    checks = {
        1: check("payments/**/*.py"),
        2: check("billing/*.py"),
        3: check("**/*.py"),
        4: check("payments/client.py", "present"),
    }
    both = ["billing/job.py", "payments/client.py"]
    warn = {"level": "warn", "type": "Syntax error", "path": "billing/job.py"}
    got = sg.evaluate_many(checks, tree, sg.FakeRunner(output({}, both, errors=[warn])))
    assert [got[k].value for k in (1, 2, 3)] == [Truth.TRUE, Truth.UNKNOWN, Truth.UNKNOWN]
    assert "Syntax error billing/job.py" in got[2].detail
    # a rule Semgrep rejects names itself
    bad = {"level": "error", "type": "Rule parse error", "rule_id": "dt-a4"}
    got = sg.evaluate_many(checks, MemoryTree(files()), sg.FakeRunner(output({}, both, [bad])))
    assert [got[k].value for k in (1, 2, 3, 4)] == [Truth.TRUE] * 3 + [Truth.UNKNOWN]
    # a file Semgrep did not scan
    part = sg.FakeRunner(output({}, ["payments/client.py"]))
    got = sg.evaluate_many(checks, MemoryTree(files()), part)
    assert [got[k].value for k in (1, 2, 3)] == [Truth.TRUE, Truth.UNKNOWN, Truth.UNKNOWN]
    assert got[2].detail == "semgrep did not scan 1 file(s) (billing/job.py)"
    # an error that names neither a file nor a rule, or no answer at all, concerns them all
    for out in (
        output({}, both, errors=[{"level": "error", "type": "Fatal"}]),
        sg.SemgrepUnavailable("semgrep is not installed"),
    ):
        got = sg.evaluate_many(checks, MemoryTree(files()), sg.FakeRunner(out))
        assert {r.value for r in got.values()} == {Truth.UNKNOWN}
    # params that don't validate cost only their own rule
    got = sg.evaluate_many({1: checks[1], 9: {"globs": 3}}, MemoryTree(files()), part)
    assert (got[1].value, got[9].value) == (Truth.TRUE, Truth.UNKNOWN)


def test_a_file_only_another_language_scanned_is_not_scanned_for_this_rule() -> None:
    checks = {1: check("bin/*"), 2: check("bin/*", language="generic")}
    out = output(
        {2: [("bin/deploy", 1)]}, ["bin/deploy"], seen={"python": [], "generic": ["bin/deploy"]}
    )
    fake = sg.FakeRunner(out)
    got = sg.evaluate_many(checks, MemoryTree(files()), fake)
    assert (got[1].value, got[2].value) == (Truth.UNKNOWN, Truth.FALSE)
    assert got[1].detail == "semgrep did not scan 1 file(s) (bin/deploy)"
    ids = [r["id"] for r in fake.calls[0][0]["rules"]]
    assert ids == ["dt-a1", "dt-a2", "dt-seen-generic", "dt-seen-python"]


def test_the_file_cap_is_counted_per_rule(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sg, "MAX_FILES", 2)
    tree = MemoryTree({**files(), "payments/a.py": "x = 1\n", "payments/b.py": "x = 1\n"})
    fake = sg.FakeRunner(output({}, ["billing/job.py"]))
    got = sg.evaluate_many({1: check("**/*.py"), 2: check("billing/*.py")}, tree, fake)
    assert (got[1].value, got[1].detail) == (Truth.UNKNOWN, sg.TOO_MANY)
    assert got[2].value is Truth.TRUE
    [(config, staged)] = fake.calls
    assert [r["id"] for r in config["rules"]] == ["dt-a2"] and list(staged) == ["billing/job.py"]


def test_one_process_per_tree_whatever_the_number_of_assumptions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tree = MemoryTree(files())
    fake = sg.FakeRunner(output({}, ["billing/job.py", "payments/client.py"]))
    monkeypatch.setattr(sg, "runner", fake)
    many = {i: (CheckKind.SEMGREP, check(f"{d}/*.py")) for i, d in enumerate(["payments"] * 6)}
    many[6] = (CheckKind.SEMGREP, check("billing/*.py"))
    many[7] = (CheckKind.DEPENDENCY, {"package": "requests", "specifier": ">=2"})
    first = ac.evaluate_many(many, tree)
    assert len(fake.calls) == 1 and first[7].value is Truth.UNKNOWN
    # a second caller at the same tree (main_sync's step 4 after step 3) starts no second run,
    # for a batch or for one check
    assert ac.evaluate_many({k: many[k] for k in (0, 6)}, tree) == {0: first[0], 6: first[6]}
    assert ac.evaluate(CheckKind.SEMGREP, many[6][1], tree) == first[6]
    assert len(fake.calls) == 1
    # a check the tree has no result for runs alone; another tree is another run
    ac.evaluate_many({8: (CheckKind.SEMGREP, check("payments/client.py"))}, tree)
    assert [len(config["rules"]) for config, _ in fake.calls] == [7, 1]
    ac.evaluate_many(many, MemoryTree(files()))
    assert len(fake.calls) == 3


# ---------------------------------------------------------------- the funnel and the sync


class Scripted:
    """Stands in for Semgrep: every staged line with a `requests.get(` and no `timeout=` is a
    match of every rule (the caller keeps each rule to its own files)."""

    def __init__(self) -> None:
        self.calls: list[list[str]] = []
        self.down = False

    def run(self, rule: Any, files: Any) -> sg.RunOutput:
        self.calls.append([r["id"] for r in rule["rules"]])
        if self.down:
            raise sg.SemgrepUnavailable("semgrep is not installed")
        hits = [
            (path, n)
            for path, text in files.items()
            for n, line in enumerate(text.splitlines(), 1)
            if "requests.get(" in line and "timeout=" not in line
        ]
        return output({r["id"]: hits for r in rule["rules"]}, sorted(files))


def _git(repo: Path, *args: str) -> str:
    who = ["-c", "user.name=Dev", "-c", "user.email=dev@example.com"]
    return subprocess.run(
        ["git", "-C", str(repo), *who, *args], check=True, capture_output=True, text=True
    ).stdout.strip()


def _commit(work: Path, path: str, text: str, message: str) -> None:
    (work / path).write_text(text, encoding="utf-8", newline="\n")
    _git(work, "add", "-A")
    _git(work, "commit", "-qm", message)


def _pin(
    store: Store, decision_id: str, statement: str, kind: CheckKind | None, params: Any, **kw: Any
):
    a = store.add_assumption(
        decision_id,
        statement,
        check_type=kind.value if kind else None,
        check_params=params,
        reads=ac.reads(kind, params) if kind else None,
        commit=None,
        value=None,
        detail=None,
        **{"provenance": "human", "status": "approved", "actor_login": "NoahSabb", **kw},
    )
    assert a is not None
    return a


CLIENT = "payments/client.py"
CALL = '\n\ndef status() -> int:\n    return requests.get("https://api.example-pay.com/up"{}).status_code\n'


@pytest.fixture
def world(demo_repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """A clone of the demo repo, scanned, with "every GET has a timeout" approved on the refund
    HACK, and a scratch branch `pr/status` that adds a `requests.get` without one."""
    monkeypatch.setenv("DT_REPO_ID", REPO)
    work = tmp_path / "work"
    subprocess.run(["git", "clone", "-q", str(demo_repo), str(work)], check=True)
    _git(work, "config", "core.autocrlf", "false")
    url = f"sqlite:///{(tmp_path / 's.db').as_posix()}"
    store = Store(url)
    store.upsert_decisions(REPO, pipeline.scan(work))
    [hack] = [d for d in store.list_decisions(REPO) if "HACK" in d.snippet]
    a = _pin(store, hack.id, "every GET has a timeout", CheckKind.SEMGREP, EVERY_GET_HAS_A_TIMEOUT)
    _git(work, "checkout", "-q", "-b", "pr/status", "main")
    main = (work / CLIENT).read_text(encoding="utf-8")
    _commit(work, CLIENT, main + CALL.format(""), "Add a status call")
    return work, store, url, hack, a, main


def test_unknown_keeps_an_open_stale_flag_open_and_a_later_true_closes_it(
    world, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    work, store, url, _, a, main = world
    fake = Scripted()
    monkeypatch.setattr(sg, "runner", fake)
    argv = ["--db", url, "check", str(work), "--base", "main", "--head", "pr/status", "--pr", "5"]

    def state() -> list[tuple[str, str]]:
        return [(f.kind, f.state) for f in store.list_flags(REPO, pr_number=5)]

    assert cli.main(argv) == 0
    assert state() == [("stale", "open")] and "STALE" in capsys.readouterr().out
    # Semgrep is missing on the next run: no answer, so nothing is flagged and nothing closes
    fake.down = True
    assert cli.main(argv) == 0
    out = capsys.readouterr().out
    assert state() == [("stale", "open")]
    assert "**STALE" not in out and "1 STALE flag(s) raised earlier" in out and "stay open" in out
    last = [e for e in store.events(REPO) if e.type == "pr.flags"][-1]
    assert last.payload["unknown"] == [a.id] and last.payload["flags"] == []
    # the PR is fixed and Semgrep is back: true again, and only now the flag closes
    fake.down = False
    _commit(work, CLIENT, main + CALL.format(", timeout=3"), "Give it a timeout")
    assert cli.main(argv) == 0
    assert state() == [("stale", "resolved")]
    assert "unknown" not in [e for e in store.events(REPO) if e.type == "pr.flags"][-1].payload


def test_a_dependency_that_became_undeclared_keeps_its_flag_open(world) -> None:
    work, store, _, hack, _, _ = world
    a = _pin(
        store,
        hack.id,
        "botocore is below 1.31",
        CheckKind.DEPENDENCY,
        {"package": "botocore", "specifier": "<1.31"},
    )
    _git(work, "checkout", "-q", "-b", "pr/deps", "main")
    pinned = (work / "requirements.txt").read_text(encoding="utf-8")

    def run() -> tuple[pipeline.PRReport, list[str]]:
        known, rows = store.list_decisions(REPO), store.list_assumptions()
        report = pipeline.check_pr(work, known, "main", "pr/deps", rows)
        flags = store.record_flags(REPO, 6, report)
        return report, [f.state for f in flags if f.kind == "stale"]

    _commit(work, "requirements.txt", pinned.replace("1.29.0", "1.31.0"), "Bump botocore")
    assert run()[1] == ["open"]
    _commit(work, "requirements.txt", pinned.replace("botocore==1.29.0\n", ""), "Drop botocore")
    report, states = run()
    assert (report.stale, report.unknown, states) == ([], [a.id], ["open"])
    _commit(work, "requirements.txt", pinned + "# reviewed\n", "Put botocore back")
    report, states = run()
    assert (report.unknown, states) == ([], ["resolved"])


def test_the_funnel_and_the_sync_start_one_run_per_tree(
    world, monkeypatch: pytest.MonkeyPatch
) -> None:
    work, store, _, hack, a, _ = world
    fake = Scripted()
    monkeypatch.setattr(sg, "runner", fake)
    more = [
        _pin(store, hack.id, f"no bare GET in {g}", CheckKind.SEMGREP, check(g))
        for g in ("payments/*.py", "payments/client.py", "**/client.py")
    ]
    # proposed on the PR's branch and approved by a person: promoted by the sync (step 3)
    agent = {"provenance": "agent", "status": "pending", "actor_login": None, "branch": "pr/status"}
    pending = _pin(
        store,
        hack.id,
        "the client imports requests",
        CheckKind.SEMGREP,
        {**check("payments/*.py", "present"), "pattern": "import requests"},
        **agent,
    )
    store.review_assumption(pending.id, "NoahSabb", approve=True)
    main_sync.sync(store, work, REPO, "main")
    assert len(fake.calls) == 1  # no start commit: one tree, `to`

    fake.calls.clear()
    known, rows = store.list_decisions(REPO), store.list_assumptions()
    report = pipeline.check_pr(work, known, "main", "pr/status", rows)
    approved = sorted(sg.rule_id(x.id) for x in (a, *more))
    assert [sorted(c) for c in fake.calls] == [approved, approved]  # base, then the merge commit
    assert len(report.stale) == 4 and report.unknown == []

    fake.calls.clear()
    _git(work, "checkout", "-q", "main")
    _git(work, "merge", "-q", "--no-ff", "-m", "Merge pr/status", "pr/status")
    result = main_sync.sync(store, work, REPO, "main", merged={5: "pr/status"}, sender="NoahSabb")
    # promotion (step 3) and the funnel (step 4) both evaluate at `to`: one run there, one at
    # the commit before the push
    everything = sorted([*approved, sg.rule_id(pending.id)])
    assert sorted(sorted(c) for c in fake.calls) == sorted([everything, everything])
    assert result.promoted == [pending.id] and [s.decision.id for s in result.stale] == [hack.id]


# ---------------------------------------------------------------- dt check-kinds + the Action


def test_check_kinds_prints_the_kinds_in_use(
    world, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    work, store, url, hack, _, _ = world
    capsys.readouterr()
    assert cli.main(["--db", url, "check-kinds", str(work)]) == 0
    assert capsys.readouterr().out == "semgrep\n"
    _pin(
        store,
        hack.id,
        "botocore is below 1.31",
        CheckKind.DEPENDENCY,
        {"package": "botocore", "specifier": "<1.31"},
    )
    _pin(store, hack.id, "prose only", None, None)
    assert cli.main(["--db", url, "check-kinds", str(work)]) == 0
    assert capsys.readouterr().out == "dependency\nsemgrep\n"
    # a pending proposal counts (the sync evaluates it); a rejected one doesn't, nor another repo's
    symbol = {"file": CLIENT, "qualname": "refund"}
    proposed = _pin(store, hack.id, "refund exists", CheckKind.SYMBOL, symbol, status="pending")
    assert cli.main(["--db", url, "check-kinds", str(work)]) == 0
    assert capsys.readouterr().out == "dependency\nsemgrep\nsymbol\n"
    store.review_assumption(proposed.id, "NoahSabb", approve=False)
    assert cli.main(["--db", url, "check-kinds", str(work)]) == 0
    assert capsys.readouterr().out == "dependency\nsemgrep\n"
    monkeypatch.setenv("DT_REPO_ID", "acme/other")
    assert cli.main(["--db", url, "check-kinds", str(work)]) == 0
    assert capsys.readouterr().out == ""


def _step(name: str) -> dict[str, Any]:
    action = yaml.safe_load((ROOT / "action.yml").read_text(encoding="utf-8"))
    [step] = [s for s in action["runs"]["steps"] if s.get("name") == name]
    return step


def test_the_action_installs_semgrep_only_when_used_in_every_mode() -> None:
    kinds, install = (
        _step("Look up the check kinds in use"),
        _step("Install Semgrep for the semgrep checks"),
    )
    # every mode that evaluates checks (PR, push, comment): no condition on the mode
    assert kinds["if"] == "steps.guard.outputs.run == 'true'"
    assert install["if"] == f"{kinds['if']} && steps.kinds.outputs.semgrep == 'true'"
    assert "dt check-kinds" in kinds["run"] and "pip" not in kinds["run"]
    # pip gets no secret, and installs this action's own package, never the PR's
    assert list(install["env"]) == ["ACTION_PATH"]
    assert '"${ACTION_PATH}[semgrep]"' in install["run"]
    for step in (kinds, install):
        assert "${{" not in step["run"]
    names = [
        s.get("name") for s in yaml.safe_load((ROOT / "action.yml").read_text())["runs"]["steps"]
    ]
    assert names.index(install["name"]) < names.index("Check the PR")


@pytest.mark.parametrize(("pip_ok", "said"), [(True, ""), (False, "**unknown** in this run")])
def test_a_failed_semgrep_install_never_fails_the_job(
    tmp_path: Path, pip_ok: bool, said: str
) -> None:
    summary = tmp_path / "summary.md"
    summary.write_text("")
    script = (
        f"python() {{ return {0 if pip_ok else 1}; }}\n"
        + _step("Install Semgrep for the semgrep checks")["run"]
    )
    env = {"PATH": "/usr/bin:/bin", "GITHUB_STEP_SUMMARY": summary.as_posix(), "ACTION_PATH": "."}
    proc = subprocess.run([git.bash(), "-c", script], env=env, capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr
    assert said in summary.read_text() and bool(summary.read_text()) is not pip_ok
    assert ("::warning" in proc.stdout) is not pip_ok


# ---------------------------------------------------------------- the real binary


class Counting(sg.SubprocessRunner):
    runs = 0

    def run(self, rule: Any, files: Any) -> sg.RunOutput:
        self.runs += 1
        return super().run(rule, files)


@pytest.mark.semgrep
@pytest.mark.skipif(shutil.which("semgrep") is None, reason="semgrep not installed")
def test_real_semgrep_a_get_without_a_timeout_gives_one_stale_flag(
    world, monkeypatch: pytest.MonkeyPatch
) -> None:
    work, store, _, hack, a, main = world
    monkeypatch.delenv("DT_SEMGREP_BIN", raising=False)
    real = Counting()
    monkeypatch.setattr(sg, "runner", real)
    # two more approved checks the PR touches and keeps true, one in another language
    _pin(
        store,
        hack.id,
        "charges are sent with a timeout",
        CheckKind.SEMGREP,
        {**check("payments/*.py", "present"), "pattern": "requests.post(..., timeout=$T, ...)"},
    )
    _pin(
        store,
        hack.id,
        "fastapi is pinned",
        CheckKind.SEMGREP,
        {**check("requirements*.txt", "present", "generic"), "pattern": "fastapi==0.115.0"},
    )
    reqs = (work / "requirements.txt").read_text(encoding="utf-8")
    _commit(work, "requirements.txt", reqs + "# reviewed\n", "Touch the requirements")
    known, rows = store.list_decisions(REPO), store.list_assumptions()
    report = pipeline.check_pr(work, known, "main", "pr/status", rows)
    [flag] = report.stale
    assert flag.assumption.id == a.id and report.unknown == [] and real.runs == 2
    assert flag.before == "semgrep no match under payments/**/*.py (expect absent)"
    assert re.fullmatch(r"semgrep matched at payments/client\.py:\d+ \(expect absent\)", flag.after)
    assert [f.state for f in store.record_flags(REPO, 5, report) if f.kind == "stale"] == ["open"]
    # with a timeout the same check is true again, and the flag closes
    _commit(work, CLIENT, main + CALL.format(", timeout=3"), "Give it a timeout")
    report = pipeline.check_pr(work, known, "main", "pr/status", rows)
    assert report.stale == [] and report.unknown == []
    assert [f.state for f in store.record_flags(REPO, 5, report) if f.kind == "stale"] == [
        "resolved"
    ]
