"""GitHub REST client for the reason finder (spec 04, slice 04-1). Plain code, never the LLM.

Four GET endpoints on the standard library's `urllib.request`, so the core install doesn't grow.
The reason finder talks to the `GitHub` Protocol; tests and the demo use `FakeGitHub`.

- Opt-in: DT_PR_REASONS=1. The benchmark's sample check of thread reasons failed
  (docs/bench/results.md), so by spec 04's rule the lookups are off unless the flag is set.
- Token: GITHUB_TOKEN or GH_TOKEN. No token, or a repo that can't be mapped to `owner/name`,
  means no client (`client_from_env` returns None after one line on stderr).
- One cache per client (one client per run), keyed by commit sha, PR number and issue number. A
  cache hit costs nothing.
- DT_GITHUB_MAX caps the calls per run (default 300). A rate limit (429, or a 403 that says so),
  a rejected token or GitHub being unreachable stops further calls for the run. So do three
  answers in a row that are a 5xx or too large. Any other 403 (e.g. a token without
  `issues: read`) answers empty, like a 404, and the run goes on. Nothing raises: a lookup that
  can't be made answers empty, so the decision keeps the reason it has.
- `unanswered` counts the lookups that got no real answer (a 2xx, or a 404 / 422 / non-rate-limit
  403 meaning "no such thing" or "can't see it"). A caller compares it before and after to tell
  "nothing there" from "not reached".
- The token is sent only to api.github.com: redirects are not followed, and it is never printed.

What comes back is untrusted text written by anyone who can open a PR or comment. Callers treat
it as data (spec 04, "Untrusted text").
"""

from __future__ import annotations

import http.client
import json
import os
import re
import sys
import urllib.error
import urllib.request
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from decision_tracker import git

API = "https://api.github.com"
DEFAULT_MAX = 300
# spec 04, size caps: 20 comments per thread
THREAD_COMMENTS = 20
# review comments are filtered by file before that cap applies, so read one full page
REVIEW_COMMENTS = 100
TIMEOUT_SECONDS = 10.0
# a larger answer is dropped unread: nothing we want from a thread is this big
MAX_BODY = 2_000_000
# this many 5xx or oversized answers in a row end the run's lookups: each can take the timeout
MAX_TROUBLE = 3
# how much of an error body is read to tell a rate limit from a permission 403
MAX_ERROR_BODY = 64_000

Json = dict[str, Any]

# the name may hold dots but is never "." or "..": the id goes into a URL path
_REPO_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]*/(?!\.\.?$)[A-Za-z0-9._-]+")
_HOST = r"(?i:github\.com)"  # hostnames are case-insensitive
_REMOTE = re.compile(
    # https or ssh:// with an optional user and port, or scp-style `user@github.com:o/r`
    rf"(?:(?:https|ssh)://(?:[^@/\s]+@)?{_HOST}(?::\d+)?/|[^@/:\s]+@{_HOST}:)"
    r"(?P<id>[^/\s]+/[^/\s]+?)(?:\.git)?/?"
)
_SHA = re.compile(r"[0-9a-fA-F]{7,40}")


class GitHub(Protocol):
    """What the reason finder needs from GitHub. Every method answers empty (or None) when the
    lookup can't be made.

    There is deliberately no `pull(number)`: `commits/{sha}/pulls` already returns each PR's
    title, body, user, `merged_at` and `base.ref`, which is all the reason finder needs."""

    @property
    def available(self) -> bool:
        """False once no more calls will be made this run, so a caller can stop early. Cached
        lookups still answer."""
        ...

    @property
    def repo(self) -> str:
        """`owner/name`, so a closing reference to another repo can be told apart."""
        ...

    @property
    def stopped(self) -> str | None:
        """Why a lookup was refused this run (budget, rate limit, GitHub down), else None. Once
        set, an empty answer means "not looked up", not "nothing there"."""
        ...

    @property
    def unanswered(self) -> int:
        """How many lookups so far got no real answer from GitHub (a 5xx, an oversized body,
        unreachable, refused, over budget). It only grows: if it is the same before and after
        some lookups, each of them was answered, and empty means "nothing there"."""
        ...

    def pulls_for_commit(self, sha: str) -> list[Json]:
        """GET /commits/{sha}/pulls: the PRs that list the commit (title, body, user, ...)."""
        ...

    def review_comments(self, number: int) -> list[Json]:
        """GET /pulls/{n}/comments: review comments (path, diff_hunk, body, user)."""
        ...

    def issue_comments(self, number: int) -> list[Json]:
        """GET /issues/{n}/comments: the first 20 conversation comments of a PR or an issue."""
        ...

    def issue(self, number: int) -> Json | None:
        """GET /issues/{n}: title, body, user."""
        ...


class Opener(Protocol):
    """The slice of `urllib.request.OpenerDirector` used here, so tests can inject a fake."""

    def open(self, fullurl: urllib.request.Request, *, timeout: float) -> Any: ...


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect could carry the Authorization header to another host. Don't follow any."""

    def redirect_request(self, req: Any, fp: Any, code: Any, msg: Any, headers: Any, newurl: Any):
        return None


def parse_remote(url: str) -> str | None:
    """`owner/name` from a github.com remote URL (https, scp-style or ssh://), else None."""
    m = _REMOTE.fullmatch(url.strip())
    return m["id"] if m and _REPO_ID.fullmatch(m["id"]) else None


def repo_id(repo: Path, env: Mapping[str, str] | None = None) -> str | None:
    """DT_REPO_ID if it is set (None if it isn't `owner/name`), else the `origin` remote."""
    env = os.environ if env is None else env
    given = env.get("DT_REPO_ID", "").strip().removesuffix(".git")
    if given:
        return given if _REPO_ID.fullmatch(given) else None
    url = git.config_value(repo, "remote.origin.url")
    return parse_remote(url) if url else None


def token(env: Mapping[str, str] | None = None) -> str | None:
    env = os.environ if env is None else env
    return env.get("GITHUB_TOKEN", "").strip() or env.get("GH_TOKEN", "").strip() or None


def pr_reasons_on(env: Mapping[str, str] | None = None) -> bool:
    """Reasons from PR and issue threads are behind a flag: on only with DT_PR_REASONS=1,
    exactly (" 1 " is off), the same test action.yml's shell makes."""
    env = os.environ if env is None else env
    return env.get("DT_PR_REASONS", "") == "1"


def _budget(env: Mapping[str, str]) -> int:
    raw = env.get("DT_GITHUB_MAX", str(DEFAULT_MAX))
    try:
        return max(0, int(raw))
    except ValueError:
        print(
            f"warning: DT_GITHUB_MAX={raw!r} isn't a number; using {DEFAULT_MAX}", file=sys.stderr
        )
        return DEFAULT_MAX


class RestClient:
    """The real client. Make one per run: the cache, the call count and the stop are per client."""

    def __init__(
        self, repo: str, token: str, *, max_calls: int = DEFAULT_MAX, opener: Opener | None = None
    ) -> None:
        if not _REPO_ID.fullmatch(repo):
            raise ValueError(f"not an owner/name repo id: {repo!r}")
        self.repo = repo
        self.max_calls = max_calls
        self.calls = 0
        self.stopped: str | None = None  # why no more calls are made this run
        self.unanswered = 0  # lookups that got no real answer from GitHub
        self._trouble = 0  # 5xx or oversized answers in a row
        self._token = token
        self._opener = opener or urllib.request.build_opener(_NoRedirect)
        self._cache: dict[tuple[str, str | int], Any] = {}

    @property
    def available(self) -> bool:
        """False once the budget is spent or GitHub said stop: uncached lookups answer empty."""
        return self.stopped is None and self.calls < self.max_calls

    def pulls_for_commit(self, sha: str) -> list[Json]:
        if not _SHA.fullmatch(sha):
            return []
        return _dicts(self._get(("commit", sha.lower()), f"commits/{sha}/pulls?per_page=100"))

    def review_comments(self, number: int) -> list[Json]:
        if not _is_number(number):
            return []
        path = f"pulls/{number}/comments?per_page={REVIEW_COMMENTS}"
        return _dicts(self._get(("review", number), path))

    def issue_comments(self, number: int) -> list[Json]:
        if not _is_number(number):
            return []
        path = f"issues/{number}/comments?per_page={THREAD_COMMENTS}"
        return _dicts(self._get(("comments", number), path))[:THREAD_COMMENTS]

    def issue(self, number: int) -> Json | None:
        if not _is_number(number):
            return None
        got = self._get(("issue", number), f"issues/{number}")
        return got if isinstance(got, dict) else None

    def _stop(self, why: str) -> None:
        self.stopped = why
        print(f"github: {why}; no more lookups this run", file=sys.stderr)

    def _trouble_again(self, what: str) -> None:
        """A 5xx or an oversized body: not an answer. Three in a row stop the run."""
        self._trouble += 1
        if self._trouble >= MAX_TROUBLE:
            self._stop(f"GitHub keeps failing ({self._trouble} answers in a row, last: {what})")

    def _get(self, key: tuple[str, str | int], path: str) -> Any:
        """The decoded JSON for `path`, or None. Only an answer from GitHub is cached; anything
        else adds one to `unanswered`."""
        if key in self._cache:
            return self._cache[key]
        self.unanswered += 1  # taken back below, once GitHub has answered
        if self.stopped:
            return None
        if self.calls >= self.max_calls:
            self._stop(f"DT_GITHUB_MAX reached ({self.max_calls} calls)")
            return None
        self.calls += 1
        req = urllib.request.Request(
            f"{API}/repos/{self.repo}/{path}",
            headers={
                "Accept": "application/vnd.github+json",
                "Authorization": f"Bearer {self._token}",
                "X-GitHub-Api-Version": "2022-11-28",
                "User-Agent": "decision-tracker",
            },
        )
        data: Any = None
        try:
            with self._opener.open(req, timeout=TIMEOUT_SECONDS) as resp:
                raw = resp.read(MAX_BODY + 1)
            if len(raw) > MAX_BODY:
                self._trouble_again("too large")
                return None
            data = json.loads(raw.decode("utf-8", "replace"))
        except urllib.error.HTTPError as e:
            limited = e.code in (403, 429) and _is_rate_limit(e)
            e.close()
            if limited:
                self._stop(f"rate limited (HTTP {e.code})")
                return None
            if e.code == 401:
                self._stop("the token was rejected (HTTP 401)")
                return None
            if 300 <= e.code < 400:
                self._stop(f"the repo has moved (HTTP {e.code}, redirect not followed)")
                return None
            if e.code >= 500:
                self._trouble_again(f"HTTP {e.code}")
                return None  # GitHub's trouble, not an answer: don't cache it
            # 404 / 422 (no such commit, PR or issue) or a 403 that isn't a rate limit (the
            # token can't see this, e.g. no `issues: read`): an answer, and it is empty
        except (OSError, ValueError, http.client.HTTPException, RecursionError) as e:
            # unreachable, timed out, cut off mid-answer, or not JSON we can decode
            self._stop(f"GitHub is unavailable ({type(e).__name__})")
            return None
        self.unanswered -= 1
        self._trouble = 0
        self._cache[key] = data
        return data


def _is_rate_limit(e: urllib.error.HTTPError) -> bool:
    """429, or a 403 that GitHub marks as a rate limit: no requests left, a retry-after header,
    or a message saying so (secondary limits only say it in the message)."""
    if e.code == 429:
        return True
    headers = e.headers
    if headers is not None and (
        (headers.get("x-ratelimit-remaining") or "").strip() == "0" or headers.get("retry-after")
    ):
        return True
    try:
        raw = e.read(MAX_ERROR_BODY)
        body = json.loads(raw.decode("utf-8", "replace")) if raw else None
    except (OSError, ValueError, AttributeError, http.client.HTTPException, RecursionError):
        return False
    message = body.get("message") if isinstance(body, dict) else None
    return isinstance(message, str) and "rate limit" in message.lower()


def _is_number(number: object) -> bool:
    return isinstance(number, int) and not isinstance(number, bool) and number > 0


def _dicts(data: Any) -> list[Json]:
    return [x for x in data if isinstance(x, dict)] if isinstance(data, list) else []


def client_from_env(
    repo: Path,
    env: Mapping[str, str] | None = None,
    opener: Opener | None = None,
    *,
    quiet: bool = False,
) -> RestClient | None:
    """The client for this run, or None (with one line on stderr) when the lookups are not
    turned on, there is no token or the repo can't be mapped to `owner/name`. With None the
    reason finder behaves as without GitHub. The lookups are opt-in: only DT_PR_REASONS=1
    turns them on. `quiet` leaves out the line on stderr."""
    env = os.environ if env is None else env
    tok = token(env)
    if not pr_reasons_on(env):
        why = "DT_PR_REASONS is not 1"
    elif not tok:
        why = "no GITHUB_TOKEN or GH_TOKEN"
    elif (rid := repo_id(repo, env)) is None:
        why = "can't tell which GitHub repo this is (set DT_REPO_ID=owner/name)"
    else:
        return RestClient(rid, tok, max_calls=_budget(env), opener=opener)
    if not quiet:
        print(f"github: {why}; PR and issue lookups skipped", file=sys.stderr)
    return None


@dataclass
class FakeGitHub:
    """Recorded answers for tests and the demo, keyed like the real cache. `asked` records every
    lookup in order. With `max_calls`, lookups past it are refused, as the real budget does.
    A lookup in `failing` (or every lookup, with `down`) gets no answer, as on a 5xx: it counts
    in `unanswered`, and MAX_TROUBLE of them in a row stop the run, as in the real client.

    It lives in this module, not in `tests/`, on purpose: spec 04 has `make demo` show a `PR #N`
    reason from the demo repo's botocore PR through this fake, with no token or network.

    `stop_after=n` acts like GitHub stopping the run (a rate limit) after n lookups: from then on
    `available` is False and every lookup answers empty (and is still recorded in `asked`), as
    `RestClient` does."""

    pulls: dict[str, list[Json]] = field(default_factory=dict)  # by commit sha
    reviews: dict[int, list[Json]] = field(default_factory=dict)  # by PR number
    comments: dict[int, list[Json]] = field(default_factory=dict)  # by PR or issue number
    issues: dict[int, Json] = field(default_factory=dict)  # by issue number
    asked: list[tuple[str, str | int]] = field(default_factory=list)
    repo: str = "o/r"
    max_calls: int | None = None
    stop_after: int | None = None  # lookups answered before it acts rate limited
    stopped: str | None = None
    failing: set[tuple[str, str | int]] = field(default_factory=set)
    down: bool = False
    unanswered: int = 0
    trouble: int = 0  # failed lookups in a row

    @property
    def available(self) -> bool:
        if self.stopped is not None:
            return False
        if self.stop_after is not None and len(self.asked) >= self.stop_after:
            return False
        return self.max_calls is None or len(self.asked) < self.max_calls

    def _ask(self, kind: str, key: str | int) -> bool:
        """Record the lookup; True if it gets its recorded answer."""
        if self.stop_after is not None and len(self.asked) >= self.stop_after:
            self.stopped = self.stopped or f"rate limited after {self.stop_after} lookups"
            self.asked.append((kind, key))
            self.unanswered += 1
            return False
        if self.stopped is None and self.max_calls is not None:
            if len(self.asked) >= self.max_calls:
                self.stopped = f"budget of {self.max_calls} reached"
        if self.stopped is not None:
            self.unanswered += 1
            return False
        self.asked.append((kind, key))
        if self.down or (kind, key) in self.failing:
            self.unanswered += 1
            self.trouble += 1
            if self.trouble >= MAX_TROUBLE:
                self.stopped = f"GitHub keeps failing ({self.trouble} answers in a row)"
            return False
        self.trouble = 0
        return True

    def pulls_for_commit(self, sha: str) -> list[Json]:
        return _dicts(self.pulls.get(sha, [])) if self._ask("commit", sha) else []

    def review_comments(self, number: int) -> list[Json]:
        return _dicts(self.reviews.get(number, [])) if self._ask("review", number) else []

    def issue_comments(self, number: int) -> list[Json]:
        if not self._ask("comments", number):
            return []
        return _dicts(self.comments.get(number, []))[:THREAD_COMMENTS]

    def issue(self, number: int) -> Json | None:
        got = self.issues.get(number) if self._ask("issue", number) else None
        return got if isinstance(got, dict) else None
