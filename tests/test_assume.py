"""`dt assume` (spec 01 human path): approved, must be true at the pin commit unless --force."""

from pathlib import Path

import pytest

from decision_tracker import cli, pipeline
from decision_tracker.assumption_checks import CheckKind
from decision_tracker.store import Store


@pytest.fixture
def pinned(demo_repo: Path, tmp_path: Path) -> tuple[Store, str, str]:
    url = f"sqlite:///{(tmp_path / 'a.db').as_posix()}"
    store = Store(url)
    store.upsert_decisions(cli._repo_name(demo_repo), pipeline.scan(demo_repo))
    [pin] = [d for d in store.list_decisions() if d.snippet == "urllib3<2"]
    return store, url, pin.id


def _assume(url: str, repo: Path, decision: str, check: str, *extra: str) -> int:
    argv = ["--db", url, "assume", decision, "statement", "--check", check, "--repo", str(repo)]
    return cli.main([*argv, *extra])


def test_botocore_pin_is_true_and_saved_approved(demo_repo: Path, pinned) -> None:
    store, url, pin = pinned
    assert _assume(url, demo_repo, pin, "dependency:botocore<1.31") == 0
    [a] = store.list_assumptions(pin)
    assert (a.status, a.provenance, a.value) == ("approved", "human", "true")
    assert a.check_params == {"package": "botocore", "specifier": "<1.31"}
    assert a.reads and "requirements*.txt" in a.reads
    assert a.approved_by == "coding-agent"  # from git config, not from the command line
    [event] = [e for e in store.events(cli._repo_name(demo_repo)) if e.type == "assumption.pinned"]
    assert event.payload["forced"] is False


@pytest.mark.parametrize("check", ["dependency:botocore>=1.31", "dependency:boto3<2"])
def test_not_true_is_refused_without_force(demo_repo: Path, pinned, check: str) -> None:
    store, url, pin = pinned
    assert _assume(url, demo_repo, pin, check) == 1
    assert store.list_assumptions(pin) == []
    assert _assume(url, demo_repo, pin, check, "--force") == 0
    [a] = store.list_assumptions(pin)
    assert a.value in ("false", "unknown")


def test_unknown_decision_and_bad_check(demo_repo: Path, pinned) -> None:
    _, url, pin = pinned
    assert _assume(url, demo_repo, "nope", "dependency:botocore<1.31") == 2
    assert _assume(url, demo_repo, pin, "dependency:botocore") == 2


def test_parse_check() -> None:
    assert cli.parse_check("dependency:botocore<1.31") == (
        CheckKind.DEPENDENCY,
        {"package": "botocore", "specifier": "<1.31"},
    )
    kind, params = cli.parse_check('symbol:{"file": "a.py", "qualname": "f"}')
    assert (kind, params) == (CheckKind.SYMBOL, {"file": "a.py", "qualname": "f"})
    for bad in ("lockfile:x", "pattern:foo", "symbol:{}", "dependency:"):
        with pytest.raises(ValueError):
            cli.parse_check(bad)
