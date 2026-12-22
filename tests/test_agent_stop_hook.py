"""Claude Code Stop-hook example: done is blocked until the claim passes."""

import json
import os
import subprocess
from pathlib import Path

HOOK = (
    Path(__file__).resolve().parent.parent
    / "examples"
    / "agent-hooks"
    / "claude-code-stop-hook.sh"
)


def _fake_showproof(tmp_path: Path, exit_code: int,
                    receipt: str = "") -> Path:
    script = tmp_path / "fake-showproof"
    write = ""
    if receipt:
        saved = tmp_path / "saved-receipt.json"
        saved.write_text(receipt)
        write = (
            "while [ $# -gt 0 ]; do\n"
            "  if [ \"$1\" = --receipt-out ]; then out=$2; fi\n"
            "  shift\n"
            "done\n"
            f"cp {saved} \"$out\"\n")
    script.write_text(
        "#!/bin/bash\n"
        'echo "fake verdict output"\n'
        + write
        + f"exit {exit_code}\n"
    )
    script.chmod(0o755)
    return script


def _run(tmp_path: Path, payload: dict, env_extra: dict) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env.pop("SHOWPROOF_CLAIM", None)
    env.pop("SHOWPROOF_REQUIRE_CLAIM", None)
    env["CLAUDE_PROJECT_DIR"] = str(tmp_path)
    env.update(env_extra)
    return subprocess.run(
        ["bash", str(HOOK)],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        env=env,
        timeout=30,
    )


def test_passing_claim_lets_agent_stop(tmp_path):
    # Recheck validates the receipt prove leaves behind, so
    # the fake writes a real-shaped PASS receipt for the claim.
    import importlib.util
    from datetime import datetime, timezone
    (tmp_path / "out.txt").write_text("hello\n")
    claim = {"task": "write out.txt", "checks": [
        {"type": "file", "name": "out exists", "path": "out.txt",
         "contains": "hello"}]}
    (tmp_path / "claim.json").write_text(json.dumps(claim))
    core = HOOK.parent / "showproof_stop_hook.py"
    spec = importlib.util.spec_from_file_location("hook", core)
    hook = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(hook)
    receipt = {
        "receipt_version": 1, "verdict": "PASS", "passed": 1,
        "total": 1,
        "checked_at": datetime.now(timezone.utc).strftime(
            "%Y-%m-%dT%H:%M:%SZ"),
        "claim_hash": hook.claim_hash(claim),
        "proof_strength": {"score": 83},
        "strength_gate": {"min_strength": 80, "score": 83,
                          "passed": True},
        "route": {"command": "prove", "min_strength": 80,
                  "stages": {
                      "lint": {"status": "pass", "errors": 0},
                      "interrogate": {"status": "pass", "risks": 0,
                                      "attacks_run": 2,
                                      "attacks_survived": 2},
                      "check": {"status": "pass", "passed": 1,
                                "total": 1}}},
        "checks": [{"type": "file", "name": "out exists",
                    "status": "pass", "passed": True}],
    }
    result = _run(
        tmp_path, {},
        {"SHOWPROOF_BIN": str(_fake_showproof(
            tmp_path, 0, receipt=json.dumps(receipt)))},
    )
    assert result.returncode == 0, result.stderr


def test_failing_claim_blocks_stop_with_reason(tmp_path):
    (tmp_path / "claim.json").write_text("{}")
    result = _run(
        tmp_path, {}, {"SHOWPROOF_BIN": str(_fake_showproof(tmp_path, 1))}
    )
    assert result.returncode == 2
    assert "did not PASS" in result.stderr
    assert "fake verdict output" in result.stderr
    assert "Do not weaken checks" in result.stderr


def test_no_claim_allows_chat_only_session(tmp_path):
    result = _run(tmp_path, {}, {"SHOWPROOF_BIN": "showproof"})
    assert result.returncode == 0


def test_no_claim_blocks_when_required(tmp_path):
    result = _run(
        tmp_path,
        {},
        {"SHOWPROOF_BIN": "showproof", "SHOWPROOF_REQUIRE_CLAIM": "1"},
    )
    assert result.returncode == 2
    assert "no claim file" in result.stderr


def test_stop_hook_active_does_not_loop(tmp_path):
    (tmp_path / "claim.json").write_text("{}")
    result = _run(
        tmp_path,
        {"stop_hook_active": True},
        {"SHOWPROOF_BIN": str(_fake_showproof(tmp_path, 1))},
    )
    assert result.returncode == 0


def test_missing_showproof_fails_closed(tmp_path):
    (tmp_path / "claim.json").write_text("{}")
    result = _run(
        tmp_path, {}, {"SHOWPROOF_BIN": "showproof-definitely-not-installed"}
    )
    assert result.returncode == 2
    assert "not found on PATH" in result.stderr
