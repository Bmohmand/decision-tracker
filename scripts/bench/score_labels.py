"""Score dt's reasons and origins against a hand-labelled set of decisions from one repo.

    python scripts/bench/score_labels.py path/to/clone labels.json

The labels file is kept outside this repo: it can come from a private repo, and nothing from it
is printed but counts and, with --show, the labelled snippets. Its shape:

    {"head": "<sha the labels were made at>",
     "decisions": [{"path": ..., "line": ..., "snippet": ...,
                    "expected_reason": "<text>" or null,   # null: no correct source exists
                    "origin_follow_moves": "<sha prefix>"}, ...]}

For each labelled decision, dt's reason finder runs at that sha (no LLM, no GitHub) and its
reason is compared with the expected one (whitespace-normalised, exact). A null expected
reason is right only when dt gives none: no reason beats a wrong one (hard rule 5). The origin
dt blames is compared with the commit that really added the line, following moves (#135).
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

from decision_tracker import git, reasons
from decision_tracker.detectors import detect_text


def _norm(text: str | None) -> str | None:
    return " ".join(text.split()) if text else None


def score(repo: Path, labels: dict) -> tuple[Counter[str], list[tuple[str, str]]]:
    head = labels["head"]
    counts: Counter[str] = Counter()
    rows: list[tuple[str, str]] = []
    for item in labels["decisions"]:
        text = git.show_file(repo, head, item["path"]) or ""
        found = [d for d in detect_text(item["path"], text) if d.snippet == item["snippet"]]
        if not found:
            counts["not detected"] += 1
            rows.append(("not detected", item["snippet"]))
            continue
        d = reasons.find_reason(repo, found[0], text, rev=head)
        got, want = _norm(d.reason), _norm(item.get("expected_reason"))
        if got == want:
            verdict = "right" if want else "right (none)"
        elif want is None:
            verdict = "wrong (should be none)"
        elif got is None:
            verdict = "missing"
        else:
            verdict = "wrong"
        counts[verdict] += 1
        origin = item.get("origin_follow_moves")
        if origin and d.commit:
            counts["origin right" if d.commit.startswith(origin) else "origin wrong"] += 1
        rows.append((verdict, item["snippet"]))
    return counts, rows


def main() -> None:
    ap = argparse.ArgumentParser(description="Score dt against hand-labelled decisions.")
    ap.add_argument("repo", type=Path)
    ap.add_argument("labels", type=Path)
    ap.add_argument("--show", action="store_true", help="list each decision with its verdict")
    args = ap.parse_args()
    counts, rows = score(args.repo, json.loads(args.labels.read_text()))
    if args.show:
        for verdict, snippet in rows:
            print(f"{verdict:24} {snippet[:70]}")
    total = sum(n for k, n in counts.items() if not k.startswith("origin"))
    print(f"{total} labelled decisions")
    for key in ("right", "right (none)", "wrong", "wrong (should be none)", "missing"):
        print(f"  {key:24} {counts[key]}")
    if counts["not detected"]:
        print(f"  {'not detected':24} {counts['not detected']}")
    print(f"origin: {counts['origin right']} right, {counts['origin wrong']} wrong")
    sys.exit(0)


if __name__ == "__main__":
    main()
