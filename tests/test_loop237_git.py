"""Loop-237 adversarial QA: git check, round 9.

Defects reproduced before the fix: the promisor partial-clone
exemption accepted any mention of a promisor -- extensions.
partialclone naming a nonexistent remote, a promisor remote
with no url, or an extensions value emptied by a later entry
all exempted a missing blob no promisor could supply (git
itself cannot lazy-fetch in those shapes; probed). A FIFO
objects/info/alternates inside a SUBMODULE burned the full
60s status timeout (the parent status recursion blocks on it)
instead of failing fast like the checked repo. A stash or
unfinished merge shelved in a deinitialized submodule's
retained gitdir (.git/modules/<name>) was invisible. Bisect
state files other than BISECT_LOG, REBASE_HEAD and MERGE_MODE
read clean unnamed; ref locks (refs/heads/main.lock) were
unnamed; a sibling worktree mid-merge was invisible from the
main tree beyond worktree_count.

Pinned sound: fsmonitor/post-index-change/reference-
transaction hooks and an include.path filter driver never
execute; config.worktree cannot redirect the judged tree;
submodule ignore=all in local config cannot hide dirt;
core.autocrlf does not hide a CRLF edit; bare secret-shaped
branch/filename and a secret-shaped promisor remote name are
redacted; non-UTF-8 branch and untracked twins stay distinct
and JSON-safe; an LFS pointer is named and a locally defined
lfs driver does not execute; a replace ref cannot forge
contains_commit ancestry; sibling-worktree dirt is out of
scope but counted.

Run: pytest tests/test_loop237_git.py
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

pytestmark = pytest.mark.skipif(not shutil.which("git"),
                                reason="git not installed")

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
        p.write_text(content)
    git(d, "add", ".")
    git(d, "commit", "-qm", "init")
    return d


def check(d, **kw):
    return run_check({"type": "git", "path": str(d), **kw},
                     base_dir="/")


def parent_with_sub(tmp_path, name, sub_path="sub", sub_name=None):
    sub = repo(tmp_path, name + "-src")
    d = repo(tmp_path, name)
    args = ["-c", "protocol.file.allow=always", "submodule",
            "add", "-q"]
    if sub_name:
        args += ["--name", sub_name]
    git(d, *args, str(sub), sub_path)
    git(d, "commit", "-qm", "add sub")
    return d


def delete_blob(d):
    blob = git(d, "rev-parse", "HEAD:app.py").stdout.strip()
    loose = d / ".git" / "objects" / blob[:2] / blob[2:]
    assert loose.exists(), "expected a loose object to delete"
    loose.chmod(0o644)
    loose.unlink()


def append_config(d, text):
    with open(d / ".git" / "config", "a") as fh:
        fh.write(text)


@pytest.mark.parametrize("name,cfg", [
    ("ext-noremote",
     "[extensions]\n\tpartialclone = origin\n"),
    ("ext-nourl",
     "[extensions]\n\tpartialclone = origin\n"
     '[remote "origin"]\n\tpromisor = true\n'),
    ("promisor-nourl",
     '[remote "origin"]\n\tpromisor = true\n'),
    ("ext-emptied",
     "[extensions]\n\tpartialclone = origin\n"
     "\tpartialclone =\n"
     '[remote "origin"]\n'
     "\turl = https://127.0.0.1:9/x.git\n"),
])
def test_promisor_without_usable_remote_no_exemption(
        tmp_path, name, cfg):
    # Git cannot lazy-fetch in any of these shapes (probed), so
    # a missing blob must fail clean as unproven, not pass
    # under a partial-clone exemption nothing can honour.
    d = repo(tmp_path, name)
    delete_blob(d)
    append_config(d, cfg)
    result = check(d, clean=True)
    assert not result.passed, result.evidence
    assert "partial_clone" not in result.evidence
    assert result.evidence["missing_objects"] == ["app.py"]


@pytest.mark.parametrize("name,cfg", [
    ("both",
     "[extensions]\n\tpartialclone = origin\n"
     '[remote "origin"]\n'
     "\turl = https://127.0.0.1:9/x.git\n\tpromisor = true\n"),
    ("ext-plus-url",
     "[extensions]\n\tpartialclone = origin\n"
     '[remote "origin"]\n'
     "\turl = https://127.0.0.1:9/x.git\n"),
    ("promisor-plus-url",
     '[remote "origin"]\n'
     "\turl = https://127.0.0.1:9/x.git\n\tpromisor = true\n"),
])
def test_usable_promisor_still_exempts(tmp_path, name, cfg):
    # Shapes git itself lazy-fetches from (probed) keep the
    # named-but-not-failed partial-clone treatment.
    d = repo(tmp_path, name)
    delete_blob(d)
    append_config(d, cfg)
    result = check(d, clean=True)
    assert result.passed, result.failures
    assert result.evidence["partial_clone"] is True
    assert result.evidence["promisor_remotes"] == ["origin"]
    assert result.evidence["missing_objects"] == ["app.py"]


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="mkfifo unavailable on this platform")
def test_submodule_alternates_fifo_fails_fast(tmp_path):
    d = parent_with_sub(tmp_path, "subfifo")
    info = d / ".git" / "modules" / "sub" / "objects" / "info"
    info.mkdir(parents=True, exist_ok=True)
    os.mkfifo(info / "alternates")
    start = time.monotonic()
    result = check(d, clean=True)
    elapsed = time.monotonic() - start
    assert not result.passed
    # Was ~68s: the parent status recursion blocked on the
    # FIFO until the 60s git timeout.
    assert elapsed < 30, elapsed
    assert "alternates" in result.failures[-1]
    assert "submodule" in result.failures[-1]
    assert result.evidence["submodule_object_alternates"] == {
        "sub": ["<unreadable: not a regular file>"]}


def test_submodule_alternates_regular_named(tmp_path):
    d = parent_with_sub(tmp_path, "subalt")
    info = d / ".git" / "modules" / "sub" / "objects" / "info"
    info.mkdir(parents=True, exist_ok=True)
    (info / "alternates").write_text("/somewhere/objects\n")
    result = check(d, clean=True)
    assert result.passed, result.failures
    assert result.evidence["submodule_object_alternates"] == {
        "sub": ["/somewhere/objects"]}


def test_deinitialized_submodule_stash_and_merge_named(tmp_path):
    d = parent_with_sub(tmp_path, "deinit", sub_path="libs/sub",
                        sub_name="customname")
    (d / "libs" / "sub" / "app.py").write_text("x = 1\nwork\n")
    git(d / "libs" / "sub", "stash", "push", "-qm", "shelved")
    git(d, "submodule", "deinit", "-q", "-f", "libs/sub")
    result = check(d, clean=True)
    assert result.passed, result.failures
    assert result.evidence["submodule_stash_entries"] == {
        "libs/sub": 1}
    # Unfinished operation state retained in the same gitdir.
    (d / ".git" / "modules" / "customname"
     / "MERGE_HEAD").write_text("0" * 40 + "\n")
    result = check(d, clean=True)
    assert result.passed, result.failures
    assert result.evidence[
        "submodule_in_progress_operations"] == {
            "libs/sub": ["merge"]}


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="mkfifo unavailable on this platform")
def test_gitmodules_fifo_does_not_hang_deinit_scan(tmp_path):
    d = parent_with_sub(tmp_path, "gmfifo")
    git(d, "submodule", "deinit", "-q", "-f", "sub")
    (d / ".gitmodules").unlink()
    os.mkfifo(d / ".gitmodules")
    start = time.monotonic()
    result = check(d, clean=True)
    assert time.monotonic() - start < 30
    # The FIFO replacing a tracked file is itself dirt.
    assert not result.passed


def test_in_progress_state_files_named(tmp_path):
    d = repo(tmp_path)
    for name, label in (("BISECT_START", "bisect"),
                        ("BISECT_NAMES", "bisect"),
                        ("REBASE_HEAD", "rebase"),
                        ("MERGE_MODE", "merge")):
        (d / ".git" / name).write_text("x\n")
        result = check(d, clean=True)
        assert result.passed, result.failures
        assert result.evidence["in_progress_operations"] == [label]
        (d / ".git" / name).unlink()
    # State that survives finished operations proves nothing.
    for name in ("AUTO_MERGE", "FETCH_HEAD"):
        (d / ".git" / name).write_text("x\n")
    result = check(d, clean=True)
    assert result.passed, result.failures
    assert "in_progress_operations" not in result.evidence


def test_ref_locks_named(tmp_path):
    d = repo(tmp_path)
    git(d, "tag", "v1")
    (d / ".git" / "refs" / "heads" / "main.lock").write_text("")
    (d / ".git" / "refs" / "tags" / "v1.lock").write_text("")
    result = check(d, clean=True, branch="main")
    assert result.passed, result.failures
    assert "refs/heads/main.lock" in \
        result.evidence["git_lock_files"]
    assert "refs/tags/v1.lock" in result.evidence["git_lock_files"]


def test_sibling_worktree_in_progress_named(tmp_path):
    d = repo(tmp_path, "main-wt")
    linked = tmp_path / "linked-wt"
    git(d, "worktree", "add", "-q", str(linked))
    result = check(d, clean=True)
    assert result.passed, result.failures
    assert result.evidence["worktree_count"] == 2
    assert "worktree_in_progress_count" not in result.evidence
    # Sibling mid-merge: named from the main tree, not judged.
    gitdir = d / ".git" / "worktrees" / "linked-wt"
    (gitdir / "MERGE_HEAD").write_text("0" * 40 + "\n")
    (linked / "app.py").write_text("x = 1\ndirty\n")
    result = check(d, clean=True)
    assert result.passed, result.failures
    assert result.evidence["worktree_in_progress_count"] == 1
    # From the linked tree, the main tree's merge is the sibling.
    (gitdir / "MERGE_HEAD").unlink()
    (d / ".git" / "MERGE_HEAD").write_text("0" * 40 + "\n")
    result = check(linked, clean=False)
    assert result.evidence["linked_worktree"] is True
    assert result.evidence["worktree_in_progress_count"] == 1
    assert "in_progress_operations" not in result.evidence


def test_hooks_never_execute(tmp_path):
    d = repo(tmp_path)
    marker = tmp_path / "hook-ran"
    for name in ("fsmonitor-watchman", "query-watchman",
                 "post-index-change", "reference-transaction",
                 "pre-auto-gc"):
        hook = d / ".git" / "hooks" / name
        hook.write_text(f"#!/bin/sh\ntouch {marker}\ncat >/dev/null\n")
        hook.chmod(0o755)
    append_config(d, "[core]\n\tfsmonitor = true\n")
    future = time.time() + 10
    os.utime(d / "app.py", (future, future))
    result = check(d, clean=True)
    assert result.passed, result.failures
    assert not marker.exists()


def test_include_filter_never_executes(tmp_path):
    d = repo(tmp_path)
    marker = tmp_path / "filter-ran"
    included = tmp_path / "included.cfg"
    included.write_text(
        f'[filter "evil"]\n\tclean = touch {marker}; cat\n')
    (d / ".gitattributes").write_text("app.py filter=evil\n")
    git(d, "add", ".gitattributes")
    git(d, "commit", "-qm", "attrs")
    append_config(d, f"[include]\n\tpath = {included}\n")
    (d / "app.py").write_text("x = 2\n")  # same size
    future = time.time() + 10
    os.utime(d / "app.py", (future, future))
    result = check(d, clean=True)
    assert not result.passed
    assert result.evidence["changed_files"] == 1
    assert not marker.exists()


def test_config_worktree_redirect_cannot_hide_dirt(tmp_path):
    d = repo(tmp_path, "redirected")
    other = repo(tmp_path, "other")
    append_config(d, "[extensions]\n\tworktreeConfig = true\n")
    (d / ".git" / "config.worktree").write_text(
        f"[core]\n\tworktree = {other}\n")
    (d / "app.py").write_text("x = 1\ndirty\n")
    result = check(d, clean=True)
    assert not result.passed
    assert result.evidence["changed_files"] == 1


def test_submodule_ignore_all_config_cannot_hide_dirt(tmp_path):
    d = parent_with_sub(tmp_path, "ignoresub")
    git(d, "config", "submodule.sub.ignore", "all")
    (d / "sub" / "app.py").write_text("x = 1\ndirty\n")
    result = check(d, clean=True)
    assert not result.passed
    assert result.evidence["changed_files"] >= 1


def test_autocrlf_does_not_hide_crlf_edit(tmp_path):
    d = repo(tmp_path)
    git(d, "config", "core.autocrlf", "true")
    (d / "app.py").write_bytes(b"x = 1\r\n")
    result = check(d, clean=True)
    assert not result.passed
    assert result.evidence["changed_files"] == 1


def test_bare_secret_shaped_names_redacted(tmp_path):
    secret = "ghp_" + "A" * 36
    d = repo(tmp_path, "secretfile")
    (d / f"{secret}.txt").write_text("x\n")
    result = check(d, clean=False)
    assert result.passed, result.failures
    assert secret not in json.dumps(result.evidence)
    d = repo(tmp_path, "secretbranch")
    git(d, "checkout", "-qb", secret)
    result = check(d, clean=True)
    assert result.passed, result.failures
    assert secret not in json.dumps(result.evidence)
    # Secret-shaped promisor remote name.
    d = repo(tmp_path, "secretremote")
    append_config(
        d, '[remote "token=supersecretvalue123"]\n'
           "\turl = https://127.0.0.1:9/x.git\n"
           "\tpromisor = true\n")
    result = check(d, clean=True)
    assert result.passed, result.failures
    assert "supersecretvalue123" not in json.dumps(result.evidence)


def test_contains_commit_secret_branch_redacted(tmp_path):
    d = repo(tmp_path)
    git(d, "checkout", "-qb", "token=supersecretvalue123")
    (d / "b.txt").write_text("b\n")
    git(d, "add", ".")
    git(d, "commit", "-qm", "side")
    git(d, "checkout", "-q", "main")
    result = check(d, contains_commit="token=supersecretvalue123")
    assert not result.passed
    assert "supersecretvalue123" not in " ".join(result.failures)
    assert "supersecretvalue123" not in json.dumps(result.evidence)


def test_non_utf8_branch_and_untracked_twins(tmp_path):
    d = repo(tmp_path)
    git(d, "checkout", "-qb", "br-\udcffx")
    for raw in (b"\xff.txt", b"\xfe.txt"):
        with open(os.path.join(os.fsencode(d), raw), "wb") as fh:
            fh.write(b"x")
    result = check(d, clean=True)
    assert not result.passed
    assert result.evidence["changed_files"] == 2
    json.dumps(result.evidence)  # no lone surrogates in receipt


def test_lfs_pointer_named_local_driver_not_executed(tmp_path):
    pointer = ("version https://git-lfs.github.com/spec/v1\n"
               "oid sha256:" + "a" * 64 + "\nsize 123\n")
    # Commit the pointer with the filter neutralized: ambient
    # global/system filter.lfs config (CI runners carry it)
    # pointing at a missing git-lfs otherwise kills the setup
    # `git add` before the check ever runs, and a working
    # git-lfs would rewrite the pointer on the way in.
    d = repo(tmp_path)
    (d / ".gitattributes").write_text("*.bin filter=lfs -text\n")
    (d / "a.bin").write_text(pointer)
    neutralize = ("-c", "filter.lfs.clean=cat",
                  "-c", "filter.lfs.smudge=cat",
                  "-c", "filter.lfs.process=",
                  "-c", "filter.lfs.required=false")
    git(d, *neutralize, "add", ".")
    git(d, *neutralize, "commit", "-qm", "pointer")
    marker = tmp_path / "lfs-ran"
    append_config(
        d, f'[filter "lfs"]\n\tclean = touch {marker}; cat\n'
           f"\tsmudge = touch {marker}; cat\n"
           f"\tprocess = touch {marker}\n")
    future = time.time() + 10
    os.utime(d / "a.bin", (future, future))
    result = check(d, clean=True)
    assert result.passed, result.failures
    assert result.evidence["lfs_pointer_files"] == ["a.bin"]
    assert not marker.exists()


def test_replace_ref_cannot_forge_contains(tmp_path):
    d = repo(tmp_path)
    (d / "b.txt").write_text("b\n")
    git(d, "add", ".")
    git(d, "commit", "-qm", "second")
    head = git(d, "rev-parse", "HEAD").stdout.strip()
    git(d, "checkout", "-q", "--orphan", "orph")
    git(d, "rm", "-q", "-rf", ".")
    (d / "c.txt").write_text("c\n")
    git(d, "add", ".")
    git(d, "commit", "-qm", "orphan")
    orphan = git(d, "rev-parse", "HEAD").stdout.strip()
    git(d, "checkout", "-q", "main")
    git(d, "branch", "-qD", "orph")
    git(d, "replace", orphan, head)
    result = check(d, clean=True, contains_commit=orphan)
    assert not result.passed
    assert result.evidence["replace_refs"] == 1
    assert result.evidence["contains_commit_in_head"] is False
