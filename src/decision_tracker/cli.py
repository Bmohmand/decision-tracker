"""`dt` command line: scan a repo, check a PR range, serve the API."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from decision_tracker import pipeline
from decision_tracker.store import Store


def _repo_name(root: Path) -> str:
    return f"local/{root.resolve().name}"


def cmd_scan(args: argparse.Namespace) -> int:
    root = Path(args.path)
    decisions = pipeline.scan(root)
    store = Store(args.db)
    repo = _repo_name(root)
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
    if not known:
        print("No decisions stored for this repo yet. Run `dt scan` first.", file=sys.stderr)
        return 2
    report = pipeline.check_pr(root, known, args.base, args.head)
    print(pipeline.render_comment(report))
    return 1 if report.broken and args.fail_on_break else 0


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
    s.set_defaults(func=cmd_scan)

    c = sub.add_parser("check", help="check a PR range against stored decisions")
    c.add_argument("path")
    c.add_argument("--base", default="main")
    c.add_argument("--head", default="HEAD")
    c.add_argument("--fail-on-break", action="store_true")
    c.set_defaults(func=cmd_check)

    v = sub.add_parser("serve", help="run the API + alpha web view")
    v.add_argument("--host", default="127.0.0.1")
    v.add_argument("--port", type=int, default=8000)
    v.set_defaults(func=cmd_serve)

    args = p.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
