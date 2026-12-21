"""Loop cycle-86 adversarial tests: command check, round 4.

Fresh angles on test-count parsing: digit floods crashed int()
past Python's conversion limit, lookalike (fullwidth/Arabic)
digits credited tests, C1 colour sequences hid real summaries,
a CR-overwritten summary credited invisible tests, unittest's
verdict matched prefixes ("OKAY"), and grouped/decimal numbers
were partially read ("1,234 passed" -> 234). New runner
summaries with stable anchored shapes and totals accounting:
node --test (TAP/spec), deno, maven surefire, cargo-nextest,
playwright. Formats whose counts cannot be accounted honestly
(xctest assertion failures, gradle silent on success, ctest,
ava/bun/cypress/flutter/bazel) stay unsupported: bounds FAIL
rather than guess.
"""
import base64
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import pytest

from showproof.claim import parse_claim
from showproof.checks import _parse_test_counts, run_checks

POSIX = os.name == "posix"
PY = sys.executable
BIG = "9" * 5000


def counts(text, stderr=""):
    return _parse_test_counts(text, stderr)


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


# ------------------------------------------------------- digit attacks

@pytest.mark.parametrize("text", [
    BIG + " passed in 0.1s\n",                       # pytest
    "  " + BIG + " passing (1ms)\n",                 # mocha
    "Ran " + BIG + " tests in 0.1s\nOK\n",           # unittest
    "test result: ok. " + BIG + " passed; 0 failed; "
    "0 ignored; 0 measured\n",                       # cargo
    "Passed!  - Failed: 0, Passed: " + BIG
    + ", Skipped: 0, Total: " + BIG + "\n",          # dotnet
    "OK (" + BIG + " tests, 5 assertions)\n",        # phpunit
    "Tests: " + BIG + ", Assertions: 5, Skipped: 0.\n",
    BIG + " examples, 0 failures\n",                 # rspec
    "Tests: " + BIG + " passed, " + BIG + " total\n",  # jest
    "Tests  " + BIG + " passed (" + BIG + ")\n",     # vitest
    "# tests " + BIG + "\n# pass " + BIG + "\n# fail 0\n",
    "ok | " + BIG + " passed | 0 failed (1ms)\n",    # deno
    "Tests run: " + BIG + ", Failures: 0, Errors: 0, "
    "Skipped: 0\n",                                  # surefire
    "Summary [ 0.1s] " + BIG + " tests run: " + BIG
    + " passed, 0 skipped\n",                        # nextest
    "  " + BIG + " passed (1s)\n",                   # playwright
])
def test_digit_flood_is_no_summary_not_a_crash(text):
    # int() raises ValueError past 4300 digits: a flooding
    # command took the verifier down instead of failing bounds.
    assert counts(text) is None


@pytest.mark.parametrize("text", [
    "５ passed in 0.1s\n",        # fullwidth digit
    "٥ passed in 0.1s\n",        # Arabic-Indic digit
    "Tests: 1,234 passed, 1,234 total\n",   # grouped: was 234
    "Tests: 1.5 passed, 1.5 total\n",       # decimal: was 5
    "1,234 passed in 0.1s\n",
])
def test_lookalike_and_grouped_digits_are_not_summaries(text):
    # No supported runner prints thousands separators or
    # non-ASCII digits; a partial read credits invented counts.
    assert counts(text) is None


def test_digit_flood_command_fails_bounds_cleanly(tmp_path):
    result = run(py(
        "print('9' * 5000 + ' passed in 0.1s')",
        min_tests_passed=1, timeout=10), tmp_path)
    assert not result.passed
    assert any("no test-count summary" in f
               for f in result.failures), result.failures


# ------------------------------------------------- invisible summaries

def test_cr_overwritten_summary_does_not_count():
    # Visible line is "Done."; the 999 summary was overwritten.
    assert counts("999 passed in 0.1s\rDone.               \n") \
        is None
    assert counts("999 passed in 0.1s\r                  \n") \
        is None


def test_cr_progress_and_crlf_summaries_still_count():
    assert counts("50%\r100%\n5 passed in 0.1s\n")["passed"] == 5
    assert counts("5 passed in 0.1s\r\n")["passed"] == 5
    # A trailing CR overwrites nothing yet: still visible.
    assert counts("5 passed in 0.1s\r")["passed"] == 5
    # The overwriting segment is the summary that counts.
    assert counts("999 passed in 0.1s\r1 passed in 0.1s   \n")[
        "passed"] == 1


def test_c1_colour_sequences_are_stripped_like_esc():
    # C1 SGR (U+009B) only: previously not stripped at all, so a
    # real coloured summary was invisible (false FAIL).
    assert counts("\u009b32m999\u009b0m passed in 0.1s\n")[
        "passed"] == 999
    assert counts("9\u009b32m99 passed in 0.1s\n")["passed"] == 999
    # C1 erase is non-SGR CSI: never joined across, like ESC[2K.
    assert counts("999\u009b2K passed in 0.1s\n") is None


# ------------------------------------------------------------ unittest

@pytest.mark.parametrize("text", [
    "Ran 999 tests in 0.1s\nOKAY\n",
    "Ran 999 tests in 0.1s\nFAILEDx\n",
    "Ran 999 tests in 0.1s\nOK whatever\n",
    "log: Ran 999 tests in 0.1s\nOK\n",
    "Ran 5 tests in 0.1s\n\nOK (failures=1)\n",
    "Ran 5 tests in 0.1s\n\nFAILED (skipped=1)\n",
    "Ran 5 tests in 0.1s\n\nOK (whatever=1)\n",
    "Ran 5 tests in 0.1s\n\nNO TESTS RAN\n",
])
def test_unittest_shape_must_be_whole_lines(text):
    assert counts(text) is None


def test_unittest_real_shapes_still_count():
    assert counts("Ran 5 tests in 0.1s\n\nOK (skipped=2)\n") == {
        "runner": "unittest", "passed": 3, "failed": 0,
        "skipped": 2, "total": 5}
    assert counts("Ran 0 tests in 0.000s\n\nNO TESTS RAN\n")[
        "passed"] == 0
    assert counts(
        "Ran 5 tests in 0.1s\n\nFAILED (failures=1, errors=1, "
        "skipped=1)\n")["failed"] == 2


# -------------------------------------------------------- node --test

def test_node_tap_and_spec_blocks():
    tap = ("# tests 5\n# suites 1\n# pass 3\n# fail 1\n"
           "# cancelled 0\n# skipped 1\n# todo 0\n"
           "# duration_ms 12.3\n")
    assert counts(tap) == {"runner": "node", "passed": 3,
                           "failed": 1, "skipped": 1, "total": 5}
    spec = tap.replace("#", "ℹ")
    assert counts(spec)["runner"] == "node"
    # Cancelled = aborted (failed bucket); todo = skipped.
    mixed = ("# tests 5\n# pass 2\n# fail 1\n# cancelled 1\n"
             "# skipped 0\n# todo 1\n")
    got = counts(mixed)
    assert (got["passed"], got["failed"], got["skipped"]) == \
        (2, 2, 1)


@pytest.mark.parametrize("text", [
    "# tests 999\n# pass 1\n# fail 0\n",          # does not add up
    "# tests 2\n# pass 1\n# pass 1\n# fail 0\n",  # category twice
    "# tests 1\n# pass 1\n# skipped 0\n",         # no fail line
    "# pass 999\n# fail 0\n",                     # generic TAP
])
def test_node_block_must_account_for_its_tests(text):
    assert counts(text) is None


# ---------------------------------------------------------------- deno

def test_deno_summary_variants():
    assert counts("ok | 5 passed | 0 failed (12ms)\n") == {
        "runner": "deno", "passed": 5, "failed": 0,
        "skipped": 0, "total": 5}
    got = counts("ok | 5 passed (9 steps) | 0 failed | "
                 "2 ignored | 3 filtered out (12ms)\n")
    # Ignored + filtered out both land in skipped (round 5).
    assert (got["passed"], got["skipped"]) == (5, 5)
    got = counts("FAILED | 4 passed | 1 failed | 1 ignored (1s)\n")
    assert (got["passed"], got["failed"], got["skipped"]) == \
        (4, 1, 1)


@pytest.mark.parametrize("text", [
    "FAILED | 5 passed | 0 failed (12ms)\n",  # uncaught errors
    "ok | 5 passed | 1 failed (12ms)\n",
])
def test_deno_verdict_must_agree_with_failed_count(text):
    assert counts(text) is None


# ------------------------------------------------------- maven surefire

def test_surefire_aggregate_is_the_last_line():
    text = (
        "[INFO] Tests run: 2, Failures: 0, Errors: 0, "
        "Skipped: 0, Time elapsed: 0.1 s -- in com.A\n"
        "[WARNING] Tests run: 3, Failures: 0, Errors: 0, "
        "Skipped: 1, Time elapsed: 0.2 s -- in com.B\n"
        "[INFO] Results:\n"
        "[INFO] Tests run: 5, Failures: 0, Errors: 0, "
        "Skipped: 1\n[INFO] BUILD SUCCESS\n")
    assert counts(text) == {"runner": "surefire", "passed": 4,
                            "failed": 0, "skipped": 1, "total": 5}
    # Flakes passed on rerun, already inside the run count.
    assert counts("[INFO] Tests run: 5, Failures: 0, Errors: 0, "
                  "Skipped: 0, Flakes: 1\n")["passed"] == 5
    assert counts("Tests run: 2, Failures: 2, Errors: 1, "
                  "Skipped: 0\n") is None  # parts exceed the run


# -------------------------------------------------------- cargo-nextest

def test_nextest_summary_variants():
    assert counts("Summary [   0.123s] 5 tests run: 5 passed, "
                  "0 skipped\n")["passed"] == 5
    got = counts("Summary [   0.105s] 1 test run: 0 passed, "
                 "1 failed (1 due to being leaky), 26 skipped\n")
    assert (got["passed"], got["failed"], got["skipped"]) == \
        (0, 1, 26)
    got = counts("Summary [   0.103s] 1 tests run: 1 passed "
                 "(1 leaky), 24 skipped\n")
    assert got["passed"] == 1
    # A partition shard's skipped are tests it did not run:
    # max_tests_skipped sees them, so a shard cannot claim the
    # full suite.
    got = counts("Summary [   0.310s] 13 tests run: 13 passed, "
                 "38 skipped\n")
    assert got["skipped"] == 38
    assert counts("Summary [ 0.1s] 5 tests run: 999 passed, "
                  "0 skipped\n") is None  # does not add up


# ----------------------------------------------------------- playwright

def test_playwright_block_with_detail_lines():
    text = ("  1 failed\n"
            "    [chromium] › a.spec.ts:3:5 › title\n"
            "  1 flaky\n"
            "    [chromium] › b.spec.ts:3:5 › t2\n"
            "  2 skipped\n"
            "  3 passed (10s)\n")
    # Flaky passed on retry: passed bucket.
    assert counts(text) == {"runner": "playwright", "passed": 4,
                            "failed": 1, "skipped": 2, "total": 7}
    got = counts("  1 did not run\n  1 passed (524ms)\n")
    assert (got["passed"], got["skipped"]) == (1, 1)


def test_playwright_previous_suite_not_glued_on():
    got = counts("  9 failed\n  1 passed (1s)\n  5 passed (2s)\n")
    assert (got["passed"], got["failed"]) == (5, 0)


# ------------------------------------------- cross-format / streams

def test_fake_new_format_before_real_summary_loses():
    text = ("# tests 999\n# pass 999\n# fail 0\n"
            "  999 passed (1s)\n"
            "1 passed in 0.1s\n")
    got = counts(text)
    assert (got["runner"], got["passed"]) == ("pytest", 1)


def test_new_format_disagreeing_across_streams_is_ambiguous():
    assert counts("5 passed in 0.1s\n",
                  "# tests 999\n# pass 999\n# fail 0\n") is None


def test_new_runner_bounds_end_to_end(tmp_path):
    result = run(py(
        "print('# tests 5'); print('# pass 5'); "
        "print('# fail 0')",
        min_tests_passed=5, max_tests_skipped=0, timeout=10),
        tmp_path)
    assert result.passed, result.failures
    assert result.evidence["tests"]["runner"] == "node"


# ---------------------------------------------- deliberate limits pinned

@pytest.mark.parametrize("text", [
    # xctest failures are assertion failures, not failed tests:
    # passed cannot be derived honestly.
    "Executed 5 tests, with 0 failures (0 unexpected) in 0.1 "
    "seconds\n",
    # ctest gained an accountable parser in loop 229 (its
    # did-not-run list accounts for skipped/disabled).
    "5 tests completed, 1 failed\n",                     # gradle
    "  5 tests passed\n",                                # ava
    # bun and flutter/dart gained accountable parsers in
    # round 5 (test_loop115_command.py).
    "ok  \texample.com/pkg\t0.123s\n",                   # go test
])
def test_unaccountable_formats_stay_unsupported(text):
    assert counts(text) is None


def test_failed_summary_without_bounds_is_evidence_not_gate(tmp_path):
    # Bounds are opt-in: a command that cats a report containing
    # a failed summary is not itself a test run. The receipt
    # still records the counts; with bounds the same output
    # FAILs (pinned in earlier rounds).
    result = run(py("print('1 failed, 2 passed in 0.1s')",
                    timeout=10), tmp_path)
    assert result.passed, result.failures
    assert result.evidence["tests"]["failed"] == 1


def test_max_skipped_alone_does_not_prove_tests_ran(tmp_path):
    # Deliberate: max_tests_skipped bounds skips only; lint
    # warns to add min_tests_passed (explain.py). Zero tests
    # with zero skipped satisfies the bound as written.
    result = run(py("print('no tests ran in 0.01s')",
                    max_tests_skipped=0, timeout=10), tmp_path)
    assert result.passed, result.failures
    assert result.evidence["tests"]["passed"] == 0


def test_contains_searches_stream_text_not_visible_screen(tmp_path):
    # Deliberate distinction: stdout_contains proves the stream
    # contained the text (progress output counts); only
    # test-count summaries must be the visible final summary.
    result = run(py(
        "import sys; sys.stdout.write('50%\\r100%\\n')",
        stdout_contains="50%", timeout=10), tmp_path)
    assert result.passed, result.failures


def test_mcp_fallback_fails_closed_on_test_bounds(tmp_path):
    # The builtin fallback has no count parser: bounds must fail
    # closed there, never pass unjudged.
    from showproof import mcp
    claim = {"task": "t", "checks": [
        {"type": "command", "command": [PY, "-c",
                                        "print('5 passed in 0.1s')"],
         "min_tests_passed": 5}]}
    result = mcp._builtin_verify(claim)
    assert not result["passed"], result


# ------------------------------------------------------------ exit codes

@pytest.mark.skipif(not POSIX, reason="POSIX signals required")
def test_shell_inner_signal_death_hint(tmp_path):
    # The shell does not exec a waited-for background job, so it
    # reports 128+9; the failure must explain the mapping.
    result = run({"type": "command",
                  "command": "sleep 0.05 & kill -9 $!; wait $!",
                  "expect_exit": -9, "timeout": 10}, tmp_path)
    assert not result.passed
    assert any("128+9" in f and "SIGKILL" in f
               for f in result.failures), result.failures


def test_cwd_with_spaces_and_leading_dash(tmp_path):
    sub = tmp_path / "-weird dir"
    sub.mkdir()
    result = run(py("import os; print(os.getcwd())",
                    cwd="-weird dir", timeout=10), tmp_path)
    assert result.passed, result.failures
    assert result.evidence["stdout"].strip() == str(sub)


# ----------------------------------------------------------------- flood

def test_summary_floods_stay_fast():
    floods = [
        "# pass 1\n" * 100000,
        "  1 passed (1s)\n" * 60000,
        "Tests run: 1, Failures: 0, Errors: 0, Skipped: 0\n"
        * 30000,
        ("a" * 500 + "\r" + "b" * 500 + "\n") * 2000,
    ]
    for text in floods:
        started = time.perf_counter()
        counts(text)
        assert time.perf_counter() - started < 5
