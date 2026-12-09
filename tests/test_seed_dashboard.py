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
    assert stale.detail["pr_title"] == "Upgrade botocore to 1.31.0"
