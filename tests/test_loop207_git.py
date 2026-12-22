"""Loop-207 adversarial QA: git check, round 8.

Defects reproduced before the fix: GIT_GRAFT_FILE=<devnull> made
git print a 7-line grafts-deprecation hint on every status, so
status_warnings polluted every clean receipt and crowded real
warnings out of the cap; a squash merge (SQUASH_MSG only) and an
identical-result cherry-pick -n (MERGE_MSG only) read clean with
no in-progress naming; stale index/HEAD locks, grafts files and
replace refs were neutralized but unnamed; a FIFO alternates
hung the check forever (git blocks opening it, and so did the
direct read) and a huge alternates line / nested path / promisor
name rode unbounded into the receipt; a partial-clone submodule
exempted a missing PARENT blob (and vice versa) so clean passed
over objects no promisor could supply; submodule alternates /
shallow / grafts / replace / locks were invisible in the parent
receipt; ANSI/newline/bidi filename bytes rode raw into
status_porcelain and failure lines; locked/prunable sibling
worktrees were counted but unnamed.

Pinned sound: alternateRefsCommand, diff.external/textconv,
alias/pager/editor, .git/hooks + fsmonitor config, and an ext::
promisor transport never execute; intent-to-add + skip-worktree
+ delete stays dirty; sparse-present edited is dirty, identical
is clean; nested-repo tracked edits are dirty; a bare repo's
linked worktree verifies named; contains_commit reflog forms
resolve and name the sha while :/text fails closed;
core.bare=true in config fails; untracked-cache cannot hide a
new file; .git/info/attributes filter drivers do not execute
and its eol rule does not hide a CRLF edit; labelled secrets in
tag/branch/filename are redacted in the receipt.

Run: pytest tests/test_loop207_git.py
"""
import os
import shutil
import subprocess
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.checks import run_check

pytestmark = pytest.mark.skipif(not shutil.which("git"),
                                reason="git not installed")

ENV = {**os.environ,
       "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com",
       "GIT_COMMITTER_NAME": "t",
       "GIT_COMMITTER_EMAIL": "t@example.com"}


def git(cwd, *args, check=True, env=None):
    proc = subprocess.run(["git", "-C", str(cwd), *args],
                          capture_output=True, text=True,
                          errors="surrogateescape",
                          env={**ENV, **(env or {})})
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


def parent_with_sub(tmp_path, name):
    sub = repo(tmp_path, name + "-src")
    d = repo(tmp_path, name)
    git(d, "-c", "protocol.file.allow=always",
        "submodule", "add", "-q", str(sub), "sub")
    git(d, "commit", "-qm", "add sub")
    return d


def delete_blob(d, ref="HEAD:app.py", git_dir=None):
    blob = git(d, "rev-parse", ref).stdout.strip()
    base = git_dir or (d / ".git")
    loose = base / "objects" / blob[:2] / blob[2:]
    assert loose.exists(), "expected a loose object to delete"
    loose.chmod(0o644)
    loose.unlink()


def make_partial(git_dir):
    with open(git_dir / "config", "a") as fh:
        fh.write('[extensions]\n\tpartialclone = origin\n'
                 '[remote "origin"]\n'
                 '\turl = https://127.0.0.1:9/x.git\n'
                 '\tpromisor = true\n')


def test_no_graft_hint_noise_and_grafts_named(tmp_path):
    d = repo(tmp_path)
    result = check(d, clean=True, branch="main")
    assert result.passed, result.failures
    assert "status_warnings" not in result.evidence
    assert "grafts_file" not in result.evidence
    head = git(d, "rev-parse", "HEAD").stdout.strip()
    info = d / ".git" / "info"
    info.mkdir(exist_ok=True)
    (info / "grafts").write_text(f"{head} {'0' * 40}\n")
    result = check(d, clean=True, branch="main")
    assert result.passed, result.failures
    assert result.evidence["grafts_file"] is True
    assert result.evidence["commit_count"] == 1
    assert "status_warnings" not in result.evidence


def test_squash_and_cherry_pick_n_named_in_progress(tmp_path):
    d = repo(tmp_path, "squash")
    git(d, "checkout", "-qb", "feat")
    (d / "app.py").write_text("x = 2\n")
    git(d, "commit", "-qam", "feat")
    git(d, "checkout", "-q", "main")
    (d / "app.py").write_text("x = 2\n")
    git(d, "commit", "-qam", "same on main")
    git(d, "merge", "--squash", "feat")
    result = check(d, clean=True, branch="main")
    assert result.passed, result.failures
    assert result.evidence["clean"] is True
    assert result.evidence["in_progress_operations"] == ["squash-merge"]

    d = repo(tmp_path, "cpn")
    git(d, "checkout", "-qb", "feat")
    (d / "app.py").write_text("x = 2\n")
    git(d, "commit", "-qam", "feat")
    sha = git(d, "rev-parse", "HEAD").stdout.strip()
    git(d, "checkout", "-q", "main")
    (d / "app.py").write_text("x = 2\n")
    git(d, "commit", "-qam", "same on main")
    git(d, "cherry-pick", "-n", sha)
    result = check(d, clean=True, branch="main")
    assert result.passed, result.failures
    assert result.evidence["in_progress_operations"] == ["merge-message"]


def test_lock_files_and_replace_refs_named(tmp_path):
    d = repo(tmp_path)
    (d / "b.txt").write_text("b\n")
    git(d, "add", ".")
    git(d, "commit", "-qm", "second")
    head = git(d, "rev-parse", "HEAD").stdout.strip()
    root = git(d, "rev-parse", "HEAD~1").stdout.strip()
    git(d, "replace", head, root)
    (d / ".git" / "index.lock").write_text("")
    (d / ".git" / "HEAD.lock").write_text("")
    result = check(d, clean=True, branch="main")
    assert result.passed, result.failures
    assert result.evidence["git_lock_files"] == [
        "index.lock", "HEAD.lock"]
    assert result.evidence["replace_refs"] == 1
    # Replace graft must not rewrite the judged history.
    assert result.evidence["commit_count"] == 2
    assert result.evidence["head_subject"] == "second"


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="mkfifo unavailable on this platform")
def test_fifo_alternates_fails_fast_not_hangs(tmp_path):
    d = repo(tmp_path)
    info = d / ".git" / "objects" / "info"
    info.mkdir(parents=True, exist_ok=True)
    os.mkfifo(info / "alternates")
    result = check(d, clean=True, branch="main")
    assert not result.passed
    assert result.evidence["object_alternates_unreadable"] == \
        "not a regular file"
    assert any("alternates" in f for f in result.failures)


def test_huge_alternates_and_names_capped(tmp_path):
    d = repo(tmp_path, "althuge")
    info = d / ".git" / "objects" / "info"
    info.mkdir(parents=True, exist_ok=True)
    (info / "alternates").write_text("/" + "a" * 200000 + "\n")
    result = check(d, clean=True)
    assert result.passed, result.failures
    entry = result.evidence["object_alternates"][0]
    assert len(entry) < 400 and "truncated" in entry
    assert result.evidence["object_alternates_file_truncated"] is True

    d = repo(tmp_path, "longpromisor")
    with open(d / ".git" / "config", "a") as fh:
        fh.write(f'[remote "{"a" * 2000}"]\n'
                 '\turl = https://127.0.0.1:9/x.git\n'
                 '\tpromisor = true\n')
    result = check(d, clean=True)
    assert result.passed, result.failures
    assert result.evidence["partial_clone"] is True
    assert len(result.evidence["promisor_remotes"][0]) < 400

    d = repo(tmp_path, "hugepath")
    deep = d
    for _ in range(30):
        deep = deep / ("d" * 80)
    deep.mkdir(parents=True)
    (deep / "f.txt").write_text("x")
    result = check(d, clean=True)
    assert not result.passed
    assert result.evidence["changed_files"] == 1
    assert len(result.evidence["status_porcelain"][0]) < 400
    assert "truncated" in result.evidence["status_porcelain"][0]


def test_partial_exemption_is_per_repository(tmp_path):
    # Partial submodule must not exempt a missing parent blob.
    d = parent_with_sub(tmp_path, "parentmissing")
    make_partial(d / ".git" / "modules" / "sub")
    delete_blob(d)
    result = check(d, clean=True, branch="main")
    assert not result.passed, result.evidence
    assert result.evidence["missing_objects"] == ["app.py"]
    assert result.evidence["partial_clone_submodules"] == ["sub"]

    # Partial parent must not exempt a missing submodule blob.
    d = parent_with_sub(tmp_path, "submissing")
    make_partial(d / ".git")
    delete_blob(d / "sub", git_dir=d / ".git" / "modules" / "sub")
    result = check(d, clean=True, branch="main")
    assert not result.passed, result.evidence
    assert result.evidence["missing_objects"] == ["sub/app.py"]
    assert result.evidence["partial_clone"] is True


def test_submodule_borrowed_state_named(tmp_path):
    d = parent_with_sub(tmp_path, "parent")
    sub_git = d / ".git" / "modules" / "sub"
    info = sub_git / "objects" / "info"
    info.mkdir(parents=True, exist_ok=True)
    (info / "alternates").write_text("/somewhere/objects\n")
    sub_head = git(d / "sub", "rev-parse", "HEAD").stdout.strip()
    (sub_git / "shallow").write_text(sub_head + "\n")
    (sub_git / "info").mkdir(exist_ok=True)
    (sub_git / "info" / "grafts").write_text(
        f"{sub_head} {'0' * 40}\n")
    replace_dir = sub_git / "refs" / "replace"
    replace_dir.mkdir(parents=True, exist_ok=True)
    # Named for an object not in history: a self-replace of HEAD
    # makes git itself fail status with replace-depth errors.
    (replace_dir / ("1" * 40)).write_text(sub_head + "\n")
    (sub_git / "index.lock").write_text("")
    result = check(d, clean=True, branch="main")
    assert result.passed, result.failures
    assert result.evidence["submodule_object_alternates"] == \
        {"sub": ["/somewhere/objects"]}
    assert result.evidence["submodule_shallow"] == ["sub"]
    assert result.evidence["submodule_grafts"] == ["sub"]
    assert result.evidence["submodule_replace_refs"] == {"sub": 1}
    assert result.evidence["submodule_lock_files"] == \
        {"sub": ["index.lock"]}


def test_control_bytes_in_names_escaped(tmp_path):
    d = repo(tmp_path)
    (d / "evil\x1b[31mred\nline\u202etxt").write_text("x")
    result = check(d, clean=True)
    assert not result.passed
    assert result.evidence["changed_files"] == 1
    shown = result.evidence["status_porcelain"][0]
    assert "\x1b" not in shown and "\n" not in shown
    assert "\\x1b" in shown and "\\n" in shown
    assert all("\x1b" not in f for f in result.failures)
    # HEAD subject carrying ESC is escaped the same way.
    d = repo(tmp_path, "subject")
    (d / "b.txt").write_text("b\n")
    git(d, "add", ".")
    git(d, "commit", "-qm", "paint \x1b[31mred")
    result = check(d, clean=True)
    assert result.passed, result.failures
    assert "\x1b" not in result.evidence["head_subject"]
    assert "\\x1b" in result.evidence["head_subject"]


def test_worktree_locked_prunable_named(tmp_path):
    d = repo(tmp_path)
    wt_locked = tmp_path / "wt-locked"
    wt_gone = tmp_path / "wt-gone"
    git(d, "worktree", "add", "-q", str(wt_locked), "-b", "feat1")
    git(d, "worktree", "add", "-q", str(wt_gone), "-b", "feat2")
    git(d, "worktree", "lock", str(wt_locked))
    shutil.rmtree(wt_gone)
    result = check(d, clean=True, branch="main")
    assert result.passed, result.failures
    assert result.evidence["worktree_count"] == 3
    assert result.evidence["worktree_locked_count"] == 1
    assert result.evidence["worktree_prunable_count"] == 1


def test_repo_config_exec_breadth_not_executed(tmp_path, monkeypatch):
    d = repo(tmp_path, "exec", {"a.txt": "hello world content\n" * 5})
    marker = tmp_path / "marker"
    git(d, "config", "core.alternateRefsCommand", f"touch {marker}")
    git(d, "config", "diff.external", f"touch {marker} #")
    git(d, "config", "diff.evil.textconv", f"touch {marker}")
    git(d, "config", "alias.status", f"!touch {marker}")
    git(d, "config", "pager.log", f"touch {marker}")
    git(d, "config", "pager.status", f"touch {marker}")
    git(d, "config", "core.fsmonitor", ".git/hooks/fsmonitor-watchman")
    (d / ".gitattributes").write_text("*.txt diff=evil\n")
    git(d, "add", ".gitattributes")
    git(d, "commit", "-qm", "attrs")
    for hook in ("reference-transaction", "post-index-change",
                 "fsmonitor-watchman", "post-checkout"):
        p = d / ".git" / "hooks" / hook
        p.write_text(f"#!/bin/sh\ntouch {marker}\n")
        p.chmod(0o755)
    git(d, "mv", "a.txt", "b.txt")
    # The setup mv itself runs the repo's post-index-change /
    # fsmonitor hooks under a real git (the check is what must
    # not): clear any marker setup created, so the assertion
    # below judges only the check. A hook-quarantining git
    # wrapper locally hid this and CI failed on the setup hook.
    marker.unlink(missing_ok=True)
    monkeypatch.setenv("PAGER", f"touch {marker}")
    monkeypatch.setenv("EDITOR", f"touch {marker}")
    monkeypatch.setenv("VISUAL", f"touch {marker}")
    result = check(d, changed_files_max=5, contains_commit="HEAD")
    assert result.passed, result.failures
    assert result.evidence["changed_files"] == 1
    assert not marker.exists()

    # ext:: promisor transport must not run for a missing blob.
    d = repo(tmp_path, "extprom")
    with open(d / ".git" / "config", "a") as fh:
        fh.write('[extensions]\n\tpartialclone = origin\n'
                 '[remote "origin"]\n'
                 f'\turl = ext::touch {marker}\n'
                 '\tpromisor = true\n'
                 '\tpartialclonefilter = blob:none\n')
    delete_blob(d)
    result = check(d, clean=True, branch="main")
    assert result.passed, result.failures
    assert result.evidence["partial_clone"] is True
    assert result.evidence["missing_objects"] == ["app.py"]
    assert not marker.exists()


def test_sound_semantics_pinned(tmp_path):
    # intent-to-add + skip-worktree + delete stays dirty.
    d = repo(tmp_path, "ita")
    (d / "new.txt").write_text("new\n")
    git(d, "add", "-N", "new.txt")
    git(d, "update-index", "--skip-worktree", "new.txt")
    (d / "new.txt").unlink()
    result = check(d, clean=True)
    assert not result.passed
    assert result.evidence["hidden_index_entries"] == ["new.txt"]

    # Sparse-present: identical clean, edited dirty.
    d = repo(tmp_path, "sparse",
             {"keep.txt": "k\n", "drop.txt": "d\n"})
    git(d, "sparse-checkout", "init", "--no-cone")
    git(d, "sparse-checkout", "set", "keep.txt")
    (d / "drop.txt").write_text("d\n")
    assert check(d, clean=True).passed
    (d / "drop.txt").write_text("edited\n")
    assert not check(d, clean=True).passed

    # Nested repo inside a tracked dir: edits still dirty.
    d = repo(tmp_path, "nested", {"dir/a.txt": "a\n"})
    git(d / "dir", "init", "-q", "-b", "main")
    (d / "dir" / "a.txt").write_text("edited\n")
    result = check(d, clean=True)
    assert not result.passed
    assert result.evidence["status_porcelain"] == [" M dir/a.txt"]

    # core.bare=true in config fails, never clean-passes.
    d = repo(tmp_path, "barecfg")
    git(d, "config", "core.bare", "true")
    result = check(d, clean=True)
    assert not result.passed
    assert any("bare" in f for f in result.failures)

    # Untracked cache cannot hide a new file in a cached dir.
    d = repo(tmp_path, "ucache", {"sub/tracked.txt": "t\n"})
    git(d, "config", "core.untrackedCache", "true")
    git(d, "status", "--porcelain")
    (d / "sub" / "new.txt").write_text("new\n")
    result = check(d, clean=True)
    assert not result.passed
    assert result.evidence["status_porcelain"] == ["?? sub/new.txt"]


def test_info_attributes_and_bare_worktree_and_contains(tmp_path):
    # .git/info/attributes: filter driver neutralized, eol rule
    # does not hide a CRLF edit.
    d = repo(tmp_path, "infoattr", {"a.txt": "line1\nline2\n"})
    marker = tmp_path / "marker"
    (d / ".git" / "info" / "attributes").write_text(
        "*.txt text eol=lf filter=evil\n")
    git(d, "config", "filter.evil.clean", f"touch {marker}; cat")
    (d / "a.txt").write_bytes(b"line1\r\nline2\r\n")
    result = check(d, clean=True)
    assert not result.passed
    assert not marker.exists()

    # Bare repo's linked worktree verifies, named as linked.
    src = repo(tmp_path, "baresrc")
    bare = tmp_path / "bare.git"
    git(tmp_path, "clone", "-q", "--bare", str(src), str(bare))
    wt = tmp_path / "bare-wt"
    git(bare, "worktree", "add", "-q", str(wt), "main")
    result = check(wt, clean=True, branch="main")
    assert result.passed, result.failures
    assert result.evidence["linked_worktree"] is True
    assert result.evidence["worktree_count"] == 2

    # contains_commit: reflog form resolves + names sha; :/text
    # fails closed.
    d = repo(tmp_path, "contains")
    head = git(d, "rev-parse", "HEAD").stdout.strip()
    result = check(d, contains_commit="HEAD@{0}")
    assert result.passed, result.failures
    assert result.evidence["contains_commit_resolved"] == head
    result = check(d, contains_commit=":/init")
    assert not result.passed
    assert result.evidence["contains_commit_found"] is False


def test_labelled_secrets_in_names_redacted(tmp_path):
    d = repo(tmp_path)
    git(d, "tag", "password=hunter2secretvalue")
    (d / "token=abcdef123456secret.txt").write_text("x")
    result = check(d, clean=True)
    blob = str(result.evidence) + str(result.failures)
    assert "hunter2secretvalue" not in blob
    assert "abcdef123456secret" not in blob
    # Branch names are repo-controlled evidence too.
    git(d, "checkout", "-qb", "token=branchsecretvalue123")
    result = check(d, branch="main")
    blob = str(result.evidence) + str(result.failures)
    assert "branchsecretvalue123" not in blob
