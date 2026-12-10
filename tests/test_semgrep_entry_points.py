"""Pinning a `semgrep` check (spec 05 section 3, slice 05-3): `dt assume`, `/assume` and the
MCP `propose_assumption`. Semgrep itself is the fake runner, except in the one marked test."""

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

from decision_tracker import cli, commands, pipeline
from decision_tracker import semgrep_check as sg
from decision_tracker.assumption_checks import CheckKind
from decision_tracker.store import Store

REPO = "acme/payments"
# the spec's example: "every payments GET has a timeout", written as "no GET without one"
PARAMS: dict[str, Any] = {
    "language": "python",
    "globs": ["payments/**/*.py"],
    "expect": "absent",
    "patterns": [
        {"pattern": "requests.get(...)"},
        {"pattern-not": "requests.get(..., timeout=$T, ...)"},
    ],
}
CHECK = "semgrep:" + json.dumps(PARAMS)
MULTI_LINE = "semgrep:" + json.dumps(PARAMS, indent=2)  # as the spec prints it
BAD = [
    {**PARAMS, "pattern-regex": "requests\\.get"},
    {**PARAMS, "config": "p/python"},
    {**PARAMS, "language": "cobol"},
    {**PARAMS, "patterns": [{"pattern": "f(...)"}] * 9},
    {**PARAMS, "patterns": [{"pattern_not": "f(...)"}]},  # the alias is the only spelling
]
STAGED = ("payments/client.py",)
MISSING = sg.SemgrepUnavailable(
    "semgrep is not installed (pip install 'decision-tracker[semgrep]')"
)


def output(*hits: tuple[str, int]) -> sg.RunOutput:
    results = [{"check_id": sg.RULE_ID, "path": p, "start": {"line": n}} for p, n in hits]
    doc = {"results": results, "errors": [], "paths": {"scanned": list(STAGED)}}
    return sg.RunOutput(0, json.dumps(doc))


@pytest.fixture
def world(demo_repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """A clone of the demo repo on `main`, scanned; (store, db url, repo, the urllib3 pin)."""
    repo = tmp_path / "work"
    subprocess.run(["git", "clone", "-q", str(demo_repo), str(repo)], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "Noah Sabbavarapu"], check=True)
    monkeypatch.setenv("DT_REPO_ID", REPO)
    url = f"sqlite:///{(tmp_path / 's.db').as_posix()}"
    store = Store(url)
    store.upsert_decisions(REPO, pipeline.scan(repo))
    [pin] = [d for d in store.list_decisions(REPO) if d.snippet == "urllib3<2"]
    return store, url, repo, pin.id


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch):
    def install(out: sg.RunOutput | sg.SemgrepUnavailable) -> sg.FakeRunner:
        runner = sg.FakeRunner(out)
        monkeypatch.setattr(sg, "runner", runner)
        return runner

    return install


def dt_assume(url: str, repo: Path, pin: str, check: str, *extra: str) -> int:
    argv = ["--db", url, "assume", pin, "every payments GET has a timeout", "--check", check]
    return cli.main([*argv, "--repo", str(repo), *extra])


def slash(store: Store, repo: Path, text: str) -> commands.Reply:
    reply = commands.run(store, repo, REPO, text, "NoahSabb", "COLLABORATOR")
    assert reply is not None
    return reply


# ---------------------------------------------------------------- parse_check


def test_parse_check_keeps_the_hyphenated_keys() -> None:
    assert cli.parse_check(CHECK) == (CheckKind.SEMGREP, PARAMS)
    assert cli.parse_check(MULTI_LINE) == (CheckKind.SEMGREP, PARAMS)
    either = {**PARAMS, "patterns": None, "pattern-either": ["a(...)", "b(...)"]}
    _, params = cli.parse_check("semgrep:" + json.dumps(either))
    assert "patterns" not in params and params["pattern-either"] == ["a(...)", "b(...)"]


@pytest.mark.parametrize("params", BAD)
def test_parse_check_refuses_what_the_model_refuses(params: dict[str, Any]) -> None:
    with pytest.raises(ValueError, match="semgrep check"):
        cli.parse_check("semgrep:" + json.dumps(params))


def test_parse_check_needs_json_for_semgrep() -> None:
    with pytest.raises(ValueError, match="JSON params"):
        cli.parse_check("semgrep:requests.get(...)")
    with pytest.raises(ValueError, match="not valid JSON"):
        cli.parse_check("semgrep:{language: python}")


# ---------------------------------------------------------------- dt assume


def test_cli_pins_the_spec_example_as_approved(world, fake) -> None:
    store, url, repo, pin = world
    runner = fake(output())
    assert dt_assume(url, repo, pin, MULTI_LINE) == 0
    [a] = store.list_assumptions(pin)
    assert (a.status, a.provenance, a.value) == ("approved", "human", "true")
    assert (a.check_type, a.check_params, a.reads) == ("semgrep", PARAMS, ["payments/**/*.py"])
    assert a.approved_by == "Noah Sabbavarapu"
    [(rule, files)] = runner.calls
    assert list(files) == list(STAGED)  # the files at HEAD, staged for the run
    assert rule["rules"][0]["patterns"] == PARAMS["patterns"]


def test_cli_refuses_bad_params_and_a_false_check(world, fake, capsys) -> None:
    store, url, repo, pin = world
    runner = fake(output(("payments/client.py", 7)))
    for params in BAD:
        assert dt_assume(url, repo, pin, "semgrep:" + json.dumps(params)) == 2
    assert "Bad --check: semgrep check" in capsys.readouterr().err
    assert runner.calls == []
    assert dt_assume(url, repo, pin, CHECK) == 1
    assert "Check is false" in capsys.readouterr().err
    assert store.list_assumptions(pin) == []


def test_cli_without_semgrep_refuses_unless_forced(world, fake, capsys) -> None:
    store, url, repo, pin = world
    fake(MISSING)
    assert dt_assume(url, repo, pin, CHECK) == 1
    err = capsys.readouterr().err
    assert "Check is unknown" in err and "semgrep is not installed" in err
    assert "Not pinned" in err and "--force" in err
    assert store.list_assumptions(pin) == []

    assert dt_assume(url, repo, pin, CHECK, "--force") == 0
    assert "Pinned anyway (--force)" in capsys.readouterr().err
    [a] = store.list_assumptions(pin)
    assert (a.status, a.value) == ("approved", "unknown")
    [event] = [e for e in store.events(REPO) if e.type == "assumption.pinned"]
    assert event.payload["forced"] is True  # the log says it was not checked


def test_cli_help_lists_every_form_of_a_check(capsys) -> None:
    with pytest.raises(SystemExit):
        cli.main(["assume", "--help"])
    out = " ".join(capsys.readouterr().out.split())
    # the three ways to write one: a requirement, another decision's id (#102), JSON params
    assert "dependency:botocore<1.31" in out and "decision:<id" in out
    assert "<type>:{json params} with type one of" in out and "'semgrep:{" in out
    # every kind is named; `decision` takes an id, so it is not among the JSON ones
    assert cli.JSON_KINDS == ("dependency", "pattern", "config_value", "symbol", "semgrep")
    assert ", ".join(cli.JSON_KINDS) in out
    assert {k.value for k in CheckKind} == {*cli.JSON_KINDS, "decision"}


# ---------------------------------------------------------------- /assume


def test_slash_assume_pins_single_quoted_json(world, fake) -> None:
    store, _, repo, pin = world
    fake(output())
    reply = slash(store, repo, f"/assume {pin} \"every GET has a timeout\" --check '{CHECK}'")
    assert reply.ok, reply.message
    [a] = store.list_assumptions(pin)
    assert (a.status, a.approved_by, a.value) == ("approved", "NoahSabb", "true")
    assert (a.check_type, a.check_params) == ("semgrep", PARAMS)


@pytest.mark.parametrize(
    "check",
    [
        CHECK,  # bare: shlex strips the double quotes and splits at the spaces
        f'"{CHECK}"',  # double quotes end at the first inner one
        CHECK.replace(" ", ""),  # one word, but the inner quotes are still stripped
        CHECK.replace("semgrep:", "semgrep: "),
        'pattern:{"regex": "x", "globs": ["*.py"]}',  # the same rule for every JSON check
    ],
)
def test_slash_assume_without_single_quotes_explains_the_quoting(world, fake, check) -> None:
    store, _, repo, pin = world
    runner = fake(output())
    reply = slash(store, repo, f'/assume {pin} "every GET has a timeout" --check {check}')
    assert not reply.ok and reply.message == commands.QUOTING
    assert "single quotes" in reply.message and "--check 'semgrep:{" in reply.message
    assert "\n" not in reply.message
    assert store.list_assumptions(pin) == [] and runner.calls == []


def test_slash_assume_refusals_save_nothing(world, fake) -> None:
    store, _, repo, pin = world
    runner = fake(output(("payments/client.py", 7)))
    for params in BAD:
        reply = slash(store, repo, f"/assume {pin} \"x\" --check 'semgrep:{json.dumps(params)}'")
        assert not reply.ok and reply.message.startswith("Bad check: semgrep check")
    assert runner.calls == []
    reply = slash(store, repo, f"/assume {pin} \"x\" --check '{CHECK}'")
    assert not reply.ok and "the check is false" in reply.message
    fake(MISSING)
    reply = slash(store, repo, f"/assume {pin} \"x\" --check '{CHECK}'")
    assert not reply.ok and "the check is unknown" in reply.message
    assert "semgrep is not installed" in reply.message
    assert store.list_assumptions(pin) == []


def test_slash_usage_reply_lists_the_kind_and_the_quoting(world) -> None:
    store, _, repo, _ = world
    reply = slash(store, repo, "/assume")
    assert "semgrep" in reply.message and "single quotes" in reply.message
    # every form: a requirement, a decision edge (#82), and JSON params for each kind
    assert "`dependency:<requirement>`" in reply.message
    assert "`decision:<id>`" in reply.message
    assert "(types: dependency, pattern, config_value, symbol, semgrep;" in reply.message
    assert "--check '<type>:{...}'" in reply.message and "\n" not in reply.message


def test_a_decision_check_keeps_its_own_replies_next_to_the_json_ones(world) -> None:
    """`decision:<id>` (#102) is not JSON: no quoting reply. Since #82 a comment can pin one
    through the resolver, so an unknown id is a bad check, not a quoting problem."""
    store, _, repo, pin = world
    assert cli.parse_check("decision:0123456789ab") == (
        CheckKind.DECISION,
        {"decision_id": "0123456789ab"},
    )
    reply = slash(store, repo, f'/assume {pin} "x" --check decision:0123456789ab')
    assert (
        not reply.ok
        and reply.message.startswith("Bad check:")
        and "single quotes" not in reply.message
    )
    # typed params are refused as a bad check, and the reply does not echo them
    typed = 'decision:{"decision_id": "<img src=x>", "anchor": {}}'
    reply = slash(store, repo, f"/assume {pin} \"x\" --check '{typed}'")
    # (`<` is escaped for the comment, where it renders as `<id>`)
    said = "Bad check: decision checks take a decision id (hex): decision:&lt;id>"
    assert reply.message == said
    assert store.list_assumptions(pin) == []


SYMBOL = {"file": "payments/client.py", "qualname": "charge"}


@pytest.mark.parametrize(
    "check",
    [
        '"symbol:' + json.dumps(SYMBOL).replace('"', '\\"') + '"',  # double quotes, inner escaped
        "symbol:" + json.dumps(SYMBOL).replace('"', '\\"').replace(" ", ""),  # no quotes at all
        "'symbol:" + json.dumps(SYMBOL) + "'",
    ],
)
def test_slash_assume_takes_json_that_survived_shlex_in_any_quoting(world, check) -> None:
    store, _, repo, pin = world
    reply = slash(store, repo, f'/assume {pin} "charge exists" --check {check}')
    assert reply.ok, reply.message
    [a] = store.list_assumptions(pin)
    assert (a.check_type, a.check_params, a.value) == ("symbol", SYMBOL, "true")


def test_slash_assume_single_quoted_bad_json_is_a_bad_check_not_a_quoting_error(world) -> None:
    store, _, repo, pin = world
    reply = slash(store, repo, f"/assume {pin} \"x\" --check 'semgrep:{{language: python}}'")
    assert not reply.ok and reply.message.startswith("Bad check: the params are not valid JSON")
    reply = slash(store, repo, f"/assume {pin} \"x\" --check 'symbol:{json.dumps(SYMBOL)}' extra")
    assert not reply.ok and reply.message.startswith(
        "Commands:"
    )  # a whole check, then a stray word


ENVIRON = {k: v for k, v in PARAMS.items() if k != "patterns"} | {"pattern": "os.environ['X']"}


def test_slash_assume_refuses_a_single_quote_that_shlex_dropped(world, fake) -> None:
    """Review of #112: `'...os.environ['X']...'` used to pin `os.environ[X]`, the identifier `X`,
    which with expect absent is always true: an approved check that can never flag."""
    store, _, repo, pin = world
    runner = fake(output())
    typed = "semgrep:" + json.dumps(ENVIRON)
    reply = slash(store, repo, f"/assume {pin} \"no env X\" --check '{typed}'")
    assert not reply.ok and reply.message == commands.APOSTROPHE
    assert "\\u0027" in reply.message and "\n" not in reply.message
    # a quote that also cuts the check at a space gets the same reply
    spaced = typed.replace("'X'", "'X Y'")
    reply = slash(store, repo, f"/assume {pin} \"no env X\" --check '{spaced}'")
    assert not reply.ok and reply.message == commands.APOSTROPHE
    assert store.list_assumptions(pin) == [] and runner.calls == []
    # written as the escape it suggests, the pattern is pinned exactly as meant
    escaped = typed.replace("'", "\\u0027")
    reply = slash(store, repo, f"/assume {pin} \"no env X\" --check '{escaped}'")
    assert reply.ok, reply.message
    [a] = store.list_assumptions(pin)
    assert a.check_params is not None and a.check_params["pattern"] == "os.environ['X']"


def test_slash_assume_bad_json_in_escaped_double_quotes_is_a_bad_check(world) -> None:
    """Review of #112: the double quotes survived shlex, so the JSON error is the real one."""
    store, _, repo, pin = world
    broken = '"symbol:' + json.dumps(SYMBOL)[:-1].replace('"', '\\"') + ',}"'
    reply = slash(store, repo, f'/assume {pin} "x" --check {broken}')
    assert not reply.ok and reply.message.startswith("Bad check: the params are not valid JSON")
    assert store.list_assumptions(pin) == []


def test_slash_assume_stray_word_after_an_invalid_check_is_not_a_quoting_error(world) -> None:
    """Review of #112: a whole check that fails validation, then a stray `{` word."""
    store, _, repo, pin = world
    cobol = "semgrep:" + json.dumps({**PARAMS, "language": "cobol"})
    reply = slash(store, repo, f"/assume {pin} \"x\" --check '{cobol}' {{stray")
    assert not reply.ok and reply.message.startswith("Commands:")
    assert store.list_assumptions(pin) == []


def test_slash_assume_quoting_hint_ignores_a_check_flag_in_the_statement(world, fake) -> None:
    """Review of #112: only the check as typed decides the quoting reply, not the statement."""
    store, _, repo, pin = world
    fake(output())
    bare = CHECK.replace(" ", "")
    reply = slash(store, repo, f"/assume {pin} \"pin with --check '...'\" --check {bare}")
    assert not reply.ok and reply.message == commands.QUOTING
    assert store.list_assumptions(pin) == []


@pytest.mark.parametrize("depth", [2_000, 30_000])
def test_deeply_nested_json_is_a_bad_check_everywhere(world, fake, capsys, depth: int) -> None:
    store, url, repo, pin = world
    runner = fake(output())
    deep = 'semgrep:{"a":' + "[" * depth + "]" * depth + "}"
    assert len(deep) < 65_000
    with pytest.raises(ValueError):
        cli.parse_check(deep)
    assert dt_assume(url, repo, pin, deep) == 2
    assert "Bad --check" in capsys.readouterr().err
    reply = slash(store, repo, f"/assume {pin} \"x\" --check '{deep}'")
    assert not reply.ok and reply.message.startswith("Bad check: ")
    assert store.list_assumptions(pin) == [] and runner.calls == []


def test_mcp_deeply_nested_json_is_a_bad_check(world, mcp) -> None:
    _, _, _, pin = world
    deep = 'semgrep:{"a":' + "[" * 30_000 + "]" * 30_000 + "}"
    assert mcp.propose_assumption(pin, "x", deep)["error"].startswith("bad check: ")


def test_slash_assume_replies_do_not_echo_live_text(world, fake) -> None:
    store, _, repo, pin = world
    fake(output())
    replies = [
        slash(store, repo, f"/assume {pin} \"x\" --check '@Bmohmand <img src=x>:{{}}'"),
        slash(
            store,
            repo,
            f'/assume {pin} "x" --check \''
            + "semgrep:"
            + json.dumps({**PARAMS, "@Bmohmand\n\n# <b>hi</b>": 1})
            + "'",
        ),
        slash(store, repo, f"/assume {pin} \"x\" --check 'dependency:@Bmohmand <img>'"),
        slash(store, repo, f'/assume {pin} "ping @Bmohmand <img src=x>"'),
    ]
    assert [r.ok for r in replies] == [False, False, False, True]
    for r in replies:
        assert "\n" not in r.message
        assert "@Bmohmand" not in r.message and "<img" not in r.message and "<b>" not in r.message
    # a bad decision id is shown in a code span that its own backticks cannot close
    bad_id = slash(store, repo, "/approve '@Bmohmand `<img>`'")
    assert bad_id.message.startswith("`` @Bmohmand `<img>` `` isn't a decision id")
    assert "Bmohmand" in replies[1].message  # the key is still named, defused
    [a] = store.list_assumptions(pin)
    assert (
        a.statement == "ping @Bmohmand <img src=x>"
    )  # stored as typed; only the reply is made safe


# ---------------------------------------------------------------- MCP


@pytest.fixture
def mcp(world, monkeypatch: pytest.MonkeyPatch):
    pytest.importorskip("fastmcp")
    import decision_tracker.mcp_server as m

    store, _, repo, _ = world
    monkeypatch.setenv("DT_REPO", str(repo))
    m.set_store(store)
    yield m
    m.set_store(None)


def test_mcp_proposal_is_pending_and_true_at_the_branch_head(world, mcp, fake) -> None:
    _, _, repo, pin = world
    subprocess.run(["git", "-C", str(repo), "checkout", "-q", "-b", "agent/tidy"], check=True)
    fake(output())
    saved = mcp.propose_assumption(pin, "every payments GET has a timeout", CHECK)["saved"]
    assert (saved["status"], saved["provenance"], saved["branch"]) == (
        "pending",
        "agent",
        "agent/tidy",
    )
    assert (saved["check_type"], saved["check_params"]) == ("semgrep", PARAMS)
    assert saved["value"] == "true" and saved["approved_by"] is None


def test_mcp_refusals_save_nothing(world, mcp, fake) -> None:
    store, _, _, pin = world
    fake(output(("payments/client.py", 7)))
    for params in BAD:
        got = mcp.propose_assumption(pin, "x", "semgrep:" + json.dumps(params))
        assert got["error"].startswith("bad check: semgrep check")
    false_now = mcp.propose_assumption(pin, "x", CHECK)
    assert "must be true at the branch head" in false_now["error"]
    assert false_now["value"] == "false"
    fake(MISSING)
    missing = mcp.propose_assumption(pin, "x", CHECK)
    assert (missing["value"], "not saved" in missing["error"]) == ("unknown", True)
    assert "semgrep is not installed" in missing["detail"]
    assert store.list_assumptions(pin) == []


# ---------------------------------------------------------------- the real binary


@pytest.mark.semgrep
@pytest.mark.skipif(shutil.which("semgrep") is None, reason="semgrep not installed")
def test_real_semgrep_cli_pins_and_evaluates_the_spec_example(
    world, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    store, url, repo, pin = world
    monkeypatch.delenv("DT_SEMGREP_BIN", raising=False)
    assert dt_assume(url, repo, pin, MULTI_LINE) == 0
    [a] = store.list_assumptions(pin)
    assert (a.status, a.value, a.check_params) == ("approved", "true", PARAMS)
    assert a.detail == "semgrep no match under payments/**/*.py (expect absent)"

    # the demo client posts with a timeout and never without one
    posts = {**PARAMS, "expect": "present", "patterns": None, "pattern": "requests.post(...)"}
    capsys.readouterr()
    assert dt_assume(url, repo, pin, "semgrep:" + json.dumps(posts), "--force") == 0
    assert "warning" not in capsys.readouterr().err
    bare = {**PARAMS, "patterns": [{"pattern": "requests.post(...)"}]}
    assert dt_assume(url, repo, pin, "semgrep:" + json.dumps(bare)) == 1
    assert "Check is false" in capsys.readouterr().err
    assert len(store.list_assumptions(pin)) == 2
