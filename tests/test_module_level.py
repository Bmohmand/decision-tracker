"""Spec 03 test 6: module-level decisions, on the demo repo plus a scratch commit."""

import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from decision_tracker import api, pipeline
from decision_tracker.models import Decision, DecisionKind, Level
from decision_tracker.store import Store

REPO = "acme/demo"
FILES = {
    "services/api/requirements.txt": "httpx<0.28\n",
    "services/api/x.py": "def handler():\n    return 1\n",
    "web/app.ts": "export const app = 1;\n",
    "tests/integration/conftest.py": (
        "import pytest\n\npytestmark = pytest.mark.skip(reason='needs the example-pay sandbox')\n"
    ),
    "tests/integration/test_refunds.py": "def test_refund():\n    assert True\n",
    "conftest.py": "import pytest\n\npytestmark = pytest.mark.skipif(False, reason='root')\n",
}


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)


def _edit_on_branch(repo: Path, branch: str, path: str) -> None:
    _git(repo, "checkout", "-q", "-b", branch, "main")
    with (repo / path).open("a") as f:
        f.write("\n")
    _git(repo, "commit", "-q", "-am", f"Touch {path}")
    _git(repo, "checkout", "-q", "main")


@pytest.fixture
def work(demo_repo: Path, tmp_path: Path) -> Path:
    """A copy of the demo repo with a monorepo-style scratch commit and two PR branches."""
    repo = tmp_path / "repo"
    shutil.copytree(demo_repo, repo)
    _git(repo, "checkout", "-q", "main")
    for rel, text in FILES.items():
        (repo / rel).parent.mkdir(parents=True, exist_ok=True)
        (repo / rel).write_text(text)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "Add the api service, a web app and integration tests")
    _edit_on_branch(repo, "pr/web", "web/app.ts")
    _edit_on_branch(repo, "pr/api", "services/api/x.py")
    _edit_on_branch(repo, "pr/refunds", "tests/integration/test_refunds.py")
    return repo


def _one(ds: list[Decision], path: str) -> Decision:
    [d] = [d for d in ds if d.path == path]
    return d


def test_module_level_decisions_are_scoped_to_their_folder(work: Path, tmp_path: Path) -> None:
    store = Store(f"sqlite:///{(tmp_path / 'm.db').as_posix()}")
    store.upsert_decisions(REPO, pipeline.scan(work))
    known = store.list_decisions(REPO)

    pin = _one(known, "services/api/requirements.txt")
    skip = _one(known, "tests/integration/conftest.py")
    assert (pin.level, skip.level) == (Level.MODULE, Level.MODULE)
    assert skip.kind is DecisionKind.SKIPPED_TEST
    assert _one(known, "conftest.py").level is Level.REPO

    def scoped(branch: str) -> set[str]:
        return {d.id for d in pipeline.check_pr(work, known, "main", branch).in_scope}

    assert pin.id not in scoped("pr/web") and skip.id not in scoped("pr/web")
    assert pin.id in scoped("pr/api") and skip.id not in scoped("pr/api")
    assert skip.id in scoped("pr/refunds")  # a sibling test file of the conftest
    # the folder, not a name prefix: `services/api-v2/` is another module
    assert not pipeline.applies_to(pin, "services/api-v2/x.py")
    assert pipeline.applies_to(pin, "services/api/routes/users.py")


def test_api_and_mcp_lookups_include_module_level(work: Path, tmp_path: Path, monkeypatch) -> None:
    pytest.importorskip("fastmcp")
    import decision_tracker.mcp_server as m

    store = Store(f"sqlite:///{(tmp_path / 'm.db').as_posix()}")
    store.upsert_decisions(REPO, pipeline.scan(work))
    api.set_store(store)
    m.set_store(store)
    monkeypatch.setenv("DT_REPO", str(work))
    monkeypatch.setenv("DT_REPO_ID", REPO)
    try:
        c = TestClient(api.app)
        for path, expected in (
            ("services/api/x.py", True),
            ("./services/api/x.py", True),  # spelled with ./ or Windows separators by an agent
            ("services\\api\\x.py", True),
            ("web/app.ts", False),
        ):
            over_http = c.get("/decisions", params={"repo": REPO, "path": path}).json()
            for snippets in (
                {d["snippet"] for d in over_http},
                {d["snippet"] for d in m.get_decisions(path)},
            ):
                assert ("httpx<0.28" in snippets) is expected, path
                assert "urllib3<2" in snippets  # root pins stay repo level
        # a symbol filter narrows the file's own decisions, not the levels above it
        r = c.get("/decisions", params={"path": "services/api/x.py", "symbol": "handler"})
        assert "httpx<0.28" in {d["snippet"] for d in r.json()}
    finally:
        m.set_store(None)


def test_rescan_that_changes_a_level_writes_an_event(work: Path, tmp_path: Path) -> None:
    store = Store(f"sqlite:///{(tmp_path / 'm.db').as_posix()}")
    scanned = pipeline.scan(work)
    pin = _one(scanned, "services/api/requirements.txt")
    # as stored before spec 03: every pin was repo level
    old = pin.model_copy(update={"level": Level.REPO, "reason": "x" * 500})
    store.upsert_decisions(REPO, [old])
    assert store.events(REPO) == []

    store.upsert_decisions(REPO, scanned)
    [event] = store.events(REPO)
    assert event.type == "decision.rescanned" and event.payload["id"] == pin.id
    changed = event.payload["changed"]
    assert changed["level"] == ["repo", "module"]
    assert set(changed) == {"level", "reason"} and len(changed["reason"][0]) < 250
    assert store.get(pin.id) == _one(store.list_decisions(REPO), pin.path)
    assert _one(store.list_decisions(REPO), pin.path).level is Level.MODULE

    store.upsert_decisions(REPO, scanned)  # nothing changed: no event
    assert len(store.events(REPO)) == 1


def test_rescan_events_are_small_and_stable_for_duplicate_lines(tmp_path: Path) -> None:
    from decision_tracker.detectors import detect_text

    store = Store(f"sqlite:///{(tmp_path / 'm.db').as_posix()}")
    text = "x = 1  # noqa: E501\ny = 2\nx = 1  # noqa: E501\n"
    twice = detect_text("a.py", text)
    assert len({d.id for d in twice}) == 1 and [d.line for d in twice] == [1, 3]
    for _ in range(3):  # the first of two identical lines is the stored one, every time
        store.upsert_decisions(REPO, detect_text("a.py", text))
    assert store.events(REPO) == [] and store.list_decisions(REPO)[0].line == 1

    # a line move records the changed anchor key only, not the whole anchor twice
    store.upsert_decisions(REPO, detect_text("a.py", "\n" + text))
    [event] = store.events(REPO)
    assert event.payload["changed"] == {"anchor.line": [1, 2]}

    long = "X = 1  # noqa: E501 " + "y" * 400
    [d] = detect_text("b.py", long + "\n")
    store.upsert_decisions(REPO, [d])
    store.upsert_decisions(REPO, [d.model_copy(update={"snippet": long + "z", "line": 2})])
    changed = store.events(REPO)[-1].payload["changed"]
    assert set(changed) == {"anchor.line", "anchor.snippet"}
    assert all(len(s) <= 201 for s in changed["anchor.snippet"])
