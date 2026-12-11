"""Seed team rules for a demo repo through the real API (demo branch).

    python scripts/demo_rules.py [API_URL] [owner/name]

Adds three rules (one superseded), runs the check rules on two PR diffs, and records an
agent's verdict on the agent-enforced rule, the way a coding agent would over MCP.
"""

from __future__ import annotations

import json
import os
import sys
import urllib.request

API = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"
REPO = sys.argv[2] if len(sys.argv) > 2 else "Bmohmand/decision-tracker-demo"

PR1 = """\
diff --git a/requirements.txt b/requirements.txt
+++ b/requirements.txt
+urllib3==2.2.1
diff --git a/payments/config.py b/payments/config.py
+++ b/payments/config.py
+RETRY_TIMEOUT_S = 10
diff --git a/payments/refunds.py b/payments/refunds.py
+++ b/payments/refunds.py
+    resp = requests.post(f"{EXAMPLE_PAY}/refunds", json=body)
"""
PR2 = """\
diff --git a/requirements.txt b/requirements.txt
+++ b/requirements.txt
+botocore==1.31.0
"""


def call(method: str, path: str, body: dict | None = None) -> object:
    headers = {"Content-Type": "application/json"}
    if token := os.environ.get("DT_API_TOKEN"):
        headers["Authorization"] = f"Bearer {token}"
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(API + path, data=data, method=method, headers=headers)
    with urllib.request.urlopen(req) as resp:
        return json.load(resp)


def main() -> None:
    base = f"/repos/{REPO}/rules"
    old = call("POST", base, {
        "login": "alice-chen", "title": "Pin every dependency exactly (==)",
        "why": "Reproducible builds, before we had a lockfile.", "enforced_by": "agent",
    })
    call("POST", base, {
        "login": "bob-okafor",
        "title": "Every call to example-pay goes through payments/client.py",
        "why": "Retries and the 37 s timeout for example-pay's settlement windows live in the "
        "client. A direct call skips both, and a refund can be sent twice.",
        "enforced_by": "check",
        "check": {"forbid": r"requests\.(get|post|put|patch|delete)\(", "files": "*.py",
                  "allowed": ["payments/client.py"]},
    })
    new = call("POST", base, {
        "login": "alice-chen",
        "title": "Dependency upgrades go in their own PR, one package at a time",
        "why": "The urllib3 2.0 upgrade that broke botocore shipped with four other bumps and "
        "took a day to bisect (incident #41). Supersedes exact pins now that we have a lockfile.",
        "enforced_by": "agent", "supersedes": old["id"],  # type: ignore[index]
    })
    for pr, diff in ((1, PR1), (2, PR2)):
        print(f"PR #{pr}:", json.dumps(call("POST", base + "/check", {"pr": pr, "diff": diff})))
    rid = new["id"]  # type: ignore[index]
    call("POST", f"{base}/{rid}/reviews", {
        "login": "claude-agent", "pr": 1, "verdict": "breaks",
        "note": "Bumps urllib3 and changes RETRY_TIMEOUT_S and refund code in the same PR. "
        "Split the upgrade out, or answer why it has to ship together.",
    })
    call("POST", f"{base}/{rid}/reviews", {
        "login": "claude-agent", "pr": 2, "verdict": "holds",
        "note": "One package (botocore), nothing else changes.",
    })
    print(json.dumps(call("GET", base), indent=1)[:600])


if __name__ == "__main__":
    main()
