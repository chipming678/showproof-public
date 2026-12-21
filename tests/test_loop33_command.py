"""Loop cycle-33 adversarial tests: command check, round 3.

Shell injection via claim fields, env leakage (the chain signing
key reached the command child), setsid daemons outliving a PASS,
output-flood parser stalls, ANSI/CR/binary matching, 126/127
honesty, signal evidence, cwd deleted mid-run, new test-count
parsers (dotnet/phpunit/rspec), stdout_contains at the truncation
boundary.
"""
import base64
import json
import os
import signal
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import pytest

from showproof.claim import parse_claim
from showproof.checks import _CAPTURE_CAP, _parse_test_counts, run_checks

POSIX = os.name == "posix"
LINUX = sys.platform.startswith("linux")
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


# ------------------------------------------- injection via claim fields

def test_cwd_and_env_metacharacters_are_literal(tmp_path):
    weird = tmp_path / "cwd;echo pwned $(id)"
    weird.mkdir()
    marker = tmp_path / "pwned"
    result = run(py(
        "import os; print(os.getcwd()); print(os.environ['X'])",
        cwd=weird.name,
        env={"X": f"$(touch {marker}) `id` ; rm -rf /"}), tmp_path)
    assert result.passed, result.failures
    assert str(weird) in result.evidence["stdout"]
    assert "$(touch" in result.evidence["stdout"]
    assert not marker.exists()


@pytest.mark.skipif(not POSIX, reason="POSIX shell form required")
def test_shell_env_value_is_not_re_evaluated(tmp_path):
    marker = tmp_path / "pwned"
    result = run({"type": "command",
                  "command": "printf '%s' \"$X\"",
                  "env": {"X": f"$(touch {marker})"},
                  "stdout_contains": "$(touch"}, tmp_path)
    assert result.passed, result.failures
    assert not marker.exists()


# ------------------------------------------------------- env leakage

def test_chain_key_withheld_from_command(tmp_path, monkeypatch):
    # The verifier's history-signing secret must not reach the
    # command child: printing it would put it in the shared
    # receipt and let anyone forge sealed history.
    monkeypatch.setenv("SHOWPROOF_CHAIN_KEY", "topsecretkey123")
    result = run(py(
        "import os; print(os.environ.get('SHOWPROOF_CHAIN_KEY'))"),
        tmp_path)
    assert result.passed, result.failures
    assert result.evidence["stdout"].strip() == "None"
    assert result.evidence["chain_key_withheld"] is True
    assert "topsecretkey123" not in json.dumps(result.evidence)
    # A claim explicitly setting it gets its own (non-secret) value.
    explicit = run(py(
        "import os; print(os.environ.get('SHOWPROOF_CHAIN_KEY'))",
        env={"SHOWPROOF_CHAIN_KEY": "claim-own-value"}), tmp_path)
    assert explicit.evidence["stdout"].strip() == "claim-own-value"
    assert "chain_key_withheld" not in explicit.evidence


def test_claim_env_dangerous_keys_named_in_evidence(tmp_path):
    # Claim-set LD_PRELOAD/PATH are the command author's choice
    # (the command is code anyway), but the receipt must name the
    # keys so a reviewer sees the result was shaped. Empty PATH is
    # sanitized to the platform default, never cwd lookup.
    result = run(py(
        "import os; print(os.environ.get('LD_PRELOAD')); "
        "print(os.environ.get('PATH'))",
        env={"LD_PRELOAD": "/tmp/evil.so", "PATH": ""}), tmp_path)
    assert result.passed, result.failures
    assert result.evidence["env_keys"] == ["LD_PRELOAD", "PATH"]
    assert result.evidence["path_sanitized"] is True
    assert result.evidence["stdout"].splitlines()[1] not in ("", ".")


# ------------------------------------------- daemons escaping the verdict

@pytest.mark.skipif(not LINUX, reason="token scan uses /proc")
def test_setsid_daemon_does_not_outlive_pass(tmp_path):
    # Leader exits 0 promptly; its setsid daemon (new session,
    # reparented to init) used to survive the group check and
    # write after the PASS.
    marker = tmp_path / "daemon-wrote"
    grandchild = (f"import time; time.sleep(0.9); "
                  f"open({str(marker)!r}, 'w').write('late')")
    code = (f"import subprocess, sys, time; "
            f"subprocess.Popen([sys.executable, '-c', {grandchild!r}], "
            f"start_new_session=True, stdout=subprocess.DEVNULL, "
            f"stderr=subprocess.DEVNULL); "
            f"time.sleep(0.3); print('ok')")
    result = run(py(code, stdout_contains="ok"), tmp_path)
    assert result.passed, result.failures
    assert result.evidence.get("lingering_processes_killed") is True
    time.sleep(1.1)
    assert not marker.exists(), "setsid daemon wrote after the verdict"


@pytest.mark.skipif(not LINUX, reason="token scan uses /proc")
def test_double_fork_daemon_does_not_outlive_pass(tmp_path):
    marker = tmp_path / "daemon-wrote"
    daemon = (
        "import os, time\n"
        "if os.fork() == 0:\n"
        "    os.setsid()\n"
        "    if os.fork() == 0:\n"
        "        time.sleep(0.9)\n"
        f"        open({str(marker)!r}, 'w').write('late')\n"
        "    os._exit(0)\n"
        "os.wait()\n"
        "print('ok')\n")
    result = run(py(daemon, stdout_contains="ok"), tmp_path)
    assert result.passed, result.failures
    time.sleep(1.2)
    assert not marker.exists(), "double-fork daemon wrote after verdict"


@pytest.mark.skipif(not LINUX, reason="token scan uses /proc")
def test_timeout_kills_reparented_grandchild(tmp_path):
    # Intermediate parent dies before the timeout, so at kill time
    # the grandchild's parent chain no longer leads to the leader.
    marker = tmp_path / "grandchild-wrote"
    grandchild = (f"import time; time.sleep(1.6); "
                  f"open({str(marker)!r}, 'w').write('late')")
    middle = (f"import subprocess, sys; "
              f"subprocess.Popen([sys.executable, '-c', "
              f"{grandchild!r}], start_new_session=True, "
              f"stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)")
    code = (f"import subprocess, sys, time; "
            f"subprocess.Popen([sys.executable, '-c', {middle!r}]); "
            f"time.sleep(30)")
    result = run(py(code, timeout=1), tmp_path)
    assert not result.passed and "timed out" in result.failures[0]
    time.sleep(1.2)
    assert not marker.exists(), "reparented grandchild survived timeout"


# ------------------------------------------------- output flood / parser

def test_summary_parser_flood_is_bounded():
    # 16MB of summary-shaped lines used to stall the verifier for
    # ~15s per stream AFTER the command finished (counts are parsed
    # even without bounds). Suffix-window + bounded lines fix it.
    for flood in ("  5 passing\n" * 400_000,
                  "Ran 1 tests in 0.1s\n" * 200_000,
                  "Tests: " + "1 passed, " * 400_000,
                  "1 passed, " * 400_000):
        started = time.perf_counter()
        _parse_test_counts(flood, "")
        assert time.perf_counter() - started < 4, len(flood)


def test_summary_buried_under_trailing_output_still_found():
    text = "5 passed in 0.12s\n" + "log line\n" * 100_000
    counts = _parse_test_counts(text, "")
    assert counts["runner"] == "pytest" and counts["passed"] == 5


def test_contains_needle_in_tail_beyond_cap(tmp_path):
    code = (f"import sys; sys.stdout.write("
            f"'A' * ({_CAPTURE_CAP} + 100000) + 'NEEDLE_TAIL')")
    result = run(py(code, stdout_contains="NEEDLE_TAIL"), tmp_path)
    assert result.passed, result.failures
    assert result.evidence["stdout_truncated"] is True


def test_contains_needle_straddling_cap_then_buried_fails_honestly(
        tmp_path):
    # Needle straddles the head cap and is then buried under more
    # than a tail of output: it is in neither searched region, so
    # FAIL — and the failure must say what was searched.
    code = (f"import sys; sys.stdout.write("
            f"'A' * ({_CAPTURE_CAP} - 3) + 'NEEDLE_STRADDLE' + "
            f"'B' * 100000)")
    result = run(py(code, stdout_contains="NEEDLE_STRADDLE"), tmp_path)
    assert not result.passed
    assert "searched first 16MB" in result.failures[0]
    assert "tail" in result.failures[0]


# ---------------------------------------------- ANSI / CR / binary matching

@pytest.mark.parametrize("output,needle", [
    ("a\r\nb", "a\nb"),                       # CRLF vs LF needle
    ("\x1b[32m5\x1b[0m passed", "5 passed"),  # per-word colour
    ("cafe\u0301", "café"),                   # decomposed vs composed
])
def test_contains_normalizes_display_noise(tmp_path, output, needle):
    code = f"import sys; sys.stdout.write({output!r})"
    result = run(py(code, stdout_contains=needle), tmp_path)
    assert result.passed, result.failures


def test_contains_erase_sequence_does_not_fake_match(tmp_path):
    # Erase-line changes what is visible; joining across it would
    # fake "5 passed" from a line that only ever showed "passed".
    code = "import sys; sys.stdout.write('5 \\x1b[2Kpassed')"
    result = run(py(code, stdout_contains="5 passed"), tmp_path)
    assert not result.passed


def test_binary_output_contains_and_receipt(tmp_path):
    code = ("import sys; sys.stdout.buffer.write("
            "b'\\x00\\xff\\xfe binary \\x80 ok')")
    result = run(py(code, stdout_contains="binary"), tmp_path)
    assert result.passed, result.failures
    json.dumps(result.evidence)


# ------------------------------------------------- 126/127 and signals

@pytest.mark.skipif(not POSIX, reason="shell exit codes")
def test_shell_not_found_and_not_executable_named(tmp_path):
    missing = run({"type": "command",
                   "command": "no-such-program-xyz33"}, tmp_path)
    assert missing.evidence["exit_code"] == 127
    assert "command not found" in missing.failures[0]
    assert "never ran" in missing.failures[0]
    notexec = run({"type": "command", "command": "/etc/hostname"},
                  tmp_path)
    assert notexec.evidence["exit_code"] == 126
    assert "not executable" in notexec.failures[0]
    # List form: a program legitimately exiting 127 is not
    # mislabelled as not-found.
    listed = run(py("import sys; sys.exit(127)"), tmp_path)
    assert listed.failures == ["exit code 127, want 0"]


@pytest.mark.skipif(not POSIX, reason="POSIX script exec required")
def test_bad_shebang_hint(tmp_path):
    script = tmp_path / "tool"
    script.write_text("#!/no/such/interpreter\necho hi\n")
    script.chmod(0o755)
    result = run({"type": "command", "command": [str(script)]},
                 tmp_path)
    assert not result.passed
    assert "shebang" in result.failures[0]


@pytest.mark.skipif(not POSIX, reason="signal exit codes are POSIX")
@pytest.mark.parametrize("sig", [signal.SIGSEGV, signal.SIGKILL])
def test_signal_death_evidence(tmp_path, sig):
    result = run(py(
        f"import os, signal; os.kill(os.getpid(), {int(sig)})"),
        tmp_path)
    assert not result.passed
    assert result.evidence["exit_code"] == -int(sig)
    assert result.evidence["signal_name"] == sig.name
    assert "killed by signal" in result.failures[0]


# ------------------------------------------------------- cwd deleted

@pytest.mark.skipif(not POSIX, reason="deleting own cwd")
def test_cwd_deleted_mid_run_does_not_crash(tmp_path):
    sub = tmp_path / "gone"
    sub.mkdir()
    result = run(py(
        "import os, shutil; shutil.rmtree(os.getcwd()); "
        "print('gone')", cwd="gone", stdout_contains="gone"),
        tmp_path)
    assert result.passed, result.failures
    assert result.evidence["cwd"] == str(sub)


# ------------------------------------------- new test-count parsers

@pytest.mark.parametrize("output,runner,passed,failed,skipped", [
    ("Passed!  - Failed:     0, Passed:    12, Skipped:     1, "
     "Total:    13, Duration: 1 s - Foo.dll (net8.0)",
     "dotnet", 12, 0, 1),
    ("Failed!  - Failed:     2, Passed:    10, Skipped:     0, "
     "Total:    12, Duration: 1 s", "dotnet", 10, 2, 0),
    ("OK (12 tests, 34 assertions)", "phpunit", 12, 0, 0),
    ("OK (1 test, 2 assertions)", "phpunit", 1, 0, 0),
    ("FAILURES!\nTests: 12, Assertions: 30, Failures: 2, "
     "Skipped: 1.", "phpunit", 9, 2, 1),
    ("Tests: 12, Assertions: 30, Errors: 1, Incomplete: 2, "
     "Risky: 1.", "phpunit", 8, 1, 3),
    ("No tests executed!", "phpunit", 0, 0, 0),
    ("12 examples, 1 failure, 2 pending", "rspec", 9, 1, 2),
    ("12 examples, 0 failures", "rspec", 12, 0, 0),
    ("1 example, 0 failures", "rspec", 1, 0, 0),
    ("0 examples, 0 failures", "rspec", 0, 0, 0),
])
def test_new_runner_summaries(output, runner, passed, failed, skipped):
    counts = _parse_test_counts(output, "")
    assert counts == {"runner": runner, "passed": passed,
                      "failed": failed, "skipped": skipped,
                      "total": passed + failed + skipped}


@pytest.mark.parametrize("output", [
    # Parts that do not add up are not summaries (spoof guard).
    "Passed!  - Failed: 0, Passed: 999, Skipped: 0, Total: 1",
    "Tests: 2, Assertions: 3, Failures: 5.",
    "2 examples, 5 failures",
    # go test's standard summary carries no count: no guess.
    "ok  \texample/pkg\t0.123s",
    "FAIL\texample/pkg\t0.123s",
])
def test_non_summaries_not_credited(output):
    assert _parse_test_counts(output, "") is None


def test_new_runner_bounds_end_to_end(tmp_path):
    code = ("print('Passed!  - Failed:     0, Passed:     3, "
            "Skipped:     0, Total:     3, Duration: 1 s')")
    ok = run(py(code, min_tests_passed=3, max_tests_skipped=0),
             tmp_path)
    assert ok.passed, ok.failures
    assert ok.evidence["tests"]["runner"] == "dotnet"
    too_many = run(py(code, min_tests_passed=10), tmp_path)
    assert not too_many.passed
    assert "only 3 test(s) passed" in too_many.failures[0]


def test_fake_new_runner_summary_cannot_outrank_real(tmp_path):
    # Position wins across formats, new parsers included: a
    # dotnet-shaped line printed during a 1-test pytest run must
    # not credit 999 tests.
    code = ("print('Passed!  - Failed: 0, Passed: 999, "
            "Skipped: 0, Total: 999')\n"
            "print('1 passed in 0.10s')")
    result = run(py(code, min_tests_passed=10), tmp_path)
    assert not result.passed
    assert result.evidence["tests"]["runner"] == "pytest"
    assert result.evidence["tests"]["passed"] == 1
