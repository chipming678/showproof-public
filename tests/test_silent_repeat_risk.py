"""Silent feature: repeat-risk (flaky) note in the receipt.

A command check whose result can change between identical
runs -- wall clock, unseeded randomness, network, shuffled
order -- gets a warn-only note (evidence.repeat_risk plus a
warnings line compact receipts render). The verdict never
changes and the command is never rerun: detection is a static
scan of the command as written. Calibration: honest commands
(fixed seed, localhost health check, literals inside
echo/grep, filenames like test_random.py) stay silent.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import pytest

from showproof.checks import _repeat_risk, run_check
from showproof.report import compact_verdict, terminal_verdict

PY = sys.executable


@pytest.mark.parametrize("command,kind", [
    ("date +%s", "time"),
    ("echo $(date +%s)", "time"),
    ("sleep 2 && curl -fs http://localhost:8000/health", "time"),
    ("echo $RANDOM", "random"),
    ("shuf -n 1 names.txt", "random"),
    ("sort -R names.txt", "random"),
    ("uuidgen", "random"),
    ("head -c 16 /dev/urandom | od -An -tx1", "random"),
    ([PY, "-c", "import random; print(random.random())"],
     "random"),
    ([PY, "-c", "import time; print(time.time())"], "time"),
    ("node -e \"console.log(Math.random())\"", "random"),
    ("curl -fs https://example.com/health", "network"),
    ("git pull", "network"),
    ("go test -shuffle=on ./...", "order"),
    ("bundle exec rspec --order random", "order"),
    ("pytest --randomly-seed=last -q", "order"),
    ("find . -name '*.py' | head -1", "order"),
])
def test_repeat_risk_detected(command, kind):
    risk = _repeat_risk(command)
    assert risk is not None
    assert kind in [s["kind"] for s in risk["signals"]]
    assert "warn only" in risk["note"]
    assert "did not rerun" in risk["note"]


@pytest.mark.parametrize("command", [
    "python3 -m pytest -q",
    [PY, "-m", "pytest", "-q"],
    "npm test",
    "go test ./...",
    "go test -shuffle=42 ./...",
    "pytest tests/test_random.py tests/test_date_utils.py -q",
    "pytest --randomly-seed=42 -q",
    "bundle exec rspec --order random --seed 42",
    "echo curl https://example.com",
    "grep -rn 'time.time()' src",
    "curl -fs http://localhost:8000/health",
    ["curl", "-fs", "http://127.0.0.1:9000/"],
    "date -d @0 +%s",
    "sleep 0; echo ok",
    "sort names.txt | head -1",
    "git clone /tmp/repo",
    "update-alternatives --list python",
    [PY, "-c",
     "import random; random.seed(42); print(random.random())"],
    "node -e \"fetch('http://localhost:3000/')\"",
])
def test_honest_commands_stay_silent(command):
    assert _repeat_risk(command) is None


def test_hash_seed_env_is_order_risk():
    assert _repeat_risk("pytest -q",
                        {"PYTHONHASHSEED": "random"}) is not None
    assert _repeat_risk("pytest -q",
                        {"PYTHONHASHSEED": "0"}) is None


def test_warn_only_verdict_and_no_rerun(tmp_path):
    # The command appends one line per execution and reads the
    # clock: PASS stands, the note rides along, and exactly
    # one line proves showproof did not rerun it to check.
    result = run_check(
        {"type": "command",
         "command": "echo x >> count.txt; date +%s > /dev/null"},
        base_dir=str(tmp_path))
    assert result.passed
    assert result.failures == []
    risk = result.evidence["repeat_risk"]
    assert [s["kind"] for s in risk["signals"]] == ["time"]
    assert result.evidence["warnings"] == [risk["note"]]
    assert (tmp_path / "count.txt").read_text() == "x\n"


def test_honest_command_passes_without_note(tmp_path):
    result = run_check(
        {"type": "command",
         "command": [PY, "-c", "print('ok')"],
         "stdout_contains": "ok"},
        base_dir=str(tmp_path))
    assert result.passed
    assert "repeat_risk" not in result.evidence
    assert "warnings" not in result.evidence


def _receipt(result):
    claim = {"task": "t", "checks": [
        {"type": "command", "command": "date +%s"}]}
    rows = [{"type": "command", "name": "clock",
             "status": "pass" if result.passed else "fail",
             "detail": "exit 0", "evidence": result.evidence}]
    return claim, rows


def test_note_reaches_compact_and_terminal_receipts(tmp_path):
    result = run_check(
        {"type": "command", "command": "date +%s > /dev/null"},
        base_dir=str(tmp_path))
    assert result.passed
    claim, rows = _receipt(result)
    compact = compact_verdict(claim, rows)
    assert compact.startswith("PASS 1/1")
    assert "[warn] repeat-risk:" in compact
    terminal = terminal_verdict(claim, rows)
    assert "Verdict: PASS" in terminal
    assert "repeat-sensitive (time)" in terminal
    assert "did not rerun it" in terminal


def test_safe_mode_blocked_command_still_noted(tmp_path):
    result = run_check(
        {"type": "command",
         "command": "curl -fs https://example.com/"},
        base_dir=str(tmp_path), no_commands=True)
    assert not result.passed  # blocked FAIL stands
    assert result.evidence["repeat_risk"]["signals"] == [
        {"kind": "network", "pattern": "curl"}]
