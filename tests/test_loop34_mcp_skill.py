"""Loop-34 MCP round 3 + skill fresh-eyes.

Bug proven then fixed here: `showproof_fix` had no safe mode at
all. `showproof_check` takes `no_commands: true` for untrusted
claims, but fix ran the claim's command checks twice (before and
after) and rejected `no_commands` as an unknown argument -- an
agent that carefully safe-moded the check could still execute an
untrusted claim by asking for a repair. CLI `fix` had the same
hole (no `--no-commands`). Both now block command / chromium_path
screenshot / screenshot url+path checks in both verdicts while
media repair still writes new `.fixed` files.

Drift fixed alongside: MCP check lacked the CLI's SARIF/JUnit
writers and `--max-age-seconds` override; MCP fix lacked `jobs`;
the jobs schema had no maximum (implementation caps at 64); the
fix description claimed already-PASS claims are a no-op (the
dead-air scan contradicts that) and flat -14 LUFS. The skill
never warned that fix executes command checks, never named the
MCP safe-mode argument, and gave no guidance for picking the
`api` template/checks.
"""
import json
import math
import os
import struct
import subprocess
import sys
import time
import wave
from unittest import mock

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof import mcp  # noqa: E402
from showproof.claim import CHECK_TYPES  # noqa: E402

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


def _write_claim(tmp_path, checks, name="claim.json"):
    path = tmp_path / name
    path.write_text(json.dumps({"task": "probe", "checks": checks}))
    return path


def _quiet_wav(path, seconds=2.0, rate=44100):
    """Sine at about -40 LUFS: fails a -20..-10 loudness window."""
    frames = b"".join(
        struct.pack("<h", int(300 * math.sin(2 * math.pi * 440 * i / rate)))
        for i in range(int(seconds * rate)))
    with wave.open(str(path), "wb") as fh:
        fh.setnchannels(1)
        fh.setsampwidth(2)
        fh.setframerate(rate)
        fh.writeframes(frames)


# ---------------------------------------------------- fix safe mode

def test_mcp_fix_no_commands_never_executes(tmp_path):
    claim = _write_claim(tmp_path, [
        {"type": "command", "command": "touch PWNED"},
        {"type": "file", "path": "missing.bin", "min_bytes": 1},
    ])
    payload = mcp._call("showproof_fix", {
        "claim_path": str(claim), "no_commands": True})
    assert not (tmp_path / "PWNED").exists()
    assert payload["no_commands"] is True
    assert payload["before"]["verdict"] == "FAIL"
    assert payload["after"]["verdict"] == "FAIL"
    blocked = [c for c in payload["before"]["checks"]
               if c["type"] == "command"][0]
    assert blocked["passed"] is False
    assert any("blocked by --no-commands" in f
               for f in blocked["failures"])
    reasons = " ".join(u["reason"] for u in payload["unfixable"])
    assert "blocked by --no-commands" in reasons
    assert "only re-run fix without --no-commands" in reasons


@pytest.mark.skipif(not __import__("shutil").which("ffmpeg"),
                    reason="ffmpeg needed for audio loudnorm fix")
def test_mcp_fix_no_commands_repairs_media_but_cannot_pass(tmp_path):
    _quiet_wav(tmp_path / "tone.wav")
    claim = _write_claim(tmp_path, [
        {"type": "command", "command": "touch PWNED"},
        {"type": "audio", "path": "tone.wav",
         "min_lufs": -20, "max_lufs": -10},
    ])
    payload = mcp._call("showproof_fix", {
        "claim_path": str(claim), "no_commands": True})
    # Media repair still happened, original untouched...
    assert payload["changed"] is True
    assert (tmp_path / "tone.fixed.wav").is_file()
    # ...but the command never ran, in either verdict, so the
    # after verdict cannot PASS on an untrusted claim.
    assert not (tmp_path / "PWNED").exists()
    after = {c["type"]: c for c in payload["after"]["checks"]}
    assert after["audio"]["passed"] is True
    assert after["command"]["passed"] is False
    assert payload["after"]["verdict"] == "FAIL"


def test_cli_fix_no_commands_flag(tmp_path):
    claim = _write_claim(tmp_path, [
        {"type": "command", "command": "touch PWNED"},
        {"type": "file", "path": "missing.bin", "min_bytes": 1},
    ])
    env = dict(os.environ, PYTHONPATH=os.path.join(ROOT, "src"))
    proc = subprocess.run(
        [sys.executable, "-m", "showproof", "fix", str(claim),
         "--json", "--no-commands", "--no-history"],
        capture_output=True, text=True, timeout=120, env=env,
        cwd=str(tmp_path))
    assert proc.returncode == 1, proc.stderr
    assert not (tmp_path / "PWNED").exists()
    payload = json.loads(proc.stdout)
    assert payload["no_commands"] is True
    assert payload["after"]["verdict"] == "FAIL"


def test_fix_engine_without_safe_mode_refuses(tmp_path):
    """An engine that cannot honour no_commands must not run the
    claim unsafely just because the caller asked for safe mode."""
    claim = _write_claim(tmp_path, [
        {"type": "command", "command": "touch PWNED"}])
    called = []

    def old_fix_claim(claim_path, outdir=None):
        called.append(claim_path)
        return {"before": {"verdict": "PASS"},
                "after": {"verdict": "PASS"}}

    with mock.patch("showproof.fix.fix_claim", old_fix_claim):
        with pytest.raises(ValueError, match="no_commands"):
            mcp._call("showproof_fix", {
                "claim_path": str(claim), "no_commands": True})
    assert called == []
    assert not (tmp_path / "PWNED").exists()


# ------------------------------------------- MCP check CLI parity

def test_mcp_check_sarif_junit_max_age(tmp_path):
    evidence = tmp_path / "out.txt"
    evidence.write_text("real output here\n")
    old = time.time() - 3600
    os.utime(evidence, (old, old))
    claim = {"task": "t", "checks": [
        {"type": "file", "path": str(evidence), "min_bytes": 1}]}
    sarif = tmp_path / "r.sarif"
    junit = tmp_path / "r.xml"
    payload = mcp._call("showproof_check", {
        "claim": claim, "sarif": str(sarif), "junit": str(junit),
        "max_age_seconds": 60})
    assert payload["verdict"] == "FAIL"  # stale under the override
    assert payload["max_age_seconds"] == 60
    log = json.loads(sarif.read_text())
    results = log["runs"][0]["results"]
    assert results and results[0]["ruleId"] == "file"
    assert "<failure" in junit.read_text()
    # Without the override the same claim PASSes and SARIF clears.
    payload = mcp._call("showproof_check", {
        "claim": claim, "sarif": str(sarif)})
    assert payload["verdict"] == "PASS"
    assert json.loads(sarif.read_text())["runs"][0]["results"] == []


@pytest.mark.parametrize("name,args", [
    ("showproof_check", {"claim": {"checks": []},
                         "max_age_seconds": -1}),
    ("showproof_check", {"claim": {"checks": []},
                         "max_age_seconds": "60"}),
    ("showproof_check", {"claim": {"checks": []},
                         "max_age_seconds": True}),
    ("showproof_check", {"claim": {"checks": []}, "sarif": 123}),
    ("showproof_check", {"claim": {"checks": []}, "junit": ""}),
    ("showproof_fix", {"claim_path": "x.json",
                       "no_commands": "true"}),
    ("showproof_fix", {"claim_path": "x.json", "jobs": 65}),
])
def test_new_argument_types_validated(name, args):
    with pytest.raises(ValueError):
        mcp._call(name, args)


def test_builtin_fallback_refuses_to_drop_writers(tmp_path):
    evidence = tmp_path / "out.txt"
    evidence.write_text("real output here\n")
    claim = {"task": "t", "checks": [
        {"type": "file", "path": str(evidence), "min_bytes": 1}]}
    with mock.patch.object(
            mcp, "_engine_verify",
            side_effect=mcp._EngineUnavailable("gone")):
        with pytest.raises(ValueError, match="sarif"):
            mcp._call("showproof_check", {
                "claim": claim, "sarif": str(tmp_path / "r.sarif")})
        with pytest.raises(ValueError, match="max_age_seconds"):
            mcp._call("showproof_check", {
                "claim": claim, "max_age_seconds": 60})
        # Plain verify still falls back, fail-closed as before.
        payload = mcp._call("showproof_check", {"claim": claim})
        assert payload["verdict"] == "PASS"
        assert payload["verifier"] == "builtin-fallback"


# ------------------------------------------------- schema/skill pins

def test_tool_schemas_match_implementation():
    tools = {t["name"]: t for t in mcp.TOOLS}
    check = tools["showproof_check"]
    for ctype in CHECK_TYPES:
        assert ctype in check["description"], ctype
    props = check["inputSchema"]["properties"]
    assert {"sarif", "junit", "max_age_seconds",
            "no_commands"} <= set(props)
    assert props["jobs"]["maximum"] == 64
    fix = tools["showproof_fix"]
    fix_props = fix["inputSchema"]["properties"]
    assert {"no_commands", "jobs", "outdir"} <= set(fix_props)
    assert fix_props["jobs"]["maximum"] == 64
    assert "no_commands=true" in fix["description"]
    assert "Already-PASS claims are a no-op" not in fix["description"]


def test_skill_teaches_fix_safe_mode_and_api_template():
    # Skill split core + recipes; content pins read the bundle.
    skill = ""
    import glob as _glob
    for _f in [os.path.join(ROOT, "skills/showproof/SKILL.md")] + sorted(
            _glob.glob(os.path.join(ROOT, "skills/showproof/recipes/*.md"))):
        with open(_f, encoding="utf-8") as fh:
            skill += fh.read() + "\n"
    assert "fix claim.json --no-commands" in skill
    assert "`no_commands: true`" in skill
    assert "code|video|web|api|document|data" in skill
    assert "--template api" in skill
    assert "history.jsonl" in skill  # MCP history caveat lives here
