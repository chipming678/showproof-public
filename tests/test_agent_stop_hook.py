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


def _fake_showproof(tmp_path: Path, exit_code: int) -> Path:
    script = tmp_path / "fake-showproof"
    script.write_text(
        "#!/bin/bash\n"
        'echo "fake verdict output"\n'
        f"exit {exit_code}\n"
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
    (tmp_path / "claim.json").write_text("{}")
    result = _run(
        tmp_path, {}, {"SHOWPROOF_BIN": str(_fake_showproof(tmp_path, 0))}
    )
    assert result.returncode == 0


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
