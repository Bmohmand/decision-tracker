"""Fill a database with the demo story so the dashboard (web/) has something to show.

Builds the scripted demo repo, scans it, pins "botocore is below 1.31" on the urllib3 pin, adds
one agent proposal, and records the flags of the two demo PRs: #1 undoes two decisions, #2
bumps botocore and makes the pin stale. Everything goes through the same store calls the CLI and
the Action use, so the dashboard reads real data, not fixtures.

    python scripts/seed_dashboard.py            # writes .dt-run/dashboard.db
    dt --db sqlite:///.dt-run/dashboard.db serve
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

from decision_tracker import assumption_checks as ac
from decision_tracker import git, pipeline
from decision_tracker.cli import parse_check
from decision_tracker.models import Approval
from decision_tracker.store import Store

ROOT = Path(__file__).resolve().parents[1]
PRS = [
    (1, "agent/dependency-cleanup", "Dependency cleanup"),
    (2, "deps/bump-botocore", "Upgrade botocore to 1.31.0"),
]


def seed(db_url: str, demo: Path, repo: str = "acme/payments", bash: str | None = None) -> Store:
    script = (ROOT / "scripts" / "make_demo_repo.sh").as_posix()
    proc = subprocess.run(
        [bash or git.bash(), script, demo.as_posix()], capture_output=True, text=True
    )
    if proc.returncode != 0:
        raise RuntimeError(f"make_demo_repo.sh failed:\n{proc.stderr}")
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

    for number, branch, title in PRS:
        report = pipeline.check_pr(
            demo, store.list_decisions(repo), "main", branch, store.list_assumptions()
        )
        store.record_flags(repo, number, report, pr_title=title)
    return store


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=(__doc__ or "Seed the dashboard").splitlines()[0])
    p.add_argument("--db", default=".dt-run/dashboard.db", help="SQLite file to (re)create")
    p.add_argument("--demo", default=".dt-run/dashboard-repo", help="where to build the demo repo")
    p.add_argument("--repo", default="acme/payments", help="owner/name to store it under")
    args = p.parse_args(argv)
    db = Path(args.db)
    db.parent.mkdir(parents=True, exist_ok=True)
    db.unlink(missing_ok=True)
    store = seed(f"sqlite:///{db.as_posix()}", Path(args.demo), args.repo)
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
