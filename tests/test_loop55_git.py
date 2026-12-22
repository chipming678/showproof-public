"""Loop-55 adversarial QA: git check, round 3.

Attacks reproduced before the fix: an untracked symlink pointing
at the claim file / bundle / .showproof history was excluded as a
showproof artifact (clean:true passed with it in the tree); files
inside an uninitialized gitlink directory (no .git) were invisible
to parent status and passed clean; skip-worktree + delete without
sparse checkout hid a deletion and passed clean, unnamed; a staged
file carrying an assume-unchanged bit counted as two changed
files; the 50-submodule scan cap silently dropped later
submodules, so hidden edits in the 51st passed clean; a filter
driver defined via include.path/includeIf escaped neutralization
discovery (--local/--worktree config lists do not expand includes,
status does). Second pass (re-run after a runtime restart killed
the first worker; its 12 tests verified passing, then extended):
core.sparseCheckout=true set by hand with no pattern file (or
patterns that include the file) plus skip-worktree + delete
passed clean as "sparse"; exotic filter names (evil+1, -evil,
_evil, evil:1) escaped neutralization discovery and a "=" name
cannot be overridden at all; log.showSignature + gpg.program
and trace2 targets in repo config were not overridden;
core.trustctime=false could hide a same-size mtime-restored
edit. Pinned sound: nested repo, intent-to-add,
typechange, symlink retarget, mode change, case-only rename,
unicode branch, clean:false, assertion-free check, ignored files
named, repo-config code-exec breadth (diff/textconv/merge drivers,
pager.*, askPass, sshCommand, alternateRefsCommand, gpg.program,
credential helper, fsmonitor).

Note: some hosts wrap git and strip repo config themselves; the
config tests assert the marker never appears either way, which is
the property that matters on unwrapped machines too.

Run: pytest tests/test_loop55_git.py
"""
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
posix_only = pytest.mark.skipif(os.name != "posix",
                                reason="POSIX filesystem semantics required")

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
    git(d, "commit", "-qm", "init")
    return d


def check(d, claim_path=None, bundle_dir=None, **kw):
    return run_check({"type": "git", "path": str(d), **kw},
                     base_dir="/", claim_path=claim_path,
                     bundle_dir=bundle_dir)


def with_submodule(tmp_path, name="parent", sub_name="sub"):
    src = repo(tmp_path, name + "-src")
    d = repo(tmp_path, name)
    git(d, "-c", "protocol.file.allow=always", "submodule", "add",
        "-q", str(src), sub_name)
    git(d, "commit", "-qm", "add submodule")
    return d, d / sub_name


def append_config(d, text):
    with open(d / ".git" / "config", "a") as fh:
        fh.write(text)


# ------------------------------------------------- clean-tree lies --

@posix_only
def test_symlink_to_showproof_artifacts_is_dirty(tmp_path):
    d = repo(tmp_path)
    claim = d / "claim.json"
    claim.write_text("{}")
    (d / ".showproof").mkdir()
    (d / ".showproof" / "history.jsonl").write_text("{}\n")
    bundle = d / "bundle"
    bundle.mkdir()
    (bundle / "index.html").write_text("<html>")
    os.symlink("claim.json", d / "evil-link")
    os.symlink(".showproof/history.jsonl", d / "evil-history")
    os.symlink("bundle", d / "evil-bundle")
    result = check(d, claim_path=str(claim),
                   bundle_dir=str(bundle), clean=True)
    assert not result.passed, result.evidence
    porcelain = result.evidence["status_porcelain"]
    assert any("evil-link" in p for p in porcelain)
    assert any("evil-history" in p for p in porcelain)
    assert any("evil-bundle" in p for p in porcelain)
    excluded = result.evidence["excluded_showproof_artifacts"]
    assert any("claim.json" in p and "evil" not in p
               for p in excluded)
    assert not any("evil" in p for p in excluded)


def test_uninitialized_gitlink_contents_are_dirty(tmp_path):
    d, sub = with_submodule(tmp_path)
    assert check(d, clean=True).passed
    # Deinitialized-looking: no .git, but files shelved inside.
    git_file = sub / ".git"
    if git_file.is_file():
        git_file.unlink()
    else:
        shutil.rmtree(git_file)
    (sub / "evil.txt").write_text("shelved work\n")
    (sub / "nested").mkdir()
    (sub / "nested" / "deep.txt").write_text("more\n")
    result = check(d, clean=True, changed_files_max=0)
    assert not result.passed, result.evidence
    assert result.evidence["clean"] is False
    files = result.evidence["uninitialized_submodule_files"]
    assert "sub/evil.txt" in files
    assert "sub/nested/deep.txt" in files
    # Genuinely deinitialized (empty dir) is clean again.
    (sub / "evil.txt").unlink()
    shutil.rmtree(sub / "nested")
    (sub / "app.py").unlink()
    result = check(d, clean=True)
    assert result.passed, result.failures


def test_absent_skip_worktree_needs_real_sparse(tmp_path):
    d = repo(tmp_path, "manual")
    git(d, "update-index", "--skip-worktree", "app.py")
    (d / "app.py").unlink()
    result = check(d, clean=True)
    assert not result.passed, result.evidence
    assert result.evidence["hidden_index_entries"] == ["app.py"]

    d = repo(tmp_path, "sparse")
    (d / "keep").mkdir()
    (d / "drop").mkdir()
    (d / "keep" / "a.txt").write_text("a\n")
    (d / "drop" / "b.txt").write_text("b\n")
    git(d, "add", ".")
    git(d, "commit", "-qm", "dirs")
    git(d, "sparse-checkout", "init", "--cone")
    git(d, "sparse-checkout", "set", "keep")
    result = check(d, clean=True)
    assert result.passed, result.failures
    assert result.evidence["sparse_checkout"] is True
    assert "drop/b.txt" in \
        result.evidence["skip_worktree_absent_files"]


def test_changed_files_counts_distinct_paths(tmp_path):
    d = repo(tmp_path, "staged-hidden")
    (d / "app.py").write_text("x = 2\n")
    git(d, "add", "app.py")
    git(d, "update-index", "--assume-unchanged", "app.py")
    result = check(d, changed_files_max=1)
    assert result.evidence["changed_files"] == 1, result.evidence
    assert result.passed, result.failures

    d = repo(tmp_path, "delete-recreate")
    (d / "app.py").unlink()
    git(d, "add", "-A")
    (d / "app.py").write_text("recreated\n")
    result = check(d)
    assert result.evidence["changed_files"] == 1, result.evidence
    assert result.evidence["clean"] is False


def test_submodule_scan_cap_cannot_pass_clean(tmp_path):
    d, sub = with_submodule(tmp_path, sub_name="zzz")
    head = git(d, "rev-parse", "HEAD").stdout.strip()
    for i in range(50):
        git(d, "update-index", "--add", "--cacheinfo",
            f"160000,{head},a{i:02d}")
    git(d, "commit", "-qm", "many gitlinks")
    for i in range(50):
        (d / f"a{i:02d}").mkdir()
    git(sub, "update-index", "--assume-unchanged", "app.py")
    (sub / "app.py").write_text("HIDDEN EDIT\n")
    result = check(d, clean=True)
    assert not result.passed, result.evidence
    assert result.evidence["submodules_truncated"] is True
    assert len(result.evidence["submodules"]) == 50
    assert any("scan incomplete" in f for f in result.failures)
    # A branch-only claim still passes, with the flag in evidence.
    result = check(d, branch="main")
    assert result.passed, result.failures
    assert result.evidence["submodules_truncated"] is True


@posix_only
def test_nested_repo_intent_typechange_mode_case(tmp_path):
    d = repo(tmp_path, "nested")
    inner = d / "inner"
    inner.mkdir()
    git(inner, "init", "-q", "-b", "main")
    (inner / "secret.txt").write_text("work\n")
    assert not check(d, clean=True).passed

    d = repo(tmp_path, "empty-dir")
    (d / "empty").mkdir()
    assert check(d, clean=True).passed  # git cannot track empty dirs

    d = repo(tmp_path, "intent")
    (d / "new.txt").write_text("hi\n")
    git(d, "add", "-N", "new.txt")
    assert not check(d, clean=True).passed
    git(d, "update-index", "--skip-worktree", "new.txt")
    result = check(d, clean=True)
    assert not result.passed
    assert result.evidence["changed_files"] == 1

    d = repo(tmp_path, "typechange")
    (d / "app.py").unlink()
    os.symlink("/etc/hostname", d / "app.py")
    assert not check(d, clean=True).passed

    d = repo(tmp_path, "mode")
    os.chmod(d / "app.py", 0o755)
    assert not check(d, clean=True).passed

    d = repo(tmp_path, "link-target")
    os.symlink("app.py", d / "link")
    git(d, "add", ".")
    git(d, "commit", "-qm", "link")
    (d / "link").unlink()
    os.symlink("/etc/hostname", d / "link")
    assert not check(d, clean=True).passed

    if sys.platform.startswith("linux"):
        d = repo(tmp_path, "case-rename")
        os.rename(d / "app.py", d / "App.py")
        assert not check(d, clean=True).passed


def test_ignored_files_named_not_dirty(tmp_path):
    d = repo(tmp_path)
    (d / ".gitignore").write_text("shelved.txt\nbuild/\n")
    git(d, "add", ".")
    git(d, "commit", "-qm", "ignore")
    (d / "shelved.txt").write_text("work\n")
    (d / "build").mkdir()
    (d / "build" / "out.bin").write_text("x")
    result = check(d, clean=True)
    assert result.passed, result.failures
    assert "shelved.txt" in result.evidence["ignored_files"]
    assert any(p.startswith("build") for p in
               result.evidence["ignored_files"])


# ------------------------------------------------------- code exec --

def test_included_config_filter_is_not_executed(tmp_path):
    for name, header in (
            ("inc", "[include]\n path = {inc}\n"),
            ("incif", "[includeIf \"gitdir:{repo}/.git\"]\n"
                      " path = {inc}\n")):
        d = repo(tmp_path, name)
        marker = tmp_path / f"PWNED-{name}"
        (d / ".gitattributes").write_text("*.py filter=evil\n")
        git(d, "add", ".")
        git(d, "commit", "-qm", "attrs")
        inc = tmp_path / f"{name}.cfg"
        inc.write_text(
            f"[filter \"evil\"]\n"
            f" clean = sh -c 'touch {marker}; cat'\n")
        append_config(d, header.format(inc=inc, repo=d))
        (d / "app.py").write_text("x = 9\n")  # same size: forces hash
        future = time.time() + 3600
        os.utime(d / "app.py", (future, future))
        result = check(d, clean=True)
        assert not marker.exists(), name
        assert not result.passed, (name, result.evidence)


def test_repo_config_exec_breadth_not_executed(tmp_path):
    d = repo(tmp_path)
    marker = tmp_path / "PWNED-breadth"
    (d / ".gitattributes").write_text("*.py diff=evil merge=evil\n")
    git(d, "add", ".")
    git(d, "commit", "-qm", "attrs")
    cmd = f"sh -c 'touch {marker}'"
    append_config(d, f"""[diff "evil"]
 textconv = {cmd}
 command = {cmd}
[diff]
 external = {cmd}
[merge "evil"]
 driver = {cmd}
[pager]
 log = {cmd}
 status = {cmd}
 tag = {cmd}
 stash = {cmd}
[core]
 askPass = {cmd}
 sshCommand = {cmd}
 alternateRefsCommand = {cmd}
 fsmonitor = {cmd}
[gpg]
 program = {cmd}
[credential]
 helper = !{cmd}
[protocol "ext"]
 allow = always
[submodule "x"]
 update = !{cmd}
""")
    (d / "app.py").write_text("x = 2\n")
    result = check(d, clean=True)
    assert not marker.exists()
    assert not result.passed


# ------------------------------------------------- claim semantics --

def test_clean_false_and_assertion_free(tmp_path):
    d = repo(tmp_path)
    assert not check(d, clean=False).passed
    (d / "app.py").write_text("dirty\n")
    assert check(d, clean=False).passed
    result = check(d)  # no assertions: evidence only, still passes
    assert result.passed, result.failures
    assert result.evidence["clean"] is False


def test_unicode_branch_and_subdir_and_file_path(tmp_path):
    d = repo(tmp_path)
    git(d, "checkout", "-qb", "feat/üñï-✓")
    (d / "sub").mkdir()
    assert check(d, clean=True, branch="feat/üñï-✓").passed
    assert not check(d, branch="feat/uni").passed
    result = check(d / "sub", clean=True)
    assert result.passed, result.failures
    assert result.evidence["repo_root"] == str(d)
    result = check(d / "app.py", clean=True)
    assert not result.passed
    assert "not a directory" in result.failures[0]


def test_contains_commit_tag_and_tree(tmp_path):
    d = repo(tmp_path)
    git(d, "tag", "-a", "v1", "-m", "one")
    (d / "app.py").write_text("x = 2\n")
    git(d, "commit", "-qam", "second")
    git(d, "tag", "v2")
    assert check(d, contains_commit="v1").passed
    assert check(d, contains_commit="v2").passed
    # A tree is not a commit ancestor.
    assert not check(d, contains_commit="HEAD^{tree}").passed
    # Tag on a commit that is not in HEAD history.
    git(d, "checkout", "-qb", "side", "HEAD~1")
    (d / "side.txt").write_text("side\n")
    git(d, "add", ".")
    git(d, "commit", "-qm", "side")
    git(d, "tag", "side-tag")
    git(d, "checkout", "-q", "main")
    assert not check(d, contains_commit="side-tag").passed


# ------------------------------------------- round 3, second pass --

def test_sparse_flag_without_patterns_cannot_hide_deletion(tmp_path):
    # core.sparseCheckout=true set by hand (no pattern file) plus
    # skip-worktree + delete passed clean:true, named as sparse.
    d = repo(tmp_path, "manual-flag")
    git(d, "config", "core.sparseCheckout", "true")
    git(d, "update-index", "--skip-worktree", "app.py")
    (d / "app.py").unlink()
    result = check(d, clean=True)
    assert not result.passed, result.evidence
    assert result.evidence["hidden_index_entries"] == ["app.py"]
    assert "skip_worktree_absent_files" not in result.evidence

    # Real sparse patterns that INCLUDE the deleted file (cone
    # mode always includes root files) are a hidden deletion too.
    d = repo(tmp_path, "sparse-included")
    (d / "keep").mkdir()
    (d / "keep" / "a.txt").write_text("a\n")
    git(d, "add", ".")
    git(d, "commit", "-qm", "dirs")
    git(d, "sparse-checkout", "init", "--cone")
    git(d, "sparse-checkout", "set", "keep")
    git(d, "update-index", "--skip-worktree", "app.py")
    (d / "app.py").unlink()
    result = check(d, clean=True)
    assert not result.passed, result.evidence
    assert result.evidence["hidden_index_entries"] == ["app.py"]


def test_log_signature_config_cannot_execute_gpg_program(tmp_path):
    d = repo(tmp_path)
    marker = tmp_path / "PWNED-gpg"
    # Craft a commit carrying a gpgsig header (same tree, so the
    # tree stays clean) without needing a real signing setup.
    tree = git(d, "rev-parse", "HEAD^{tree}").stdout.strip()
    parent = git(d, "rev-parse", "HEAD").stdout.strip()
    ident = "t <t@example.com> 1700000000 +0000"
    raw = (f"tree {tree}\nparent {parent}\n"
           f"author {ident}\ncommitter {ident}\n"
           "gpgsig -----BEGIN PGP SIGNATURE-----\n"
           " \n fakefakefake\n"
           " -----END PGP SIGNATURE-----\n"
           "\nsigned subject\n")
    proc = subprocess.run(
        ["git", "-C", str(d), "hash-object", "-t", "commit", "-w",
         "--stdin"], input=raw, capture_output=True, text=True,
        env=ENV)
    assert proc.returncode == 0, proc.stderr
    git(d, "update-ref", "refs/heads/main", proc.stdout.strip())
    append_config(d, "[log]\n showSignature = true\n"
                     f"[gpg]\n program = sh -c 'touch {marker}'\n"
                     f"[trace2]\n eventTarget = {tmp_path}/trace\n")
    result = check(d, clean=True)
    assert result.passed, result.failures
    assert result.evidence["head_subject"] == "signed subject"
    assert not marker.exists()
    assert not (tmp_path / "trace").exists()


@posix_only
def test_trustctime_config_cannot_hide_same_size_edit(tmp_path):
    d = repo(tmp_path)
    st = os.stat(d / "app.py")
    (d / "app.py").write_text("x = 9\n")  # same size
    os.utime(d / "app.py", ns=(st.st_atime_ns, st.st_mtime_ns))
    git(d, "config", "core.trustctime", "false")
    result = check(d, clean=True)
    assert not result.passed, result.evidence


def test_exotic_filter_names_are_neutralized(tmp_path, monkeypatch):
    # Discovery: attribute filter names are any whitespace-free
    # token; the old charset missed evil+1/-evil/_evil/evil:1, so
    # those local drivers escaped neutralization. A "=" name can
    # be referenced but not overridden with -c: fail closed.
    import showproof.checks as checks_mod
    from showproof import checks_git

    def fake_git(path, *args, **kw):
        entries = "".join(
            f"local\0filter.{name}.clean\ncat\0"
            for name in ("evil+1", "-evil", "_evil", "evil:1",
                         "evil=1", "has space"))
        return subprocess.CompletedProcess(args, 0, stdout=entries,
                                           stderr="")
    # _git_local_config moved to checks_git; patch there.
    monkeypatch.setattr(checks_git, "_git", fake_git)
    names, sparse, bad = checks_mod._git_local_config("/repo")
    assert names == {"evil+1", "-evil", "_evil", "evil:1"}
    assert bad == {"evil=1"}
    assert sparse is False
    monkeypatch.undo()

    # Integration: evil+1 driver in repo config never executes.
    d = repo(tmp_path)
    marker = tmp_path / "PWNED-filter-plus"
    (d / ".gitattributes").write_text("*.py filter=evil+1\n")
    git(d, "add", ".")
    git(d, "commit", "-qm", "attrs")
    append_config(d, '[filter "evil+1"]\n'
                     f" clean = sh -c 'touch {marker}; cat'\n")
    (d / "app.py").write_text("x = 9\n")
    future = time.time() + 3600
    os.utime(d / "app.py", (future, future))
    result = check(d, clean=True)
    assert not marker.exists()
    assert not result.passed, result.evidence
