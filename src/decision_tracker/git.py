"""Thin git wrapper over the CLI. Swap for GitPython later if we need more than this."""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path


class GitError(RuntimeError):
    pass


def _git(
    repo: Path, *args: str, env: dict[str, str] | None = None, stdin: str | None = None
) -> str:
    proc = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        # git's output here is metadata (names, messages, blame): a non-UTF-8 byte in a commit
        # message or a blamed line becomes U+FFFD instead of crashing the run (#129)
        encoding="utf-8",
        errors="replace",
        check=False,
        env={**os.environ, **env} if env else None,
        input=stdin,
    )
    if proc.returncode != 0:
        raise GitError(proc.stderr.strip() or f"git {' '.join(args)} failed")
    return proc.stdout


@dataclass
class BlameInfo:
    commit: str
    author: str
    author_email: str
    summary: str
    body: str


def blame_line(repo: Path, path: str, line: int, rev: str = "HEAD") -> BlameInfo | None:
    try:
        out = _git(repo, "blame", "--porcelain", "-L", f"{line},{line}", rev, "--", path)
    except GitError:
        return None
    lines = out.splitlines()
    if not lines:
        return None
    commit = lines[0].split()[0]
    fields: dict[str, str] = {}
    for ln in lines[1:]:
        if ln.startswith("\t"):
            break
        key, _, val = ln.partition(" ")
        fields[key] = val
    body = ""
    try:
        body = _git(repo, "show", "-s", "--format=%b", commit).strip()
    except GitError:
        pass
    return BlameInfo(
        commit=commit,
        author=fields.get("author", ""),
        author_email=fields.get("author-mail", "").strip("<>"),
        summary=fields.get("summary", ""),
        body=body,
    )


def bash() -> str:
    """The bash to run our shell scripts with. On Windows, `bash` on PATH is often WSL's
    (C:\\Windows\\System32\\bash.exe), which can't read Windows paths, so use the one that ships
    with Git for Windows. Pass it POSIX-style paths (`Path.as_posix()`)."""
    if os.name == "nt":
        found = shutil.which("git")
        if found:
            for parent in Path(found).resolve().parents:
                candidate = parent / "bin" / "bash.exe"
                if candidate.exists():
                    return str(candidate)
    return "bash"


def commit_message(repo: Path, rev: str) -> str | None:
    """Full message (subject + body) of one commit, or None if `rev` doesn't resolve."""
    try:
        return _git(repo, "show", "-s", "--format=%B", rev).strip()
    except GitError:
        return None


def show_file(repo: Path, rev: str, path: str) -> str | None:
    """The file's text at `rev`, or None when it doesn't exist there or isn't UTF-8 text (a
    font, an image): like `dt scan`, which skips files it can't decode (#129)."""
    proc = subprocess.run(
        ["git", "-C", str(repo), "show", f"{rev}:{path}"], capture_output=True, check=False
    )
    if proc.returncode != 0:
        return None
    try:
        # text=True in _git would also turn \r\n into \n; keep that for callers that count lines
        return proc.stdout.decode("utf-8").replace("\r\n", "\n").replace("\r", "\n")
    except UnicodeDecodeError:
        return None


def changed_files(repo: Path, base: str, head: str) -> list[str]:
    out = _git(repo, "diff", "--name-only", f"{base}...{head}")
    return [ln for ln in out.splitlines() if ln]


def renames(repo: Path, base: str, head: str) -> dict[str, str]:
    """{old path: new path} for files renamed between base and head. `changed_files` lists only
    the new path of a rename, so a caller that tracks things by path needs the old one too."""
    # -z: paths as-is, not quoted (a non-ASCII name would otherwise never match a stored path)
    out = _git(repo, "diff", "--name-status", "-z", "-M", f"{base}...{head}")
    tokens = out.split("\0")
    moved: dict[str, str] = {}
    i = 0
    while i < len(tokens) and tokens[i]:
        status = tokens[i]
        if status[0] in "RC":  # rename/copy: two paths follow
            if status[0] == "R":
                moved[tokens[i + 1]] = tokens[i + 2]
            i += 3
        else:
            i += 2
    return moved


def resolve(repo: Path, rev: str) -> str:
    return _git(repo, "rev-parse", rev).strip()


def merge_tree(repo: Path, base: str, head: str) -> tuple[str, bool]:
    """The tree `head` would have once merged into `base`, like GitHub's `refs/pull/N/merge`.

    Built with `git merge-tree --write-tree` (git >= 2.38), so the working tree and refs are
    untouched. Returns (tree-ish, merged); on a conflict it falls back to `head` itself.
    """
    try:
        return _git(repo, "merge-tree", "--write-tree", base, head).split()[0], True
    except GitError:
        return resolve(repo, head), False


def ls_files(repo: Path, rev: str) -> list[str]:
    return [ln for ln in _git(repo, "ls-tree", "-r", "--name-only", rev).splitlines() if ln]


class GitTree:
    """Files at one commit, as an `assumption_checks.Tree`. Reads are cached per path."""

    def __init__(self, repo: Path, rev: str) -> None:
        self.repo, self.rev = repo, rev
        self._paths: list[str] | None = None
        self._cache: dict[str, str | None] = {}

    def read(self, path: str) -> str | None:
        if path not in self._cache:
            self._cache[path] = show_file(self.repo, self.rev, path)
        return self._cache[path]

    def paths(self) -> list[str]:
        if self._paths is None:
            self._paths = ls_files(self.repo, self.rev)
        return self._paths


def worktree_files(root: Path) -> list[str] | None:
    """Files under `root` that git would see: tracked plus untracked-but-not-ignored, as POSIX
    paths relative to `root` (which may be a subfolder of the checkout). Submodule contents and
    nested repos are not listed. None if `root` isn't inside a git work tree; GitError if it is
    and listing fails (e.g. git's "dubious ownership" check)."""
    try:
        inside = subprocess.run(
            ["git", "-C", str(root), "rev-parse", "--is-inside-work-tree"],
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError:  # no git on PATH
        return None
    if inside.returncode != 0 or inside.stdout.strip() != "true":
        return None
    proc = subprocess.run(
        ["git", "-C", str(root), "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
        capture_output=True,
        check=False,
    )
    if proc.returncode != 0:
        raise GitError(proc.stderr.decode("utf-8", "replace").strip() or "git ls-files failed")
    # git writes paths as UTF-8 bytes; decoding with the locale (cp1252 on Windows) would mangle
    # or reject non-ASCII names, so decode explicitly and keep any odd bytes round-trippable
    paths = proc.stdout.decode("utf-8", "surrogateescape").split("\0")
    return sorted({p for p in paths if p})


def config_value(repo: Path, key: str) -> str | None:
    try:
        return _git(repo, "config", "--get", key).strip() or None
    except GitError:
        return None


def current_branch(repo: Path) -> str | None:
    """Branch name, or None on a detached HEAD."""
    try:
        return _git(repo, "symbolic-ref", "--quiet", "--short", "HEAD").strip() or None
    except GitError:
        return None


# --- trees for changes that aren't commits yet --------------------------------------
# Each builds a tree object from a scratch copy of the index, so the real index, the working
# tree and the refs are never touched. The tree is checked like a PR head on top of HEAD.


@contextmanager
def worktree_at(repo: Path, rev: str) -> Iterator[Path]:
    """A temporary checkout of `rev` (git worktree), removed afterwards. Shares the history, so
    blame works there."""
    base = Path(tempfile.mkdtemp(prefix="dt-at-"))
    path = base / "tree"
    _git(repo, "worktree", "add", "--detach", str(path), rev)
    try:
        yield path
    finally:
        subprocess.run(
            ["git", "-C", str(repo), "worktree", "remove", "--force", str(path)],
            capture_output=True,
            check=False,
        )
        shutil.rmtree(base, ignore_errors=True)


@contextmanager
def _scratch_index(repo: Path, start: str) -> Iterator[dict[str, str]]:
    """A throwaway index. `start` is "index" (copy the real one) or "HEAD"."""
    with tempfile.TemporaryDirectory(prefix="dt-index-") as tmp:
        env = {"GIT_INDEX_FILE": str(Path(tmp) / "index")}
        real = Path(
            _git(repo, "rev-parse", "--path-format=absolute", "--git-path", "index").strip()
        )
        if start == "index" and real.exists():
            # copy2 keeps the mtime. Git decides whether a same-size edit made in the same
            # second as the index needs re-reading by comparing against the index's mtime; a
            # copy with a fresh mtime makes it trust the stale entry and miss the edit.
            shutil.copy2(real, env["GIT_INDEX_FILE"])
        else:
            _git(repo, "read-tree", "HEAD", env=env)
        yield env


def _tree_and_changes(repo: Path, env: dict[str, str]) -> tuple[str, list[str]]:
    tree = _git(repo, "write-tree", env=env).strip()
    out = _git(repo, "diff", "--cached", "--name-only", "HEAD", env=env)
    return tree, [ln for ln in out.splitlines() if ln]


def staged_tree(repo: Path) -> tuple[str, list[str]]:
    """(tree, changed paths) for what `git commit` would record right now."""
    with _scratch_index(repo, "index") as env:
        return _tree_and_changes(repo, env)


def worktree_tree(repo: Path) -> tuple[str, list[str]]:
    """(tree, changed paths) for what `git add -A && git commit` would record: staged,
    unstaged and untracked changes, minus what .gitignore hides."""
    with _scratch_index(repo, "index") as env:
        _git(repo, "add", "-A", env=env)
        return _tree_and_changes(repo, env)


def diff_tree(repo: Path, diff: str) -> tuple[str, list[str]]:
    """(tree, changed paths) for HEAD with a unified diff applied. GitError if it doesn't apply."""
    with _scratch_index(repo, "HEAD") as env:
        _git(repo, "apply", "--cached", "--whitespace=nowarn", "-", env=env, stdin=diff)
        return _tree_and_changes(repo, env)
