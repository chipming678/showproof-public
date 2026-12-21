"""Loop cycle-115 adversarial tests: command check, round 5.

New accountable runner summaries: exunit, minitest, crystal,
flutter/dart, testthat, scalatest, vstest, bun, junit-platform.
Count attacks: filtered/deselected tests hid from
max_tests_skipped (pytest deselected, cargo/deno filtered out —
the shard hole nextest already closed), a playwright "999
flaky" line printed during the run glued onto the real summary
across ordinary log lines, phpunit ignored unknown categories,
surefire flakes could exceed the run. Env/cwd/timeout/signal/
shell/safe-mode shapes pinned where earlier rounds left gaps.
"""
import base64
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import pytest

from showproof.claim import ClaimError, parse_claim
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


def run(check, base, **kw):
    claim = parse_claim({"task": "cmd", "checks": [_declared_custom(check)]})
    claim.base_dir = str(base)
    return run_checks(claim, **kw)[0]


def py(code, **kw):
    return {"type": "command", "command": [PY, "-c", code], **kw}


# ------------------------------------------------------- new runners

def test_exunit_variants():
    assert counts("5 tests, 1 failure, 1 skipped\n") == {
        "runner": "exunit", "passed": 3, "failed": 1,
        "skipped": 1, "total": 5}
    # Doctests and properties are tests of their own.
    got = counts("1 doctest, 1 property, 11 tests, 1 failure\n")
    assert (got["passed"], got["total"]) == (12, 13)
    # Invalid (setup_all failed) is failed, excluded is skipped.
    got = counts("5 tests, 0 failures, 1 invalid, 2 excluded\n")
    assert (got["passed"], got["failed"], got["skipped"]) == \
        (2, 1, 2)
    assert counts("5 tests, 9 failures\n") is None
    assert counts("5 tests, 0 failures, 1 skipped, 1 skipped\n") \
        is None


def test_minitest_and_crystal():
    assert counts("5 runs, 12 assertions, 1 failures, 0 errors, "
                  "1 skips\n") == {
        "runner": "minitest", "passed": 3, "failed": 1,
        "skipped": 1, "total": 5}
    got = counts("1 runs, 1 assertions, 1 failures, 0 errors, "
                 "0 skips\n")
    assert got["passed"] == 0 and got["failed"] == 1
    assert counts("5 runs, 1 assertions, 9 failures, 0 errors, "
                  "0 skips\n") is None
    assert counts("5 examples, 1 failures, 0 errors, "
                  "1 pending\n") == {
        "runner": "crystal", "passed": 3, "failed": 1,
        "skipped": 1, "total": 5}
    # rspec's shape (no errors field) stays rspec.
    assert counts("5 examples, 1 failure, 1 pending\n")[
        "runner"] == "rspec"


def test_flutter_dart_verdict_lines():
    assert counts("00:01 +5 ~2: All tests passed!\n") == {
        "runner": "flutter", "passed": 5, "failed": 0,
        "skipped": 2, "total": 7}
    got = counts("00:01 +5 ~2 -1: Some tests failed.\n")
    assert (got["passed"], got["failed"], got["skipped"]) == \
        (5, 1, 2)
    assert counts("00:00 +0: No tests ran.\n")["passed"] == 0
    # Verdict must agree with the failed count; progress lines
    # (a test name after the colon) are not summaries.
    assert counts("00:01 +5 -1: All tests passed!\n") is None
    assert counts("00:01 +5: Some tests failed.\n") is None
    assert counts("00:01 +5: loading test.dart\n") is None


def test_testthat_both_reporters():
    assert counts("[ FAIL 1 | WARN 0 | SKIP 2 | PASS 5 ]\n") == {
        "runner": "testthat", "passed": 5, "failed": 1,
        "skipped": 2, "total": 8}
    assert counts("[ OK: 5 | SKIP: 2 | WARN: 0 | FAIL: 1 ]\n") == {
        "runner": "testthat", "passed": 5, "failed": 1,
        "skipped": 2, "total": 8}
    assert counts("[ FAIL 0 | WARN 0 | SKIP 0 | PASS 5 ] x\n") \
        is None


def test_scalatest_block_accounting():
    text = ("[info] Total number of tests run: 4\n"
            "[info] Suites: completed 2, aborted 0\n"
            "[info] Tests: succeeded 4, failed 0, canceled 0, "
            "ignored 0, pending 1\n[info] All tests passed.\n")
    # Run = succeeded + failed; pending never ran.
    assert counts(text) == {"runner": "scalatest", "passed": 4,
                            "failed": 0, "skipped": 1, "total": 5}
    # An aborted suite hides its tests: not verifiable.
    assert counts(text.replace("aborted 0", "aborted 1")) is None
    assert counts(text.replace("run: 4", "run: 999")) is None


def test_vstest_console_block():
    text = ("Test Run Failed.\nTotal tests: 3\n"
            "     Passed: 1\n     Failed: 1\n    Skipped: 1\n"
            " Total time: 1.0 Seconds\n")
    assert counts(text) == {"runner": "vstest", "passed": 1,
                            "failed": 1, "skipped": 1, "total": 3}
    assert counts(text.replace("Total tests: 3",
                               "Total tests: 999")) is None
    assert counts(text.replace("Failed.", "Successful.")) is None


def test_bun_block_must_add_up_and_be_contiguous():
    text = (" 5 pass\n 1 skip\n 1 todo\n 0 fail\n"
            " 12 expect() calls\n"
            "Ran 7 tests across 1 file. [10ms]\n")
    assert counts(text) == {"runner": "bun", "passed": 5,
                            "failed": 0, "skipped": 2, "total": 7}
    # Categories that do not add up to the Ran total: no summary.
    assert counts(text.replace("Ran 7", "Ran 999")) is None
    # A stray pass line above unrelated logs is not glued on.
    got = counts(" 999 pass\nlog\n 1 pass\n 0 fail\n"
                 "Ran 1 tests across 1 file. [1ms]\n")
    assert got["passed"] == 1


def test_junit_platform_tally():
    text = ("[ 2 containers found ]\n[ 0 containers skipped ]\n"
            "[ 5 tests found ]\n[ 1 tests skipped ]\n"
            "[ 4 tests started ]\n[ 0 tests aborted ]\n"
            "[ 3 tests successful ]\n[ 1 tests failed ]\n")
    assert counts(text) == {"runner": "junit-platform",
                            "passed": 3, "failed": 1,
                            "skipped": 1, "total": 5}
    assert counts(text.replace("5 tests found",
                               "999 tests found")) is None
    assert counts(text.replace("4 tests started",
                               "999 tests started")) is None


@pytest.mark.parametrize("text", [
    BIG + " tests, 0 failures\n",
    BIG + " runs, 1 assertions, 0 failures, 0 errors, 0 skips\n",
    BIG + " examples, 0 failures, 0 errors, 0 pending\n",
    "00:01 +" + BIG + ": All tests passed!\n",
    "[ FAIL 0 | WARN 0 | SKIP 0 | PASS " + BIG + " ]\n",
    "Ran " + BIG + " tests across 1 file. [1ms]\n",
])
def test_new_runner_digit_floods_are_no_summary(text):
    assert counts(text) is None


def test_new_runner_bounds_end_to_end(tmp_path):
    result = run(py(
        "print('00:01 +5 ~2: All tests passed!')",
        min_tests_passed=5, max_tests_skipped=0, timeout=10),
        tmp_path)
    assert not result.passed  # 2 skipped over the bound
    assert result.evidence["tests"]["runner"] == "flutter"


# ------------------------------------------- filtered tests are skipped

def test_filtered_tests_count_as_skipped():
    # A filtered shard must not claim the full suite under
    # max_tests_skipped: every runner that reports its filtered
    # count has it in the skipped bucket (nextest already did).
    assert counts("1 passed, 999 deselected in 0.1s\n")[
        "skipped"] == 999
    assert counts("ok | 1 passed | 0 failed | 999 filtered out "
                  "(1ms)\n")["skipped"] == 999
    got = counts("running 1 test\ntest result: ok. 1 passed; "
                 "0 failed; 0 ignored; 0 measured; "
                 "999 filtered out; finished in 0.1s\n")
    assert (got["passed"], got["skipped"]) == (1, 999)


def test_filtered_shard_fails_max_skipped_end_to_end(tmp_path):
    result = run(py("print('1 passed, 999 deselected in 0.1s')",
                    min_tests_passed=1, max_tests_skipped=0,
                    timeout=10), tmp_path)
    assert not result.passed
    assert any("999 test(s) skipped" in f
               for f in result.failures), result.failures


# ------------------------------------------------- playwright glue

def test_playwright_flaky_line_across_logs_not_glued():
    # Printed by a test during the run, ordinary log lines
    # between it and the real anchor: not the summary block.
    got = counts("  999 flaky\nsome log line\n"
                 "  1 passed (1s)\n")
    assert (got["passed"], got["failed"]) == (1, 0)
    got = counts("  999 skipped\n" + "log\n" * 20
                 + "  1 passed (1s)\n")
    assert got["skipped"] == 0
    # The real contiguous block (category + indented details)
    # still counts whole.
    got = counts("  1 failed\n"
                 "    [chromium] › a.spec.ts:3:5 › title\n"
                 "  1 flaky\n"
                 "    [chromium] › b.spec.ts:3:5 › t2\n"
                 "  2 skipped\n  3 passed (10s)\n")
    assert (got["passed"], got["failed"], got["skipped"]) == \
        (4, 1, 2)


# ------------------------------------------------- category attacks

def test_phpunit_unknown_category_is_not_a_summary():
    assert counts("Tests: 5, Assertions: 10, Whatever: 999.\n") \
        is None
    # Real phpunit issue categories still parse; they ran.
    got = counts("Tests: 5, Assertions: 10, Warnings: 1, "
                 "PHPUnit Deprecations: 2.\n")
    assert got["passed"] == 5


def test_surefire_flakes_cannot_exceed_the_run():
    assert counts("Tests run: 1, Failures: 0, Errors: 0, "
                  "Skipped: 0, Flakes: 999\n") is None
    assert counts("Tests run: 5, Failures: 0, Errors: 0, "
                  "Skipped: 0, Flakes: 1\n")["passed"] == 5


def test_rspec_outside_error_stays_unverifiable():
    # An error outside examples means the run did not cleanly
    # finish; the summary alone must not verify bounds.
    assert counts("5 examples, 0 failures, 1 error occurred "
                  "outside of examples\n") is None


# ------------------------------------------------- env / cwd / shell

@pytest.mark.parametrize("env", [
    {"A": 123}, {"A": True}, {"": "x"}, {"A=B": "x"},
    {"A": "x\x00y"},
])
def test_env_shapes_rejected_at_claim_layer(env):
    with pytest.raises(ClaimError):
        parse_claim({"task": "t", "checks": [
            {"type": "command", "command": "true", "env": env}]})


def test_cwd_is_literal_not_expanded(tmp_path):
    # ~ and $HOME are literal relative paths, never expanded:
    # the receipt names the directory that was actually used.
    for cwd in ("~", "$HOME"):
        result = run(py("print(1)", cwd=cwd, timeout=5), tmp_path)
        assert not result.passed
        assert result.evidence["cwd"].endswith(os.sep + cwd)


def test_shell_and_argv_forms_stay_distinct(tmp_path):
    # String: shell features work, evidence says shell.
    result = run({"type": "command",
                  "command": "echo $((20 + 22))", "timeout": 5},
                 tmp_path)
    assert result.passed and result.evidence["shell"] is True
    assert result.evidence["stdout"].strip() == "42"
    # List: no shell — metacharacters are literal arguments.
    result = run({"type": "command",
                  "command": [PY, "-c",
                              "import sys; print(sys.argv[1])",
                              "$(echo pwned); rm -rf /"],
                  "timeout": 5}, tmp_path)
    assert result.passed and result.evidence["shell"] is False
    assert result.evidence["stdout"].strip() == \
        "$(echo pwned); rm -rf /"


@pytest.mark.parametrize("check", [
    {"command": "", "timeout": 5},
    {"command": "   ", "timeout": 5},
    {"command": [""], "timeout": 5},
    {"command": "true", "timeout": 0},
    {"command": "true", "timeout": "5"},
    {"command": "true", "timeout": 10 ** 9},
    {"command": "true", "expect_exit": True},
    {"command": "true", "expect_exit": 0.0},
])
def test_command_field_shapes_rejected(check):
    with pytest.raises(ClaimError):
        parse_claim({"task": "t", "checks": [
            {"type": "command", **check}]})


# ---------------------------------------------- signal / timeout / safe

@pytest.mark.skipif(not POSIX, reason="POSIX signals required")
def test_signal_death_expect_exit_negative(tmp_path):
    result = run(py(
        "import os, signal; "
        "os.kill(os.getpid(), signal.SIGTERM)",
        expect_exit=-15, timeout=5), tmp_path)
    assert result.passed, result.failures
    assert result.evidence["signal_name"] == "SIGTERM"


def test_timeout_kills_and_names_itself(tmp_path):
    started = time.perf_counter()
    result = run(py("import time; time.sleep(30)", timeout=0.5),
                 tmp_path)
    assert not result.passed
    assert time.perf_counter() - started < 10
    assert any("timed out" in f for f in result.failures)
    assert result.evidence["timed_out_after"] == 0.5


def test_safe_mode_blocks_without_executing(tmp_path):
    result = run(py("open('PWNED', 'w')", timeout=5), tmp_path,
                 no_commands=True)
    assert not result.passed
    assert any("blocked by --no-commands" in f
               for f in result.failures)
    assert not (tmp_path / "PWNED").exists()


def test_stdout_not_contains_folded_spellings(tmp_path):
    # Homoglyph and colour-split spellings of the forbidden
    # needle still FAIL (the folded not_contains search).
    for code in ("print('Tr\\u0430ceback')",
                 "print('Trace\\x1b[31mback\\x1b[0m')"):
        result = run(py(code, stdout_not_contains="Traceback",
                        timeout=5), tmp_path)
        assert not result.passed, code


# ------------------------------------------------------------ flood

def test_new_runner_floods_stay_fast():
    floods = [
        "Ran 1 tests across 1 file. [1ms]\n" * 60000,
        "[ 1 tests failed ]\n" * 60000,
        "5 tests, 0 failures\n" * 60000,
        "00:01 +5: All tests passed!\n" * 60000,
        "[ FAIL 0 | WARN 0 | SKIP 0 | PASS 5 ]\n" * 60000,
        "  999 flaky\n" + "    detail line\n" * 20000
        + "  1 passed (1s)\n",
    ]
    for text in floods:
        started = time.perf_counter()
        counts(text)
        assert time.perf_counter() - started < 5
