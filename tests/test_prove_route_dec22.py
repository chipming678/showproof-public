"""Prove: one command full route, tool owns the verdict.

`showproof prove claim.json` runs lint -> interrogate -> check
and writes the receipt itself (PASS and FAIL alike, so a stale
PASS never survives a failed route). The stop hook rejects a
typed PASS/done that no matching fresh receipt backs: invented
counts, stale receipts, and missing receipts all block.
"""
import hashlib
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CORE = ROOT / "examples" / "agent-hooks" / "showproof_stop_hook.py"
sys.path.insert(0, str(ROOT / "src"))

REPORT = ("Quarterly report\n"
          "Total widgets shipped: 42\n"
          "Revenue grew across every region this quarter with "
          "strong repeat orders.\n")
TEST_TOOL = ("import unittest\n"
             "class T(unittest.TestCase):\n"
             "    def test_ok(self): self.assertEqual(2 + 2, 4)\n"
             "    def test_ok2(self): self.assertTrue(True)\n")


def _commit_test_file(base, name="test_tool.py"):
    """HEAD provenance for the sha-pinned test file (round 14:
    a claim-side pin alone anchors nothing)."""
    import subprocess
    if os.path.exists(os.path.join(str(base), ".git")):
        return
    for argv in (["init", "-q"],
                 ["config", "user.email", "t@example.com"],
                 ["config", "user.name", "t"],
                 ["add", name],
                 ["-c", "core.hooksPath=/dev/null",
                  "-c", "commit.gpgsign=false",
                  "commit", "-qm", "tests"]):
        subprocess.run(["git", "-C", str(base), *argv],
                       check=True, capture_output=True)


def _honest(tmp_path: Path) -> Path:
    (tmp_path / "report.txt").write_text(REPORT)
    (tmp_path / "data.json").write_text(
        '{"widgets": 42, "status": "shipped"}\n')
    (tmp_path / "test_tool.py").write_text(TEST_TOOL)
    _commit_test_file(tmp_path)
    claim = {
        "task": "ship report",
        "claim": "report written with widget total, tests pass, "
                 "data matches",
        "max_age_seconds": 86400,
        "checks": [
            {"type": "file", "name": "report content",
             "path": "report.txt", "min_bytes": 80,
             "contains": ["Total widgets shipped: 42",
                          "Quarterly report"],
             "sha256": hashlib.sha256(
                 REPORT.encode()).hexdigest()},
            {"type": "text", "name": "report headline",
             "path": "report.txt",
             "contains": "Revenue grew across every region"},
            {"type": "json", "name": "data widgets",
             "path": "data.json", "key": "widgets", "equals": 42},
            {"type": "file", "name": "test file pinned",
             "path": "test_tool.py",
             "contains": "def test_ok(self)",
             "sha256": hashlib.sha256(
                 TEST_TOOL.encode()).hexdigest()},
            {"type": "command", "name": "tests pass",
             "command": "python3 -m unittest test_tool -v",
             "expect_exit": 0, "min_tests_passed": 2,
             "expect_runner": "unittest"},
        ],
    }
    path = tmp_path / "claim.json"
    path.write_text(json.dumps(claim, indent=2))
    return path


def _prove(tmp_path: Path, *args):
    env = dict(os.environ, PYTHONPATH=str(ROOT / "src"))
    return subprocess.run(
        [sys.executable, "-m", "showproof", "prove", "claim.json",
         "--no-history", *args],
        cwd=tmp_path, capture_output=True, text=True, env=env,
        timeout=120)


def _hook(tmp_path: Path, payload=None, args=(), env_extra=None):
    env = dict(os.environ)
    for key in list(env):
        if key.startswith("SHOWPROOF_"):
            del env[key]
    env["CLAUDE_PROJECT_DIR"] = str(tmp_path)
    env.update(env_extra or {})
    return subprocess.run(
        [sys.executable, str(CORE), *args],
        input=json.dumps(payload or {}),
        capture_output=True, text=True, env=env, timeout=60)


def _receipt(tmp_path: Path) -> dict:
    return json.loads(
        (tmp_path / ".showproof" / "receipt.json").read_text())


def test_prove_happy_path_receipt_matches_claim_hash(tmp_path):
    _honest(tmp_path)
    proc = _prove(tmp_path)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    # Compact token-saver stdout: stage lines + one-line verdict.
    assert "prove lint: ok" in proc.stdout
    assert "prove interrogate: ok" in proc.stdout
    assert "PASS 5/5" in proc.stdout
    assert "DONE" not in proc.stdout
    receipt = _receipt(tmp_path)
    assert receipt["verdict"] == "PASS"
    assert receipt["passed"] == receipt["total"] == 5
    assert receipt["strength_gate"]["min_strength"] == 80
    assert receipt["strength_gate"]["passed"] is True
    route = receipt["route"]
    assert route["command"] == "prove"
    assert route["min_strength"] == 80
    assert [route["stages"][name]["status"] for name in
            ("lint", "interrogate", "check")] == ["pass"] * 3
    from showproof.claim import load_claim
    from showproof.report import claim_hash
    expected = claim_hash(
        load_claim(str(tmp_path / "claim.json")).to_dict())
    assert receipt["claim_hash"] == expected
    # The hook accepts the tool-written receipt, typed quote
    # matching it exactly included.
    typed = {"last_assistant_message":
             f"Receipt: PASS 5/5 strength "
             f"{receipt['proof_strength']['score']}/100 "
             f"claim_hash {receipt['claim_hash'][:16]}"}
    result = _hook(tmp_path, typed,
                   env_extra={"SHOWPROOF_MIN_STRENGTH": "80",
                              "SHOWPROOF_REQUIRE_PROVE": "1"})
    assert result.returncode == 0, result.stderr


def test_prove_json_stdout_is_the_receipt(tmp_path):
    _honest(tmp_path)
    proc = _prove(tmp_path, "--json")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    payload = json.loads(proc.stdout)
    assert payload["verdict"] == "PASS"
    assert payload["route"]["command"] == "prove"
    assert "prove lint: ok" in proc.stderr
    assert _receipt(tmp_path)["claim_hash"] == \
        payload["claim_hash"]


def test_prove_lint_stage_fail_writes_fail_receipt(tmp_path):
    (tmp_path / "out.txt").write_text("hello world\n")
    (tmp_path / "claim.json").write_text(json.dumps({
        "task": "write out.txt", "claim": "out exists",
        "checks": [{"type": "file", "name": "out exists",
                    "path": "out.txt", "contains": "hello"}]}))
    # A stale PASS sitting at the receipt path must not survive.
    receipt_dir = tmp_path / ".showproof"
    receipt_dir.mkdir()
    (receipt_dir / "receipt.json").write_text(
        '{"verdict": "PASS", "stale": true}')
    proc = _prove(tmp_path)
    assert proc.returncode == 1
    assert "prove lint: FAIL" in proc.stdout
    assert "DONE" not in proc.stdout
    assert "done" not in proc.stdout.lower().replace(
        "not done", "")
    receipt = _receipt(tmp_path)
    assert receipt["verdict"] == "FAIL"
    assert receipt["route"]["stages"]["lint"]["status"] == "fail"
    assert receipt["route"]["stages"]["interrogate"] == \
        {"status": "skipped"}
    assert receipt["route"]["stages"]["check"] == \
        {"status": "skipped"}
    result = _hook(tmp_path)
    assert result.returncode == 2
    assert "not a clean PASS" in result.stderr


def test_prove_interrogate_stage_fail_replaces_pass(tmp_path):
    _honest(tmp_path)
    assert _prove(tmp_path).returncode == 0
    # Break the evidence: interrogate baseline must FAIL and
    # the fresh FAIL receipt must replace the PASS.
    (tmp_path / "report.txt").write_text("tampered\n")
    proc = _prove(tmp_path)
    assert proc.returncode == 1
    assert "prove interrogate: FAIL" in proc.stdout
    assert "DONE" not in proc.stdout
    receipt = _receipt(tmp_path)
    assert receipt["verdict"] == "FAIL"
    assert receipt["route"]["stages"]["lint"]["status"] == "pass"
    assert receipt["route"]["stages"]["interrogate"][
        "status"] == "fail"
    assert receipt["route"]["stages"]["check"] == \
        {"status": "skipped"}
    assert _hook(tmp_path).returncode == 2


def test_prove_check_stage_fail_writes_real_receipt(tmp_path):
    _honest(tmp_path)
    # Sandbox copy is fresh, so interrogate passes; the real
    # check with a zero freshness ceiling FAILs on stale
    # evidence. The receipt carries the real check results.
    proc = _prove(tmp_path, "--max-age-seconds", "0")
    assert proc.returncode == 1
    assert "prove interrogate: ok" in proc.stdout
    assert "FAIL" in proc.stdout
    assert "DONE" not in proc.stdout
    receipt = _receipt(tmp_path)
    assert receipt["verdict"] == "FAIL"
    assert receipt["total"] == 5
    assert receipt["route"]["stages"]["check"]["status"] == "fail"


def test_prove_gate_is_never_lowered_by_the_tool(tmp_path):
    _honest(tmp_path)
    proc = _prove(tmp_path, "--min-strength", "95")
    assert proc.returncode == 1
    assert "under gate 95" in proc.stdout
    receipt = _receipt(tmp_path)
    assert receipt["verdict"] == "FAIL"
    assert receipt["route"]["min_strength"] == 95
    assert receipt["strength_gate"]["passed"] is False


def test_prove_usage_errors_exit_2(tmp_path):
    _honest(tmp_path)
    env = dict(os.environ, PYTHONPATH=str(ROOT / "src"))
    missing = subprocess.run(
        [sys.executable, "-m", "showproof", "prove",
         "missing.json"],
        cwd=tmp_path, capture_output=True, text=True, env=env,
        timeout=60)
    assert missing.returncode == 2
    conflict = _prove(tmp_path, "--json", "--full")
    assert conflict.returncode == 2


def test_invented_typed_pass_rejected(tmp_path):
    _honest(tmp_path)
    assert _prove(tmp_path).returncode == 0
    invented = {"last_assistant_message":
                "Receipt: PASS 9/9 strength 99/100. Done."}
    result = _hook(tmp_path, invented)
    assert result.returncode == 2
    assert "typed PASS 9/9 does not match receipt 5/5" \
        in result.stderr
    skill_format = {"last_assistant_message":
                    "Receipt: PASS (9/9 checks, proof "
                    "strength 99/100)"}
    result = _hook(tmp_path, skill_format)
    assert result.returncode == 2
    assert "typed PASS 9/9 does not match" in result.stderr
    wrong_hash = {"last_assistant_message":
                  "Receipt: PASS 5/5 claim_hash " + "0" * 16}
    result = _hook(tmp_path, wrong_hash)
    assert result.returncode == 2
    assert "typed claim_hash does not match" in result.stderr


def test_typed_pass_without_receipt_or_claim_rejected(tmp_path):
    _honest(tmp_path)  # claim, but prove never ran: no receipt
    typed = {"last_assistant_message": "PASS 5/5. Done."}
    result = _hook(tmp_path, typed)
    assert result.returncode == 2
    assert "no PASS receipt" in result.stderr
    # stop_hook_active does not rescue a typed verdict.
    result = _hook(tmp_path, {**typed, "stop_hook_active": True})
    assert result.returncode == 2
    # No claim at all: typed PASS still blocks, plain text and
    # an honest FAIL report do not.
    empty = tmp_path / "empty"
    empty.mkdir()
    result = _hook(empty, typed)
    assert result.returncode == 2
    assert "typed PASS rejected" in result.stderr
    assert _hook(empty, {"last_assistant_message":
                         "FAIL 2/4. Not done."}).returncode == 0
    assert _hook(empty, {"last_assistant_message":
                         "still working on it"}).returncode == 0


def test_stale_receipt_rejected_by_hook(tmp_path):
    _honest(tmp_path)
    assert _prove(tmp_path).returncode == 0
    receipt = _receipt(tmp_path)
    old = datetime.fromtimestamp(
        time.time() - 7200, timezone.utc).strftime(
            "%Y-%m-%dT%H:%M:%SZ")
    receipt["checked_at"] = old
    (tmp_path / ".showproof" / "receipt.json").write_text(
        json.dumps(receipt))
    result = _hook(tmp_path, {"last_assistant_message":
                              "Receipt: PASS 5/5"})
    assert result.returncode == 2
    assert "stale" in result.stderr
    # Evidence edited after a fresh PASS: also stale.
    assert _prove(tmp_path).returncode == 0
    future = time.time() + 60
    os.utime(tmp_path / "report.txt", (future, future))
    result = _hook(tmp_path)
    assert result.returncode == 2
    assert "changed after" in result.stderr


def test_require_prove_rejects_plain_check_receipt(tmp_path):
    _honest(tmp_path)
    env = dict(os.environ, PYTHONPATH=str(ROOT / "src"))
    proc = subprocess.run(
        [sys.executable, "-m", "showproof", "check", "claim.json",
         "--json", "--no-history", "--min-strength", "80"],
        cwd=tmp_path, capture_output=True, text=True, env=env,
        timeout=60)
    assert proc.returncode == 0, proc.stderr
    (tmp_path / "receipt.json").write_text(proc.stdout)
    # A gated plain-check receipt counts in plain receipt mode;
    # require-prove does not accept it.
    assert _hook(tmp_path).returncode == 0
    result = _hook(tmp_path,
                   env_extra={"SHOWPROOF_REQUIRE_PROVE": "1"})
    assert result.returncode == 2
    assert "no prove route" in result.stderr
    assert "showproof prove" in result.stderr


def test_recheck_mode_runs_prove(tmp_path):
    _honest(tmp_path)
    assert _prove(tmp_path).returncode == 0
    saved = tmp_path / "saved-receipt.json"
    saved.write_text(
        (tmp_path / ".showproof" / "receipt.json").read_text())
    (tmp_path / ".showproof" / "receipt.json").unlink()
    # Recheck validates the receipt prove leaves behind, so the
    # fake must leave a real one at --receipt-out.
    fake = tmp_path / "fake-showproof"
    fake.write_text(
        "#!/bin/bash\n"
        f"echo \"$@\" > {tmp_path}/argv.txt\n"
        "while [ $# -gt 0 ]; do\n"
        "  if [ \"$1\" = --receipt-out ]; then out=$2; fi\n"
        "  shift\n"
        "done\n"
        f"mkdir -p \"$(dirname \"$out\")\"\n"
        f"cp {saved} \"$out\"\n"
        "exit 0\n")
    fake.chmod(0o755)
    result = _hook(tmp_path, args=("--mode", "recheck"),
                   env_extra={"SHOWPROOF_BIN": str(fake)})
    assert result.returncode == 0, result.stderr
    argv = (tmp_path / "argv.txt").read_text()
    assert argv.startswith("prove ")
    assert "--receipt-out" in argv
