"""Seed team rules for a demo repo through the real API (demo branch).

    python scripts/demo_rules.py [API_URL] [owner/name]

Four non-code decisions about where data lives: one superseded, one enforced by a check, two by
review. Two PR diffs go through POST .../rules/check: the check rule is decided by plain code;
the review rules go to the LLM pass when the API has ANTHROPIC_API_KEY, otherwise they come
back `to_review` for the coding agent.
"""

from __future__ import annotations

import json
import os
import sys
import urllib.request

API = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"
REPO = sys.argv[2] if len(sys.argv) > 2 else "Bmohmand/decision-tracker-demo"

REGION = r"\b(us|ca|sa|ap)-(east|west|south|north|central|southeast|northeast)-\d\b"

# PR #3: carts move to Redis, and a merged migration is edited in place.
PR3 = """\
diff --git a/shop/carts.py b/shop/carts.py
+++ b/shop/carts.py
+def save_cart(cart: Cart) -> None:
+    redis.set(f"cart:{cart.id}", cart.json())  # faster than the carts table
diff --git a/migrations/versions/0007_orders.py b/migrations/versions/0007_orders.py
+++ b/migrations/versions/0007_orders.py
+    op.add_column("orders", sa.Column("coupon_code", sa.String(32)))
"""
# PR #4: a nightly export to a US bucket, with a new migration and a read-through cache.
PR4 = """\
diff --git a/infra/exports.tf b/infra/exports.tf
+++ b/infra/exports.tf
+resource "aws_s3_bucket" "nightly_export" {
+  bucket = "acme-orders-export"
+  region = "us-east-1"
+}
diff --git a/migrations/versions/0009_export_log.py b/migrations/versions/0009_export_log.py
+++ b/migrations/versions/0009_export_log.py
+    op.create_table("export_log", sa.Column("id", sa.Integer, primary_key=True))
diff --git a/shop/catalog.py b/shop/catalog.py
+++ b/shop/catalog.py
+    cached = redis.get(f"product:{pid}")
+    return cached or db.fetch_product(pid)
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
    old = call(
        "POST",
        base,
        {
            "login": "alice-chen",
            "title": "All persistent data lives in Postgres",
            "why": "One database to back up, restore and reason about. ADR 0003.",
            "enforced_by": "review",
        },
    )
    call(
        "POST",
        base,
        {
            "login": "dana-ruiz",
            "title": "Customer data stays in EU regions",
            "why": "Our data processing agreement with EU customers (signed October) requires it. "
            "A US region is a contract breach, not a style issue.",
            "enforced_by": "check",
            "check": {
                "forbid": REGION,
                "files": "*",
            },
        },
    )
    call(
        "POST",
        base,
        {
            "login": "alice-chen",
            "title": "Postgres is the system of record; Redis is only a cache we can lose",
            "why": "We lost a day of carts when Redis restarted without persistence "
            "(incident #52). Anything only in Redis must be fine to lose. Supersedes "
            "Postgres-only now that we cache.",
            "enforced_by": "review",
            "supersedes": old["id"],  # type: ignore[index]
        },
    )
    call(
        "POST",
        base,
        {
            "login": "bob-okafor",
            "title": "Schema changes ship as a new migration; never edit a merged one",
            "why": "Staging and production drifted apart for a week after someone edited 0004 in "
            "place: databases that already ran it never saw the change.",
            "enforced_by": "review",
        },
    )
    # what a coding agent's propose_rule over MCP writes: pending until a person answers it
    call(
        "POST",
        base,
        {
            "login": "coding-agent",
            "title": "Webhook handlers must be safe to run twice",
            "why": "Noticed while fixing a duplicate refund: the payment provider retries "
            "webhooks, "
            "and two handlers already skip repeats by event id by hand.",
            "enforced_by": "review",
            "proposed": True,
        },
    )
    for pr, diff in ((3, PR3), (4, PR4)):
        print(
            f"PR #{pr}:",
            json.dumps(call("POST", base + "/check", {"pr": pr, "diff": diff}), indent=1),
        )


if __name__ == "__main__":
    main()
