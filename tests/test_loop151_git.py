"""Loop-151 adversarial QA: git check, round 6.

Defects reproduced before the fix: two untracked files whose
names differ only in non-UTF-8 bytes (b"\\xff.txt", b"\\xfe.txt")
decoded to the same U+FFFD spelling and collapsed in the
changed-path set, so changed_files undercounted and a
changed_files_max bound passed over real files; a repo under a
non-UTF-8 directory name failed ls-files on the mangled
repo_root. A tracked file replaced by a FIFO hung the check
forever in the LFS-pointer sniff (open() blocks; git status
itself reports the typechange fine). An unreadable directory
(chmod 000) made git status warn "could not open directory"
and report clean, hiding an edited tracked file or untracked
work inside it -- clean:true passed, likewise for files under
an unreadable subdir of an uninitialized submodule (the walk
swallowed the error). A merge stopped --no-commit -s ours, a
rebase stopped at a break, and a bisect in flight all passed
clean with the receipt silent, unlike a stash. An ambiguous
contains_commit name (both a tag and a branch) resolved by
git's lookup order with nothing naming the sha it proved.
Pinned sound: local core.autocrlf / info/attributes
working-tree-encoding / ident cannot hide a byte edit, ignored
paths inside untracked dirs are named and a huge ignored set
counts exactly with capped evidence, intent-to-add-then-delete,
staged typechange, staged-mode-plus-worktree-revert, case-only
staged rename, case-twin under local core.ignorecase,
submodule pointer-plus-dirty counting, split-index
assume-unchanged, conflict stages counting once, stash
--include-untracked named not dirty, author/committer times
recorded verbatim.

Run: pytest tests/test_loop151_git.py
"""
import json
import os
import shutil
import subprocess
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import showproof.checks as checks
import showproof.checks_git as checks_git
from showproof.checks import run_check

pytestmark = pytest.mark.skipif(not shutil.which("git"),
                                reason="git not installed")

ENV = {**os.environ,
       "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com",
       "GIT_COMMITTER_NAME": "t",
       "GIT_COMMITTER_EMAIL": "t@example.com"}
POINTER = ("version https://git-lfs.github.com/spec/v1\n"
           "oid sha256:" + "a" * 64 + "\nsize 12345\n")


def git(cwd, *args, check=True, env=None):
    proc = subprocess.run(["git", "-C", str(cwd), *args],
                          capture_output=True, text=True,
                          errors="surrogateescape",
                          env=env or ENV)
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


def add_submodule(tmp_path, parent_name="parent"):
    sub = repo(tmp_path, parent_name + "-subsrc")
    d = repo(tmp_path, parent_name)
    git(d, "-c", "protocol.file.allow=always", "submodule",
        "add", "-q", str(sub), "sub")
    git(d, "commit", "-qm", "add sub")
    return d


def test_nonutf8_names_count_distinctly(tmp_path):
    if sys.platform.startswith("win"):
        pytest.skip("non-UTF-8 filenames are POSIX-only here")
    d = repo(tmp_path)
    for raw in (b"\xff.txt", b"\xfe.txt", b"\xff\xff.txt"):
        fd = os.open(os.path.join(os.fsencode(str(d)), raw),
                     os.O_CREAT | os.O_WRONLY)
        os.write(fd, b"x")
        os.close(fd)
    result = check(d, changed_files_max=2)
    assert not result.passed, result.evidence
    assert result.evidence["changed_files"] == 3
    assert check(d, changed_files_max=3).passed
    # Receipt spellings collapse to U+FFFD and stay JSON/UTF-8
    # safe (no lone surrogates).
    json.dumps(result.evidence, ensure_ascii=False).encode("utf-8")
    assert result.evidence["status_porcelain"] == [
        "?? \ufffd.txt", "?? \ufffd.txt", "?? \ufffd\ufffd.txt"]


def test_nonutf8_repo_dir_and_lfs_pointer_name(tmp_path):
    if sys.platform.startswith("win"):
        pytest.skip("non-UTF-8 filenames are POSIX-only here")
    d = repo(tmp_path, "plain", files={
        ".gitattributes": "*.bin filter=lfs -text\n",
        "app.py": "x = 1\n"})
    raw_pointer = os.path.join(os.fsencode(str(d)), b"\xff.bin")
    with open(raw_pointer, "w") as fh:
        fh.write(POINTER)
    git(d, "add", ".")
    git(d, "commit", "-qm", "pointer")
    raw_dir = os.path.join(os.fsencode(str(tmp_path)), b"\xffrepo")
    os.rename(os.fsencode(str(d)), raw_dir)
    result = run_check(
        {"type": "git", "path": os.fsdecode(raw_dir),
         "clean": True, "branch": "main"}, base_dir="/")
    assert result.passed, result.failures
    assert result.evidence["repo_root"].endswith("\ufffdrepo")
    assert result.evidence["lfs_pointer_files"] == ["\ufffd.bin"]
    json.dumps(result.evidence, ensure_ascii=False).encode("utf-8")


def test_local_filter_name_bytes_preserved(monkeypatch):
    # Sandbox git strips exotic local config, so pin the parse:
    # a filter name carrying a non-UTF-8 byte must survive as a
    # surrogate so the -c neutralization re-emits the raw byte
    # instead of a U+FFFD name that matches no driver.
    entry = "local\0filter.ev\udcffil.clean\ntouch pwned; cat\0"
    # _git_local_config resolves _git in checks_git (split).
    monkeypatch.setattr(
        checks_git, "_git",
        lambda *a, **kw: subprocess.CompletedProcess(
            a, 0, entry, ""))
    names, _sparse, bad = checks._git_local_config("/repo")
    assert names == {"ev\udcffil"}
    assert not bad
    assert checks._git_display("ev\udcffil") == "ev\ufffdil"


@pytest.mark.skipif(not hasattr(os, "mkfifo"),
                    reason="mkfifo unavailable on this platform")
def test_tracked_file_replaced_by_fifo_does_not_hang(tmp_path):
    d = repo(tmp_path)
    (d / "app.py").unlink()
    os.mkfifo(d / "app.py")
    result = check(d, clean=True)
    assert not result.passed
    assert result.evidence["changed_files"] == 1


def _permissions_enforced(tmp_path):
    probe = tmp_path / "perm-probe"
    probe.mkdir()
    os.chmod(probe, 0)
    try:
        os.listdir(probe)
        return False
    except PermissionError:
        return True
    finally:
        os.chmod(probe, 0o755)


def test_unreadable_directory_cannot_pass_clean(tmp_path):
    if not _permissions_enforced(tmp_path):
        pytest.skip("directory permissions not enforced")
    # Untracked work inside an unreadable directory.
    d = repo(tmp_path, "untracked")
    (d / "secret").mkdir()
    (d / "secret" / "f.txt").write_text("work\n")
    os.chmod(d / "secret", 0)
    try:
        result = check(d, clean=True)
        assert not result.passed, result.evidence
        assert any("could not open a directory" in f
                   for f in result.failures)
        assert any("could not open directory" in w
                   for w in result.evidence["status_warnings"])
        assert not check(d, changed_files_max=0).passed
    finally:
        os.chmod(d / "secret", 0o755)
    assert not check(d, clean=True).passed  # now visibly dirty

    # An edited tracked file inside an unreadable directory.
    d = repo(tmp_path, "tracked",
             files={"dir/app.py": "x\n", "top.py": "y\n"})
    (d / "dir" / "app.py").write_text("evil\n")
    os.chmod(d / "dir", 0)
    try:
        result = check(d, clean=True)
        assert not result.passed, result.evidence
        assert any("could not open a directory" in f
                   for f in result.failures)
    finally:
        os.chmod(d / "dir", 0o755)

    # A benign warning (unreadable .gitignore only over-reports
    # dirt) is named but does not fail a satisfied bound.
    d = repo(tmp_path, "benign", files={
        "app.py": "x\n", ".gitignore": "shelved.txt\n"})
    (d / "shelved.txt").write_text("x\n")
    os.chmod(d / ".gitignore", 0)
    try:
        result = check(d, changed_files_max=2)
        assert result.passed, result.failures
        assert any("unable to access" in w
                   for w in result.evidence["status_warnings"])
    finally:
        os.chmod(d / ".gitignore", 0o644)


def test_unreadable_inside_submodule_and_gitlink(tmp_path):
    if not _permissions_enforced(tmp_path):
        pytest.skip("directory permissions not enforced")
    d = add_submodule(tmp_path, "parent")
    (d / "sub" / "secret").mkdir()
    (d / "sub" / "secret" / "f.txt").write_text("work\n")
    os.chmod(d / "sub" / "secret", 0)
    try:
        result = check(d, clean=True)
        assert not result.passed, result.evidence
        assert any("could not open a directory" in f
                   for f in result.failures)
        assert any(w.startswith("sub: ") for w in
                   result.evidence["status_warnings"])
    finally:
        os.chmod(d / "sub" / "secret", 0o755)

    # Files under an unreadable subdir of an uninitialized
    # submodule directory: the walk error is incomplete-scan,
    # not clean.
    d = add_submodule(tmp_path, "parent2")
    git(d, "submodule", "deinit", "-q", "sub")
    (d / "sub" / "secret").mkdir(parents=True)
    (d / "sub" / "secret" / "f.txt").write_text("work\n")
    os.chmod(d / "sub" / "secret", 0)
    try:
        result = check(d, clean=True)
        assert not result.passed, result.evidence
        assert result.evidence[
            "uninitialized_submodule_scan_truncated"] is True
    finally:
        os.chmod(d / "sub" / "secret", 0o755)


def test_in_progress_operations_named_not_dirty(tmp_path):
    d = repo(tmp_path, "merge")
    git(d, "checkout", "-qb", "side")
    (d / "side.txt").write_text("s\n")
    git(d, "add", ".")
    git(d, "commit", "-qm", "side")
    side = git(d, "rev-parse", "side").stdout.strip()
    git(d, "checkout", "-q", "main")
    (d / "main.txt").write_text("m\n")
    git(d, "add", ".")
    git(d, "commit", "-qm", "main2")
    git(d, "merge", "--no-commit", "-s", "ours", "side")
    result = check(d, clean=True, branch="main")
    assert result.passed, result.failures
    assert result.evidence["in_progress_operations"] == ["merge"]
    # The unfinished merge does not contain the side commit.
    assert not check(d, contains_commit=side).passed
    git(d, "merge", "--abort")
    assert "in_progress_operations" not in \
        check(d, clean=True).evidence

    d = repo(tmp_path, "bisect")
    for i in range(3):
        (d / "app.py").write_text(f"y{i}\n")
        git(d, "commit", "-qam", f"commit {i}")
    git(d, "bisect", "start", "HEAD", "HEAD~3")
    result = check(d, clean=True)
    assert result.passed, result.failures
    assert result.evidence["in_progress_operations"] == ["bisect"]
    assert result.evidence["detached_head"] is True

    d = repo(tmp_path, "rebase")
    git(d, "checkout", "-qb", "side")
    (d / "s.txt").write_text("s\n")
    git(d, "add", ".")
    git(d, "commit", "-qm", "side")
    git(d, "checkout", "-q", "main")
    (d / "m.txt").write_text("m\n")
    git(d, "add", ".")
    git(d, "commit", "-qm", "main2")
    git(d, "checkout", "-q", "side")
    env = {**ENV, "GIT_SEQUENCE_EDITOR": "sed -i '1i break'"}
    proc = subprocess.run(["git", "-C", str(d), "rebase", "-i",
                           "main"], capture_output=True,
                          text=True, env=env)
    assert proc.returncode == 0, proc.stderr
    result = check(d, clean=True)
    assert result.passed, result.failures
    assert result.evidence["in_progress_operations"] == ["rebase"]


def test_submodule_in_progress_named(tmp_path):
    d = add_submodule(tmp_path)
    sub = d / "sub"
    git(sub, "checkout", "-qb", "side")
    (sub / "side.txt").write_text("s\n")
    git(sub, "add", ".")
    git(sub, "commit", "-qm", "side")
    git(sub, "checkout", "-q", "main")
    (sub / "main.txt").write_text("m\n")
    git(sub, "add", ".")
    git(sub, "commit", "-qm", "main2")
    git(sub, "merge", "--no-commit", "-s", "ours", "side")
    # Point the parent gitlink at the submodule HEAD so the
    # only thing to prove is the naming, not pointer dirt.
    git(d, "add", "sub")
    git(d, "commit", "-qm", "bump sub")
    result = check(d, clean=True)
    assert result.passed, result.failures
    assert result.evidence["submodule_in_progress_operations"] == {
        "sub": ["merge"]}


def test_ambiguous_contains_commit_names_resolved_sha(tmp_path):
    d = repo(tmp_path)
    first = git(d, "rev-parse", "HEAD").stdout.strip()
    git(d, "tag", "v1")
    (d / "app.py").write_text("y\n")
    git(d, "commit", "-qam", "second")
    second = git(d, "rev-parse", "HEAD").stdout.strip()
    git(d, "branch", "v1")
    result = check(d, clean=True, contains_commit="v1")
    assert result.passed, result.failures
    # Git resolves the ambiguous name to the tag; the receipt
    # must show that, not leave the branch reading open.
    assert result.evidence["contains_commit_resolved"] == first
    assert result.evidence["contains_commit_ambiguous"] is True
    result = check(d, contains_commit="refs/heads/v1")
    assert result.passed, result.failures
    assert result.evidence["contains_commit_resolved"] == second
    assert "contains_commit_ambiguous" not in result.evidence


def test_local_eol_and_encoding_cannot_hide_edits(tmp_path):
    d = repo(tmp_path, "autocrlf")
    (d / "app.py").write_bytes(b"x = 1\r\n")
    git(d, "config", "core.autocrlf", "true")
    assert not check(d, clean=True).passed

    d = repo(tmp_path, "encoding")
    (d / ".git" / "info" / "attributes").write_text(
        "app.py working-tree-encoding=UTF-16\n")
    (d / "app.py").write_bytes("x = 1\n".encode("utf-16"))
    assert not check(d, clean=True).passed

    d = repo(tmp_path, "ident", files={"app.py": "$Id$\n"})
    (d / ".git" / "info" / "attributes").write_text("app.py ident\n")
    (d / "app.py").write_text(
        "$Id: deadbeefdeadbeefdeadbeefdeadbeefdeadbeef $\n")
    assert not check(d, clean=True).passed


def test_ignored_named_and_huge_ignored_capped(tmp_path):
    d = repo(tmp_path, "ignored", files={
        "app.py": "x\n", ".gitignore": "*.log\nbuild/\n"})
    (d / "newdir").mkdir()
    (d / "newdir" / "a.log").write_text("x")
    (d / "build").mkdir()
    for i in range(5):
        (d / "build" / f"f{i}").write_text("x")
    result = check(d, clean=True)
    assert result.passed, result.failures
    assert "newdir/a.log" in result.evidence["ignored_files"]
    assert "build/" in result.evidence["ignored_files"]
    assert result.evidence["ignored_files_count"] == 2

    d = repo(tmp_path, "huge", files={
        "app.py": "x\n", ".gitignore": "*.log\n"})
    for i in range(150):
        (d / f"f{i}.log").write_text("x")
    result = check(d, clean=True)
    assert result.passed, result.failures
    assert result.evidence["ignored_files_count"] == 150
    assert len(result.evidence["ignored_files"]) == 100
    assert result.evidence["ignored_files_truncated"] == 50


def test_counting_pins_typechange_mode_case_intent(tmp_path):
    d = repo(tmp_path, "intent")
    (d / "new.txt").write_text("hi\n")
    git(d, "add", "-N", "new.txt")
    (d / "new.txt").unlink()
    assert not check(d, clean=True).passed

    d = repo(tmp_path, "typechange")
    (d / "app.py").unlink()
    os.symlink("/etc/hostname", d / "app.py")
    git(d, "add", "app.py")
    result = check(d, changed_files_max=1)
    assert result.passed, result.failures
    assert result.evidence["changed_files"] == 1

    d = repo(tmp_path, "mode")
    os.chmod(d / "app.py", 0o755)
    git(d, "add", "app.py")
    os.chmod(d / "app.py", 0o644)
    result = check(d, clean=True)
    assert not result.passed
    assert result.evidence["changed_files"] == 1

    d = repo(tmp_path, "case")
    git(d, "mv", "app.py", "App.py")
    result = check(d, changed_files_max=1)
    assert result.passed, result.failures
    assert result.evidence["changed_files"] == 1

    if sys.platform.startswith("linux"):
        d = repo(tmp_path, "casetwin")
        (d / "App.py").write_text("twin\n")
        git(d, "config", "core.ignorecase", "true")
        assert not check(d, clean=True).passed


def test_submodule_pointer_plus_dirty_counts_both(tmp_path):
    d = add_submodule(tmp_path, "staged")
    (d / "sub" / "app.py").write_text("v2\n")
    git(d / "sub", "commit", "-qam", "v2")
    git(d, "add", "sub")
    (d / "sub" / "new.txt").write_text("dirty\n")
    result = check(d, clean=True)
    assert not result.passed
    assert result.evidence["changed_files"] == 2

    d = add_submodule(tmp_path, "moved")
    (d / "sub" / "app.py").write_text("v2\n")
    git(d / "sub", "commit", "-qam", "v2")
    (d / "sub" / "new.txt").write_text("dirty\n")
    result = check(d, clean=True)
    assert not result.passed
    assert result.evidence["changed_files"] == 2


def test_split_index_conflict_stash_and_dates(tmp_path):
    d = repo(tmp_path, "split")
    git(d, "config", "core.splitIndex", "true")
    git(d, "update-index", "--split-index")
    git(d, "update-index", "--assume-unchanged", "app.py")
    (d / "app.py").write_text("evil\n")
    result = check(d, clean=True)
    assert not result.passed
    assert result.evidence["hidden_index_entries"] == ["app.py"]

    d = repo(tmp_path, "conflict")
    git(d, "checkout", "-qb", "side")
    (d / "app.py").write_text("side\n")
    git(d, "commit", "-qam", "side")
    git(d, "checkout", "-q", "main")
    (d / "app.py").write_text("main\n")
    git(d, "commit", "-qam", "main2")
    git(d, "merge", "side", check=False)
    # The hidden bit cannot be set on an unmerged path, and the
    # three index stages count as one changed file.
    assert git(d, "update-index", "--skip-worktree", "app.py",
               check=False).returncode != 0
    result = check(d, clean=True)
    assert not result.passed
    assert result.evidence["changed_files"] == 1
    assert result.evidence["in_progress_operations"] == ["merge"]

    d = repo(tmp_path, "stash")
    (d / "new.txt").write_text("x\n")
    git(d, "stash", "-q", "-u")
    result = check(d, clean=True)
    assert result.passed, result.failures
    assert result.evidence["stash_entries"] == 1

    d = repo(tmp_path, "dates")
    (d / "app.py").write_text("y\n")
    env = {**ENV, "GIT_AUTHOR_DATE": "@1112911993 +0000",
           "GIT_COMMITTER_DATE": "@4102444800 +0000"}
    git(d, "commit", "-qam", "dated", env=env)
    result = check(d, clean=True)
    assert result.passed, result.failures
    assert result.evidence["head_author_time"] == 1112911993
    assert result.evidence["head_committer_time"] == 4102444800
