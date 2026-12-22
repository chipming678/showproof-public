"""Loop-12 MCP adversarial round 2.

Bugs proven then fixed here:
- Safe mode (`no_commands`) blocked command checks and
  chromium_path screenshots, but a screenshot `url`+`path` check
  still captured INTO a claim-chosen path: capture_url unlinks
  whatever file is there first, so an untrusted claim could
  delete/overwrite an arbitrary file without naming an executable.
- The builtin fallback verifier's command check inherited the
  server's stdin -- the MCP protocol channel -- so `cat` consumed
  JSON-RPC frames (and could PASS on their bytes).
- One invalid-UTF-8 frame killed the server under strict stdin
  decoding instead of returning a parse error.
- A payload whose top-level verdict said PASS while its after-fix
  verdict said FAIL produced isError=false; non-finite floats in
  a payload would emit bare NaN/Infinity, not JSON.
"""
import json
import os
import struct
import subprocess
import sys
import threading
import zlib
from unittest import mock

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof import mcp  # noqa: E402

ROOT = os.path.join(os.path.dirname(__file__), "..")
ENV = dict(os.environ,
           PYTHONPATH=os.path.abspath(os.path.join(ROOT, "src")))


def _png_bytes(width=1280, height=800):
    """A non-blank RGB gradient PNG (screenshot evidence).

    Defaults to the default claimed viewport (1280x800): a capture
    whose pixels are not the claimed viewport FAILS (loop16), and
    real Chromium honours --window-size, so the stand-in must too.
    Blocky 64px/32px bands keep a full-viewport PNG cheap to build
    and compress (a per-pixel gradient took ~5s per fixture).
    """
    raw = b""
    for y in range(height):
        green = (y // 32 * 32) % 256
        row = b"".join(bytes((block * 32 % 256, green, 128)) * 64
                       for block in range(width // 64 + 1))
        raw += b"\x00" + row[:width * 3]

    def chunk(tag, data):
        return (struct.pack(">I", len(data)) + tag + data
                + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr)
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


def _fake_chrome(tmp_path):
    """A 'system' Chromium stand-in: writes a real PNG capture."""
    png = tmp_path / "capture.png"
    png.write_bytes(_png_bytes())
    script = tmp_path / "fake-chrome"
    script.write_text(
        "#!/bin/sh\n"
        "for a in \"$@\"; do case \"$a\" in "
        f"--screenshot=*) cp {png} \"${{a#--screenshot=}}\";; "
        "esac; done\n")
    script.chmod(0o755)
    return script


def _shot_claim(tmp_path, victim=None):
    page = tmp_path / "page.html"
    page.write_text("<html><body>hi</body></html>")
    check = {"type": "screenshot", "url": f"file://{page}"}
    if victim is not None:
        check["path"] = str(victim)
    return {"task": "page looks right", "checks": [check]}


def run_server_bytes(payload: bytes, env=None, timeout=30):
    proc = subprocess.run(
        [sys.executable, "-m", "showproof.mcp"], input=payload,
        capture_output=True, timeout=timeout,
        env=env or ENV, cwd=ROOT)
    responses = [json.loads(line) for line in
                 proc.stdout.decode().splitlines() if line.strip()]
    return proc.returncode, responses, proc.stderr


def rpc(msg_id, method, params=None):
    msg = {"jsonrpc": "2.0", "id": msg_id, "method": method}
    if params is not None:
        msg["params"] = params
    return json.dumps(msg)


# --------------------------------------- safe-mode screenshot write

def test_no_commands_screenshot_url_path_cannot_overwrite(
        tmp_path, monkeypatch):
    monkeypatch.setenv("SHOWPROOF_CHROMIUM",
                       str(_fake_chrome(tmp_path)))
    # .png-named: a non-.png capture destination is now a claim
    # error before safe mode even gets to block it (loop 131).
    victim = tmp_path / "victim.png"
    victim.write_text("IMPORTANT\n")
    payload = mcp._call("showproof_check", {
        "no_commands": True, "claim": _shot_claim(tmp_path, victim)})
    assert payload["verdict"] == "FAIL"
    check = payload["checks"][0]
    assert "blocked by --no-commands" in check["detail"]
    assert check["evidence"]["blocked"] is True
    assert check["evidence"]["executed"] is False
    assert victim.read_text() == "IMPORTANT\n"


def test_screenshot_url_path_still_captures_without_safe_mode(
        tmp_path, monkeypatch):
    monkeypatch.setenv("SHOWPROOF_CHROMIUM",
                       str(_fake_chrome(tmp_path)))
    victim = tmp_path / "shot.png"
    victim.write_text("stale\n")
    payload = mcp._call("showproof_check",
                        {"claim": _shot_claim(tmp_path, victim)})
    assert payload["verdict"] == "PASS", payload["checks"][0]
    assert victim.read_bytes() == _png_bytes()


def test_no_commands_screenshot_url_without_path_blocked(
        tmp_path, monkeypatch):
    # Loop 79: safe mode blocks url capture itself, not just the
    # claim-chosen destination -- Chromium fetches subresources,
    # follows its own redirects and reads file:// urls in ways
    # safe mode cannot confine to public addresses, so even a
    # bundle-landing capture FAILs blocked without running.
    monkeypatch.setenv("SHOWPROOF_CHROMIUM",
                       str(_fake_chrome(tmp_path)))
    payload = mcp._call("showproof_check", {
        "no_commands": True, "claim": _shot_claim(tmp_path),
        "outdir": str(tmp_path / "bundle")})
    assert payload["verdict"] == "FAIL", payload["checks"][0]
    assert "blocked by --no-commands" in payload["checks"][0]["detail"]


def test_builtin_fallback_no_commands_screenshot_url_path_blocked(
        tmp_path, monkeypatch):
    monkeypatch.setenv("SHOWPROOF_CHROMIUM",
                       str(_fake_chrome(tmp_path)))
    victim = tmp_path / "victim.txt"
    victim.write_text("IMPORTANT\n")
    claim = _shot_claim(tmp_path, victim)
    result = mcp._builtin_verify(claim, no_commands=True)
    assert result["verdict"] == "FAIL"
    assert "blocked by --no-commands" in result["checks"][0]["detail"]
    assert victim.read_text() == "IMPORTANT\n"


def test_builtin_screenshot_delegate_receives_no_commands():
    seen = {}

    class _Result:
        passed = False
        evidence = {}
        failures = ["blocked"]

    def fake_run_check(check, **kwargs):
        seen.update(kwargs)
        return _Result()

    with mock.patch("showproof.checks.run_check", fake_run_check):
        ok, _ = mcp._check_screenshot(
            {"type": "screenshot", "url": "file:///x.html",
             "path": "/tmp/y.png"}, no_commands=True)
    assert ok is False
    assert seen == {"no_commands": True}


def test_dry_run_flags_screenshot_url_path_blocked(tmp_path):
    victim = tmp_path / "victim.png"
    claim = _shot_claim(tmp_path, victim)
    claim_path = tmp_path / "claim.json"
    claim_path.write_text(json.dumps(claim))
    proc = subprocess.run(
        [sys.executable, "-m", "showproof", "check", str(claim_path),
         "--dry-run", "--no-commands", "--json"],
        capture_output=True, text=True, env=ENV, timeout=60)
    assert proc.returncode == 0, proc.stderr
    payload = json.loads(proc.stdout)
    assert payload["checks"][0]["blocked_by_no_commands"] is True
    assert not victim.exists()


# ------------------------------------------------ protocol channel

def test_invalid_utf8_frame_is_parse_error_not_crash():
    env = dict(ENV, PYTHONIOENCODING="utf-8:strict")
    rc, responses, _ = run_server_bytes(
        b"\xff\xfe garbage\n"
        + (rpc(1, "ping") + "\n").encode(), env=env)
    assert rc == 0
    assert responses[0]["error"]["code"] == -32700
    assert responses[1] == {"jsonrpc": "2.0", "id": 1, "result": {}}


def test_builtin_command_check_cannot_read_protocol_stdin():
    code = ("from showproof.mcp import _builtin_verify;"
            "r=_builtin_verify({'task':'t','checks':["
            "{'type':'command','command':['cat'],"
            "'stdout_contains':'SECRET-FRAME'}]});"
            "print(r['verdict'])")
    proc = subprocess.run(
        [sys.executable, "-c", code], input=b"SECRET-FRAME\n",
        capture_output=True, env=ENV, timeout=30)
    assert proc.stdout == b"FAIL\n"


def test_engine_command_check_cannot_steal_next_frame(tmp_path):
    claim = {"task": "t", "checks": [
        {"type": "command", "command": ["cat"],
         "stdout_contains": "PINGSECRET"}]}
    lines = [
        rpc(1, "tools/call", {"name": "showproof_check",
                              "arguments": {"claim": claim}}),
        rpc("PINGSECRET", "ping"),
    ]
    rc, responses, _ = run_server_bytes(
        ("\n".join(lines) + "\n").encode())
    assert rc == 0
    by_id = {r["id"]: r for r in responses}
    result = by_id[1]["result"]
    assert result["isError"] is True
    assert result["structuredContent"]["verdict"] == "FAIL"
    assert by_id["PINGSECRET"]["result"] == {}


# --------------------------------------------------- result framing

def test_tool_result_contradictory_verdict_is_error():
    assert mcp._tool_result(
        {"verdict": "PASS", "after": {"verdict": "FAIL"}})["isError"]
    # A successful fix: before FAIL, after PASS is not an error.
    assert not mcp._tool_result(
        {"verdict": "PASS", "before": {"verdict": "FAIL"},
         "after": {"verdict": "PASS"}})["isError"]
    assert mcp._tool_result(
        {"after": {"verdict": "FAIL"}})["isError"]


def test_tool_result_nonfinite_floats_stay_strict_json():
    result = mcp._tool_result(
        {"verdict": "FAIL", "evidence": {"lufs": float("-inf"),
                                         "score": float("nan")}})
    frame = json.dumps({"result": result}, allow_nan=False)
    parsed = json.loads(
        frame, parse_constant=lambda c: (_ for _ in ()).throw(
            ValueError(c)))
    evidence = parsed["result"]["structuredContent"]["evidence"]
    assert evidence == {"lufs": "-inf", "score": "nan"}


# ------------------------------------------------------ happy path

def test_full_handshake_and_all_tools(tmp_path):
    evidence = tmp_path / "out.txt"
    evidence.write_text("real output here\n")
    claim = {"task": "output written", "checks": [
        {"type": "file", "path": str(evidence),
         "contains": "real output", "min_bytes": 5}]}
    lines = [
        rpc(0, "initialize", {"protocolVersion": "2025-06-18",
                              "capabilities": {},
                              "clientInfo": {"name": "test",
                                             "version": "0"}}),
        json.dumps({"jsonrpc": "2.0",
                    "method": "notifications/initialized"}),
        rpc(1, "tools/list"),
        rpc(2, "tools/call", {"name": "showproof_check",
                              "arguments": {"claim": claim}}),
        rpc(3, "tools/call", {"name": "showproof_lint",
                              "arguments": {"claim": claim}}),
        rpc(4, "tools/call", {"name": "showproof_explain",
                              "arguments": {"claim": claim}}),
    ]
    rc, responses, stderr = run_server_bytes(
        ("\n".join(lines) + "\n").encode())
    assert rc == 0, stderr
    by_id = {r["id"]: r for r in responses}
    assert by_id[0]["result"]["protocolVersion"] == "2025-06-18"
    assert by_id[0]["result"]["serverInfo"]["name"] == "showproof"
    names = [t["name"] for t in by_id[1]["result"]["tools"]]
    assert names == ["showproof_check", "showproof_prove", "showproof_fix",
                     "showproof_lint", "showproof_explain",
                     "showproof_compare"]
    check = by_id[2]["result"]
    assert check["isError"] is False
    assert check["structuredContent"]["verdict"] == "PASS"
    assert json.loads(check["content"][0]["text"])["verdict"] == "PASS"
    assert "warnings" in by_id[3]["result"]["structuredContent"]
    assert by_id[4]["result"]["structuredContent"]["checks"]


@pytest.mark.parametrize("name,args", [
    ("showproof_check", {"claim_path": 123}),
    ("showproof_check", {"claim_path": None, "claim": None}),
    ("showproof_check", {"claim": {"task": "t", "checks": [
        {"type": "file", "path": "/etc/hostname"}]}, "jobs": "2"}),
    ("showproof_check", {"claim": {"task": "t", "checks": [
        {"type": "file", "path": "/etc/hostname"}]},
        "no_commands": "true"}),
    ("showproof_check", {"claim": {"task": "t", "checks": "nope"}}),
    ("showproof_check", {"claim": {"task": 7, "checks": [
        {"type": "file", "path": "/etc/hostname"}]}}),
    ("showproof_fix", {"claim_path": ["x"]}),
    ("showproof_lint", {"claim": {"task": "t", "checks": [None]}}),
    ("showproof_explain", {"outdir": "/tmp/x"}),
])
def test_wrong_argument_types_never_pass(name, args):
    with pytest.raises(Exception):
        mcp._call(name, args)


def test_concurrent_same_outdir_receipt_stays_parseable(tmp_path):
    evidence = tmp_path / "a.txt"
    evidence.write_text("hello world hello\n")
    outdir = tmp_path / "bundle"
    errors = []

    def run(i):
        try:
            mcp._call("showproof_check", {
                "claim": {"task": f"t{i}", "checks": [
                    {"type": "file", "path": str(evidence),
                     "min_bytes": 1}]},
                "outdir": str(outdir)})
        except Exception as exc:  # noqa: BLE001
            errors.append(repr(exc))

    threads = [threading.Thread(target=run, args=(i,))
               for i in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    receipt = json.loads((outdir / "receipt.json").read_text())
    assert receipt["verdict"] == "PASS"
