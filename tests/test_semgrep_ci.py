"""The semgrep CI job (spec 05 section 5): pinned version, registry exit-code handling.

`.semgrep/registry.sh` is run against a stub `semgrep` (via $SEMGREP) that exits with a given
code and stderr, so no network and no real Semgrep are needed.
"""

import os
import stat
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
PIN = 'pip install "semgrep==1.188.0"'


def _semgrep_steps() -> list[dict]:
    wf = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text())
    return wf["jobs"]["semgrep"]["steps"]


def test_semgrep_is_pinned_to_one_version_in_ci_and_readme() -> None:
    runs = [s.get("run", "") for s in _semgrep_steps()]
    assert PIN in runs
    assert PIN in (ROOT / ".semgrep/README.md").read_text()


def test_the_registry_step_runs_the_script() -> None:
    [step] = [s for s in _semgrep_steps() if s.get("name", "").startswith("Registry rulesets")]
    assert step["run"].strip() == "bash .semgrep/registry.sh"


def _run_registry(tmp_path: Path, code: int, stderr: str) -> subprocess.CompletedProcess[str]:
    stub = tmp_path / "semgrep"
    stub.write_text(f"#!/usr/bin/env bash\nprintf '%s\\n' {stderr!r} >&2\nexit {code}\n")
    stub.chmod(stub.stat().st_mode | stat.S_IXUSR)
    return subprocess.run(
        ["bash", str(ROOT / ".semgrep/registry.sh")],
        env={**os.environ, "SEMGREP": str(stub)},
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.mark.parametrize(
    ("code", "stderr", "want_exit", "want_annotation"),
    [
        (0, "", 0, None),
        (1, "1 blocking finding", 1, None),
        # registry unreachable: seen as exit 2 behind a proxy, exit 7 when a ruleset can't load
        (
            2,
            "requests.exceptions.ProxyError: HTTPSConnectionPool(host='semgrep.dev')",
            0,
            "::warning::",
        ),
        (
            7,
            "Failed to download configuration from https://semgrep.dev/c/p/python",
            0,
            "::warning::",
        ),
        (2, "requests.exceptions.ConnectionError: Max retries exceeded", 0, "::warning::"),
        # exit 2 is also Semgrep's general fatal error: never hidden as an outage
        (2, "Fatal error: unknown option --severity", 1, "::error::"),
        (7, "Invalid rule schema", 1, "::error::"),
        (3, "", 1, "::error::"),
    ],
)
def test_registry_exit_codes(
    tmp_path: Path, code: int, stderr: str, want_exit: int, want_annotation: str | None
) -> None:
    proc = _run_registry(tmp_path, code, stderr)
    assert proc.returncode == want_exit, proc.stdout + proc.stderr
    if want_annotation:
        assert want_annotation in proc.stdout
    else:
        assert "::warning::" not in proc.stdout and "::error::" not in proc.stdout
    # semgrep's own log stays visible in the CI output
    if stderr:
        assert stderr in proc.stderr
