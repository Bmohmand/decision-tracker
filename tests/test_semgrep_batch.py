"""Spec 05, slice 05-2: one Semgrep run per tree, failures attributed per rule, unknown keeps
flags open, `dt check-kinds`, and the Action's conditional install."""

import json
import os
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
# the real binary: DT_SEMGREP_BIN (how CI and the Action install it, in a venv of its own) or
# `semgrep` from PATH, the way SubprocessRunner looks it up
SEMGREP_BIN = shutil.which(os.environ.get("DT_SEMGREP_BIN") or "semgrep")
needs_semgrep = pytest.mark.skipif(SEMGREP_BIN is None, reason="semgrep not installed")
REPO = "acme/payments"
GET = "requests.get(...)"
CLIENT = "payments/client.py"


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
    checks = {1: check("payments/*.py"), 2: check("payments/*.py", language="generic")}
    hit = [(CLIENT, 2)]
    out = output({2: hit}, [CLIENT], seen={"python": [], "generic": [CLIENT]})
    fake = sg.FakeRunner(out)
    got = sg.evaluate_many(checks, MemoryTree(files()), fake)
    assert (got[1].value, got[2].value) == (Truth.UNKNOWN, Truth.FALSE)
    assert got[1].detail == "semgrep did not scan 1 file(s) (payments/client.py)"
    ids = [r["id"] for r in fake.calls[0][0]["rules"]]
    assert ids == ["dt-a1", "dt-a2", "dt-seen-generic", "dt-seen-python"]
    # a match is evidence, also against a file the rule's language did not scan
    tree = {**files(), "payments/other.py": "x = 1\n"}
    out = output({1: hit, 2: hit}, sorted(tree), seen={"python": [CLIENT], "generic": sorted(tree)})
    got = sg.evaluate_many(checks, MemoryTree(tree), sg.FakeRunner(out))
    assert (got[1].value, got[1].detail) == (
        Truth.FALSE,
        "semgrep matched at payments/client.py:2 (expect absent; 1 file(s) not checked)",
    )


# ------------------------------------------- what the review of #103 gave one rule, per rule


class Blobs(MemoryTree):
    """A tree where `web/blob.js` is not text, like a binary file in a GitTree."""

    def read(self, path: str) -> str | None:
        return None if path == "web/blob.js" else super().read(path)


def alone(params: dict[str, Any], tree: dict[str, str], runner: Any) -> ac.Result:
    return sg.evaluate(params, Blobs(tree), runner)


def test_a_match_is_evidence_for_each_rule_of_a_batch() -> None:
    """A broken or unreadable file must not turn a rule's real match into unknown (a PR could
    hide its own STALE flag by adding one), and must not cost any other rule its answer."""
    tree = {
        **files(),
        "payments/zz_broken.py": "def f(:\n    requests.get(url)\n",
        "billing/zz_broken.py": "def g(:\n",
        "web/blob.js": "",
    }
    checks = {
        1: check("payments/*.py"),
        2: check("payments/*.py", "present"),
        3: check("billing/*.py"),
        4: check("web/*.js", language="javascript"),
        5: check("billing/job.py"),
    }
    fake = Whole(sg.SemgrepUnavailable("unused"))
    got = sg.evaluate_many(checks, Blobs(tree), fake)
    said = "semgrep matched at payments/client.py:2 (expect {}; 1 file(s) not checked)"
    assert (got[1].value, got[1].detail) == (Truth.FALSE, said.format("absent"))
    assert (got[2].value, got[2].detail) == (Truth.TRUE, said.format("present"))
    # no match, and a file of its own that was not checked: no answer
    assert (got[3].value, got[3].detail) == (Truth.UNKNOWN, "billing/zz_broken.py does not parse")
    assert (got[4].value, got[4].detail) == (
        Truth.UNKNOWN,
        "web/blob.js is not readable as UTF-8 text",
    )
    # the broken file under billing/ is not one of rule 5's
    assert got[5].detail == "semgrep no match under billing/job.py (expect absent)"
    # one run; the files that can't be checked are staged for no rule
    [(_, staged)] = fake.calls
    assert staged == ["billing/job.py", CLIENT, "web/app.js"]
    # each rule's answer is the one it gets alone
    for k, params in checks.items():
        assert got[k] == alone(params, tree, Whole(sg.SemgrepUnavailable("unused"))), k


def test_a_per_file_error_from_semgrep_is_a_gap_only_for_a_rule_with_no_match() -> None:
    tree = {**files(), "payments/api.py": "x = 1\n"}
    checks = {1: check("payments/*.py"), 2: check("payments/api.py"), 3: check("billing/*.py")}
    warn = {"level": "warn", "type": "Syntax error", "path": "payments/api.py"}
    scanned = ["billing/job.py", "payments/api.py", CLIENT]
    fake = sg.FakeRunner(output({1: [(CLIENT, 2)]}, scanned, errors=[warn]))
    got = sg.evaluate_many(checks, MemoryTree(tree), fake)
    assert (got[1].value, got[1].detail) == (
        Truth.FALSE,
        "semgrep matched at payments/client.py:2 (expect absent; 1 file(s) not checked)",
    )
    assert got[2].value is Truth.UNKNOWN and "Syntax error payments/api.py" in got[2].detail
    assert got[3].value is Truth.TRUE and len(fake.calls) == 1  # a gap is no reason to run again
    # a file Semgrep did not scan works the same way
    fake = sg.FakeRunner(output({1: [(CLIENT, 2)]}, ["billing/job.py", CLIENT]))
    got = sg.evaluate_many(checks, MemoryTree(tree), fake)
    assert [got[k].value for k in (1, 2, 3)] == [Truth.FALSE, Truth.UNKNOWN, Truth.TRUE]
    assert got[2].detail == "semgrep did not scan 1 file(s) (payments/api.py)"
    # an error for a path that is not ours can't be attributed: a gap for every rule
    odd = {"level": "warn", "type": "Syntax error", "path": "elsewhere.py"}
    fake = sg.FakeRunner(output({1: [(CLIENT, 2)]}, scanned, errors=[odd]))
    got = sg.evaluate_many(checks, MemoryTree(tree), fake)
    assert [got[k].value for k in (1, 2, 3)] == [Truth.FALSE, Truth.UNKNOWN, Truth.UNKNOWN]
    # a match never outweighs an error exit, or an error that names the rule itself
    bad = {"level": "error", "type": "Rule parse error", "rule_id": "dt-a1"}
    fake = sg.FakeRunner(output({1: [(CLIENT, 2)]}, scanned, errors=[bad]))
    assert sg.evaluate_many(checks, MemoryTree(tree), fake)[1].value is Truth.UNKNOWN


def test_each_rule_of_a_batch_selects_by_its_own_language() -> None:
    """`payments/**` with a README in it is not unknown forever, in a batch either; and a file
    another rule stages is never one of this rule's."""
    tree = {**files(), "payments/README.md": "requests.get(url)\n", "payments/run": "x\n"}
    checks = {
        1: check("payments/**", "present"),
        2: check("payments/**", language="generic"),
        3: check("payments/**", language="javascript"),
        4: {**check("payments/**", "present"), "pattern": "requests.post(...)"},
    }
    everything = ["payments/README.md", CLIENT, "payments/run"]
    # Semgrep "matches" every rule in the README: only the generic rule has that file
    hits = {k: [("payments/README.md", 1)] for k in checks}
    hits[1] = [*hits[1], (CLIENT, 2)]
    fake = sg.FakeRunner(output(hits, everything, seen={"python": [CLIENT], "generic": everything}))
    got = sg.evaluate_many(checks, MemoryTree(tree), fake)
    assert got[1].detail == "semgrep matched at payments/client.py:2 (expect present)"
    assert got[2].detail == "semgrep matched at payments/README.md:1 (expect absent)"
    # nothing of its language under the globs: no rule in the run, no match
    assert got[3].detail == "semgrep no match under payments/** (expect absent)"
    assert got[4].detail == "semgrep no match under payments/** (expect present)"
    [(config, staged)] = fake.calls
    assert [r["id"] for r in config["rules"] if r["id"].startswith("dt-a")] == [
        "dt-a1",
        "dt-a2",
        "dt-a4",
    ]
    assert sorted(staged) == everything


def test_python_that_does_not_parse_is_never_a_python_rules_file() -> None:
    """Semgrep's Python parser recovers from some syntax errors and would report the call
    inside. A generic rule stages the file; a match of the Python rule there is dropped."""
    broken = "payments/zz_broken.py"
    tree = {**files(), broken: "def f(:\n    requests.get(url)\n"}
    checks = {1: check("payments/*.py", "present"), 2: check("payments/*", language="generic")}
    both = [CLIENT, broken]
    partial = {"level": "warn", "type": "PartialParsing", "path": broken}
    fake = sg.FakeRunner(
        output(
            {1: [(broken, 2)], 2: [(broken, 2)]},
            both,
            errors=[partial],
            seen={"python": both, "generic": both},
        )
    )
    got = sg.evaluate_many(checks, MemoryTree(tree), fake)
    assert (got[1].value, got[1].detail) == (Truth.UNKNOWN, f"{broken} does not parse")
    # the generic rule matched there, and its match is evidence despite the warning
    assert (got[2].value, got[2].detail) == (
        Truth.FALSE,
        f"semgrep matched at {broken}:2 (expect absent; 1 file(s) not checked)",
    )
    assert sorted(fake.calls[0][1]) == both
    assert got[1] == alone(checks[1], tree, sg.FakeRunner(output({}, [CLIENT])))


def test_a_whole_failure_keeps_the_end_of_stderr_for_every_rule() -> None:
    checks, tree_files = two()
    fake = sg.FakeRunner(sg.RunOutput(2, "Traceback ...", stderr="fatal: rule exploded"))
    got = sg.evaluate_many(checks, MemoryTree(tree_files), fake)
    assert {r.detail for r in got.values()} == {
        "semgrep gave no JSON output (exit 2); stderr: fatal: rule exploded"
    }
    assert len(fake.calls) == 3  # the batch, then each rule alone, which says the same
    # a rule Semgrep rejects by name has it too
    bad = {"level": "error", "type": "Rule parse error", "rule_id": "dt-a2"}
    both = [CLIENT, "web/app.js", HOSTILE]
    doc = output({}, both, errors=[bad], seen={"python": both, "javascript": both}).stdout
    fake = sg.FakeRunner(sg.RunOutput(0, doc, stderr="Invalid pattern"))
    got = sg.evaluate_many(checks, MemoryTree(tree_files), fake)
    assert got[1].value is Truth.TRUE
    assert got[2].detail.endswith("(Rule parse error); stderr: Invalid pattern")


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


# ---------------------------------------------------------------- a batch that fails whole

HOSTILE = "web/deep.js"


class Prefilter:
    """Stands in for Semgrep's prefilter (review of #111): a rule parses only the files that
    hold its pattern's first word, so a file that doesn't parse is an error only for a run that
    parses it. Our `dt-seen-<lang>` rule (a regex) parses every file of its language, so in a
    batch that mixes languages the broken file is an error for every rule of that language."""

    def __init__(self, broken: set[str]) -> None:
        self.broken = broken

    def run(self, rule: Any, files: Any) -> sg.RunOutput:
        hits: dict[int | str, list[tuple[str, int]]] = {}
        seen: dict[str, list[str]] = {}
        parsed: set[str] = set()
        for r in rule["rules"]:
            [lang] = r["languages"]
            mine = [p for p in sorted(files) if p.endswith(sg.EXTENSIONS[lang])]
            if r["id"].startswith(sg.SEEN_ID):
                seen[lang] = mine
                parsed |= set(mine)
                continue
            word = r["pattern"].split("(")[0]
            ours = [p for p in mine if word in files[p]]
            parsed |= set(ours)
            hits[r["id"]] = [(p, 1) for p in ours if p not in self.broken]
        errors = [
            {"level": "warn", "type": "Syntax error", "path": p}
            for p in sorted(parsed & self.broken)
        ]
        return output(hits, sorted(files), errors=errors, seen=seen)


def test_a_mixed_language_batch_is_at_most_less_sure_than_a_rule_alone() -> None:
    """The one divergence spec 05 §1.4 allows: a batched rule may be unknown where it alone has
    an answer (our per-language rule makes Semgrep parse a file the rule's prefilter would
    skip). Never the other way, and never a different true/false."""
    tree = {
        "a/x.py": BARE_GET,
        "c/app.js": "function f( {\n fetch(2)\n",  # doesn't parse; holds `fetch` only
        "c/ok.js": "fetch(1);\n",
    }
    js = {"language": "javascript", "globs": ["c/**"]}
    checks: dict[int, dict[str, Any]] = {
        1: check("a/*.py"),
        2: {**js, "expect": "present", "pattern": "fetch(...)"},
        3: {**js, "expect": "absent", "pattern": "fetch(...)"},
        4: {**js, "expect": "present", "pattern": "axios.get(...)"},
        5: {**js, "expect": "absent", "pattern": "axios.get(...)"},
    }
    runner = Prefilter({"c/app.js"})
    alone = {k: sg.evaluate(p, MemoryTree(tree), runner) for k, p in checks.items()}
    diverged = set()
    for picked in ([1, 2, 3, 4, 5], [1, 4], [1, 5], [2, 3, 4, 5], [4, 5]):
        got = sg.evaluate_many({k: checks[k] for k in picked}, MemoryTree(tree), runner)
        for k in picked:
            if got[k] != alone[k]:
                assert got[k].value is Truth.UNKNOWN, (picked, k, got[k], alone[k])
                assert alone[k].value is not Truth.UNKNOWN, (picked, k)
                diverged.add(k)
    # it does happen, and only in a batch that mixes languages (with python here)
    assert diverged == {4, 5}
    assert sg.evaluate_many({k: checks[k] for k in (4, 5)}, MemoryTree(tree), runner) == {
        k: alone[k] for k in (4, 5)
    }


class Whole:
    """Stands in for Semgrep where one file hangs it: a run that stages `HOSTILE` fails with
    `error` (after `seconds` on `now`), any other run answers like `Scripted`."""

    def __init__(self, error: Exception, seconds: float = 0.0) -> None:
        self.error, self.seconds, self.now = error, seconds, 0.0
        self.calls: list[tuple[dict[str, Any], list[str]]] = []

    def run(self, rule: Any, files: Any) -> sg.RunOutput:
        ours = {r["id"]: r for r in rule["rules"] if not r["id"].startswith(sg.SEEN_ID)}
        self.calls.append((ours, sorted(files)))
        if HOSTILE in files:
            self.now += self.seconds
            raise self.error
        hits = [(path, 2) for path, text in files.items() if "requests.get(" in text]
        every = [(path, 1) for path in files]  # our per-language rules report every file
        return output(
            {r["id"]: every if r["id"].startswith(sg.SEEN_ID) else hits for r in rule["rules"]},
            sorted(files),
        )


def two() -> tuple[dict[int, dict[str, Any]], dict[str, str]]:
    checks = {1: check("payments/*.py"), 2: check("web/*.js", language="javascript")}
    return checks, {**files(), HOSTILE: "fetch(1)\n"}


@pytest.mark.parametrize(
    "error",
    [
        sg.SemgrepUnavailable("semgrep timed out after 30 s"),
        sg.SemgrepUnavailable("semgrep check skipped: 'web/App.js' clashes with another file here"),
        OSError("no space left"),
    ],
)
def test_a_batch_that_fails_as_a_whole_is_run_again_rule_by_rule(error: Exception) -> None:
    checks, tree_files = two()
    tree = MemoryTree(tree_files)
    fake = Whole(error)
    got = sg.evaluate_many(checks, tree, fake)
    # the rule with nothing to do with the failure has its answer; only the other is unknown
    assert got[1] == sg.evaluate(checks[1], MemoryTree(tree_files), Whole(error))
    assert got[1].value is Truth.FALSE and "payments/client.py:2" in got[1].detail
    assert got[2].value is Truth.UNKNOWN and str(error) in got[2].detail
    # the batch, then each rule alone: only its own files staged, and no `paths` needed
    assert [(sorted(rules), staged) for rules, staged in fake.calls] == [
        (["dt-a1", "dt-a2"], ["payments/client.py", "web/app.js", HOSTILE]),
        (["dt-a1"], ["payments/client.py"]),
        (["dt-a2"], ["web/app.js", HOSTILE]),
    ]
    assert all("paths" not in rule for rules, _ in fake.calls[1:] for rule in rules.values())
    # the tree keeps the final per-rule results: no run for a second caller
    assert sg.evaluate_many(checks, tree, fake) == got and len(fake.calls) == 3


def test_a_rule_run_alone_after_a_failed_batch_keeps_every_guarantee() -> None:
    """The rule-by-rule runs map their result like any other run: only the rule's own files,
    by its language; a match is evidence; no match with a file not checked is unknown."""
    checks = {
        1: check("payments/**"),
        2: check("billing/**"),
        3: check("web/*.js", language="javascript"),
    }
    tree_files = {
        **files(),
        HOSTILE: "fetch(1)\n",
        "payments/README.md": "requests.get(url)\n",
        "payments/zz_broken.py": "def f(:\n",
        "billing/zz_broken.py": "def g(:\n",
    }
    fake = Whole(sg.SemgrepUnavailable("semgrep timed out after 30 s"))
    got = sg.evaluate_many(checks, MemoryTree(tree_files), fake)
    assert (got[1].value, got[1].detail) == (
        Truth.FALSE,
        "semgrep matched at payments/client.py:2 (expect absent; 1 file(s) not checked)",
    )
    assert (got[2].value, got[2].detail) == (Truth.UNKNOWN, "billing/zz_broken.py does not parse")
    assert (got[3].value, got[3].detail) == (Truth.UNKNOWN, "semgrep timed out after 30 s")
    assert [staged for _, staged in fake.calls] == [
        ["billing/job.py", CLIENT, "web/app.js", HOSTILE],
        [CLIENT],
        ["billing/job.py"],
        ["web/app.js", HOSTILE],
    ]
    for k in (1, 2):
        assert got[k] == alone(checks[k], tree_files, Whole(sg.SemgrepUnavailable("unused"))), k


def test_a_refused_windows_binary_is_refused_once_for_the_whole_batch(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """On Windows, a `semgrep` found in the current directory (a checkout) is never run: not
    for the batch, and not rule by rule afterwards."""
    monkeypatch.delenv("DT_SEMGREP_BIN", raising=False)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sg.sys, "platform", "win32")
    looked: list[str] = []

    def which(name: str) -> str:
        looked.append(name)
        return str(tmp_path / f"{name}.bat")

    def never(*args: Any, **kw: Any) -> None:
        raise AssertionError("semgrep was started")

    monkeypatch.setattr(sg.shutil, "which", which)
    monkeypatch.setattr(sg.subprocess, "Popen", never)
    checks, tree_files = two()
    got = sg.evaluate_many(checks, MemoryTree(tree_files), sg.SubprocessRunner())
    assert {r.value for r in got.values()} == {Truth.UNKNOWN}
    for r in got.values():
        assert r.detail.startswith(f"refusing {tmp_path / 'semgrep.bat'}: found in the current")
    assert looked == ["semgrep"]  # no rule-by-rule runs: they would find the same file


def test_an_error_exit_costs_only_the_rule_it_names() -> None:
    checks, tree_files = two()
    del tree_files[HOSTILE]
    doc = json.loads(output({1: [("payments/client.py", 2)]}, sorted(tree_files)).stdout)
    doc["errors"] = [{"code": 2, "level": "error", "type": "Rule parse error", "rule_id": "dt-a2"}]

    class Rejects(Whole):
        def run(self, rule: Any, files: Any) -> sg.RunOutput:
            out = super().run(rule, files)
            return sg.RunOutput(2, json.dumps(doc)) if "dt-a2" in self.calls[-1][0] else out

    fake = Rejects(sg.SemgrepUnavailable("unused"))
    got = sg.evaluate_many(checks, MemoryTree(tree_files), fake)
    assert got[1].value is Truth.FALSE and "semgrep matched at" in got[1].detail
    assert got[2].value is Truth.UNKNOWN and "Rule parse error" in got[2].detail
    # an error exit is no answer for rule 1 either, so it ran again alone; rule 2 has its reason
    assert [sorted(rules) for rules, _ in fake.calls] == [["dt-a1", "dt-a2"], ["dt-a1"]]
    # an error exit that names nothing: every rule again
    for stdout in ("", json.dumps({"results": [], "errors": [], "paths": {"scanned": []}})):
        fake = sg.FakeRunner(sg.RunOutput(2, stdout))
        got = sg.evaluate_many(checks, MemoryTree(tree_files), fake)
        assert {r.value for r in got.values()} == {Truth.UNKNOWN} and len(fake.calls) == 3


def test_semgrep_missing_is_not_tried_again_per_rule() -> None:
    checks, tree_files = two()
    fake = sg.FakeRunner(sg.SemgrepMissing("semgrep is not installed"))
    got = sg.evaluate_many(checks, MemoryTree(tree_files), fake)
    assert {(r.value, r.detail) for r in got.values()} == {
        (Truth.UNKNOWN, "semgrep is not installed")
    }
    assert len(fake.calls) == 1


def test_the_rule_by_rule_runs_stop_at_four_timeouts_per_tree(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = Whole(
        sg.SemgrepUnavailable("semgrep timed out after 30 s"), seconds=sg.DEFAULT_TIMEOUT_S
    )
    monkeypatch.setattr(sg, "clock", lambda: fake.now)
    tree = MemoryTree({**files(), HOSTILE: "fetch(1)\n"})
    # every rule covers the file that hangs Semgrep: the worst a PR can do
    checks = {
        i: {**check("web/*.js", language="javascript"), "pattern": f"f({i})"} for i in range(9)
    }
    got = sg.evaluate_many(checks, tree, fake)
    assert sg.FALLBACK_TIMEOUTS == 4 and len(fake.calls) == 1 + 4
    assert fake.now == sg.DEFAULT_TIMEOUT_S * (1 + sg.FALLBACK_TIMEOUTS)
    assert {r.value for r in got.values()} == {Truth.UNKNOWN}
    assert [got[i].detail for i in (0, 3)] == ["semgrep timed out after 30 s"] * 2
    for i in range(4, 9):
        assert got[i].detail == (
            "not checked: the batch run failed (semgrep timed out after 30 s) and the 120 s "
            "for running its rules one by one ran out"
        )
    # the budget is the tree's: a later batch there that fails too starts no rule-by-rule runs
    late = {i: {**checks[0], "pattern": f"g({i})"} for i in (20, 21)}
    assert {r.value for r in sg.evaluate_many(late, tree, fake).values()} == {Truth.UNKNOWN}
    assert len(fake.calls) == 1 + 4 + 1

    # a runner with its own timeout is budgeted by it
    class Quick(Whole):
        timeout = 2.0

    quick = Quick(sg.SemgrepUnavailable("semgrep timed out after 2 s"), seconds=2.0)
    monkeypatch.setattr(sg, "clock", lambda: quick.now)
    sg.evaluate_many(checks, MemoryTree({**files(), HOSTILE: "fetch(1)\n"}), quick)
    assert len(quick.calls) == 1 + 4 and quick.now == 10.0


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


def _other_repo(store: Store, hack: Any, params: dict[str, Any]) -> Any:
    """A second repo in the same database, with one approved semgrep assumption of its own."""
    theirs = hack.model_copy(update={"id": "0ther0000001", "path": "billing/job.py"})
    store.upsert_decisions("acme/other", [theirs])
    return _pin(store, theirs.id, "theirs", CheckKind.SEMGREP, params)


def test_the_sync_and_the_funnel_leave_other_repos_checks_alone(
    world, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    work, store, url, hack, a, _ = world
    fake = Scripted()
    monkeypatch.setattr(sg, "runner", fake)
    # same database, another repo: a rule over the same files, and one over everything
    theirs = [
        _other_repo(store, hack, check("payments/**/*.py", "present")),
        _pin(store, "0ther0000001", "theirs too", CheckKind.SEMGREP, check("**/*.py")),
    ]
    main_sync.sync(store, work, REPO, "main")
    _git(work, "checkout", "-q", "main")
    _git(work, "merge", "-q", "--no-ff", "-m", "Merge pr/status", "pr/status")
    result = main_sync.sync(store, work, REPO, "main", merged={5: "pr/status"}, sender="NoahSabb")
    assert [s.assumption.id for s in result.stale] == [a.id]
    # steps 3 and 4, at both commits: only this repo's rule ever reached Semgrep
    assert fake.calls and {rule for call in fake.calls for rule in call} == {sg.rule_id(a.id)}
    rows = {x.id: x for x in store.list_assumptions()}
    assert [rows[t.id].value for t in theirs] == [None, None]  # and nothing was saved for theirs
    # the PR check is handed every assumption in the database and picks this repo's too
    fake.calls.clear()
    report = pipeline.check_pr(
        work, store.list_decisions(REPO), "main~1", "pr/status", list(rows.values())
    )
    assert {rule for call in fake.calls for rule in call} == {sg.rule_id(a.id)}
    assert [f.assumption.id for f in report.stale] == [a.id]
    # dt check-kinds reports the given repo's kinds only
    _pin(store, "0ther0000001", "theirs", CheckKind.SYMBOL, {"file": CLIENT, "qualname": "refund"})
    capsys.readouterr()
    assert cli.main(["--db", url, "check-kinds", str(work)]) == 0
    assert capsys.readouterr().out == "semgrep\n"
    monkeypatch.setenv("DT_REPO_ID", "acme/other")
    assert cli.main(["--db", url, "check-kinds", str(work)]) == 0
    assert capsys.readouterr().out == "semgrep\nsymbol\n"


def test_a_check_with_no_answer_and_no_flag_is_counted_in_the_footer(
    world, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    work, store, url, hack, _, _ = world
    fake = Scripted()
    monkeypatch.setattr(sg, "runner", fake)
    argv = ["--db", url, "check", str(work), "--base", "main", "--head", "pr/status", "--pr", "5"]
    line = "check(s) on the code this PR touches could not be evaluated"
    capsys.readouterr()
    assert cli.main(argv) == 0
    out = capsys.readouterr().out
    assert "STALE" in out and line not in out and "unknown" not in out  # nothing unknown: as before
    # a second check the PR touches, and Semgrep goes missing: one flag waits, one check is silent
    _pin(store, hack.id, "no bare GET", CheckKind.SEMGREP, check("payments/*.py"))
    fake.down = True
    assert cli.main(argv) == 0
    out = capsys.readouterr().out
    assert "1 STALE flag(s) raised earlier" in out and f"_1 {line}" in out
    assert out.count(line) == 1 and "**STALE" not in out
    assert [(f.kind, f.state) for f in store.list_flags(REPO, pr_number=5)] == [("stale", "open")]
    # the same on a PR with no flag at all, and for a staged change
    assert cli.main([*argv[:-1], "6"]) == 0
    out = capsys.readouterr().out
    assert f"_2 {line}" in out and "raised earlier" not in out
    assert store.list_flags(REPO, pr_number=6) == []
    (work / CLIENT).write_text((work / CLIENT).read_text(encoding="utf-8") + "# x\n", "utf-8")
    _git(work, "add", "-A")
    assert cli.main(["--db", url, "check", str(work), "--staged"]) == 0
    assert "_2 check(s) on the code this commit touches could not be" in capsys.readouterr().out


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
    # only the statuses a check is evaluated for count: any other (one added later, say) never
    # triggers an install
    listed = Store.list_assumptions

    def with_other_status(self: Store) -> list[Any]:
        rows = listed(self)
        return [*rows, rows[-1].model_copy(update={"status": "retired"})]

    monkeypatch.setattr(Store, "list_assumptions", with_other_status)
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
    # pip gets no secret, and Semgrep gets a venv of its own: dt's interpreter and package are
    # never touched (installing it next to dt downgraded click and opentelemetry-api)
    run = install["run"]
    assert "env" not in install and "ACTION_PATH" not in run and "[semgrep]" not in run
    assert 'venv="$RUNNER_TEMP/semgrep"' in run and 'python -I -m venv "$venv"' in run
    assert 'echo "DT_SEMGREP_BIN=$venv/bin/semgrep" >> "$GITHUB_ENV"' in run
    # and the one Semgrep version CI's own semgrep job pins (tests/test_semgrep_ci.py)
    ci = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8"))
    [pin] = [
        m.group(0)
        for s in ci["jobs"]["semgrep"]["steps"]
        if (m := re.search(r'"semgrep==[0-9.]+"', s.get("run", "")))
    ]
    assert pin == '"semgrep==1.188.0"'
    assert f'"$venv/bin/python" -I -m pip install --quiet {pin};' in run
    # CI's check job installs the same pin the same way, before `make check`, so the
    # real-binary tests below run on every PR
    steps = ci["jobs"]["check"]["steps"]
    runs = [s.get("run", "") for s in steps]
    [at] = [i for i, r in enumerate(runs) if '"$RUNNER_TEMP/semgrep"' in r]
    assert f"-I -m pip install --quiet {pin}" in runs[at]
    assert 'DT_SEMGREP_BIN=$RUNNER_TEMP/semgrep/bin/semgrep" >> "$GITHUB_ENV"' in runs[at]
    assert at < runs.index("make check")
    for step in (kinds, install):
        assert "${{" not in step["run"]
    names = [
        s.get("name") for s in yaml.safe_load((ROOT / "action.yml").read_text())["runs"]["steps"]
    ]
    assert names.index(install["name"]) < names.index("Check the PR")


@pytest.mark.parametrize("fails_at", ["", "venv", "pip"])
def test_a_failed_semgrep_install_never_fails_the_job(tmp_path: Path, fails_at: str) -> None:
    summary, github_env = tmp_path / "summary.md", tmp_path / "github_env"
    summary.write_text("")
    github_env.write_text("")
    # `python -I -m venv DIR` makes DIR/bin/python, whose pip install exits as asked
    script = (
        "python() {\n"
        f'  [ "{fails_at}" = venv ] && return 1\n'
        '  mkdir -p "${@: -1}/bin"\n'
        f"  printf '#!/bin/sh\\nexit {int(fails_at == 'pip')}\\n' > \"${{@: -1}}/bin/python\"\n"
        '  chmod +x "${@: -1}/bin/python"\n'
        "}\n" + _step("Install Semgrep for the semgrep checks")["run"]
    )
    env = {
        "PATH": "/usr/bin:/bin",
        "GITHUB_STEP_SUMMARY": summary.as_posix(),
        "GITHUB_ENV": github_env.as_posix(),
        "RUNNER_TEMP": tmp_path.as_posix(),
    }
    proc = subprocess.run([git.bash(), "-c", script], env=env, capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr
    ok = not fails_at
    assert bool(summary.read_text()) is not ok and ("::warning" in proc.stdout) is not ok
    if ok:
        assert (
            github_env.read_text() == f"DT_SEMGREP_BIN={tmp_path.as_posix()}/semgrep/bin/semgrep\n"
        )
    else:
        # no DT_SEMGREP_BIN: dt looks for `semgrep` on PATH, and without it the checks are unknown
        assert "**unknown** in this run" in summary.read_text() and github_env.read_text() == ""


@pytest.mark.parametrize(
    ("dt", "semgrep", "notice"),
    [
        ("echo dependency; echo semgrep", "true", False),
        ("echo dependency", "false", False),
        ("echo 'could not connect to server' >&2; return 1", "false", True),
    ],
)
def test_a_failed_check_kinds_lookup_says_so_in_the_log(
    tmp_path: Path, dt: str, semgrep: str, notice: bool
) -> None:
    """A database error must not read as "no semgrep" with nothing in the log."""
    out = tmp_path / "out"
    script = f"dt() {{ {dt}; }}\n" + _step("Look up the check kinds in use")["run"]
    env = {
        "PATH": "/usr/bin:/bin",
        "GITHUB_OUTPUT": out.as_posix(),
        "GITHUB_WORKSPACE": tmp_path.as_posix(),
        "RUNNER_TEMP": tmp_path.as_posix(),
    }
    proc = subprocess.run([git.bash(), "-e", "-c", script], env=env, capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr
    assert out.read_text() == f"semgrep={semgrep}\n"
    assert ("::notice" in proc.stdout) is notice
    if notice:
        assert "could not connect to server" in proc.stdout


# ---------------------------------------------------------------- the real binary


class Counting(sg.SubprocessRunner):
    runs = 0

    def run(self, rule: Any, files: Any) -> sg.RunOutput:
        self.runs += 1
        return super().run(rule, files)


@pytest.mark.semgrep
@needs_semgrep
def test_real_semgrep_a_get_without_a_timeout_gives_one_stale_flag(
    world, monkeypatch: pytest.MonkeyPatch
) -> None:
    work, store, _, hack, a, main = world
    real = _real(monkeypatch)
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


def _real(monkeypatch: pytest.MonkeyPatch, timeout: float = sg.DEFAULT_TIMEOUT_S) -> Counting:
    """The binary the skip condition found, whichever way it was found."""
    assert SEMGREP_BIN is not None
    monkeypatch.setenv("DT_SEMGREP_BIN", SEMGREP_BIN)
    return Counting(timeout=timeout)


BARE_GET = "import requests\nrequests.get(u)\n"


@pytest.mark.semgrep
@needs_semgrep
def test_real_semgrep_a_file_that_hangs_one_rule_leaves_the_other_its_answer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    real = _real(monkeypatch, timeout=10.0)
    deep = "fetch(" * 3500 + "1" + ")" * 3500 + ";\n"
    tree = MemoryTree({"a/x.py": BARE_GET, "b/y.js": deep})
    checks = {
        1: check("a/*.py"),
        2: {**check("b/*.js", "present", "javascript"), "pattern": "fetch(...)"},
    }
    got = sg.evaluate_many(checks, tree, real)
    assert (got[1].value, got[1].detail) == (
        Truth.FALSE,
        "semgrep matched at a/x.py:2 (expect absent)",
    )
    # unknown either way, but which timeout fires first is a race: Semgrep's own per-file
    # timeout (one run, a per-file error for b/y.js) or our 10 s process timeout (the batch
    # fails as a whole, then each rule runs alone)
    assert got[2].value is Truth.UNKNOWN
    assert "b/y.js" in got[2].detail or "timed out after 10 s" in got[2].detail, got[2].detail
    assert real.runs in (1, 3)


@pytest.mark.semgrep
@needs_semgrep
def test_real_semgrep_a_rejected_rule_or_a_file_clash_costs_only_its_own_rule(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    real = _real(monkeypatch)
    answer = (Truth.FALSE, "semgrep matched at a/x.py:2 (expect absent)")
    # a pattern Semgrep rejects (exit 2)
    tree = MemoryTree({"a/x.py": BARE_GET, "b/y.py": "x = 1\n"})
    got = sg.evaluate_many(
        {1: check("a/*.py"), 2: {**check("b/*.py"), "pattern": "def ((("}}, tree, real
    )
    assert (got[1].value, got[1].detail) == answer
    assert got[2].value is Truth.UNKNOWN and "Rule parse error" in got[2].detail
    # two files of rule 2 that are one file on a case-insensitive filesystem
    tree = MemoryTree({"a/x.py": BARE_GET, "b/Y.py": "x = 1\n", "b/y.py": "x = 1\n"})
    got = sg.evaluate_many({1: check("a/*.py"), 2: check("b/*.py")}, tree, real)
    assert (got[1].value, got[1].detail) == answer
    assert got[2].value is Truth.TRUE or "clashes with another file" in got[2].detail


@pytest.mark.semgrep
@needs_semgrep
def test_real_semgrep_a_broken_file_or_a_readme_costs_no_rule_of_a_batch_its_match(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The review of #103, in a batch: a file that doesn't parse next to one that matches, and
    globs wider than the language."""
    real = _real(monkeypatch)
    broken = "def f(:\n    requests.get(u)\n"
    tree_files = {
        "a/x.py": BARE_GET,
        "a/zz_broken.py": broken,
        "a/README.md": "requests.get(u)\n",
        "b/y.py": "x = 1\n",
        "b/zz_broken.py": broken,
        # with the words of both patterns in it, or Semgrep's prefilter skips the file unparsed
        "c/app.js": "function f( {\n fetch(2); axios.get(1)\n",
        "c/ok.js": "fetch(1);\n",
    }
    fetch = {"language": "javascript", "globs": ["c/**"], "pattern": "fetch(...)"}
    checks = {
        1: check("a/**"),
        2: check("a/**", "present"),
        3: check("b/**"),
        4: check("a/**", language="generic"),
        5: {**fetch, "expect": "present"},
        6: {**fetch, "expect": "absent", "pattern": "axios.get(...)"},
        7: check("b/y.py"),
    }
    got = sg.evaluate_many(checks, MemoryTree(tree_files), real)
    assert real.runs == 1
    said = "semgrep matched at a/x.py:2 (expect {}; 1 file(s) not checked)"
    assert (got[1].value, got[1].detail) == (Truth.FALSE, said.format("absent"))
    assert (got[2].value, got[2].detail) == (Truth.TRUE, said.format("present"))
    # no match in b/, and its broken file could hold one (Semgrep alone would report it)
    assert (got[3].value, got[3].detail) == (Truth.UNKNOWN, "b/zz_broken.py does not parse")
    # the generic rule has every file under a/, the README and the broken one too
    assert got[4].value is Truth.FALSE
    assert got[4].detail.startswith("semgrep matched at a/README.md:1, a/x.py:2, a/zz_broken.py:2")
    # JavaScript that Semgrep can't parse is its own report, per file
    assert got[5].value is Truth.TRUE and got[5].detail.startswith("semgrep matched at c/ok.js:1")
    assert got[6].value is Truth.UNKNOWN and "c/app.js" in got[6].detail
    assert got[7].detail == "semgrep no match under b/y.py (expect absent)"
    # every rule's answer is the one it gets in a run of its own
    for k, params in checks.items():
        assert got[k] == sg.evaluate(params, MemoryTree(tree_files), real), k
