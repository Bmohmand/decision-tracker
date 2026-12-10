# Negative cases for dt-no-subprocess-shell-true.
import subprocess


def log(ref: str) -> str:
    # ok: dt-no-subprocess-shell-true
    return subprocess.run(["git", "log", ref], capture_output=True, text=True).stdout


def show(ref: str) -> bytes:
    # ok: dt-no-subprocess-shell-true
    return subprocess.check_output(["git", "show", ref], shell=False)


def no_shell(ref: str) -> None:
    import asyncio
    import os

    # ok: dt-no-subprocess-shell-true
    os.path.exists(ref)
    # ok: dt-no-subprocess-shell-true
    asyncio.create_subprocess_exec("git", "show", ref)


def falsy_shell(ref: str) -> None:
    # ok: dt-no-subprocess-shell-true
    subprocess.run(["git", "show", ref], shell=0)
    # ok: dt-no-subprocess-shell-true
    subprocess.run(["git", "show", ref], shell=None)
