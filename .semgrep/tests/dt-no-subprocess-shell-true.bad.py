# Positive cases for dt-no-subprocess-shell-true.
import subprocess


def log(ref: str) -> str:
    # ruleid: dt-no-subprocess-shell-true
    return subprocess.run(f"git log {ref}", shell=True, capture_output=True, text=True).stdout


def show(ref: str) -> bytes:
    # ruleid: dt-no-subprocess-shell-true
    return subprocess.check_output("git show " + ref, shell=True)


def spawn(cmd: str) -> None:
    # ruleid: dt-no-subprocess-shell-true
    subprocess.Popen(cmd, shell=True)
