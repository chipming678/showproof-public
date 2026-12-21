"""Loop cycle-229 adversarial tests: command check, round 9.

Defects proven and fixed: a SIGTERM handler in a backgrounded
child that spawned a setsid daemon with a scrubbed environment
and closed pipes, then exited, orphaned the daemon past a PASS
(the leader had exited before any descendant snapshot, so the
daemon was invisible to group, snapshot, token and pipes).
Linux commands now run under a subreaper supervisor anchor:
orphans reparent to it and are named by descendant scan while
termination waits. An env secret echoed split by a newline,
slash, comma or other punctuation -- or with its own
separators dropped -- survived the known-secret scrubber (the
fold only dropped ._- and the gate skipped plain ASCII), so
the receipt carried it reconstructable. List-form
command-not-found (the recommended form, venv tools outside
the activated shell) gave only the bare errno with none of
the fresh-shell guidance the shell form gives. Three
accountable runner summaries were unsupported: ctest (its
did-not-run list moves SKIP_RETURN_CODE skips out of the
passed percent and DISABLED tests into skipped; the -N
listing and all-disabled runs print no summary and stay
unaccountable), behave (undefined steps with no failed
scenario is a dry run, rejected), and forge (aggregate line
only, per-suite lines are partial).

Sound shapes pinned: listing modes (pytest --collect-only,
playwright --list, go -list) credit nothing, pytest rerun /
xfailed / xpassed and playwright flaky bucket honestly, a
needle only in the command line is not output, UTF-16/32
big-endian BOM output decodes, a needle in the drained middle
of a huge stream fails contains and makes not_contains
unverifiable, SIGUSR1 is named and the 128+signum spelling
is hinted, relative cwd evidence is absolute with $PWD to
match, safe mode refuses without executing and scrubs the
command it quotes.
"""
import base64
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import pytest

from showproof import checks
from showproof.checks import _parse_test_counts, _run_check, \
    _scrub_secret_values

PY = sys.executable
LINUX = sys.platform.startswith("linux") and os.path.isdir("/proc")
SECRET = "supersecretvalue123"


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
    return _run_check({"type": "command", **_declared_custom(check)}, str(base), **kw)


# ------------------------------------------------ daemon escapes

def _daemon_code(marker, delay=1.0):
    return ("import time;time.sleep(%r);"
            "open(%r,'w').write('x')" % (delay, str(marker)))


@pytest.mark.skipif(not LINUX, reason="subreaper supervisor is Linux")
def test_spawn_on_sigterm_scrubbed_daemon_does_not_escape(tmp_path):
    # Leader exits fast (before any descendant snapshot); the
    # backgrounded handler child is found by token, and its
    # SIGTERM handler spawns a scrubbed setsid daemon and
    # exits. The daemon must not outlive the PASS.
    marker = tmp_path / "escaped.txt"
    child = (
        "import os,signal,subprocess,sys,time\n"
        "def h(sig,frm):\n"
        "    env={k:v for k,v in os.environ.items()"
        " if k!='SHOWPROOF_CMD_TOKEN'}\n"
        "    subprocess.Popen([sys.executable,'-c',%r],env=env,"
        "stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,"
        "stderr=subprocess.DEVNULL,start_new_session=True)\n"
        "    sys.exit(0)\n"
        "signal.signal(signal.SIGTERM,h)\n"
        "time.sleep(30)\n" % _daemon_code(marker))
    leader = ("import subprocess,sys;"
              "subprocess.Popen([sys.executable,'-c',%r]);"
              "print('done')" % child)
    result = run({"command": [PY, "-c", leader]}, tmp_path)
    assert result.passed, result.failures
    assert result.evidence.get("lingering_processes_killed")
    time.sleep(1.6)
    assert not marker.exists()


@pytest.mark.skipif(not LINUX, reason="subreaper supervisor is Linux")
def test_scrubbed_closed_pipe_daemon_does_not_escape(tmp_path):
    # The documented residual shape: setsid + double-fork +
    # scrubbed env + both pipes closed, spawned before any
    # snapshot. Under the anchor it reparents to the
    # supervisor and is terminated after the leader exits.
    marker = tmp_path / "escaped.txt"
    leader = (
        "import os,subprocess,sys\n"
        "env={k:v for k,v in os.environ.items()"
        " if k!='SHOWPROOF_CMD_TOKEN'}\n"
        "subprocess.Popen([sys.executable,'-c',%r],env=env,"
        "stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,"
        "stderr=subprocess.DEVNULL,start_new_session=True)\n"
        "print('done')\n" % _daemon_code(marker))
    result = run({"command": [PY, "-c", leader]}, tmp_path)
    assert result.passed, result.failures
    time.sleep(1.6)
    assert not marker.exists()


@pytest.mark.skipif(not LINUX, reason="subreaper supervisor is Linux")
def test_timeout_spawn_on_sigterm_scrubbed_daemon(tmp_path):
    marker = tmp_path / "escaped.txt"
    code = (
        "import os,signal,subprocess,sys,time\n"
        "def h(sig,frm):\n"
        "    env={k:v for k,v in os.environ.items()"
        " if k!='SHOWPROOF_CMD_TOKEN'}\n"
        "    subprocess.Popen([sys.executable,'-c',%r],env=env,"
        "stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,"
        "stderr=subprocess.DEVNULL,start_new_session=True)\n"
        "    sys.exit(0)\n"
        "signal.signal(signal.SIGTERM,h)\n"
        "time.sleep(30)\n" % _daemon_code(marker))
    result = run({"command": [PY, "-c", code], "timeout": 0.5},
                 tmp_path)
    assert not result.passed
    assert "timed out" in result.failures[0]
    time.sleep(1.6)
    assert not marker.exists()


# ------------------------------------------------ secret scrubbing

@pytest.mark.parametrize("echo", [
    "supersec\nretvalue123",
    "supersec\r\nretvalue123",
    "supersec/retvalue123",
    "supersec,retvalue123",
    "supersec;retvalue123",
    "supersec:retvalue123",
    "supersec|retvalue123",
    "supersec\\retvalue123",
    "supe\nrsec\nretv\nalue\n123",
])
def test_secret_split_by_any_separator_scrubs(echo):
    assert SECRET not in _scrub_secret_values(echo, [SECRET])
    assert "supersec" not in _scrub_secret_values(echo, [SECRET])


@pytest.mark.parametrize("secret,echo", [
    ("abc-def-123456", "abcdef123456"),
    ("abc def 123456", "abcdef123456"),
    ("abc.def.123456", "abcdef123456"),
    ("p@ssw0rd-value-99", "pssw0rdvalue99"),
])
def test_secret_echoed_with_separators_dropped_scrubs(secret, echo):
    assert echo not in _scrub_secret_values(echo, [secret])


def test_secret_newline_split_scrubs_from_evidence(tmp_path):
    code = "print('supersec');print('retvalue123')"
    result = run({"command": [PY, "-c", code],
                  "env": {"API_KEY": SECRET}}, tmp_path)
    assert result.passed
    assert "supersec" not in result.evidence["stdout"]
    assert "retvalue123" not in result.evidence["stdout"]


# ------------------------------------------------ new runner counts

@pytest.mark.parametrize("text,runner,passed,failed,skipped", [
    # ctest: skip counts as passed in the percent; the
    # did-not-run list moves it (and DISABLED, outside the
    # total) to skipped.
    ("67% tests passed, 1 tests failed out of 3\n\n"
     "Total Test time (real) =   0.13 sec\n\n"
     "The following tests did not run:\n"
     "\t  3 - skipme (Skipped)\n\t  4 - off (Disabled)\n\n"
     "The following tests FAILED:\n\t  2 - bad (Failed)\n",
     "ctest", 1, 1, 2),
    ("100% tests passed, 0 tests failed out of 2\n\n"
     "Total Test time (real) =   0.09 sec\n\n"
     "The following tests did not run:\n"
     "\t  3 - skipme (Skipped)\n\t  4 - off (Disabled)\n",
     "ctest", 1, 0, 2),
    ("100% tests passed, 0 tests failed out of 5\n\n"
     "Total Test time (real) =   0.42 sec\n",
     "ctest", 5, 0, 0),
    ("0% tests passed, 1 tests failed out of 1\n"
     "The following tests FAILED:\n\t  1 - bad (Failed)\n",
     "ctest", 0, 1, 0),
    # behave: scenarios are the counted unit.
    ("1 feature passed, 1 failed, 0 skipped\n"
     "3 scenarios passed, 1 failed, 1 skipped\n"
     "9 steps passed, 1 failed, 2 skipped, 0 undefined\n",
     "behave", 3, 1, 1),
    ("2 features passed, 0 failed, 0 skipped\n"
     "5 scenarios passed, 0 failed, 0 skipped\n"
     "15 steps passed, 0 failed, 0 skipped, 0 undefined\n",
     "behave", 5, 0, 0),
    # forge: aggregate line accounts for itself.
    ("Suite result: ok. 3 passed; 0 failed; 1 skipped; "
     "finished in 5.38ms (3.86ms CPU time)\n"
     "Ran 1 test suite in 148.37ms (5.38ms CPU time): "
     "3 tests passed, 0 failed, 1 skipped (4 total tests)\n",
     "forge", 3, 0, 1),
    ("Ran 2 test suites in 1.2s (0.3s CPU time): "
     "3 tests passed, 1 failed, 1 skipped (5 total tests)\n",
     "forge", 3, 1, 1),
])
def test_new_runner_summaries(text, runner, passed, failed, skipped):
    got = counts(text)
    assert got == {"runner": runner, "passed": passed,
                   "failed": failed, "skipped": skipped,
                   "total": passed + failed + skipped}


@pytest.mark.parametrize("text", [
    # ctest listing mode and lying/inconsistent shapes.
    "  Test #1: ok\n  Test #2: bad\n\nTotal Tests: 2\n",
    "100% tests passed, 1 tests failed out of 5\n",
    "80% tests passed, 1 tests failed out of 5\n\n"
    "The following tests FAILED:\n"
    "\t  2 - bad (Failed)\n\t  3 - also (Failed)\n",
    "80% tests passed, 1 tests failed out of 5\n\n"
    "The following tests did not run:\n"
    "\t  3 - a (Skipped)\n\t  3 - b (Skipped)\n",
    "100% tests passed, 0 tests failed out of 1\n\n"
    "The following tests did not run:\n"
    "\t  1 - a (Skipped)\n\t  2 - b (Skipped)\n",
    # behave dry run: undefined steps, nothing failed.
    "0 features passed, 0 failed, 2 skipped\n"
    "0 scenarios passed, 0 failed, 5 skipped\n"
    "0 steps passed, 0 failed, 0 skipped, 15 undefined\n",
    # forge per-suite line alone is partial; lying total.
    "Suite result: ok. 3 passed; 0 failed; 0 skipped; "
    "finished in 5ms\n",
    "Ran 1 test suite in 1s (1s CPU time): "
    "3 tests passed, 0 failed, 0 skipped (99 total tests)\n",
    # listing modes credit nothing.
    "5 tests collected in 0.01s\n",
    "Listing tests:\n  a.spec.ts:1:1 > x\n"
    "Total: 5 tests in 1 file\n",
    "TestA\nTestB\nok  \tpkg\t0.1s\n",
])
def test_listing_and_lying_summaries_rejected(text):
    assert counts(text) is None


@pytest.mark.parametrize("text,passed,failed,skipped", [
    # retry / xfail / todo buckets stay honest.
    ("5 passed, 2 rerun in 0.1s\n", 5, 0, 0),
    ("3 passed, 1 xfailed, 1 xpassed in 0.1s\n", 4, 0, 1),
    ("  2 flaky\n  3 passed (1s)\n", 5, 0, 0),
    ("Tests: 3 passed, 2 todo, 5 total\n", 3, 0, 2),
    ("1..5\nok 1\nnot ok 2 # TODO known\nok 3\nok 4\nok 5\n",
     4, 0, 1),
])
def test_retry_xfail_todo_buckets(text, passed, failed, skipped):
    got = counts(text)
    assert (got["passed"], got["failed"], got["skipped"]) == \
        (passed, failed, skipped)


# ------------------------------------------------ guidance / honesty

def test_list_form_not_found_gets_fresh_shell_guidance(tmp_path):
    result = run({"command": ["definitely-not-a-tool-xyz",
                              "--version"]}, tmp_path)
    assert not result.passed
    assert "could not run" in result.failures[0]
    assert "fresh shell" in result.failures[0]
    assert "venv" in result.failures[0]
    assert "definitely-not-a-tool-xyz" in result.failures[0]


@pytest.mark.skipif(os.name != "posix", reason="POSIX exec permission required")
def test_list_form_not_executable_guidance(tmp_path):
    script = tmp_path / "tool.sh"
    script.write_text("#!/bin/sh\necho hi\n")
    script.chmod(0o644)
    result = run({"command": [str(script)]}, tmp_path)
    assert not result.passed
    assert "not executable" in result.failures[0]


def test_needle_only_in_command_line_is_not_output(tmp_path):
    result = run({"command": [PY, "-c", "print('hello')",
                              "NEEDLE"],
                  "stdout_contains": "NEEDLE"}, tmp_path)
    assert not result.passed
    assert "does not contain" in result.failures[0]


@pytest.mark.parametrize("payload", [
    b"\xfe\xff" + "5 passed in 0.1s\nNEEDLE\n".encode("utf-16-be"),
    b"\x00\x00\xfe\xff"
    + "5 passed in 0.1s\nNEEDLE\n".encode("utf-32-be"),
    "5 passed in 0.1s\nNEEDLE\n".encode("utf-16"),
    "5 passed in 0.1s\nNEEDLE\n".encode("utf-32"),
])
def test_utf16_32_bom_output_decodes(tmp_path, payload):
    code = "import sys;sys.stdout.buffer.write(%r)" % (payload,)
    result = run({"command": [PY, "-c", code],
                  "stdout_contains": "NEEDLE",
                  "min_tests_passed": 5}, tmp_path)
    assert result.passed, result.failures
    assert result.evidence["tests"]["passed"] == 5


def test_huge_output_middle_needle_bounds(tmp_path, monkeypatch):
    monkeypatch.setattr(checks, "_CAPTURE_CAP", 65536)
    code = ("import sys;sys.stdout.write('A'*100000);"
            "sys.stdout.write('NEEDLE');"
            "sys.stdout.write('B'*100000)")
    result = run({"command": [PY, "-c", code],
                  "stdout_contains": "NEEDLE"}, tmp_path)
    assert not result.passed
    assert "does not contain" in result.failures[0]
    result = run({"command": [PY, "-c", code],
                  "stdout_not_contains": "NEEDLE"}, tmp_path)
    assert not result.passed
    assert "cannot be verified" in result.failures[0]
    assert result.evidence["stdout_truncated"] is True


@pytest.mark.skipif(os.name != "posix", reason="POSIX signals required")
def test_signal_named_and_128_spelling_hinted(tmp_path):
    code = "import os,signal;os.kill(os.getpid(),signal.SIGUSR1)"
    result = run({"command": [PY, "-c", code]}, tmp_path)
    assert not result.passed
    assert result.evidence["signal_name"] == "SIGUSR1"
    assert "SIGUSR1" in result.failures[0]
    code = "import os,signal;os.kill(os.getpid(),signal.SIGKILL)"
    result = run({"command": [PY, "-c", code],
                  "expect_exit": 137}, tmp_path)
    assert not result.passed
    assert "128+9" in result.failures[0]
    assert "expect_exit -9" in result.failures[0]


def test_relative_cwd_absolute_evidence_and_pwd(tmp_path):
    sub = tmp_path / "sub"
    sub.mkdir()
    code = "import os;print(os.environ['PWD']);print(os.getcwd())"
    result = run({"command": [PY, "-c", code], "cwd": "sub"},
                 tmp_path)
    assert result.passed, result.failures
    assert result.evidence["cwd"] == str(sub)
    assert result.evidence["stdout"].splitlines() == \
        [str(sub), str(sub)]


def test_safe_mode_refuses_and_scrubs(tmp_path):
    marker = tmp_path / "ran.txt"
    command = "%s -c \"open(%r,'w')\" %s" % (PY, str(marker), SECRET)
    result = run({"command": command,
                  "env": {"API_KEY": SECRET}},
                 tmp_path, no_commands=True)
    assert not result.passed
    assert result.evidence["blocked_by"] == "--no-commands"
    assert SECRET not in str(result.evidence)
    assert not marker.exists()
