"""Loop cycle-136 adversarial tests: command check, round 6.

New angles: a setsid + env-scrubbed grandchild holding the
stdout pipe (invisible to group/snapshot/token when the leader
exits fast) slept past the verdict and wrote afterwards under a
PASS; counts from a truncated stream were recorded in evidence
even without bounds (prefix "100 passed", real failing summary
past the cap); a stream that never reached EOF was judged as a
whole; a command rewriting the claim file mid-run PASSed; TAP
output (prove -v / bats / pgTAP) had no accountable summary; a
UTF-8 BOM hid real summaries. Sound shapes pinned: summary then
hang, exit-0-with-failures without bounds (receipt shows the
counts; bounds are the opt-in gate), stdin EOF, argv literals,
thousands separators / unicode digits never credited.
"""
import base64
import json
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import pytest

from showproof import checks
from showproof.checks import _parse_test_counts, run_checks
from showproof.claim import load_claim, parse_claim

LINUX = os.path.isdir("/proc")
PY = sys.executable


def counts(text, stderr=""):
    return _parse_test_counts(text, stderr)


def run(check, base, **kw):
    claim = parse_claim({"task": "cmd", "checks": [check]})
    claim.base_dir = str(base)
    return run_checks(claim, **kw)[0]


def py(code, **kw):
    if "min_tests_passed" in kw or "max_tests_skipped" in kw:
        # Simulated summary output: declared-custom provenance,
        # encoded so the literal-summary scan does not fire.
        encoded = base64.b64encode(code.encode()).decode()
        code = ("import base64;"
                f"exec(base64.b64decode('{encoded}').decode())")
        kw.setdefault("expect_runner", "custom")
    return {"type": "command", "command": [PY, "-c", code], **kw}


# ------------------------------------------------------------- TAP --

def test_tap_plan_first_and_last():
    assert counts("TAP version 13\n1..3\nok 1 a\nok 2 b\n"
                  "not ok 3 c\n") == {
        "runner": "tap", "passed": 2, "failed": 1, "skipped": 0,
        "total": 3}
    assert counts("ok 1 a\nnot ok 2 b\n1..2\n")["failed"] == 1
    # Unnumbered lines are legal TAP.
    assert counts("1..2\nok a\nok b\n")["passed"] == 2


def test_tap_directives_and_subtests():
    got = counts("ok 1 a\nnot ok 2 b # TODO later\n"
                 "ok 3 c # skip no db\nok 4 d # TODO bonus\n1..4\n")
    assert (got["passed"], got["failed"], got["skipped"]) == (2, 0, 2)
    # Indented subtest lines belong to the counted parent.
    got = counts("1..2\nok 1 a\n    1..1\n    ok 1 sub\nok 2 b\n")
    assert got["passed"] == 2 and got["total"] == 2
    assert counts("1..0 # SKIP no database\n") == {
        "runner": "tap", "passed": 0, "failed": 0, "skipped": 0,
        "total": 0}


@pytest.mark.parametrize("output", [
    "1..3\nok 1 a\nok 2 b\n",               # plan not fulfilled
    "1..2\nok 1 a\nok 2 b\nok 3 c\n",       # more tests than plan
    "1..2\nok 2 b\nok 1 a\n",               # numbering out of order
    "1..2\nok 1 a\nBail out! dead\n",       # aborted block
    "ok 1 a\nok 2 b\n",                     # no plan, no account
    "1..2\nokay 1 a\nok 2 b\n",             # not a test line
    "1..2\nok 1 a\nlog line\nok 2 b\n",     # block broken by output
])
def test_tap_unaccountable_not_credited(output):
    assert counts(output) is None


def test_tap_last_file_wins_and_node_totals_outrank():
    got = counts("1..1\nok 1 a\n1..1\nnot ok 1 b\n")
    assert got["runner"] == "tap" and got["failed"] == 1
    # Node's TAP reporter prints its totals block after the plan;
    # that later, fuller summary is the one credited.
    got = counts("ok 1 - a\nok 2 - b\n1..2\n# tests 2\n"
                 "# suites 0\n# pass 2\n# fail 0\n# cancelled 0\n"
                 "# skipped 0\n# todo 0\n")
    assert got["runner"] == "node" and got["passed"] == 2


def test_tap_bounds_gate(tmp_path):
    tap = "1..3\nok 1 a\nok 2 b\nnot ok 3 c\n"
    result = run(py(f"print({tap!r}, end='')",
                    min_tests_passed=2), tmp_path)
    assert not result.passed  # summary reports a failure, exit 0
    assert any("1 failed" in f for f in result.failures)
    ok_tap = "1..2\nok 1 a\nok 2 b\n"
    result = run(py(f"print({ok_tap!r}, end='')",
                    min_tests_passed=2), tmp_path)
    assert result.passed, result.failures
    assert result.evidence["tests"]["runner"] == "tap"


def test_bom_summary_parses(tmp_path):
    assert counts("\ufeff5 passed in 0.1s")["passed"] == 5
    assert counts("\ufeffTests: 5 passed, 5 total")["passed"] == 5
    result = run(py("import sys; sys.stdout.buffer.write("
                    "b'\\xef\\xbb\\xbf5 passed in 0.1s\\n')",
                    min_tests_passed=5), tmp_path)
    assert result.passed, result.failures


# --------------------------------------- pipe-holding escapees --

@pytest.mark.skipif(not LINUX, reason="pipe-holder scan uses /proc")
def test_scrubbed_pipe_holder_does_not_outlive_pass(tmp_path):
    # Leader exits fast, before any descendant snapshot; the
    # grandchild setsid'd and exec'd with a clean environment, so
    # group/snapshot/token all miss it. It holds stdout open —
    # that fd is what names it now. It used to sleep past the
    # verdict (counts credited from the leader's prefix) and
    # write afterwards.
    marker = tmp_path / "gc-wrote"
    grandchild = (f"import time; time.sleep(1.2); "
                  f"open({str(marker)!r}, 'w').write('late')")
    code = (f"import subprocess, sys; "
            f"subprocess.Popen([sys.executable, '-c', "
            f"{grandchild!r}], start_new_session=True, "
            f"env={{'PATH': '/usr/bin:/bin'}}); "
            f"print('5 passed in 0.1s')")
    result = run(py(code, min_tests_passed=5, timeout=30), tmp_path)
    assert result.passed, result.failures
    assert result.evidence.get("lingering_processes_killed") is True
    time.sleep(1.5)
    assert not marker.exists(), "pipe holder wrote after verdict"


@pytest.mark.skipif(not LINUX, reason="pipe-holder scan uses /proc")
def test_timeout_kills_scrubbed_pipe_holder_ignoring_sigterm(
        tmp_path):
    marker = tmp_path / "gc-wrote"
    grandchild = (f"import signal, time; "
                  f"signal.signal(signal.SIGTERM, signal.SIG_IGN); "
                  f"time.sleep(3.5); "
                  f"open({str(marker)!r}, 'w').write('late')")
    code = (f"import subprocess, sys, time; "
            f"subprocess.Popen([sys.executable, '-c', "
            f"{grandchild!r}], start_new_session=True, "
            f"env={{'PATH': '/usr/bin:/bin'}}); time.sleep(30)")
    result = run(py(code, timeout=1), tmp_path)
    assert not result.passed and "timed out" in result.failures[0]
    time.sleep(3)
    assert not marker.exists(), "pipe holder survived the timeout"


def test_incomplete_output_cannot_verify_bounds_or_absence(
        tmp_path, monkeypatch):
    # With the pipe-holder net and the subreaper supervisor
    # disabled (non-Linux shape; loop 229's anchor otherwise
    # finds and kills the sleeper, so the stream reaches EOF
    # and the PASS is honest), a stream that never reached
    # EOF is a prefix: bounds and not_contains fail
    # unverifiable instead of passing on it.
    monkeypatch.setattr(checks, "_pipe_holder_pids",
                        lambda proc: {})
    monkeypatch.setattr(checks, "_supervisor_available",
                        lambda: False)
    # No /proc descendant snapshot either (and no timing race
    # on whether the leader outlives the first snapshot).
    monkeypatch.setattr(checks, "_descendant_map",
                        lambda root: {})
    code = ("import subprocess, sys; "
            "subprocess.Popen([sys.executable, '-c', "
            "'import time; time.sleep(4)'], "
            "start_new_session=True, "
            "env={'PATH': '/usr/bin:/bin'}); "
            "print('5 passed in 0.1s')")
    result = run(py(code, min_tests_passed=5,
                    stdout_not_contains="FAILED", timeout=30),
                 tmp_path)
    assert not result.passed
    assert result.evidence.get("stdout_output_incomplete") is True
    assert result.evidence["tests"] is None
    assert any("incomplete" in f for f in result.failures)
    assert any("never reached EOF" in f for f in result.failures)


# -------------------------------------- truncated counts honesty --

def test_truncated_counts_not_recorded_without_bounds(
        tmp_path, monkeypatch):
    monkeypatch.setattr(checks, "_CAPTURE_CAP", 1024)
    result = run(py("print('100 passed in 0.1s');"
                    "print('x' * 100000);"
                    "print('0 passed, 5 failed in 0.1s')"), tmp_path)
    # Exit code still rules without bounds, but the receipt must
    # not show the prefix's counts as the run's counts.
    assert result.passed, result.failures
    assert result.evidence["tests"] is None
    assert result.evidence["tests_partial_output"] is True
    assert result.evidence["stdout_truncated"] is True


# ------------------------------------------- claim file mutation --

def test_claim_file_rewritten_during_run_flips_pass(tmp_path):
    claim_path = tmp_path / "claim.json"
    claim_path.write_text(json.dumps({"task": "t", "checks": [
        {"type": "command",
         "command": [PY, "-c",
                     "open('claim.json', 'w').write("
                     "'{\"task\": \"t\", \"checks\": []}'); "
                     "print('ok')"],
         "stdout_contains": "ok"}]}))
    results = run_checks(load_claim(str(claim_path)))
    assert not results[0].passed
    assert any("claim file changed during the run" in f
               for f in results[0].failures)
    assert results[0].evidence["claim_changed_during_run"] is True


def test_claim_file_untouched_passes(tmp_path):
    claim_path = tmp_path / "claim.json"
    claim_path.write_text(json.dumps({"task": "t", "checks": [
        {"type": "command", "command": [PY, "-c", "print('ok')"],
         "stdout_contains": "ok"}]}))
    results = run_checks(load_claim(str(claim_path)))
    assert results[0].passed, results[0].failures


# ------------------------------------------------- probed sound --

def test_summary_then_hang_times_out_without_counts(tmp_path):
    result = run(py("print('5 passed in 0.1s', flush=True);"
                    "import time; time.sleep(30)",
                    timeout=1, min_tests_passed=5), tmp_path)
    assert not result.passed
    assert "timed out" in result.failures[0]
    assert "tests" not in result.evidence


def test_exit0_failed_summary_without_bounds_shows_counts(tmp_path):
    # Bounds are the opt-in gate; without them the exit code
    # rules and the receipt records the failing counts.
    result = run(py("print('3 passed, 2 failed in 0.1s')"), tmp_path)
    assert result.passed, result.failures
    assert result.evidence["tests"]["failed"] == 2


def test_only_skipped_cannot_meet_min_passed(tmp_path):
    result = run(py("print('5 skipped in 0.1s')",
                    min_tests_passed=1), tmp_path)
    assert not result.passed


def test_stdin_is_eof_and_argv_is_literal(tmp_path):
    result = run(py("import sys; print(repr(sys.stdin.read()));"
                    "print(sys.argv[1])", timeout=5,
                    stdout_contains=["''", "$HOME"])
                 | {"command": [PY, "-c",
                                "import sys; "
                                "print(repr(sys.stdin.read())); "
                                "print(sys.argv[1])", "$HOME"]},
                 tmp_path)
    assert result.passed, result.failures


@pytest.mark.parametrize("output", [
    "1,234 passed in 0.1s",
    "1 234 passed in 0.1s",
    "1_234 passed in 0.1s",
    "１２３ passed in 0.1s",
    "Tests: 1,234 passed, 1,234 total",
    "00:01 +1,234: All tests passed!",
])
def test_grouped_or_unicode_digits_not_credited(output):
    assert counts(output) is None


def test_summary_on_stderr_and_disagreement_flagged(tmp_path):
    result = run(py("import sys; print('5 passed in 0.1s', "
                    "file=sys.stderr)", min_tests_passed=5), tmp_path)
    assert result.passed, result.failures
    result = run(py("import sys; print('5 passed in 0.1s');"
                    "print('1 passed, 4 failed in 0.1s', "
                    "file=sys.stderr)"), tmp_path)
    assert result.passed, result.failures
    assert result.evidence["tests"] is None
    assert result.evidence["tests_ambiguous"] is True


@pytest.mark.skipif(os.name != "posix", reason="signal exit codes")
def test_expect_shell_spelling_of_signal_death_hinted(tmp_path):
    result = run(py("import os, signal; "
                    "os.kill(os.getpid(), signal.SIGKILL)",
                    expect_exit=137), tmp_path)
    assert not result.passed
    assert "expect_exit -9" in result.failures[0]
