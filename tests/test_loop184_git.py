"""Loop-184 adversarial QA: git check, round 7.

Defects reproduced before the fix: a deleted blob object left a
stat-clean index, so clean+branch+contains passed over work the
repo no longer held, receipt silent; a deleted parent commit did
the same (commit_count simply absent); a crafted commit-graph
(valid checksum, false parent edge) forged rev-list/commit_count
evidence -- the cache analogue of grafts/replace refs; a .git
symlink to another directory read separate_git_dir: false
(realpath comparison), and symlinked .git/objects borrowed a
superset repo unnamed, unlike alternates. Config attacks the
sandbox wrapper strips (core.indexFile redirect, per-protocol
protocol.*.allow beating generic protocol.allow=never,
core.warnAmbiguousRefs=false silencing the ambiguity warning,
repo-local core.attributesFile defining attributes from outside
the repo) are pinned at argv/env level. The LFS-pointer sniff
opened every small tracked file; it now check-attrs first and
opens only filter=lfs files. Pinned sound: .gitignore negation
(negated file dirty, sibling ignored+named), tracked symlink
retarget and executable-bit flip read dirty, no signed/author/
diffstat claim fields exist (unknown fields rejected).

Run: pytest tests/test_loop184_git.py
"""
import hashlib
import os
import shutil
import struct
import subprocess
import sys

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
POINTER = ("version https://git-lfs.github.com/spec/v1\n"
           "oid sha256:" + "a" * 64 + "\nsize 12345\n")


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


def append_config(d, text):
    with open(d / ".git" / "config", "a") as fh:
        fh.write(text)


def delete_object(d, sha):
    loose = d / ".git" / "objects" / sha[:2] / sha[2:]
    assert loose.exists(), "expected a loose object to delete"
    loose.chmod(0o644)
    loose.unlink()


def test_missing_blob_cannot_pass_clean(tmp_path):
    d = repo(tmp_path)
    blob = git(d, "rev-parse", "HEAD:app.py").stdout.strip()
    delete_object(d, blob)
    result = check(d, clean=True, branch="main",
                   contains_commit="HEAD")
    assert not result.passed, result.evidence
    assert result.evidence["missing_objects"] == ["app.py"]
    assert result.evidence["missing_objects_count"] == 1
    assert result.evidence["clean"] is True  # index/worktree agree
    # A branch-only claim judges itself; the hole is still named.
    result = check(d, branch="main")
    assert result.passed, result.failures
    assert result.evidence["missing_objects"] == ["app.py"]


def test_missing_blob_in_partial_clone_is_named_not_failed(tmp_path):
    d = repo(tmp_path)
    append_config(d, '[extensions]\n\tpartialclone = origin\n'
                     '[remote "origin"]\n'
                     '\turl = https://127.0.0.1:9/x.git\n'
                     '\tpromisor = true\n')
    blob = git(d, "rev-parse", "HEAD:app.py").stdout.strip()
    delete_object(d, blob)
    result = check(d, clean=True, branch="main")
    assert result.passed, result.failures
    assert result.evidence["partial_clone"] is True
    assert result.evidence["missing_objects"] == ["app.py"]


def test_missing_parent_history_unreadable(tmp_path):
    d = repo(tmp_path)
    (d / "app.py").write_text("x = 2\n")
    git(d, "commit", "-qam", "second")
    parent = git(d, "rev-parse", "HEAD~1").stdout.strip()
    delete_object(d, parent)
    result = check(d, clean=True, branch="main")
    assert not result.passed, result.evidence
    assert result.evidence["history_unreadable"] is True
    assert "commit_count" not in result.evidence
    assert any("history is unreadable" in f or "missing" in f
               for f in result.failures)


def test_tampered_commit_graph_cannot_forge_count(tmp_path):
    d = repo(tmp_path)
    for n in (2, 3):
        (d / "app.py").write_text(f"x = {n}\n")
        git(d, "commit", "-qam", f"commit {n}")
    head = git(d, "rev-parse", "HEAD").stdout.strip()
    parent = git(d, "rev-parse", "HEAD~1").stdout.strip()
    tree = git(d, "rev-parse", "HEAD^{tree}").stdout.strip()
    dangling = git(d, "commit-tree", tree, "-m", "dangling",
                   env={"GIT_AUTHOR_DATE": "2020-01-01T00:00:00Z",
                        "GIT_COMMITTER_DATE":
                            "2020-01-01T00:00:00Z"}).stdout.strip()
    git(d, "tag", "tmpdangle", dangling)
    proc = git(d, "commit-graph", "write", "--reachable",
               check=False)
    if proc.returncode != 0:
        pytest.skip("git without commit-graph write")
    git(d, "tag", "-d", "tmpdangle")
    graph = d / ".git" / "objects" / "info" / "commit-graph"
    data = bytearray(graph.read_bytes())
    assert data[:4] == b"CGPH"
    hash_len = 20 if data[5] == 1 else 32
    chunks = {}
    for i in range(data[6] + 1):
        off = 8 + i * 12
        chunks[bytes(data[off:off + 4])] = struct.unpack(
            ">Q", data[off + 4:off + 12])[0]
    fanout = chunks[b"OIDF"]
    n = struct.unpack(
        ">I", data[fanout + 255 * 4:fanout + 256 * 4])[0]
    oidl, cdat = chunks[b"OIDL"], chunks[b"CDAT"]
    oids = [bytes(data[oidl + i * hash_len:
                       oidl + (i + 1) * hash_len]).hex()
            for i in range(n)]
    entry = hash_len + 16
    # Forge HEAD's parent edge to the dangling root and reseal.
    struct.pack_into(">I", data,
                     cdat + oids.index(head) * entry + hash_len,
                     oids.index(dangling))
    digest = hashlib.sha1 if hash_len == 20 else hashlib.sha256
    data[-hash_len:] = digest(bytes(data[:-hash_len])).digest()
    graph.chmod(0o644)
    graph.write_bytes(bytes(data))
    # Sanity: raw git trusts the cache for rev-list.
    assert git(d, "rev-list", "--count", "HEAD").stdout.strip() \
        in ("2", "3")
    result = check(d, clean=True, branch="main",
                   contains_commit=parent)
    assert result.passed, result.failures
    assert result.evidence["commit_count"] == 3
    result = check(d, contains_commit=dangling)
    assert not result.passed, result.evidence


def test_config_redirects_pinned_at_argv_and_env(tmp_path,
                                                 monkeypatch):
    # The sandbox git wrapper strips these keys from repo config
    # before git sees them, so behaviour here cannot prove the
    # pins; real git honours core.indexFile (index redirect),
    # protocol.<name>.allow over generic protocol.allow,
    # core.warnAmbiguousRefs=false (silences the ambiguity
    # warning contains_commit detection reads), and trusts the
    # commit-graph/multi-pack-index caches.
    seen = []

    def fake_run(argv, **kw):
        seen.append((argv, kw))
        return subprocess.CompletedProcess(argv, 0, "", "")

    monkeypatch.setattr(checks.subprocess, "run", fake_run)
    checks._git(str(tmp_path), "status", "--porcelain=v1")
    argv, kw = seen[0]
    for override in ("core.indexFile=", "core.commitGraph=false",
                     "core.multiPackIndex=false",
                     "core.warnAmbiguousRefs=true",
                     "protocol.allow=never"):
        assert override in argv
    assert kw["env"]["GIT_ALLOW_PROTOCOL"] == ""


def test_local_attributes_file_detected_and_neutralized(
        tmp_path, monkeypatch):
    # Detection: a local-scope core.attributesfile entry.
    def fake_git(path, *args, **kw):
        return subprocess.CompletedProcess(
            args, 0,
            "local\0core.attributesfile\n/tmp/attrs\0"
            "global\0core.excludesfile\n/tmp/excl\0", "")

    monkeypatch.setattr(checks_git, "_git", fake_git)
    extra = {}
    checks._git_local_config(str(tmp_path), extra)
    assert extra["local_attributes_file"] is True
    monkeypatch.undo()
    # Neutralization: evidence names it and the check still runs
    # on committed attributes.
    d = repo(tmp_path)
    real = checks._git_local_config

    def flagged(path, extra=None):
        names, sparse, bad = real(path, extra)
        if extra is not None:
            extra["local_attributes_file"] = True
        return names, sparse, bad

    # _check_git moved to checks_git; patch where it looks up
    # _git/_git_local_config.
    monkeypatch.setattr(checks_git, "_git_local_config", flagged)
    result = check(d, clean=True, branch="main")
    assert result.passed, result.failures
    assert result.evidence["local_attributes_file_neutralized"] \
        is True


def test_git_symlink_and_internal_symlinks_named(tmp_path):
    if sys.platform.startswith("win"):
        pytest.skip("symlinks are POSIX-only here")
    d = repo(tmp_path, "linked")
    shutil.move(str(d / ".git"), str(tmp_path / "elsewhere-git"))
    os.symlink(tmp_path / "elsewhere-git", d / ".git")
    result = check(d, clean=True, branch="main")
    assert result.passed, result.failures
    assert result.evidence["separate_git_dir"] is True
    assert ".git" in result.evidence["git_dir_symlinks"]

    d = repo(tmp_path, "objects")
    shutil.move(str(d / ".git" / "objects"),
                str(tmp_path / "elsewhere-objects"))
    os.symlink(tmp_path / "elsewhere-objects", d / ".git" / "objects")
    result = check(d, clean=True, branch="main")
    assert result.passed, result.failures
    assert result.evidence["separate_git_dir"] is False
    assert result.evidence["git_dir_symlinks"] == ["objects"]

    d = repo(tmp_path, "index")
    shutil.copy(d / ".git" / "index", tmp_path / "clean-index")
    (d / "new.py").write_text("y = 2\n")
    git(d, "add", "new.py")
    os.remove(d / ".git" / "index")
    os.symlink(tmp_path / "clean-index", d / ".git" / "index")
    result = check(d, clean=True)
    assert not result.passed, result.evidence
    assert result.evidence["git_dir_symlinks"] == ["index"]


def test_lfs_pointer_named_among_many_small_files(tmp_path):
    files = {f"mod{i:03d}.py": "x = 1\n" for i in range(60)}
    files[".gitattributes"] = "*.bin filter=lfs -text\n"
    files["big.bin"] = POINTER
    files["plain.txt"] = POINTER  # pointer-shaped, not filter=lfs
    d = repo(tmp_path, files=files)
    result = check(d, clean=True, branch="main")
    assert result.passed, result.failures
    assert result.evidence["lfs_pointer_files"] == ["big.bin"]
    assert "missing_objects" not in result.evidence


def test_gitignore_negation_symlink_retarget_exec_bit(tmp_path):
    if sys.platform.startswith("win"):
        pytest.skip("symlinks/exec bit are POSIX-only here")
    d = repo(tmp_path, files={
        ".gitignore": "*.log\n!keep.log\n",
        "target1.txt": "1\n", "target2.txt": "2\n",
        "run.sh": "#!/bin/sh\n"})
    (d / "keep.log").write_text("k\n")
    (d / "drop.log").write_text("d\n")
    result = check(d, clean=True)
    assert not result.passed, result.evidence
    assert result.evidence["status_porcelain"] == ["?? keep.log"]
    assert result.evidence["ignored_files"] == ["drop.log"]
    (d / "keep.log").unlink()
    os.symlink("target1.txt", d / "link")
    git(d, "add", "link")
    git(d, "commit", "-qm", "link")
    os.unlink(d / "link")
    os.symlink("target2.txt", d / "link")
    result = check(d, clean=True)
    assert not result.passed, result.evidence
    assert result.evidence["status_porcelain"] == [" M link"]
    git(d, "checkout", "--", "link")
    (d / "run.sh").chmod(0o755)
    result = check(d, clean=True)
    assert not result.passed, result.evidence
    assert result.evidence["status_porcelain"] == [" M run.sh"]


def test_no_signed_author_or_diffstat_claim_fields():
    for field in ("signed", "author", "committer",
                  "message_contains", "changed_lines_max",
                  "diffstat", "executable", "symlink_target"):
        with pytest.raises(ClaimError):
            parse_claim({"task": "t", "checks": [
                {"type": "git", "path": ".", field: "x"}]})
