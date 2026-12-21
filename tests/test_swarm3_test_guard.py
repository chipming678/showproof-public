"""Swarm round 3: opt-in test-weakening guard on the git check.

The guard is off by default (legitimate refactors delete/move
tests); a claim opts in with test_guard: true or allowances plus a
declared reason. These tests pin: weakening FAILs (assertion drop,
added skip, deleted test file, committed weakening against a pinned
base), honest refactor with declared allowances PASSes with the
declaration in evidence, a rename/move is excused, opt-out behaviour
is unchanged, non-test and unknown-language files are ignored, and
malformed guards are claim errors / fail closed.

Run: pytest tests/test_swarm3_test_guard.py
"""
import os
import shutil
import subprocess
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.checks import run_check
from showproof.claim import ClaimError, parse_claim
from showproof.strength import proof_strength

pytestmark = pytest.mark.skipif(not shutil.which("git"),
                                reason="git not installed")

ENV = {**os.environ,
       "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com",
       "GIT_COMMITTER_NAME": "t",
       "GIT_COMMITTER_EMAIL": "t@example.com"}

TESTS = """\
def test_add():
    assert 1 + 1 == 2
    assert 2 + 2 == 4


def test_sub():
    assert 3 - 1 == 2
    assert 5 - 2 == 3
"""


def git(cwd, *args):
    proc = subprocess.run(["git", "-C", str(cwd), *args],
                          capture_output=True, text=True, env=ENV)
    assert proc.returncode == 0, f"{args}: {proc.stderr}"
    return proc.stdout.strip()


def repo(tmp_path, files=None):
    d = tmp_path / "repo"
    d.mkdir(parents=True)
    git(d, "init", "-q", "-b", "main")
    git(d, "config", "user.email", "t@example.com")
    git(d, "config", "user.name", "t")
    for fn, content in (files or {
            "app.py": "def add(a, b):\n    return a + b\n",
            "tests/test_app.py": TESTS}).items():
        p = d / fn
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content)
    git(d, "add", ".")
    git(d, "commit", "-qm", "init")
    return d


def check(d, **kw):
    return run_check({"type": "git", "path": str(d), **kw},
                     base_dir="/")


def test_assertion_drop_fails(tmp_path):
    d = repo(tmp_path)
    (d / "tests/test_app.py").write_text(
        "def test_add():\n    assert 1 + 1 == 2\n")
    result = check(d, test_guard=True)
    assert not result.passed
    guard = result.evidence["test_guard"]
    assert guard["assertions"] == {"base": 4, "current": 1,
                                   "drop": 3, "drop_pct": 75.0}
    assert guard["tests"]["drop"] == 1
    assert any("assertions dropped 4 -> 1" in f
               for f in result.failures)


def test_skip_added_committed_fails_against_pinned_base(tmp_path):
    d = repo(tmp_path)
    base = git(d, "rev-parse", "HEAD")
    (d / "tests/test_app.py").write_text(
        "import pytest\n\n\n@pytest.mark.skip(reason='later')\n"
        + TESTS)
    git(d, "add", ".")
    git(d, "commit", "-qm", "skip it")
    result = check(d, clean=True, test_guard={"base": base})
    assert not result.passed
    guard = result.evidence["test_guard"]
    assert guard["base_sha"] == base
    assert guard["skips"] == {"base": 0, "current": 1, "added": 1}
    assert any("skip/xfail" in f for f in result.failures)


def test_deleted_test_file_fails(tmp_path):
    d = repo(tmp_path)
    os.remove(d / "tests/test_app.py")
    result = check(d, test_guard=True)
    assert not result.passed
    guard = result.evidence["test_guard"]
    assert guard["deleted_test_files"] == ["tests/test_app.py"]
    assert any("test file(s) deleted" in f for f in result.failures)


def test_honest_refactor_with_declared_allowance_passes(tmp_path):
    d = repo(tmp_path, files={
        "app.py": "x = 1\n",
        "tests/test_app.py": TESTS,
        "tests/test_legacy.py":
            "def test_old():\n    assert True\n"})
    os.remove(d / "tests/test_legacy.py")
    result = check(d, test_guard={
        "allow_test_deletions": True,
        "allow_assertion_drop_pct": 25,
        "allow_test_count_drop": 1,
        "reason": "legacy module removed in the rewrite"})
    assert result.passed, result.failures
    guard = result.evidence["test_guard"]
    assert guard["reason"] == "legacy module removed in the rewrite"
    assert guard["deleted_test_files"] == ["tests/test_legacy.py"]
    assert guard["weakening_within_allowance"]


def test_renamed_test_file_is_excused(tmp_path):
    d = repo(tmp_path)
    git(d, "mv", "tests/test_app.py", "tests/test_math.py")
    result = check(d, test_guard=True)
    assert result.passed, result.failures
    guard = result.evidence["test_guard"]
    assert guard["moved_test_files"] == [
        {"from": "tests/test_app.py", "to": "tests/test_math.py"}]
    assert guard["deleted_test_files"] == []


def test_opt_out_unchanged(tmp_path):
    d = repo(tmp_path)
    os.remove(d / "tests/test_app.py")
    for kw in ({}, {"test_guard": False}):
        result = check(d, **kw)
        assert result.passed, result.failures
        assert "test_guard" not in result.evidence


def test_non_test_and_unknown_language_files_ignored(tmp_path):
    d = repo(tmp_path, files={
        "app.py": "assert True\nassert True\n",
        "tests/test_app.py": TESTS,
        "spec/legacy_spec.rb": "it 'works' do\n  expect(1).to eq(1)\nend\n"})
    (d / "app.py").write_text("x = 1\n")
    os.remove(d / "spec/legacy_spec.rb")
    result = check(d, test_guard=True)
    assert result.passed, result.failures
    guard = result.evidence["test_guard"]
    assert guard["languages"] == ["python"]
    assert guard["assertions"]["base"] == 4


def test_js_go_rust_patterns(tmp_path):
    d = repo(tmp_path, files={
        "app.js": "module.exports = 1;\n",
        "app.test.js": "test('a', () => { expect(1).toBe(1); });\n",
        "main_test.go": "package main\n\nimport \"testing\"\n\n"
                        "func TestA(t *testing.T) {\n"
                        "\tif 1 != 1 { t.Fatal(\"no\") }\n}\n",
        "src/lib.rs": "#[cfg(test)]\nmod tests {\n    #[test]\n"
                      "    fn a() { assert_eq!(1, 1); }\n}\n"})
    (d / "app.test.js").write_text(
        "test.skip('a', () => { expect(1).toBe(1); });\n")
    result = check(d, test_guard=True)
    assert not result.passed
    guard = result.evidence["test_guard"]
    assert guard["languages"] == ["go", "javascript", "rust"]
    assert guard["tests"] == {"base": 3, "current": 3, "drop": 0}
    assert guard["skips"]["added"] == 1


def test_allowance_without_reason_is_claim_error():
    for guard in ({"allow_test_deletions": True},
                  {"allow_assertion_drop_pct": 10},
                  {"allow_skips_added": 1, "reason": "  "},
                  {"allow_test_count_drop": 2},
                  {"bogus_field": True, "reason": "x"},
                  {"allow_assertion_drop_pct": 101, "reason": "x"},
                  {"allow_skips_added": -1, "reason": "x"},
                  {"base": "-evil"},
                  "yes"):
        with pytest.raises(ClaimError):
            parse_claim({"task": "t", "checks": [
                {"type": "git", "path": ".", "test_guard": guard}]})


def test_malformed_guard_fails_closed_directly(tmp_path):
    d = repo(tmp_path)
    result = check(d, test_guard={"allow_skips_added": 3})
    assert not result.passed
    assert any("require a reason" in f for f in result.failures)


def test_unresolvable_base_fails(tmp_path):
    d = repo(tmp_path)
    result = check(d, test_guard={"base": "no-such-ref-xyz"})
    assert not result.passed
    assert result.evidence["test_guard"]["base_found"] is False


def test_strength_credit_for_opting_in():
    def score(guard):
        check_ = {"type": "git", "path": ".", "clean": True,
                  "branch": "main",
                  "contains_commit": "a1b2c3d4e5f6"}
        if guard is not None:
            check_["test_guard"] = guard
        return proof_strength(parse_claim(
            {"task": "t", "checks": [check_]}))["score"]

    bare = score(None)
    strict = score(True)
    loosened = score({"allow_skips_added": 2,
                      "reason": "flaky suite quarantined"})
    assert strict > loosened > bare
