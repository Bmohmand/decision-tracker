"""Spec 03 test 6b: a `dependency` assumption on a subfolder manifest (`file`)."""

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

from decision_tracker import cli, pipeline
from decision_tracker.assumption_checks import CheckKind
from decision_tracker.assumptions.compile import compile_all
from decision_tracker.models import Level
from decision_tracker.store import Store

MANIFEST = "services/api/requirements.txt"


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)


@pytest.fixture
def work(demo_repo: Path, tmp_path: Path) -> Path:
    """The demo repo plus a scratch commit: an api service with its own manifest, and a branch
    that bumps a package there."""
    repo = tmp_path / "repo"
    shutil.copytree(demo_repo, repo)
    _git(repo, "checkout", "-q", "main")
    (repo / "services/api").mkdir(parents=True)
    (repo / MANIFEST).write_text("httpx<0.28\nh11==0.14.0\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "Pin httpx<0.28: h11 0.14 can't parse its new headers")
    _git(repo, "checkout", "-q", "-b", "deps/bump-h11")
    (repo / MANIFEST).write_text("httpx<0.28\nh11==0.16.0\n")
    _git(repo, "commit", "-q", "-am", "Bump h11")
    _git(repo, "checkout", "-q", "main")
    return repo


def _scanned(work: Path, tmp_path: Path) -> tuple[Store, str, str]:
    url = f"sqlite:///{(tmp_path / 'f.db').as_posix()}"
    store = Store(url)
    store.upsert_decisions(cli._repo_name(work), pipeline.scan(work))
    [pin] = [d for d in store.list_decisions() if d.snippet == "httpx<0.28"]
    assert pin.level is Level.MODULE
    return store, url, pin.id


def test_a_bump_in_the_subfolder_manifest_flags_stale(work: Path, tmp_path: Path) -> None:
    store, url, pin = _scanned(work, tmp_path)
    argv = ["--db", url, "assume", pin, "h11 is below 0.15", "--repo", str(work), "--check"]
    # h11 isn't in the root manifests, so without `file` the check is unknown and refused
    assert cli.main([*argv, "dependency:h11<0.15"]) != 0
    assert cli.main([*argv, f"dependency:h11<0.15@{MANIFEST}"]) == 0
    [a] = store.list_assumptions(pin)
    assert a.check_params == {"package": "h11", "specifier": "<0.15", "file": MANIFEST}
    assert (a.reads, a.value) == ([MANIFEST], "true")

    known = store.list_decisions()
    report = pipeline.check_pr(work, known, "main", "deps/bump-h11", store.list_assumptions())
    [flag] = report.stale
    assert flag.decision.id == pin and flag.assumption.id == a.id
    assert "==0.14.0" in flag.before and "==0.16.0" in flag.after and MANIFEST in flag.after
    # a change elsewhere doesn't touch it
    elsewhere = pipeline.check_pr(
        work, known, "main", "agent/dependency-cleanup", store.list_assumptions()
    )
    assert elsewhere.stale == []


def test_parse_check_file_spelling() -> None:
    assert cli.parse_check(f"dependency:h11<0.15@{MANIFEST}") == (
        CheckKind.DEPENDENCY,
        {"package": "h11", "specifier": "<0.15", "file": MANIFEST},
    )
    for bad in (
        "dependency:h11<0.15@",
        "dependency:h11<0.15@../requirements.txt",
        "dependency:h11<0.15@services/api/main.py",
        f"dependency:h11@{MANIFEST}",
    ):
        with pytest.raises(ValueError):
            cli.parse_check(bad)
    with pytest.raises(ValueError, match="use one @"):
        cli.parse_check(f"dependency:h11<0.15@{MANIFEST}@{MANIFEST}")
    with pytest.raises(ValueError, match="'h11 @ https://example.com/h11.whl' has no version"):
        cli.parse_check("dependency:h11 @ https://example.com/h11.whl")
    # a malformed URL requirement keeps the parser's own error, not "has no version specifier"
    with pytest.raises(ValueError, match=r"bad requirement 'h11 @ bad url': Expected"):
        cli.parse_check("dependency:h11 @ bad url")
    # errors quote what was typed, not the text left after splitting off `@<file>`
    with pytest.raises(ValueError, match=rf"'h11@{MANIFEST}' has no version specifier"):
        cli.parse_check(f"dependency:h11@{MANIFEST}")
    with pytest.raises(ValueError, match=r"bad requirement 'h11<<0.15@"):
        cli.parse_check(f"dependency:h11<<0.15@{MANIFEST}")


class _Client:
    """A recorded model answer: no network."""

    def __init__(self, answer: dict[str, Any]) -> None:
        self.answer = answer
        self.messages = self

    def create(self, **kwargs: Any) -> Any:
        block = type("Block", (), {"text": json.dumps(self.answer)})()
        return type("Msg", (), {"content": [block]})()


@pytest.mark.parametrize(
    ("package", "specifier", "file"),
    [
        ("h11", "<0.15", MANIFEST),  # declared next to the pin: read there
        ("botocore", "<1.31", None),  # declared only at the root: the root manifests, as before
    ],
)
def test_llm_check_for_a_module_level_pin(
    work: Path, tmp_path: Path, package: str, specifier: str, file: str | None
) -> None:
    store, _, pin_id = _scanned(work, tmp_path)
    pin = store.get(pin_id)
    assert pin is not None
    params = {"package": package, "specifier": specifier}
    answer = {
        "statement": f"{package} is {specifier}",
        "check_type": "dependency",
        "params": params,
        "confidence": 0.9,
    }
    [out] = compile_all(store, work, [pin], cli._repo_name(work), client=_Client(answer))
    assert out.status == "check" and out.assumption is not None
    a = out.assumption
    assert a.check_params == (params if file is None else {**params, "file": file})
    assert a.reads == ([file] if file else ["requirements*.txt", "pyproject.toml", "setup.cfg"])
    assert (a.status, a.value) == ("pending", "true")
