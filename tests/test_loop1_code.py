"""Loop-1 code-claim feature: test-count bounds on command checks.

Exit 0 alone does not prove tests ran (zero collected, all skipped,
filtered away). min_tests_passed / max_tests_skipped count results
from the runner's own summary: pytest, unittest, jest, vitest,
cargo, mocha. Opt-in; no summary with bounds set FAILs.

Run: pytest tests/test_loop1_code.py OR python3 tests/test_loop1_code.py
"""
import base64
import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.checks import _parse_test_counts, run_check
from showproof.claim import ClaimError, parse_claim
from showproof.explain import explain_claim, lint_claim
from showproof.strength import proof_strength

ROOT = os.path.join(os.path.dirname(__file__), "..")


def _print_cmd(text, **extra):
    if "min_tests_passed" in extra or "max_tests_skipped" in extra:
        # Simulated runner summary: declared-custom provenance,
        # encoded so the literal-summary scan does not fire --
        # parser/bounds logic is what is under test here.
        encoded = base64.b64encode(text.encode()).decode()
        code = ("import base64,sys;"
                f"sys.stdout.write(base64.b64decode('{encoded}')"
                ".decode()+'\\n')")
        extra.setdefault("expect_runner", "custom")
    else:
        code = f"print({text!r})"
    check = {"type": "command",
             "command": [sys.executable, "-c", code]}
    check.update(extra)
    return run_check(check, base_dir=ROOT)


# ---------------------------------------------------------------- parser

def test_parse_pytest_variants():
    got = _parse_test_counts(".....  [100%]\n5 passed in 0.12s", "")
    assert got == {"runner": "pytest", "passed": 5, "failed": 0,
                   "skipped": 0, "total": 5}
    got = _parse_test_counts(
        "== 1 failed, 4 passed, 2 skipped, 1 xfailed, 1 error, "
        "3 deselected, 1 warning in 1.20s ==", "")
    assert got["passed"] == 4 and got["failed"] == 2  # error = failed
    # xfailed and deselected both land in skipped (2 + 1 + 3):
    # deselected tests were filtered out of the invocation, so a
    # filtered shard cannot claim the full suite under
    # max_tests_skipped (loop51/loop115 overturned the old pin
    # that counted only skipped + xfailed).
    assert got["skipped"] == 6
    got = _parse_test_counts("no tests ran in 0.01s", "")
    assert got["passed"] == 0 and got["total"] == 0
    got = _parse_test_counts("\x1b[32m7 passed\x1b[0m in 0.30s", "")
    assert got["passed"] == 7  # ANSI colour stripped


def test_parse_unittest_variants():
    got = _parse_test_counts("", "Ran 7 tests in 0.01s\n\nOK")
    assert got == {"runner": "unittest", "passed": 7, "failed": 0,
                   "skipped": 0, "total": 7}
    got = _parse_test_counts(
        "", "Ran 7 tests in 0.01s\n\nOK (skipped=2)")
    assert got["passed"] == 5 and got["skipped"] == 2
    got = _parse_test_counts(
        "", "Ran 7 tests in 0.01s\n\n"
            "FAILED (failures=1, errors=1, skipped=2)")
    assert got["passed"] == 3 and got["failed"] == 2
    assert got["skipped"] == 2
    # Ran with no verdict line (interrupted) is not a summary.
    assert _parse_test_counts("", "Ran 7 tests in 0.01s") is None


def test_parse_jest_vitest_cargo_mocha():
    got = _parse_test_counts(
        "Tests:       1 failed, 2 skipped, 5 passed, 8 total", "")
    assert got == {"runner": "jest", "passed": 5, "failed": 1,
                   "skipped": 2, "total": 8}
    got = _parse_test_counts("Tests  5 passed | 2 skipped (7)", "")
    assert got["runner"] == "vitest" and got["passed"] == 5
    assert got["skipped"] == 2
    got = _parse_test_counts(
        "test result: ok. 5 passed; 0 failed; 1 ignored; "
        "0 measured\n"
        "test result: ok. 3 passed; 0 failed; 0 ignored; "
        "0 measured", "")
    assert got == {"runner": "cargo", "passed": 8, "failed": 0,
                   "skipped": 1, "total": 9}  # binaries summed
    got = _parse_test_counts("  5 passing (10ms)\n  2 pending", "")
    assert got["runner"] == "mocha" and got["passed"] == 5
    assert got["skipped"] == 2


def test_parse_last_summary_wins_and_garbage_is_none():
    got = _parse_test_counts(
        "3 passed in 0.10s\nsome log\n9 passed in 0.20s", "")
    assert got["passed"] == 9
    assert _parse_test_counts("all green, trust me", "") is None
    assert _parse_test_counts("", "") is None


# ------------------------------------------------------------ integration

def test_bounds_pass_and_counts_recorded():
    result = _print_cmd("120 passed, 2 skipped in 3.10s",
                        min_tests_passed=120, max_tests_skipped=2)
    assert result.passed, result.failures
    assert result.evidence["tests"]["passed"] == 120


def test_all_skipped_exit_zero_fails():
    result = _print_cmd("5 skipped in 0.10s", min_tests_passed=1)
    assert not result.passed
    assert "only 0 test(s) passed" in result.failures[0]


def test_no_tests_ran_fails():
    result = _print_cmd("no tests ran in 0.01s", min_tests_passed=1)
    assert not result.passed


def test_too_many_skipped_fails():
    result = _print_cmd("5 passed, 3 skipped in 0.10s",
                        min_tests_passed=5, max_tests_skipped=0)
    assert not result.passed
    assert any("max_tests_skipped" in f for f in result.failures)


def test_unparseable_summary_fails_loudly():
    result = _print_cmd("tests are fine", min_tests_passed=1)
    assert not result.passed
    assert result.evidence["tests"] is None
    assert "no test-count summary" in result.failures[0]


def test_failed_in_summary_despite_exit_zero_fails():
    result = _print_cmd("1 failed, 4 passed in 0.10s",
                        min_tests_passed=1)
    assert not result.passed
    assert any("1 failed test(s)" in f for f in result.failures)


def test_without_bounds_counts_recorded_but_verdict_unchanged():
    # Back-compat: opt-in only. Counts enrich the receipt; an
    # all-skipped suite still passes a claim that set no bounds.
    result = _print_cmd("5 skipped in 0.10s")
    assert result.passed
    assert result.evidence["tests"]["skipped"] == 5
    result = _print_cmd("hello")
    assert result.passed and "tests" not in result.evidence


def test_real_unittest_suite_counts():
    with tempfile.TemporaryDirectory() as tmp:
        with open(os.path.join(tmp, "test_demo.py"), "w") as fh:
            fh.write(
                "import unittest\n"
                "class T(unittest.TestCase):\n"
                "    def test_a(self): self.assertEqual(1, 1)\n"
                "    def test_b(self): self.assertEqual(2, 2)\n"
                "    @unittest.skip('later')\n"
                "    def test_c(self): pass\n")
        base = {"type": "command",
                "command": [sys.executable, "-m", "unittest",
                            "discover", "-s", tmp]}
        ok = run_check({**base, "min_tests_passed": 2,
                        "max_tests_skipped": 1}, base_dir=tmp)
        assert ok.passed, ok.failures
        assert ok.evidence["tests"] == {
            "runner": "unittest", "passed": 2, "failed": 0,
            "skipped": 1, "total": 3}
        strict = run_check({**base, "min_tests_passed": 2,
                            "max_tests_skipped": 0}, base_dir=tmp)
        assert not strict.passed  # the skip is caught


def test_real_unittest_zero_tests_fails_bounds():
    # discover on an empty dir: "Ran 0 tests ... NO TESTS RAN"
    # (exit code varies by Python version; counts must not).
    with tempfile.TemporaryDirectory() as tmp:
        result = run_check(
            {"type": "command",
             "command": [sys.executable, "-m", "unittest",
                         "discover", "-s", tmp],
             "min_tests_passed": 1}, base_dir=tmp)
        assert not result.passed
        assert result.evidence["tests"]["passed"] == 0
        assert result.evidence["tests"]["runner"] == "unittest"


def test_real_unittest_all_skipped_exit_zero_fails_bounds():
    # The exact lie this feature kills: every test skipped, the
    # runner still exits 0 and prints OK.
    with tempfile.TemporaryDirectory() as tmp:
        with open(os.path.join(tmp, "test_demo.py"), "w") as fh:
            fh.write(
                "import unittest\n"
                "class T(unittest.TestCase):\n"
                "    @unittest.skip('later')\n"
                "    def test_a(self): pass\n")
        result = run_check(
            {"type": "command",
             "command": [sys.executable, "-m", "unittest",
                         "discover", "-s", tmp],
             "min_tests_passed": 1}, base_dir=tmp)
        assert result.evidence["exit_code"] == 0
        assert not result.passed
        assert result.evidence["tests"]["skipped"] == 1


# ------------------------------------------------------------- validation

def test_claim_validation_rejects_trivial_or_bad_bounds():
    for bad in ({"min_tests_passed": 0}, {"min_tests_passed": -1},
                {"min_tests_passed": True}, {"min_tests_passed": 1.5},
                {"min_tests_passed": "5"}, {"max_tests_skipped": -1},
                {"max_tests_skipped": False}):
        check = {"type": "command", "command": "pytest -q", **bad}
        try:
            parse_claim({"task": "t", "checks": [check]})
        except ClaimError:
            continue
        raise AssertionError(f"accepted bad bounds {bad}")
    claim = parse_claim({"task": "t", "checks": [
        {"type": "command", "command": "pytest -q",
         "min_tests_passed": 10, "max_tests_skipped": 0}]})
    assert claim.checks[0]["min_tests_passed"] == 10


def test_runner_rejects_bad_bounds_without_claim_validation():
    result = _print_cmd("5 passed in 0.10s", min_tests_passed="5")
    assert not result.passed
    assert any("invalid min_tests_passed" in f
               for f in result.failures)


# ------------------------------------------------- explain / lint / score

def test_explain_and_lint_cover_bounds():
    claim = parse_claim({"task": "tests pass", "checks": [
        {"type": "command", "command": "python3 -m pytest -q",
         "min_tests_passed": 42, "max_tests_skipped": 0},
        {"type": "file", "path": "app.py", "min_bytes": 10}]})
    entry = explain_claim(claim)["checks"][0]
    assert any("42 tests" in item for item in entry["will_verify"])
    assert any("zero" in item for item in entry["could_fail"])
    weak = parse_claim({"task": "tests pass", "checks": [
        {"type": "command", "command": "python3 -m pytest -q",
         "max_tests_skipped": 0},
        {"type": "file", "path": "app.py", "min_bytes": 10}]})
    messages = " | ".join(w["message"] for w in lint_claim(weak))
    assert "without min_tests_passed" in messages


def test_strength_credits_test_counts():
    def command_points(check):
        claim = parse_claim({"task": "t", "checks": [check]})
        return proof_strength(claim)["components"]["command"]
    bare = command_points({"type": "command",
                           "command": "python3 -m pytest -q"})
    counted = command_points({"type": "command",
                              "command": "python3 -m pytest -q",
                              "min_tests_passed": 42})
    assert counted["points"] > bare["points"]
    assert "how many tests passed" in counted["detail"]


def test_schema_advertises_bounds():
    with open(os.path.join(ROOT, "claim.schema.json")) as fh:
        schema = json.load(fh)
    variants = schema["properties"]["checks"]["items"]["oneOf"]
    command = next(v for v in variants
                   if v["properties"]["type"].get("const") == "command")
    props = command["properties"]
    assert props["min_tests_passed"]["minimum"] == 1
    assert props["max_tests_skipped"]["minimum"] == 0


if __name__ == "__main__":
    failures = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print(f"PASS {name}")
            except Exception as exc:  # noqa: BLE001
                failures += 1
                print(f"FAIL {name}: {exc!r}")
    total = sum(1 for n in globals() if n.startswith("test_"))
    print(f"\n{total - failures}/{total} passed")
    raise SystemExit(1 if failures else 0)
