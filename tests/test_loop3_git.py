"""Loop-3 adversarial QA: git/diff claims.

Attacks reproduced before the fix: an untracked file named
"x -> claim.json" parsed as the claim file and excluded from the
dirty list (same trick vs the bundle dir and .showproof/history);
tracked claim modified / renamed onto the claim path excluded;
assume-unchanged and present skip-worktree files hiding edits from
clean:true; committed .gitmodules ignore=all hiding a dirty
submodule; core.fileMode=false hiding a chmod; refs/replace grafts
making a dangling commit an ancestor; ambient GIT_DIR pointing the
check at another repo; symlink repo path breaking claim exclusion;
unbounded excluded-artifacts evidence; empty/bare repos with no
status evidence; binary/huge-dimension image diffs.

Run: pytest tests/test_loop3_git.py
"""
import json
import os
import shutil
import struct
import subprocess
import sys
import zlib

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.checks import run_check

pytestmark = pytest.mark.skipif(not shutil.which("git"),
                                reason="git not installed")

ENV = {**os.environ,
       "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com",
       "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com"}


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


# ------------------------------------------------- exclusion parsing --

def test_arrow_filename_cannot_impersonate_showproof_artifacts(tmp_path):
    d = repo(tmp_path)
    # Untracked file whose name contains " -> claim.json" is dirty
    # work, not the claim file.
    (d / "x -> claim.json").write_text("dirty")
    result = check(d, claim_path=str(d / "claim.json"), clean=True)
    assert not result.passed, result.evidence
    (d / "x -> claim.json").unlink()
    # Same trick against the bundle directory...
    (d / "x -> bundle").mkdir()
    (d / "x -> bundle" / "secret.txt").write_text("dirty")
    result = check(d, bundle_dir=str(d / "bundle"), clean=True)
    assert not result.passed, result.evidence
    shutil.rmtree(d / "x -> bundle")
    # ...and against .showproof/history.jsonl.
    (d / "evil -> .showproof").mkdir()
    (d / "evil -> .showproof" / "history.jsonl").write_text("dirty")
    result = check(d, clean=True)
    assert not result.passed, result.evidence
    shutil.rmtree(d / "evil -> .showproof")
    # The real untracked artifacts are still excluded.
    (d / "claim.json").write_text("{}")
    (d / "bundle").mkdir()
    (d / "bundle" / "receipt.json").write_text("{}")
    (d / ".showproof").mkdir()
    (d / ".showproof" / "history.jsonl").write_text("{}\n")
    result = check(d, claim_path=str(d / "claim.json"),
                   bundle_dir=str(d / "bundle"), clean=True)
    assert result.passed, result.failures
    assert len(result.evidence["excluded_showproof_artifacts"]) == 3


def test_tracked_claim_modified_or_renamed_onto_is_dirty(tmp_path):
    d = repo(tmp_path)
    (d / "claim.json").write_text("{}")
    git(d, "add", ".")
    git(d, "commit", "-qm", "claim")
    (d / "claim.json").write_text('{"tampered": true}')
    result = check(d, claim_path=str(d / "claim.json"), clean=True)
    assert not result.passed, result.evidence

    d = repo(tmp_path, "rename-onto")
    git(d, "mv", "app.py", "claim.json")
    result = check(d, claim_path=str(d / "claim.json"), clean=True)
    assert not result.passed, result.evidence
    assert result.evidence["status_porcelain"] == \
        ["R  app.py -> claim.json"]


def test_symlinked_repo_path_still_excludes_claim(tmp_path):
    d = repo(tmp_path, "real")
    (d / "claim.json").write_text("{}")
    link = tmp_path / "link"
    try:
        link.symlink_to(d, target_is_directory=True)
    except OSError:
        pytest.skip("symlinks unavailable")
    result = check(link, claim_path=str(link / "claim.json"),
                   clean=True)
    assert result.passed, result.failures


def test_weird_filenames_are_dirty_and_json_safe(tmp_path):
    d = repo(tmp_path)
    for name in ("with space.txt", "new\nline.txt", 'quo"te.txt',
                 "café.txt"):
        (d / name).write_text("dirty")
    result = check(d, clean=True)
    assert not result.passed
    assert result.evidence["changed_files"] == 4
    json.dumps(result.evidence)  # receipt must serialize


# ------------------------------------------------------- hidden work --

def test_assume_unchanged_and_skip_worktree_cannot_hide_edits(tmp_path):
    d = repo(tmp_path, "assume")
    git(d, "update-index", "--assume-unchanged", "app.py")
    (d / "app.py").write_text("x = 999  # uncommitted\n")
    result = check(d, clean=True, changed_files_max=0)
    assert not result.passed, result.evidence
    assert result.evidence["hidden_index_entries"] == ["app.py"]
    assert result.evidence["clean"] is False
    assert any("assume-unchanged" in f for f in result.failures)

    d = repo(tmp_path, "skip-present")
    git(d, "update-index", "--skip-worktree", "app.py")
    (d / "app.py").write_text("x = 999  # uncommitted\n")
    result = check(d, clean=True)
    assert not result.passed, result.evidence

    # Skip-worktree file absent from disk WITHOUT sparse checkout
    # enabled hides a deletion (loop55): it breaks clean:true.
    # Real sparse checkout stays clean (test_loop32_git).
    d = repo(tmp_path, "sparse")
    (d / "big.txt").write_text("big")
    git(d, "add", ".")
    git(d, "commit", "-qm", "big")
    git(d, "update-index", "--skip-worktree", "big.txt")
    (d / "big.txt").unlink()
    result = check(d, clean=True)
    assert not result.passed, result.evidence
    assert result.evidence["hidden_index_entries"] == ["big.txt"]


def test_repo_config_cannot_hide_changes(tmp_path):
    d = repo(tmp_path, "untracked-off")
    git(d, "config", "status.showUntrackedFiles", "no")
    (d / "new.txt").write_text("dirty")
    assert not check(d, clean=True).passed

    if os.name == "posix":
        d = repo(tmp_path, "filemode-off")
        git(d, "config", "core.fileMode", "false")
        os.chmod(d / "app.py", 0o755)
        assert not check(d, clean=True).passed

    if os.name == "posix":
        d = repo(tmp_path, "quotepath-off")
        git(d, "config", "core.quotePath", "false")
        with open(os.path.join(os.fsencode(d), b"bad-\xff.txt"),
                  "wb") as fh:
            fh.write(b"dirty")
        result = check(d, clean=True)
        assert not result.passed
        json.dumps(result.evidence)


def test_ambient_git_env_cannot_redirect_check(tmp_path, monkeypatch):
    d = repo(tmp_path, "claimed")
    other = repo(tmp_path, "other")
    (other / "dirty.txt").write_text("dirty")
    monkeypatch.setenv("GIT_DIR", str(other / ".git"))
    monkeypatch.setenv("GIT_WORK_TREE", str(other))
    result = check(d, clean=True, branch="main")
    assert result.passed, result.failures
    assert result.evidence["repo_root"] == str(d)


def test_stash_is_recorded_but_tree_is_clean(tmp_path):
    d = repo(tmp_path)
    (d / "app.py").write_text("wip\n")
    git(d, "stash", "-q")
    result = check(d, clean=True)
    assert result.passed, result.failures
    assert result.evidence["stash_entries"] == 1


# ---------------------------------------------------------- submodule --

def _super_with_submodule(tmp_path, name):
    src = repo(tmp_path, name + "-src")
    d = repo(tmp_path, name)
    git(d, "-c", "protocol.file.allow=always",
        "submodule", "add", "-q", str(src), "sub")
    git(d, "commit", "-qm", "add sub")
    return d


def test_dirty_submodule_breaks_clean(tmp_path):
    for variant in ("modified", "untracked", "new-commit"):
        d = _super_with_submodule(tmp_path, "super-" + variant)
        assert check(d, clean=True).passed, variant
        if variant == "modified":
            (d / "sub" / "app.py").write_text("dirty\n")
        elif variant == "untracked":
            (d / "sub" / "new.txt").write_text("dirty")
        else:
            (d / "sub" / "app.py").write_text("v2\n")
            git(d / "sub", "commit", "-qam", "v2")
        result = check(d, clean=True)
        assert not result.passed, (variant, result.evidence)


def test_gitmodules_ignore_all_cannot_hide_dirty_submodule(tmp_path):
    d = _super_with_submodule(tmp_path, "super-ignore")
    git(d, "config", "-f", ".gitmodules",
        "submodule.sub.ignore", "all")
    git(d, "add", ".gitmodules")
    git(d, "commit", "-qm", "ignore sub")
    (d / "sub" / "app.py").write_text("dirty\n")
    result = check(d, clean=True)
    assert not result.passed, result.evidence
    # A deinitialized submodule is absent, not dirty: clean holds
    # (git semantics), recorded here so the choice is explicit.
    git(d / "sub", "checkout", "--", "app.py")
    git(d, "submodule", "deinit", "-q", "sub")
    assert check(d, clean=True).passed


# ---------------------------------------------- staged/unstaged/rename --

def test_staged_unstaged_rename_and_conflict_counting(tmp_path):
    d = repo(tmp_path, "staged")
    (d / "app.py").write_text("x = 2\n")
    git(d, "add", "app.py")
    result = check(d, clean=True, changed_files_max=0)
    assert not result.passed
    assert result.evidence["status_porcelain"] == ["M  app.py"]

    d = repo(tmp_path, "both")
    (d / "app.py").write_text("x = 2\n")
    git(d, "add", "app.py")
    (d / "app.py").write_text("x = 3\n")  # staged + unstaged: 1 file
    result = check(d, changed_files_max=1)
    assert result.passed, result.failures
    assert result.evidence["changed_files"] == 1
    assert result.evidence["status_porcelain"] == ["MM app.py"]

    d = repo(tmp_path, "renamed")
    git(d, "mv", "app.py", "renamed.py")
    (d / "renamed.py").write_text("x = 2\n")  # rename + modify
    result = check(d, clean=True)
    assert not result.passed
    assert result.evidence["changed_files"] == 1
    assert result.evidence["status_porcelain"] == \
        ["RM app.py -> renamed.py"]

    d = repo(tmp_path, "conflict")
    git(d, "checkout", "-qb", "feat")
    (d / "app.py").write_text("feat\n")
    git(d, "commit", "-qam", "feat")
    git(d, "checkout", "-q", "main")
    (d / "app.py").write_text("main\n")
    git(d, "commit", "-qam", "main2")
    git(d, "merge", "feat", check=False)
    result = check(d, clean=True)
    assert not result.passed
    assert result.evidence["status_porcelain"] == ["UU app.py"]


def test_binary_change_and_huge_status(tmp_path):
    d = repo(tmp_path, "binary")
    (d / "bin.dat").write_bytes(bytes(range(256)) * 64)
    git(d, "add", ".")
    git(d, "commit", "-qm", "bin")
    (d / "bin.dat").write_bytes(b"\x00\xff" * 4096)
    result = check(d, clean=True, changed_files_max=1)
    assert not result.passed  # clean fails...
    assert result.evidence["changed_files"] == 1  # ...but counts 1

    d = repo(tmp_path, "huge")
    for i in range(300):
        (d / f"f{i:03}.txt").write_text("x")
    (d / "bundle").mkdir()
    for i in range(150):
        (d / "bundle" / f"e{i}.txt").write_text("x")
    result = check(d, bundle_dir=str(d / "bundle"), clean=True,
                   changed_files_max=10)
    assert not result.passed
    ev = result.evidence
    assert ev["changed_files"] == 300
    assert len(ev["status_porcelain"]) == 100
    assert ev["status_porcelain_truncated"] == 200
    assert len(ev["excluded_showproof_artifacts"]) == 100
    assert ev["excluded_showproof_artifacts_truncated"] == 50


# ------------------------------------------------- HEAD/branch/contains --

def test_detached_head_and_slash_branch(tmp_path):
    d = repo(tmp_path)
    git(d, "checkout", "-q", "--detach")
    result = check(d, clean=True)
    assert result.passed, result.failures
    assert result.evidence["branch"] is None
    assert result.evidence["detached_head"] is True
    result = check(d, branch="main")
    assert not result.passed
    assert "detached HEAD" in result.failures[0]

    git(d, "checkout", "-qb", "feature/login-fix")
    result = check(d, branch="feature/login-fix", clean=True)
    assert result.passed, result.failures


def test_empty_and_bare_repos_fail_with_evidence(tmp_path):
    d = tmp_path / "empty"
    d.mkdir()
    git(d, "init", "-q", "-b", "main")
    (d / "staged.txt").write_text("x")
    git(d, "add", ".")
    result = check(d, clean=False, branch="main")
    assert not result.passed  # no committed work to prove
    assert any("no HEAD commit" in f for f in result.failures)
    assert result.evidence["branch"] == "main"
    assert result.evidence["head_sha"] is None
    assert result.evidence["status_porcelain"] == ["A  staged.txt"]
    assert result.evidence["clean"] is False

    src = repo(tmp_path, "src")
    bare = tmp_path / "bare.git"
    git(tmp_path, "clone", "-q", "--bare", str(src), str(bare))
    result = check(bare, branch="main")
    assert not result.passed
    assert "bare" in result.failures[0]


def test_contains_commit_ancestry_and_replace_graft(tmp_path):
    d = repo(tmp_path)
    parent = git(d, "rev-parse", "HEAD").stdout.strip()
    (d / "b.txt").write_text("b")
    git(d, "add", ".")
    git(d, "commit", "-qm", "second")
    head = git(d, "rev-parse", "HEAD").stdout.strip()
    git(d, "tag", "-a", "v1", "-m", "v1", parent)
    for ref in (parent, parent[:7], "v1", "main", "HEAD~1"):
        assert check(d, contains_commit=ref).passed, ref
    # Dangling commit object: present in the repo, not an ancestor.
    tree = git(d, "rev-parse", "HEAD^{tree}").stdout.strip()
    dangling = git(d, "commit-tree", tree, "-m", "dangling") \
        .stdout.strip()
    assert not check(d, contains_commit=dangling).passed
    # A replace graft must not fake ancestry.
    fake = git(d, "commit-tree", tree, "-p", dangling,
               "-m", "fake").stdout.strip()
    git(d, "replace", head, fake)
    result = check(d, contains_commit=dangling)
    assert not result.passed, result.evidence
    git(d, "replace", "-d", head)
    # Non-commit refs and ranges fail loud.
    for ref in ("HEAD^{tree}", "main..HEAD", "deadbeef" * 5):
        assert not check(d, contains_commit=ref).passed, ref
    # Commit on another branch is not contained in this HEAD.
    git(d, "checkout", "-qb", "feature")
    (d / "f.txt").write_text("f")
    git(d, "add", ".")
    git(d, "commit", "-qm", "feat")
    feat = git(d, "rev-parse", "HEAD").stdout.strip()
    git(d, "checkout", "-q", "main")
    assert not check(d, branch="main",
                     contains_commit=feat).passed
    git(d, "checkout", "-q", "feature")
    assert check(d, branch="feature",
                 contains_commit=feat).passed


# ------------------------------------------------------------ image diff --

def _png(path, width, height, rgb=(255, 0, 0)):
    def chunk(tag, data):
        body = tag + data
        return (struct.pack(">I", len(data)) + body
                + struct.pack(">I", zlib.crc32(body) & 0xFFFFFFFF))
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    row = b"\x00" + bytes(rgb) * width
    idat = zlib.compress(row * height)
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr)
                     + chunk(b"IDAT", idat) + chunk(b"IEND", b""))


@pytest.mark.skipif(not shutil.which("ffmpeg"),
                    reason="ffmpeg not installed")
def test_diff_binary_and_huge_dimension_images_fail(tmp_path):
    a, b = tmp_path / "a.bin", tmp_path / "b.bin"
    a.write_bytes(os.urandom(4096))
    b.write_bytes(os.urandom(4096))
    result = run_check({"type": "diff", "before": str(a),
                        "after": str(b), "min_mean_diff": 1},
                       base_dir="/")
    assert not result.passed
    # Wording synced with visual.decode_image_frames (loop5 image
    # rewrite): random bytes land in one of its two corrupt branches
    # depending on whether ffprobe identifies a container at all.
    assert ("could not read image dimensions" in result.failures[0]
            or "zero/unreadable dimensions" in result.failures[0])

    huge, small = tmp_path / "huge.png", tmp_path / "small.png"
    _png(huge, 20000, 6000)  # 120 Mpx, tiny file
    _png(small, 4, 4)
    result = run_check({"type": "diff", "before": str(huge),
                        "after": str(small)}, base_dir="/")
    assert not result.passed
    assert "too large to decode safely" in result.failures[0]
    assert "100 megapixels" in result.failures[0]

    red, blue = tmp_path / "red.png", tmp_path / "blue.png"
    _png(red, 8, 8, (255, 0, 0))
    _png(blue, 8, 8, (0, 0, 255))
    result = run_check({"type": "diff", "before": str(red),
                        "after": str(blue), "min_mean_diff": 1,
                        "max_mean_diff": 255}, base_dir="/")
    assert result.passed, result.failures
    result = run_check({"type": "diff", "before": str(red),
                        "after": str(red), "min_mean_diff": 1},
                       base_dir="/")
    assert not result.passed  # identical cannot prove a change
