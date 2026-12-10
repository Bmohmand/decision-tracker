"""The GitHub client for reasons (spec 04, slice 04-1). No network: a fake opener answers."""

from __future__ import annotations

import http.client
import io
import json
import subprocess
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from email.message import Message
from pathlib import Path
from typing import Any

import pytest

from decision_tracker import github as gh

SHA = "a" * 40
TOKEN = "ghs_secret_token"


@dataclass
class Err:
    code: int
    headers: dict[str, str] = field(default_factory=dict)
    body: Any = None


class FakeOpener:
    """Answers by URL path (after /repos/o/r/). An int answer is an HTTP error, an `Err` is an
    HTTP error with headers and a body, an exception is raised, anything else is the JSON body.
    Keeps the requests it saw."""

    def __init__(self, answers: dict[str, Any] | None = None, default: Any = None) -> None:
        self.answers = answers or {}
        self.default = default
        self.requests: list[urllib.request.Request] = []

    def open(self, fullurl: urllib.request.Request, *, timeout: float) -> Any:
        self.requests.append(fullurl)
        path = fullurl.full_url.removeprefix(f"{gh.API}/repos/o/r/").split("?")[0]
        answer = self.answers.get(path, self.default)
        if isinstance(answer, int):
            answer = Err(answer)
        if isinstance(answer, Err):
            headers = Message()
            for k, v in answer.headers.items():
                headers[k] = v
            body = io.BytesIO(json.dumps(answer.body).encode() if answer.body else b"")
            raise urllib.error.HTTPError(fullurl.full_url, answer.code, "no", headers, body)
        if isinstance(answer, Exception):
            raise answer
        body = answer if isinstance(answer, bytes) else json.dumps(answer).encode()
        return io.BytesIO(body)


def client(opener: FakeOpener, max_calls: int = gh.DEFAULT_MAX) -> gh.RestClient:
    return gh.RestClient("o/r", TOKEN, max_calls=max_calls, opener=opener)


def test_the_four_lookups_and_what_is_sent() -> None:
    opener = FakeOpener(
        {
            f"commits/{SHA}/pulls": [{"number": 7, "title": "Pin urllib3"}, "junk"],
            "pulls/7/comments": [{"path": "requirements.txt", "body": "until botocore is fixed"}],
            "issues/7/comments": [{"body": f"c{i}"} for i in range(30)],
            "issues/12": {"title": "botocore breaks", "body": "on urllib3 2.0"},
        }
    )
    c = client(opener)
    assert c.pulls_for_commit(SHA) == [{"number": 7, "title": "Pin urllib3"}]
    assert c.review_comments(7)[0]["path"] == "requirements.txt"
    comments = c.issue_comments(7)
    assert [x["body"] for x in comments] == [f"c{i}" for i in range(20)]  # first 20 only
    assert c.issue(12) == {"title": "botocore breaks", "body": "on urllib3 2.0"}
    assert c.calls == 4
    urls = [r.full_url for r in opener.requests]
    assert all(u.startswith("https://api.github.com/repos/o/r/") for u in urls)
    assert urls[2].endswith("issues/7/comments?per_page=20")  # one page, never the next
    assert opener.requests[0].get_header("Authorization") == f"Bearer {TOKEN}"


def test_cache_hits_do_not_spend_budget() -> None:
    opener = FakeOpener({f"commits/{SHA}/pulls": [{"number": 7}], "issues/9": 404})
    c = client(opener)
    for _ in range(3):
        assert c.pulls_for_commit(SHA) == [{"number": 7}]
        assert c.pulls_for_commit(SHA.upper()) == [{"number": 7}]
        assert c.issue(9) is None  # a 404 is an answer too, and is cached
    assert c.calls == 2 and len(opener.requests) == 2
    assert c.available


def test_the_cap_stops_calls(capsys: pytest.CaptureFixture[str]) -> None:
    opener = FakeOpener(default=[{"body": "x"}])
    c = client(opener, max_calls=2)
    assert c.issue_comments(1) and c.issue_comments(2)
    assert not c.available
    assert c.issue_comments(3) == [] and c.review_comments(4) == [] and c.issue(5) is None
    assert c.issue_comments(1) == [{"body": "x"}]  # still served from the cache
    assert len(opener.requests) == 2
    err = capsys.readouterr().err
    assert err.count("\n") == 1 and "DT_GITHUB_MAX reached (2 calls)" in err


RATE_LIMITS = [
    Err(429),
    Err(403, {"X-RateLimit-Remaining": "0"}, {"message": "API rate limit exceeded"}),
    Err(403, {"x-ratelimit-remaining": "0"}),
    Err(403, {"Retry-After": "60"}),
    Err(
        403,
        {"x-ratelimit-remaining": "4000"},
        {"message": "You have exceeded a secondary rate limit"},
    ),
]


@pytest.mark.parametrize("err", RATE_LIMITS)
def test_a_rate_limit_mid_run_stops_calls_without_raising(
    err: Err, capsys: pytest.CaptureFixture[str]
) -> None:
    code = err.code
    opener = FakeOpener({"issues/1": {"title": "ok"}, "issues/2": err}, default=[{"n": 1}])
    c = client(opener)
    assert c.issue(1) == {"title": "ok"}
    assert c.issue(2) is None
    assert c.stopped and not c.available
    assert c.pulls_for_commit(SHA) == [] and c.review_comments(3) == [] and c.issue(2) is None
    assert c.issue(1) == {"title": "ok"}
    assert len(opener.requests) == 2
    err = capsys.readouterr().err
    assert err.count("\n") == 1 and f"HTTP {code}" in err and TOKEN not in err


@pytest.mark.parametrize(
    "err",
    [
        Err(403),  # no headers, no body
        Err(
            403,
            {"x-ratelimit-remaining": "4999"},
            {
                "message": "Resource not accessible by integration",
                "documentation_url": "https://docs.github.com/rest#rate-limiting",
            },
        ),
        Err(403, {"x-ratelimit-remaining": "4999"}, ["not", "a", "dict"]),
    ],
)
def test_a_permission_403_answers_empty_and_the_run_goes_on(
    err: Err, capsys: pytest.CaptureFixture[str]
) -> None:
    opener = FakeOpener({"issues/5": err}, default=[{"number": 7}])
    c = client(opener)
    assert c.issue(5) is None and c.issue(5) is None  # empty, and cached like a 404
    assert not c.stopped and c.available
    assert c.pulls_for_commit(SHA) == [{"number": 7}]
    assert len(opener.requests) == 2
    assert capsys.readouterr().err == ""


@pytest.mark.parametrize(
    "failure",
    [
        urllib.error.URLError("dns"),
        TimeoutError(),
        b"<html>not json",
        ValueError("x"),
        http.client.IncompleteRead(b"half"),
        http.client.BadStatusLine("junk"),
        RecursionError(),
        b"[" * 200_000,  # nesting deeper than the JSON decoder goes
    ],
)
def test_network_trouble_never_raises(failure: Any, capsys: pytest.CaptureFixture[str]) -> None:
    opener = FakeOpener(default=failure)
    c = client(opener)
    assert c.pulls_for_commit(SHA) == [] and c.issue(1) is None
    assert len(opener.requests) == 1 and c.stopped
    assert TOKEN not in capsys.readouterr().err


def test_bad_input_makes_no_call() -> None:
    opener = FakeOpener(default={"not": "a list"})
    c = client(opener)
    assert c.pulls_for_commit("HEAD; rm -rf") == [] and not opener.requests
    assert c.review_comments(1) == []  # a non-list answer is empty, not a crash
    with pytest.raises(ValueError):
        gh.RestClient("../o/r", TOKEN)


def test_redirects_are_not_followed() -> None:
    req = urllib.request.Request(f"{gh.API}/repos/o/r/issues/1")
    assert gh._NoRedirect().redirect_request(req, None, 302, "", {}, "https://evil.test/") is None


@pytest.mark.parametrize(
    ("url", "want"),
    [
        ("https://github.com/Bmohmand/decision-tracker.git", "Bmohmand/decision-tracker"),
        ("https://github.com/Bmohmand/decision-tracker", "Bmohmand/decision-tracker"),
        ("https://x-access-token:abc@github.com/o/r.git/", "o/r"),
        ("git@github.com:o/my.repo.git", "o/my.repo"),
        ("ssh://git@github.com/o/r.git\n", "o/r"),
        ("ssh://git@github.com:22/o/r.git", "o/r"),
        ("https://GitHub.com/o/r", "o/r"),
        ("https://github.com:443/o/r.git", "o/r"),
        ("org-1@github.com:o/r.git", "o/r"),
        ("git@GITHUB.COM:o/r", "o/r"),
        ("git@github.com:22/o/r.git", None),  # scp form has no port: "22/o" then "/r" is junk
        ("git@github.com/o/r.git", None),  # neither scp nor ssh://
        ("ssh://git@github.com.evil.test/o/r.git", None),
        ("https://gitlab.com/o/r.git", None),
        ("https://github.com.evil.test/o/r.git", None),
        ("https://github.com/o/r/extra", None),
        ("/srv/git/r.git", None),
    ],
)
def test_parse_remote(url: str, want: str | None) -> None:
    assert gh.parse_remote(url) == want


def _repo(tmp_path: Path, remote: str | None) -> Path:
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    if remote:
        subprocess.run(["git", "-C", str(tmp_path), "remote", "add", "origin", remote], check=True)
    return tmp_path


def test_repo_id_from_env_then_origin(tmp_path: Path) -> None:
    repo = _repo(tmp_path, "git@github.com:o/from-remote.git")
    assert gh.repo_id(repo, {"DT_REPO_ID": "o/from-env"}) == "o/from-env"
    assert gh.repo_id(repo, {"DT_REPO_ID": "o/from-env.git"}) == "o/from-env"
    assert gh.repo_id(repo, {"DT_REPO_ID": "local/../x y"}) is None  # set but not owner/name
    assert gh.repo_id(repo, {}) == "o/from-remote"


def test_no_token_or_no_repo_means_no_client(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = _repo(tmp_path, None)
    assert gh.client_from_env(repo, {"DT_REPO_ID": "o/r", "DT_PR_REASONS": "1"}) is None
    err = capsys.readouterr().err
    assert err.count("\n") == 1 and "no GITHUB_TOKEN or GH_TOKEN" in err
    on = {"GH_TOKEN": TOKEN, "DT_PR_REASONS": "1"}
    assert gh.client_from_env(repo, on) is None  # no origin remote
    err = capsys.readouterr().err
    assert err.count("\n") == 1 and "DT_REPO_ID" in err and TOKEN not in err


def test_client_from_env(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    opener = FakeOpener(default=[])
    env = {"GITHUB_TOKEN": " ", "GH_TOKEN": TOKEN, "DT_REPO_ID": "o/r", "DT_GITHUB_MAX": "1"}
    # opt-in: with a token and a repo, still no client unless DT_PR_REASONS is exactly 1
    for value in (None, "", "0", "true", "yes", "2", " 1 "):
        off = env if value is None else {**env, "DT_PR_REASONS": value}
        assert gh.client_from_env(tmp_path, off, opener) is None
        assert gh.client_from_env(tmp_path, off, opener, quiet=True) is None
    err = capsys.readouterr().err
    assert err.count("\n") == 7 and "DT_PR_REASONS is not 1" in err and TOKEN not in err
    assert opener.requests == []
    env["DT_PR_REASONS"] = "1"
    c = gh.client_from_env(tmp_path, env, opener)
    assert c is not None and c.repo == "o/r" and c.max_calls == 1
    assert gh.token({"GITHUB_TOKEN": "a", "GH_TOKEN": "b"}) == "a"
    env["DT_GITHUB_MAX"] = "lots"
    c = gh.client_from_env(tmp_path, env, opener)
    assert c is not None and c.max_calls == gh.DEFAULT_MAX
    assert "DT_GITHUB_MAX='lots'" in capsys.readouterr().err


def test_the_fake_is_a_github_and_records_lookups() -> None:
    fake: gh.GitHub = gh.FakeGitHub(
        pulls={SHA: [{"number": 7}]},
        reviews={7: [{"path": "a.py"}]},
        comments={7: [{"body": str(i)} for i in range(25)]},
        issues={12: {"title": "why"}},
    )
    assert fake.pulls_for_commit(SHA) == [{"number": 7}] and fake.pulls_for_commit("b" * 40) == []
    assert fake.review_comments(7) == [{"path": "a.py"}]
    assert len(fake.issue_comments(7)) == 20
    assert fake.issue(12) == {"title": "why"} and fake.issue(13) is None
    assert isinstance(fake, gh.FakeGitHub) and fake.asked[0] == ("commit", SHA)
    assert len(fake.asked) == 6 and fake.available
    real: gh.GitHub = client(FakeOpener())  # the real client is a GitHub too
    assert real.available


def test_the_fake_can_stop_mid_run() -> None:
    fake = gh.FakeGitHub(pulls={SHA: [{"number": 7}]}, issues={12: {"title": "why"}}, stop_after=2)
    assert fake.pulls_for_commit(SHA) == [{"number": 7}] and fake.available
    assert fake.issue(12) == {"title": "why"} and not fake.available
    assert fake.pulls_for_commit(SHA) == [] and fake.issue(12) is None
    assert fake.review_comments(7) == [] and fake.issue_comments(7) == []
    assert len(fake.asked) == 6  # lookups after the stop are still recorded


@pytest.mark.parametrize("code", [401, 301, 302])
def test_a_rejected_token_or_a_moved_repo_stops_the_run(
    code: int, capsys: pytest.CaptureFixture[str]
) -> None:
    opener = FakeOpener(default=code)
    c = client(opener)
    assert c.issue(1) is None and c.issue(1) is None and c.issue_comments(2) == []
    assert c.stopped and len(opener.requests) == 1
    err = capsys.readouterr().err
    assert err.count("\n") == 1 and f"HTTP {code}" in err and TOKEN not in err


def test_a_server_error_is_not_cached_as_an_answer() -> None:
    opener = FakeOpener({"issues/1": 503})
    c = client(opener)
    assert c.issue(1) is None and c.available
    opener.answers["issues/1"] = {"title": "back"}
    assert c.issue(1) == {"title": "back"}
    assert c.calls == 2


def test_an_oversized_answer_is_dropped() -> None:
    opener = FakeOpener({"issues/1": b'"' + b"a" * gh.MAX_BODY + b'"'}, default=[{"body": "x"}])
    c = client(opener)
    assert c.issue(1) is None
    assert c.available and c.issue_comments(1) == [{"body": "x"}]


@pytest.mark.parametrize("rid", ["o/.", "o/..", "./r", "../r", "o/r/x", "o"])
def test_dot_names_are_not_repo_ids(rid: str, tmp_path: Path) -> None:
    assert gh.repo_id(tmp_path, {"DT_REPO_ID": rid}) is None
    assert gh.parse_remote(f"https://github.com/{rid}") is None
    assert gh.parse_remote(f"git@github.com:{rid}.git") is None
    with pytest.raises(ValueError):
        gh.RestClient(rid, TOKEN)


@pytest.mark.parametrize("number", ["7", "7/../../x", None, 1.5, True, 0, -3])
def test_a_non_number_makes_no_call(number: Any) -> None:
    opener = FakeOpener(default=[{"body": "x"}])
    c = client(opener)
    assert c.issue(number) is None
    assert c.review_comments(number) == [] and c.issue_comments(number) == []
    assert not opener.requests


def test_unanswered_tells_no_answer_from_nothing_there() -> None:
    big = b'"' + b"a" * gh.MAX_BODY + b'"'
    opener = FakeOpener({"issues/1": 500, "issues/2": 404, "issues/3": big}, default=[])
    c = client(opener)
    assert c.issue(2) is None and c.issue_comments(2) == [] and c.unanswered == 0  # answered
    assert c.issue(1) is None and c.unanswered == 1  # a 5xx is not an answer
    assert c.issue(3) is None and c.unanswered == 2  # nor is a body too large to read
    assert c.issue(2) is None and c.unanswered == 2  # a cache hit was answered before
    assert c.available and c.stopped is None
    refused = client(FakeOpener(default=[]), max_calls=1)
    assert refused.issue_comments(1) == [] and refused.unanswered == 0
    assert refused.issue_comments(2) == [] and refused.unanswered == 1  # over budget: not reached


def test_three_failed_answers_in_a_row_stop_the_run(capsys: pytest.CaptureFixture[str]) -> None:
    opener = FakeOpener({"issues/9": {"title": "fine"}}, default=502)
    c = client(opener)
    # two failures, an answer, two more: never three in a row
    assert [c.issue(n) for n in (1, 2, 9, 3, 4)] == [None, None, {"title": "fine"}, None, None]
    assert c.available and len(opener.requests) == 5
    opener.answers["issues/6"] = b'"' + b"a" * gh.MAX_BODY + b'"'  # oversized counts too
    assert c.issue(6) is None and c.stopped and "keeps failing" in c.stopped
    assert [c.issue(n) for n in range(10, 20)] == [None] * 10
    assert len(opener.requests) == 6 and c.unanswered == 15
    err = capsys.readouterr().err
    assert err.count("\n") == 1 and "keeps failing" in err and TOKEN not in err


def test_the_fake_counts_unanswered_lookups_like_the_client() -> None:
    fake: gh.GitHub = gh.FakeGitHub(issues={1: {"title": "why"}}, failing={("issue", 2)})
    assert fake.issue(1) == {"title": "why"} and fake.issue(3) is None and fake.unanswered == 0
    assert fake.issue(2) is None and fake.unanswered == 1 and fake.stopped is None
    down = gh.FakeGitHub(issues={1: {"title": "why"}}, down=True)
    assert [down.issue(1) for _ in range(5)] == [None] * 5
    assert down.stopped and len(down.asked) == gh.MAX_TROUBLE and down.unanswered == 5
