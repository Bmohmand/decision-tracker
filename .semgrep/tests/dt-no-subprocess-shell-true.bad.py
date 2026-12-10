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


def other_shells(cmd: str) -> None:
    import asyncio
    import os

    # ruleid: dt-no-subprocess-shell-true
    os.system(cmd)
    # ruleid: dt-no-subprocess-shell-true
    os.popen(cmd)
    # ruleid: dt-no-subprocess-shell-true
    subprocess.getoutput(cmd)
    # ruleid: dt-no-subprocess-shell-true
    subprocess.getstatusoutput(cmd)
    # ruleid: dt-no-subprocess-shell-true
    asyncio.create_subprocess_shell(cmd)


def truthy_shell(cmd: str, use_shell: bool) -> None:
    # ruleid: dt-no-subprocess-shell-true
    subprocess.Popen(cmd, shell=1)
    # ruleid: dt-no-subprocess-shell-true
    subprocess.call(cmd, shell="yes")
    # ruleid: dt-no-subprocess-shell-true
    subprocess.run(cmd, shell=use_shell)
