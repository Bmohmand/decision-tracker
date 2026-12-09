"""The `decision` check kind (spec 03 section 1): "decision B is still in place"."""

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest

from decision_tracker import assumption_checks as ac
from decision_tracker import cli, git, pipeline
from decision_tracker.assumption_checks import CheckKind, MemoryTree, Truth
from decision_tracker.models import Approval, Decision
from decision_tracker.store import Store

ANCHOR = {
    "type": "config_value",
    "path": "payments/config.py",
    "params": {"name": "TIMEOUT", "value": "30"},
    "description": "TIMEOUT stays 30",
}
EDGE = {"decision_id": "b" * 12, "anchor": ANCHOR}
# one valid params dict per kind: a kind added without a branch in validate/reads/evaluate fails
SAMPLES: dict[CheckKind, dict[str, Any]] = {
    CheckKind.DEPENDENCY: {"package": "botocore", "specifier": "<1.31"},
    CheckKind.PATTERN: {"regex": "x", "globs": ["*.py"]},
    CheckKind.CONFIG_VALUE: {"file": "s.py", "name": "A", "value": "1"},
    CheckKind.SYMBOL: {"file": "m.py", "qualname": "f"},
    CheckKind.DECISION: EDGE,
    CheckKind.SEMGREP: {
        "language": "python",
        "globs": ["*.py"],
        "expect": "present",
        "pattern": "f()",
    },
}


def test_every_check_kind_has_a_branch_in_validate_reads_and_evaluate() -> None:
    assert set(SAMPLES) == set(CheckKind)
    for kind, params in SAMPLES.items():
        ac.validate(kind, params)
        assert ac.reads(kind, params), kind
        assert isinstance(ac.evaluate(kind, params, MemoryTree({})).value, Truth), kind
        with pytest.raises(ValueError):  # no kind falls through to another kind's rules
            ac.validate(kind, {})


def test_true_while_the_anchor_holds_wherever_the_line_is() -> None:
    assert ac.reads(CheckKind.DECISION, EDGE) == ["payments/config.py"]
    for text in ("TIMEOUT = 30\n", "import os\n\n# moved down\nTIMEOUT = 30\n"):
        r = ac.evaluate(CheckKind.DECISION, EDGE, MemoryTree({"payments/config.py": text}))
        assert (r.value, r.detail) == (Truth.TRUE, "TIMEOUT still 30")


def test_false_with_the_anchor_detail_or_when_the_file_is_gone() -> None:
    changed = MemoryTree({"payments/config.py": "TIMEOUT = 5\n"})
    r = ac.evaluate(CheckKind.DECISION, EDGE, changed)
    assert (r.value, r.detail) == (Truth.FALSE, "TIMEOUT changed from 30 to 5")
    r = ac.evaluate(CheckKind.DECISION, EDGE, MemoryTree({}))
    assert (r.value, r.detail) == (Truth.FALSE, "payments/config.py no longer exists")


def _anchored(**changes: Any) -> dict[str, Any]:
    return {**EDGE, "anchor": {**ANCHOR, **changes}}


@pytest.mark.parametrize(
    "params",
    [
        {"decision_id": "b" * 12},
        {**EDGE, "anchor": None},
        {**EDGE, "anchor": "payments/config.py"},
        {**EDGE, "anchor": [ANCHOR]},
        _anchored(type="x"),
        _anchored(params={}),
        _anchored(params={"name": "TIMEOUT"}),
        _anchored(type="version_constraint", params={"specifier": "<2"}),
        _anchored(type="version_constraint", params={"package": "urllib3", "specifier": "<<2"}),
        _anchored(type="pattern_present", params={}),
        _anchored(path="/etc/passwd"),
        _anchored(path="../other/config.py"),
        _anchored(path="payments/../../config.py"),
        _anchored(path="./payments/config.py"),
        _anchored(path="payments/./config.py"),
        _anchored(path="C:\\repo\\config.py"),
        _anchored(path=""),
    ],
)
def test_malformed_params_are_unknown_invalid_and_read_nothing(params: dict[str, Any]) -> None:
    tree = MemoryTree({"payments/config.py": "TIMEOUT = 30\n", "requirements.txt": "urllib3<2\n"})
    assert ac.evaluate(CheckKind.DECISION, params, tree).value is Truth.UNKNOWN
    assert ac.reads(CheckKind.DECISION, params) == []
    with pytest.raises(ValueError):
        ac.validate(CheckKind.DECISION, params)


def test_decision_id_must_be_a_string() -> None:
    with pytest.raises(ValueError, match="decision_id"):
        ac.validate(CheckKind.DECISION, {**EDGE, "decision_id": 12})


def test_parse_check_takes_an_id_and_refuses_typed_params() -> None:
    assert cli.parse_check("decision:0123456789ab") == (
        CheckKind.DECISION,
        {"decision_id": "0123456789ab"},
    )
    typed = 'decision:{"decision_id": "x", "anchor": {}}'
    for bad in (
        "decision:",
        typed,
        "decision:a b",
        "decision:xyz",
        "decision:ABC123",
        "decision:é",
    ):
        with pytest.raises(ValueError, match="decision id|needs <type>"):
            cli.parse_check(bad)


# --- on the demo repo, plus a scratch commit made here (so `make demo` stays as it is) ---


def _git(repo: Path, *args: str) -> None:
    who = ["-c", "user.name=Dana Reyes", "-c", "user.email=dana@example.com"]
    subprocess.run(["git", "-C", str(repo), *who, *args], check=True, capture_output=True)


def _commit(repo: Path, message: str, files: dict[str, str]) -> None:
    for path, text in files.items():
        (repo / path).write_text(text, encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", message)


@pytest.fixture
def world(demo_repo: Path, tmp_path: Path) -> tuple[Path, Store, str, Decision, Decision]:
    """A clone with spec 03's example on top: RETRY_BACKOFF (A) relies on TIMEOUT (B)."""
    work = tmp_path / "work"
    subprocess.run(["git", "clone", "-q", str(demo_repo), str(work)], check=True)
    client = (work / "payments/client.py").read_text(encoding="utf-8")
    _commit(
        work,
        "Add a retry backoff tuned to the gateway timeout",
        {
            "payments/config.py": "TIMEOUT = 30\n",
            "payments/client.py": client.replace(
                "RETRY_TIMEOUT_S", "RETRY_BACKOFF = 2.5\nRETRY_TIMEOUT_S", 1
            ),
        },
    )
    url = f"sqlite:///{(tmp_path / 'd.db').as_posix()}"
    store = Store(url)
    store.upsert_decisions(cli._repo_name(work), pipeline.scan(work))
    by_snippet = {d.snippet: d for d in store.list_decisions()}
    return work, store, url, by_snippet["RETRY_BACKOFF = 2.5"], by_snippet["TIMEOUT = 30"]


def _assume(url: str, repo: Path, a: str, check: str, *extra: str) -> int:
    argv = ["--db", url, "assume", a, "relies on the timeout", "--check", check]
    return cli.main([*argv, "--repo", str(repo), *extra])


def test_dt_assume_pins_an_edge_from_the_stored_row(world) -> None:
    work, store, url, a, b = world
    assert b.check is not None
    assert _assume(url, work, a.id, f"decision:{b.id}") == 0
    [edge] = store.list_assumptions(a.id)
    assert (edge.check_type, edge.status, edge.value) == ("decision", "approved", "true")
    assert edge.check_params == {"decision_id": b.id, "anchor": b.check.model_dump(mode="json")}
    assert edge.reads == ["payments/config.py"]
    [event] = [e for e in store.events(cli._repo_name(work)) if e.type == "assumption.pinned"]
    assert event.payload["check_type"] == "decision"
    assert cli.main(["--db", url, "assumptions", "--repo", str(work)]) == 0


def test_lines_added_above_b_do_not_break_the_edge(world) -> None:
    work, store, url, a, b = world
    assert _assume(url, work, a.id, f"decision:{b.id}") == 0
    [edge] = store.list_assumptions(a.id)
    _commit(work, "Document the config", {"payments/config.py": '"""Gateway."""\n\nTIMEOUT = 30\n'})
    assert edge.check_params is not None
    r = ac.evaluate(CheckKind.DECISION, edge.check_params, git.GitTree(work, "HEAD"))
    assert r.value is Truth.TRUE
    report = pipeline.check_pr(work, store.list_decisions(), "HEAD~1", "HEAD", [edge])
    assert report.stale == []


def test_refused_no_check_other_repo_retired_or_itself(world, capsys) -> None:
    work, store, url, a, b = world
    repo = cli._repo_name(work)
    pin = next(d for d in store.list_decisions() if d.snippet == "urllib3<2")
    hack = next(d for d in store.list_decisions() if "HACK" in d.snippet)
    skip = next(d for d in store.list_decisions() if "skip" in d.snippet)
    # its check failed at its origin commit and was discarded (hard rule 4)
    store.upsert_decisions(repo, [b.model_copy(update={"check": None})])
    store.upsert_decisions("other/repo", [b.model_copy(update={"id": "feedfacecafe"})])
    store.resolve(pin.id, "retire", "NoahSabb")
    store.set_approval(hack.id, "NoahSabb", Approval.REJECTED)
    store.resolve(skip.id, "supersede", "NoahSabb", superseded_by=pin.id)
    for target, why in [
        (b.id, "has no check, so nothing could tell when it changes"),
        ("feedfacecafe", "no decision feedfacecafe stored for"),
        (pin.id, "is retired"),
        (hack.id, "is retired"),
        (skip.id, "is superseded"),
        (a.id, "can't depend on itself"),
    ]:
        assert _assume(url, work, a.id, f"decision:{target}") == 2, why
        assert why in capsys.readouterr().err
        with pytest.raises(ValueError, match="decision"):
            cli.resolve_decision_check(store, repo, target, a_id=a.id)
    with pytest.raises(ValueError, match="no repo"):
        cli.resolve_decision_check(store, "", b.id, a_id=a.id)
    raw = json.dumps({"decision_id": b.id, "anchor": ANCHOR})
    assert _assume(url, work, a.id, f"decision:{raw}") == 2
    assert "decision checks take a decision id" in capsys.readouterr().err
    assert store.list_assumptions(a.id) == []


def test_refused_when_false_at_the_pin_commit_without_force(world, capsys) -> None:
    work, store, url, a, b = world
    _commit(work, "Shorter gateway timeout", {"payments/config.py": "TIMEOUT = 5\n"})
    assert _assume(url, work, a.id, f"decision:{b.id}") == 1
    assert "TIMEOUT changed from 30 to 5" in capsys.readouterr().err
    assert store.list_assumptions(a.id) == []
    assert _assume(url, work, a.id, f"decision:{b.id}", "--force") == 0
    [edge] = store.list_assumptions(a.id)
    assert (edge.value, edge.detail) == ("false", "TIMEOUT changed from 30 to 5")


def test_comment_and_mcp_say_decision_checks_come_later(world, monkeypatch) -> None:
    """Until 03-4 (#82) routes them through the resolver, both entry points refuse a
    `decision:` check with a clear message instead of a confusing anchor error."""
    from decision_tracker import commands, mcp_server

    work, store, url, a, b = world
    r = commands.run(
        store,
        work,
        cli._repo_name(work),
        f"/assume {a.id} 'relies on the timeout' --check decision:{b.id}",
        "NoahSabb",
        "COLLABORATOR",
    )
    assert r is not None and not r.ok and "#82" in r.message
    monkeypatch.setenv("DATABASE_URL", url)
    monkeypatch.setattr(mcp_server, "_root", lambda: work)
    monkeypatch.setattr(mcp_server, "_known", lambda: store.list_decisions())
    out = mcp_server.propose_assumption(a.id, "relies on the timeout", check=f"decision:{b.id}")
    assert "#82" in out["error"]
