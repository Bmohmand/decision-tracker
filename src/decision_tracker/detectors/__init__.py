"""Deterministic detectors. No LLM calls here, so a scan is repeatable.

Each detector takes (path, text) and yields Decisions with kind, line and snippet set.
Reasons and checks are filled in later by the reason finder and check builder.
"""

from __future__ import annotations

import ast
import io
import re
import sys
import tokenize
from collections.abc import Callable, Iterable, Iterator
from pathlib import Path

from decision_tracker import git
from decision_tracker.models import Decision, DecisionKind, Level

Detector = Callable[[str, str], Iterator[Decision]]

SKIP_DIRS = {
    ".git",
    ".venv",
    "venv",
    "node_modules",
    "__pycache__",
    ".mypy_cache",
    "dist",
    "build",
}
TEXT_SUFFIXES = {
    ".py",
    ".txt",
    ".toml",
    ".cfg",
    ".ini",
    ".js",
    ".ts",
    ".tsx",
    ".jsx",
    ".yml",
    ".yaml",
}

# --- version pins -----------------------------------------------------------

# A pin is a requirement that holds a version back: an exact version or an upper bound
# somewhere in its specifier. `name>=1` alone is a floor, not a pin. The cap can come after a
# floor (`name>=1,<2`), which is how most hand-written caps look. An exclusion (`!=1.5`) counts
# too: someone ruled a release out on purpose. Same rule for both file styles (HOLDS_BACK).
# _SPEC ends on a non-space character instead of a lazy `+?` before `\s*`: the lazy form
# backtracked quadratically on long runs of spaces (a 50k-char line took 20+ s).
_SPEC = r"((?:==|<=|>=|<|>|~=|!=)[^#;\"']*[^#;\"'\s])"
HOLDS_BACK = re.compile(r"==|~=|!=|<=?")
# requirements.txt style: name==1.2, name<2, name~=1.4, name>=1,<2
_REQ_LINE = re.compile(r"^\s*([A-Za-z0-9_.\-\[\]]+)\s*" + _SPEC + r"\s*(?:#.*)?$")
# pyproject / setup.cfg style: "name<2", "name==1.2", "name>=1,<2"
_QUOTED_REQ = re.compile(r"""["']([A-Za-z0-9_.\-\[\]]+)\s*""" + _SPEC + r"""\s*["']""")


def _mk(kind: DecisionKind, path: str, lineno: int, line: str) -> Decision:
    snippet = line.strip()
    return Decision(
        id=Decision.make_id(kind, path, snippet),
        kind=kind,
        path=path,
        line=lineno,
        snippet=snippet,
    )


def pinned_names(line: str) -> set[str]:
    """The package names a line pins, by the same grammar as `detect_version_pins`: the whole
    line is a requirement (`name>=1,<2`) or it holds quoted ones (`"name<2",`). Lowercase."""
    m = _REQ_LINE.match(line)
    if m:
        return {m.group(1).lower()}
    return {q.group(1).lower() for q in _QUOTED_REQ.finditer(line)}


def detect_version_pins(path: str, text: str) -> Iterator[Decision]:
    name = Path(path).name
    if name.startswith("requirements") and name.endswith(".txt"):
        for i, line in enumerate(text.splitlines(), 1):
            if line.strip().startswith(("#", "-")):
                continue
            m = _REQ_LINE.match(line)
            if m and HOLDS_BACK.search(m.group(2)):
                yield _mk(DecisionKind.VERSION_PIN, path, i, line)
    elif name in {"pyproject.toml", "setup.cfg"}:
        for i, line in enumerate(text.splitlines(), 1):
            if any(HOLDS_BACK.search(m.group(2)) for m in _QUOTED_REQ.finditer(line)):
                yield _mk(DecisionKind.VERSION_PIN, path, i, line)


# --- lint / type suppressions ----------------------------------------------

_SUPPRESS = re.compile(
    r"#\s*noqa\b|#\s*type:\s*ignore|#\s*pyright:\s*ignore|#\s*pylint:\s*disable"
    r"|eslint-disable|@ts-ignore|@ts-expect-error|#\s*nosec\b|#\s*nosemgrep"
)


def detect_suppressions(path: str, text: str) -> Iterator[Decision]:
    for i, line in enumerate(text.splitlines(), 1):
        if _SUPPRESS.search(line):
            yield _mk(DecisionKind.LINT_SUPPRESSION, path, i, line)


# --- skipped tests ----------------------------------------------------------

_SKIP = re.compile(
    r"@pytest\.mark\.(skip|xfail|skipif)\b|@unittest\.skip|pytest\.skip\(|\b(it|test|describe)\.skip\("
)


# A module-wide skip: `pytestmark = pytest.mark.skip(...)` / `skipif(...)`, alone or in a list
# (which may span lines, so the marks are matched until the brackets close). Out of scope:
# marks spelled without the `pytest.` prefix (`from pytest import mark; mark.skip(...)`).
_PYTESTMARK = re.compile(r"^pytestmark\b[^=]*=")
_MARK_SKIP = re.compile(r"\bpytest\.mark\.skip(if)?\b")
_PYTESTMARK_MAX_LINES = 50


def detect_skipped_tests(path: str, text: str) -> Iterator[Decision]:
    # `left` > 0 while inside a `pytestmark = [...]` that is still open. It is bounded three
    # ways, so a bracket the counter misreads can't leave it on: brackets are counted without
    # trailing comments, a new statement at column 0 ends it, and so do 50 lines.
    left, depth = 0, 0
    for i, line in enumerate(text.splitlines(), 1):
        if path.endswith(".py") and _PYTESTMARK.match(line):
            left, depth = _PYTESTMARK_MAX_LINES, 0
        elif left and line[:1] not in ("", " ", "\t", ")", "]", "}", "#"):
            left = 0
        if _SKIP.search(line) or (left and _MARK_SKIP.search(line.split("#", 1)[0])):
            yield _mk(DecisionKind.SKIPPED_TEST, path, i, line)
        if left:
            code = line.split("#", 1)[0]
            depth += sum(code.count(c) for c in "([{") - sum(code.count(c) for c in ")]}")
            left = left - 1 if depth > 0 else 0


# --- marker comments --------------------------------------------------------

_MARKER = re.compile(r"(#|//|/\*)\s*(HACK|NOTE|WORKAROUND|XXX|FIXME)\b[:\s]")


def detect_markers(path: str, text: str) -> Iterator[Decision]:
    for i, line in enumerate(text.splitlines(), 1):
        if _MARKER.search(line):
            yield _mk(DecisionKind.MARKER_COMMENT, path, i, line)


# --- tuning constants -------------------------------------------------------

# Module-level UPPER_CASE numeric constants whose name suggests a knob.
_CONST = re.compile(r"^([A-Z][A-Z0-9_]*)\s*(?::\s*\w+\s*)?=\s*(-?\d[\d_]*(?:\.\d+)?)\b")
_KNOB = re.compile(r"TIMEOUT|RETR|LIMIT|SIZE|MAX|MIN|BATCH|THRESHOLD|INTERVAL|TTL|DELAY|WORKERS")


def detect_tuning_constants(path: str, text: str) -> Iterator[Decision]:
    if not path.endswith(".py"):
        return
    for i, line in enumerate(text.splitlines(), 1):
        m = _CONST.match(line)
        if m and _KNOB.search(m.group(1)):
            yield _mk(DecisionKind.TUNING_CONSTANT, path, i, line)


ALL_DETECTORS: list[Detector] = [
    detect_version_pins,
    detect_suppressions,
    detect_skipped_tests,
    detect_markers,
    detect_tuning_constants,
]


# --- placement in the decision tree ----------------------------------------


def _spans(text: str) -> list[tuple[int, int, str, bool]]:
    """(start, end, qualified name, is a class) for every Python function and class.
    Stand-in for tree-sitter."""
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return []
    spans: list[tuple[int, int, str, bool]] = []

    def walk(node: ast.AST, prefix: str) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
                qual = f"{prefix}{child.name}"
                # include decorators, so a @pytest.mark.skip belongs to its test
                start = min([child.lineno] + [d.lineno for d in child.decorator_list])
                end = child.end_lineno or child.lineno
                spans.append((start, end, qual, isinstance(child, ast.ClassDef)))
                walk(child, qual + ".")

    walk(tree, "")
    return spans


def norm_path(path: str) -> str:
    """`./a/b.py` -> `a/b.py`, so a leading `./` never reads as a folder."""
    while path.startswith("./"):
        path = path[2:].lstrip("/")
    return path


def place(decision: Decision, text: str) -> Decision:
    """Set symbol + level. Dependency manifests configure their folder: repo-level at the repo
    root, module-level below it (spec 03, the module is the file's folder). So does code at
    module scope (not in a function or class) in a `conftest.py`, and in an `__init__.py`
    below the root. Other code inside a function is function-level; everything else is
    file-level."""
    name = Path(decision.path).name
    nested = "/" in norm_path(decision.path)
    if decision.kind is DecisionKind.VERSION_PIN or name in {"pyproject.toml", "setup.cfg"}:
        decision.level = Level.MODULE if nested else Level.REPO
        return decision
    if decision.path.endswith(".py"):
        innermost: tuple[int, int, str] | None = None
        in_class = False
        for start, end, qual, is_class in _spans(text):
            if not start <= decision.line <= end:
                continue
            if is_class:
                in_class = True
            elif innermost is None or end - start < innermost[1] - innermost[0]:
                innermost = (start, end, qual)
        if innermost:
            decision.symbol = innermost[2]
            decision.level = Level.FUNCTION
            return decision
        if not in_class and name == "conftest.py":
            decision.level = Level.MODULE if nested else Level.REPO
            return decision
        if not in_class and name == "__init__.py" and nested:
            decision.level = Level.MODULE
            return decision
    decision.level = Level.FILE
    return decision


def iter_files(root: Path) -> Iterable[Path]:
    """Text files to scan. In a git checkout (or a folder inside one), only what git sees:
    tracked, or untracked and not ignored. So build output and local scratch (`.next/`,
    `.dt-run/`) are never decisions, and submodules are left to their own scans. Outside git,
    every file outside SKIP_DIRS."""
    try:
        listed = git.worktree_files(root)
    except git.GitError as e:
        print(
            f"warning: git can't list {root} ({e}); scanning every file, ignored ones included",
            file=sys.stderr,
        )
        listed = None
    if listed is None:
        candidates = sorted(p for p in root.rglob("*") if p.is_file())
    else:
        candidates = [root / rel for rel in listed]
    for p in candidates:
        if not p.is_file() or set(p.relative_to(root).parts) & SKIP_DIRS:
            continue  # deleted but still in the index, or a vendored dir someone committed
        if p.suffix in TEXT_SUFFIXES or p.name.startswith("requirements"):
            yield p


# --- python: only look at real comments / real code, not string contents ----

# f-string pieces are separate tokens on 3.12+; blank all of them, not just the opening quote.
_STRING_TOKENS = {
    tokenize.STRING,
    tokenize.FSTRING_START,
    tokenize.FSTRING_MIDDLE,
    tokenize.FSTRING_END,
}


def _py_views(text: str) -> tuple[str, str] | None:
    """(comments-only text, code-without-strings text), line-aligned with the original.
    Stops `"# HACK"` inside a string or regex from counting as a decision. None if the
    file doesn't tokenize, in which case callers fall back to the raw text."""
    lines = text.splitlines()
    comments = [""] * len(lines)
    code = list(lines)
    try:
        for tok in tokenize.generate_tokens(io.StringIO(text).readline):
            (sr, sc), (er, ec) = tok.start, tok.end
            if tok.type == tokenize.COMMENT and 0 < sr <= len(lines):
                comments[sr - 1] = tok.string
                code[sr - 1] = code[sr - 1][:sc]
            elif tok.type in _STRING_TOKENS:
                for r in range(sr, er + 1):
                    if 0 < r <= len(lines):
                        a = sc if r == sr else 0
                        b = ec if r == er else len(code[r - 1])
                        code[r - 1] = code[r - 1][:a] + " " * (b - a) + code[r - 1][b:]
    except (tokenize.TokenError, IndentationError, SyntaxError):
        return None
    views = "\n".join(comments), "\n".join(code)
    # splitlines() also splits on \f, \x1c etc.; if that breaks alignment, don't guess
    if any(len(v.splitlines()) > len(lines) for v in views):
        return None
    return views


# When one line matches several detectors, keep only the most specific kind, so a PR
# comment never flags the same line twice. Earlier in the list wins.
_PRIORITY = [
    DecisionKind.VERSION_PIN,
    DecisionKind.TUNING_CONSTANT,
    DecisionKind.SKIPPED_TEST,
    DecisionKind.LINT_SUPPRESSION,
    DecisionKind.MARKER_COMMENT,
]


_COMMENT_DETECTORS: set[Detector] = {detect_suppressions, detect_markers}


def detect_text(path: str, text: str) -> list[Decision]:
    path = norm_path(path)
    views = _py_views(text) if path.endswith(".py") else None
    original = text.splitlines()
    by_line: dict[int, Decision] = {}
    for det in ALL_DETECTORS:
        view = text
        if views is not None:
            # comment detectors see only comments; the rest see code with strings blanked,
            # so `TIMEOUT = 5` inside a docstring is not a tuning constant either
            view = views[0] if det in _COMMENT_DETECTORS else views[1]
        for d in det(path, view):
            if view is not text:  # report the real line, and id it by the real line
                d.snippet = original[d.line - 1].strip()
                d.id = Decision.make_id(d.kind, path, d.snippet)
            cur = by_line.get(d.line)
            if cur is None or _PRIORITY.index(d.kind) < _PRIORITY.index(cur.kind):
                by_line[d.line] = place(d, text)
    return sorted(by_line.values(), key=lambda d: d.line)


def detect_repo(root: Path) -> list[Decision]:
    out: list[Decision] = []
    for p in iter_files(root):
        try:
            text = p.read_text()
        except (UnicodeDecodeError, OSError):
            continue
        out.extend(detect_text(p.relative_to(root).as_posix(), text))
    return out
