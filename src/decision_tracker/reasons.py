"""Reason finder: why does this decision exist?

Order of sources, cheapest first:
1. the inline comment on the line (or the comment line just above it)
2. the commit that introduced the line (git blame -> message subject + body)
3. with a GitHub client (spec 04): the PR that introduced the commit (body, title, review
   comments on the file, conversation comments), then the issues that PR closes
4. optional LLM pass (ANTHROPIC_API_KEY set) that reads 1+2 and writes a one-sentence
   reason + the assumption behind it, returned as JSON and schema-validated.

PR and issue text is untrusted: anyone who can comment wrote it. It can only become the reason
text and its source, and only a passage (a paragraph or one comment) that names something on
the line, the same test a commit message has to pass. Origin stays the git author (hard rule 2).
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any, NamedTuple

from pydantic import BaseModel, ValidationError

from decision_tracker import git
from decision_tracker.github import THREAD_COMMENTS, GitHub
from decision_tracker.models import Decision

_INLINE = re.compile(r"(?:#|//)\s*(?:noqa[:\s][^\s]*\s*)?(.*)$")
_MARKER_PREFIX = re.compile(r"^(HACK|NOTE|WORKAROUND|XXX|FIXME)[:\s]+", re.I)
_UNINFORMATIVE = {"", "wip", "fix", "update", "initial commit", "init", "changes"}


_SKIP_REASON = re.compile(r"""reason\s*=\s*["']([^"']+)["']""")
_IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]{3,}")
_STOP = {
    "import",
    "from",
    "pytest",
    "mark",
    "skip",
    "reason",
    "true",
    "false",
    "return",
    "noqa",
    "type",
    "ignore",
    "self",
    "none",
    "def",
    "class",
    "assert",
}


def _mentions_snippet(snippet: str, message: str) -> bool:
    """Only trust a commit message as the reason if it names something on the line.
    A commit that touched 40 files and says 'Initial commit' explains nothing."""
    code = snippet.split("#", 1)[0]
    tokens = {t.lower() for t in _IDENT.findall(code)} - _STOP
    msg = message.lower()
    return any(t in msg for t in tokens)


def _inline_reason(snippet: str, prev_line: str | None) -> str | None:
    m = _SKIP_REASON.search(snippet)
    if m and len(m.group(1).split()) >= 3:
        return m.group(1)
    for candidate in (snippet, prev_line or ""):
        if "#" not in candidate and "//" not in candidate:
            continue
        m = _INLINE.search(candidate)
        if not m:
            continue
        text = _MARKER_PREFIX.sub("", m.group(1).strip()).strip()
        # skip bare suppression codes like "E501" or "type: ignore"
        if len(text.split()) >= 3:
            return text
    return None


class LLMReason(BaseModel):
    reason: str
    assumption: str


def _llm_reason(d: Decision, commit_msg: str, context: str) -> LLMReason | None:
    if not os.environ.get("ANTHROPIC_API_KEY"):
        return None
    try:
        import anthropic  # optional dependency
    except ImportError:
        return None
    prompt = (
        "You are reading a deliberate choice in a codebase. Using ONLY the evidence below, "
        "say in one sentence why it was made and the assumption that would have to stay true "
        "for it to remain correct. If the evidence does not say, reply with reason "
        '"unknown". Respond with JSON only: {"reason": str, "assumption": str}.\n\n'
        f"File: {d.path}:{d.line}\nLine: {d.snippet}\n"
        f"Surrounding code:\n{context}\n\nIntroducing commit message:\n{commit_msg}\n"
    )
    client = anthropic.Anthropic()
    msg = client.messages.create(
        model=os.environ.get("DT_MODEL", "claude-sonnet-5-5"),
        max_tokens=300,
        messages=[{"role": "user", "content": prompt}],
    )
    text = "".join(getattr(b, "text", "") for b in msg.content)
    try:
        return LLMReason.model_validate(json.loads(text[text.find("{") : text.rfind("}") + 1]))
    except (ValueError, ValidationError):
        return None


# spec 04, size caps
COMMENT_BYTES = 4_000
DECISION_BYTES = 16_000
REASON_CHARS = 1_000
CLOSED_ISSUES = 3  # issues followed per PR: each costs two calls
OUR_MARKER = "<!-- decision-tracker"

# "Bump x from 1 to 2", "Update x", "chore(deps): update x to v2 (#12)": names the package, not why
_GENERIC_BUMP = re.compile(
    r"(?:\w+(?:\([^)]*\))?!?:\s*)?(?:bump|update|upgrade)s?\s+\S+"
    r"(?:\s+(?:requirement|dependency|version|pin))?"
    r"(?:\s+from\s+\S+)?(?:\s+to\s+\S+)?(?:\s+in\s+\S+)?\s*(?:\(#\d+\))?",
    re.I,
)
_BOT = re.compile(r"\[bot\]$|^(?:dependabot|renovate)", re.I)
# GitHub's closing keywords. A reference with owner/repo counts only for this repo.
_CLOSES = re.compile(
    r"\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?)\b:?\s+(?:([\w.-]+/[\w.-]+))?#(\d+)\b", re.I
)
_PARAGRAPH = re.compile(r"\n\s*\n")
_HTML_COMMENT = re.compile(r"<!--.*?(?:-->|$)", re.S)


class Passage(NamedTuple):
    """One paragraph or one comment from a PR or issue thread."""

    source: str  # what `reason_source` becomes
    text: str
    matched: bool  # passes `_mentions_snippet`


def _generic_bump(blame: git.BlameInfo) -> bool:
    by_bot = _BOT.search(blame.author) or re.search(r"dependabot|renovate", blame.author_email)
    return bool(by_bot or _GENERIC_BUMP.fullmatch(blame.summary.strip()))


def _text(item: dict[str, Any], key: str) -> str:
    """The item's text, cut to the per-comment cap. Empty when a bot wrote the item (dependabot
    names the package, which would pass `_mentions_snippet` and explain nothing) or it is ours."""
    user, value = item.get("user"), item.get(key)
    login = user.get("login") if isinstance(user, dict) else None
    is_bot = isinstance(user, dict) and user.get("type") == "Bot"
    if is_bot or (isinstance(login, str) and _BOT.search(login)) or not isinstance(value, str):
        return ""
    if OUR_MARKER in value:
        return ""
    return _HTML_COMMENT.sub("", value[:COMMENT_BYTES])  # PR template hints aren't reasons


def _pick_pr(pulls: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Several PRs can list a commit: the merged one into the default branch, lowest number."""
    pulls = [p for p in pulls if isinstance(p.get("number"), int)]

    def into_default(p: dict[str, Any]) -> bool:
        base = p.get("base")
        base_repo = base.get("repo") if isinstance(base, dict) else None
        default = base_repo.get("default_branch") if isinstance(base_repo, dict) else None
        return bool(p.get("merged_at") and isinstance(base, dict) and base.get("ref") == default)

    merged = sorted((p for p in pulls if into_default(p)), key=lambda p: p["number"])
    return merged[0] if merged else pulls[0] if len(pulls) == 1 else None


def _title_and_body(item: dict[str, Any]) -> list[str]:
    """Body paragraphs, then the title: a title names the change, the body says why."""
    title = _text(item, "title").strip()
    paragraphs = _PARAGRAPH.split(_text(item, "body"))
    return [*paragraphs, "" if _GENERIC_BUMP.fullmatch(title) else title]


def _candidates(github: GitHub, d: Decision, commit: str) -> Iterator[tuple[str, str]]:
    """(source, text) in spec 04's order. Lazy: a GitHub call is made only when the passages
    before it didn't match, so an early match spends less of the run's budget."""
    pr = _pick_pr(github.pulls_for_commit(commit))
    if pr is None:
        return
    n: int = pr["number"]
    for text in _title_and_body(pr):
        yield f"PR #{n}", text
    on_file = [c for c in github.review_comments(n) if c.get("path") == d.path]
    on_file.sort(key=lambda c: d.snippet not in str(c.get("diff_hunk") or ""))  # on the line first
    for c in on_file[:THREAD_COMMENTS]:
        yield f"PR #{n} review", _text(c, "body")
    for c in github.issue_comments(n)[:THREAD_COMMENTS]:
        yield f"PR #{n}", _text(c, "body")
    closed: list[int] = []
    for m in _CLOSES.finditer(_text(pr, "body")):
        same_repo = not m[1] or m[1].lower() == github.repo.lower()
        if same_repo and int(m[2]) != n and int(m[2]) not in closed:
            closed.append(int(m[2]))
    for number in closed[:CLOSED_ISSUES]:
        issue = github.issue(number)
        if issue is None:
            continue
        source = f"issue #{number} via PR #{n}"
        for text in _title_and_body(issue):
            yield source, text
        for c in github.issue_comments(number)[:THREAD_COMMENTS]:
            yield source, _text(c, "body")


def thread_passages(github: GitHub, d: Decision, commit: str) -> Iterator[Passage]:
    """The PR and issue passages behind `commit`, within the size caps: 4 KB per comment, 20
    comments per thread, 16 KB per decision. A passage that matches is kept even over the cap."""
    total = 0
    for source, raw in _candidates(github, d, commit):
        text = raw.strip()
        matched = len(text.split()) >= 3 and _mentions_snippet(d.snippet, text)
        if not text or (total + len(text) > DECISION_BYTES and not matched):
            continue
        total += len(text)
        yield Passage(source, text, matched)


def _thread_reason(github: GitHub, d: Decision, commit: str) -> Passage | None:
    return next((p for p in thread_passages(github, d, commit) if p.matched), None)


def find_reason(
    repo: Path, d: Decision, file_text: str, rev: str = "HEAD", github: GitHub | None = None
) -> Decision:
    """`file_text` is the file at `rev`. The scan uses HEAD; the replay benchmark walks history.
    With `github`, the PR behind the commit and the issues it closes are read too (spec 04);
    without it the result is what it always was."""
    lines = file_text.splitlines()
    prev = lines[d.line - 2] if d.line >= 2 else None
    blame = git.blame_line(repo, d.path, d.line, rev)
    if blame:
        d.commit = blame.commit
        d.origin = blame.author  # from git, not from any agent's claim
    commit_msg = ""
    if blame:
        commit_msg = blame.summary + ("\n\n" + blame.body if blame.body else "")

    inline = _inline_reason(d.snippet, prev)
    from_commit = bool(
        blame
        and blame.summary.strip().lower() not in _UNINFORMATIVE
        and _mentions_snippet(d.snippet, commit_msg)
    )
    # the commit message is closer to the line, so it keeps priority unless it is a generic bump
    passage = None
    if github and blame and not inline and (not from_commit or _generic_bump(blame)):
        passage = _thread_reason(github, d, blame.commit)
    if inline:
        d.reason, d.reason_source = inline, "inline comment"
    elif passage:
        d.reason, d.reason_source = passage.text[:REASON_CHARS], passage.source
    elif blame and from_commit:
        d.reason, d.reason_source = commit_msg.strip(), f"commit {blame.commit[:7]}"

    context = "\n".join(lines[max(0, d.line - 4) : d.line + 3])
    llm = _llm_reason(d, commit_msg, context)
    if llm and llm.reason.lower() != "unknown":
        d.reason = f"{llm.reason} (assumes: {llm.assumption})"
        d.reason_source = f"llm over {d.reason_source or 'code only'}"
    return d
