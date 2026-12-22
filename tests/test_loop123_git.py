"""Loop-123 adversarial QA: git check, round 5.

Attacks reproduced before the fix: repo-local
``status.renames=false`` (or a tiny ``diff.renameLimit``) splits
one staged rename into D+A in porcelain, so ``changed_files``
counted 2 per rename and ``changed_files_max: 1`` failed on a
single rename -- the count was a property of repo config, not
the tree (verified against real git via ``-c`` equivalents; the
sandbox git wrapper strips exotic local config, so the override
is also pinned at argv level). An LFS pointer that was never
smudged and a tracked symlink with a missing target (git-annex
style) passed ``clean: true`` with the receipt silent -- bytes
absent, unnamed, unlike alternates/partial-clone borrowing. A
``.git`` file redirecting at another repo's git dir passed
clean+branch against that repo's index/refs with
``linked_worktree: false`` and nothing naming the separation.
``contains_commit: ""`` passed silently as if absent.
Pinned deliberate: unstaged rename and rename+recreate-orig
count 2 distinct paths, a submodule rename counts 2 (the
``.gitmodules`` edit is real), reflog ``contains_commit`` forms
resolve while stash/upstream/tree/blob/range forms fail, a
branch symref alias resolves to its target branch, a global
git-lfs install (``filter.lfs.required=true``) does not make
the local-filter neutralization fatal, sparse is
per-worktree while the stash is shared across worktrees, a
linked worktree of a bare repo verifies while the bare repo
itself fails, sha256 repos verify, and ambient ``GIT_*`` env
(exec path, pager, ssh/askpass, external diff, trace2, config
injection) cannot redirect or execute.

Run: pytest tests/test_loop123_git.py
"""
import os
import shutil
import subprocess
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import showproof.checks as checks
from showproof.checks import run_check

pytestmark = pytest.mark.skipif(not shutil.which("git"),
                                reason="git not installed")

ENV = {**os.environ,
       "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com",
       "GIT_COMMITTER_NAME": "t",
       "GIT_COMMITTER_EMAIL": "t@example.com",
       # Fixture LFS pointers are deliberately unsmudged (the
       # object does not exist): on a machine with git-lfs
       # installed (CI), submodule checkout otherwise tries to
       # download it and the setup dies before the check runs.
       # Setup-only: the product scrubs GIT_* from its own git
       # env, so the check still judges the pointer as-is.
       "GIT_LFS_SKIP_SMUDGE": "1"}
POINTER = ("version https://git-lfs.github.com/spec/v1\n"
           "oid sha256:" + "a" * 64 + "\nsize 12345\n")


def git(cwd, *args, check=True):
    proc = subprocess.run(["git", "-C", str(cwd), *args],
                          capture_output=True, text=True, env=ENV)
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
        p.write_text(content)
    git(d, "add", ".")
    git(d, "commit", "-qm", "init")
    return d


def check(d, **kw):
    return run_check({"type": "git", "path": str(d), **kw},
                     base_dir="/")


def append_config(d, text):
    with open(d / ".git" / "config", "a") as fh:
        fh.write(text)


def test_rename_config_cannot_split_changed_files(tmp_path,
                                                  monkeypatch):
    # Argv pin: the sandbox git wrapper strips exotic local
    # config before git sees it, so behaviour alone cannot prove
    # the override here; real git splits the rename without it
    # (git -c status.renames=false status -> D + A).
    seen = []

    def fake_run(argv, **kw):
        seen.append(argv)
        return subprocess.CompletedProcess(argv, 0, "", "")

    monkeypatch.setattr(checks.subprocess, "run", fake_run)
    checks._git(str(tmp_path), "status", "--porcelain=v1")
    argv = seen[0]
    for override in ("status.renames=true", "diff.renames=true",
                     "diff.renameLimit=1000",
                     "protocol.allow=never"):
        assert override in argv
    monkeypatch.undo()
    d = repo(tmp_path, files={"app.py": "line\n" * 30})
    append_config(d, "[status]\n\trenames = false\n"
                     "[diff]\n\trenameLimit = 1\n")
    git(d, "mv", "app.py", "new.py")
    (d / "new.py").write_text("line\n" * 29 + "changed\n")
    git(d, "add", "new.py")
    result = check(d, changed_files_max=1)
    assert result.passed, result.failures
    assert result.evidence["changed_files"] == 1


def test_rename_counting_distinct_paths(tmp_path):
    d = repo(tmp_path, "unstaged")
    os.rename(d / "app.py", d / "new.py")
    result = check(d, changed_files_max=1)
    assert not result.passed
    assert result.evidence["changed_files"] == 2
    d = repo(tmp_path, "recreate")
    git(d, "mv", "app.py", "new.py")
    (d / "app.py").write_text("other\n")
    result = check(d, changed_files_max=2)
    assert result.passed, result.failures
    assert result.evidence["changed_files"] == 2


def test_lfs_pointer_and_broken_symlink_named_not_dirty(tmp_path):
    d = repo(tmp_path, files={
        ".gitattributes": "big.bin filter=lfs -text\n",
        "big.bin": POINTER,
        "notes.txt": POINTER,  # pointer-shaped, no lfs attr
        "app.py": "x = 1\n"})
    os.symlink(".git/annex/objects/key", d / "annex.bin")
    os.symlink("app.py", d / "goodlink.txt")
    git(d, "add", ".")
    git(d, "commit", "-qm", "lfs+annex")
    result = check(d, clean=True)
    assert result.passed, result.failures
    assert result.evidence["lfs_pointer_files"] == ["big.bin"]
    assert result.evidence["lfs_pointer_files_count"] == 1
    assert result.evidence["broken_symlink_files"] == ["annex.bin"]
    assert result.evidence["broken_symlink_files_count"] == 1


def test_lfs_and_broken_symlink_inside_submodule_named(tmp_path):
    src = repo(tmp_path, "src", files={
        ".gitattributes": "big.bin filter=lfs -text\n",
        "big.bin": POINTER, "app.py": "x = 1\n"})
    os.symlink(".git/annex/objects/key", src / "annex.bin")
    git(src, "add", ".")
    git(src, "commit", "-qm", "annex")
    d = repo(tmp_path, "parent")
    # Neutralize the lfs filter for the submodule checkout too
    # (-c propagates to the clone, like protocol.file.allow):
    # GIT_LFS_SKIP_SMUDGE covers real git-lfs, this covers any
    # other driver bound to the lfs name in operator config.
    git(d, "-c", "protocol.file.allow=always",
        "-c", "filter.lfs.clean=cat",
        "-c", "filter.lfs.smudge=cat",
        "-c", "filter.lfs.process=",
        "-c", "filter.lfs.required=false",
        "submodule", "add", "-q", str(src), "sub")
    git(d, "commit", "-qm", "add submodule")
    result = check(d, clean=True)
    assert result.passed, result.failures
    assert result.evidence["lfs_pointer_files"] == ["sub/big.bin"]
    assert result.evidence["broken_symlink_files"] == [
        "sub/annex.bin"]
    # A staged submodule rename also edits .gitmodules: 2 paths.
    git(d, "mv", "sub", "sub2")
    result = check(d, changed_files_max=2)
    assert result.passed, result.failures
    assert result.evidence["changed_files"] == 2


def test_separate_git_dir_named(tmp_path):
    d = repo(tmp_path, "normal")
    result = check(d, clean=True, branch="main")
    assert result.passed, result.failures
    assert result.evidence["separate_git_dir"] is False
    assert result.evidence["linked_worktree"] is False
    # .git file redirect at another repo: clean against ITS
    # index/refs, and the receipt must say so.
    b = tmp_path / "redirected"
    b.mkdir()
    (b / "app.py").write_text("x = 1\n")
    (b / ".git").write_text(f"gitdir: {d}/.git\n")
    result = check(b, clean=True, branch="main")
    assert result.passed, result.failures
    assert result.evidence["separate_git_dir"] is True
    assert result.evidence["linked_worktree"] is False
    # Legit --separate-git-dir is named the same way.
    sep, gitdir = tmp_path / "sepwt", tmp_path / "sep.git"
    proc = subprocess.run(
        ["git", "init", "-q", "-b", "main",
         f"--separate-git-dir={gitdir}", str(sep)],
        capture_output=True, text=True, env=ENV)
    assert proc.returncode == 0, proc.stderr
    git(sep, "config", "user.email", "t@example.com")
    git(sep, "config", "user.name", "t")
    (sep / "app.py").write_text("x = 1\n")
    git(sep, "add", ".")
    git(sep, "commit", "-qm", "init")
    result = check(sep, clean=True, branch="main")
    assert result.passed, result.failures
    assert result.evidence["separate_git_dir"] is True


def test_contains_commit_empty_and_ref_forms(tmp_path):
    d = repo(tmp_path)
    (d / "app.py").write_text("x = 2\n")
    git(d, "commit", "-qam", "second")
    result = check(d, contains_commit="")
    assert not result.passed
    assert result.evidence["contains_commit_found"] is False
    for ref in ("HEAD@{1}", "main@{0}", "HEAD~1"):
        result = check(d, contains_commit=ref)
        assert result.passed, (ref, result.failures)
    (d / "app.py").write_text("x = 3\n")
    git(d, "stash", "push", "-m", "s")
    # A stash commit exists but is not a HEAD ancestor.
    result = check(d, contains_commit="stash@{0}")
    assert not result.passed
    assert result.evidence["contains_commit_found"] is True
    assert result.evidence["contains_commit_in_head"] is False
    for ref in ("@{upstream}", "main^{tree}",
                ":app.py", "main:app.py", "main...HEAD",
                "--help", "HEAD~99"):
        result = check(d, contains_commit=ref)
        assert not result.passed, ref
        assert result.evidence["contains_commit_found"] is False


def test_branch_symref_alias_resolves_to_target(tmp_path):
    d = repo(tmp_path)
    git(d, "symbolic-ref", "refs/heads/alias", "refs/heads/main")
    git(d, "symbolic-ref", "HEAD", "refs/heads/alias")
    result = check(d, branch="main")
    assert result.passed, result.failures
    assert result.evidence["branch"] == "main"
    assert not check(d, branch="alias").passed
    assert not check(d, branch="refs/heads/main").passed


def test_worktree_sparse_per_tree_stash_shared_bare_linked(tmp_path):
    d = repo(tmp_path, "main-wt", files={
        "sub/f.txt": "f\n", "other/g.txt": "g\n",
        "app.py": "x = 1\n"})
    wt = tmp_path / "linked"
    git(d, "worktree", "add", "-q", "-b", "feature", str(wt))
    git(wt, "sparse-checkout", "init", "--cone")
    git(wt, "sparse-checkout", "set", "sub")
    result = check(wt, clean=True, branch="feature")
    assert result.passed, result.failures
    assert result.evidence["sparse_checkout"] is True
    assert result.evidence["linked_worktree"] is True
    assert result.evidence["separate_git_dir"] is False
    # Sparse in the linked tree does not touch the main tree.
    assert (d / "other" / "g.txt").exists()
    result = check(d, clean=True, branch="main")
    assert result.passed, result.failures
    assert "sparse_checkout" not in result.evidence
    # The stash is shared: shelved in main, named in linked.
    (d / "app.py").write_text("stashme\n")
    git(d, "stash", "push", "-m", "s")
    result = check(wt, clean=True)
    assert result.passed, result.failures
    assert result.evidence["stash_entries"] == 1
    # Linked worktree of a bare repo verifies; bare itself fails.
    bare = tmp_path / "bare.git"
    git(tmp_path, "clone", "-q", "--bare", str(d), str(bare))
    bwt = tmp_path / "bare-wt"
    git(bare, "worktree", "add", "-q", str(bwt), "main")
    result = check(bwt, clean=True, branch="main")
    assert result.passed, result.failures
    assert result.evidence["linked_worktree"] is True
    assert result.evidence["worktree_count"] == 2
    assert not check(bare, clean=True).passed


def test_sparse_index_and_excluded_recreate(tmp_path):
    d = repo(tmp_path, files={
        "sub/f.txt": "f\n", "other/g.txt": "g\n",
        "app.py": "x = 1\n"})
    proc = git(d, "sparse-checkout", "init", "--cone",
               "--sparse-index", check=False)
    if proc.returncode != 0:
        pytest.skip("git without sparse-index")
    git(d, "sparse-checkout", "set", "sub")
    result = check(d, clean=True)
    assert result.passed, result.failures
    assert result.evidence["skip_worktree_absent_files"] == [
        "other/g.txt"]
    (d / "other").mkdir(exist_ok=True)
    (d / "other" / "g.txt").write_text("CHANGED\n")
    assert not check(d, clean=True).passed


def test_ambient_git_env_cannot_redirect_or_execute(tmp_path,
                                                      monkeypatch):
    d = repo(tmp_path)
    (d / "new.txt").write_text("n\n")
    marker = tmp_path / "pwned"
    for key, value in {
            "GIT_DIR": "/nonexistent", "GIT_WORK_TREE": "/",
            "GIT_INDEX_FILE": "/nonexistent",
            "GIT_OBJECT_DIRECTORY": "/nonexistent",
            "GIT_ALTERNATE_OBJECT_DIRECTORIES": "/nonexistent",
            "GIT_COMMON_DIR": "/nonexistent",
            "GIT_NAMESPACE": "foo",
            "GIT_CEILING_DIRECTORIES": "/",
            "GIT_EXEC_PATH": "/nonexistent",
            "GIT_CONFIG_COUNT": "1",
            "GIT_CONFIG_KEY_0": "core.excludesFile",
            "GIT_CONFIG_VALUE_0": "/nonexistent",
            "GIT_CONFIG_GLOBAL": "/nonexistent",
            "GIT_TRACE2_EVENT": str(marker),
            "GIT_SSH_COMMAND": f"touch {marker}",
            "GIT_ASKPASS": f"touch {marker}",
            "GIT_EXTERNAL_DIFF": f"touch {marker}",
            "GIT_PAGER": f"touch {marker}",
            "GIT_EDITOR": f"touch {marker}",
            "git_dir": "/nonexistent"}.items():
        monkeypatch.setenv(key, value)
    result = check(d, clean=False, branch="main")
    assert result.passed, result.failures
    assert result.evidence["changed_files"] == 1
    assert not marker.exists()


def test_repo_config_exec_breadth_not_executed(tmp_path):
    d = repo(tmp_path, files={
        ".gitattributes": "big.bin filter=lfs diff=evil -text\n",
        "big.bin": POINTER, "app.py": "line\n" * 30})
    marker = tmp_path / "pwned"
    hook = tmp_path / "fsmon-hook.sh"
    hook.write_text(f"#!/bin/sh\ntouch {marker}\n")
    hook.chmod(0o755)
    # Stage the rename BEFORE planting the hostile config: setup
    # git ops after planting execute it themselves on real git
    # (fsmonitor hook, filter process hashing the edited
    # big.bin during mv/add index refresh -- timing-dependent,
    # so CI failed two different ways), which is setup noise,
    # not the product executing repo config.
    git(d, "mv", "app.py", "new.py")
    (d / "new.py").write_text("line\n" * 29 + "changed\n")
    git(d, "add", "new.py")
    append_config(
        d, f"[core]\n\tfsmonitor = {hook}\n"
           f"\talternateRefsCommand = touch {marker}\n"
           f'[filter "lfs"]\n\tclean = touch {marker}; cat\n'
           f"\tsmudge = touch {marker}; cat\n"
           f"\tprocess = touch {marker}\n"
           f'[diff "evil"]\n\ttextconv = touch {marker}; cat\n'
           f"\tcommand = touch {marker}\n")
    (d / "big.bin").write_text(POINTER.replace("12345", "12346"))
    result = check(d, changed_files_max=2,
                   contains_commit="main")
    assert result.passed, result.failures
    assert result.evidence["changed_files"] == 2
    assert not marker.exists()


def test_sha256_repo_verifies(tmp_path):
    d = tmp_path / "sha256"
    d.mkdir()
    proc = git(d, "init", "-q", "-b", "main",
               "--object-format=sha256", check=False)
    if proc.returncode != 0:
        pytest.skip("git without sha256 object format")
    git(d, "config", "user.email", "t@example.com")
    git(d, "config", "user.name", "t")
    (d / "app.py").write_text("x = 1\n")
    git(d, "add", ".")
    git(d, "commit", "-qm", "init")
    sha = git(d, "rev-parse", "HEAD").stdout.strip()
    assert len(sha) == 64
    result = check(d, clean=True, branch="main",
                   contains_commit=sha)
    assert result.passed, result.failures
    assert result.evidence["head_sha"] == sha
    assert result.evidence["separate_git_dir"] is False
