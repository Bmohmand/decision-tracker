"""Review fixes for spec 04's wiring: a GitHub that doesn't answer is not "nothing there", a
refresh never makes a reason worse, and the backfill covers bare version bumps. A real git
repo, `FakeGitHub` or a fake opener, no network."""

from __future__ import annotations

import io
import json
import subprocess
import urllib.error
import urllib.request
from email.message import Message
from pathlib import Path
from typing import Any

import pytest

from decision_tracker import cli, github, reasons
from decision_tracker.github import FakeGitHub
from decision_tracker.store import Store

REPO = "o/r"
BUMP = "Bump alpha from 1 to 2"
PINS = {"alpha<2": BUMP, "bravo<2": "Tidy (#2)", "charlie<2": "Tidy (#3)", "delta<2": "Tidy (#4)"}


def _git(repo: Path, *args: str) -> str:
    out = subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)
    return out.stdout.decode().strip()


def _why(pin: str) -> str:
    return f"{pin.split('<')[0]} 2.0 breaks our uploads, so stay below 2 for now."


def _pr(n: int, body: str) -> dict[str, Any]:
    return {
        "number": n,
        "title": "Tidy",
        "body": body,
        "user": {"login": "NoahSabb", "type": "User"},
        "merged_at": "x",
        "base": {"ref": "main", "repo": {"default_branch": "main"}},
    }


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Four pins, one commit and one PR each. alpha's commit is a bare bump, the others explain
    nothing; the PR bodies say why. Scanned as the Action's first run does: without GitHub."""
    monkeypatch.setenv("DT_REPO_ID", REPO)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    work = tmp_path / "work"
    work.mkdir()
    _git(work, "init", "-q", "-b", "main")
    _git(work, "config", "user.name", "Noah")
    _git(work, "config", "user.email", "noah@example.com")
    pulls: dict[str, list[dict[str, Any]]] = {}
    for n, (pin, message) in enumerate(PINS.items(), 1):
        with (work / "requirements.txt").open("a") as f:
            f.write(pin + "\n")
        _git(work, "add", "-A")
        _git(work, "commit", "-q", "-m", message)
        pulls[_git(work, "rev-parse", "HEAD")] = [_pr(n, _why(pin))]
    url = f"sqlite:///{(tmp_path / 'w.db').as_posix()}"
    assert cli.main(["--db", url, "scan", str(work), "--if-empty"]) == 0
    assert _reasons(url) == {"alpha<2": BUMP, "bravo<2": None, "charlie<2": None, "delta<2": None}
    return work, url, pulls


def _reasons(url: str) -> dict[str, str | None]:
    return {d.snippet: d.reason for d in Store(url).list_decisions(REPO)}


def _sources(url: str) -> dict[str, str | None]:
    return {d.snippet: d.reason_source for d in Store(url).list_decisions(REPO)}


def _events(url: str, kind: str) -> list[dict[str, Any]]:
    return [e.payload for e in Store(url).events(REPO) if e.type == kind]


def _sha(pulls: dict[str, list[dict[str, Any]]], number: int) -> str:
    [sha] = [sha for sha, prs in pulls.items() if prs[0]["number"] == number]
    return sha


def test_a_decision_github_did_not_answer_for_is_looked_up_again(world) -> None:
    work, url, pulls = world
    store = Store(url)
    ids = {d.snippet: d.id for d in store.list_decisions(REPO)}
    flaky = FakeGitHub(pulls=pulls, failing={("commit", _sha(pulls, 2))})
    r = reasons.refresh(store, work, REPO, flaky, only_unknown=True)
    assert flaky.stopped is None and r.not_reached == 0
    assert ids["bravo<2"] not in r.looked_up and len(r.looked_up) == 3
    [event] = _events(url, reasons.LOOKUP_EVENT)
    assert sorted(event["looked_up"]) == sorted(i for pin, i in ids.items() if pin != "bravo<2")
    assert _reasons(url)["bravo<2"] is None
    healthy = FakeGitHub(pulls=pulls)
    r = reasons.refresh(store, work, REPO, healthy, only_unknown=True)
    assert healthy.asked == [("commit", _sha(pulls, 2))] and r.looked_up == [ids["bravo<2"]]
    assert _reasons(url) == {pin: _why(pin) for pin in PINS}


class _Opener:
    """api.github.com for the real client: every call is an HTTP 500 while `down`."""

    def __init__(self, pulls: dict[str, list[dict[str, Any]]]) -> None:
        self.pulls, self.down, self.calls = pulls, True, 0

    def open(self, fullurl: urllib.request.Request, *, timeout: float) -> Any:
        self.calls += 1
        url = fullurl.full_url
        if self.down:
            raise urllib.error.HTTPError(url, 500, "boom", Message(), io.BytesIO())
        found = [prs for sha, prs in self.pulls.items() if f"commits/{sha}/pulls" in url]
        return io.BytesIO(json.dumps(found[0] if found else []).encode())


def _real_client(monkeypatch: pytest.MonkeyPatch, opener: _Opener) -> None:
    monkeypatch.setenv("GH_TOKEN", "ghs_secret")
    monkeypatch.setenv("DT_PR_REASONS", "1")
    monkeypatch.setattr(urllib.request, "build_opener", lambda *handlers: opener)


def test_a_backfill_under_http_500_stops_early_and_the_next_run_asks_again(
    world, monkeypatch, capsys
) -> None:
    work, url, pulls = world
    opener = _Opener(pulls)
    _real_client(monkeypatch, opener)
    argv = ["--db", url, "reasons", str(work), "--refresh", "--only-unknown"]
    capsys.readouterr()
    assert cli.main(argv) == 0
    got = capsys.readouterr()
    assert opener.calls == github.MAX_TROUBLE  # not one timeout per decision
    assert got.err.count("\n") == 1 and "keeps failing" in got.err
    assert "looked up 0 decisions, updated 0, 2 not reached" in got.out
    assert _events(url, reasons.LOOKUP_EVENT) == []
    assert _events(url, "decision.reason_updated") == []
    assert _reasons(url)["alpha<2"] == BUMP
    opener.down, opener.calls = False, 0
    assert cli.main(argv) == 0
    assert opener.calls == 4 and _reasons(url) == {pin: _why(pin) for pin in PINS}


def test_only_unknown_covers_a_bare_version_bump(world, monkeypatch) -> None:
    work, url, pulls = world
    [alpha] = [d for d in Store(url).list_decisions(REPO) if d.snippet == "alpha<2"]
    assert reasons.bare_bump(alpha) and (alpha.reason_source or "").startswith("commit ")
    argv = ["--db", url, "reasons", str(work), "--refresh", "--only-unknown"]
    fake = FakeGitHub(pulls=pulls)
    monkeypatch.setattr(github, "client_from_env", lambda *args, **kwargs: fake)
    assert cli.main(argv) == 0
    assert ("commit", _sha(pulls, 1)) in fake.asked
    assert (_reasons(url)["alpha<2"], _sources(url)["alpha<2"]) == (_why("alpha<2"), "PR #1")
    assert {
        "id": alpha.id,
        "before_source": alpha.reason_source,
        "source": "PR #1",
        "reason_chars": len(_why("alpha<2")),
    } in _events(url, "decision.reason_updated")


def test_a_bump_with_no_pr_reason_is_asked_about_once_and_a_real_reason_never(
    world, monkeypatch
) -> None:
    work, url, _ = world
    with (work / "requirements.txt").open("a") as f:
        f.write("echo5<2\n")
    _git(work, "add", "-A")
    _git(work, "commit", "-q", "-m", "Keep echo5 below 2: its 2.0 drops the retry hook we use")
    assert cli.main(["--db", url, "scan", str(work)]) == 0
    [echo] = [d for d in Store(url).list_decisions(REPO) if d.snippet == "echo5<2"]
    assert echo.reason and not reasons.bare_bump(echo)
    argv = ["--db", url, "reasons", str(work), "--refresh", "--only-unknown"]
    first = FakeGitHub()  # GitHub answers, and no commit has a PR
    monkeypatch.setattr(github, "client_from_env", lambda *args, **kwargs: first)
    assert cli.main(argv) == 0 and len(first.asked) == 4  # the bump and the three unknown ones
    assert _reasons(url)["alpha<2"] == BUMP and _events(url, "decision.reason_updated") == []
    again = FakeGitHub()
    monkeypatch.setattr(github, "client_from_env", lambda *args, **kwargs: again)
    assert cli.main(argv) == 0 and again.asked == []


def test_a_full_refresh_under_http_500_keeps_the_pr_reason(world, monkeypatch) -> None:
    work, url, pulls = world
    opener = _Opener(pulls)
    opener.down = False
    _real_client(monkeypatch, opener)
    assert cli.main(["--db", url, "reasons", str(work), "--refresh"]) == 0
    stored = (_reasons(url), _sources(url))
    assert stored[1] == {pin: f"PR #{n}" for n, pin in enumerate(PINS, 1)}
    updates = len(_events(url, "decision.reason_updated"))
    opener.down = True
    assert cli.main(["--db", url, "reasons", str(work), "--refresh"]) == 0
    assert (_reasons(url), _sources(url)) == stored
    assert len(_events(url, "decision.reason_updated")) == updates


def test_a_refresh_never_makes_a_reason_worse(world) -> None:
    work, url, pulls = world
    store = Store(url)
    reasons.refresh(store, work, REPO, FakeGitHub(pulls=pulls))
    stored = (_reasons(url), _sources(url))
    updates = len(_events(url, "decision.reason_updated"))
    # one lookup unanswered (no stop), then answered with nothing: alpha's commit is all that
    # is found, and it is a bare bump, so the PR reason stays both times
    flaky = FakeGitHub(pulls=pulls, failing={("commit", _sha(pulls, 1))})
    for client in (flaky, FakeGitHub()):
        assert reasons.refresh(store, work, REPO, client).updated == []
        assert (_reasons(url), _sources(url)) == stored
    assert flaky.stopped is None
    assert len(_events(url, "decision.reason_updated")) == updates
    # an equally specific source does replace it: the reason now comes from another PR
    moved = {_sha(pulls, 1): [_pr(11, "alpha 2 breaks the upload call we use.")]}
    r = reasons.refresh(store, work, REPO, FakeGitHub(pulls=moved))
    assert [(before, after) for _, before, after in r.updated] == [("PR #1", "PR #11")]


def test_reason_ranks_follow_the_spec_order(world) -> None:
    _, url, _ = world
    [alpha] = [d for d in Store(url).list_decisions(REPO) if d.snippet == "alpha<2"]

    def rank(reason: str | None, source: str | None) -> int:
        return reasons._rank(alpha.model_copy(update={"reason": reason, "reason_source": source}))

    order = [
        rank(None, None),
        rank(BUMP, "commit abc1234"),
        rank("alpha 2 breaks uploads", "issue #3 via PR #1"),
        rank("alpha 2 breaks uploads", "PR #1"),
        rank("Keep alpha below 2: uploads break", "commit abc1234"),
        rank("alpha 2 breaks uploads", "inline comment"),
        rank("alpha 2 breaks uploads (assumes: x)", "llm over PR #1"),
    ]
    assert order == sorted(order) and len(set(order)) == len(order)
    assert rank("alpha 2 breaks uploads", "PR #1 review") == rank("alpha 2 breaks uploads", "PR #1")


def test_the_help_says_what_only_unknown_skips(capsys) -> None:
    with pytest.raises(SystemExit):
        cli.main(["reasons", "--help"])
    out = " ".join(capsys.readouterr().out.split())
    assert "unknown or a bare version bump" in out
    assert "keyed by decision id" in out and "full --refresh without --only-unknown" in out
    assert "keyed by decision id" in " ".join((cli.cmd_reasons.__doc__ or "").split())
