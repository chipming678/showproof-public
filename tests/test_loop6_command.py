"""Loop cycle-6 adversarial tests: the command check.

Env vars, cwd, stdin, huge output, timeout kill tree, shell vs list,
signals. Each test pins a hole found by probing: stdin inherited from
the verifier, Ctrl-C orphaning the child (start_new_session puts it
outside the terminal's process group), background grandchildren
outliving the verdict, stale $PWD, invisible env overrides, NUL bytes
crashing to a generic error, empty argv rejected.
"""
import json
import os
import signal
import subprocess
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import pytest

from showproof.claim import ClaimError, parse_claim
from showproof.checks import run_checks

POSIX = os.name == "posix"
PY = sys.executable


def run(check, base):
    claim = parse_claim({"task": "cmd", "checks": [check]})
    claim.base_dir = str(base)
    return run_checks(claim)[0]


def py(code, **kw):
    return {"type": "command", "command": [PY, "-c", code], **kw}


# ---------------------------------------------------------------- stdin

@pytest.mark.skipif(not POSIX, reason="POSIX fd handling required")
def test_stdin_is_devnull_not_inherited(tmp_path):
    # Parent stdin is a pipe holding data, writer still open. The
    # command must see EOF at once and must not consume the data.
    read_fd, write_fd = os.pipe()
    os.write(write_fd, b"secret\n")
    saved = os.dup(0)
    try:
        os.dup2(read_fd, 0)
        started = time.perf_counter()
        result = run(py("import sys; print(repr(sys.stdin.read()))",
                        timeout=5), tmp_path)
        assert time.perf_counter() - started < 3
    finally:
        os.dup2(saved, 0)
        os.close(saved)
    assert result.passed, result.failures
    assert result.evidence["stdout"].strip() == "''"
    os.close(write_fd)
    assert os.read(read_fd, 100) == b"secret\n"  # untouched
    os.close(read_fd)


# ------------------------------------------------------------------ env

def test_env_override_recorded_by_key_only(tmp_path):
    # Prove the override reached the child by length only: stdout is
    # evidence by design, so a command that prints its own secret
    # would put it in the receipt itself. What is pinned here is
    # that showproof records the env *key*, never the value.
    result = run(py("import os; print(len(os.environ['FAKE_PASS']))",
                    env={"FAKE_PASS": "s3cret-value"}), tmp_path)
    assert result.passed
    assert result.evidence["stdout"].strip() == str(len("s3cret-value"))
    assert result.evidence["env_keys"] == ["FAKE_PASS"]
    assert "s3cret-value" not in json.dumps(result.evidence)


def test_env_null_unsets_and_empty_string_does_not(tmp_path, monkeypatch):
    monkeypatch.setenv("SP_LEAKED", "from-parent")
    code = ("import os; print('SP_LEAKED' in os.environ, "
            "repr(os.environ.get('SP_LEAKED')))")
    unset = run(py(code, env={"SP_LEAKED": None}), tmp_path)
    assert unset.evidence["stdout"].strip() == "False None"
    emptied = run(py(code, env={"SP_LEAKED": ""}), tmp_path)
    assert emptied.evidence["stdout"].strip() == "True ''"


@pytest.mark.parametrize("env", [
    {"A=B": "x"}, {"": "x"}, {"A": "x\x00y"}, {"A\nB": "x"},
    {"A": 1}, ["A=1"], "A=1",
])
def test_env_invalid_shapes_rejected(tmp_path, env):
    with pytest.raises(ClaimError):
        run(py("pass", env=env), tmp_path)


@pytest.mark.skipif(not POSIX, reason="PATH lookup / exec bit")
def test_env_path_controls_list_lookup(tmp_path):
    bindir = tmp_path / "bin"
    bindir.mkdir()
    tool = bindir / "mytool"
    tool.write_text("#!/bin/sh\necho from-mytool\n")
    tool.chmod(0o755)
    result = run({"type": "command", "command": ["mytool"],
                  "env": {"PATH": str(bindir)},
                  "stdout_contains": "from-mytool"}, tmp_path)
    assert result.passed, result.failures


def test_env_unicode_value(tmp_path):
    result = run(py("import os; print(os.environ['GREETING'])",
                    env={"GREETING": "héllo ☕"}), tmp_path)
    assert result.passed and "héllo ☕" in result.evidence["stdout"]


# ------------------------------------------------------------------ cwd

@pytest.mark.skipif(not POSIX, reason="PWD is a POSIX convention")
def test_pwd_matches_cwd_for_list_form(tmp_path):
    sub = tmp_path / "sub dir"
    sub.mkdir()
    result = run(py("import os; print(os.getcwd()); "
                    "print(os.environ.get('PWD'))", cwd="sub dir"),
                 tmp_path)
    lines = result.evidence["stdout"].splitlines()
    assert lines[0] == lines[1] == str(sub)
    assert result.evidence["cwd"] == str(sub)  # absolute in receipt


@pytest.mark.skipif(not POSIX, reason="PWD is a POSIX convention")
def test_explicit_pwd_env_respected(tmp_path):
    result = run(py("import os; print(os.environ['PWD'])",
                    env={"PWD": "/somewhere/else"}), tmp_path)
    assert result.evidence["stdout"].strip() == "/somewhere/else"


def test_cwd_missing_and_not_a_directory(tmp_path):
    missing = run(py("pass", cwd="no-such-dir"), tmp_path)
    assert not missing.passed
    assert "cwd does not exist" in missing.failures[0]
    (tmp_path / "afile").write_text("x")
    notdir = run(py("pass", cwd="afile"), tmp_path)
    assert not notdir.passed
    assert "cwd is not a directory" in notdir.failures[0]


# ------------------------------------------------------- shell vs list

def test_shell_string_uses_shell_and_says_so(tmp_path):
    result = run({"type": "command",
                  "command": "echo one | tr a-z A-Z",
                  "stdout_contains": "ONE"}, tmp_path)
    assert result.passed, result.failures
    assert result.evidence["shell"] is True


def test_list_form_metacharacters_are_literal(tmp_path):
    result = run({"type": "command",
                  "command": [PY, "-c",
                              "import sys; print(sys.argv[1])",
                              "a; echo pwned $(id)"]}, tmp_path)
    assert result.passed
    assert result.evidence["shell"] is False
    assert result.evidence["stdout"].strip() == "a; echo pwned $(id)"


def test_empty_argument_is_legitimate_argv(tmp_path):
    result = run({"type": "command",
                  "command": [PY, "-c",
                              "import sys; print(repr(sys.argv[1:]))",
                              "", " "]}, tmp_path)
    assert result.passed, result.failures
    assert result.evidence["stdout"].strip() == "['', ' ']"
    with pytest.raises(ClaimError):
        run({"type": "command", "command": ["", "x"]}, tmp_path)


@pytest.mark.parametrize("check", [
    {"type": "command", "command": "true\x00"},
    {"type": "command", "command": ["true", "a\x00b"]},
    {"type": "command", "command": "true", "cwd": "a\x00b"},
])
def test_nul_bytes_rejected_at_validation(tmp_path, check):
    with pytest.raises(ClaimError):
        run(check, tmp_path)


def test_missing_program_list_vs_shell(tmp_path):
    listed = run({"type": "command",
                  "command": ["no-such-program-xyz"]}, tmp_path)
    assert not listed.passed
    assert "could not run" in listed.failures[0]
    shelled = run({"type": "command",
                   "command": "no-such-program-xyz"}, tmp_path)
    assert not shelled.passed
    assert shelled.evidence["exit_code"] in (127, 1)


# --------------------------------------------------------------- signals

@pytest.mark.skipif(not POSIX, reason="signal exit codes are POSIX")
def test_signal_death_named_in_evidence_and_failure(tmp_path):
    code = "import os, signal; os.kill(os.getpid(), signal.SIGTERM)"
    result = run(py(code), tmp_path)
    assert not result.passed
    assert result.evidence["exit_code"] == -signal.SIGTERM
    assert result.evidence["signal"] == signal.SIGTERM
    assert result.evidence["signal_name"] == "SIGTERM"
    assert "killed by signal" in result.failures[0]
    # Explicitly expecting that signal death is a legitimate claim.
    expected = run(py(code, expect_exit=-signal.SIGTERM), tmp_path)
    assert expected.passed, expected.failures


@pytest.mark.skipif(not POSIX, reason="SIGINT to wrapper")
def test_ctrl_c_does_not_orphan_the_command(tmp_path):
    # start_new_session shields the child from the terminal SIGINT;
    # the verifier must terminate the tree itself while unwinding.
    marker = tmp_path / "alive"
    src = os.path.join(os.path.dirname(__file__), "..", "src")
    wrapper = tmp_path / "wrapper.py"
    wrapper.write_text(
        "import sys\n"
        f"sys.path.insert(0, {src!r})\n"
        "from showproof.claim import parse_claim\n"
        "from showproof.checks import run_checks\n"
        f"code = \"import time; time.sleep(1.5); "
        f"open({str(marker)!r}, 'w').write('alive')\"\n"
        "claim = parse_claim({'task': 't', 'checks': [{'type': "
        "'command', 'command': [sys.executable, '-c', code], "
        "'timeout': 30}]})\n"
        f"claim.base_dir = {str(tmp_path)!r}\n"
        "run_checks(claim)\n")
    proc = subprocess.Popen([PY, str(wrapper)],
                            stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL)
    time.sleep(0.7)
    proc.send_signal(signal.SIGINT)
    proc.wait(timeout=10)
    time.sleep(1.6)  # past the child's marker time
    assert not marker.exists(), "command outlived the interrupt"


# ---------------------------------------------- timeout / kill tree

@pytest.mark.skipif(not POSIX, reason="SIGTERM handling")
def test_timeout_sends_sigterm_before_sigkill(tmp_path):
    marker = tmp_path / "cleaned"
    code = ("import signal, sys, time\n"
            "def handler(sig, frame):\n"
            f"    open({str(marker)!r}, 'w').write('cleaned')\n"
            "    sys.exit(0)\n"
            "signal.signal(signal.SIGTERM, handler)\n"
            "print('ready', flush=True)\n"
            "time.sleep(30)\n")
    started = time.perf_counter()
    result = run(py(code, timeout=1), tmp_path)
    assert time.perf_counter() - started < 4
    assert not result.passed
    assert "timed out after 1s" in result.failures[0]
    assert marker.exists(), "no SIGTERM grace: cleanup never ran"
    assert "ready" in result.evidence["stdout"]  # partial output kept


@pytest.mark.skipif(not POSIX, reason="POSIX process groups required")
def test_timeout_kills_term_ignoring_grandchild(tmp_path):
    marker = tmp_path / "grandchild-alive"
    grandchild = ("import signal, time; "
                  "signal.signal(signal.SIGTERM, signal.SIG_IGN); "
                  "time.sleep(3.5); "
                  f"open({str(marker)!r}, 'w').write('alive')")
    code = (f"import subprocess, sys, time; "
            f"subprocess.Popen([sys.executable, '-c', {grandchild!r}]); "
            f"time.sleep(30)")
    started = time.perf_counter()
    result = run(py(code, timeout=1), tmp_path)
    elapsed = time.perf_counter() - started
    assert not result.passed and "timed out" in result.failures[0]
    assert elapsed < 6  # 1s timeout + 2s TERM grace + KILL
    time.sleep(max(0.0, 4.2 - elapsed))
    assert not marker.exists(), "TERM-ignoring grandchild survived"


@pytest.mark.skipif(not sys.platform.startswith("linux"),
                    reason="descendant scan uses /proc")
def test_timeout_kills_setsid_grandchild(tmp_path):
    marker = tmp_path / "setsid-alive"
    grandchild = ("import time; time.sleep(2); "
                  f"open({str(marker)!r}, 'w').write('alive')")
    code = (f"import subprocess, sys, time; "
            f"subprocess.Popen([sys.executable, '-c', {grandchild!r}], "
            f"start_new_session=True); time.sleep(30)")
    result = run(py(code, timeout=1), tmp_path)
    assert not result.passed and "timed out" in result.failures[0]
    time.sleep(1.6)
    assert not marker.exists(), "setsid grandchild escaped the kill"


@pytest.mark.skipif(not POSIX, reason="shell background jobs")
def test_background_process_does_not_outlive_pass(tmp_path):
    marker = tmp_path / "late-write"
    result = run({"type": "command",
                  "command": f"(sleep 1; touch {marker}) "
                             f">/dev/null 2>&1 & echo ok",
                  "stdout_contains": "ok"}, tmp_path)
    assert result.passed, result.failures
    assert result.evidence.get("lingering_processes_killed") is True
    time.sleep(1.4)
    assert not marker.exists(), "background job wrote after verdict"


@pytest.mark.skipif(not POSIX, reason="shell background jobs")
def test_background_holding_pipe_does_not_stall_verdict(tmp_path):
    started = time.perf_counter()
    result = run({"type": "command",
                  "command": "(sleep 5; echo late) & echo ok",
                  "timeout": 20}, tmp_path)
    assert time.perf_counter() - started < 3
    assert result.passed, result.failures
    assert "ok" in result.evidence["stdout"]
    assert "late" not in result.evidence["stdout"]


def test_huge_timeout_value_does_not_overflow(tmp_path):
    # Timeouts are capped at 86400s (claim-parse round): an unbounded
    # hang budget parks CI forever. A huge value must be rejected
    # cleanly as a ClaimError, not overflow/crash the runner, and
    # the cap itself must still run.
    with pytest.raises(ClaimError, match="timeout"):
        run({"type": "command", "command": "true",
             "timeout": 1e20}, tmp_path)
    result = run({"type": "command", "command": "true",
                  "timeout": 86400}, tmp_path)
    assert result.passed, result.failures


# ---------------------------------------------------------- huge output

def test_huge_output_receipt_shows_actual_tail(tmp_path):
    code = ("import sys; sys.stdout.write('A' * 20000000 + 'LATE_END'); "
            "sys.stderr.write('B' * 20000000 + 'ERR_END')")
    result = run(py(code, stdout_contains="LATE_END"), tmp_path)
    # Head search is capped at 16MB, but the stream's actual tail
    # is searched too (loop33): a needle in the real ending was
    # printed, so it passes. A needle buried between head and tail
    # still fails and says what was searched (test_loop33).
    assert result.passed, result.failures
    assert result.evidence["stdout"].endswith("LATE_END")
    assert result.evidence["stderr"].endswith("ERR_END")
    assert result.evidence["stdout_truncated"] is True
    assert result.evidence["stdout_bytes"] == 20000000 + len("LATE_END")
    json.dumps(result.evidence)  # receipt stays serializable


def test_binary_output_does_not_crash_receipt(tmp_path):
    code = ("import sys; sys.stdout.buffer.write(bytes(range(256)) * 40)")
    result = run(py(code), tmp_path)
    assert result.passed, result.failures
    assert result.evidence["stdout_bytes"] == 256 * 40
    json.dumps(result.evidence)
