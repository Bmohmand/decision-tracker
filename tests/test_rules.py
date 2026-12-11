from fastapi.testclient import TestClient

from decision_tracker import api, rules
from decision_tracker.store import Store

REPO = "acme/payments"
DIFF = """\
diff --git a/payments/refunds.py b/payments/refunds.py
+++ b/payments/refunds.py
@@ -1,1 +1,2 @@
+    r = requests.post(EXAMPLE_PAY + "/refund", json=body)
diff --git a/payments/client.py b/payments/client.py
+++ b/payments/client.py
@@ -1,1 +1,2 @@
+    return requests.post(url, json=body, timeout=37)
"""


def test_rules_flow_over_the_api(tmp_path) -> None:
    api.set_store(Store(f"sqlite:///{tmp_path / 'r.db'}"))
    c = TestClient(api.app)
    base = f"/repos/{REPO}/rules"
    check = {
        "forbid": r"requests\.(get|post|put|delete)\(",
        "files": "*.py",
        "allowed": ["payments/client.py"],
    }
    r1 = c.post(
        base,
        json={
            "login": "bob",
            "title": "Calls go through the client",
            "why": "retries and the 37 s timeout live there",
            "enforced_by": "check",
            "check": check,
        },
    ).json()
    r2 = c.post(
        base,
        json={
            "login": "alice",
            "title": "Pin exactly",
            "why": "reproducible",
            "enforced_by": "agent",
        },
    ).json()
    r3 = c.post(
        base,
        json={
            "login": "alice",
            "title": "One upgrade per PR",
            "why": "incident 41",
            "enforced_by": "agent",
            "supersedes": r2["id"],
        },
    ).json()
    out = c.post(base + "/check", json={"pr": 7, "diff": DIFF}).json()
    assert out[0] == {
        "rule": r1["id"],
        "verdict": "breaks",
        "note": 'payments/refunds.py: r = requests.post(EXAMPLE_PAY + "/refund", json=body)',
    }
    assert out[1]["verdict"] == "to_review" and out[1]["rule"] == r3["id"]
    c.post(
        f"{base}/{r3['id']}/reviews",
        json={"login": "claude-noah", "pr": 7, "verdict": "holds", "note": "one package"},
    )
    listed = {r["id"]: r for r in c.get(base).json()}
    assert listed[r2["id"]]["status"] == "superseded"
    assert listed[r2["id"]]["superseded_by"] == r3["id"]
    assert listed[r3["id"]]["reviews"][0]["reviewer"] == "claude-noah"
    assert listed[r1["id"]]["reviews"][0]["by"] == "check"
    assert (
        c.post(
            f"{base}/{r2['id']}/reviews",
            json={"login": "x", "pr": 7, "verdict": "holds", "note": "old"},
        ).status_code
        == 400
    )


def test_allowed_file_is_exempt() -> None:
    check = rules.RuleCheck(forbid=r"requests\.post\(", allowed=["payments/client.py"])
    only_client = DIFF.split("diff --git a/payments/client.py")[1]
    assert rules.run_check(check, "diff --git a/payments/client.py" + only_client)[0] == "holds"
