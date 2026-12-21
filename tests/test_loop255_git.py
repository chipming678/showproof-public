"""Loop-255 adversarial QA: git check, round 10.

Defects reproduced before the fix: a FIFO packed-refs blocked
git's HEAD lookup to the 60s timeout and then blocked the
borrowed-state packed-refs scan forever (the check never
returned); the same shape in config/HEAD/index/a loose ref/
info/attributes/the .git file itself, or inside a submodule,
had no fail-fast at all (alternates was the only file with
one). Uncommitted .git/info/attributes rules were invisible in
the receipt, yet text/ident/working-tree-encoding there made a
byte-different worktree renormalize to the index blob and read
clean once the index stat cache was reset (update-index
--cacheinfo) -- prior rounds only probed the stale-stat shape,
which reads dirty. An untracked embedded repo collapsed to
one "?? dir/" entry with nothing saying it was a repo (the
count-once limit is deliberate and stays; the naming was not).

Pinned sound: sparse-index absent files named sparse, split
index still sees edits, case-only worktree rename is two
paths and staged is one, typechange/chmod read dirty, a stash
is named and its commit is not "contained", detached HEAD
fails a branch claim, an unborn branch never passes, ambient
GIT_CONFIG_COUNT/GIT_DIR/GIT_WORK_TREE are scrubbed, PII in a
branch name / HEAD subject is masked by summarize, a sha256
repo verifies, core.alternateRefsCommand never executes,
intent-to-add reads dirty, an empty directory is clean and an
ignored directory is named once.

Run: pytest tests/test_loop255_git.py
"""
import json
import os
import shutil
import subprocess
import sys
import time

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.checks import run_check
from showproof.report import summarize

pytestmark = pytest.mark.skipif(not shutil.which("git"),
                                reason="git not installed")
needs_fifo = pytest.mark.skipif(not hasattr(os, "mkfifo"),
                                reason="mkfifo unavailable on this platform")

ENV = {k: v for k, v in os.environ.items()
       if not k.startswith("GIT_")}
ENV.update({"GIT_AUTHOR_NAME": "t",
            "GIT_AUTHOR_EMAIL": "t@example.com",
            "GIT_COMMITTER_NAME": "t",
            "GIT_COMMITTER_EMAIL": "t@example.com"})


def git(cwd, *args, check=True):
    proc = subprocess.run(["git", "-C", str(cwd), *args],
                          capture_output=True, text=True,
                          errors="surrogateescape", env=ENV)
    if check:
        assert proc.returncode == 0, f"{args}: {proc.stderr}"
    return proc


def repo(tmp_path, name="repo", files=None, init=()):
    d = tmp_path / name
    d.mkdir(parents=True)
    git(d, "init", "-q", "-b", "main", *init)
    git(d, "config", "user.email", "t@example.com")
    git(d, "config", "user.name", "t")
    for fn, content in (files or {"app.py": "x = 1\n"}).items():
        p = d / fn
        p.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            p.write_bytes(content)
        else:
            p.write_text(content)
    git(d, "add", ".")
    git(d, "commit", "-qm", "init")
    return d


def check(d, **kw):
    return run_check({"type": "git", "path": str(d), **kw},
                     base_dir="/")


def parent_with_sub(tmp_path, name):
    sub = repo(tmp_path, name + "-src")
    d = repo(tmp_path, name)
    git(d, "-c", "protocol.file.allow=always", "submodule",
        "add", "-q", str(sub), "sub")
    git(d, "commit", "-qm", "add sub")
    return d


def make_fifo(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists() or path.is_symlink():
        path.unlink()
    os.mkfifo(path)


@needs_fifo
@pytest.mark.parametrize("rel", [
    "packed-refs", "config", "HEAD", "index",
    "refs/heads/main", "info/attributes", "info/exclude",
    "logs/refs/stash",
])
def test_fifo_git_dir_file_fails_fast(tmp_path, rel):
    d = repo(tmp_path)
    make_fifo(d / ".git" / rel)
    start = time.monotonic()
    result = check(d, clean=True)
    elapsed = time.monotonic() - start
    assert not result.passed
    assert elapsed < 20, f"{rel} took {elapsed:.1f}s"
    assert result.evidence["git_dir_unreadable"] == rel
    assert "not a regular file" in result.failures[-1]


@needs_fifo
def test_fifo_dotgit_and_root_gitignore_fail_fast(tmp_path):
    d = repo(tmp_path, "dotgit")
    shutil.rmtree(d / ".git")
    os.mkfifo(d / ".git")
    result = check(d, clean=True)
    assert not result.passed
    assert result.evidence["git_dir_unreadable"] == ".git"

    d = repo(tmp_path, "rootignore")
    os.mkfifo(d / ".gitignore")
    result = check(d, clean=True)
    assert not result.passed
    assert result.evidence["git_dir_unreadable"] == ".gitignore"


@needs_fifo
def test_fifo_packed_refs_in_submodule_fails_fast(tmp_path):
    d = parent_with_sub(tmp_path, "subfifo")
    make_fifo(d / ".git" / "modules" / "sub" / "packed-refs")
    start = time.monotonic()
    result = check(d, clean=True)
    elapsed = time.monotonic() - start
    assert not result.passed
    assert elapsed < 20, f"took {elapsed:.1f}s"
    assert result.evidence["submodule_git_dir_unreadable"] == {
        "sub": "packed-refs"}


def test_info_attributes_named_and_renormalized_clean(tmp_path):
    # The bypass shape: uncommitted info/attributes text rule +
    # CRLF worktree + index stat reset reads clean in git. The
    # receipt must at least name the uncommitted rules deciding
    # that clean, like grafts/alternates.
    d = repo(tmp_path)
    (d / ".git" / "info" / "attributes").write_text(
        "app.py text\n")
    (d / "app.py").write_bytes(b"x = 1\r\n")
    sha = git(d, "ls-files", "-s", "app.py").stdout.split()[1]
    git(d, "update-index", "--cacheinfo", f"100644,{sha},app.py")
    result = check(d, clean=True)
    assert result.passed, result.failures
    assert result.evidence["info_attributes"] is True

    # Comments-only rules decide nothing and are not named.
    d = repo(tmp_path, "comments")
    (d / ".git" / "info" / "attributes").write_text(
        "# just a note\n\n")
    result = check(d, clean=True)
    assert result.passed, result.failures
    assert "info_attributes" not in result.evidence


def test_submodule_info_attributes_named(tmp_path):
    d = parent_with_sub(tmp_path, "subattr")
    info = d / ".git" / "modules" / "sub" / "info"
    info.mkdir(parents=True, exist_ok=True)
    (info / "attributes").write_text("app.py text\n")
    result = check(d, clean=True)
    assert result.passed, result.failures
    assert result.evidence["submodule_info_attributes"] == ["sub"]


def test_embedded_repo_named_count_unchanged(tmp_path):
    d = repo(tmp_path)
    nested = repo(d, "nested")
    for i in range(5):
        (nested / f"f{i}.txt").write_text("work\n")
    result = check(d, changed_files_max=1)
    # Count-once is the deliberate pinned limit; the receipt
    # now says the one path is a whole repo.
    assert result.passed, result.failures
    assert result.evidence["changed_files"] == 1
    assert result.evidence["embedded_repos"] == ["nested"]
    assert not check(d, clean=True).passed


def test_ignored_embedded_repo_named(tmp_path):
    d = repo(tmp_path, files={"app.py": "x\n",
                               ".gitignore": "nested/\n"})
    repo(d, "nested")
    result = check(d, clean=True)
    assert result.passed, result.failures
    assert result.evidence["ignored_files"] == ["nested/"]
    assert result.evidence["ignored_embedded_repos"] == ["nested"]
    assert "embedded_repos" not in result.evidence


def test_sparse_and_split_index(tmp_path):
    d = repo(tmp_path, "sparse", files={
        "a.txt": "a\n", "dir/b.txt": "b\n", "dir/c.txt": "c\n"})
    git(d, "sparse-checkout", "init", "--cone", "--sparse-index")
    git(d, "sparse-checkout", "set", ".")
    result = check(d, clean=True)
    assert result.passed, result.failures
    assert result.evidence["sparse_checkout"] is True
    assert result.evidence["skip_worktree_absent_files"] == [
        "dir/b.txt", "dir/c.txt"]

    d = repo(tmp_path, "split")
    git(d, "update-index", "--split-index")
    assert check(d, clean=True).passed
    (d / "app.py").write_text("x = 2\n")
    assert not check(d, clean=True).passed


def test_case_rename_typechange_chmod(tmp_path):
    d = repo(tmp_path, "case", files={"Foo.txt": "x\n"})
    os.rename(d / "Foo.txt", d / "foo.txt")
    result = check(d, clean=True)
    assert not result.passed
    assert result.evidence["changed_files"] == 2

    d = repo(tmp_path, "case2", files={"Foo.txt": "x\n"})
    git(d, "mv", "Foo.txt", "foo.txt")
    result = check(d, changed_files_max=1)
    assert result.passed, result.failures
    assert result.evidence["changed_files"] == 1

    d = repo(tmp_path, "type")
    (d / "app.py").unlink()
    os.symlink("/etc/hostname", d / "app.py")
    assert not check(d, clean=True).passed

    d = repo(tmp_path, "chmod")
    os.chmod(d / "app.py", 0o755)
    assert not check(d, clean=True).passed


def test_stash_detached_unborn(tmp_path):
    d = repo(tmp_path, "stash")
    (d / "app.py").write_text("x = 2\n")
    git(d, "stash", "-q")
    stash_sha = git(d, "rev-parse", "stash@{0}").stdout.strip()
    result = check(d, clean=True)
    assert result.passed, result.failures
    assert result.evidence["stash_entries"] == 1
    result = check(d, contains_commit=stash_sha)
    assert not result.passed
    assert result.evidence["contains_commit_in_head"] is False

    d = repo(tmp_path, "detach")
    git(d, "checkout", "-q", "--detach", "HEAD")
    assert not check(d, branch="main").passed
    result = check(d, clean=True)
    assert result.passed, result.failures
    assert result.evidence["detached_head"] is True
    assert result.evidence["branch"] is None

    d = tmp_path / "unborn"
    d.mkdir()
    git(d, "init", "-q", "-b", "main")
    result = check(d, clean=True, branch="main")
    assert not result.passed
    assert result.evidence["branch"] == "main"
    assert result.evidence["head_sha"] is None


def test_ambient_git_env_scrubbed(tmp_path, monkeypatch):
    d = repo(tmp_path)
    (d / "app.py").write_text("x = 2\n")
    monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
    monkeypatch.setenv("GIT_CONFIG_KEY_0", "core.fileMode")
    monkeypatch.setenv("GIT_CONFIG_VALUE_0", "false")
    monkeypatch.setenv("GIT_DIR", "/nonexistent")
    monkeypatch.setenv("GIT_WORK_TREE", "/nonexistent")
    monkeypatch.setenv("GIT_INDEX_FILE", "/nonexistent")
    result = check(d, clean=True)
    assert not result.passed
    assert result.evidence["changed_files"] == 1


def test_pii_in_branch_and_subject_masked_in_receipt(tmp_path):
    d = repo(tmp_path)
    (d / "app.py").write_text("x = 2\n")
    git(d, "add", ".")
    git(d, "commit", "-qm",
        "mail john.doe@example.com ssn 123-45-6789")
    git(d, "checkout", "-qb", "john.doe@example.com")
    result = check(d, clean=True)
    assert result.passed, result.failures
    summary = summarize(
        {"task": "t",
         "checks": [{"type": "git", "path": ".", "clean": True}]},
        [{"status": "pass", "type": "git", "name": "git",
          "detail": "ok", "evidence": result.evidence}])
    blob = json.dumps(summary)
    assert "john.doe@example.com" not in blob
    assert "123-45-6789" not in blob


def test_sha256_alternate_refs_intent_to_add(tmp_path):
    d = repo(tmp_path, "sha256",
             init=("--object-format=sha256",))
    result = check(d, clean=True, branch="main",
                   contains_commit="HEAD")
    assert result.passed, result.failures
    assert len(result.evidence["head_sha"]) == 64

    d = repo(tmp_path, "altrefs")
    marker = tmp_path / "altrefs-marker"
    git(d, "config", "core.alternateRefsCommand",
        f"touch {marker}")
    assert check(d, clean=True).passed
    assert not marker.exists()

    d = repo(tmp_path, "ita")
    (d / "new.txt").write_text("hello\n")
    git(d, "add", "-N", "new.txt")
    assert not check(d, clean=True).passed


def test_empty_dir_and_ignored_dir(tmp_path):
    d = repo(tmp_path, files={"app.py": "x\n",
                               ".gitignore": "build/\n"})
    (d / "empty").mkdir()
    (d / "build").mkdir()
    for i in range(5):
        (d / "build" / f"f{i}").write_text("x")
    result = check(d, clean=True)
    assert result.passed, result.failures
    assert result.evidence["ignored_files"] == ["build/"]
    assert result.evidence["ignored_files_count"] == 1
