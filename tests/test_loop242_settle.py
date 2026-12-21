"""Loop-242 settle: test suite vs in-repo TMPDIR.

The polish loop puts TMPDIR under ~/workspace/showproof/
tmp-<theme>/ (the shared /tmp is tiny), so the pytest
basetemp and tempfile.mkdtemp() land inside this git repo.
Tests that assumed a fresh tmp dir is "outside a repo" then
judged the showproof repo itself:

- test_loop147_fresh::test_git_outside_repo_names_fix_not_
  raw_fatal failed: the git claim saw this repo's dirty tree
  ("working tree is not clean: 343 changed file(s)") instead
  of the not-a-repository path it exists to pin.
- test_showproof::test_git_check_outside_repo_fails_loud
  failed the same way.
- The precommit no-claims tests (loop119, loop2_ci,
  loop135) passed only by accident: discovery's git ls-files
  is cwd-relative and a fresh basetemp subdir has nothing
  tracked under it. Their "outside a repo" case was not
  outside anything.

Test-environment bug, not product code: a git check pointed
inside a repo SHOULD judge that repo, and GIT_CEILING_
DIRECTORIES cannot rescue the test because the product git
runner scrubs ambient GIT_* on purpose (loop123). The fix is
tests/conftest.py: make_non_repo_dir() / the non_repo_dir
fixture build a real directory with no .git in it or any
ancestor (climbing past the repo TMPDIR sits in), verified
with real git. The five tests above now use it; loop103/
loop218's init-tip tests already hid ancestor .git entries
and were sound.

Pinned here: the helper escapes an in-repo anchor, the
outside-repo git claim still exercises the real CLI path and
names the fix even with TMPDIR pointing inside a repo,
precommit discovery outside a repo exits 2, and the anchors
(demo 98, junk 100, filled templates 91/100/98/91/80/87,
raw cap 49, examples 91/98/90/91) are unchanged.
"""
import glob
import json
import os
import re
import shutil
import subprocess
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from conftest import in_git_repo, make_non_repo_dir  # noqa: E402
from showproof.claim import load_claim  # noqa: E402
from showproof.precommit import main as precommit_main  # noqa: E402
from showproof.precommit import main_lint as precommit_lint  # noqa: E402
from showproof.strength import proof_strength  # noqa: E402
from showproof.templates import get_template  # noqa: E402

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SRC = os.path.join(ROOT, "src")


def _git_toplevel(path):
    env = {k: v for k, v in os.environ.items()
           if not k.startswith("GIT_")}
    return subprocess.run(
        ["git", "-C", str(path), "rev-parse", "--show-toplevel"],
        env=env, capture_output=True, text=True, timeout=15)


# ------------------------------------------------------- the helper --

def test_helper_escapes_in_repo_anchor():
    # Anchor inside this repo, as an in-repo TMPDIR/basetemp
    # would be: the result must be outside every repo, and
    # real git must agree. (If this checkout itself is not a
    # git repo, the anchor is simply already outside.)
    made = make_non_repo_dir(os.path.join(ROOT, "tests"))
    try:
        assert made.is_dir()
        assert not in_git_repo(made)
        if shutil.which("git"):
            assert _git_toplevel(made).returncode != 0
        if in_git_repo(ROOT):
            assert not str(made).startswith(
                os.path.realpath(ROOT) + os.sep)
    finally:
        shutil.rmtree(made, ignore_errors=True)
    assert not made.exists()


def test_fixture_dir_is_outside_repo(non_repo_dir):
    assert non_repo_dir.is_dir()
    assert not in_git_repo(non_repo_dir)
    if shutil.which("git"):
        assert _git_toplevel(non_repo_dir).returncode != 0


def test_in_repo_anchor_really_is_in_repo():
    # The premise, pinned so the escape test above cannot go
    # vacuous in this checkout: tests/ sits in a repo here.
    # (Skipped by construction elsewhere: if the tree was
    # exported without .git, there is nothing to escape.)
    if not os.path.lexists(os.path.join(ROOT, ".git")):
        return
    assert in_git_repo(os.path.join(ROOT, "tests"))
    assert in_git_repo(ROOT)


# ------------------------------------------- real code paths, in-repo TMPDIR --

def test_outside_repo_git_claim_names_fix_with_in_repo_tmpdir(
        non_repo_dir):
    (non_repo_dir / "claim.json").write_text(json.dumps(
        {"task": "committed", "checks": [
            {"type": "git", "path": ".", "clean": True}]}))
    # TMPDIR inside a repo is the whole scenario; the claim
    # dir is outside by construction, so the real CLI must
    # take the not-a-repository path and name the fix.
    env = dict(os.environ, PYTHONPATH=SRC,
               SHOWPROOF_NO_HISTORY="1", TMPDIR=ROOT)
    proc = subprocess.run(
        [sys.executable, "-m", "showproof", "check", "claim.json"],
        cwd=non_repo_dir, env=env, capture_output=True, text=True,
        timeout=60)
    assert proc.returncode == 1
    assert "not a git repository: . (point path at the repo root" \
        in proc.stdout
    assert "working tree is not clean" not in proc.stdout
    assert "\\x0a" not in proc.stdout
    assert "mount point" not in proc.stdout


def test_precommit_no_claims_outside_repo_exit2(
        non_repo_dir, monkeypatch, capsys):
    (non_repo_dir / "note.txt").write_text("hello\n")
    (non_repo_dir / "claim.json").write_text(json.dumps(
        {"task": "t", "checks": [
            {"type": "file", "path": "note.txt",
             "contains": "hello"}]}))
    monkeypatch.chdir(non_repo_dir)
    # Untracked claim, no repo: discovery finds nothing, the
    # named exit 2 -- never a vacuous pass, never this repo's
    # tracked claims.
    assert precommit_main([]) == 2
    assert precommit_lint([]) == 2
    assert "no claim files given" in capsys.readouterr().err


# ---------------------------------------------------------- anchors --

def test_anchors_unchanged():
    for name in ("fake", "real"):
        with open(os.path.join(
                ROOT, "examples", "demo",
                f"{name}.claim.json")) as fh:
            assert proof_strength(json.load(fh))["score"] == 98
    junk_path = os.path.join(
        ROOT, "examples", "junks",
        "junk-01-bouncing-ball", "claim.json")
    if os.path.exists(junk_path):  # local-only media, clean clone skips
        with open(junk_path) as fh:
            assert proof_strength(json.load(fh))["score"] == 100
    filled = {"code": 91, "video": 100, "web": 98, "api": 91,
              "document": 80, "data": 87}
    for name, anchor in filled.items():
        blob = re.sub(r"REPLACE_ME[A-Z_]*",
                      "a realistic filled value here",
                      json.dumps(get_template(name)))
        assert proof_strength(json.loads(blob))["score"] == anchor
        assert proof_strength(get_template(name))["score"] == 49
    for prefix, anchor in (("01", 91), ("02", 98), ("03", 90),
                           ("04", 91)):
        path = glob.glob(os.path.join(
            ROOT, "examples", f"{prefix}-*.claim.json"))[0]
        assert proof_strength(load_claim(path))["score"] == anchor
