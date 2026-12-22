"""Loop cycle-168 adversarial tests: command check, round 7.

Defects proven and fixed: a SIGTERM handler spawning a setsid
daemon (token in env, pipes closed) and exiting left the daemon
alive past the verdict to write afterwards — termination now
rediscovers tree members while it waits and sweeps token
carriers once more before judging. Env-secret scrubbing only
covered the executed path: early returns (bad timeout, missing
cwd), safe-mode evidence, env_keys, and a cwd named after the
secret all quoted the credential verbatim. UTF-16/32-BOM output
(PowerShell/Windows runners) decoded as NUL-riddled UTF-8
mojibake, so no needle or test summary could ever match. A
several-hundred-digit int timeout crashed math.isfinite in the
runner. A claim-set SHOWPROOF_CMD_TOKEN was silently overridden
with no receipt note.

Sound shapes pinned: SIGSEGV named honestly (-11, 139 hint),
SIGTERM-ignoring child escalated to SIGKILL, timeout cannot be
laundered by expect_exit -15, stdin is /dev/null, PATH null/""
becomes the platform default (never cwd) while PWD null really
unsets, shell 127 vs list-form could-not-run, cwd symlink
($PWD logical, getcwd physical), CR-overwritten text counts for
both contains directions, erase-split needle does not join
positively but SGR-split does, needles do not join across
streams, latin-1 bytes are not guessed at, expect_exit lists /
stdin / duration / retry fields are claim errors, parallel
checks get distinct escape tokens.
"""
import base64
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import pytest

from showproof.checks import _check_command, _decode_stream, _run_check
from showproof.claim import ClaimError, parse_claim

LINUX = os.path.isdir("/proc")
PY = sys.executable
SECRET = "sk-" + "live-abcdef0123456789"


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


def daemon_spawn_script(marker, delay=1.5):
    return (
        "import signal,subprocess,sys,time\n"
        "def h(s,f):\n"
        " subprocess.Popen([sys.executable,'-c',"
        f"\"import time;time.sleep({delay});"
        f"open({marker!r},'w').write('x')\"],"
        "start_new_session=True,stdin=subprocess.DEVNULL,"
        "stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)\n"
        " sys.exit(0)\n"
        "signal.signal(signal.SIGTERM,h)\n"
        "time.sleep(30)\n")


@pytest.mark.skipif(not LINUX, reason="token discovery is /proc-based")
def test_daemon_spawned_on_sigterm_does_not_outlive_timeout(tmp_path):
    marker = str(tmp_path / "daemon-wrote.txt")
    result = run({"command": [PY, "-c", daemon_spawn_script(marker)],
                  "timeout": 0.5}, tmp_path)
    assert not result.passed
    assert "timed out" in result.failures[0]
    time.sleep(2)
    assert not os.path.exists(marker)


@pytest.mark.skipif(not LINUX, reason="token discovery is /proc-based")
def test_daemon_spawned_on_lingering_sigterm_is_killed(tmp_path):
    # Leader exits 0; the background job it leaves traps the
    # lingering-cleanup SIGTERM, spawns a setsid daemon, exits.
    marker = str(tmp_path / "daemon-wrote.txt")
    bg = daemon_spawn_script(marker)
    leader = (
        "import subprocess,sys\n"
        f"subprocess.Popen([sys.executable,'-c',{bg!r}],"
        "stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,"
        "stderr=subprocess.DEVNULL)\n"
        "print('leader done')\n")
    result = run({"command": [PY, "-c", leader],
                  "stdout_contains": "leader done"}, tmp_path)
    assert result.passed, result.failures
    assert result.evidence.get("lingering_processes_killed")
    time.sleep(2)
    assert not os.path.exists(marker)


def test_env_secret_scrubbed_on_early_returns(tmp_path):
    for check in (
            {"command": ["run", SECRET], "timeout": -1,
             "env": {"API_KEY": SECRET}},
            {"command": ["run", SECRET], "cwd": "nope",
             "env": {"API_KEY": SECRET}},
            {"command": "run " + SECRET, "expect_exit": "x",
             "env": {"API_KEY": SECRET}}):
        evidence, failures = _check_command(check, str(tmp_path), None)
        assert SECRET not in str(evidence)
        assert SECRET not in str(failures)


def test_env_secret_scrubbed_in_safe_mode_evidence(tmp_path):
    result = run({"command": ["run", SECRET],
                  "env": {"API_KEY": SECRET}}, tmp_path,
                 no_commands=True)
    assert not result.passed
    assert "blocked by --no-commands" in result.failures[0]
    assert SECRET not in str(result.evidence)


def test_env_secret_scrubbed_from_env_keys_and_cwd(tmp_path):
    evidence, failures = _check_command(
        {"command": [PY, "-c", "print('ok')"],
         "env": {"API_KEY": SECRET, SECRET: "x"}},
        str(tmp_path), None)
    assert not failures
    assert SECRET not in str(evidence["env_keys"])
    evidence, failures = _check_command(
        {"command": [PY, "-c", "print('ok')"], "cwd": SECRET,
         "env": {"API_KEY": SECRET}}, str(tmp_path), None)
    assert failures and SECRET not in str(evidence)
    assert SECRET not in str(failures)


def test_utf16_bom_output_matches_needle_and_counts(tmp_path):
    script = ("import sys;sys.stdout.buffer.write("
              "'hello café\\n5 passed in 0.1s\\n'.encode('utf-16'))")
    result = run({"command": [PY, "-c", script],
                  "stdout_contains": "hello café",
                  "min_tests_passed": 5}, tmp_path)
    assert result.passed, result.failures
    assert result.evidence["tests"]["passed"] == 5
    assert not result.evidence["stdout"].startswith("\ufeff")


def test_decode_stream_bom_variants_and_tail_alignment():
    for encoding in ("utf-16", "utf-16-be", "utf-32", "utf-32-be"):
        raw = "héllo\n".encode(encoding)
        if encoding.endswith("-be"):
            raw = {"utf-16-be": b"\xfe\xff",
                   "utf-32-be": b"\x00\x00\xfe\xff"}[encoding] + raw
        text, tail = _decode_stream(raw, raw, len(raw))
        assert text == tail == "héllo\n", encoding
    # Tail cut at an odd offset into UTF-16LE: alignment drops
    # the orphan byte instead of mojibake-ing the whole tail.
    raw = ("x" * 100 + "needle").encode("utf-16")
    tail = raw[-15:]  # odd start offset
    _text, tail_text = _decode_stream(raw, tail, len(raw))
    assert tail_text.endswith("needle")
    # No BOM: latin-1 is not guessed at.
    text, _tail = _decode_stream("café".encode("latin-1"),
                                 b"", 4)
    assert text == "caf\ufffd"


def test_latin1_output_needle_is_not_guessed(tmp_path):
    script = ("import sys;sys.stdout.buffer.write("
              "'café\\n'.encode('latin-1'))")
    result = run({"command": [PY, "-c", script],
                  "stdout_contains": "café"}, tmp_path)
    assert not result.passed
    assert "\ufffd" in result.evidence["stdout"]


def test_huge_int_timeout_fails_cleanly(tmp_path):
    evidence, failures = _check_command(
        {"command": "true", "timeout": 10 ** 400},
        str(tmp_path), None)
    assert failures and "invalid timeout" in failures[0]


def test_path_null_and_empty_become_default_not_cwd(tmp_path):
    for value in (None, ""):
        result = run(
            {"command": [PY, "-c",
                         "import os;print(os.environ.get('PATH'))"],
             "env": {"PATH": value}}, tmp_path)
        assert result.passed, result.failures
        shown = result.evidence["stdout"].strip()
        assert shown and "" not in shown.split(os.pathsep)
        assert result.evidence.get("path_sanitized")


def test_pwd_null_really_unsets(tmp_path):
    result = run(
        {"command": [PY, "-c",
                     "import os;print(repr(os.environ.get('PWD')))"],
         "env": {"PWD": None},
         "stdout_contains": "None"}, tmp_path)
    assert result.passed, result.failures


def test_claim_set_cmd_token_overridden_and_noted(tmp_path):
    result = run(
        {"command": [PY, "-c",
                     "import os;"
                     "print(os.environ['SHOWPROOF_CMD_TOKEN'])"],
         "env": {"SHOWPROOF_CMD_TOKEN": "claim-value-123"}},
        tmp_path)
    assert result.passed, result.failures
    assert "claim-value-123" not in result.evidence["stdout"]
    assert result.evidence.get("cmd_token_overridden")


@pytest.mark.skipif(os.name != "posix", reason="signal exit codes")
def test_sigsegv_named_honestly(tmp_path):
    script = "import os,signal;os.kill(os.getpid(),signal.SIGSEGV)"
    result = run({"command": [PY, "-c", script],
                  "expect_exit": -11}, tmp_path)
    assert result.passed, result.failures
    assert result.evidence["signal_name"] == "SIGSEGV"
    result = run({"command": [PY, "-c", script],
                  "expect_exit": 139}, tmp_path)
    assert not result.passed
    assert "expect_exit -11" in result.failures[0]


@pytest.mark.skipif(os.name != "posix", reason="signal exit codes")
def test_sigterm_ignoring_child_escalates_to_sigkill(tmp_path):
    script = ("import signal,time;"
              "signal.signal(signal.SIGTERM,signal.SIG_IGN);"
              "print('ready',flush=True);time.sleep(30)")
    started = time.monotonic()
    result = run({"command": [PY, "-c", script], "timeout": 0.5},
                 tmp_path)
    assert time.monotonic() - started < 6
    assert not result.passed
    assert result.evidence["signal_name"] == "SIGKILL"
    assert "ready" in result.evidence["stdout"]


def test_timeout_not_laundered_by_expect_exit(tmp_path):
    result = run({"command": [PY, "-c", "import time;time.sleep(30)"],
                  "timeout": 0.3, "expect_exit": -15}, tmp_path)
    assert not result.passed
    assert "timed out" in result.failures[0]


@pytest.mark.skipif(not LINUX, reason="Linux /proc fd link required")
def test_stdin_is_dev_null(tmp_path):
    result = run(
        {"command": [PY, "-c",
                     "import os,sys;"
                     "print(os.readlink('/proc/self/fd/0'),"
                     "sys.stdin.read()=='')"],
         "stdout_contains": "/dev/null True"}, tmp_path)
    assert result.passed, result.failures


def test_shell_not_found_vs_list_could_not_run(tmp_path):
    result = run({"command": "definitely-not-a-cmd-xyz --help"},
                 tmp_path)
    assert not result.passed
    assert "command not found" in result.failures[0]
    # List form never ran at all: expect_exit 127 cannot pass it.
    result = run({"command": ["definitely-not-a-cmd-xyz"],
                  "expect_exit": 127}, tmp_path)
    assert not result.passed
    assert "could not run" in result.failures[0]


def test_cwd_symlink_pwd_logical_getcwd_physical(tmp_path):
    (tmp_path / "real").mkdir()
    os.symlink(tmp_path / "real", tmp_path / "link")
    result = run(
        {"command": [PY, "-c",
                     "import os;print(os.environ['PWD']);"
                     "print(os.getcwd())"],
         "cwd": "link"}, tmp_path)
    assert result.passed, result.failures
    pwd, getcwd = result.evidence["stdout"].splitlines()
    assert pwd.endswith("/link") and getcwd.endswith("/real")
    (tmp_path / "afile").write_text("x")
    result = run({"command": "true", "cwd": "afile"}, tmp_path)
    assert not result.passed
    assert "is not a directory" in result.failures[0]


def test_cr_and_ansi_needle_semantics(tmp_path):
    def emit(payload, **kw):
        script = ("import sys;sys.stdout.write(%r)" % payload)
        return run({"command": [PY, "-c", script], **kw}, tmp_path)

    # Progress overwrite: the stream contained TODO, both ways.
    assert emit("TODO\rDone    \n",
                stdout_contains="TODO").passed
    assert not emit("TODO\rDone    \n",
                    stdout_not_contains="TODO").passed
    # Erase sequence does not join a positive needle; SGR does.
    assert not emit("TO\x1b[2KDO\n",
                    stdout_contains="TODO").passed
    assert emit("TO\x1b[31mDO\x1b[0m\n",
                stdout_contains="TODO").passed
    # A needle split across streams is in neither.
    script = ("import sys;sys.stdout.write('TO');"
              "sys.stderr.write('DO')")
    result = run({"command": [PY, "-c", script],
                  "stdout_contains": "TODO"}, tmp_path)
    assert not result.passed


def test_no_expect_list_stdin_duration_or_retry_fields():
    for check in (
            {"type": "command", "command": "true",
             "expect_exit": [0, 1]},
            {"type": "command", "command": "cat", "stdin": "hi"},
            {"type": "command", "command": "true",
             "max_duration": 5},
            {"type": "command", "command": "true", "retries": 2}):
        with pytest.raises(ClaimError):
            parse_claim({"task": "t", "checks": [check]})


@pytest.mark.skipif(not LINUX, reason="Linux /proc token-in-env scan required")
def test_parallel_checks_get_distinct_tokens(tmp_path):
    from showproof.checks import run_checks
    checks_list = []
    for name in ("a", "b"):
        script = ("import os;"
                  f"open({str(tmp_path / name)!r},'w').write("
                  "os.environ['SHOWPROOF_CMD_TOKEN'])")
        checks_list.append({"type": "command", "name": name,
                            "command": [PY, "-c", script]})
    claim = parse_claim({"task": "t", "checks": checks_list})
    claim.base_dir = str(tmp_path)
    results = run_checks(claim, jobs=2)
    assert all(r.passed for r in results)
    tokens = {(tmp_path / n).read_text() for n in ("a", "b")}
    assert len(tokens) == 2
