"""Replay benchmark (issue #42): run the tool over a real repo's history and compare what it
would have flagged with what actually happened to each version pin.

    python scripts/bench/replay.py path/to/clone --name owner/repo --json out.json

With `--github` (spec 04, slice 04-5) the reason finder also reads the PR behind each pin and
the issues it closes, through `github.RestClient` (token from GITHUB_TOKEN or GH_TOKEN, call
budget from DT_GITHUB_MAX; the flag turns DT_PR_REASONS on for its own run). Each pin's reason
is then found twice, without and with GitHub, so one run reports both. Off by default: without
the flag nothing touches the network.

    python scripts/bench/replay.py --sample 30 --seed 91 --sample-from a.json b.json c.json

draws the PR- and issue-sourced reasons for the hand check from finished `--github` runs.

Walks the first-parent history of HEAD, oldest first, stopping at every commit that touches a
dependency file the pin detector reads (`requirements*.txt`, `pyproject.toml`, `setup.cfg`).
Nothing is checked out: files are read with `git show`.

Ground truth, from history alone: what later happened to each pin (see `classify`).
The tool's side, using the same code the PR check uses:
  - reason: `reasons.find_reason` at the commit that introduced the pin (no LLM)
  - UNDO:   `checks.build_check`, kept only if it passes at that commit, evaluated at each change
  - STALE:  needs assumptions, and on a repo nobody has run `dt assume` on there are none.
            So the benchmark uses a stand-in, `baseline_assumption`: if a pin's recorded reason
            names another declared package, assume that package's declared range stays what it
            was. It is plain code and deliberately naive. The LLM assumption compiler (#40) should
            replace it here and beat it.
"""

from __future__ import annotations

import argparse
import json
import os
import random
import re
import subprocess
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from packaging.specifiers import SpecifierSet
from packaging.utils import canonicalize_name

from decision_tracker import assumption_checks as ac
from decision_tracker import checks, reasons
from decision_tracker import github as gh
from decision_tracker.detectors import detect_version_pins
from decision_tracker.models import Check, Decision

PATHSPECS = [":(glob)**/requirements*.txt", ":(glob)**/pyproject.toml", ":(glob)**/setup.cfg"]
# what counts as "the pin was given up" (the issue's "removed or loosened"). "dropped" (the
# package left the file) is a removal, so it counts on both sides: recall and precision.
GIVEN_UP = ("loosened", "cap_raised", "unpinned", "dropped")
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
# a commit subject that says a version moved, not why the pin exists (dependabot and friends).
# Whole words only, and not "pin": "Pin urllib3<2: botocore 1.29 breaks..." is a real reason,
# and so are "Pinning numpy until..." and "Updated the cap because...".
_ROUTINE = re.compile(r"^\W*(?:(?:bump|update|upgrade)\b|build\(deps\)|chore\(deps\))", re.I)


def is_routine(reason: str | None) -> bool:
    return bool(reason) and bool(_ROUTINE.match(reason.splitlines()[0]))


THREAD_KINDS = ("PR", "PR review", "issue")


def source_kind(source: str | None) -> str:
    """Where a reason came from: none, inline, commit, PR, PR review or issue."""
    source = source or "none"
    if source.startswith("issue #"):
        return "issue"
    if source.startswith("PR #"):
        return "PR review" if source.endswith(" review") else "PR"
    return source.split()[0]


def _real(d: Decision) -> bool:
    return bool(d.reason) and not is_routine(d.reason)


class Recorder:
    """Passes lookups through to a GitHub client and counts them, so the replay can tell which
    pins needed GitHub at all and which of those got an answer."""

    def __init__(self, inner: gh.GitHub) -> None:
        self.inner = inner
        self.lookups = 0

    @property
    def available(self) -> bool:
        return self.inner.available

    @property
    def repo(self) -> str:
        return self.inner.repo

    @property
    def stopped(self) -> str | None:
        return self.inner.stopped

    @property
    def unanswered(self) -> int:
        return self.inner.unanswered

    def pulls_for_commit(self, sha: str) -> list[gh.Json]:
        self.lookups += 1
        return self.inner.pulls_for_commit(sha)

    def review_comments(self, number: int) -> list[gh.Json]:
        self.lookups += 1
        return self.inner.review_comments(number)

    def issue_comments(self, number: int) -> list[gh.Json]:
        self.lookups += 1
        return self.inner.issue_comments(number)

    def issue(self, number: int) -> gh.Json | None:
        self.lookups += 1
        return self.inner.issue(number)


def _git(repo: Path, *args: str, check: bool = False) -> str:
    proc = subprocess.run(
        ["git", "-C", str(repo), *args], capture_output=True, text=True, errors="replace"
    )
    if check and proc.returncode != 0:
        raise SystemExit(f"git {' '.join(args)} failed in {repo}: {proc.stderr.strip()}")
    return proc.stdout if proc.returncode == 0 else ""


def _show(repo: Path, rev: str, path: str) -> str | None:
    proc = subprocess.run(
        ["git", "-C", str(repo), "show", f"{rev}:{path}"],
        capture_output=True,
        text=True,
        errors="replace",
    )
    return proc.stdout if proc.returncode == 0 else None


# --- ground truth ---------------------------------------------------------------------


def _le(a: ac.Bound | None, b: ac.Bound | None, *, upper: bool) -> bool:
    """a <= b for bounds, where None is infinite (an upper None is +inf, a lower None -inf)."""
    if a is None or b is None:
        return (b is None) if upper else (a is None)
    if a[0] != b[0]:
        return a[0] < b[0]
    # same version: for upper bounds exclusive < inclusive, for lower bounds inclusive < exclusive
    return (not a[1] or b[1]) if upper else (a[1] or not b[1])


def classify(old: str, new: str) -> str:
    """What a change of specifier did to a pin.

    bump        exact pin to a different exact pin (routine upgrade)
    tightened   the new range is inside the old one
    loosened    the old range is inside the new one (a cap raised or removed, a pin relaxed)
    cap_raised  the old range had an upper bound and the new one allows versions above it,
                without containing the old range (`<2` to `==2.2.3`)
    other       anything else (a lower range, a different lower bound, ...)
    """
    olo, ohi = ac._range(SpecifierSet(old))
    nlo, nhi = ac._range(SpecifierSet(new))
    old_exact = olo is not None and olo == ohi
    new_exact = nlo is not None and nlo == nhi
    if old_exact and new_exact:
        return "bump"
    new_in_old = _le(olo, nlo, upper=False) and _le(nhi, ohi, upper=True)
    old_in_new = _le(nlo, olo, upper=False) and _le(ohi, nhi, upper=True)
    if old_in_new and not new_in_old:
        return "loosened"
    if new_in_old and not old_in_new:
        return "tightened"
    if ohi is not None and not _le(nhi, ohi, upper=True):
        return "cap_raised"
    return "other"


# --- the tool's side ------------------------------------------------------------------


@dataclass
class Pin:
    path: str
    package: str
    spec: str
    decision: Decision
    born: int  # index in the first-parent history
    born_commit: str
    check: Check | None
    assumption: dict[str, str] | None = None  # baseline: {"package":, "specifier":}
    holds: bool = True  # last evaluation of the assumption was true (unknown counts as not)
    stale_at: list[int] = field(default_factory=list)
    changed_at: list[int] = field(default_factory=list)  # history indexes where it changed
    given_up_at: list[int] = field(default_factory=list)
    # only in a run with GitHub: the reason found without it, and whether every lookup this
    # pin needed was answered (None: it needed none)
    before: Decision | None = None
    answered: bool | None = None


def _pins(path: str, text: str | None) -> dict[str, tuple[Decision, str]]:
    out: dict[str, tuple[Decision, str]] = {}
    for d in detect_version_pins(path, text or ""):
        req = checks._parse_req(d.snippet)
        if req is not None and str(req.specifier):
            out.setdefault(canonicalize_name(req.name), (d, str(req.specifier)))
    return out


def _declared_names(files: dict[str, str]) -> set[str]:
    """Every package the dependency files mention, pinned or not."""
    names: set[str] = set()
    for path, text in files.items():
        quoted = not path.endswith(".txt")
        for line in text.splitlines():
            line = line.split("#", 1)[0].strip()
            if quoted:
                m = re.search(
                    r"""["']([A-Za-z0-9][A-Za-z0-9._-]*)\s*(?:\[[^\]]*\])?\s*[<>=!~;"']""", line
                )
            else:
                m = None if line.startswith("-") else _NAME.match(line)
            if m:
                names.add(canonicalize_name(m.group(1) if quoted else m.group(0)))
    return names


def _still_listed(package: str, text: str | None) -> bool:
    return package in _declared_names({"requirements.txt": text or ""}) or package in (
        _declared_names({"pyproject.toml": text or ""})
    )


def baseline_assumption(pin: Pin, names: set[str], files: dict[str, str]) -> dict[str, str] | None:
    """The stand-in for a human's `dt assume`: the reason names another declared package, so
    assume that package's declared range doesn't change. Kept only if true right now."""
    reason = (pin.decision.reason or "").lower()
    if not reason:
        return None
    tree = ac.MemoryTree(files)
    for other in sorted(names - {pin.package}):
        # whole-word match; short names ("six", "py") match too many ordinary words
        if len(other) < 4 or not re.search(rf"(?<![\w-]){re.escape(other)}(?![\w-])", reason):
            continue
        declared = SpecifierSet()
        for _, req in ac._declared(other, tree):
            declared &= req.specifier
        if not str(declared):
            continue
        params = {"package": other, "specifier": str(declared)}
        if ac.evaluate(ac.CheckKind.DEPENDENCY, params, tree).value is ac.Truth.TRUE:
            return params
    return None


# --- replay ---------------------------------------------------------------------------


def replay(
    repo: Path,
    window: int = 50,
    max_commits: int | None = None,
    github: gh.GitHub | None = None,
) -> dict[str, Any]:
    recorder = Recorder(github) if github else None
    history = _git(repo, "rev-list", "--first-parent", "--reverse", "HEAD", check=True).split()
    index = {sha: i for i, sha in enumerate(history)}
    touching = _git(
        repo, "rev-list", "--first-parent", "--reverse", "HEAD", "--", *PATHSPECS
    ).split()
    if max_commits:
        touching = touching[:max_commits]

    files: dict[str, str] = {}  # dependency files at the current commit
    live: dict[tuple[str, str], Pin] = {}
    all_pins: list[Pin] = []
    events: list[dict[str, Any]] = []
    stale_flags: list[dict[str, Any]] = []

    for sha in touching:
        i = index[sha]
        parent = history[i - 1] if i else None
        if parent:
            # -z: without it git quotes non-ASCII paths, `git show` then fails, and the file
            # looks deleted
            out = _git(repo, "diff", "--name-only", "-z", parent, sha, "--", *PATHSPECS)
        else:
            out = _git(repo, "ls-tree", "-r", "-z", "--name-only", sha, "--", *PATHSPECS)
        changed = out.split("\0")
        changed = [p for p in changed if p]
        before_names = _declared_names(files)
        old_text = {p: files.get(p) for p in changed}
        for p in changed:
            text = _show(repo, sha, p)
            if text is None:
                files.pop(p, None)
            else:
                files[p] = text
        pinned_now = {(p, pkg) for p, text in files.items() for pkg in _pins(p, text)}
        pinned_before = set(live)

        born: list[Pin] = []
        for p in changed:
            old, new = _pins(p, old_text[p]), _pins(p, files.get(p))
            for pkg in sorted(old.keys() | new.keys()):
                pin = live.get((p, pkg))
                if pkg in old and pkg in new and old[pkg][1] == new[pkg][1]:
                    if pin:  # same pin, maybe on a new line
                        pin.decision.line = new[pkg][0].line
                    continue
                if pkg in old and pin:
                    if pkg in new:
                        what = classify(old[pkg][1], new[pkg][1])
                    elif _still_listed(pkg, files.get(p)):
                        what = "unpinned"
                    elif any(q != p and k == pkg for q, k in pinned_now - pinned_before):
                        what = "moved"
                    else:
                        what = "dropped"
                    undo = bool(pin.check) and not checks.evaluate(pin.check, files.get(p)).passed
                    events.append(
                        {
                            "commit": sha,
                            "index": i,
                            "path": p,
                            "package": pkg,
                            "from": old[pkg][1],
                            "to": new[pkg][1] if pkg in new else None,
                            "what": what,
                            "undo_flag": undo,
                            "had_reason": bool(pin.decision.reason),
                            "had_real_reason": bool(pin.decision.reason)
                            and not is_routine(pin.decision.reason),
                            "had_assumption": pin.assumption is not None,
                            "stale_before": bool(pin.stale_at),
                            "pin_age_commits": i - pin.born,
                        }
                    )
                    pin.changed_at.append(i)
                    if what in GIVEN_UP:
                        pin.given_up_at.append(i)
                    del live[(p, pkg)]
                if pkg in new:
                    d, spec = new[pkg]
                    before, answered = None, None
                    if recorder:
                        before = reasons.find_reason(repo, d.model_copy(), files[p], rev=sha)
                        asked, missed = recorder.lookups, recorder.unanswered
                        reasons.find_reason(repo, d, files[p], rev=sha, github=recorder)
                        if recorder.lookups > asked:
                            answered = recorder.unanswered == missed and recorder.available
                    else:
                        reasons.find_reason(repo, d, files[p], rev=sha)
                    check = checks.build_check(d)
                    if check and not checks.evaluate(check, files[p]).passed:
                        check = None  # hard rule 4: must pass where the decision was made
                    pin = Pin(p, pkg, spec, d, i, sha, check, before=before, answered=answered)
                    live[(p, pkg)] = pin
                    all_pins.append(pin)
                    born.append(pin)

        # assumptions: evaluate the ones we have, then try to attach new ones
        names = _declared_names(files)
        tree = ac.MemoryTree(files)
        for pin in live.values():
            if pin.assumption is None or pin in born:
                continue
            value = ac.evaluate(ac.CheckKind.DEPENDENCY, pin.assumption, tree).value
            if pin.holds and value is ac.Truth.FALSE:  # true -> false: STALE
                pin.stale_at.append(i)
                stale_flags.append(
                    {
                        "commit": sha,
                        "index": i,
                        "pin": f"{pin.path}: {pin.decision.snippet}",
                        "_pin": pin,
                        "assumed": f"{pin.assumption['package']}{pin.assumption['specifier']}",
                        "reason": (pin.decision.reason or "").splitlines()[0][:160],
                    }
                )
            # like pipeline.stale_assumptions: only true -> false flags; unknown in between
            # resets it, so true -> unknown -> false is not a flag
            pin.holds = value is ac.Truth.TRUE
        newly_named = names - before_names
        for pin in live.values():
            if pin.assumption is None and (pin in born or newly_named):
                pin.assumption = baseline_assumption(pin, names, files)

    return score(all_pins, events, stale_flags, len(history), len(touching), window)


def score(
    all_pins: list[Pin],
    events: list[dict[str, Any]],
    stale_flags: list[dict[str, Any]],
    commits: int,
    touching: int,
    window: int,
) -> dict[str, Any]:
    """The numbers in docs/bench/results.md, from what `replay` recorded.

    UNDO recall: given-up changes that the pin's UNDO check flagged. The check compares the
    specifier, so this is close to 100% by construction; it tests the detector-to-check
    plumbing, and the interesting UNDO number is how many flags are routine bumps.
    STALE: a flag is scored against the `window` commits after it. A flag closer than that to
    the end of history can't come true inside its window yet, so it is counted apart
    (`stale_flags_too_recent`) and left out of both precision numbers.
    """
    n = len(all_pins)
    given_up = [e for e in events if e["what"] in GIVEN_UP]
    by_what = Counter(e["what"] for e in events)
    undo_by_what = Counter(e["what"] for e in events if e["undo_flag"])
    last = commits - 1
    scored: list[dict[str, Any]] = []
    for f in stale_flags:
        pin = f.pop("_pin")
        later = [j for j in pin.changed_at if 0 <= j - f["index"] <= window]
        gone = [j for j in pin.given_up_at if 0 <= j - f["index"] <= window]
        f["pin_given_up_within_window"] = bool(gone)
        f["pin_changed_within_window"] = bool(later)
        f["commits_until_change"] = (later[0] - f["index"]) if later else None
        f["too_recent"] = f["index"] + window > last and not later
        if not f["too_recent"]:
            scored.append(f)
    hits = sum(1 for f in scored if f["pin_changed_within_window"])
    strict_hits = sum(1 for f in scored if f["pin_given_up_within_window"])
    with_reason = sum(1 for p in all_pins if p.decision.reason)
    real = sum(1 for p in all_pins if _real(p.decision))

    def pct(a: int, b: int) -> float | None:
        return round(100 * a / b, 1) if b else None

    return {
        "commits": commits,
        "commits_touching_dependency_files": touching,
        # every version of a pin is a pin here (a re-pin after a bump is a new decision);
        # distinct_pins counts (file, package) once
        "pins": n,
        "distinct_pins": len({(p.path, p.package) for p in all_pins}),
        "pins_with_reason": with_reason,
        "reason_pct": pct(with_reason, n),
        "reason_sources": dict(Counter(source_kind(p.decision.reason_source) for p in all_pins)),
        "pins_with_real_reason": real,
        "real_reason_pct": pct(real, n),
        "pins_with_check": sum(1 for p in all_pins if p.check),
        "check_pct": pct(sum(1 for p in all_pins if p.check), n),
        "pins_with_baseline_assumption": sum(1 for p in all_pins if p.assumption),
        "changes": dict(by_what),
        "undo_flags": dict(undo_by_what),
        "given_up": len(given_up),
        "given_up_with_undo_flag": sum(1 for e in given_up if e["undo_flag"]),
        "undo_recall_pct": pct(sum(1 for e in given_up if e["undo_flag"]), len(given_up)),
        "undo_flags_total": sum(undo_by_what.values()),
        "undo_flags_on_bumps_pct": pct(undo_by_what["bump"], sum(undo_by_what.values())),
        "given_up_with_reason": sum(1 for e in given_up if e["had_reason"]),
        "given_up_with_stale_before": sum(1 for e in given_up if e["stale_before"]),
        "stale_recall_pct": pct(sum(1 for e in given_up if e["stale_before"]), len(given_up)),
        "stale_flags": len(stale_flags),
        "stale_flags_too_recent": len(stale_flags) - len(scored),
        "stale_flags_followed_by_change": hits,
        "stale_precision_pct": pct(hits, len(scored)),
        "stale_flags_followed_by_give_up": strict_hits,
        "stale_strict_precision_pct": pct(strict_hits, len(scored)),
        "undo_flags_on_moves": undo_by_what["moved"],
        "window": window,
        "stale_flag_list": stale_flags,
        "given_up_list": given_up,
        **github_score(all_pins),
    }


def github_score(all_pins: list[Pin]) -> dict[str, Any]:
    """Before and after for a run with GitHub (spec 04, "Measuring it"); empty without one.

    "Before" is the reason the same code finds without GitHub, at the same commit. A pin
    *needed a lookup* when the reason finder asked GitHub about it (no inline comment, and no
    commit message that says more than a bump). It is *answered* when every one of its lookups
    got an answer from GitHub; the rest hit the call budget or a rate limit and keep the reason
    they had, so they hold the "after" numbers down.
    """
    pins = [(p, p.before) for p in all_pins if p.before is not None]
    if not pins:
        return {}
    n = len(pins)
    needed = [p for p, _ in pins if p.answered is not None]
    from_thread = [p for p, _ in pins if source_kind(p.decision.reason_source) in THREAD_KINDS]
    real_before = sum(1 for _, b in pins if _real(b))
    return {
        "before": {
            "pins_with_reason": sum(1 for _, b in pins if b.reason),
            "pins_with_real_reason": real_before,
            "real_reason_pct": round(100 * real_before / n, 1),
            "reason_sources": dict(Counter(source_kind(b.reason_source) for _, b in pins)),
        },
        "pins_needing_lookup": len(needed),
        "pins_lookup_answered": sum(1 for p in needed if p.answered),
        # what the thread source replaced: nothing, or a commit message that was only a bump
        "thread_reasons_replacing": dict(
            Counter(source_kind(p.before.reason_source if p.before else None) for p in from_thread)
        ),
        "thread_reasons_real": sum(1 for p in from_thread if _real(p.decision)),
        "thread_reason_list": [
            {
                "path": p.path,
                "pin": p.decision.snippet,
                "born_commit": p.born_commit,
                "source": p.decision.reason_source,
                "reason": p.decision.reason,
            }
            for p in from_thread
        ],
    }


def draw_sample(results: list[dict[str, Any]], n: int, seed: int) -> list[dict[str, Any]]:
    """`n` PR- and issue-sourced reasons for the hand check, drawn with a fixed seed from the
    runs' `thread_reason_list`s. The pool is put in a fixed order first, so the same runs and
    seed give the same rows."""
    pool = [{"repo": r["repo"], **row} for r in results for row in r.get("thread_reason_list", [])]
    pool.sort(key=lambda row: (row["repo"], row["born_commit"], row["path"], row["pin"]))
    return random.Random(seed).sample(pool, min(n, len(pool)))


def main() -> None:
    os.environ.pop("ANTHROPIC_API_KEY", None)  # deterministic: no LLM pass in the reason finder
    ap = argparse.ArgumentParser(description=(__doc__ or "Replay benchmark").splitlines()[0])
    ap.add_argument("repo", type=Path, nargs="?")
    ap.add_argument("--name", default=None)
    ap.add_argument("--window", type=int, default=50, help="commits a STALE flag has to come true")
    ap.add_argument("--max-commits", type=int, default=None)
    ap.add_argument("--json", type=Path, default=None)
    ap.add_argument("--github", action="store_true", help="also read PRs and issues")
    ap.add_argument("--sample-from", type=Path, nargs="+", default=None, metavar="JSON")
    ap.add_argument("--sample", type=int, default=30)
    ap.add_argument("--seed", type=int, default=0)
    args = ap.parse_args()
    if args.sample_from:
        runs = [json.loads(path.read_text()) for path in args.sample_from]
        print(json.dumps(draw_sample(runs, args.sample, args.seed), indent=2))
        return
    if args.repo is None:
        ap.error("give the path of a clone")
    client = None
    if args.github:
        env = {**os.environ, "DT_PR_REASONS": "1"}
        if args.name:
            env["DT_REPO_ID"] = args.name
        client = gh.client_from_env(args.repo, env)
        if client is None:
            raise SystemExit("--github needs GITHUB_TOKEN or GH_TOKEN, and --name owner/repo")
    result = {
        "repo": args.name or args.repo.name,
        **replay(args.repo, args.window, args.max_commits, client),
    }
    result["head"] = _git(args.repo, "rev-parse", "--short", "HEAD").strip()
    if client:
        result["github_calls"] = client.calls
        result["github_stopped"] = client.stopped
    if args.json:
        args.json.write_text(json.dumps(result, indent=2))
    lists = ("stale_flag_list", "given_up_list", "thread_reason_list")
    print(json.dumps({k: v for k, v in result.items() if k not in lists}, indent=2))


if __name__ == "__main__":
    main()
