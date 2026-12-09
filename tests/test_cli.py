"""`dt scan`, `dt check` and `dt assumptions` through `cli.main`, on the scripted demo repo."""

import json
from pathlib import Path

import pytest

from decision_tracker import cli


@pytest.fixture
def url(tmp_path: Path) -> str:
    return f"sqlite:///{(tmp_path / 'cli.db').as_posix()}"


def _pin_id(url: str, repo: Path, capsys: pytest.CaptureFixture[str]) -> str:
    assert cli.main(["--db", url, "scan", "--json", str(repo)]) == 0
    decisions = json.loads(capsys.readouterr().out)
    return next(d["id"] for d in decisions if d["snippet"] == "urllib3<2")


def test_scan_prints_each_decision_with_its_reason(
    demo_repo: Path, url: str, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["--db", url, "scan", str(demo_repo)]) == 0
    out = capsys.readouterr().out
    assert out.startswith("Found ") and "with a reason" in out
    assert "requirements.txt:3  <repo>" in out
    assert "why: Pin urllib3<2: botocore 1.29 breaks on urllib3 2.0" in out
    assert "check: urllib3 stays constrained to <2" in out


def test_check_needs_a_scan_first(
    demo_repo: Path, url: str, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["--db", url, "check", str(demo_repo)]) == 2
    assert "Run `dt scan` first" in capsys.readouterr().err


def test_check_exit_code_follows_fail_on_break(
    demo_repo: Path, url: str, capsys: pytest.CaptureFixture[str]
) -> None:
    _pin_id(url, demo_repo, capsys)
    argv = ["--db", url, "check", str(demo_repo), "--base", "main"]
    undo = [*argv, "--head", "agent/dependency-cleanup"]
    assert cli.main(undo) == 0  # reports, but doesn't fail the job unless asked
    assert "this PR may undo (UNDO)" in capsys.readouterr().out
    assert cli.main([*undo, "--fail-on-break"]) == 1
    capsys.readouterr()
    # nothing between main and main: no flags, so no failure either
    assert cli.main([*argv, "--head", "main", "--fail-on-break"]) == 0
    assert "(UNDO)" not in capsys.readouterr().out


def test_stale_alone_fails_with_fail_on_break(
    demo_repo: Path, url: str, capsys: pytest.CaptureFixture[str]
) -> None:
    pin = _pin_id(url, demo_repo, capsys)
    assume = ["--db", url, "assume", pin, "botocore is below 1.31", "--repo", str(demo_repo)]
    assert cli.main([*assume, "--check", "dependency:botocore<1.31"]) == 0
    capsys.readouterr()
    argv = ["--db", url, "check", str(demo_repo), "--head", "deps/bump-botocore"]
    assert cli.main([*argv, "--fail-on-break"]) == 1
    assert "this PR makes stale" in capsys.readouterr().out


def test_assumptions_lists_prose_and_checked(
    demo_repo: Path, url: str, capsys: pytest.CaptureFixture[str]
) -> None:
    pin = _pin_id(url, demo_repo, capsys)
    ls = ["--db", url, "assumptions", "--repo", str(demo_repo)]
    assert cli.main(ls) == 0
    assert "No assumptions pinned yet." in capsys.readouterr().out

    assume = ["--db", url, "assume", pin, "--repo", str(demo_repo)]
    assert cli.main([*assume, "payments still talks to S3"]) == 0  # no --check: prose only
    assert cli.main([*assume, "botocore is below 1.31", "--check", "dependency:botocore<1.31"]) == 0
    capsys.readouterr()

    assert cli.main([*ls, "--decision", pin]) == 0
    out = capsys.readouterr().out
    assert "[approved, human] payments still talks to S3" in out
    assert "check: none (prose only)" in out
    assert 'check: dependency {"package": "botocore", "specifier": "<1.31"}' in out
    assert "requirements.txt:3 `urllib3<2`" in out

    assert cli.main([*ls, "--json"]) == 0
    rows = json.loads(capsys.readouterr().out)
    assert [(r["check_type"], r["value"]) for r in rows] == [(None, None), ("dependency", "true")]


def test_open_upper_bound_warns_and_needs_force(
    demo_repo: Path, url: str, capsys: pytest.CaptureFixture[str]
) -> None:
    # requests is declared as `requests>=2.31` in the demo repo: nothing stops a newer install
    pin = _pin_id(url, demo_repo, capsys)
    argv = ["--db", url, "assume", pin, "requests is below 3", "--repo", str(demo_repo)]
    argv += ["--check", "dependency:requests<3"]
    assert cli.main(argv) == 1
    err = capsys.readouterr().err
    assert "warning: requests could install a newer version than <3" in err
    assert "Check is unknown" in err and "Not pinned" in err
    assert cli.main([*argv, "--force"]) == 0
    assert "Pinned anyway (--force)" in capsys.readouterr().err
