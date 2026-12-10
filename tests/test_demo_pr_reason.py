"""Spec 04: `make demo` shows a `PR #N` reason through the recorded fake GitHub."""

import importlib.util
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _script():
    spec = importlib.util.spec_from_file_location(
        "demo_pr_reason", ROOT / "scripts/demo_pr_reason.py"
    )
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_the_demo_bump_gets_its_reason_from_the_pr(demo_repo: Path) -> None:
    reason, source = _script().bump_reason(demo_repo)
    assert source == "PR #2"
    assert "S3 checksum" in reason


def test_make_demo_prints_the_pr_reason() -> None:
    text = (ROOT / "Makefile").read_text()
    demo = text[text.index("\ndemo:") :].split("\n\n", 1)[0]
    assert "scripts/demo_pr_reason.py" in demo


def test_the_script_runs(demo_repo: Path) -> None:
    out = subprocess.run(
        [sys.executable, str(ROOT / "scripts/demo_pr_reason.py"), str(demo_repo)],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    assert "_(PR #2)_" in out
