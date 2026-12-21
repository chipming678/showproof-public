"""Loop-95 adversarial QA: git check, round 4.

Attacks reproduced before the fix: a branch ref file hand-written
to point at a tree object passed clean+branch (status/log exit 0
empty, commit_count 0, tree sha recorded as head_sha); HEAD
symref'd to refs/tags/v1 or refs/remotes/origin/main shortened to
"v1"/"origin/main" and passed a branch claim for a non-branch ref;
a stash inside a submodule was invisible in the parent receipt
(top-level stash was always named); five untracked files inside a
submodule collapsed to the one " M sub" entry, so
changed_files_max: 1 passed; a 300-char HEAD subject was silently
truncated to 200 in evidence; a repo borrowing all its objects
via objects/info/alternates passed clean+contains unnamed; a
partial clone's promisor remote was unnamed and nothing stopped
status/log from lazy-fetching missing objects over the network;
sibling worktrees were unnamed (clean in one tree, dirt in
another, receipt silent). Pinned deliberate: CRLF-only edits read
dirty even under text/eol attributes or .git/info/attributes, an
untracked nested repo counts as one changed path, git notes
cannot spoof the HEAD subject, commit dates are recorded but
forgeable and carry no freshness claim, unborn branch named but
never passes.

Run: pytest tests/test_loop95_git.py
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
                          env={**ENV, **(env or {})})
    if check:
        assert proc.returncode == 0, f"{args}: {proc.stderr}"
    return proc


def repo(tmp_path, name="repo"):
    d = tmp_path / name
    d.mkdir(parents=True)
    git(d, "init", "-q", "-b", "main")
    git(d, "config", "user.email", "t@example.com")
    git(d, "config", "user.name", "t")
    (d / "app.py").write_text("x = 1\n")
    git(d, "add", ".")
    git(d, "commit", "-qm", "init")
    return d


def check(d, **kw):
    return run_check({"type": "git", "path": str(d), **kw},
                     base_dir="/")


def with_submodule(tmp_path, name="parent"):
    src = repo(tmp_path, name + "-src")
    d = repo(tmp_path, name)
    git(d, "-c", "protocol.file.allow=always", "submodule", "add",
        "-q", str(src), "sub")
    git(d, "commit", "-qm", "add submodule")
    return d, d / "sub"


def append_config(d, text):
    with open(d / ".git" / "config", "a") as fh:
        fh.write(text)


# --------------------------------------------- HEAD / branch lies --

def test_head_pointing_at_tree_object_cannot_pass(tmp_path):
    d = repo(tmp_path)
    tree = git(d, "rev-parse", "HEAD^{tree}").stdout.strip()
    # update-ref refuses non-commits; a hand-written ref file does
    # not, and plain rev-parse HEAD resolves it.
    (d / ".git" / "refs" / "heads" / "main").write_text(tree + "\n")
    result = check(d, clean=True, branch="main")
    assert not result.passed, result.evidence
    assert result.evidence["head_sha"] is None
    assert result.evidence["head_object"] == tree
    assert any("non-commit" in f for f in result.failures)


def test_head_symref_to_tag_or_remote_ref_is_not_a_branch(tmp_path):
    d = repo(tmp_path)
    git(d, "tag", "v1")
    git(d, "symbolic-ref", "HEAD", "refs/tags/v1")
    result = check(d, clean=True, branch="v1")
    assert not result.passed, result.evidence
    assert result.evidence["branch"] is None
    assert result.evidence["head_ref"] == "refs/tags/v1"
    assert result.evidence["detached_head"] is True
    # Clean alone still passes, with the ref named in evidence.
    assert check(d, clean=True).passed

    git(d, "update-ref", "refs/remotes/origin/main", "HEAD")
    git(d, "symbolic-ref", "HEAD", "refs/remotes/origin/main")
    result = check(d, clean=True, branch="origin/main")
    assert not result.passed, result.evidence
    assert result.evidence["branch"] is None
    assert result.evidence["head_ref"] == "refs/remotes/origin/main"
    assert any("not a branch" in f for f in result.failures)


def test_detached_at_tag_and_unborn_branch_are_honest(tmp_path):
    d = repo(tmp_path)
    git(d, "tag", "v1")
    git(d, "checkout", "-q", "v1")
    result = check(d, clean=True, branch="v1")
    assert not result.passed, result.evidence
    assert result.evidence["branch"] is None
    assert result.evidence["head_ref"] is None

    empty = tmp_path / "empty"
    empty.mkdir()
    git(empty, "init", "-q", "-b", "feature")
    result = check(empty, clean=True, branch="feature")
    assert not result.passed, result.evidence
    assert result.evidence["branch"] == "feature"
    assert result.evidence["head_ref"] == "refs/heads/feature"
    assert result.evidence["head_sha"] is None


def test_notes_cannot_spoof_head_subject(tmp_path):
    d = repo(tmp_path)
    git(d, "notes", "add", "-m", "fake subject: shipped it", "HEAD")
    result = check(d, clean=True, branch="main")
    assert result.passed, result.failures
    assert result.evidence["head_subject"] == "init"


def test_long_subject_truncation_named_and_dates_recorded(tmp_path):
    d = repo(tmp_path)
    (d / "b.txt").write_text("x\n")
    git(d, "add", ".")
    git(d, "commit", "-qm", "S" * 300, env={
        "GIT_AUTHOR_DATE": "@1000000000 +0000",
        "GIT_COMMITTER_DATE": "@1100000000 +0000"})
    result = check(d, clean=True, branch="main")
    # Dates are forgeable receipt context, not a freshness gate:
    # an old-dated commit still passes clean/branch, named as old.
    assert result.passed, result.failures
    assert result.evidence["head_subject"] == "S" * 200
    assert result.evidence["head_subject_truncated"] == 100
    assert result.evidence["head_author_time"] == 1000000000
    assert result.evidence["head_committer_time"] == 1100000000


# ------------------------------------------- submodule accounting --

def test_submodule_stash_is_named(tmp_path):
    d, sub = with_submodule(tmp_path)
    (sub / "app.py").write_text("shelved work\n")
    git(sub, "stash", "push", "-q", "-m", "shelved")
    result = check(d, clean=True, branch="main")
    assert result.passed, result.failures
    assert result.evidence["stash_entries"] == 0
    assert result.evidence["submodule_stash_entries"] == {"sub": 1}


def test_submodule_dirty_files_count_individually(tmp_path):
    d, sub = with_submodule(tmp_path)
    for i in range(5):
        (sub / f"new{i}.txt").write_text("x\n")
    result = check(d, changed_files_max=1)
    assert not result.passed, result.evidence
    assert result.evidence["changed_files"] == 5
    assert check(d, changed_files_max=5).passed
    assert not check(d, clean=True).passed

    # Moved submodule HEAD plus a dirty file: the gitlink change
    # and the file are two distinct changes.
    git(sub, "add", "new0.txt")
    git(sub, "commit", "-qm", "sub work")
    result = check(d, changed_files_max=1)
    assert not result.passed, result.evidence
    assert result.evidence["changed_files"] == 5  # gitlink + 4 left


# ------------------------------------- borrowed / missing objects --

def test_object_alternates_are_named(tmp_path):
    src = repo(tmp_path, "src")
    alt = tmp_path / "alt"
    alt.mkdir()
    git(alt, "init", "-q", "-b", "main")
    (alt / "app.py").write_text("x = 1\n")
    shutil.copy(src / ".git" / "index", alt / ".git" / "index")
    alternates = alt / ".git" / "objects" / "info" / "alternates"
    alternates.parent.mkdir(parents=True, exist_ok=True)
    alternates.write_text(str(src / ".git" / "objects") + "\n")
    head = git(src, "rev-parse", "HEAD").stdout.strip()
    git(alt, "update-ref", "refs/heads/main", head)
    result = check(alt, clean=True, branch="main",
                   contains_commit=head)
    # Shared-clone borrowing is legitimate git; it just must not
    # be invisible in the receipt.
    assert result.passed, result.failures
    assert result.evidence["object_alternates"] == [
        str(src / ".git" / "objects")]


def test_partial_clone_named_and_missing_objects_fail_closed(
        tmp_path):
    d = repo(tmp_path)
    append_config(d, '[extensions]\n\tpartialclone = origin\n'
                     '[remote "origin"]\n'
                     '\turl = https://127.0.0.1:9/x.git\n'
                     '\tpromisor = true\n'
                     '\tpartialclonefilter = tree:0\n')
    result = check(d, clean=True, branch="main")
    assert result.passed, result.failures
    assert result.evidence["partial_clone"] is True
    assert result.evidence["promisor_remotes"] == ["origin"]

    # Remove the HEAD tree object: a promisor lazy fetch would go
    # to the network; transport is disabled, so this fails closed
    # instead of fetching (or passing on a guess).
    tree = git(d, "rev-parse", "HEAD^{tree}").stdout.strip()
    loose = d / ".git" / "objects" / tree[:2] / tree[2:]
    if loose.exists():
        loose.unlink()
        result = check(d, clean=True, branch="main")
        assert not result.passed, result.evidence


# ------------------------------------------------- scope honesty --

def test_sibling_worktrees_are_named(tmp_path):
    d = repo(tmp_path)
    sibling = tmp_path / "sibling"
    git(d, "worktree", "add", "-q", str(sibling))
    (sibling / "app.py").write_text("dirty sibling\n")
    result = check(d, clean=True, branch="main")
    # This tree is clean; the sibling's dirt is out of scope but
    # its existence is in the receipt.
    assert result.passed, result.failures
    assert result.evidence["worktree_count"] == 2
    assert result.evidence["linked_worktree"] is False
    result = check(sibling, clean=True)
    assert not result.passed, result.evidence
    assert result.evidence["worktree_count"] == 2
    assert result.evidence["linked_worktree"] is True


def test_crlf_only_edit_reads_dirty(tmp_path):
    # Committed text/eol attributes and uncommitted
    # .git/info/attributes alike: git reports a CRLF-renormalizing
    # file as modified, so clean:true cannot hide behind them.
    d = repo(tmp_path)
    (d / ".gitattributes").write_text("* text eol=lf\n")
    git(d, "add", ".")
    git(d, "commit", "-qm", "attrs")
    (d / "app.py").write_bytes(b"x = 1\r\n")
    assert not check(d, clean=True).passed

    d2 = repo(tmp_path, "repo2")
    (d2 / ".git" / "info" / "attributes").write_text(
        "* text eol=lf\n")
    (d2 / "app.py").write_bytes(b"x = 1\r\n")
    assert not check(d2, clean=True).passed


def test_untracked_nested_repo_counts_as_one_path(tmp_path):
    # Deliberate limit: git status reports an untracked nested
    # repo as one entry and the check does not walk into it, so
    # changed_files counts it once however much is inside. It
    # still breaks clean.
    d = repo(tmp_path)
    nested = repo(d, "nested")
    for i in range(3):
        (nested / f"f{i}.txt").write_text("x\n")
    result = check(d, clean=True)
    assert not result.passed, result.evidence
    assert result.evidence["changed_files"] == 1
