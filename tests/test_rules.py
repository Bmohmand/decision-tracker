import json
from types import SimpleNamespace
from typing import Any

from fastapi.testclient import TestClient

from decision_tracker import api, rules, rules_review
from decision_tracker.store import Store

REPO = "acme/shop"
DIFF = """\
diff --git a/shop/carts.py b/shop/carts.py
+++ b/shop/carts.py
+    redis.set(f"cart:{cart.id}", cart.json())
diff --git a/infra/exports.tf b/infra/exports.tf
+++ b/infra/exports.tf
+  region = "us-east-1"
"""
EU = {"forbid": r"\b(us|ap)-(east|west)-\d\b", "files": "*"}


class FakeLlm:
    """Records the prompt and answers with a fixed JSON reply, like the real client."""

    def __init__(self, reply: str) -> None:
        self.prompts: list[str] = []
        self.messages = self
        self.reply = reply

    def create(self, **kwargs: Any) -> Any:
        self.prompts.append(kwargs["messages"][0]["content"])
        return SimpleNamespace(content=[SimpleNamespace(text=self.reply)])


def _seed(store: Store) -> tuple[rules.Rule, rules.Rule, rules.Rule]:
    old = rules.add_rule(
        store, REPO, title="Postgres only", why="one db", login="alice", enforced_by="review"
    )
    eu = rules.add_rule(
        store,
        REPO,
        title="EU only",
        why="contract",
        login="dana",
        enforced_by="check",
        check=rules.RuleCheck(**EU),
    )
    cache = rules.add_rule(
        store,
        REPO,
        title="Redis is only a cache",
        why="incident 52",
        login="alice",
        enforced_by="review",
        supersedes=old.id,
    )
    return old, eu, cache


def test_checks_run_as_code_and_review_rules_go_to_the_llm(tmp_path) -> None:
    store = Store(f"sqlite:///{tmp_path / 'r.db'}")
    old, eu, cache = _seed(store)
    llm = FakeLlm(
        json.dumps(
            {
                "verdicts": [
                    {
                        "rule": cache.id,
                        "verdict": "breaks",
                        "note": "Carts only in Redis.",
                        "evidence": 'redis.set(f"cart:{cart.id}", cart.json())',
                    },
                    {"rule": eu.id, "verdict": "holds", "note": "ignored: not a review rule"},
                ]
            }
        )
    )
    out = rules.check_pr(store, REPO, 3, DIFF, llm)
    assert [(o["rule"], o["by"], o["verdict"]) for o in out] == [
        (eu.id, "check", "breaks"),
        (cache.id, "llm", "breaks"),
    ]
    # one call, only the review rule in it, the diff fenced as untrusted
    assert len(llm.prompts) == 1
    assert "Redis is only a cache" in llm.prompts[0] and "EU only" not in llm.prompts[0]
    assert "Postgres only" not in llm.prompts[0]  # superseded rules aren't reviewed
    listed = {r.id: r for r in rules.list_rules(store, REPO)}
    review = listed[cache.id].reviews[0]
    assert (review.by, review.reviewer, review.verdict) == ("llm", "llm-review", "breaks")
    assert review.evidence.startswith("redis.set")
    assert listed[old.id].superseded_by == cache.id


def test_without_an_llm_review_rules_wait_for_the_agent(tmp_path) -> None:
    store = Store(f"sqlite:///{tmp_path / 'r.db'}")
    _, _, cache = _seed(store)
    out = rules.check_pr(store, REPO, 3, DIFF)
    assert out[1] == {
        "rule": cache.id,
        "by": "agent",
        "verdict": "to_review",
        "title": "Redis is only a cache",
        "why": "incident 52",
    }


def test_bad_llm_answer_records_nothing(tmp_path) -> None:
    store = Store(f"sqlite:///{tmp_path / 'r.db'}")
    _, _, cache = _seed(store)
    out = rules.check_pr(store, REPO, 3, DIFF, FakeLlm("sure, looks fine"))
    assert out[1]["verdict"] == "to_review"
    assert rules.list_rules(store, REPO)[2].reviews == []


def test_not_relevant_is_recorded_as_holds() -> None:
    llm = FakeLlm('{"verdicts":[{"rule":"R-1","verdict":"not_relevant","note":"No data."}]}')
    rule = rules.Rule(
        id="R-1", title="t", why="w", decided_by="a", decided_at="x", enforced_by="review"
    )
    assert rules_review.review(llm, [rule], DIFF)[0].verdict == "not_relevant"  # type: ignore[index]


def test_rules_over_the_api(tmp_path) -> None:
    api.set_store(Store(f"sqlite:///{tmp_path / 'api.db'}"))
    c = TestClient(api.app)
    base = f"/repos/{REPO}/rules"
    r1 = c.post(
        base,
        json={
            "login": "dana",
            "title": "EU only",
            "why": "contract",
            "enforced_by": "check",
            "check": EU,
        },
    ).json()
    r2 = c.post(
        base,
        json={
            "login": "bob",
            "title": "New migrations only",
            "why": "drift",
            "enforced_by": "review",
        },
    ).json()
    out = c.post(base + "/check", json={"pr": 4, "diff": DIFF}).json()
    assert out[0]["verdict"] == "breaks" and out[1]["verdict"] == "to_review"
    c.post(
        f"{base}/{r2['id']}/reviews",
        json={"login": "claude-noah", "pr": 4, "verdict": "holds", "note": "new file"},
    )
    listed = {r["id"]: r for r in c.get(base).json()}
    assert listed[r1["id"]]["reviews"][0]["by"] == "check"
    assert listed[r2["id"]]["reviews"][0]["reviewer"] == "claude-noah"
    bad = c.post(base, json={"login": "x", "title": "abc", "why": "abc", "enforced_by": "check"})
    assert bad.status_code == 400


def test_an_agent_proposal_does_nothing_until_a_person_approves(tmp_path) -> None:
    store = Store(f"sqlite:///{tmp_path / 'r.db'}")
    old, _, cache = _seed(store)
    proposed = rules.add_rule(
        store,
        REPO,
        title="No US regions",
        why="contract",
        login="coding-agent",
        enforced_by="check",
        check=rules.RuleCheck(**EU),
        proposed=True,
    )
    assert (proposed.status, proposed.proposed_by, proposed.decided_by) == (
        "pending",
        "coding-agent",
        "",
    )
    out = rules.check_pr(store, REPO, 5, DIFF)
    assert proposed.id not in {o["rule"] for o in out}  # pending rules are never checked

    c = TestClient(api.app)
    api.set_store(store)
    base = f"/repos/{REPO}/rules/{proposed.id}/answer"
    approved = c.post(base, json={"login": "dana", "approve": True}).json()
    assert (approved["status"], approved["decided_by"]) == ("active", "dana")
    assert c.post(base, json={"login": "dana", "approve": True}).status_code == 409
    assert proposed.id in {o["rule"] for o in rules.check_pr(store, REPO, 5, DIFF)}


def test_a_proposed_supersede_waits_and_a_rejection_keeps_the_old_rule(tmp_path) -> None:
    store = Store(f"sqlite:///{tmp_path / 'r.db'}")
    _, _, cache = _seed(store)
    p = rules.add_rule(
        store,
        REPO,
        title="Redis may hold sessions",
        why="speed",
        login="coding-agent",
        enforced_by="review",
        supersedes=cache.id,
        proposed=True,
    )
    by_id = {r.id: r for r in rules.list_rules(store, REPO)}
    assert by_id[cache.id].status == "active"
    rules.answer_proposal(store, REPO, p.id, "alice", approve=False)
    by_id = {r.id: r for r in rules.list_rules(store, REPO)}
    assert (by_id[p.id].status, by_id[cache.id].status) == ("rejected", "active")


def test_an_agent_can_propose_over_the_api(tmp_path) -> None:
    api.set_store(Store(f"sqlite:///{tmp_path / 'api.db'}"))
    c = TestClient(api.app)
    r = c.post(
        f"/repos/{REPO}/rules",
        json={
            "login": "coding-agent",
            "title": "Idempotent hooks",
            "why": "retries",
            "enforced_by": "review",
            "proposed": True,
        },
    ).json()
    assert (r["status"], r["proposed_by"]) == ("pending", "coding-agent")
