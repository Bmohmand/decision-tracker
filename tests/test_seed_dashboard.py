"""scripts/seed_dashboard.py feeds the dashboard and its Playwright tests; keep it honest."""

import importlib.util
from pathlib import Path

from conftest import _bash

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "seed_dashboard.py"


def test_seed_tells_the_demo_story(tmp_path: Path):
    spec = importlib.util.spec_from_file_location("seed_dashboard", SCRIPT)
    assert spec and spec.loader
    seed_dashboard = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(seed_dashboard)

    repo = "acme/payments"
    db = f"sqlite:///{(tmp_path / 'seed.db').as_posix()}"
    store = seed_dashboard.seed(db, tmp_path / "repo", repo, bash=_bash())

    [pin] = [d for d in store.list_decisions(repo) if d.snippet == "urllib3<2"]
    assert pin.status == "approved"
    held, proposed = store.list_assumptions(pin.id)
    assert (held.status, held.value, held.provenance) == ("approved", "true", "human")
    assert (proposed.status, proposed.check_type, proposed.provenance) == ("pending", None, "agent")

    flags = store.list_flags(repo)
    assert sorted((f.pr_number, f.kind) for f in flags) == [
        (1, "undo"),
        (1, "undo"),
        (2, "stale"),
        (2, "undo"),
    ]
    [stale] = [f for f in flags if f.kind == "stale"]
    assert stale.decision.id == pin.id and stale.assumption and stale.assumption.id == held.id
    assert stale.detail.pr_title == "Upgrade botocore to 1.31.0"

    # spec 03: one module-level decision, with an approved edge to a root pin
    [api_pin] = [d for d in store.list_decisions(repo) if d.snippet == "starlette<0.39"]
    assert (api_pin.path, api_pin.level) == ("services/api/requirements.txt", "module")
    [edge] = store.list_assumptions(api_pin.id)
    assert (edge.check_type, edge.status, edge.value) == ("decision", "approved", "true")
    [(found, dependent)] = store.dependents_of(edge.check_params["decision_id"])
    assert (found.id, dependent.id) == (edge.id, api_pin.id)
    # and one edge an agent proposed, still pending
    [hack] = [d for d in store.list_decisions(repo) if d.snippet.startswith("# HACK:")]
    [proposal] = store.list_assumptions(hack.id)
    assert (proposal.check_type, proposal.status, proposal.provenance) == (
        "decision",
        "pending",
        "agent",
    )
    # an agent's semgrep proposal, stored as a human pin would store it (hyphenated keys)
    [retry] = [d for d in store.list_decisions(repo) if d.snippet.startswith("RETRY_TIMEOUT_S")]
    [timeout] = store.list_assumptions(retry.id)
    assert (timeout.status, timeout.check_type, timeout.value) == ("pending", "semgrep", None)
    assert timeout.check_params["patterns"][1] == {
        "pattern-not": "requests.get(..., timeout=$T, ...)"
    }
    assert timeout.reads == ["payments/**/*.py"]


def test_seed_for_e2e_adds_a_check_with_markup(tmp_path: Path):
    spec = importlib.util.spec_from_file_location("seed_dashboard", SCRIPT)
    assert spec and spec.loader
    seed_dashboard = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(seed_dashboard)

    repo = "acme/payments"
    db = f"sqlite:///{(tmp_path / 'seed.db').as_posix()}"
    store = seed_dashboard.seed(db, tmp_path / "repo", repo, bash=_bash(), e2e=True)
    [retry] = [d for d in store.list_decisions(repo) if d.snippet.startswith("RETRY_TIMEOUT_S")]
    _, markup = store.list_assumptions(retry.id)
    assert markup.check_params["patterns"][0] == {"pattern": 'render("<img src=x>")'}


def test_merging_pr_2_makes_the_pin_stale_on_main(tmp_path: Path):
    spec = importlib.util.spec_from_file_location("seed_dashboard", SCRIPT)
    assert spec and spec.loader
    seed_dashboard = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(seed_dashboard)

    repo = "acme/payments"
    db = f"sqlite:///{(tmp_path / 'seed.db').as_posix()}"
    store = seed_dashboard.seed(db, tmp_path / "repo", repo, bash=_bash())
    summary = seed_dashboard.merge_pr(store, tmp_path / "repo", 2, repo)

    [pin] = [d for d in store.list_decisions(repo) if d.snippet == "urllib3<2"]
    assert summary["stale"] == [pin.id] and pin.status == "stale"
    assert not [f for f in store.list_flags(repo, "open") if f.pr_number == 2]
    stale = [e for e in store.decision_events(pin.id) if e.type == "decision.stale"]
    assert "==1.31.0" in stale[-1].payload["after"]
