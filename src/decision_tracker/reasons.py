"""Reason finder: why does this decision exist?

Order of sources, cheapest first:
1. the inline comment on the line (or the comment line just above it)
2. the commit that introduced the line (git blame -> message subject + body)
3. optional LLM pass (ANTHROPIC_API_KEY set) that reads 1+2 and writes a one-sentence
   reason + the assumption behind it, returned as JSON and schema-validated.

Linked PR threads (GitHub API) are on the backlog.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

from pydantic import BaseModel, ValidationError

from decision_tracker import git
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


def find_reason(repo: Path, d: Decision, file_text: str, rev: str = "HEAD") -> Decision:
    """`file_text` is the file at `rev`. The scan uses HEAD; the replay benchmark walks history."""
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
    if inline:
        d.reason, d.reason_source = inline, "inline comment"
    elif (
        blame
        and blame.summary.strip().lower() not in _UNINFORMATIVE
        and _mentions_snippet(d.snippet, commit_msg)
    ):
        d.reason, d.reason_source = commit_msg.strip(), f"commit {blame.commit[:7]}"

    context = "\n".join(lines[max(0, d.line - 4) : d.line + 3])
    llm = _llm_reason(d, commit_msg, context)
    if llm and llm.reason.lower() != "unknown":
        d.reason = f"{llm.reason} (assumes: {llm.assumption})"
        d.reason_source = f"llm over {d.reason_source or 'code only'}"
    return d
