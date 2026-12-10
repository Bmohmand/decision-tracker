"""`git.py` on real repos: the failure paths the demo repo never hits."""

import subprocess
from pathlib import Path

from decision_tracker import git, pipeline


def _run(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


def test_missing_things_are_none_not_errors(demo_repo: Path) -> None:
    assert git.blame_line(demo_repo, "nope.txt", 1) is None
    assert git.blame_line(demo_repo, "requirements.txt", 999) is None
    assert git.show_file(demo_repo, "main", "nope.txt") is None
    assert git.show_file(demo_repo, "no-such-branch", "requirements.txt") is None
    assert git.config_value(demo_repo, "dt.not-a-key") is None


def test_blame_gives_author_and_message(demo_repo: Path) -> None:
    info = git.blame_line(demo_repo, "requirements.txt", 3, "main")
    assert info is not None
    assert (info.author, info.author_email) == ("Alice Chen", "alice@example.com")
    assert info.summary.startswith("Pin urllib3<2") and len(info.commit) == 40


def test_merge_tree_is_the_merged_result_or_head_on_conflict(tmp_path: Path) -> None:
    repo = tmp_path / "r"
    repo.mkdir()
    _run(repo, "init", "-q", "-b", "main")
    _run(repo, "config", "user.name", "t")
    _run(repo, "config", "user.email", "t@example.com")
    (repo / "a.txt").write_text("one\n")
    (repo / "b.txt").write_text("one\n")
    _run(repo, "add", ".")
    _run(repo, "commit", "-qm", "base")
    for branch, file, text in [
        ("clean", "b.txt", "branch\n"),
        ("clash", "a.txt", "branch\n"),
        ("main", "a.txt", "main\n"),
    ]:
        if branch == "main":
            _run(repo, "checkout", "-q", "main")
        else:
            _run(repo, "checkout", "-q", "-b", branch, "main")
        (repo / file).write_text(text)
        _run(repo, "commit", "-qam", f"{branch} edits {file}")

    tree, merged = git.merge_tree(repo, "main", "clean")
    assert merged
    # both sides' edits are in the merged tree, which neither branch has on its own
    assert git.show_file(repo, tree, "a.txt") == "main\n"
    assert git.show_file(repo, tree, "b.txt") == "branch\n"
    assert sorted(git.GitTree(repo, tree).paths()) == ["a.txt", "b.txt"]

    tree, merged = git.merge_tree(repo, "main", "clash")
    assert not merged and tree == git.resolve(repo, "clash")


def test_a_binary_file_reads_as_none_and_a_pr_adding_one_is_checked(
    demo_repo: Path, tmp_path: Path
):
    # #129: a PR that adds a font crashed the PR check with UnicodeDecodeError
    work = tmp_path / "work"
    subprocess.run(["git", "clone", "-q", str(demo_repo), str(work)], check=True)
    run = ["git", "-C", str(work), "-c", "user.name=T", "-c", "user.email=t@example.com"]
    subprocess.run([*run, "checkout", "-qb", "fonts"], check=True)
    (work / "font.woff2").write_bytes(b"wOF2\x00\x01\xa0\xff\xfe" * 20)
    (work / "notes.txt").write_bytes(b"line one\r\nline two\r\n")
    subprocess.run([*run, "add", "font.woff2", "notes.txt"], check=True)
    subprocess.run([*run, "commit", "-qm", "Add a font"], check=True)

    assert git.show_file(work, "fonts", "font.woff2") is None
    assert git.show_file(work, "fonts", "notes.txt") == "line one\nline two\n"
    decisions = pipeline.scan(work)
    report = pipeline.check_pr(work, decisions, "main", "fonts")
    assert report.new_decisions == []


def test_non_utf8_blame_and_commit_messages_do_not_crash(tmp_path: Path):
    # #129 review: blame on a Latin-1 line and a commit message with raw bytes used to raise
    repo = tmp_path / "r"
    run = ["git", "-C", str(repo), "-c", "user.name=T", "-c", "user.email=t@example.com"]
    subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True)
    (repo / "legacy.txt").write_bytes(b"caf\xe9 = 1\n")
    subprocess.run([*run, "add", "legacy.txt"], check=True)
    msg = tmp_path / "msg"
    msg.write_bytes(b"Pin caf\xe9 to 1\n")
    subprocess.run([*run, "commit", "-q", "-F", str(msg)], check=True)
    sha = git.resolve(repo, "main")
    assert "Pin caf" in git.commit_message(repo, sha)
    assert git.blame_line(repo, "legacy.txt", 1) is not None
