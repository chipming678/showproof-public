"""Stop-hook pack: done blocked unless a fresh PASS receipt
matches the current claim hash and evidence files."""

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
HOOKS = ROOT / "examples" / "agent-hooks"
sys.path.insert(0, str(ROOT / "src"))


def _claim(tmp_path: Path) -> dict:
    (tmp_path / "out.txt").write_text("hello world\n")
    claim = {
        "task": "write out.txt",
        "checks": [{"type": "file", "name": "out exists",
                    "path": "out.txt", "contains": "hello"}],
    }
    (tmp_path / "claim.json").write_text(json.dumps(claim))
    return claim


def _receipt(tmp_path: Path, claim: dict, **overrides) -> dict:
    from showproof.claim import load_claim
    from showproof.report import claim_hash

    # Real receipts hash the normalized Claim.to_dict(), not raw JSON.
    claim = load_claim(str(tmp_path / "claim.json")).to_dict()
    receipt = {
        "receipt_version": 1,
        "verdict": "PASS",
        "passed": 1,
        "total": 1,
        "checked_at": datetime.now(timezone.utc).strftime(
            "%Y-%m-%dT%H:%M:%SZ"),
        "claim_hash": claim_hash(claim),
        "proof_strength": {"score": 83, "grade": "strong",
                           "weak": False},
        "strength_gate": {"min_strength": 80, "score": 83,
                          "passed": True},
        "route": {"command": "prove", "min_strength": 80,
                  "stages": {
                      "lint": {"status": "pass", "errors": 0,
                               "warnings": 0},
                      "interrogate": {"status": "pass",
                                      "risks": 0,
                                      "attacks_run": 3,
                                      "attacks_survived": 3},
                      "check": {"status": "pass", "passed": 1,
                                "total": 1}}},
        "checks": [{"type": "file", "name": "out exists",
                    "status": "pass", "passed": True}],
    }
    receipt.update(overrides)
    (tmp_path / "receipt.json").write_text(json.dumps(receipt))
    return receipt


def _run(tmp_path: Path, payload=None, args=(), env_extra=None):
    env = dict(os.environ)
    for key in list(env):
        if key.startswith("SHOWPROOF_"):
            del env[key]
    env["CLAUDE_PROJECT_DIR"] = str(tmp_path)
    env.update(env_extra or {})
    return subprocess.run(
        [sys.executable, str(CORE), *args],
        input=json.dumps(payload or {}),
        capture_output=True, text=True, env=env, timeout=30)


def test_fresh_pass_receipt_allows_stop(tmp_path):
    claim = _claim(tmp_path)
    _receipt(tmp_path, claim)
    result = _run(tmp_path)
    assert result.returncode == 0
    assert result.stderr == ""


def test_missing_receipt_blocks_compact(tmp_path):
    _claim(tmp_path)
    result = _run(tmp_path)
    assert result.returncode == 2
    assert "no PASS receipt" in result.stderr
    assert len(result.stderr.strip().splitlines()) == 1
    assert len(result.stderr) < 300


def test_stale_receipt_age_blocks(tmp_path):
    claim = _claim(tmp_path)
    old = datetime.fromtimestamp(
        time.time() - 7200, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    _receipt(tmp_path, claim, checked_at=old)
    result = _run(tmp_path)
    assert result.returncode == 2
    assert "stale" in result.stderr


def test_evidence_changed_after_receipt_blocks(tmp_path):
    claim = _claim(tmp_path)
    _receipt(tmp_path, claim)
    future = time.time() + 30
    os.utime(tmp_path / "out.txt", (future, future))
    result = _run(tmp_path)
    assert result.returncode == 2
    assert "out.txt changed after" in result.stderr


def test_claim_changed_hash_mismatch_blocks(tmp_path):
    claim = _claim(tmp_path)
    _receipt(tmp_path, claim)
    claim["task"] = "edited after the PASS"
    (tmp_path / "claim.json").write_text(json.dumps(claim))
    result = _run(tmp_path)
    assert result.returncode == 2
    assert "hash mismatch" in result.stderr


def test_hand_edited_pass_verdict_blocks(tmp_path):
    claim = _claim(tmp_path)
    _receipt(tmp_path, claim,
             checks=[{"type": "file", "name": "x", "status": "fail"}])
    result = _run(tmp_path)
    assert result.returncode == 2
    assert "not a clean PASS" in result.stderr


def test_weak_strength_blocks(tmp_path):
    claim = _claim(tmp_path)
    _receipt(tmp_path, claim,
             proof_strength={"score": 20, "grade": "weak",
                             "weak": True})
    result = _run(tmp_path)
    assert result.returncode == 2
    assert "below gate" in result.stderr


def test_future_receipt_blocks(tmp_path):
    claim = _claim(tmp_path)
    future = datetime.fromtimestamp(
        time.time() + 7200, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    _receipt(tmp_path, claim, checked_at=future)
    result = _run(tmp_path)
    assert result.returncode == 2
    assert "future" in result.stderr


def test_no_claim_allows_unless_required(tmp_path):
    assert _run(tmp_path).returncode == 0
    result = _run(tmp_path,
                  env_extra={"SHOWPROOF_REQUIRE_CLAIM": "1"})
    assert result.returncode == 2
    assert "no claim file" in result.stderr


def test_stop_hook_active_fail_open_and_strict(tmp_path):
    _claim(tmp_path)  # no receipt: would block
    payload = {"stop_hook_active": True}
    assert _run(tmp_path, payload).returncode == 0
    result = _run(tmp_path, payload,
                  env_extra={"SHOWPROOF_STRICT_LOOP": "1"})
    assert result.returncode == 2


def test_recheck_mode_pass_and_compact_block(tmp_path):
    _claim(tmp_path)
    fake = tmp_path / "fake-showproof"
    fake.write_text("#!/bin/bash\necho 'FAIL 0/1 weak'\nexit 1\n")
    fake.chmod(0o755)
    result = _run(tmp_path, args=("--mode", "recheck"),
                  env_extra={"SHOWPROOF_BIN": str(fake)})
    assert result.returncode == 2
    assert "did not PASS" in result.stderr
    assert "Do not weaken checks" in result.stderr
    assert len(result.stderr.strip().splitlines()) == 1
    # Recheck validates the receipt prove leaves: the fake
    # writes a real-shaped one at --receipt-out.
    claim = json.loads((tmp_path / "claim.json").read_text())
    _receipt(tmp_path, claim)
    saved = tmp_path / "saved.json"
    saved.write_text((tmp_path / "receipt.json").read_text())
    (tmp_path / "receipt.json").unlink()
    fake.write_text(
        "#!/bin/bash\n"
        "while [ $# -gt 0 ]; do\n"
        "  if [ \"$1\" = --receipt-out ]; then out=$2; fi\n"
        "  shift\n"
        "done\n"
        f"cp {saved} \"$out\"\n"
        "exit 0\n")
    result = _run(tmp_path, args=("--mode", "recheck"),
                  env_extra={"SHOWPROOF_BIN": str(fake)})
    assert result.returncode == 0, result.stderr


def test_missing_binary_fail_closed_unless_fail_open(tmp_path):
    _claim(tmp_path)
    env = {"SHOWPROOF_BIN": "showproof-definitely-not-installed"}
    result = _run(tmp_path, args=("--mode", "recheck"), env_extra=env)
    assert result.returncode == 2
    assert "not found on PATH" in result.stderr
    result = _run(tmp_path, args=("--mode", "recheck"),
                  env_extra={**env, "SHOWPROOF_FAIL_OPEN": "1"})
    assert result.returncode == 0


def test_cursor_runtime_json_followup(tmp_path):
    _claim(tmp_path)
    result = _run(tmp_path, args=("--runtime", "cursor"))
    assert result.returncode == 0
    payload = json.loads(result.stdout)
    assert "no PASS receipt" in payload["followup_message"]
    claim = json.loads((tmp_path / "claim.json").read_text())
    _receipt(tmp_path, claim)
    result = _run(tmp_path, args=("--runtime", "cursor"))
    assert json.loads(result.stdout) == {}


def test_real_receipt_from_showproof_passes_hook(tmp_path):
    claim = _claim(tmp_path)
    env = dict(os.environ, PYTHONPATH=str(ROOT / "src"))
    proc = subprocess.run(
        [sys.executable, "-m", "showproof", "check", "claim.json",
         "--json", "--no-history", "--min-strength", "0"],
        cwd=tmp_path, capture_output=True, text=True, env=env,
        timeout=60)
    assert proc.returncode == 0, proc.stderr
    (tmp_path / "receipt.json").write_text(proc.stdout)
    # Real strength for this toy claim is weak; gate at 0 to test
    # hash/freshness wiring against a genuine receipt.
    result = _run(tmp_path, env_extra={"SHOWPROOF_MIN_STRENGTH": "0"})
    assert result.returncode == 0, result.stderr
    assert claim["task"] == "write out.txt"


def test_config_examples_are_valid_json():
    for name in ("claude-code-settings.json", "codex-hooks.json",
                 "cursor-hooks.json", "gemini-settings.json"):
        json.loads((HOOKS / name).read_text())
    digest = hashlib.sha256(CORE.read_bytes()).hexdigest()
    assert len(digest) == 64
