# Negative cases for dt-no-subprocess-shell-true.
import subprocess


def log(ref: str) -> str:
    # ok: dt-no-subprocess-shell-true
    return subprocess.run(["git", "log", ref], capture_output=True, text=True).stdout


def show(ref: str) -> bytes:
    # ok: dt-no-subprocess-shell-true
    return subprocess.check_output(["git", "show", ref], shell=False)
