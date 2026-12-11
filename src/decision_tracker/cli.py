"""`dt` command line: scan a repo, check a PR range, serve the API."""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

from packaging.requirements import InvalidRequirement, Requirement

from decision_tracker import assumption_checks as ac
from decision_tracker import git, github, pipeline
from decision_tracker.store import Store


def _repo_name(root: Path) -> str:
    """The repo id decisions are stored under: DT_REPO_ID (`owner/name`, set by the GitHub
    Action, read by the MCP server too), else `local/<folder>` for a checkout on your machine."""
    return os.environ.get("DT_REPO_ID") or f"local/{root.resolve().name}"


def cmd_scan(args: argparse.Namespace) -> int:
    root = Path(args.path)
    store = Store(args.db)
    repo = _repo_name(root)
    # --if-empty: the first scan only. A repo that was scanned and had nothing isn't rescanned
    # on every run either (that only appended a `scan` event each time)
    if args.if_empty and (
        store.list_decisions(repo) or any(e.type == "scan" for e in store.events(repo))
    ):
        print(f"{repo} was already scanned; not rescanning (--if-empty).")
        return 0
    # reasons from PR threads (spec 04) with DT_PR_REASONS=1 and a token. Never with
    # --if-empty: that is the Action's first-run scan, and a PR comment must not wait on GitHub
    client = None if args.if_empty else github.client_from_env(root, quiet=True)
    if args.at:
        with git.worktree_at(root, args.at) as tree:
            return _scan(store, repo, tree, args, f"{root} at {args.at}", client)
    return _scan(store, repo, root, args, str(root), client)


def _scan(
    store: Store,
    repo: str,
    root: Path,
    args: argparse.Namespace,
    label: str,
    client: github.GitHub | None = None,
) -> int:
    decisions = pipeline.scan(root, client)
    store.append_event(repo, "scan", {"path": label, "found": len(decisions)})
    store.upsert_decisions(repo, decisions)
    # LLM path (#40): propose an assumption from each recorded reason; only with
    # ANTHROPIC_API_KEY set, and every proposal is pending until a human approves it
    from decision_tracker.assumptions.compile import compile_all

    compiled = compile_all(store, root, decisions, repo)
    if args.json:
        print(json.dumps([d.model_dump(mode="json") for d in decisions], indent=2))
        return 0
    with_reason = sum(1 for d in decisions if d.reason)
    with_check = sum(1 for d in decisions if d.check)
    print(
        f"Found {len(decisions)} decisions in {label}, stored as {repo} "
        f"({with_reason} with a reason, {with_check} with a check)\n"
    )
    for d in decisions:
        sym = f" {d.symbol}()" if d.symbol else ""
        print(f"  [{d.kind.value:<16}] {d.path}:{d.line}{sym}  <{d.level.value}>")
        print(f"      {d.snippet}")
        why = (d.reason or "unknown").splitlines()[0]
        print(f"      why: {why}  ({d.reason_source or 'no source'})")
        print(f"      check: {d.check.description if d.check else 'none'}\n")
    for o in compiled:
        if o.assumption:
            print(f"  proposed for {o.decision_id}: {o.assumption.statement} ({o.note}, pending)")
    return 0


def _say_unknown(count: int, subject: str) -> None:
    """One footer line for the checks that gave no answer and have no flag: unknown never
    flags, but it must not read as "fine" either."""
    if count:
        print(
            f"\n_{pipeline.plural(count, 'check')} on the code {subject} touches could not be "
            "evaluated (no answer right now), so nothing is flagged for them._"
        )


def cmd_check(args: argparse.Namespace) -> int:
    root = Path(args.path)
    store = Store(args.db)
    known = store.list_decisions(_repo_name(root))
    # a PR check (--pr, the Action, which scans first) still runs with nothing stored, so the PR
    # can be told about decisions it introduces; the CLI and the hook treat it as "not scanned"
    if not known and args.pr is None:
        print(
            f"No decisions stored for {_repo_name(root)} yet. Run `dt scan` first.",
            file=sys.stderr,
        )
        return 2
    assumptions = [a for d in known for a in store.list_assumptions(d.id)]
    if args.staged or args.worktree:
        # a change that isn't a commit yet, checked as if it were committed on top of HEAD
        try:
            tree, changed = git.staged_tree(root) if args.staged else git.worktree_tree(root)
        except git.GitError as e:
            print(f"Can't read the pending change: {e}", file=sys.stderr)
            return 2
        report = pipeline.check_tree(root, known, tree, changed, assumptions)
        print(pipeline.render_comment(report, subject="this commit"))
        _say_unknown(len(report.unknown), "this commit")
    else:
        report = pipeline.check_pr(root, known, args.base, args.head, assumptions)
        answered = kept = 0
        silent = len(report.unknown)
        if args.pr is not None:
            saved = store.record_flags(_repo_name(root), args.pr, report, pr_title=args.pr_title)
            # a flag a human answered (still valid, dismissed) isn't shown again
            done = {
                (f.kind, f.decision.id)
                for f in saved
                if f.state == "dismissed" or (f.state == "resolved" and f.resolved_by)
            }
            before = len(report.broken) + len(report.stale)
            report.broken = [f for f in report.broken if ("undo", f.decision.id) not in done]
            report.stale = [f for f in report.stale if ("stale", f.decision.id) not in done]
            answered = before - len(report.broken) - len(report.stale)
            waiting = {
                f.assumption.id
                for f in saved
                if f.kind == "stale"
                and f.state == "open"
                and f.assumption is not None
                and f.assumption.id in report.unknown
            }
            kept = len(waiting)
            silent = len(set(report.unknown) - waiting)
        print(pipeline.render_comment(report))
        if answered:
            print(
                f"\n_{pipeline.plural(answered, 'flag')} on this PR already answered by a person._"
            )
        if kept:
            print(
                f"\n_{pipeline.plural(kept, 'STALE flag')} raised earlier on this PR could not be "
                "checked again (the check has no answer right now), so they stay open._"
            )
        _say_unknown(silent, "this PR")
    if args.counts:
        counts = {
            "undo": len(report.broken),
            "stale": len(report.stale),
            "new": len(report.new_decisions),
            "in_scope": len(report.in_scope),
        }
        Path(args.counts).write_text(json.dumps(counts))
    return 1 if (report.broken or report.stale) and args.fail_on_break else 0


EVALUATED = ("approved", "pending")  # the assumption statuses a check is ever evaluated for


def cmd_check_kinds(args: argparse.Namespace) -> int:
    """The check kinds this repo's assumptions use, one per line. The Action reads it to install
    Semgrep only for a repo that has `semgrep` checks (spec 05 §2). Only assumptions that can be
    evaluated count: `approved` (the funnel) and `pending` (promotion on main). A rejected one,
    or any status added later, never triggers an install."""
    store = Store(args.db)
    ids = {d.id for d in store.list_decisions(_repo_name(Path(args.path)))}
    kinds = {
        a.check_type
        for a in store.list_assumptions()
        if a.decision_id in ids and a.check_type and a.status in EVALUATED
    }
    for kind in sorted(kinds):
        print(kind)
    return 0


def cmd_command(args: argparse.Namespace) -> int:
    """A comment command (spec 02 section 2). Prints JSON {ok, message, silent} for the Action;
    `--login` and `--association` must come from the GitHub event, never the comment."""
    from decision_tracker import commands

    root = Path(args.path)
    reply = commands.run(
        Store(args.db),
        root,
        _repo_name(root),
        args.text,
        args.login,
        args.association,
        args.at,
        args.pr,
    )
    if reply is None:
        print(json.dumps({"ok": False, "message": "", "silent": True}))
        return 0
    print(json.dumps({"ok": reply.ok, "message": reply.message, "silent": reply.silent}))
    return 0


def cmd_main_sync(args: argparse.Namespace) -> int:
    """Push to main (spec 02 section 1). Writes JSON for the Action: the stale decisions to open
    issues for, and the decisions answered since (to close theirs)."""
    from decision_tracker import main_sync

    root = Path(args.path)
    repo = _repo_name(root)
    store = Store(args.db)
    merged: dict[int, str] = {}
    for spec in args.merged_pr:
        number, _, head = spec.partition(":")
        merged[int(number)] = head
    if args.print_from:
        # where the next sync starts: the Action looks up the PRs merged in from..to
        print(store.last_synced(repo) or args.start or "")
        return 0
    # decisions this push adds get their reason from the PR behind them (DT_PR_REASONS=1, token)
    client = github.client_from_env(root, quiet=True)
    result = main_sync.sync(store, root, repo, args.to, args.start, merged, args.sender, client)
    summary = result.summary()
    print(json.dumps(summary, indent=2))
    if args.out:
        answered = {}
        for e in store.events(repo):
            if e.type == "decision.resolved":
                answered[e.payload["id"]] = f"{e.payload['action']} by {e.actor_login}"
            elif e.type == "decision.moved":
                # its file was renamed: the issue for the new id takes over
                answered[e.payload["id"]] = f"moved to {e.payload['superseded_by']} (file renamed)"
        stale_now = {d.id for d in store.list_decisions(repo) if d.status == "stale"}
        Path(args.out).write_text(
            json.dumps(
                {
                    **summary,
                    # every stale decision, not just this sync's: the Action skips those that
                    # already have an open issue, so a failed issue step is retried
                    "issues": [
                        {
                            "decision_id": s.decision.id,
                            "title": main_sync.issue_title(s),
                            "body": main_sync.issue_body(s, repo),
                        }
                        for s in main_sync.stale_items(store, repo)
                    ],
                    # decisions with an issue that may be open but aren't stale any more
                    "answered": {k: v for k, v in answered.items() if k not in stale_now},
                }
            )
        )
    return 0


def cmd_reasons(args: argparse.Namespace) -> int:
    """`dt reasons --refresh`: look for reasons again, now with the PR and issue threads
    (spec 04). Without a GitHub client there is nothing new to read, so nothing changes.

    `--only-unknown` skips a decision an earlier run already looked up: the `reasons.looked_up`
    event is keyed by decision id, not by what the thread said. So a PR comment added later is
    only picked up by a full `--refresh` without `--only-unknown`."""
    from decision_tracker import reasons

    if not args.refresh:
        print("Nothing to do: pass --refresh.", file=sys.stderr)
        return 2
    root = Path(args.path)
    client = github.client_from_env(root)
    if client is None:
        print("No GitHub lookups (needs DT_PR_REASONS=1 and a token): reasons left as they are.")
        return 0
    r = reasons.refresh(Store(args.db), root, _repo_name(root), client, args.only_unknown)
    for decision_id, before, source in r.updated:
        print(f"  {decision_id}: {before or 'unknown'} -> {source}")
    left = f", {r.not_reached} not reached ({client.stopped})" if r.not_reached else ""
    print(f"Reasons: looked up {len(r.looked_up)} decisions, updated {len(r.updated)}{left}")
    return 0


def cmd_db_status(args: argparse.Namespace) -> int:
    """0: the database is at this code's migration head (or SQLite, whose tables the tool
    creates itself). 3: it is behind or ahead, so a check would fail on missing columns."""
    from alembic.config import Config
    from alembic.runtime.migration import MigrationContext
    from alembic.script import ScriptDirectory

    from decision_tracker import db

    store = Store(args.db)
    schema = db.schema_for(store.engine.dialect)
    if schema is None:
        print("sqlite: tables are created by the tool, no migrations to check")
        return 0
    cfg = Config()
    cfg.set_main_option("script_location", "decision_tracker:migrations")
    head = ScriptDirectory.from_config(cfg).get_current_head()
    with store.engine.connect() as conn:
        current = MigrationContext.configure(
            conn, opts={"version_table_schema": schema}
        ).get_current_revision()
    if current == head:
        print(f"{schema}: at migration {head}")
        return 0
    print(
        f"{schema} is at migration {current or 'none'}, this code needs {head}. "
        f"Run `DT_SCHEMA={schema} alembic upgrade head` (on deploy, #43).",
        file=sys.stderr,
    )
    return 3


# the kinds whose check is written `<type>:{json params}`; `decision` takes an id instead
JSON_KINDS = tuple(k.value for k in ac.CheckKind if k is not ac.CheckKind.DECISION)


class NotJSON(ValueError):
    """The `{...}` params of a check did not parse as JSON."""


def parse_check(spec: str) -> tuple[ac.CheckKind, dict[str, Any]]:
    """`dependency:botocore<1.31`, `decision:<id>` or `<type>:{json params}`, e.g.
    `symbol:{"file": "payments/client.py", "qualname": "refund"}` or
    `semgrep:{"language": "python", "globs": ["payments/**/*.py"], "expect": "absent",
    "pattern": "eval(...)"}` (spec 05). A dependency declared in a subfolder manifest names it
    after an `@`: `dependency:httpx<0.28@services/api/requirements.txt` (the `file` param;
    without it the check reads the root manifests). Raises ValueError and nothing else,
    whatever the text.

    For `decision:<id>` only the id is returned: `resolve_decision_check` fills in the rest
    from the store before the check is evaluated or saved."""
    try:
        return _parse_check(spec)
    except RecursionError:
        raise ValueError("the params are nested too deeply") from None


def _parse_check(spec: str) -> tuple[ac.CheckKind, dict[str, Any]]:
    kind_s, sep, rest = spec.partition(":")
    try:
        kind = ac.CheckKind(kind_s.strip())
    except ValueError:
        names = ", ".join(k.value for k in ac.CheckKind)
        raise ValueError(f"unknown check type {kind_s!r}; use one of {names}") from None
    rest = rest.strip()
    if not sep or not rest:
        raise ValueError("--check needs <type>:<params>")
    if kind is ac.CheckKind.DECISION:
        if not re.fullmatch(r"[0-9a-f]+", rest):
            # the snapshot of the other decision comes from its stored row, never typed text
            raise ValueError("decision checks take a decision id (hex): decision:<id>")
        return kind, {"decision_id": rest}
    if rest.startswith("{"):
        try:
            params = json.loads(rest)
        except json.JSONDecodeError as e:
            raise NotJSON(f"the params are not valid JSON ({e})") from e
        if not isinstance(params, dict):
            raise ValueError("check params must be a JSON object")
    elif kind is ac.CheckKind.DEPENDENCY:
        file: str | None = None
        try:
            # the whole text first, so `pkg @ https://...` keeps its own error below
            req = Requirement(rest)
        except InvalidRequirement as e:
            req_text, at, file = rest.partition("@")
            if "@" in file:
                raise ValueError(
                    "use one @: dependency:<requirement>@<manifest path>, e.g. "
                    "dependency:httpx<0.28@services/api/requirements.txt"
                ) from None
            if not at:
                raise ValueError(f"bad requirement {rest!r}: {e}") from e
            if not ac.is_manifest(file.strip()):
                # not `<requirement>@<manifest>` (e.g. a URL requirement): keep the parser's error
                raise ValueError(
                    f"bad requirement {rest!r}: {e} (after @ goes a repo-relative manifest path, "
                    "e.g. services/api/requirements.txt)"
                ) from e
            try:
                req = Requirement(req_text)
            except InvalidRequirement as e2:
                raise ValueError(f"bad requirement {rest!r}: {e2}") from e2
        if not str(req.specifier):
            raise ValueError(f"{rest!r} has no version specifier")
        params = {"package": req.name, "specifier": str(req.specifier)}
        if file is not None:
            params["file"] = file.strip()
    else:
        raise ValueError(f"{kind} checks take JSON params: {kind}:{{...}}")
    ac.validate(kind, params)
    if kind is ac.CheckKind.SEMGREP:
        from decision_tracker import semgrep_check

        # stored as the model writes it: only the allowed keys, with their hyphens
        params = semgrep_check.parse(params).model_dump(by_alias=True, exclude_none=True)
    return kind, params


def resolve_decision_check(
    store: Store, repo_id: str, b_id: str, *, a_id: str | None = None
) -> dict[str, Any]:
    """Params of a `decision` check that says "decision `b_id` is still in place" (spec 03):
    the id plus a snapshot of its anchor check, read from its stored row. `repo_id` is the repo
    the edge is pinned in (its full name, as decisions are stored) and `a_id` the decision the
    edge is pinned on. ValueError if the edge can't be pinned."""
    if not repo_id:
        # an empty name would list every repo's decisions
        raise ValueError("no repo to look the decision up in")
    if b_id == a_id:
        raise ValueError("a decision can't depend on itself")
    if a_id is not None:
        # only an approved edge blocks: pending proposals are promoted only from branches that
        # merge, so one on an abandoned branch must not lock the human path out for good
        for a in store.list_assumptions(a_id):
            same = a.check_type == "decision" and (a.check_params or {}).get("decision_id") == b_id
            if same and a.status == "approved":
                raise ValueError(
                    f"decision {a_id} already relies on {b_id} (approved assumption {a.id}); "
                    f"once {a_id} is stale, `/still-valid {a_id}` sets it aside if it went "
                    "false, or pin the edge to another decision"
                )
    b = next((d for d in store.list_decisions(repo_id) if d.id == b_id), None)
    if b is None:
        raise ValueError(f"no decision {b_id} stored for {repo_id}")
    if b.status in ("superseded", "retired"):
        raise ValueError(f"decision {b_id} is {b.status}")
    if b.check is None:
        raise ValueError(f"decision {b_id} has no check, so nothing could tell when it changes")
    params = {"decision_id": b.id, "anchor": b.check.model_dump(mode="json")}
    ac.validate(ac.CheckKind.DECISION, params)
    return params


def pinned_check(
    store: Store, repo_id: str, a_id: str, spec: str
) -> tuple[ac.CheckKind, dict[str, Any]]:
    """The check an entry point (`dt assume`, `/assume`, MCP `propose_assumption`) saves for
    `spec` on decision `a_id`: `parse_check`, then the resolver for a `decision:<id>` edge, so
    all three store the same params. ValueError with a one-line reason if it can't be pinned."""
    kind, params = parse_check(spec)
    if kind is ac.CheckKind.DECISION:
        params = resolve_decision_check(store, repo_id, params["decision_id"], a_id=a_id)
    return kind, params


def cmd_assume(args: argparse.Namespace) -> int:
    """Human path (spec 01): saved as approved, must be true at the commit it's pinned at."""
    root = Path(args.repo)
    store = Store(args.db)
    repo_id = _repo_name(root)
    if args.decision not in {d.id for d in store.list_decisions(repo_id)}:
        print(f"No decision {args.decision} stored for {root}. Run `dt scan`.", file=sys.stderr)
        return 2
    # approval comes from the person running this (their git identity), not from typed text
    login = git.config_value(root, "user.name")
    if not login:
        print("Set `git config user.name` so the approval has an author.", file=sys.stderr)
        return 2
    commit = git.resolve(root, "HEAD")
    kind = params = result = None
    if args.check:
        try:
            kind, params = pinned_check(store, repo_id, args.decision, args.check)
        except ValueError as e:
            print(f"Bad --check: {e}", file=sys.stderr)
            return 2
        result = ac.evaluate(kind, params, git.GitTree(root, commit))
        if result.warning:
            print(f"warning: {result.warning}", file=sys.stderr)
        if result.value is not ac.Truth.TRUE:
            msg = f"Check is {result.value.value} at {commit[:7]}: {result.detail}"
            if not args.force:
                print(f"{msg}", file=sys.stderr)
                print(
                    "Not pinned: an assumption must be true where it's pinned "
                    "(use --force to override).",
                    file=sys.stderr,
                )
                return 1
            print(f"warning: {msg}. Pinned anyway (--force).", file=sys.stderr)
    a = store.add_assumption(
        args.decision,
        args.statement,
        check_type=kind.value if kind else None,
        check_params=params,
        reads=ac.reads(kind, params) if kind and params is not None else None,
        provenance="human",
        status="approved",
        actor_login=login,
        commit=commit if result else None,
        value=result.value.value if result else None,
        detail=result.detail if result else None,
        forced=bool(args.force and result and result.value is not ac.Truth.TRUE),
    )
    assert a is not None  # the decision exists, checked above
    print(f"Pinned assumption #{a.id} on {args.decision}: {a.statement}")
    if result:
        print(f"    {kind}: {result.value.value} at {commit[:7]} ({result.detail})")
    return 0


def cmd_assumptions(args: argparse.Namespace) -> int:
    root = Path(args.repo)
    store = Store(args.db)
    decisions = {d.id: d for d in store.list_decisions(_repo_name(root))}
    ids = [args.decision] if args.decision else list(decisions)
    shown = [a for i in ids for a in store.list_assumptions(i)]
    if args.json:
        print(json.dumps([a.model_dump(mode="json") for a in shown], indent=2))
        return 0
    if not shown:
        print("No assumptions pinned yet.")
    for a in shown:
        d = decisions.get(a.decision_id)
        where = f"{d.path}:{d.line} `{d.snippet}`" if d else a.decision_id
        print(f"  #{a.id} [{a.status}, {a.provenance}] {a.statement}")
        print(f"      decision: {a.decision_id} {where}")
        if a.check_type:
            print(f"      check: {a.check_type} {json.dumps(a.check_params)}")
            commit = (a.commit or "")[:7]
            print(f"      at {commit}: {a.value} ({a.detail})")
        else:
            print("      check: none (prose only)")
    return 0


def cmd_serve(args: argparse.Namespace) -> int:
    import uvicorn

    from decision_tracker import api

    api.set_store(Store(args.db))
    uvicorn.run(api.app, host=args.host, port=args.port)
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="dt", description="decisions that know when they're stale")
    p.add_argument("--db", default=None, help="SQLAlchemy URL (default: $DATABASE_URL or sqlite)")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("scan", help="install scan: detect decisions, find reasons, build checks")
    s.add_argument("path")
    s.add_argument("--json", action="store_true")
    s.add_argument("--if-empty", action="store_true", help="skip if this repo was already scanned")
    s.add_argument("--at", default=None, help="scan this commit (a temporary worktree) instead")
    s.set_defaults(func=cmd_scan)

    c = sub.add_parser("check", help="check a PR range against stored decisions")
    c.add_argument("path")
    c.add_argument("--base", default="main")
    c.add_argument("--head", default="HEAD")
    pending = c.add_mutually_exclusive_group()
    pending.add_argument(
        "--staged", action="store_true", help="check what `git commit` would record, against HEAD"
    )
    pending.add_argument(
        "--worktree",
        action="store_true",
        help="check what `git add -A && git commit` would record, against HEAD",
    )
    c.add_argument("--fail-on-break", action="store_true")
    c.add_argument("--pr", type=int, default=None, help="PR number: save its flags (the Action)")
    c.add_argument("--pr-title", default=None)
    c.add_argument("--counts", default=None, help="write {undo, stale, new, in_scope} JSON here")
    c.set_defaults(func=cmd_check)

    a = sub.add_parser("assume", help="pin an assumption on a decision (human path, approved)")
    a.add_argument("decision", help="decision id")
    a.add_argument("statement", help='e.g. "botocore is below 1.31"')
    a.add_argument(
        "--check",
        help="dependency:botocore<1.31 (root manifests), "
        "dependency:httpx<0.28@services/api/requirements.txt (that manifest), "
        "decision:<id of a decision this one relies on>, "
        "or <type>:{json params} with type one of "
        + ", ".join(JSON_KINDS)
        + '; e.g. \'semgrep:{"language": "python", "globs": ["src/**/*.py"], '
        '"expect": "absent", "pattern": "eval(...)"}\'',
    )
    a.add_argument("--repo", default=".", help="checkout to evaluate at HEAD (default: .)")
    a.add_argument("--force", action="store_true", help="pin even if the check isn't true")
    a.set_defaults(func=cmd_assume)

    ls = sub.add_parser("assumptions", help="list pinned assumptions")
    ls.add_argument("--repo", default=".")
    ls.add_argument("--decision", default=None)
    ls.add_argument("--json", action="store_true")
    ls.set_defaults(func=cmd_assumptions)

    co = sub.add_parser("command", help="run a PR/issue comment command (#36)")
    co.add_argument("path", help="checkout to read checks from (the default branch)")
    co.add_argument("--login", required=True, help="github.event.comment.user.login")
    co.add_argument("--association", required=True, help="github.event.comment.author_association")
    co.add_argument("--text", required=True, help="the comment body (first line is the command)")
    co.add_argument("--at", default=None, help="commit /assume is checked at (PR merge commit)")
    co.add_argument("--pr", type=int, default=None, help="the PR the comment is on (the event)")
    co.set_defaults(func=cmd_command)

    ms = sub.add_parser("main-sync", help="a push to main: record, promote, mark stale (#36)")
    ms.add_argument("path")
    ms.add_argument("--to", default="HEAD", help="the new main commit")
    ms.add_argument("--start", default=None, help="github.event.before, if never synced")
    ms.add_argument(
        "--merged-pr", action="append", default=[], help="N:head-branch of a PR this push merged"
    )
    ms.add_argument("--sender", default=None, help="the login that pushed (from the event)")
    ms.add_argument("--out", default=None, help="write JSON for the Action here")
    ms.add_argument(
        "--print-from", action="store_true", help="print the commit the next sync starts from"
    )
    ms.set_defaults(func=cmd_main_sync)

    rs = sub.add_parser(
        "reasons",
        help="find reasons again for stored decisions (spec 04)",
        description="Find reasons again for stored decisions, now with the PR and issue threads "
        "(spec 04). Off unless DT_PR_REASONS=1 is set and a token is in the environment. "
        "--only-unknown remembers which decisions it looked up (the "
        "reasons.looked_up event, keyed by decision id) and does not ask about them again, so "
        "a PR comment added later is only picked up by a full --refresh without --only-unknown.",
    )
    rs.add_argument("path", nargs="?", default=".")
    rs.add_argument("--refresh", action="store_true", help="re-run the reason finder")
    rs.add_argument(
        "--only-unknown",
        action="store_true",
        help="only decisions whose reason is unknown or a bare version bump, and that an "
        "earlier run has not looked up yet",
    )
    rs.set_defaults(func=cmd_reasons)

    ck = sub.add_parser("check-kinds", help="print the check kinds this repo's assumptions use")
    ck.add_argument("path", nargs="?", default=".")
    ck.set_defaults(func=cmd_check_kinds)

    st = sub.add_parser("db-status", help="is the database at this code's migration head?")
    st.set_defaults(func=cmd_db_status)

    v = sub.add_parser("serve", help="run the API + alpha web view")
    v.add_argument("--host", default="127.0.0.1")
    v.add_argument("--port", type=int, default=8000)
    v.set_defaults(func=cmd_serve)

    args = p.parse_args(argv)
    if args.cmd == "check":
        if args.pr_title is not None and args.pr is None:
            p.error("--pr-title needs --pr")
        if args.pr is not None and (args.staged or args.worktree):
            p.error("--pr checks a commit range; it can't be used with --staged or --worktree")
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
