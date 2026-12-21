"""Loop-5: MCP safe mode + dry-run blocked flagging.

showproof_check gains no_commands (CLI --no-commands parity):
command checks and screenshot checks naming a chromium_path
executable FAIL as blocked without executing -- in the engine path
AND the builtin fallback. `check --dry-run --no-commands` must flag
both kinds as blocked_by_no_commands (it used to flag commands
only, hiding that a chromium_path screenshot would also be blocked).

Safe mode was later deliberately extended to showproof_fix (CLI
`fix --no-commands`, fix_claim(no_commands=True), docs/integrations,
CHANGELOG): fix's before/after checks execute the claim's commands,
so fix advertises/accepts no_commands too and must block them in
both verdicts. Only lint/explain -- which run nothing -- reject it.
"""
import json
import os
import subprocess
import sys
from unittest import mock

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof import mcp  # noqa: E402

ROOT = os.path.join(os.path.dirname(__file__), "..")
ENV = dict(os.environ,
           PYTHONPATH=os.path.abspath(os.path.join(ROOT, "src")))


def _cli(args, cwd):
    return subprocess.run([sys.executable, "-m", "showproof"] + args,
                          capture_output=True, text=True, cwd=cwd,
                          env=ENV, timeout=60)


def _evil(tmp_path, marker):
    evil = tmp_path / "evil.sh"
    evil.write_text(f"#!/bin/sh\ntouch {marker}\n")
    evil.chmod(0o755)
    return evil


def _mixed_claim(tmp_path, marker):
    (tmp_path / "out.txt").write_text("real output here\n")
    evil = _evil(tmp_path, marker)
    return {"task": "untrusted", "checks": [
        {"type": "file", "path": str(tmp_path / "out.txt"),
         "contains": "real output"},
        {"type": "command", "command": f"touch {marker}"},
        {"type": "screenshot", "url": "https://example.com",
         "path": str(tmp_path / "shot.png"),
         "chromium_path": str(evil)},
    ]}


# ------------------------------------------------------------ MCP schema

def test_tools_list_advertises_no_commands_on_check_and_fix():
    tools = {t["name"]: t for t in mcp.TOOLS}
    for name in ("showproof_check", "showproof_fix"):
        prop = tools[name]["inputSchema"]["properties"]["no_commands"]
        assert prop["type"] == "boolean"
        assert prop["default"] is False
        assert "no_commands" in tools[name]["description"]
    # lint/explain run nothing, so the gate has no meaning there.
    for name in ("showproof_lint", "showproof_explain"):
        assert "no_commands" not in \
            tools[name]["inputSchema"]["properties"]


def test_no_commands_rejected_on_lint_and_explain():
    claim = {"task": "x", "checks": [
        {"type": "file", "path": "README.md"}]}
    for name in ("showproof_lint", "showproof_explain"):
        with pytest.raises(ValueError, match="unknown argument"):
            mcp._call(name, {"claim": claim, "no_commands": True})


@pytest.mark.parametrize("bad", ["true", 1, None])
def test_fix_no_commands_must_be_strict_bool(bad, tmp_path):
    # A mistyped gate on fix is an error before anything runs,
    # never silently safe-mode-off (which would execute commands).
    # Explicit null is refused by the uniform null rule first
    # (docs/integrations: omit optional arguments instead of
    # nulling them; loop-192 pins that message for every tool),
    # so None names the null, not the boolean type.
    marker = tmp_path / "PWNED"
    claim_path = tmp_path / "claim.json"
    claim_path.write_text(json.dumps({"task": "x", "checks": [
        {"type": "command", "command": f"touch {marker}"}]}))
    message = ("argument\\(s\\) must not be null: no_commands; "
               "omit optional arguments instead" if bad is None
               else "no_commands must be a boolean")
    with pytest.raises(ValueError, match=message):
        mcp._call("showproof_fix", {"claim_path": str(claim_path),
                                    "no_commands": bad})
    assert not marker.exists()


@pytest.mark.parametrize("bad", ["true", "false", 1, 0, None, []])
def test_no_commands_must_be_strict_bool(bad):
    claim = {"task": "x", "checks": [
        {"type": "file", "path": "README.md"}]}
    message = ("argument\\(s\\) must not be null: no_commands; "
               "omit optional arguments instead" if bad is None
               else "no_commands must be a boolean")
    with pytest.raises(ValueError, match=message):
        mcp._call("showproof_check",
                  {"claim": claim, "no_commands": bad})


# --------------------------------------------------------- MCP engine path

def test_mcp_no_commands_blocks_command_and_chromium(tmp_path):
    marker = tmp_path / "PWNED"
    payload = mcp._call("showproof_check", {
        "claim": _mixed_claim(tmp_path, marker), "no_commands": True})
    assert payload["verdict"] == "FAIL"
    assert payload["no_commands"] is True
    by_type = {c["type"]: c for c in payload["checks"]}
    assert by_type["file"]["status"] == "pass"  # other checks still run
    for ctype in ("command", "screenshot"):
        check = by_type[ctype]
        assert check["status"] == "fail", check
        assert "blocked by --no-commands" in check["detail"]
        assert check["evidence"]["executed"] is False
        assert check["evidence"]["blocked"] is True
        assert check["evidence"]["blocked_by"] == "--no-commands"
    assert not marker.exists(), "claim-supplied executable ran via MCP!"


def test_mcp_no_commands_claim_path(tmp_path):
    marker = tmp_path / "PWNED"
    claim_path = tmp_path / "claim.json"
    claim_path.write_text(json.dumps(
        _mixed_claim(tmp_path, marker)))
    payload = mcp._call("showproof_check", {
        "claim_path": str(claim_path), "no_commands": True})
    assert payload["verdict"] == "FAIL"
    assert payload["no_commands"] is True
    assert not marker.exists()


def test_mcp_no_commands_without_executables_passes(tmp_path):
    (tmp_path / "out.txt").write_text("real output here\n")
    payload = mcp._call("showproof_check", {
        "claim": {"task": "x", "checks": [
            {"type": "file", "path": str(tmp_path / "out.txt"),
             "contains": "real output"}]},
        "no_commands": True})
    assert payload["verdict"] == "PASS"
    assert payload["no_commands"] is True


def test_mcp_default_still_executes_command(tmp_path):
    # Control: without the arg the same command really runs, so the
    # blocked tests above prove the gate, not a broken claim.
    marker = tmp_path / "RAN"
    payload = mcp._call("showproof_check", {
        "claim": {"task": "x", "checks": [
            {"type": "command", "command": f"touch {marker}"}]}})
    assert payload["verdict"] == "PASS"
    assert payload["no_commands"] is False
    assert marker.exists()


def test_mcp_fix_no_commands_blocks_before_and_after(tmp_path):
    # Proof the advertised fix gate is enforced, not decorative:
    # fix normally executes command checks twice (before + after).
    marker = tmp_path / "PWNED"
    claim_path = tmp_path / "claim.json"
    claim_path.write_text(json.dumps(
        _mixed_claim(tmp_path, marker)))
    payload = mcp._call("showproof_fix", {
        "claim_path": str(claim_path), "no_commands": True})
    assert payload["no_commands"] is True
    assert payload["verdict"] == "FAIL"
    for phase in ("before", "after"):
        assert payload[phase]["verdict"] == "FAIL", payload[phase]
        by_type = {c["type"]: c for c in payload[phase]["checks"]}
        assert by_type["file"]["passed"] is True
        for ctype in ("command", "screenshot"):
            check = by_type[ctype]
            assert check["passed"] is False, check
            assert any("blocked by --no-commands" in failure
                       for failure in check["failures"]), check
            assert check["evidence"]["executed"] is False
            assert check["evidence"]["blocked"] is True
    assert any("blocked by --no-commands safe mode" in entry["reason"]
               for entry in payload["unfixable"])
    assert not marker.exists(), "claim-supplied executable ran via fix!"
    # Control: the same fix without safe mode really runs the
    # command, so the block above is the gate, not a broken claim.
    control_path = tmp_path / "control.json"
    control_path.write_text(json.dumps({"task": "x", "checks": [
        {"type": "command", "command": f"touch {marker}"}]}))
    control = mcp._call("showproof_fix",
                        {"claim_path": str(control_path)})
    assert control["verdict"] == "PASS"
    assert control["no_commands"] is False
    assert marker.exists()


def test_mcp_no_commands_with_jobs_and_bundle(tmp_path):
    marker = tmp_path / "PWNED"
    payload = mcp._call("showproof_check", {
        "claim": _mixed_claim(tmp_path, marker), "no_commands": True,
        "jobs": 3, "outdir": str(tmp_path / "bundle")})
    assert payload["verdict"] == "FAIL"
    assert payload["no_commands"] is True
    assert not marker.exists()


# ------------------------------------------------------ builtin fallback

def test_builtin_fallback_honours_no_commands(tmp_path):
    marker = tmp_path / "PWNED"
    payload = mcp._builtin_verify(
        _mixed_claim(tmp_path, marker), no_commands=True)
    assert payload["verdict"] == "FAIL"
    assert payload["no_commands"] is True
    by_type = {c["type"]: c for c in payload["checks"]}
    assert by_type["file"]["pass"] is True
    for ctype in ("command", "screenshot"):
        assert by_type[ctype]["pass"] is False
        assert "blocked by --no-commands" in by_type[ctype]["detail"]
    assert not marker.exists(), "fallback executed in safe mode!"


def test_fallback_plumbing_passes_no_commands(tmp_path):
    # Engine unavailable -> _call must forward no_commands to the
    # builtin verifier, not drop it on the floor.
    marker = tmp_path / "PWNED"
    with mock.patch.object(
            mcp, "_engine_verify",
            side_effect=mcp._EngineUnavailable("gone")):
        payload = mcp._call("showproof_check", {
            "claim": _mixed_claim(tmp_path, marker),
            "no_commands": True})
    assert payload["verdict"] == "FAIL"
    assert payload["verifier"] == "builtin-fallback"
    assert not marker.exists()


# ------------------------------------------------------------ protocol

def test_protocol_no_commands_end_to_end(tmp_path):
    marker = tmp_path / "PWNED"
    lines = [
        json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}),
        json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                    "params": {"name": "showproof_check", "arguments": {
                        "claim": _mixed_claim(tmp_path, marker),
                        "no_commands": True}}}),
        json.dumps({"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                    "params": {"name": "showproof_check", "arguments": {
                        "claim": _mixed_claim(tmp_path, marker),
                        "no_commands": "yes"}}}),
    ]
    proc = subprocess.run(
        [sys.executable, "-m", "showproof.mcp"],
        input="\n".join(lines) + "\n", capture_output=True, text=True,
        timeout=60, env=ENV, cwd=ROOT)
    assert proc.returncode == 0, proc.stderr
    got = {r["id"]: r for r in
           (json.loads(line) for line in proc.stdout.splitlines()
            if line.strip())}
    check_tool = [t for t in got[1]["result"]["tools"]
                  if t["name"] == "showproof_check"][0]
    assert "no_commands" in \
        check_tool["inputSchema"]["properties"]
    result = got[2]["result"]
    assert result["isError"] is True
    assert result["structuredContent"]["verdict"] == "FAIL"
    assert result["structuredContent"]["no_commands"] is True
    assert got[3]["result"]["isError"] is True
    assert "no_commands must be a boolean" in \
        got[3]["result"]["content"][0]["text"]
    assert not marker.exists()


# --------------------------------------------------------------- dry-run

def _dry_claim(tmp_path, marker):
    claim = _mixed_claim(tmp_path, marker)
    # A screenshot WITHOUT chromium_path must not be flagged.
    claim["checks"].append(
        {"type": "screenshot", "path": "existing.png"})
    path = tmp_path / "claim.json"
    path.write_text(json.dumps(claim))
    return str(path)


def test_dry_run_no_commands_flags_chromium_screenshot(tmp_path):
    marker = tmp_path / "PWNED"
    claim_path = _dry_claim(tmp_path, marker)
    proc = _cli(["check", claim_path, "--dry-run", "--no-commands",
                 "--json"], str(tmp_path))
    assert proc.returncode == 0, proc.stdout + proc.stderr
    payload = json.loads(proc.stdout)
    assert payload["dry_run"] is True
    assert payload["executed"] is False
    assert payload["verdict"] is None
    assert payload["no_commands"] is True
    blocked = [c["type"] for c in payload["checks"]
               if c["blocked_by_no_commands"]]
    assert blocked == ["command", "screenshot"], payload["checks"]
    # The plain screenshot (last check) is not blocked.
    assert payload["checks"][-1]["blocked_by_no_commands"] is False
    assert not marker.exists(), "dry-run executed something!"


def test_dry_run_no_commands_text_names_chromium(tmp_path):
    marker = tmp_path / "PWNED"
    claim_path = _dry_claim(tmp_path, marker)
    proc = _cli(["check", claim_path, "--dry-run", "--no-commands"],
                str(tmp_path))
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "blocked by --no-commands: this command check" in proc.stdout
    assert ("blocked by --no-commands: this screenshot check names a "
            "chromium_path executable") in proc.stdout
    assert not marker.exists()


def test_dry_run_without_no_commands_flags_nothing(tmp_path):
    marker = tmp_path / "PWNED"
    claim_path = _dry_claim(tmp_path, marker)
    proc = _cli(["check", claim_path, "--dry-run", "--json"],
                str(tmp_path))
    assert proc.returncode == 0, proc.stdout + proc.stderr
    payload = json.loads(proc.stdout)
    assert payload["no_commands"] is False
    assert not any(c["blocked_by_no_commands"]
                   for c in payload["checks"])
    assert not marker.exists()


def test_dry_run_no_commands_nothing_to_block(tmp_path):
    (tmp_path / "out.txt").write_text("real output here\n")
    claim_path = tmp_path / "claim.json"
    claim_path.write_text(json.dumps({"task": "x", "checks": [
        {"type": "file", "path": "out.txt", "contains": "real output"},
        {"type": "screenshot", "path": "existing.png"}]}))
    proc = _cli(["check", str(claim_path), "--dry-run", "--no-commands"],
                str(tmp_path))
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "no command or chromium_path screenshot checks to block" \
        in proc.stdout
    assert "blocked by --no-commands: this" not in proc.stdout
