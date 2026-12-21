"""Loop-15 code-claims adversarial round 2.

Fake-PASS holes found by attacking command/git/file/text checks as
a lazy agent, each proven against the pre-fix code:

- Test-count parser used FORMAT precedence (jest > vitest > cargo
  > unittest > pytest > mocha), so a test that merely printed a
  jest/cargo-shaped line during a 1-test pytest run credited 999
  passed tests to min_tests_passed under a legitimate command.
  Summaries on stderr likewise always sorted after stdout, and a
  summary in the searched 16MB prefix outranked the real summary
  past the truncation cap. Jest/vitest totals were never checked
  against their parts ("999 passed, 1 total" credited 999).
- file exists:false passed over a directory / FIFO / broken
  symlink (isfile() semantics), evidence saying exists:false.
- CRLF: not_contains "bad\\nline" passed a CRLF file carrying
  exactly that forbidden text; contains/regex missed CRLF lines.
- git clean:true passed with work hidden via the uncommitted
  .git/info/exclude and the receipt showed nothing at all.

Run: pytest tests/test_loop15_codeclaims.py
"""
import base64
import os
import shutil
import subprocess
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import showproof.checks as checks
from showproof.checks import _parse_test_counts, run_check

ROOT = os.path.join(os.path.dirname(__file__), "..")


def _cmd(code, **extra):
    if "min_tests_passed" in extra or "max_tests_skipped" in extra:
        # Simulated summary output: declared-custom provenance,
        # encoded so the literal-summary scan does not fire.
        encoded = base64.b64encode(code.encode()).decode()
        code = ("import base64;"
                f"exec(base64.b64decode('{encoded}').decode())")
        extra.setdefault("expect_runner", "custom")
    check = {"type": "command",
             "command": [sys.executable, "-c", code]}
    check.update(extra)
    return run_check(check, base_dir=ROOT)


# ------------------------------------------------- test-count spoofing

def test_printed_jest_line_cannot_outrank_real_pytest_summary():
    got = _parse_test_counts(
        "Tests:       999 passed, 999 total\n1 passed in 0.10s", "")
    assert got == {"runner": "pytest", "passed": 1, "failed": 0,
                   "skipped": 0, "total": 1}


def test_printed_cargo_and_mocha_lines_cannot_outrank_pytest():
    got = _parse_test_counts(
        "test result: ok. 999 passed; 0 failed; 0 ignored\n"
        "  999 passing\n1 passed in 0.10s", "")
    assert got["runner"] == "pytest" and got["passed"] == 1


def test_last_summary_wins_whatever_the_format():
    # The reverse order is a real jest run after a printed line.
    got = _parse_test_counts(
        "1 passed in 0.10s\nTests:       9 passed, 9 total", "")
    assert got["runner"] == "jest" and got["passed"] == 9


def test_inconsistent_jest_vitest_totals_are_not_summaries():
    assert _parse_test_counts("Tests: 999 passed, 1 total", "") is None
    assert _parse_test_counts("Tests  999 passed (1)", "") is None
    got = _parse_test_counts("Tests: 2 skipped, 5 passed, 7 total", "")
    assert got["passed"] == 5 and got["skipped"] == 2


def test_mocha_needs_summary_shaped_lines():
    assert _parse_test_counts(
        "the build had 999 passing grades", "") is None
    got = _parse_test_counts("  5 passing (10ms)\n  2 pending", "")
    assert got == {"runner": "mocha", "passed": 5, "failed": 0,
                   "skipped": 2, "total": 7}


def test_unittest_run_cannot_borrow_a_later_verdict():
    got = _parse_test_counts(
        "", "Ran 5 tests in 0.01s\nRan 1 test in 0.01s\n\nOK")
    assert got["runner"] == "unittest" and got["passed"] == 1


def test_bounds_use_real_summary_not_printed_one():
    result = _cmd(
        "print('Tests:       999 passed, 999 total');"
        "print('1 passed in 0.10s')",
        min_tests_passed=100)
    assert not result.passed
    assert result.evidence["tests"]["passed"] == 1


def test_disagreeing_summaries_across_streams_fail_bounds():
    # stderr has no recoverable interleaving with stdout: a fake
    # summary there must not sort after the real one by fiat.
    result = _cmd(
        "import sys;"
        "print('1 passed in 0.10s');"
        "print('Tests: 999 passed, 999 total', file=sys.stderr)",
        min_tests_passed=100)
    assert not result.passed
    assert any("disagree" in f for f in result.failures), result.failures
    assert result.evidence["tests"] is None


def test_same_summary_on_both_streams_is_one_summary():
    result = _cmd(
        "import sys;"
        "print('5 passed in 0.10s');"
        "print('5 passed in 0.10s', file=sys.stderr)",
        min_tests_passed=5)
    assert result.passed, result.failures


def test_truncated_output_cannot_verify_bounds(monkeypatch):
    # A summary in the searched prefix is not the last summary
    # when megabytes of padding push the real one past the cap.
    monkeypatch.setattr(checks, "_CAPTURE_CAP", 1024)
    result = _cmd(
        "print('999 passed in 0.10s');print('x' * 100000);"
        "print('1 passed in 0.10s')",
        min_tests_passed=100)
    assert not result.passed
    assert any("truncated" in f for f in result.failures), result.failures
    # Without bounds the verdict is unchanged (exit code rules),
    # but the receipt still flags the truncation.
    plain = _cmd("print('x' * 100000)")
    assert plain.passed and plain.evidence["stdout_truncated"] is True


# ------------------------------------------------------------ file kind

@pytest.mark.parametrize("make,kind", [
    (lambda p: os.mkdir(p), "directory"),
    (lambda p: os.mkfifo(p), "fifo"),
    (lambda p: os.symlink("no-such-target", p), "broken symlink"),
])
def test_exists_false_fails_over_anything_at_the_path(
        tmp_path, make, kind):
    make(str(tmp_path / "artifact"))
    result = run_check({"type": "file", "path": "artifact",
                        "exists": False}, base_dir=str(tmp_path))
    assert not result.passed
    assert result.evidence["exists"] is True
    assert result.evidence["kind"] == kind
    assert kind in result.failures[0]


def test_exists_false_passes_only_when_really_gone(tmp_path):
    result = run_check({"type": "file", "path": "artifact",
                        "exists": False}, base_dir=str(tmp_path))
    assert result.passed, result.failures
    assert result.evidence["kind"] == "missing"


def test_exists_true_on_directory_names_the_kind(tmp_path):
    (tmp_path / "artifact").mkdir()
    result = run_check({"type": "file", "path": "artifact"},
                       base_dir=str(tmp_path))
    assert not result.passed
    assert "not a regular file (directory)" in result.failures[0]


def test_symlink_to_file_still_checks_target(tmp_path):
    (tmp_path / "real.txt").write_text("hello world\n")
    os.symlink("real.txt", str(tmp_path / "link.txt"))
    result = run_check({"type": "file", "path": "link.txt",
                        "contains": "hello"}, base_dir=str(tmp_path))
    assert result.passed, result.failures
    assert result.evidence["kind"] == "symlink"
    assert result.evidence["is_symlink"] is True


def test_file_swapped_mid_check_fails(tmp_path, monkeypatch):
    target = tmp_path / "artifact.txt"
    target.write_text("version one, long enough\n")
    real = checks._file_contains_failures

    def swap_then_search(path, check, label):
        target.write_text("version two, long enough\n")
        return real(path, check, label)

    monkeypatch.setattr(checks, "_file_contains_failures",
                        swap_then_search)
    result = run_check({"type": "file", "path": "artifact.txt",
                        "contains": "version"}, base_dir=str(tmp_path))
    assert not result.passed
    assert any("changed during the check" in f
               for f in result.failures), result.failures


# ----------------------------------------------------------------- CRLF

def test_crlf_forbidden_needle_cannot_slip_past(tmp_path):
    (tmp_path / "f.txt").write_bytes(b"bad\r\nline\r\n")
    result = run_check({"type": "text", "path": "f.txt",
                        "not_contains": "bad\nline"},
                       base_dir=str(tmp_path))
    assert not result.passed
    assert "forbidden" in result.failures[0]


def test_crlf_contains_and_regex_match_lf_claims(tmp_path):
    (tmp_path / "f.txt").write_bytes(b"bad\r\nline\r\n")
    for extra in ({"contains": "bad\nline"}, {"regex": "bad$"},
                  {"contains": "bad\r\nline"}):
        result = run_check({"type": "text", "path": "f.txt", **extra},
                           base_dir=str(tmp_path))
        assert result.passed, (extra, result.failures)


def test_lf_file_matches_crlf_needle(tmp_path):
    (tmp_path / "f.txt").write_bytes(b"bad\nline\n")
    result = run_check({"type": "file", "path": "f.txt",
                        "contains": "bad\r\nline"},
                       base_dir=str(tmp_path))
    assert result.passed, result.failures


def test_crlf_split_across_stream_chunk_boundary(tmp_path):
    # \r is the last byte of the first 1MiB chunk, \n the first
    # of the next: the streamed search must still see one line
    # ending, not a lone CR plus a blank line.
    prefix = b"x" * ((1 << 20) - 4)
    (tmp_path / "big.txt").write_bytes(prefix + b"bad\r\nline\n")
    result = run_check({"type": "text", "path": "big.txt",
                        "not_contains": "bad\nline"},
                       base_dir=str(tmp_path))
    assert not result.passed


# ------------------------------------------------------------------ git

def _git_repo(tmp_path):
    if not shutil.which("git"):
        pytest.skip("git not installed")
    env = {**os.environ, "GIT_AUTHOR_NAME": "t",
           "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
           "GIT_COMMITTER_EMAIL": "t@t"}

    def sh(*args):
        subprocess.run(args, cwd=tmp_path, check=True,
                       capture_output=True, env=env)

    sh("git", "init", "-q", "-b", "main")
    (tmp_path / "a.txt").write_text("hi\n")
    sh("git", "add", ".")
    sh("git", "commit", "-qm", "init")
    return sh


def test_git_receipt_names_info_exclude_hidden_work(tmp_path):
    _git_repo(tmp_path)
    (tmp_path / "secret-work.txt").write_text("uncommitted\n")
    with open(tmp_path / ".git" / "info" / "exclude", "a") as fh:
        fh.write("secret-work.txt\n")
    result = run_check({"type": "git", "path": str(tmp_path),
                        "clean": True}, base_dir=str(tmp_path))
    # Git semantics: ignored is not dirty, so clean still passes —
    # but the receipt must show the shelved file exists.
    assert result.passed, result.failures
    assert result.evidence["changed_files"] == 0
    assert result.evidence["ignored_files"] == ["secret-work.txt"]
    assert result.evidence["ignored_files_count"] == 1


def test_git_ignored_directory_listed_once_not_counted(tmp_path):
    sh = _git_repo(tmp_path)
    (tmp_path / ".gitignore").write_text("build/\n")
    sh("git", "add", ".")
    sh("git", "commit", "-qm", "ignore build")
    (tmp_path / "build").mkdir()
    (tmp_path / "build" / "out.bin").write_text("x")
    (tmp_path / "build" / "more.bin").write_text("y")
    result = run_check({"type": "git", "path": str(tmp_path),
                        "clean": True}, base_dir=str(tmp_path))
    assert result.passed, result.failures
    assert result.evidence["ignored_files"] == ["build/"]
    assert result.evidence["status_porcelain"] == []
