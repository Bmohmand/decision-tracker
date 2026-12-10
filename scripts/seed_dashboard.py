"""Fill a database with the demo story so the dashboard (web/) has something to show.

Builds the scripted demo repo, scans it, pins "botocore is below 1.31" on the urllib3 pin, adds
one agent proposal, and records the flags of the two demo PRs: #1 undoes two decisions, #2
bumps botocore and makes the pin stale. Everything goes through the same store calls the CLI and
the Action use, so the dashboard reads real data, not fixtures.

Its copy of the demo repo also gets one commit of its own (`make demo` never sees it): a
`starlette<0.39` pin in `services/api/requirements.txt`, which is module level and relies on the
root `fastapi==0.115.0` pin (spec 03: one module-level decision, one decision-to-decision edge).
An agent has also proposed that the refund HACK relies on the payment timeout: a pending edge.

    python scripts/seed_dashboard.py            # writes .dt-run/dashboard.db
    dt --db sqlite:///.dt-run/dashboard.db serve

    python scripts/seed_dashboard.py --merge-pr 2   # afterwards: merge PR #2 and sync main,
                                                    # so the urllib3 pin is stale on main
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

from decision_tracker import assumption_checks as ac
from decision_tracker import git, main_sync, pipeline
from decision_tracker.cli import parse_check, pinned_check
from decision_tracker.models import Approval
from decision_tracker.store import Store

ROOT = Path(__file__).resolve().parents[1]
PRS = [
    (1, "agent/dependency-cleanup", "Dependency cleanup"),
    (2, "deps/bump-botocore", "Upgrade botocore to 1.31.0"),
]

API_PIN = "starlette<0.39"
API_PIN_FILE = "services/api/requirements.txt"


def add_api_service(demo: Path) -> None:
    """One more commit on the copy's main: the API service's own manifest, with a pin that only
    makes sense while the root fastapi pin stays where it is."""
    manifest = demo / API_PIN_FILE
    manifest.parent.mkdir(parents=True)
    manifest.write_text(f"{API_PIN}\n", encoding="utf-8", newline="\n")
    who = ["-c", "user.name=Alice Chen", "-c", "user.email=alice@example.com"]
    message = f"Pin {API_PIN} for the API service: fastapi 0.115.0 does not support 0.39 yet"
    for args in (["add", API_PIN_FILE], [*who, "commit", "-q", "-m", message]):
        proc = subprocess.run(["git", "-C", str(demo), *args], capture_output=True, text=True)
        if proc.returncode != 0:
            raise RuntimeError(f"git {' '.join(args)} failed:\n{proc.stderr}")


# an agent's semgrep proposal (spec 05): "no payments GET without a timeout", as `patterns` with a
# `pattern-not`. With --e2e a second one carries markup in a pattern, which the dashboard must
# show as text
TIMEOUT_CHECK = (
    'semgrep:{"language": "python", "globs": ["payments/**/*.py"], "expect": "absent", '
    '"patterns": [{"pattern": "requests.get(...)"}, '
    '{"pattern-not": "requests.get(..., timeout=$T, ...)"}]}'
)
MARKUP_CHECK = (
    'semgrep:{"language": "python", "globs": ["payments/**/*.py"], "expect": "absent", '
    '"patterns": [{"pattern": "render(\\"<img src=x>\\")"}, '
    '{"pattern-not-inside": "def test_$F(...): ..."}]}'
)


def seed(
    db_url: str,
    demo: Path,
    repo: str = "acme/payments",
    bash: str | None = None,
    e2e: bool = False,
) -> Store:
    script = (ROOT / "scripts" / "make_demo_repo.sh").as_posix()
    proc = subprocess.run(
        [bash or git.bash(), script, demo.as_posix()], capture_output=True, text=True
    )
    if proc.returncode != 0:
        raise RuntimeError(f"make_demo_repo.sh failed:\n{proc.stderr}")
    add_api_service(demo)
    store = Store(db_url)
    decisions = pipeline.scan(demo)
    store.append_event(repo, "scan", {"path": str(demo), "found": len(decisions)})
    store.upsert_decisions(repo, decisions)

    [pin] = [d for d in store.list_decisions(repo) if d.snippet == "urllib3<2"]
    # the person running this is the one approving and pinning (hard rule 2). Read it from
    # this checkout: the demo repo sets its own user.name for the scripted commits.
    login = git.config_value(ROOT, "user.name") or "seed"
    store.set_approval(pin.id, login, Approval.APPROVED)

    head = git.resolve(demo, "main")
    kind, params = parse_check("dependency:botocore<1.31")
    result = ac.evaluate(kind, params, git.GitTree(demo, head))
    if result.value is not ac.Truth.TRUE:  # must be true where it is pinned
        raise RuntimeError(f"botocore<1.31 is not true on the demo main: {result.detail}")
    store.add_assumption(
        pin.id,
        "botocore is below 1.31",
        check_type=kind.value,
        check_params=params,
        reads=ac.reads(kind, params),
        provenance="human",
        status="approved",
        actor_login=login,
        commit=head,
        value=result.value.value,
        detail=result.detail,
    )
    store.add_assumption(
        pin.id,
        "S3 uploads still go through botocore",
        check_type=None,
        check_params=None,
        reads=None,
        provenance="agent",
        status="pending",
        actor_login=None,
        commit=None,
        value=None,
        detail=None,
    )

    [api_pin] = [d for d in store.list_decisions(repo) if d.snippet == API_PIN]
    [fastapi] = [d for d in store.list_decisions(repo) if d.snippet.startswith("fastapi==")]
    kind, params = pinned_check(store, repo, api_pin.id, f"decision:{fastapi.id}")
    result = ac.evaluate(kind, params, git.GitTree(demo, head))
    if result.value is not ac.Truth.TRUE:
        raise RuntimeError(f"the fastapi pin is not in place on the demo main: {result.detail}")
    store.add_assumption(
        api_pin.id,
        "the root requirements still pin fastapi 0.115.0",
        check_type=kind.value,
        check_params=params,
        reads=ac.reads(kind, params),
        provenance="human",
        status="approved",
        actor_login=login,
        commit=head,
        value=result.value.value,
        detail=result.detail,
    )

    [hack] = [d for d in store.list_decisions(repo) if d.snippet.startswith("# HACK:")]
    [timeout] = [d for d in store.list_decisions(repo) if d.snippet.startswith("RETRY_TIMEOUT_S")]
    kind, params = pinned_check(store, repo, hack.id, f"decision:{timeout.id}")
    result = ac.evaluate(kind, params, git.GitTree(demo, head))
    if result.value is not ac.Truth.TRUE:  # an agent's proposal must be true where it is made
        raise RuntimeError(f"the timeout is not in place on the demo main: {result.detail}")
    store.add_assumption(
        hack.id,
        "refunds are still sent with the 37s payment timeout",
        check_type=kind.value,
        check_params=params,
        reads=ac.reads(kind, params),
        provenance="agent",
        status="pending",
        actor_login=None,
        commit=head,
        value=result.value.value,
        detail=result.detail,
    )

    for number, branch, title in PRS:
        report = pipeline.check_pr(
            demo, store.list_decisions(repo), "main", branch, store.list_assumptions()
        )
        store.record_flags(repo, number, report, pr_title=title)

    # after the PR checks, so the flags above stay the demo story; pending never flags anyway
    [retry] = [d for d in store.list_decisions(repo) if d.snippet.startswith("RETRY_TIMEOUT_S")]
    proposals = [("payments GETs always pass a timeout", TIMEOUT_CHECK)]
    if e2e:
        proposals.append(("nothing renders <img src=x>", MARKUP_CHECK))
    for statement, check in proposals:
        kind, params = parse_check(check)
        store.add_assumption(
            retry.id,
            statement,
            check_type=kind.value,
            check_params=params,
            reads=ac.reads(kind, params),
            provenance="agent",
            status="pending",
            actor_login=None,
            commit=None,
            value=None,
            detail=None,
        )
    return store


def merge_pr(store: Store, demo: Path, number: int, repo: str = "acme/payments") -> dict:
    """What a merge does: PR `number`'s branch is merged into the demo's main, and the push
    sync runs on it (spec 02), as the Action would. Returns the sync summary."""
    [branch] = [b for n, b, _ in PRS if n == number]
    login = git.config_value(ROOT, "user.name") or "seed"
    if store.last_synced(repo) is None:
        main_sync.sync(store, demo, repo, "main")  # where main was before the merge
    who = ["-c", f"user.name={login}", "-c", "user.email=seed@example.com"]
    for args in (
        ["checkout", "-q", "main"],
        ["merge", "-q", "--no-ff", "-m", f"Merge PR #{number}", branch],
    ):
        proc = subprocess.run(["git", "-C", str(demo), *who, *args], capture_output=True, text=True)
        if proc.returncode != 0:
            raise RuntimeError(f"git {' '.join(args)} failed:\n{proc.stderr}")
    result = main_sync.sync(store, demo, repo, "main", merged={number: branch}, sender=login)
    return result.summary()


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=(__doc__ or "Seed the dashboard").splitlines()[0])
    p.add_argument("--db", default=".dt-run/dashboard.db", help="SQLite file to (re)create")
    p.add_argument("--demo", default=".dt-run/dashboard-repo", help="where to build the demo repo")
    p.add_argument("--repo", default="acme/payments", help="owner/name to store it under")
    p.add_argument(
        "--merge-pr",
        type=int,
        choices=[n for n, _, _ in PRS],
        help="don't reseed: merge this demo PR into main and run the push sync on the existing db",
    )
    p.add_argument(
        "--e2e", action="store_true", help="also seed the data only the Playwright tests need"
    )
    args = p.parse_args(argv)
    db = Path(args.db)
    if args.merge_pr is not None:
        summary = merge_pr(
            Store(f"sqlite:///{db.as_posix()}"), Path(args.demo), args.merge_pr, args.repo
        )
        print(f"merged PR #{args.merge_pr}: {len(summary['stale'])} stale on main", file=sys.stderr)
        return 0
    db.parent.mkdir(parents=True, exist_ok=True)
    db.unlink(missing_ok=True)
    store = seed(f"sqlite:///{db.as_posix()}", Path(args.demo), args.repo, e2e=args.e2e)
    flags = store.list_flags(args.repo)
    print(
        f"seeded {args.repo}: {len(store.list_decisions(args.repo))} decisions, "
        f"{len(flags)} flags -> {db}",
        file=sys.stderr,
    )
    print(f"next: dt --db sqlite:///{db.as_posix()} serve", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
