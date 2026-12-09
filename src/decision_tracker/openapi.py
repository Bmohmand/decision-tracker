"""Writes the frozen API contract to docs/api/openapi.json (#33). `make openapi` runs this;
tests/test_openapi.py fails when the API and the file disagree."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

from decision_tracker.api import app

PATH = Path(__file__).resolve().parents[2] / "docs" / "api" / "openapi.json"


def schema() -> dict[str, Any]:
    return app.openapi()


def render() -> str:
    return json.dumps(schema(), indent=2) + "\n"


def main() -> int:
    PATH.parent.mkdir(parents=True, exist_ok=True)
    PATH.write_text(render(), encoding="utf-8", newline="\n")
    print(f"wrote {PATH}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
