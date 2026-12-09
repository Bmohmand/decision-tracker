"""`dt` command line: scan a repo, check a PR range, serve the API."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

from packaging.requirements import InvalidRequirement, Requirement

from decision_tracker import assumption_checks as ac
from decision_tracker import git, pipeline
from decision_tracker.store import Store


def _repo_name(root: Path) -> str:
    """The repo id decisions are stored under: DT_REPO_ID (`owner/name`, set by the GitHub
    Action, read by the MCP server too), else `local/<folder>` for a checkout on your machine."""
    return os.environ.get("DT_REPO_ID") or f"local/{root.resolve().name}"


def cmd_scan(args: argparse.Namespace) -> int:
    root = Path(args.path)
    store = Store(args.db)
    repo = _repo_name(root)
    if args.if_empty and store.list_decisions(repo):
        print(f"{repo} already has stored decisions; not rescanning (--if-empty).")
        return 0
    decisions = pipeline.scan(root)
    store.append_event(repo, "scan", {"path": str(root), "found": len(decisions)})
    store.upsert_decisions(repo, decisions)
    if args.json:
        print(json.dumps([d.model_dump(mode="json") for d in decisions], indent=2))
        return 0
    with_reason = sum(1 for d in decisions if d.reason)
    with_check = sum(1 for d in decisions if d.check)
    print(
        f"Found {len(decisions)} decisions in {root} "
        f"({with_reason} with a reason, {with_check} with a check)\n"
    )
    for d in decisions:
        sym = f" {d.symbol}()" if d.symbol else ""
        print(f"  [{d.kind.value:<16}] {d.path}:{d.line}{sym}  <{d.level.value}>")
        print(f"      {d.snippet}")
        why = (d.reason or "unknown").splitlines()[0]
        print(f"      why: {why}  ({d.reason_source or 'no source'})")
        print(f"      check: {d.check.description if d.check else 'none'}\n")
    return 0


def cmd_check(args: argparse.Namespace) -> int:
    root = Path(args.path)
    store = Store(args.db)
    known = store.list_decisions(_repo_name(root))
    # a PR check (--pr, the Action, which scans first) still runs with nothing stored, so the PR
    # can be told about decisions it introduces; the CLI and the hook treat it as "not scanned"
    if not known and args.pr is None:
        print("No decisions stored for this repo yet. Run `dt scan` first.", file=sys.stderr)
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
    else:
        report = pipeline.check_pr(root, known, args.base, args.head, assumptions)
        print(pipeline.render_comment(report))
        if args.pr is not None:
            store.record_flags(_repo_name(root), args.pr, report, pr_title=args.pr_title)
    if args.counts:
        counts = {
            "undo": len(report.broken),
            "stale": len(report.stale),
            "new": len(report.new_decisions),
            "in_scope": len(report.in_scope),
        }
        Path(args.counts).write_text(json.dumps(counts))
    return 1 if (report.broken or report.stale) and args.fail_on_break else 0


def parse_check(spec: str) -> tuple[ac.CheckKind, dict[str, Any]]:
    """`dependency:botocore<1.31` or `<type>:{json params}`, e.g.
    `symbol:{"file": "payments/client.py", "qualname": "refund"}`."""
    kind_s, sep, rest = spec.partition(":")
    try:
        kind = ac.CheckKind(kind_s.strip())
    except ValueError:
        names = ", ".join(k.value for k in ac.CheckKind)
        raise ValueError(f"unknown check type {kind_s!r}; use one of {names}") from None
    rest = rest.strip()
    if not sep or not rest:
        raise ValueError("--check needs <type>:<params>")
    if rest.startswith("{"):
        params = json.loads(rest)
        if not isinstance(params, dict):
            raise ValueError("check params must be a JSON object")
    elif kind is ac.CheckKind.DEPENDENCY:
        try:
            req = Requirement(rest)
        except InvalidRequirement as e:
            raise ValueError(f"bad requirement {rest!r}: {e}") from e
        if not str(req.specifier):
            raise ValueError(f"{rest!r} has no version specifier")
        params = {"package": req.name, "specifier": str(req.specifier)}
    else:
        raise ValueError(f"{kind} checks take JSON params: {kind}:{{...}}")
    ac.validate(kind, params)
    return kind, params


def cmd_assume(args: argparse.Namespace) -> int:
    """Human path (spec 01): saved as approved, must be true at the commit it's pinned at."""
    root = Path(args.repo)
    store = Store(args.db)
    if args.decision not in {d.id for d in store.list_decisions(_repo_name(root))}:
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
            kind, params = parse_check(args.check)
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
    s.add_argument(
        "--if-empty", action="store_true", help="skip if this repo already has stored decisions"
    )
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
    a.add_argument("--check", help="e.g. dependency:botocore<1.31, or <type>:{json params}")
    a.add_argument("--repo", default=".", help="checkout to evaluate at HEAD (default: .)")
    a.add_argument("--force", action="store_true", help="pin even if the check isn't true")
    a.set_defaults(func=cmd_assume)

    ls = sub.add_parser("assumptions", help="list pinned assumptions")
    ls.add_argument("--repo", default=".")
    ls.add_argument("--decision", default=None)
    ls.add_argument("--json", action="store_true")
    ls.set_defaults(func=cmd_assumptions)

    v = sub.add_parser("serve", help="run the API + alpha web view")
    v.add_argument("--host", default="127.0.0.1")
    v.add_argument("--port", type=int, default=8000)
    v.set_defaults(func=cmd_serve)

    args = p.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
