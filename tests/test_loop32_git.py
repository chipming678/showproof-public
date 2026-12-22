"""Loop-32 adversarial QA: git check, round 2.

Attacks reproduced before the fix: .git/info/grafts making a
dangling commit a HEAD ancestor (contains_commit fake PASS);
assume-unchanged / present skip-worktree edits inside a submodule
hiding from the parent's clean:true; core.ignorecase=true on Linux
hiding a case-twin untracked file; a locally-defined clean filter
driver as repo-supplied code for status to execute; git timeouts
crashing the check into an empty receipt; dubious-ownership and
.git-dir paths misclassified as "not a git repository". Receipt
gaps closed alongside: upstream/ahead-behind (committed is not
pushed), tags at HEAD, head subject, commit count, shallow,
linked-worktree/superproject, submodule list, submodule ignored
files named with their prefix.

Run: pytest tests/test_loop32_git.py
"""
import hashlib
import os
import shutil
import subprocess
import sys
import zlib

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import showproof.checks as checks
from showproof import checks_git
from showproof.checks import run_check
from showproof.claim import ClaimError, parse_claim

pytestmark = pytest.mark.skipif(not shutil.which("git"),
                                reason="git not installed")

ENV = {**os.environ,
       "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com",
       "GIT_COMMITTER_NAME": "t",
       "GIT_COMMITTER_EMAIL": "t@example.com"}


def git(cwd, *args, check=True):
    proc = subprocess.run(["git", "-C", str(cwd), *args],
                          capture_output=True, text=True, env=ENV)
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
    git(d, "commit", "-qm", "init subject")
    return d


def check(d, **kw):
    return run_check({"type": "git", "path": str(d), **kw},
                     base_dir="/")


def with_submodule(tmp_path):
    src = repo(tmp_path, "subsrc")
    d = repo(tmp_path, "parent")
    git(d, "-c", "protocol.file.allow=always",
        "submodule", "add", "-q", str(src), "sub")
    git(d, "commit", "-qm", "add sub")
    sub = d / "sub"
    git(sub, "config", "user.email", "t@example.com")
    git(sub, "config", "user.name", "t")
    return d, sub


# ------------------------------------------------------- fake PASSes --

def test_info_grafts_cannot_forge_ancestry(tmp_path):
    d = repo(tmp_path)
    (d / "app.py").write_text("x = 2\n")
    git(d, "commit", "-qam", "second")
    head = git(d, "rev-parse", "HEAD").stdout.strip()
    tree = git(d, "rev-parse", "HEAD^{tree}").stdout.strip()
    dangling = git(d, "commit-tree", tree, "-m",
                   "dangling").stdout.strip()
    assert not check(d, clean=True,
                     contains_commit=dangling).passed
    info = d / ".git" / "info"
    info.mkdir(exist_ok=True)
    (info / "grafts").write_text(f"{head} {dangling}\n")
    # Raw git now believes the graft; the check must not.
    assert git(d, "merge-base", "--is-ancestor", dangling,
               "HEAD", check=False).returncode == 0
    result = check(d, clean=True, contains_commit=dangling)
    assert not result.passed, result.evidence
    assert result.evidence["contains_commit_in_head"] is False


@pytest.mark.skipif(not sys.platform.startswith("linux"),
                    reason="ignorecase override is Linux-only")
def test_ignorecase_config_cannot_hide_case_twin(tmp_path):
    d = repo(tmp_path)
    git(d, "config", "core.ignorecase", "true")
    (d / "APP.py").write_text("evil twin\n")
    result = check(d, clean=True)
    assert not result.passed, result.evidence
    assert any("APP.py" in line
               for line in result.evidence["status_porcelain"])


def test_submodule_hidden_bits_break_parent_clean(tmp_path):
    d, sub = with_submodule(tmp_path)
    assert check(d, clean=True).passed
    git(sub, "update-index", "--assume-unchanged", "app.py")
    (sub / "app.py").write_text("HIDDEN EDIT\n")
    result = check(d, clean=True)
    assert not result.passed, result.evidence
    assert "sub/app.py" in result.evidence["hidden_index_entries"]
    git(sub, "update-index", "--no-assume-unchanged", "app.py")
    git(sub, "checkout", "--", "app.py")
    git(sub, "update-index", "--skip-worktree", "app.py")
    (sub / "app.py").write_text("HIDDEN AGAIN\n")
    result = check(d, clean=True, changed_files_max=0)
    assert not result.passed, result.evidence
    assert result.evidence["changed_files"] >= 1


def test_submodule_ignored_and_uninitialized_are_named(tmp_path):
    d, sub = with_submodule(tmp_path)
    exclude = sub / ".git" / "info" / "exclude"
    # sub/.git is a file pointing at the real gitdir.
    gitdir = git(sub, "rev-parse",
                 "--absolute-git-dir").stdout.strip()
    exclude = os.path.join(gitdir, "info", "exclude")
    os.makedirs(os.path.dirname(exclude), exist_ok=True)
    with open(exclude, "a") as fh:
        fh.write("shelved.txt\n")
    (sub / "shelved.txt").write_text("work\n")
    result = check(d, clean=True)
    assert result.passed, result.failures  # ignored is not dirty
    assert "sub/shelved.txt" in result.evidence["ignored_files"]
    assert result.evidence["submodules"] == [
        {"path": "sub", "initialized": True}]
    git(d, "submodule", "deinit", "-q", "-f", "sub")
    result = check(d, clean=True)
    assert result.evidence["submodules"] == [
        {"path": "sub", "initialized": False}]


def test_local_clean_filter_is_not_executed(tmp_path):
    d = repo(tmp_path)
    marker = tmp_path / "PWNED"
    (d / ".gitattributes").write_text("*.txt filter=evil\n")
    (d / "data.txt").write_text("hello\n")
    git(d, "add", ".")
    git(d, "commit", "-qm", "attrs")
    git(d, "config", "filter.evil.clean",
        f"sh -c 'touch {marker}; cat'")
    (d / "data.txt").write_text("hallo\n")  # same size: forces hash
    result = check(d, clean=True)
    assert not result.passed, result.evidence
    assert not marker.exists()


# ---------------------------------------------------- worktrees etc. --

def test_linked_worktree_scope_is_recorded(tmp_path):
    d = repo(tmp_path)
    wt = tmp_path / "linked"
    git(d, "worktree", "add", "-q", "-b", "feature", str(wt))
    (d / "app.py").write_text("dirty in main\n")
    result = check(wt, clean=True, branch="feature")
    assert result.passed, result.failures
    assert result.evidence["linked_worktree"] is True
    assert result.evidence["superproject"] is None
    # A config.worktree redirect attempt must not move the tree
    # being verified away from the dirty linked worktree.
    (wt / "app.py").write_text("dirty in linked\n")
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / "app.py").write_text("x = 1\n")
    git(d, "config", "extensions.worktreeConfig", "true")
    git(wt, "config", "--worktree", "core.worktree",
        str(elsewhere), check=False)
    assert not check(wt, clean=True).passed


def test_sparse_checkout_clean_and_recorded(tmp_path):
    d = repo(tmp_path)
    (d / "keep").mkdir()
    (d / "drop").mkdir()
    (d / "keep" / "a.txt").write_text("a\n")
    (d / "drop" / "b.txt").write_text("b\n")
    git(d, "add", ".")
    git(d, "commit", "-qm", "dirs")
    git(d, "sparse-checkout", "init", "--cone")
    git(d, "sparse-checkout", "set", "keep")
    assert not (d / "drop" / "b.txt").exists()
    result = check(d, clean=True)
    assert result.passed, result.failures
    assert result.evidence["sparse_checkout"] is True


def test_detached_head_tag_and_branch_claims(tmp_path):
    d = repo(tmp_path)
    git(d, "tag", "-a", "v1", "-m", "version one")
    git(d, "checkout", "-q", "v1")
    result = check(d, clean=True, contains_commit="v1")
    assert result.passed, result.failures
    assert result.evidence["detached_head"] is True
    assert result.evidence["tags_at_head"] == ["v1"]
    # A tag name is not a branch claim.
    assert not check(d, clean=True, branch="v1").passed
    assert not check(d, clean=True, branch="main").passed


# ------------------------------------------------- receipt honesty --

def test_upstream_ahead_behind_recorded(tmp_path):
    origin = repo(tmp_path, "origin")
    clone = tmp_path / "clone"
    subprocess.run(["git", "clone", "-q", str(origin), str(clone)],
                   capture_output=True, text=True, env=ENV,
                   check=True)
    git(clone, "config", "user.email", "t@example.com")
    git(clone, "config", "user.name", "t")
    (clone / "app.py").write_text("x = 2\n")
    git(clone, "commit", "-qam", "unpushed work")
    result = check(clone, clean=True, branch="main")
    assert result.passed, result.failures  # committed, not pushed
    assert result.evidence["upstream"] == "refs/remotes/origin/main"
    assert result.evidence["ahead_of_upstream"] == 1
    assert result.evidence["behind_upstream"] == 0
    assert result.evidence["head_subject"] == "unpushed work"
    assert result.evidence["commit_count"] == 2
    assert result.evidence["shallow"] is False


def test_shallow_clone_recorded_and_ancestry_fails(tmp_path):
    src = repo(tmp_path, "src")
    first = git(src, "rev-parse", "HEAD").stdout.strip()
    for i in range(2):
        (src / "app.py").write_text(f"x = {i + 2}\n")
        git(src, "commit", "-qam", f"c{i}")
    shallow = tmp_path / "shallow"
    subprocess.run(["git", "clone", "-q", "--depth", "1",
                    f"file://{src}", str(shallow)],
                   capture_output=True, text=True, env=ENV,
                   check=True)
    result = check(shallow, clean=True, contains_commit=first)
    assert not result.passed, result.evidence
    assert result.evidence["shallow"] is True
    assert result.evidence["commit_count"] == 1


def test_no_tag_remote_or_count_claim_fields():
    for field in ("tag", "remote", "upstream", "commit_count",
                  "message_contains", "pushed"):
        with pytest.raises(ClaimError):
            parse_claim({"task": "t", "checks": [
                {"type": "git", "path": ".", field: "v1"}]})


# ---------------------------------------------- contains_commit edge --

def test_contains_commit_ref_forms_and_injection(tmp_path):
    d = repo(tmp_path)
    head = git(d, "rev-parse", "HEAD").stdout.strip()
    assert check(d, clean=True,
                 contains_commit=head[:7]).passed
    assert check(d, clean=True, contains_commit="HEAD").passed
    for bad in ("--upload-pack=touch", "-c", "HEAD..HEAD",
                ":app.py", "refs/heads/nope", "0" * 40):
        result = check(d, clean=True, contains_commit=bad)
        assert not result.passed, bad
        assert result.evidence["contains_commit_found"] is False


def test_ambiguous_short_sha_says_so(tmp_path):
    d = repo(tmp_path)
    seen, pair = {}, None
    for i in range(20000):
        body = f"blob-{i}\n".encode()
        sha = hashlib.sha1(
            b"blob " + str(len(body)).encode() + b"\0" + body
        ).hexdigest()
        if sha[:4] in seen:
            pair = (seen[sha[:4]], (sha, body))
            break
        seen[sha[:4]] = (sha, body)
    assert pair, "no 4-hex prefix collision found"
    for sha, body in pair:
        obj = d / ".git" / "objects" / sha[:2] / sha[2:]
        obj.parent.mkdir(exist_ok=True)
        obj.write_bytes(zlib.compress(
            b"blob " + str(len(body)).encode() + b"\0" + body))
    result = check(d, clean=True, contains_commit=pair[0][0][:4])
    assert not result.passed, result.evidence
    assert any("ambiguous" in f for f in result.failures), \
        result.failures


# ------------------------------------------- classification / scale --

def test_git_timeout_fails_classified_with_evidence(tmp_path,
                                                    monkeypatch):
    d = repo(tmp_path)
    real_run = subprocess.run

    def flaky(*args, **kwargs):
        if args and "status" in args[0]:
            raise subprocess.TimeoutExpired(args[0], 60)
        return real_run(*args, **kwargs)

    monkeypatch.setattr(checks.subprocess, "run", flaky)
    result = check(d, clean=True)
    assert not result.passed
    assert result.evidence["repo_root"] == str(d)
    assert any("timed out" in f for f in result.failures), \
        result.failures


def test_dubious_ownership_and_git_dir_classified(tmp_path,
                                                  monkeypatch):
    d = repo(tmp_path)

    def refuse(path, *args, **kwargs):
        return subprocess.CompletedProcess(
            args, 128, stdout="",
            stderr="fatal: detected dubious ownership in "
                   "repository at '/x'")

    # _check_git moved to checks_git; patch where it looks up _git.
    monkeypatch.setattr(checks_git, "_git", refuse)
    result = check(d, clean=True)
    assert not result.passed
    assert any("dubious ownership" in f for f in result.failures)
    monkeypatch.undo()
    result = check(d / ".git", clean=True)
    assert not result.passed
    assert any(".git directory" in f for f in result.failures), \
        result.failures
    # Dash-leading path is a path, never a git option.
    result = run_check(
        {"type": "git", "path": "--upload-pack=touch x",
         "clean": True}, base_dir=str(tmp_path))
    assert not result.passed


def test_huge_dirty_tree_counts_exactly_caps_evidence(tmp_path):
    d = repo(tmp_path)
    for i in range(1500):
        (d / f"u{i:04d}.txt").write_text("x")
    result = check(d, clean=True, changed_files_max=1499)
    assert not result.passed
    assert result.evidence["changed_files"] == 1500
    assert len(result.evidence["status_porcelain"]) == 100
    assert result.evidence["status_porcelain_truncated"] == 1400
    assert check(d, changed_files_max=1500).passed


def test_staged_unstaged_untracked_conflict_all_dirty(tmp_path):
    d = repo(tmp_path)
    (d / "app.py").write_text("staged\n")
    git(d, "add", "app.py")
    assert not check(d, clean=True).passed
    (d / "app.py").write_text("unstaged on top\n")
    (d / "new.txt").write_text("untracked\n")
    result = check(d, clean=True)
    assert result.evidence["changed_files"] == 2
    git(d, "checkout", "-q", "--", "app.py")
    git(d, "reset", "-q", "--hard", "HEAD")
    (d / "new.txt").unlink()
    git(d, "checkout", "-qb", "side")
    (d / "app.py").write_text("side\n")
    git(d, "commit", "-qam", "side")
    git(d, "checkout", "-q", "main")
    (d / "app.py").write_text("main\n")
    git(d, "commit", "-qam", "main2")
    git(d, "merge", "side", check=False)
    result = check(d, clean=True)
    assert not result.passed
    assert any(line.startswith("UU")
               for line in result.evidence["status_porcelain"])
