"""Spec 04, slice 04-4: where PR reasons are looked up (scan, push sync, `dt reasons
--refresh`) and where they never are (the PR job). A real git repo, `FakeGitHub`, no network."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import pytest
import yaml
from sqlalchemy import event

from decision_tracker import cli, github, main_sync, pipeline, reasons
from decision_tracker.github import FakeGitHub
from decision_tracker.store import Store

REPO = "o/r"
ROOT = Path(__file__).resolve().parents[1]
PINS = ["alpha<2", "bravo<2", "charlie<2", "delta<2"]
HUMAN = {"login": "NoahSabb", "type": "User"}


def _git(repo: Path, *args: str) -> str:
    out = subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)
    return out.stdout.decode().strip()


def _add_pin(work: Path, pin: str, n: int) -> str:
    with (work / "requirements.txt").open("a") as f:
        f.write(pin + "\n")
    _git(work, "add", "-A")
    _git(work, "commit", "-q", "-m", f"Tidy requirements (#{n})")
    return _git(work, "rev-parse", "HEAD")


def _pr(n: int, body: str) -> dict[str, Any]:
    base = {"ref": "main", "repo": {"default_branch": "main"}}
    return {
        "number": n,
        "title": "Tidy",
        "body": body,
        "user": HUMAN,
        "merged_at": "x",
        "base": base,
    }


def _why(pin: str) -> str:
    return f"{pin.split('<')[0]} 2.0 breaks our uploads, so stay below 2 for now."


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Four pins, one commit and one PR each. The commit messages explain nothing, the PR bodies
    do. Scanned without GitHub, so every reason is unknown."""
    monkeypatch.setenv("DT_REPO_ID", REPO)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    work = tmp_path / "work"
    work.mkdir()
    _git(work, "init", "-q", "-b", "main")
    _git(work, "config", "user.name", "Noah")
    _git(work, "config", "user.email", "noah@example.com")
    pulls = {_add_pin(work, pin, n): [_pr(n, _why(pin))] for n, pin in enumerate(PINS, 1)}
    url = f"sqlite:///{(tmp_path / 'w.db').as_posix()}"
    assert cli.main(["--db", url, "scan", str(work)]) == 0
    assert [d.reason for d in Store(url).list_decisions(REPO)] == [None] * 4
    return work, url, pulls


def _use(monkeypatch: pytest.MonkeyPatch, fake: FakeGitHub | None) -> list[Path]:
    """Make the CLI's client the fake, and record each time one is asked for."""
    built: list[Path] = []

    def client_from_env(repo: Path, *args: Any, **kwargs: Any) -> FakeGitHub | None:
        built.append(repo)
        return fake

    monkeypatch.setattr(github, "client_from_env", client_from_env)
    return built


def _updates(url: str) -> list[dict[str, Any]]:
    return [e.payload for e in Store(url).events(REPO) if e.type == "decision.reason_updated"]


def test_two_refresh_runs_with_a_budget_of_n_fill_2n(world, monkeypatch, capsys) -> None:
    work, url, pulls = world
    argv = ["--db", url, "reasons", str(work), "--refresh", "--only-unknown"]
    _use(monkeypatch, FakeGitHub(pulls=pulls, max_calls=2))
    assert cli.main(argv) == 0
    # the second spent the last call, so it may not have read everything: not "looked up"
    assert "looked up 1 decisions, updated 2, 2 not reached" in capsys.readouterr().out
    assert sum(1 for d in Store(url).list_decisions(REPO) if d.reason) == 2
    second = FakeGitHub(pulls=pulls, max_calls=2)
    _use(monkeypatch, second)
    assert cli.main(argv) == 0
    decisions = Store(url).list_decisions(REPO)
    assert all(d.reason == _why(d.snippet) for d in decisions)
    assert sorted(d.reason_source or "" for d in decisions) == [f"PR #{n}" for n in (1, 2, 3, 4)]
    assert len(second.asked) == 2 and len(_updates(url)) == 4


def test_a_decision_with_nothing_to_find_is_not_asked_about_every_push(world, monkeypatch) -> None:
    work, url, pulls = world
    argv = ["--db", url, "reasons", str(work), "--refresh", "--only-unknown"]
    first = FakeGitHub()  # no PR for any commit
    _use(monkeypatch, first)
    assert cli.main(argv) == 0 and len(first.asked) == 4 and _updates(url) == []
    again = FakeGitHub(pulls=pulls)
    _use(monkeypatch, again)
    assert cli.main(argv) == 0 and again.asked == []
    assert cli.main(argv[:-1]) == 0 and len(again.asked) == 4  # a full refresh asks again
    assert len(_updates(url)) == 4


def test_the_event_is_written_first_and_only_on_change(world) -> None:
    work, url, pulls = world
    store = Store(url)
    before = {d.id: d for d in store.list_decisions(REPO)}
    statements: list[str] = []

    def record(conn: Any, cursor: Any, statement: str, *rest: Any) -> None:
        statements.append(statement.split("(")[0].strip().upper())

    event.listen(store.engine, "before_cursor_execute", record)
    r = reasons.refresh(store, work, REPO, FakeGitHub(pulls=pulls))
    event.remove(store.engine, "before_cursor_execute", record)
    assert len(r.updated) == 4 and r.not_reached == 0
    writes = [s for s in statements if s.startswith(("INSERT INTO EVENTS", "UPDATE DECISIONS"))]
    update = "UPDATE DECISIONS SET REASON=?, REASON_SOURCE=? WHERE DECISIONS.ID = ?"
    assert writes[:2] == ["INSERT INTO EVENTS", update]
    assert writes[:8] == writes[:2] * 4  # each update: its event, then only the reason columns
    for d in store.list_decisions(REPO):
        assert d.reason == _why(d.snippet)
        same = {"reason", "reason_source"}
        assert d.model_dump(exclude=same) == before[d.id].model_dump(exclude=same)
    [n] = [n for n, pin in enumerate(PINS, 1) if pin == "alpha<2"]
    [alpha] = [d for d in before.values() if d.snippet == "alpha<2"]
    assert {
        "id": alpha.id,
        "before_source": None,
        "source": f"PR #{n}",
        "reason_chars": len(_why("alpha<2")),
    } in _updates(url)
    # the same answers again: nothing changes and no event is written
    assert reasons.refresh(store, work, REPO, FakeGitHub(pulls=pulls)).updated == []
    assert len(_updates(url)) == 4
    # GitHub has nothing now: a stored reason is not replaced by "unknown"
    assert reasons.refresh(store, work, REPO, FakeGitHub()).updated == []
    assert all(d.reason for d in store.list_decisions(REPO))
    assert store.update_reason("nope", "x", "PR #1") is False


def test_a_refresh_cut_short_keeps_the_reasons_not_reached(world) -> None:
    work, url, pulls = world
    store = Store(url)
    reasons.refresh(store, work, REPO, FakeGitHub(pulls=pulls))
    better = {sha: [_pr(prs[0]["number"] + 10, prs[0]["body"])] for sha, prs in pulls.items()}
    r = reasons.refresh(store, work, REPO, FakeGitHub(pulls=better, max_calls=1))
    assert len(r.updated) == 1 and r.not_reached == 3
    sources = sorted(d.reason_source or "" for d in store.list_decisions(REPO))
    assert sum(s.startswith("PR #1") and len(s) == 6 for s in sources) == 1  # one PR #1x
    assert all(d.reason for d in store.list_decisions(REPO))


def test_no_token_changes_nothing(world, monkeypatch, capsys) -> None:
    work, url, _ = world

    def explode(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("a GitHub client was built")

    monkeypatch.setattr(github, "RestClient", explode)
    capsys.readouterr()
    assert cli.main(["--db", url, "scan", str(work), "--json"]) == 0
    plain = capsys.readouterr()
    assert plain.err == ""
    events = len(Store(url).events(REPO))
    assert cli.main(["--db", url, "reasons", str(work), "--refresh"]) == 0
    got = capsys.readouterr()
    assert "reasons left as they are" in got.out and got.err.count("\n") == 1
    assert len(Store(url).events(REPO)) == events and _updates(url) == []
    assert cli.main(["--db", url, "reasons", str(work)]) == 2
    # opt-in: a token alone, or DT_PR_REASONS set to anything but 1, turns nothing on
    monkeypatch.setenv("GH_TOKEN", "ghs_secret")
    for value in (None, "0", "true", " 1 "):
        if value is not None:
            monkeypatch.setenv("DT_PR_REASONS", value)
        capsys.readouterr()
        assert cli.main(["--db", url, "scan", str(work), "--json"]) == 0
        assert capsys.readouterr() == plain
        assert cli.main(["--db", url, "reasons", str(work), "--refresh"]) == 0
        assert _updates(url) == []


def test_the_pr_check_path_makes_no_github_lookups(world, monkeypatch, tmp_path: Path) -> None:
    work, _, pulls = world
    monkeypatch.setenv("GH_TOKEN", "ghs_secret")
    fake = FakeGitHub(pulls=pulls)
    built = _use(monkeypatch, fake)
    url = f"sqlite:///{(tmp_path / 'fresh.db').as_posix()}"
    # what "Check the PR" runs: the first-run scan of the base, then the check
    assert cli.main(["--db", url, "scan", str(work), "--at", "HEAD~1", "--if-empty"]) == 0
    assert cli.main(["--db", url, "check", str(work), "--base", "HEAD~1", "--pr", "4"]) == 0
    assert built == [] and fake.asked == []
    assert len(Store(url).list_decisions(REPO)) == 3
    # a scan by hand with a token does look
    assert cli.main(["--db", url, "scan", str(work)]) == 0
    assert built == [work] and len(fake.asked) == 4
    assert {d.reason_source for d in Store(url).list_decisions(REPO)} == {
        f"PR #{n}" for n in (1, 2, 3, 4)
    }


def test_the_push_sync_gives_new_decisions_their_pr_reason(world, monkeypatch, capsys) -> None:
    work, url, pulls = world
    assert cli.main(["--db", url, "main-sync", str(work), "--to", "HEAD"]) == 0
    sha = _add_pin(work, "echo5<2", 5)
    fake = FakeGitHub(pulls={**pulls, sha: [_pr(5, _why("echo5<2"))]})
    built = _use(monkeypatch, fake)
    assert cli.main(["--db", url, "main-sync", str(work), "--to", "HEAD", "--print-from"]) == 0
    assert built == []
    assert cli.main(["--db", url, "main-sync", str(work), "--to", "HEAD", "--sender", "Noah"]) == 0
    [new] = [d for d in Store(url).list_decisions(REPO) if d.snippet == "echo5<2"]
    assert (new.reason, new.reason_source) == (_why("echo5<2"), "PR #5")
    assert fake.asked == [("commit", sha)]  # only the decision the push added
    # and without a client the sync is what it was
    store = Store(url)
    sha6 = _add_pin(work, "foxtrot<2", 6)
    r = main_sync.sync(store, work, REPO, "HEAD", sender="Noah")
    [six] = [d for d in store.list_decisions(REPO) if d.id in r.recorded]
    assert six.reason is None and six.commit == sha6
    assert pipeline.scan(work)[0].reason is None


def test_the_action_backfills_on_push_only_and_never_fails_the_job() -> None:
    steps = {
        s.get("name"): s for s in yaml.safe_load((ROOT / "action.yml").read_text())["runs"]["steps"]
    }
    check, sync, comment = (
        steps["Check the PR"],
        steps["Sync the default branch"],
        steps["Run the comment command"],
    )
    # the PR job: no token for the tool, no reason lookups, and its scan is the --if-empty one
    assert not {"GITHUB_TOKEN", "GH_TOKEN"} & set(check["env"])
    assert "dt reasons" not in check["run"] and "dt reasons" not in comment["run"]
    assert all("--if-empty" in ln for ln in check["run"].splitlines() if "dt scan " in ln)
    run = sync["run"]
    assert "GH_TOKEN" in sync["env"]
    backfill = 'if dt reasons "$GITHUB_WORKSPACE" --refresh --only-unknown'
    gate = 'if [ "${DT_PR_REASONS:-}" = "1" ]; then'
    assert run.index("dt main-sync") < run.index("issues opened") < run.index(backfill)
    # opt-in: the backfill is inside the flag's `if`, and the action never sets the flag itself
    assert run.count("dt reasons") == 1 and run.index(gate) < run.index(backfill)
    assert all("DT_PR_REASONS" not in (step.get("env") or {}) for step in steps.values())
    assert "The reason backfill failed" in run.split(backfill)[1]  # a failure is a warning


def test_a_decision_cut_short_by_the_budget_is_asked_about_again(world) -> None:
    """#117 review: the decision that spends the last call skips its review comments, so it
    must not be recorded as looked up, or `--only-unknown` never asks about it again."""
    work, url, pulls = world
    store = Store(url)
    # every PR body explains nothing; each PR's review comment on the file does
    quiet = {sha: [_pr(prs[0]["number"], "Tidy.")] for sha, prs in pulls.items()}
    reviews = {
        n: [{"path": "requirements.txt", "body": _why(pin), "user": HUMAN}]
        for n, pin in enumerate(PINS, 1)
    }
    first = FakeGitHub(pulls=quiet, reviews=reviews, max_calls=1)
    r = reasons.refresh(store, work, REPO, first, only_unknown=True)
    assert len(first.asked) == 1 and r.looked_up == []  # cut short: not looked up
    reasons.refresh(store, work, REPO, FakeGitHub(pulls=quiet, reviews=reviews), True)
    sources = sorted(d.reason_source or "" for d in store.list_decisions(REPO))
    assert sources == [f"PR #{n} review" for n in (1, 2, 3, 4)]
