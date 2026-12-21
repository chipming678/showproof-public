"""Loop cycle-201 adversarial tests: command check, round 8.

Defects proven and fixed: duplicate summary categories were
resolved by whichever line the parser happened to keep, so a
stray second category line could hide or inflate the real one
— pytest "1 deselected, 999 deselected" credited 1 skipped,
jest "5 total, 999 total" and an unknown "999 banana" category
credited a clean summary, playwright/mocha/bun took the
closest/last duplicate ("0 skipped" hiding 999, "999 passing"
inflating 5). All are now rejected as not-a-summary, and
jest/vitest category lists are validated whole. Pest's
jest-shaped line credited under the jest name; it has its own
parser now. Fourteen accountable runner summaries were
unsupported (bounds FAILed real suites): go test -v, gtest,
catch2, doctest, cucumber/behat, busted, testng, jasmine,
robot framework, meson, autotools, ginkgo, twisted trial,
pest — each anchored and totals-accounted like the rest.
A gtest flood of ran lines was quadratic (rest sliced to the
window end per anchor); bounded at the next ran line now.

Sound shapes pinned: plain `go test` (count-free ok line),
gradle/ava/xctest stay unsupported, truecolour/C1 SGR
counts parse, locale-grouped counts do not, binary junk
before a summary does not hide it, a needle that appears only
in the command line itself is not output, timeout evidence
shows the partial output and credits no counts, SIGABRT is
named, relative cwd resolves with absolute evidence, claim
env overrides are named by key only while inherited vars pass
through.
"""
import base64
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import pytest

from showproof.checks import _parse_test_counts, \
    _run_check

PY = sys.executable


def counts(text):
    return _parse_test_counts(text, "")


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


def run(check, base, **kw):
    return _run_check({"type": "command", **_declared_custom(check)}, str(base), **kw)


# ------------------------------------------ duplicate-category gaming

@pytest.mark.parametrize("text", [
    "5 passed, 1 deselected, 999 deselected in 0.1s\n",
    "5 passed, 1 subtests failed, 999 subtests failed in 0.1s\n",
    "5 passed, 1 warning, 2 warnings in 0.1s\n",
    "Tests: 5 passed, 5 total, 999 total\n",
    "Tests: 5 passed, 999 banana, 5 total\n",
    "Tests: 5 passed\n",  # jest always prints its total
    "Tests  5 passed | 0 skipped | 999 skipped (5)\n",
    "Tests  5 passed | 999 banana (5)\n",
    "  999 skipped\n  0 skipped\n  5 passed (1s)\n",   # playwright
    "  999 failing\n  0 failing\n  5 passing (10ms)\n",  # mocha
    "  999 pending\n  0 pending\n  5 passing (10ms)\n",
    "  5 passing (10ms)\n  999 passing (10ms)\n",
    " 5 pass\n 999 skip\n 0 skip\n 0 fail\n"
    "Ran 5 tests across 1 file. [10ms]\n",             # bun
])
def test_duplicate_categories_are_not_summaries(text):
    assert counts(text) is None


def test_duplicate_category_bounds_fail_end_to_end(tmp_path):
    script = "print('Tests: 5 passed, 5 total, 999 total')"
    result = run({"command": [PY, "-c", script],
                  "min_tests_passed": 5}, tmp_path)
    assert not result.passed
    assert "no test-count summary" in result.failures[-1]


# ------------------------------------------------------- new runners

@pytest.mark.parametrize("text,runner,passed,failed,skipped", [
    ("=== RUN   TestA\n--- PASS: TestA (0.00s)\n"
     "=== RUN   TestB\n--- SKIP: TestB (0.00s)\n"
     "=== RUN   TestC\n=== RUN   TestC/sub\n"
     "    --- PASS: TestC/sub (0.00s)\n--- PASS: TestC (0.01s)\n"
     "PASS\nok  \texample.com/pkg\t0.123s\n", "go", 2, 0, 1),
    ("[==========] 5 tests from 2 test suites ran. (10 ms total)\n"
     "[  PASSED  ] 3 tests.\n"
     "[  SKIPPED ] 1 test, listed below:\n[  SKIPPED ] Foo.Skip\n"
     "[  FAILED  ] 1 test, listed below:\n[  FAILED  ] Foo.Bar\n"
     "\n 1 FAILED TEST\n  YOU HAVE 2 DISABLED TESTS\n",
     "gtest", 3, 1, 3),
    ("test cases:  5 |  3 passed | 1 failed | 1 skipped\n"
     "assertions: 10 |  9 passed | 1 failed\n", "catch2", 3, 1, 1),
    ("All tests passed (10 assertions in 5 test cases)\n",
     "catch2", 5, 0, 0),
    ("[doctest] test cases: 5 | 3 passed | 1 failed | 1 skipped\n"
     "[doctest] assertions: 10 | 9 passed | 1 failed |\n"
     "[doctest] Status: FAILURE!\n", "doctest", 3, 1, 1),
    ("3 scenarios (1 failed, 1 skipped, 1 passed)\n"
     "10 steps (1 failed, 2 skipped, 7 passed)\n",
     "cucumber", 1, 1, 1),
    ("3 successes / 1 failure / 1 error / 1 pending : "
     "0.012 seconds\n", "busted", 3, 2, 1),
    ("Total tests run: 5, Passes: 3, Failures: 1, Skips: 1\n",
     "testng", 3, 1, 1),
    ("5 specs, 1 failure, 1 pending spec\n", "jasmine", 3, 1, 1),
    ("5 tests, 3 passed, 1 failed, 1 skipped\n", "robot", 3, 1, 1),
    ("Ok:                3\nExpected Fail:     1\n"
     "Fail:              1\nUnexpected Pass:   1\n"
     "Skipped:           1\nTimeout:           1\n",
     "meson", 4, 2, 2),
    ("# TOTAL: 8\n# PASS:  3\n# SKIP:  1\n# XFAIL: 1\n"
     "# FAIL:  1\n# XPASS: 1\n# ERROR: 1\n",
     "autotools", 4, 2, 2),
    ("Ran 5 of 10 Specs in 0.001 seconds\n"
     "SUCCESS! -- 5 Passed | 0 Failed | 0 Pending | 0 Skipped\n",
     "ginkgo", 5, 0, 5),
    ("Ran 6 tests in 0.123s\n\nFAILED (failures=1, errors=1, "
     "skips=1, expected failures=1, successes=2)\n",
     "trial", 2, 2, 2),
    ("  Tests:    1 failed, 2 skipped, 5 passed (10 assertions)\n"
     "  Duration: 0.12s\n", "pest", 5, 1, 2),
])
def test_new_runner_summaries(text, runner, passed, failed, skipped):
    got = counts(text)
    assert got == {"runner": runner, "passed": passed,
                   "failed": failed, "skipped": skipped,
                   "total": passed + failed + skipped}


@pytest.mark.parametrize("text", [
    # Totals that do not account, verdicts that lie.
    "[==========] 5 tests from 1 test suite ran. (10 ms total)\n"
    "[  PASSED  ] 999 tests.\n",
    "test cases: 5 | 999 passed\nassertions: 1 | 1 passed\n",
    "[doctest] test cases: 5 | 4 passed | 1 failed | 0 skipped\n"
    "[doctest] assertions: 10 | 9 passed | 1 failed |\n"
    "[doctest] Status: SUCCESS!\n",
    "3 scenarios (999 passed)\n10 steps (10 passed)\n",
    "3 scenarios (3 passed)\n10 steps (999 passed)\n",
    "Total tests run: 5, Passes: 999, Failures: 0, Skips: 0\n",
    "5 specs, 999 failures\n",
    "5 tests, 999 passed, 0 failed\n",
    "# TOTAL: 5\n# PASS:  999\n# SKIP:  0\n# XFAIL: 0\n"
    "# FAIL:  0\n# XPASS: 0\n# ERROR: 0\n",
    "FAIL! -- 5 Passed | 0 Failed | 0 Pending | 0 Skipped\n",
    "Ran 5 tests in 0.1s\n\nPASSED (failures=1, successes=4)\n",
    "Ran 5 tests in 0.1s\n\nFAILED (successes=999)\n",
    "  Tests: 999 passed, 999 banana (10 assertions)\n",
    # go: plain ok line carries no count; a RUN with no result
    # and a lying verdict account for nothing.
    "ok  \texample.com/pkg\t0.123s\n",
    "=== RUN   TestA\nPASS\nok  \tpkg\t0.1s\n",
    "=== RUN   TestA\n--- FAIL: TestA (0.00s)\n"
    "PASS\nok  \tpkg\t0.1s\n",
    "--- PASS: TestA (0.00s)\nPASS\nok  \tpkg\t0.1s\n",
    # Deliberate limits stay: skipped cannot be accounted.
    # (ctest joined the supported set in loop 229: its
    # did-not-run list accounts for skipped/disabled.)
    "5 tests completed, 1 failed\n",                     # gradle
    "  5 tests passed\n",                                # ava
    "Executed 5 tests, with 0 failures (0 unexpected) "
    "in 0.1 seconds\n",                                  # xctest
])
def test_unaccountable_or_lying_summaries_rejected(text):
    assert counts(text) is None


def test_go_packages_sum_and_zero_tests(tmp_path):
    text = ("=== RUN   TestA\n--- PASS: TestA (0.00s)\n"
            "PASS\nok  \ta\t0.1s\n"
            "=== RUN   TestB\n--- FAIL: TestB (0.00s)\n"
            "FAIL\nFAIL\tb\t0.2s\n")
    assert counts(text)["passed"] == 1
    assert counts(text)["failed"] == 1
    zero = "testing: warning: no tests to run\nPASS\nok  \ta\t0.1s\n"
    assert counts(zero)["passed"] == 0
    # End to end: bounds read the go summary.
    script = ("print('=== RUN   TestA');"
              "print('--- PASS: TestA (0.00s)');"
              "print('PASS');print('ok  \\tpkg\\t0.1s')")
    result = run({"command": [PY, "-c", script],
                  "min_tests_passed": 1, "max_tests_skipped": 0},
                 tmp_path)
    assert result.passed, result.failures
    assert result.evidence["tests"]["runner"] == "go"


# --------------------------------------------------------- sound pins

def test_colour_and_locale_count_shapes():
    assert counts("\x1b[38;2;0;255;0m5 passed\x1b[0m "
                  "in 0.1s\n")["passed"] == 5
    assert counts("\u009b32m5\u009b0m passed in 0.1s\n")["passed"] == 5
    # No supported runner prints grouped counts; a grouped or
    # decimal shape is not a summary, never a partial read.
    assert counts("1,234 passed in 0.1s\n") is None
    assert counts("1.234 passed in 0.1s\n") is None
    assert counts("Tests: 1,234 passed, 1,234 total\n") is None


def test_binary_junk_before_summary(tmp_path):
    script = ("import sys;"
              "sys.stdout.buffer.write(b'\\x00\\xff\\xfe junk\\n');"
              "print('5 passed in 0.1s')")
    result = run({"command": [PY, "-c", script],
                  "min_tests_passed": 5}, tmp_path)
    assert result.passed, result.failures


def test_needle_in_command_line_is_not_output(tmp_path):
    (tmp_path / "f.txt").write_text("nothing here\n")
    result = run({"command": ["grep", "NEEDLEXYZ", "f.txt"],
                  "expect_exit": 1,
                  "stdout_contains": "NEEDLEXYZ"}, tmp_path)
    assert not result.passed
    assert "does not contain" in result.failures[-1]


def test_timeout_partial_output_credits_nothing(tmp_path):
    script = ("import time;print('5 passed in 0.1s',flush=True);"
              "time.sleep(30)")
    result = run({"command": [PY, "-c", script], "timeout": 0.5,
                  "min_tests_passed": 5}, tmp_path)
    assert not result.passed
    assert "timed out" in result.failures[0]
    assert "5 passed" in result.evidence["stdout"]
    assert result.evidence.get("timed_out_after") == 0.5
    assert "tests" not in result.evidence


@pytest.mark.skipif(os.name != "posix", reason="signal exit codes")
def test_sigabrt_named(tmp_path):
    result = run({"command": [PY, "-c",
                              "import os,signal;"
                              "os.kill(os.getpid(),signal.SIGABRT)"],
                  "expect_exit": -6}, tmp_path)
    assert result.passed, result.failures
    assert result.evidence["signal_name"] == "SIGABRT"


def test_relative_cwd_and_env_keys_only(tmp_path, monkeypatch):
    (tmp_path / "sub").mkdir()
    monkeypatch.setenv("SHOWPROOF_LOOP201_INHERITED", "inherited")
    script = ("import os;print(os.environ.get("
              "'SHOWPROOF_LOOP201_INHERITED'));"
              "print(os.environ.get('CLAIM_SET'))")
    result = run({"command": [PY, "-c", script], "cwd": "sub",
                  "env": {"CLAIM_SET": "claim-secret-value"},
                  "stdout_contains": "inherited"}, tmp_path)
    assert result.passed, result.failures
    assert result.evidence["cwd"] == str(tmp_path / "sub")
    assert result.evidence["env_keys"] == ["CLAIM_SET"]
    assert "claim-secret-value" not in str(result.evidence["env_keys"])
