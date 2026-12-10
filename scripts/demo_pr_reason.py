"""`make demo`'s PR-thread reason (spec 04): the demo repo's botocore bump has a bare "Bump
botocore to 1.31.0" commit, so its reason comes from the PR that merged it. GitHub is the
recorded fake (no token, no network), with that PR as its one fixture.

    python scripts/demo_pr_reason.py <demo repo> [branch]
"""

import sys
from pathlib import Path

from decision_tracker import git, reasons
from decision_tracker.detectors import detect_text
from decision_tracker.github import FakeGitHub

PR_NUMBER = 2
PR_BODY = (
    "Receipt uploads need the S3 checksum options that botocore 1.31.0 added, so this bumps "
    "botocore==1.31.0. It also supports urllib3 2.x, so the urllib3<2 pin can go next."
)


def bump_reason(repo: Path, branch: str = "deps/bump-botocore") -> tuple[str, str]:
    """(reason, source) for the bumped botocore pin on `branch`."""
    text = git.show_file(repo, branch, "requirements.txt") or ""
    [d] = [d for d in detect_text("requirements.txt", text) if d.snippet == "botocore==1.31.0"]
    sha = git.resolve(repo, branch)
    pr = {
        "number": PR_NUMBER,
        "title": "Bump botocore to 1.31.0",
        "body": PR_BODY,
        "user": {"login": "NoahSabb", "type": "User"},
        "merged_at": "2026-11-01T00:00:00Z",
        "base": {"ref": "main", "repo": {"default_branch": "main"}},
    }
    fake = FakeGitHub(pulls={sha: [pr]})
    found = reasons.find_reason(repo, d, text, rev=branch, github=fake)
    return found.reason or "", found.reason_source or "unknown"


if __name__ == "__main__":
    repo = Path(sys.argv[1])
    reason, source = bump_reason(repo, *sys.argv[2:3])
    print("\nWith the PR thread (recorded fake GitHub, no token):")
    print(f"- `botocore==1.31.0` on deps/bump-botocore: {reason} _({source})_")
