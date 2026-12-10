"""#106: no Python in action.yml may import a module from the checked-out PR.

`python -m X` and `python -` put the current directory first on sys.path, and the Action's
steps run with the PR's merge commit as the working directory. A `pip.py` or `json.py` at the
root of a PR would then run in place of the real module, in steps that hold DATABASE_URL and
the token. Isolated mode (`-I`) leaves the current directory and PYTHON* variables off sys.path.
"""

import json
import re
import subprocess
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]

# a python interpreter at the start of a command: `python`, `python3`, `"$venv/bin/python"`
_PYTHON = re.compile(r'(?:^|[\s;&|(!`\'"])"?(?:[^\s"\'`]*/)?python3?(?:\.\d+)?"?(?=\s)')


def _steps() -> list[dict]:
    return yaml.safe_load((ROOT / "action.yml").read_text())["runs"]["steps"]


def _code_lines(run: str) -> list[str]:
    # shell comments mention python in prose; they don't run it
    return [line for line in run.splitlines() if not line.lstrip().startswith("#")]


def _python_calls() -> list[tuple[str, str]]:
    calls = []
    for step in _steps():
        for line in _code_lines(step.get("run", "")):
            for m in _PYTHON.finditer(line):
                calls.append((step.get("name", step.get("id", "?")), line[m.start() :].strip()))
    return calls


def test_the_pattern_finds_the_known_calls() -> None:
    # guards the guard: a regex that matched nothing would pass every test below
    lines = [line for _, line in _python_calls()]
    assert any("pip install" in line and "ACTION_PATH" in line for line in lines)
    assert any("counts.json" in line for line in lines)
    assert any("-m venv" in line for line in lines)


def test_the_pattern_sees_python_in_backticks_and_quotes() -> None:
    for line in ("x=`python -m pip`", "bash -c 'python -m pip'", 'sh -c "python -m pip"'):
        assert _PYTHON.search(line), line


def test_every_python_call_in_the_action_is_isolated() -> None:
    bad = [
        (step, line)
        for step, line in _python_calls()
        if not re.match(r'"?(?:[^\s"]*/)?python3?(?:\.\d+)?"?\s+-I\b', line)
    ]
    assert bad == [], f"python without -I in action.yml: {bad}"


def test_the_install_step_runs_from_a_neutral_directory() -> None:
    [step] = [s for s in _steps() if s.get("name") == "Install decision-tracker"]
    first = _code_lines(step["run"])[0].strip()
    assert first.startswith('cd "$RUNNER_TEMP"'), first
    # pip runs code from what it installs: no secrets in this step
    assert not {"DATABASE_URL", "GITHUB_TOKEN", "GH_TOKEN"} & set(step.get("env", {}))


def _counts_snippet() -> str:
    [step] = [s for s in _steps() if s.get("name") == "Check the PR"]
    run = step["run"]
    start = run.index("python ")
    end = run.index("\nPY", start) + len("\nPY")
    return run[start:end]


def _run_counts(
    snippet: str, cwd: Path, tmp_path: Path
) -> tuple[subprocess.CompletedProcess[str], Path]:
    out = tmp_path / "dt"
    out.mkdir(exist_ok=True)
    counts = {"undo": 1, "stale": 0, "new": 0, "in_scope": 3}
    (out / "counts.json").write_text(json.dumps(counts))
    gh_output = tmp_path / "gh_output"
    gh_output.write_text("")
    script = snippet.replace('"$out/', f'"{out}/').replace("$GITHUB_OUTPUT", str(gh_output))
    script = script.replace("python ", f"{sys.executable} ", 1)
    res = subprocess.run(["bash", "-c", script], cwd=cwd, capture_output=True, text=True)
    return res, gh_output


def test_the_counts_step_ignores_a_json_py_in_the_checkout(tmp_path: Path) -> None:
    checkout = tmp_path / "checkout"
    checkout.mkdir()
    marker = tmp_path / "pwned"
    (checkout / "json.py").write_text(f"open({str(marker)!r}, 'w').write('ran')\n")

    res, gh_output = _run_counts(_counts_snippet(), checkout, tmp_path)

    assert res.returncode == 0, res.stderr
    assert not marker.exists(), "the PR's json.py ran in a step holding DATABASE_URL"
    assert "undo=1\n" in gh_output.read_text() and "flags=true\n" in gh_output.read_text()


def test_without_isolation_the_json_py_would_run(tmp_path: Path) -> None:
    # the repro behind #106: shows the test above can fail
    checkout = tmp_path / "checkout"
    checkout.mkdir()
    marker = tmp_path / "pwned"
    (checkout / "json.py").write_text(f"open({str(marker)!r}, 'w').write('ran')\n")

    snippet = re.sub(r"^python -I ", "python ", _counts_snippet())
    _run_counts(snippet, checkout, tmp_path)

    assert marker.exists()
