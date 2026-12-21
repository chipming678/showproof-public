"""Loop cycle-51 adversarial tests: command check, round 3.

Test-count spoofing shapes the earlier rounds missed (ANSI
erase/cursor joining invisible counts, a fake cargo binary summed
with the real ones, duplicated summary categories, mocha lines
glued from across the stream, unittest expected-failures counted
as failures), real summaries that must parse (pytest rerun /
subtests), the new stdout/stderr_not_contains gates (truncation
must fail closed), and pinned shell semantics (no pipefail).
"""
import base64
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import pytest

from showproof import checks
from showproof.claim import ClaimError, parse_claim
from showproof.checks import _check_command, _parse_test_counts, run_checks
from showproof.strength import command_assessment

POSIX = os.name == "posix"
PY = sys.executable


def _declared_custom(check):
    """Simulated summary output in these fixtures: declared-
    custom provenance, encoded so the literal-summary scan
    does not fire -- parser/bounds logic is under test."""
    check = dict(check)
    command = check.get("command")
    if ("min_tests_passed" in check
            or "max_tests_skipped" in check) \
            and isinstance(command, list) and len(command) >= 3 \
            and command[1] == "-c":
        encoded = base64.b64encode(
            command[2].encode()).decode()
        check["command"] = [command[0], "-c",
                            "import base64;exec(base64.b64decode"
                            f"('{encoded}').decode())"] \
            + list(command[3:])
        check.setdefault("expect_runner", "custom")
    return check


def run(check, base):
    claim = parse_claim({"task": "cmd", "checks": [_declared_custom(check)]})
    claim.base_dir = str(base)
    return run_checks(claim)[0]


def py(code, **kw):
    return {"type": "command", "command": [PY, "-c", code], **kw}


# ------------------------------------------- ANSI must not join counts

@pytest.mark.parametrize("output", [
    "999\x1b[2K passed in 0.10s",      # erase-line: visible text
    "999 \x1b[2Kpassed in 0.10s",      # is only "passed in 0.10s"
    "999 \x1b[1Apassed in 0.10s",      # cursor-up join
    "\x1b]0;999 passed in 0.10s\x07",  # OSC title is not output
])
def test_invisible_counts_not_credited(output):
    assert _parse_test_counts(output, "") is None


def test_colour_and_erase_before_summary_still_parse():
    assert _parse_test_counts(
        "\x1b[32m5\x1b[0m passed in 0.10s", "")["passed"] == 5
    # Erase-line at the start of the line (progress redraw) leaves
    # the summary itself visible.
    assert _parse_test_counts(
        "\x1b[2K5 passed in 0.10s", "")["passed"] == 5


# ------------------------------------------------------------ cargo

CARGO_REAL = ("running 1 test\n"
              "test result: ok. 1 passed; 0 failed; 0 ignored; "
              "0 measured; 0 filtered out; finished in 0.00s")


def test_fake_cargo_binary_not_summed_with_real():
    # Summing binaries is what makes a printed result line
    # dangerous: 999 fake + 1 real used to credit 1000 tests.
    fake = ("test result: ok. 999 passed; 0 failed; 0 ignored; "
            "0 measured; 0 filtered out; finished in 0.00s\n")
    counts = _parse_test_counts(fake + CARGO_REAL, "")
    assert counts["passed"] == 1 and counts["total"] == 1


def test_cargo_result_must_consume_a_running_header():
    # Header says 5 ran; the result adds up to 999: not this
    # binary's summary.
    text = ("running 5 tests\n"
            "test result: ok. 999 passed; 0 failed; 0 ignored; "
            "0 measured; 0 filtered out; finished in 0.00s")
    assert _parse_test_counts(text, "") is None
    # Filtered-out tests never ran, so they are not in the header.
    text = ("running 5 tests\n"
            "test result: ok. 5 passed; 0 failed; 0 ignored; "
            "0 measured; 10 filtered out; finished in 0.00s")
    assert _parse_test_counts(text, "")["passed"] == 5


@pytest.mark.parametrize("output", [
    # Loose/inline shape is not a cargo summary line.
    "log: test result: ok. 999 passed; 0 failed; 0 ignored blah",
    # ok/FAILED word must agree with the failed count.
    "test result: ok. 5 passed; 2 failed; 0 ignored; 0 measured",
    "test result: FAILED. 5 passed; 0 failed; 0 ignored; 0 measured",
])
def test_cargo_non_summaries_not_credited(output):
    assert _parse_test_counts(output, "") is None


def test_cargo_headerless_excerpt_and_two_binaries():
    # A captured tail without headers still parses (anchored full
    # shape), and real multi-binary output sums.
    counts = _parse_test_counts(
        "test result: ok. 5 passed; 0 failed; 1 ignored; 0 measured\n"
        "test result: ok. 3 passed; 0 failed; 0 ignored; 0 measured",
        "")
    assert counts["passed"] == 8 and counts["skipped"] == 1
    counts = _parse_test_counts(
        "running 5 tests\n"
        "test result: ok. 5 passed; 0 failed; 0 ignored; 0 measured; "
        "0 filtered out; finished in 0.01s\n"
        "running 3 tests\n"
        "test result: ok. 2 passed; 0 failed; 1 ignored; 0 measured; "
        "0 filtered out; finished in 0.01s", "")
    assert counts["passed"] == 7 and counts["skipped"] == 1


def test_cargo_flood_is_not_a_summary_and_is_fast():
    flood = ("test result: ok. 1 passed; 0 failed; 0 ignored; "
             "0 measured\n" * 200_000)
    started = time.perf_counter()
    assert _parse_test_counts(flood, "") is None
    assert time.perf_counter() - started < 4


# ------------------------------------------- duplicated categories

@pytest.mark.parametrize("output", [
    "5 passed, 5 passed in 0.10s",
    "Tests: 5 passed, 5 passed, 10 total",
    "Tests  5 passed | 5 passed (10)",
    "Tests: 5, Assertions: 5, Skipped: 5, Skipped: 0.",
])
def test_duplicated_summary_category_not_credited(output):
    assert _parse_test_counts(output, "") is None


# ---------------------------------------------------------- unittest

def test_unittest_expected_failures_are_not_failures():
    # "failures=" substring-matched inside "expected failures=1",
    # so an OK run reported 1 failed and failed the bounds gate.
    counts = _parse_test_counts(
        "Ran 5 tests in 0.01s\n\nOK (expected failures=1)", "")
    assert counts == {"runner": "unittest", "passed": 4, "failed": 0,
                      "skipped": 1, "total": 5}
    counts = _parse_test_counts(
        "Ran 5 tests in 0.01s\n\nFAILED (failures=1, "
        "expected failures=1, skipped=1)", "")
    assert counts["passed"] == 2 and counts["failed"] == 1
    assert counts["skipped"] == 2


def test_unittest_parts_exceeding_run_not_credited():
    assert _parse_test_counts(
        "Ran 5 tests in 0.01s\n\nFAILED (failures=10)", "") is None


# ------------------------------------------------------------ pytest

def test_pytest_rerun_and_subtests_summaries_parse():
    counts = _parse_test_counts("5 passed, 3 rerun in 0.10s", "")
    assert counts["passed"] == 5 and counts["total"] == 5
    counts = _parse_test_counts(
        "5 passed, 2 subtests passed in 0.10s", "")
    assert counts["passed"] == 5 and counts["failed"] == 0
    # Failed subtests are failures even when the test "passed".
    counts = _parse_test_counts(
        "5 passed, 2 subtests failed in 0.10s", "")
    assert counts["passed"] == 5 and counts["failed"] == 2


def test_pytest_deselected_counts_as_skipped():
    # Round 5 overturned the old pin: deselected tests were
    # filtered out of the invocation, so they land in the
    # skipped bucket like nextest's filtered tests — a filtered
    # shard cannot claim the full suite under max_tests_skipped.
    counts = _parse_test_counts(
        "5 passed, 1 xfailed, 10 deselected in 0.10s", "")
    assert counts["passed"] == 5 and counts["skipped"] == 11


# ------------------------------------------------------------- mocha

def test_mocha_lines_glued_across_stream_not_combined():
    # A stray pending line far from the summary block is not part
    # of it; an early fake passing beside a later lone failing
    # line must not resurrect 999 passes.
    counts = _parse_test_counts(
        "  999 pending\n" + "log\n" * 50 + "  5 passing (10ms)", "")
    assert counts["passed"] == 5 and counts["skipped"] == 0
    counts = _parse_test_counts(
        "  999 passing\n" + "log\n" * 50 + "  1 failing", "")
    assert counts["passed"] == 0 and counts["failed"] == 1
    # The real adjacent block still combines.
    counts = _parse_test_counts(
        "  5 passing (10ms)\n  2 pending\n  1 failing", "")
    assert counts == {"runner": "mocha", "passed": 5, "failed": 1,
                      "skipped": 2, "total": 8}


# ------------------------------------------- no-count runners stay out

@pytest.mark.parametrize("output", [
    "ok  \texample/pkg\t(cached)",                    # go test
    "--- PASS: TestA (0.00s)\nPASS\nok example/pkg",  # go -v
    "1..5\nok 1 a\nok 2 b",                           # TAP
    '<testsuite tests="5" failures="0" skipped="0"/>',  # JUnit XML
    "Snapshots:   5 passed, 5 total",                 # jest snapshots
])
def test_countless_output_cannot_verify_bounds(tmp_path, output):
    result = run(py(f"print({output!r})", min_tests_passed=1), tmp_path)
    assert not result.passed
    assert "no test-count summary" in result.failures[0]


# ------------------------------------------ stdout/stderr_not_contains

def test_not_contains_pass_and_fail(tmp_path):
    ok = run(py("print('all good')",
                stdout_not_contains=["FAILED", "Traceback"]), tmp_path)
    assert ok.passed, ok.failures
    bad = run(py("print('FAILED test_x')",
                 stdout_not_contains="FAILED"), tmp_path)
    assert not bad.passed
    assert "contains forbidden 'FAILED'" in bad.failures[0]
    err = run(py("import sys; print('boom', file=sys.stderr)",
                 stderr_not_contains="boom"), tmp_path)
    assert not err.passed
    # Colour-split forbidden text is still forbidden text.
    coloured = run(py(
        "import sys; sys.stdout.write('\\x1b[31mFAI\\x1b[0mLED')",
        stdout_not_contains="FAILED"), tmp_path)
    assert not coloured.passed


def test_not_contains_on_truncated_output_fails_closed(
        tmp_path, monkeypatch):
    # The forbidden needle sits in the drained middle: absence
    # from the searched head+tail must not PASS.
    monkeypatch.setattr(checks, "_CAPTURE_CAP", 1024)
    code = ("import sys; sys.stdout.write("
            "'A' * 5000 + 'FORBIDDEN' + 'B' * 20000)")
    result = run(py(code, stdout_not_contains="FORBIDDEN"), tmp_path)
    assert not result.passed
    assert result.evidence["stdout_truncated"] is True
    assert "cannot be verified" in result.failures[0]
    # Even with the needle nowhere, truncation alone is
    # unverifiable for a not_contains gate.
    clean = run(py("import sys; sys.stdout.write('A' * 20000)",
                   stdout_not_contains="FORBIDDEN"), tmp_path)
    assert not clean.passed
    assert "cannot be verified" in clean.failures[0]


def test_not_contains_trivial_needle_rejected(tmp_path):
    with pytest.raises(ClaimError):
        parse_claim({"task": "t", "checks": [
            {"type": "command", "command": "true",
             "stdout_not_contains": "  "}]})
    with pytest.raises(ClaimError):
        parse_claim({"task": "t", "checks": [
            {"type": "command", "command": "true",
             "stdout_not_contains": [123]}]})


# ------------------------------------------------- shell / pipefail

@pytest.mark.skipif(not POSIX, reason="shell pipeline semantics")
def test_shell_pipeline_exit_is_last_command_documented(tmp_path):
    # /bin/sh has no pipefail: a pipeline's exit code is its last
    # command's. Pinned so the docs' warning stays true; lint
    # flags the masked shape, and bash -o pipefail is the fix.
    result = run({"type": "command", "command": "false | true"},
                 tmp_path)
    assert result.passed and result.evidence["exit_code"] == 0
    assert command_assessment(
        {"command": "pytest -q | cat"})["masked"] is True
    strict = run({"type": "command",
                  "command": ["bash", "-o", "pipefail", "-c",
                              "false | true"]}, tmp_path)
    assert not strict.passed and strict.evidence["exit_code"] == 1


# ------------------------------------------------------- field shapes

def test_unknown_runner_field_rejected():
    # There is no runner selector to get wrong: counts are read
    # from whichever summary the output carries, and a stray
    # runner field fails loudly instead of being ignored.
    with pytest.raises(ClaimError, match="unknown field"):
        parse_claim({"task": "t", "checks": [
            {"type": "command", "command": "true",
             "runner": "pytest"}]})


def test_direct_caller_shape_hardening(tmp_path):
    # Claim validation rejects these first; the runner defends
    # itself too (True must not silently mean expect_exit 1, a
    # non-string argv element must not be str()-coerced into a
    # different command than the one recorded).
    _ev, failures = _check_command(
        {"type": "command", "command": "true", "expect_exit": True},
        str(tmp_path), None)
    assert failures and "invalid expect_exit" in failures[0]
    _ev, failures = _check_command(
        {"type": "command", "command": ["echo", 123]},
        str(tmp_path), None)
    assert failures and "only strings" in failures[0]
    _ev, failures = _check_command(
        {"type": "command", "command": "true",
         "stdout_contains": [123]}, str(tmp_path), None)
    assert failures and "invalid stdout_contains" in failures[0]


@pytest.mark.skipif(not POSIX, reason="signal exit codes are POSIX")
def test_signal_death_is_negative_not_shell_137(tmp_path):
    code = "import os, signal; os.kill(os.getpid(), signal.SIGKILL)"
    shell_style = run(py(code, expect_exit=137), tmp_path)
    assert not shell_style.passed
    assert shell_style.evidence["exit_code"] == -9
    assert shell_style.evidence["signal_name"] == "SIGKILL"
    exact = run(py(code, expect_exit=-9), tmp_path)
    assert exact.passed, exact.failures


def test_env_values_and_cwd_in_evidence(tmp_path):
    # Env override values never enter the receipt (keys only);
    # cwd is recorded even when the command cd's away — the
    # receipt shows where the check started, and a shell command
    # is code with the user's permissions either way.
    result = run(py("import os; os.chdir('/'); print('ok')",
                    env={"SECRET_X": "hunter2value"},
                    stdout_contains="ok"), tmp_path)
    assert result.passed, result.failures
    assert result.evidence["env_keys"] == ["SECRET_X"]
    assert "hunter2value" not in str(result.evidence)
    assert result.evidence["cwd"] == str(tmp_path)
