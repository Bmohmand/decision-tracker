"""`make eval-compile` (#40): run the LLM assumption compiler live over the demo repo's
decisions and report how many reasons became a check and how many proposed checks held at the
origin commit. Needs ANTHROPIC_API_KEY; the model comes from DT_MODEL. The numbers go in the
final report (#46). Self-graded: we wrote the demo repo too.
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path

from decision_tracker import git, pipeline
from decision_tracker.assumptions.compile import compile_all
from decision_tracker.store import Store

ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    if not os.environ.get("ANTHROPIC_API_KEY"):
        print("ANTHROPIC_API_KEY is not set: nothing to evaluate.", file=sys.stderr)
        return 2
    # ignore_cleanup_errors: on Windows a file still held open would crash the run after the
    # model calls were made, before the report printed
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        repo = Path(tmp) / "demo"
        # Git for Windows' bash, not WSL's (which can't read E:/ paths)
        proc = subprocess.run(
            [git.bash(), (ROOT / "scripts" / "make_demo_repo.sh").as_posix(), repo.as_posix()],
            capture_output=True,
            text=True,
        )
        if proc.returncode != 0:
            print(f"make_demo_repo.sh failed:\n{proc.stderr}", file=sys.stderr)
            return 1
        store = Store(f"sqlite:///{(Path(tmp) / 'eval.db').as_posix()}")
        decisions = pipeline.scan(repo)
        store.upsert_decisions("demo", decisions)
        outcomes = compile_all(store, repo, decisions, "demo", max_calls=len(decisions))
        store.engine.dispose()  # release eval.db so the temp folder can go (Windows)
    sent = [o for o in outcomes if o.status != "skipped"]
    by = Counter(o.status for o in sent)
    proposed = [o for o in sent if o.proposed_check]
    true_at_origin = sum(1 for o in proposed if o.origin_value == "true")
    print(f"model: {os.environ.get('DT_MODEL', 'claude-sonnet-5-5')}")
    print(f"decisions with a reason, sent: {len(sent)}")
    for o in sent:
        stmt = o.assumption.statement if o.assumption else "-"
        print(f"  {o.status:<8} {o.decision_id}  {stmt}  [{o.note}]")

    def pct(a: int, b: int) -> str:
        return f"{100 * a / b:.0f}%" if b else "n/a"

    print(f"compiled to a check: {by['check']}/{len(sent)} ({pct(by['check'], len(sent))})")
    print(f"prose only: {by['prose']}, no reason: {by['none']}, invalid: {by['invalid']}")
    print(f"API errors: {by['error']}")
    print(
        f"well-formed proposed checks true at origin: {true_at_origin}/{len(proposed)} "
        f"({pct(true_at_origin, len(proposed))})"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
