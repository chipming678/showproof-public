"""Loop-285 adversarial QA: git check, round 11.

Defects reproduced before the fix: .git/info/attributes rules
padded past the 64KB scan window with comments renormalized a
CRLF worktree clean with info_attributes silent (r10 naming,
defeated by padding); a FIFO info/sparse-checkout burned two
60s git timeouts (123s) before failing, and a FIFO sibling
worktree HEAD blocked worktree list to its timeout and clean
then PASSED with the worktree evidence silently absent (63.9s);
repo-local core.autocrlf/core.eol/core.excludesFile decided
clean invisibly and unnamed, unlike info/attributes and the
neutralized local core.attributesFile; local filter-driver
evidence lists (and the -c override argv) were unbounded.

Pinned sound: assume-unchanged/skip-worktree on a present
edited file, sparse patterns edited to include an absent file,
nested ignore naming + negation, a tracked file matching an
ignore pattern still dirty when edited, branch symref chains
resolving to the real branch, exact branch spelling,
contains_commit reflog/stash/search/tree forms failing closed
while upper-case and short shas pass, stash -u named, index/
worktree divergence counting (MM, rm --cached, rename+delete,
staged chmod/typechange, UU conflict), untracked directory
symlink counted, tracked symlink external-target edits clean,
textconv/external-diff drivers never executed by status,
secret-shaped branch/tag/filename masked in evidence and in
summarize, extra GIT_* ambient vars scrubbed, 1500 untracked
files counted exactly with capped porcelain evidence.

Run: pytest tests/test_loop285_git.py
"""
import json
import os
import shutil
import subprocess
import sys
import time

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import showproof.checks as checks_mod
from showproof import checks_git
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


def repo(tmp_path, name="repo", files=None):
    d = tmp_path / name
    d.mkdir(parents=True)
    git(d, "init", "-q", "-b", "main")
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


def make_fifo(path):
    from pathlib import Path
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists() or path.is_symlink():
        path.unlink()
    os.mkfifo(path)


def test_info_attributes_padded_past_scan_window_named(tmp_path):
    d = repo(tmp_path)
    (d / ".git" / "info" / "attributes").write_text(
        "#" + "a" * 70000 + "\napp.py text\n")
    (d / "app.py").write_bytes(b"x = 1\r\n")
    sha = git(d, "ls-files", "-s", "app.py").stdout.split()[1]
    git(d, "update-index", "--cacheinfo", f"100644,{sha},app.py")
    result = check(d, clean=True)
    assert result.passed, result.failures
    assert result.evidence["info_attributes"] is True


@needs_fifo
def test_fifo_sparse_checkout_and_reftable_fail_fast(tmp_path):
    d = repo(tmp_path, "sparsefifo",
             files={"a.txt": "a\n", "dir/b.txt": "b\n"})
    git(d, "sparse-checkout", "init", "--cone")
    git(d, "sparse-checkout", "set", ".")
    make_fifo(d / ".git" / "info" / "sparse-checkout")
    start = time.monotonic()
    result = check(d, clean=True)
    assert not result.passed
    assert time.monotonic() - start < 20
    assert result.evidence["git_dir_unreadable"] == \
        "info/sparse-checkout"

    d = repo(tmp_path, "reftablefifo")
    make_fifo(d / ".git" / "reftable" / "x.ref")
    result = check(d, clean=True)
    assert not result.passed
    assert result.evidence["git_dir_unreadable"] == \
        "reftable/x.ref"


@needs_fifo
def test_fifo_sibling_worktree_head_fails_fast(tmp_path):
    d = repo(tmp_path, "wtmain")
    wt = tmp_path / "wtsibling"
    git(d, "worktree", "add", "-q", str(wt))
    gitdir = (wt / ".git").read_text().strip()[len("gitdir: "):]
    make_fifo(os.path.join(gitdir, "HEAD"))
    start = time.monotonic()
    result = check(d, clean=True)
    assert not result.passed
    assert time.monotonic() - start < 20
    label = result.evidence["git_dir_unreadable"]
    assert label.startswith("worktrees/") and \
        label.endswith("/HEAD"), label


def test_local_autocrlf_eol_excludes_named(monkeypatch):
    # Unit-level: some sandboxes sanitize repo config before git
    # reads it, so feed _git_local_config the config list git
    # would report on a stock install.
    def fake_git(path, *args, **kw):
        entries = [
            ("local", "core.autocrlf\ntrue"),
            ("local", "core.eol\ncrlf"),
            ("local", "core.excludesfile\n/tmp/ignore"),
            ("global", "core.autocrlf\nfalse"),
        ]
        stdout = "".join(f"{scope}\0{entry}\0"
                         for scope, entry in entries)
        return subprocess.CompletedProcess(args, 0, stdout, "")

    monkeypatch.setattr(checks_git, "_git", fake_git)
    extra = {}
    checks_mod._git_local_config("/repo", extra)
    assert extra["local_autocrlf"] is True
    assert extra["local_eol"] is True
    assert extra["local_excludes_file"] is True

    def fake_git_off(path, *args, **kw):
        entries = [
            ("local", "core.autocrlf\ntrue"),
            ("local", "core.autocrlf\nfalse"),
            ("local", "core.eol\nnative"),
            ("local", "core.excludesfile\n"),
        ]
        stdout = "".join(f"{scope}\0{entry}\0"
                         for scope, entry in entries)
        return subprocess.CompletedProcess(args, 0, stdout, "")

    monkeypatch.setattr(checks_git, "_git", fake_git_off)
    extra = {}
    checks_mod._git_local_config("/repo", extra)
    # Last value wins; defaults are not named.
    assert extra["local_autocrlf"] is False
    assert extra["local_eol"] is False
    assert extra["local_excludes_file"] is False


def test_filter_driver_evidence_capped_and_bounded(
        tmp_path, monkeypatch):
    d = repo(tmp_path, "manydrivers")
    monkeypatch.setattr(
        checks_git, "_git_local_config",
        lambda path, extra=None: (
            {f"d{i}" for i in range(30)}, False, set()))
    result = check(d, clean=True)
    assert result.passed, result.failures
    assert len(result.evidence[
        "local_filter_drivers_neutralized"]) == 20
    assert result.evidence[
        "local_filter_drivers_neutralized_truncated"] == 10

    monkeypatch.setattr(
        checks_git, "_git_local_config",
        lambda path, extra=None: (
            {f"d{i}" for i in range(300)}, False, set()))
    result = check(d, clean=True)
    assert not result.passed
    assert result.evidence["local_filter_drivers_count"] == 300

    monkeypatch.setattr(
        checks_git, "_git_local_config",
        lambda path, extra=None: (
            set(), False, {f"bad={i}" for i in range(30)}))
    result = check(d, clean=True)
    assert not result.passed
    assert len(result.evidence[
        "local_filter_drivers_unneutralizable"]) == 20
    assert result.evidence[
        "local_filter_drivers_unneutralizable_truncated"] == 10


def test_hidden_bits_present_and_sparse_pattern_edit(tmp_path):
    for name, flag in (("au", "--assume-unchanged"),
                       ("sw", "--skip-worktree")):
        d = repo(tmp_path, name)
        git(d, "update-index", flag, "app.py")
        (d / "app.py").write_text("x = 99\n")
        result = check(d, clean=True)
        assert not result.passed
        assert result.evidence["hidden_index_entries"] == ["app.py"]

    d = repo(tmp_path, "sparseincl",
             files={"a.txt": "a\n", "dir/b.txt": "b\n"})
    git(d, "sparse-checkout", "init", "--cone")
    git(d, "sparse-checkout", "set", ".")
    result = check(d, clean=True)
    assert result.passed, result.failures
    assert result.evidence["skip_worktree_absent_files"] == [
        "dir/b.txt"]
    with open(d / ".git" / "info" / "sparse-checkout", "a") as fh:
        fh.write("/dir/\n")
    result = check(d, clean=True)
    assert not result.passed
    assert result.evidence["hidden_index_entries"] == ["dir/b.txt"]


def test_ignore_tricks(tmp_path):
    d = repo(tmp_path, "nested",
             files={"app.py": "x\n",
                    "sub/.gitignore": "hidden.txt\n"})
    (d / "sub" / "hidden.txt").write_text("work\n")
    result = check(d, clean=True)
    assert result.passed, result.failures
    assert result.evidence["ignored_files"] == ["sub/hidden.txt"]
    with open(d / "sub" / ".gitignore", "a") as fh:
        fh.write("!hidden.txt\n")
    result = check(d, clean=True)
    assert not result.passed
    assert result.evidence["changed_files"] == 2

    d = repo(tmp_path, "tracked",
             files={"app.py": "x\n", ".gitignore": "keep.py\n"})
    (d / "keep.py").write_text("k\n")
    git(d, "add", "-f", "keep.py")
    git(d, "commit", "-qm", "force add")
    (d / "keep.py").write_text("changed\n")
    assert not check(d, clean=True).passed


def test_branch_symref_chain_and_exact_spelling(tmp_path):
    d = repo(tmp_path, "symref")
    git(d, "checkout", "-qb", "other")
    (d / "app.py").write_text("x = 2\n")
    git(d, "commit", "-qam", "other")
    git(d, "checkout", "-q", "main")
    (d / ".git" / "refs" / "heads" / "main").write_text(
        "ref: refs/heads/other\n")
    result = check(d, clean=True, branch="main")
    assert not result.passed
    assert result.evidence["branch"] == "other"

    d = repo(tmp_path, "spelling")
    assert not check(d, branch="main ").passed
    assert not check(d, branch="refs/heads/main").passed
    assert check(d, branch="main").passed


def test_contains_commit_forms(tmp_path):
    d = repo(tmp_path, "contains")
    (d / "app.py").write_text("x = 2\n")
    git(d, "commit", "-qam", "second unique subject")
    git(d, "reset", "-q", "--hard", "HEAD~1")
    for ref in ("main@{1}", ":/second unique", "HEAD^{tree}",
                ":app.py"):
        result = check(d, contains_commit=ref)
        assert not result.passed, ref
    sha = git(d, "rev-parse", "HEAD").stdout.strip()
    assert check(d, contains_commit=sha.upper()).passed
    assert check(d, contains_commit=sha[:7]).passed

    d = repo(tmp_path, "stashu")
    (d / "new.txt").write_text("n\n")
    git(d, "stash", "-q", "-u")
    result = check(d, clean=True)
    assert result.passed, result.failures
    assert result.evidence["stash_entries"] == 1
    assert not check(d, contains_commit="stash@{0}").passed


def test_index_worktree_divergence_counts(tmp_path):
    d = repo(tmp_path, "mm")
    (d / "app.py").write_text("x = 2\n")
    git(d, "add", "app.py")
    (d / "app.py").write_text("x = 3\n")
    result = check(d, clean=True)
    assert not result.passed
    assert result.evidence["changed_files"] == 1
    assert result.evidence["status_porcelain"] == ["MM app.py"]

    d = repo(tmp_path, "rmcached")
    git(d, "rm", "-q", "--cached", "app.py")
    result = check(d, clean=True)
    assert not result.passed
    assert result.evidence["changed_files"] == 1

    d = repo(tmp_path, "renamedel")
    git(d, "mv", "app.py", "b.py")
    (d / "b.py").unlink()
    result = check(d, clean=True)
    assert not result.passed
    assert result.evidence["changed_files"] == 1

    d = repo(tmp_path, "chmodstaged")
    os.chmod(d / "app.py", 0o755)
    git(d, "add", "app.py")
    result = check(d, clean=True)
    assert not result.passed
    assert result.evidence["changed_files"] == 1

    d = repo(tmp_path, "typestaged")
    (d / "app.py").unlink()
    os.symlink("/etc/hostname", d / "app.py")
    git(d, "add", "app.py")
    result = check(d, clean=True)
    assert not result.passed
    assert result.evidence["status_porcelain"] == ["T  app.py"]

    d = repo(tmp_path, "conflict")
    git(d, "checkout", "-qb", "side")
    (d / "app.py").write_text("side\n")
    git(d, "commit", "-qam", "side")
    git(d, "checkout", "-q", "main")
    (d / "app.py").write_text("main\n")
    git(d, "commit", "-qam", "main2")
    git(d, "merge", "side", check=False)
    result = check(d, clean=True)
    assert not result.passed
    assert result.evidence["status_porcelain"] == ["UU app.py"]
    assert result.evidence["in_progress_operations"] == ["merge"]


def test_symlinks_and_textconv(tmp_path):
    d = repo(tmp_path, "dirlink")
    os.symlink("/etc", d / "etclink")
    result = check(d, clean=True)
    assert not result.passed
    assert result.evidence["changed_files"] == 1

    outside = tmp_path / "outside.txt"
    outside.write_text("v1\n")
    d = repo(tmp_path, "extlink")
    os.symlink(outside, d / "link.txt")
    git(d, "add", ".")
    git(d, "commit", "-qm", "link")
    outside.write_text("v2 changed outside\n")
    result = check(d, clean=True)
    assert result.passed, result.failures

    marker = tmp_path / "textconv-marker"
    d = repo(tmp_path, "textconv",
             files={".gitattributes": "*.txt diff=evil\n",
                    "a.txt": "hello world this is content\n"})
    git(d, "config", "diff.evil.textconv",
        f"touch {marker}; cat")
    git(d, "config", "diff.external", f"touch {marker}")
    git(d, "mv", "a.txt", "b.txt")
    (d / "b.txt").write_text(
        "hello world this is content changed\n")
    result = check(d, changed_files_max=5)
    assert result.passed, result.failures
    assert not marker.exists()


def test_secret_shaped_names_masked(tmp_path):
    token = "ghp_" + "A" * 36
    d = repo(tmp_path, "secrets")
    git(d, "checkout", "-qb", token)
    git(d, "tag", "AKIA" + "B" * 16)
    (d / f"{token}.txt").write_text("x")
    result = check(d, clean=True)
    assert not result.passed
    blob = json.dumps(result.evidence)
    assert token not in blob
    assert "AKIA" + "B" * 16 not in blob
    summary = summarize(
        {"task": "t",
         "checks": [{"type": "git", "path": ".", "clean": True}]},
        [{"status": "pass", "type": "git", "name": "git",
          "detail": "ok", "evidence": result.evidence}])
    blob = json.dumps(summary)
    assert token not in blob
    assert "AKIA" + "B" * 16 not in blob


def test_ambient_git_env_scrubbed_more(tmp_path, monkeypatch):
    d = repo(tmp_path)
    (d / "app.py").write_text("x = 2\n")
    for key in ("GIT_OBJECT_DIRECTORY", "GIT_COMMON_DIR",
                "GIT_NAMESPACE", "GIT_CONFIG_GLOBAL",
                "GIT_ALTERNATE_OBJECT_DIRECTORIES",
                "GIT_TRACE2_EVENT"):
        monkeypatch.setenv(key, "/nonexistent")
    result = check(d, clean=True)
    assert not result.passed
    assert result.evidence["changed_files"] == 1


def test_huge_untracked_counted_capped(tmp_path):
    d = repo(tmp_path, "huge")
    for i in range(1500):
        (d / f"u{i}.txt").write_text("x")
    result = check(d, changed_files_max=10)
    assert not result.passed
    assert result.evidence["changed_files"] == 1500
    assert len(result.evidence["status_porcelain"]) == 100
    assert result.evidence["status_porcelain_truncated"] == 1400
