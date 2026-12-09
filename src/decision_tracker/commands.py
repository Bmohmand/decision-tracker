"""PR and issue comment commands (spec 02, section 2; #36): `/approve`, `/approve-assumption`,
`/still-valid`, `/retire`, `/supersede`, `/assume`.

The login and the author association come from the GitHub event, never from the comment text
(hard rule 2), and only owners, members and collaborators may run a command: anyone can comment
on a public repo. Everything here is plain code: no LLM, no shell. Checks for `/assume` are
evaluated on a git tree that is read as data (`git show`), so a PR's code is never run.
"""

from __future__ import annotations

import re
import shlex
from dataclasses import dataclass
from pathlib import Path

from decision_tracker import assumption_checks as ac
from decision_tracker import git
from decision_tracker.models import Approval
from decision_tracker.pipeline import code_span, safe_text
from decision_tracker.store import Store

ALLOWED = {"OWNER", "MEMBER", "COLLABORATOR"}
# the kinds a comment can pin with `<type>:{json params}`; `decision:<id>` is `dt assume` only
_KINDS = ", ".join(k.value for k in ac.CheckKind if k is not ac.CheckKind.DECISION)
# the line is split with shlex: without single quotes around it, a JSON check loses its double
# quotes and is cut at its spaces (spec 05 section 3)
_QUOTED_CHECK = re.compile(r"\s--check\s+'")
QUOTING = (
    "Couldn't read the check, so nothing was saved: JSON params must be in single quotes, on "
    'one line, e.g. `/assume <id> "<statement>" --check \'semgrep:{"language": "python", '
    '"globs": ["src/**/*.py"], "expect": "absent", "pattern": "eval(...)"}\'`. Without the '
    "single quotes the double quotes inside the JSON are lost."
)
_DECISION_ID = re.compile(r"^[0-9a-f]{12}$")


def _line(text: object, limit: int = 300) -> str:
    """Text a commenter (or a repo) controls, for a reply: one line, no live @mention, no HTML."""
    return safe_text(" ".join(str(text).split())[:limit])


@dataclass
class Reply:
    ok: bool
    message: str  # one line for the reply comment ("" when nothing should be said)
    silent: bool = False  # not allowed: no reaction, no reply


def _decision(store: Store, repo_id: str, raw: str):
    if not _DECISION_ID.match(raw):
        shown = code_span(" ".join(raw[:40].split()) or " ")
        return None, Reply(False, f"{shown} isn't a decision id (12 hex characters).")
    d = next((x for x in store.list_decisions(repo_id) if x.id == raw), None)
    if d is None:
        return None, Reply(False, f"No decision `{raw}` in this repo.")
    return d, None


def run(
    store: Store,
    repo: Path,
    repo_id: str,
    text: str,
    login: str,
    association: str,
    at: str | None = None,
    pr: int | None = None,
) -> Reply | None:
    """Run the command on the first line of `text`. None if it isn't a command. `at` is the
    commit `/assume` is checked at (a PR's merge commit), default HEAD of `repo`; `pr` is the
    PR the comment is on, if any (from the event)."""
    first = (text.strip().splitlines() or [""])[0].strip()
    if not first.startswith("/"):
        return None
    if association.upper() not in ALLOWED:
        return Reply(False, "", silent=True)
    try:
        words = shlex.split(first)
    except ValueError:
        return Reply(False, "Couldn't read that command (unbalanced quotes?).")
    cmd, args = words[0].lower(), words[1:]

    if cmd == "/approve" and len(args) == 1:
        d, err = _decision(store, repo_id, args[0])
        if err:
            return err
        assert d is not None
        if d.status != "pending":
            hint = (
                f" Answer it with `/still-valid {d.id}`, `/retire {d.id}` or `/supersede`."
                if d.status == "stale"
                else ""
            )
            return Reply(False, f"`{d.snippet}` is {d.status}, not pending.{hint}")
        store.set_approval(d.id, login, Approval.APPROVED)
        return Reply(True, f"Approved `{d.snippet}` ({d.path}:{d.line}).")

    if cmd == "/approve-assumption" and len(args) == 1:
        if not args[0].isdigit():
            return Reply(False, "Usage: `/approve-assumption <number>`.")
        ids = {d.id for d in store.list_decisions(repo_id)}
        a = next((x for x in store.list_assumptions() if x.id == int(args[0])), None)
        if a is None or a.decision_id not in ids:
            return Reply(False, f"No assumption {args[0]} in this repo.")
        try:
            store.review_assumption(a.id, login, approve=True)
        except ValueError as e:
            return Reply(False, str(e))
        return Reply(True, f"Approved assumption {a.id}; it counts once it's true on main.")

    if (cmd in ("/still-valid", "/retire") and len(args) == 1) or (
        cmd == "/supersede" and len(args) == 2
    ):
        d, err = _decision(store, repo_id, args[0])
        if err:
            return err
        assert d is not None
        stale_flags = [
            f
            for f in store.list_flags(repo_id, "open")
            if f.decision.id == d.id and f.kind == "stale"
        ]
        if cmd == "/still-valid":
            if d.status == "stale":
                store.answer_still_valid(d.id, login)
                return Reply(True, f"Recorded: `{d.snippet}` is still valid.")
            # only flagged by an open PR: answer that PR's flag, main stays as it is
            if pr is not None and store.answer_pr_stale(d.id, pr, login):
                return Reply(True, f"Recorded: `{d.snippet}` is still valid despite this PR.")
            return Reply(False, f"`{d.snippet}` isn't stale and has no STALE flag here to answer.")
        # spec 01: retire and supersede only answer a decision that is stale on main
        if d.status != "stale":
            hint = (
                " The STALE here is only a flag from an open PR: answer after it merges, or "
                f"`/still-valid {d.id}`."
                if stale_flags
                else ""
            )
            return Reply(False, f"`{d.snippet}` isn't stale on main.{hint}")
        if cmd == "/retire":
            store.resolve(d.id, "retire", login)
            return Reply(True, f"Retired `{d.snippet}`. Remove the line in a PR.")
        by, err = _decision(store, repo_id, args[1])
        if err:
            return err
        assert by is not None
        try:
            store.resolve(d.id, "supersede", login, superseded_by=by.id)
        except ValueError as e:
            return Reply(False, str(e))
        return Reply(True, f"`{d.snippet}` is superseded by `{by.snippet}`.")

    if cmd == "/assume" and len(args) > 4 and args[2] == "--check" and "{" in "".join(args[3:]):
        # the check was cut into several words; if the first one is not a whole check, the
        # JSON was split at its spaces
        from decision_tracker.cli import parse_check

        try:
            parse_check(args[3])
        except ValueError:
            return Reply(False, QUOTING)

    if cmd == "/assume" and len(args) in (2, 4) and (len(args) == 2 or args[2] == "--check"):
        d, err = _decision(store, repo_id, args[0])
        if err:
            return err
        assert d is not None
        statement = args[1][:200]
        kind = params = result = None
        commit = git.resolve(repo, at or "HEAD")
        if len(args) == 4:
            from decision_tracker.cli import NotJSON, parse_check

            try:
                kind, params = parse_check(args[3])
            except NotJSON as e:
                # JSON that survived shlex, however it was quoted, never gets here
                if not _QUOTED_CHECK.search(first):
                    return Reply(False, QUOTING)
                return Reply(False, f"Bad check: {_line(e)}")
            except ValueError as e:
                return Reply(False, f"Bad check: {_line(e)}")
            if kind is ac.CheckKind.DECISION:  # the store resolver comes to comments in 03-4
                return Reply(
                    False,
                    "`decision:` checks can't be pinned from a comment yet "
                    "(#82). Use `dt assume` for now.",
                )
            result = ac.evaluate(kind, params, git.GitTree(repo, commit))
            if result.value is not ac.Truth.TRUE:
                return Reply(
                    False,
                    f"Not pinned: the check is {result.value.value} at {commit[:7]} "
                    f"({_line(result.detail)}). An assumption must be true where it's pinned.",
                )
        a = store.add_assumption(
            d.id,
            statement,
            check_type=kind.value if kind else None,
            check_params=params,
            reads=ac.reads(kind, params) if kind and params is not None else None,
            provenance="human",
            status="approved",
            actor_login=login,
            commit=commit if result else None,
            value=result.value.value if result else None,
            detail=result.detail if result else None,
        )
        assert a is not None
        return Reply(True, f"Pinned assumption {a.id} on `{d.snippet}`: {_line(statement)}")

    return Reply(
        False,
        "Commands: `/approve <id>`, `/approve-assumption <n>`, `/still-valid <id>`, "
        '`/retire <id>`, `/supersede <id> <by id>`, `/assume <id> "<statement>" '
        "[--check <check>]`. A check is `dependency:<requirement>` or `<type>:{json params}` "
        f"(types: {_KINDS}; JSON params in single quotes, `--check '<type>:{{...}}'`). "
        "`decision:<id>` checks are pinned with `dt assume` for now (#82).",
    )
