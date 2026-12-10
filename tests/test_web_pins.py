"""Decision 0011: the dashboard's sign-in library is pinned to one exact version."""

import json
from pathlib import Path

WEB = Path(__file__).resolve().parents[1] / "web"
NEXT_AUTH = "5.0.0-beta.32"


def test_next_auth_is_pinned_exactly() -> None:
    spec = json.loads((WEB / "package.json").read_text())["dependencies"]["next-auth"]
    assert spec == NEXT_AUTH, f"next-auth must stay pinned to {NEXT_AUTH} (decision 0011)"


def test_the_lockfile_installs_that_version_and_its_core() -> None:
    packages = json.loads((WEB / "package-lock.json").read_text())["packages"]
    assert packages[""]["dependencies"]["next-auth"] == NEXT_AUTH
    lock = packages["node_modules/next-auth"]
    assert lock["version"] == NEXT_AUTH
    # next-auth pins its core exactly; the lockfile must install that same version
    core = lock["dependencies"]["@auth/core"]
    assert core[0].isdigit(), core
    assert packages["node_modules/@auth/core"]["version"] == core
