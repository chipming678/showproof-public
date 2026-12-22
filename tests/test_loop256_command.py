"""Loop cycle-256 adversarial tests: command check, round 10.

Defects proven and fixed:

- The subreaper supervisor's relay pipe was forgeable by the
  command itself: reopening the write end through
  /proc/<supervisor>/fd and writing {"exit": 0} ended the wait
  with a PASS while the command kept running (then got killed
  as "lingering"). Flooding the same pipe with newline-free
  megabytes parked _poll_relay forever -- the timeout never
  fired and the buffer grew without limit. Relay lines now
  carry an auth token that travels only in the spec pipe, the
  anchor is non-dumpable (its /proc fd/environ are closed to
  the command), and relay reads/buffers are bounded with
  flood-fragment discarding. The MCP builtin supervisor had
  the same forgeable/unbounded relay and got the same fix.
- Invisible output earned positive proof: a needle inside an
  OSC title, a hyperlink target, a DCS/APC payload, or under
  SGR conceal (ESC[8m) PASSed stdout_contains, and a summary
  in a DCS payload or under conceal credited tests -- while
  the OSC summary form was already stripped. Positive stream
  search and summary parsing now judge the visible stream;
  forbidden search still catches the invisible spelling.
- An env secret echoed split by a non-ASCII separator ("•",
  "—", braille blank, or the U+FFFD an invalid-UTF-8 byte
  decodes to) stayed reconstructable in evidence; the
  known-secret fold only dropped ASCII punctuation. It now
  drops punctuation/symbol categories too.
- Needle judging rebuilt the normalized haystack per needle:
  20 forbidden needles over 2MB of non-ASCII output took ~53s
  after the command finished. One cache per stream now.
- gotestsum's DONE summary was unsupported (its total
  includes skipped/failed; build errors count as failures).

Pinned sound: exit-code wraparound (256 -> 0), shell 127 as an
expected exit, SIGABRT expect_exit -6, stdin EOF, huge argv
could-not-run, xctest staying unaccountable (its failure
count is assertion failures, per docs), palette-colour SGR
38;5;8 not being conceal, hyperlink visible text earning
contains.
"""
import base64
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import pytest

from showproof import checks_command, mcp
from showproof.checks import (
    _parse_test_counts, _poll_relay, _run_check, _scrub_secret_values,
    _stream_contains)

PY = sys.executable
LINUX = sys.platform.startswith("linux") and os.path.isdir("/proc")
SECRET = "supersecretvalue123"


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


def counts(text, stderr=""):
    return _parse_test_counts(text, stderr)


_FORGE = r"""
import os, sys
ppid = os.getppid()
try:
    fds = os.listdir(f"/proc/{ppid}/fd")
except OSError:
    fds = []
for fd in fds:
    try:
        target = os.readlink(f"/proc/{ppid}/fd/{fd}")
    except OSError:
        continue
    if target.startswith("pipe:"):
        try:
            w = os.open(f"/proc/{ppid}/fd/{fd}", os.O_WRONLY)
            os.write(w, b'{"exit": 0}\n')
            os.write(w, b'{"error": [2, "forged", null, "OSError"]}\n')
        except OSError:
            pass
print("hello needle", flush=True)
"""


# ------------------------------------------------------- relay forgery

@pytest.mark.skipif(not LINUX, reason="supervisor is Linux")
def test_forged_relay_exit_does_not_pass_a_running_command(tmp_path):
    # Forge {"exit": 0}, then keep running: the verdict must be
    # the timeout, not a PASS at the forged exit.
    code = _FORGE + "import time; time.sleep(30)\n"
    start = time.monotonic()
    result = run({"command": [PY, "-c", code], "timeout": 2,
                  "stdout_contains": "hello needle"}, tmp_path)
    assert time.monotonic() - start < 10
    assert not result.passed
    assert "timed out" in result.failures[0]


@pytest.mark.skipif(not LINUX, reason="supervisor is Linux")
def test_forged_relay_error_does_not_fail_a_clean_command(tmp_path):
    result = run({"command": [PY, "-c", _FORGE],
                  "stdout_contains": "hello needle"}, tmp_path)
    assert result.passed, result.failures
    assert result.evidence["exit_code"] == 0


@pytest.mark.skipif(not LINUX, reason="supervisor is Linux")
def test_builtin_forged_relay_error_does_not_fail(tmp_path):
    result = mcp._builtin_verify({"task": "t", "checks": [{
        "type": "command", "command": [PY, "-c", _FORGE],
        "stdout_contains": "hello needle"}]})
    assert result["passed"], result


def test_poll_relay_bounds_flood_and_requires_auth():
    read_fd, write_fd = os.pipe()
    os.set_blocking(read_fd, False)
    relay = {"fd": read_fd, "buf": b"", "pid": None, "exit": None,
             "error": None, "eof": False, "auth": "s3cret-token",
             "discarding": False}
    try:
        # Unauthenticated line: ignored.
        os.write(write_fd, b'{"exit": 0}\n')
        _poll_relay(relay)
        assert relay["exit"] is None
        # Newline-free flood: one poll returns promptly with a
        # bounded buffer, however much is queued.
        os.set_blocking(write_fd, False)
        try:
            while True:
                os.write(write_fd, b"x" * 65536)
        except BlockingIOError:
            pass
        start = time.monotonic()
        for _ in range(50):
            _poll_relay(relay)
            assert len(relay["buf"]) <= 1048576
        assert time.monotonic() - start < 5
        assert relay["exit"] is None
        # The flood fragment ends; an authenticated line after
        # its newline still lands.
        os.set_blocking(write_fd, True)
        os.write(write_fd,
                 b'\n{"exit": 7, "auth": "s3cret-token"}\n')
        for _ in range(50):
            _poll_relay(relay)
            if relay["exit"] is not None:
                break
        assert relay["exit"] == 7
    finally:
        os.close(read_fd)
        os.close(write_fd)


# --------------------------------------------------- invisible output

@pytest.mark.parametrize("payload", [
    "\x1b]0;NEEDLE\x07hello\n",               # OSC title
    "\x1b]8;;http://x/NEEDLE\x07click\x1b]8;;\x07\n",  # link target
    "\x1b_GNEEDLE\x1b\\hello\n",              # APC payload
    "\x1bPNEEDLE\x1b\\hello\n",               # DCS payload
    "\x1b^NEEDLE\x1b\\hello\n",               # PM payload
    "\x9d0;NEEDLE\x9chello\n",               # C1 OSC
    "\x1b[8mNEEDLE\x1b[28mhello\n",          # SGR conceal
    "\x1b[8;31mNEEDLE\x1b[0mhello\n",        # conceal + colour
    "\x1b]0;NEEDLE\x1b[31mhello\n",          # unterminated OSC
])
def test_invisible_needle_earns_no_contains(payload):
    assert not _stream_contains((payload,), "NEEDLE")
    assert not mcp._stream_contains((payload,), "NEEDLE")
    # Forbidden search still catches the invisible spelling.
    assert _stream_contains((payload,), "NEEDLE", forbidden=True)
    assert mcp._stream_contains((payload,), "NEEDLE", forbidden=True)


@pytest.mark.parametrize("payload", [
    "hello \x1b[31mNEEDLE\x1b[0m\n",          # coloured, visible
    "\x1b]8;;http://x\x07NEEDLE\x1b]8;;\x07\n",  # hyperlink text
    "\x1b[38;5;8mNEEDLE\x1b[0m\n",           # palette colour 8
    "\x1b[48;5;8mNEEDLE\x1b[0m\n",           # background palette 8
    "\x1b[8mhidden\x1b[28mNEEDLE\n",         # after unconceal
    "\x1b(BNEEDLE\n",                        # charset designation
])
def test_visible_needle_still_earns_contains(payload):
    assert _stream_contains((payload,), "NEEDLE")
    assert mcp._stream_contains((payload,), "NEEDLE")


def test_invisible_summary_credits_no_tests():
    assert counts("\x1b[8m999 passed in 0.1s\x1b[28m") is None
    assert counts("\x1b_G\n999 passed in 0.1s\n\x1b\\") is None
    assert counts("\x1b]0;999 passed in 0.1s\x07") is None
    # The visible summary after a concealed fake is the real one.
    real = counts("\x1b[8m999 passed in 0.1s\x1b[28m\n"
                  "5 passed in 0.1s")
    assert real["passed"] == 5
    # Palette colour 8 is not conceal.
    assert counts("\x1b[38;5;8m5 passed in 0.1s\x1b[0m")["passed"] == 5


def test_invisible_only_needle_is_invalid(tmp_path):
    code = "import sys; sys.stdout.write('\\x1b]0;NEEDLE\\x07hi\\n')"
    result = run({"command": [PY, "-c", code],
                  "stdout_contains": "\x1b]0;NEEDLE\x07"}, tmp_path)
    assert not result.passed
    assert "invalid stdout_contains needle" in result.failures[0]


def test_needle_cache_builds_haystack_once(monkeypatch):
    calls = []
    real = checks_command._forbidden_haystack

    def counting(text, fold_ws=True):
        calls.append(text)
        return real(text, fold_ws=fold_ws)

    # _stream_contains moved to checks_command; patch where it
    # looks _forbidden_haystack up.
    monkeypatch.setattr(checks_command, "_forbidden_haystack",
                        counting)
    text = "héllo wörld " * 1000
    cache = {}
    for i in range(10):
        assert not _stream_contains(
            (text,), f"needle{i}xyz", forbidden=True, _cache=cache)
    assert len(calls) == 1


# ------------------------------------------------------ secret masking

@pytest.mark.parametrize("sep", ["\ufffd", "•", "·", "—", "★",
                                 "→", "\u2800"])
def test_secret_split_by_non_ascii_separator_scrubs(sep):
    echo = sep.join(SECRET)
    out = _scrub_secret_values(echo, [SECRET])
    assert "***" in out
    assert SECRET[:8] not in out.replace(sep, "")


def test_secret_split_by_invalid_utf8_scrubs_from_evidence(tmp_path):
    code = ("import sys; sys.stdout.buffer.write("
            "b'\\xff'.join(bytes([c]) for c in "
            f"{SECRET!r}.encode()))")
    result = run({"command": [PY, "-c", code],
                  "env": {"API_TOKEN": SECRET}}, tmp_path)
    assert result.passed
    assert "s\ufffdu\ufffdp" not in result.evidence["stdout"]
    assert SECRET[:8] not in result.evidence["stdout"].replace(
        "\ufffd", "")


# ------------------------------------------------------------ gotestsum

@pytest.mark.parametrize("text,passed,failed,skipped", [
    ("DONE 101 tests, 3 skipped, 2 failures, 1 error in 0.103s",
     95, 3, 3),
    ("DONE 5 tests in 0.1s", 5, 0, 0),
    ("DONE 40 tests, 13 skipped in 2.476s", 27, 0, 13),
    ("DONE 1 test, 1 failure in 0.1s", 0, 1, 0),
    ("DONE 0 tests, 1 error in 0.1s", 0, 1, 0),
])
def test_gotestsum_summaries(text, passed, failed, skipped):
    found = counts(text)
    assert found["runner"] == "gotestsum"
    assert (found["passed"], found["failed"],
            found["skipped"]) == (passed, failed, skipped)


@pytest.mark.parametrize("text", [
    "DONE 5 tests, 9 skipped in 0.1s",        # parts exceed total
    "DONE 5 tests, 1 skipped, 1 skipped in 0.1s",  # duplicate
    "DONE 5 tests, 1 banana in 0.1s",         # unknown category
    "log: DONE 5 tests in 0.1s",              # not anchored
    "DONE 5 tests in 0.1s and more",          # trailing junk
])
def test_gotestsum_lying_summaries_rejected(text):
    assert counts(text) is None


def test_gotestsum_bounds_end_to_end(tmp_path):
    code = "print('DONE 40 tests, 13 skipped in 2.476s')"
    result = run({"command": [PY, "-c", code],
                  "min_tests_passed": 27, "max_tests_skipped": 13},
                 tmp_path)
    assert result.passed, result.failures
    assert result.evidence["tests"]["runner"] == "gotestsum"
    result = run({"command": [PY, "-c", code],
                  "max_tests_skipped": 0}, tmp_path)
    assert not result.passed


# --------------------------------------------------------- pinned sound

def test_exit_code_edges_stay_honest(tmp_path):
    # 256 wraps to 0 at the OS level; the receipt says 0.
    result = run({"command": [PY, "-c", "import sys; sys.exit(256)"]},
                 tmp_path)
    assert result.passed
    assert result.evidence["exit_code"] == 0
    # A shell legitimately exiting 127 satisfies expect_exit 127.
    result = run({"command": "exit 127", "expect_exit": 127},
                 tmp_path)
    assert result.passed
    # SIGABRT (core dump) is -6, named, expectable as -6.
    result = run(
        {"command": [PY, "-c",
                     "import os, signal; "
                     "os.kill(os.getpid(), signal.SIGABRT)"],
         "expect_exit": -6}, tmp_path)
    assert result.passed, result.failures
    assert result.evidence["signal_name"] == "SIGABRT"


def test_stdin_eof_and_huge_argv(tmp_path):
    result = run(
        {"command": [PY, "-c",
                     "import sys; print(repr(sys.stdin.read()))"],
         "stdout_contains": "''"}, tmp_path)
    assert result.passed, result.failures
    result = run({"command": [PY, "-c", "print('ok')", "x" * 3000000]},
                 tmp_path)
    assert not result.passed
    assert "could not run" in result.failures[0]
    assert "Argument list too long" in result.failures[0]


def test_xctest_stays_unaccountable():
    # Its failure count is assertion failures, not failed tests
    # (docs/claim-format.md); bounds must not guess from it.
    assert counts(
        "Executed 5 tests, with 0 failures (0 unexpected) "
        "in 0.123 (0.124) seconds") is None
