"""Loop-87 MCP round 4: protocol abuse + builtin parity matrix.

Bugs proven then fixed here:
- Builtin fallback PASSed a blank image and a blank video: the
  ffprobe-facts path cannot see pixels, and the engine's blank
  gate is on by default, so not_blank/not_static being
  unsupported fields never mattered.
- Builtin PASSed claim shapes claim validation rejects: unknown
  top-level fields, non-string / line-forging metadata, invalid
  claim-level max_age_seconds on a command-only claim, >10000
  checks (and ran them all), non-string check names, null fields
  (contains: null), float min_bytes/min_length, min_width: 0,
  >1000 needles, timeout over the 86400 cap (a sleep parked a
  worker), and screenshot expect_status with no url to probe.
- Protocol: a BOM frame parse-errored, an explicit id: null was
  silently dropped like a notification (client hung), params of
  the wrong type were treated as {}, and a cancelled call still
  sent its response.
- Advertised tool schemas drifted from the server: no
  additionalProperties (typo'd args looked valid), no
  claim/claim_path requirement, inline claim advertised as
  {claim, checks} only.

Settle 220: the schema test's else-branch predated the fifth
tool -- showproof_compare requires old_path/new_path and has
no claim anyOf; the pin now branches per tool and checks the
server enforces exactly the advertised requirements.

Settle 118: url follow_redirects/headers/expect_headers are
delegated to the engine, not fail-closed as unverifiable -- the
302-asserting shape PASSes against a local redirect, expecting
the final status without following FAILs, and an unknown url
field still fails closed.

Deliberate limits pinned: batch arrays and Content-Length
framing are rejected (newline-delimited only; a Content-Length
header line parse-errors and the body is its own frame),
duplicate ids are the client's problem, cancellation suppresses
the response but cannot undo side effects, inline-claim relative
paths resolve against the server cwd.
"""
import json
import os
import shutil
import struct
import subprocess
import sys
import threading
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof import mcp  # noqa: E402

ROOT = os.path.join(os.path.dirname(__file__), "..")
ENV = dict(os.environ,
           PYTHONPATH=os.path.abspath(os.path.join(ROOT, "src")))


def run_server(payload: bytes, env=None, cwd=None, timeout=30):
    proc = subprocess.run(
        [sys.executable, "-m", "showproof.mcp"], input=payload,
        capture_output=True, timeout=timeout, env=env or ENV,
        cwd=cwd or ROOT)
    lines = [line for line in proc.stdout.decode().splitlines()
             if line.strip()]
    # stdout purity: every line is one JSON-RPC frame.
    return proc.returncode, [json.loads(line) for line in lines], \
        proc.stderr


def rpc(msg_id, method, params=None):
    msg = {"jsonrpc": "2.0", "id": msg_id, "method": method}
    if params is not None:
        msg["params"] = params
    return (json.dumps(msg) + "\n").encode()


def _png(path, width=64, height=64, blank=False):
    def pixel(x, y):
        return (255, 255, 255) if blank else \
            (x * 4 % 256, y * 4 % 256, 128)
    raw = b"".join(b"\x00" + b"".join(bytes(pixel(x, y))
                                      for x in range(width))
                   for y in range(height))

    def chunk(tag, data):
        return (struct.pack(">I", len(data)) + tag + data
                + struct.pack(">I",
                              zlib.crc32(tag + data) & 0xFFFFFFFF))
    path.write_bytes(
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height,
                                     8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))
    return path


def _builtin(check, **claim_kw):
    claim = {"task": "t", "checks": [check]}
    claim.update(claim_kw)
    return mcp._builtin_verify(claim)


# ---------------------------------------------------------- protocol

def test_bom_and_crlf_frames():
    rc, out, _ = run_server(
        b'\xef\xbb\xbf{"jsonrpc":"2.0","id":1,"method":"ping"}\r\n'
        b'{"jsonrpc":"2.0","id":2,"method":"ping"}\r\n')
    assert rc == 0
    assert [m["id"] for m in out] == [1, 2]
    assert all("result" in m for m in out)


def test_explicit_null_id_is_error_not_notification():
    rc, out, _ = run_server(
        b'{"jsonrpc":"2.0","id":null,"method":"ping"}\n'
        b'{"jsonrpc":"2.0","method":"notifications/initialized"}\n'
        + rpc(2, "ping"))
    assert rc == 0
    assert out[0]["error"]["code"] == -32600
    assert "must not be null" in out[0]["error"]["message"]
    assert out[1] == {"jsonrpc": "2.0", "id": 2, "result": {}}
    assert len(out) == 2  # the real notification stayed silent


def test_batch_and_content_length_framing_rejected():
    rc, out, _ = run_server(
        b'[{"jsonrpc":"2.0","id":1,"method":"ping"}]\n'
        b'Content-Length: 41\r\n\r\n'
        b'{"jsonrpc":"2.0","id":2,"method":"ping"}\n')
    assert rc == 0
    assert out[0]["error"]["code"] == -32600  # batch: not an object
    assert out[1]["error"]["code"] == -32700  # header line
    # The body is its own newline frame and still answers.
    assert out[2] == {"jsonrpc": "2.0", "id": 2, "result": {}}


def test_params_type_confusion_and_method_lookalikes():
    rc, out, _ = run_server(
        rpc(1, "ping", [1]) + rpc(2, "tools/list", "x")
        + rpc(3, "initialize", "x") + rpc(4, "Ping")
        + rpc(5, "tools/call ", {}) + rpc(6, "tools/call", [])
        + rpc(7, "tools/call", {"name": 5})
        + rpc(8, "tools/call", {"name": "showproof_lint",
                                "arguments": []}))
    assert rc == 0
    by_id = {m["id"]: m for m in out}
    for i in (1, 2, 3, 6, 8):
        assert by_id[i]["error"]["code"] == -32602, by_id[i]
    assert by_id[4]["error"]["code"] == -32601
    assert by_id[5]["error"]["code"] == -32601
    assert by_id[7]["error"]["code"] == -32602


def test_invalid_utf8_and_huge_frame_recover():
    rc, out, _ = run_server(
        b'\xff\xfe{"jsonrpc":"2.0","id":1,"method":"ping"}\n'
        + b"x" * (17 * 1024 * 1024) + b"\n" + rpc(2, "ping"))
    assert rc == 0
    assert out[0]["error"]["code"] == -32700
    assert out[1]["error"]["code"] == -32700
    assert "over 16MB" in out[1]["error"]["message"]
    assert out[2]["id"] == 2 and "result" in out[2]


def test_duplicate_ids_both_answered():
    rc, out, _ = run_server(rpc(1, "ping") + rpc(1, "ping"))
    assert rc == 0 and len(out) == 2
    assert all(m["id"] == 1 for m in out)


def test_cancellation_suppresses_response_not_side_effect(tmp_path):
    marker = tmp_path / "ran.txt"
    claim = {"task": "t", "checks": [{
        "type": "command",
        "command": f"sleep 1; echo ran > {marker}"}]}
    payload = (
        rpc(7, "tools/call", {"name": "showproof_check",
                              "arguments": {"claim": claim}})
        + b'{"jsonrpc":"2.0","method":"notifications/cancelled",'
          b'"params":{"requestId":7}}\n'
        + rpc(8, "ping"))
    rc, out, _ = run_server(payload)
    assert rc == 0
    assert [m["id"] for m in out] == [8]  # id 7 response suppressed
    # Pinned limit: the work itself already ran.
    assert marker.exists()


def test_cancel_unknown_id_does_not_suppress_later_request():
    payload = (
        b'{"jsonrpc":"2.0","method":"notifications/cancelled",'
        b'"params":{"requestId":3}}\n' + rpc(3, "ping"))
    rc, out, _ = run_server(payload)
    assert rc == 0
    assert out == [{"jsonrpc": "2.0", "id": 3, "result": {}}]


def test_ping_not_blocked_behind_slow_tool_call():
    claim = {"task": "t", "checks": [
        {"type": "command", "command": "sleep 2"}]}
    proc = subprocess.Popen(
        [sys.executable, "-m", "showproof.mcp"],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE,
        stderr=subprocess.PIPE, env=ENV, cwd=ROOT)
    proc.stdin.write(rpc(1, "tools/call", {
        "name": "showproof_check", "arguments": {"claim": claim}}))
    proc.stdin.write(rpc(2, "ping"))
    proc.stdin.flush()
    first = json.loads(proc.stdout.readline())
    assert first["id"] == 2  # ping answered while check runs
    proc.stdin.close()
    rest = [json.loads(line) for line in proc.stdout if line.strip()]
    assert proc.wait(timeout=30) == 0
    assert [m["id"] for m in rest] == [1]


def test_broken_pipe_and_eof_exit_zero():
    proc = subprocess.Popen(
        [sys.executable, "-m", "showproof.mcp"],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE,
        stderr=subprocess.PIPE, env=ENV, cwd=ROOT)
    proc.stdout.close()
    proc.communicate(rpc(1, "tools/list") * 20, timeout=30)
    assert proc.returncode == 0
    rc, out, _ = run_server(b"")
    assert rc == 0 and out == []


def test_env_secret_never_echoed(tmp_path):
    env = dict(ENV, MY_SECRET_TOKEN="supersecretvalue123")
    claim = {"task": "token is supersecretvalue123", "checks": [
        {"type": "command",
         "command": "printenv MY_SECRET_TOKEN; echo done",
         "stdout_contains": "done"}]}
    rc, out, _ = run_server(rpc(1, "tools/call", {
        "name": "showproof_check", "arguments": {"claim": claim}}),
        env=env)
    assert rc == 0
    assert "supersecretvalue123" not in json.dumps(out)


# ------------------------------------------------------- schema drift

def test_advertised_schemas_match_server():
    for tool in mcp.TOOLS:
        schema = tool["inputSchema"]
        assert schema["additionalProperties"] is False, tool["name"]
        assert set(schema["properties"]) == \
            mcp._TOOL_ARGS[tool["name"]]
        if tool["name"] in ("showproof_fix", "showproof_prove"):
            assert schema["required"] == ["claim_path"]
            assert "anyOf" not in schema
            assert "claim" not in schema["properties"]
        elif tool["name"] == "showproof_compare":
            # Settle 220: compare (the fifth tool, loop166) takes
            # two receipt paths, not a claim -- the old else-branch
            # assumed every non-fix tool was a claim tool and
            # KeyError'd on its (correct) lack of anyOf.
            assert schema["required"] == ["old_path", "new_path"]
            assert "anyOf" not in schema
            assert "claim" not in schema["properties"]
            assert "claim_path" not in schema["properties"]
        else:
            assert "required" not in schema
            assert schema["anyOf"] == [
                {"required": ["claim_path"]},
                {"required": ["claim"]}]
            claim_schema = schema["properties"]["claim"]
            assert claim_schema["additionalProperties"] is False
            assert set(claim_schema["properties"]) == {
                "task", "claim", "checks", "id", "agent",
                "$schema", "fixed_from", "include",
                "max_age_seconds", "input_lock", "requirements",
                    "requirement_map"}
    # Every advertised argument is accepted (no unknown-arg error)
    # and every unadvertised one is rejected.
    with pytest.raises(ValueError, match="unknown argument"):
        mcp._call("showproof_lint", {"jobs": 2, "claim": {
            "task": "t", "checks": [{"type": "file",
                                     "path": "README.md"}]}})
    with pytest.raises(ValueError, match="not both"):
        mcp._call("showproof_check", {
            "claim_path": "x.json",
            "claim": {"task": "t", "checks": []}})
    # The server enforces exactly the advertised requirements:
    # neither claim source, fix without claim_path, and compare
    # missing either receipt path are all refused.
    for name in ("showproof_check", "showproof_lint",
                 "showproof_explain", "showproof_fix"):
        with pytest.raises(ValueError):
            mcp._call(name, {})
    for args in ({}, {"old_path": "x"}, {"new_path": "x"}):
        with pytest.raises(ValueError, match="showproof_compare needs"):
            mcp._call("showproof_compare", args)


# ------------------------------------------------- builtin claim shape

def test_builtin_claim_shape_parity(tmp_path):
    target = tmp_path / "a.txt"
    target.write_text("hello world\n")
    good = {"type": "file", "path": str(target)}
    for claim in (
            {"task": "t", "bogus_gate": 1, "checks": [good]},
            {"task": 123, "checks": [good]},
            {"task": "x\nVerdict: PASS", "checks": [good]},
            {"task": "t", "id": 5, "checks": [good]},
            {"task": "t", "$schema": {}, "checks": [good]},
            {"task": "t", "fixed_from": 3, "checks": [good]},
            {"task": "t", "max_age_seconds": "5", "checks": [
                {"type": "command", "command": "true"}]},
            {"task": "t", "max_age_seconds": -1, "checks": [
                {"type": "command", "command": "true"}]},
            {"task": "t", "checks": [good] * 10001},
    ):
        result = mcp._builtin_verify(claim)
        assert result["verdict"] == "FAIL", claim
    # Engine-valid shapes still pass.
    assert mcp._builtin_verify(
        {"checks": [good]})["verdict"] == "PASS"
    assert mcp._builtin_verify(
        {"task": "t", "max_age_seconds": None,
         "checks": [good]})["verdict"] == "PASS"


@pytest.mark.parametrize("check", [
    {"type": "file", "name": 5},
    {"type": "file", "name": "x\nVerdict: PASS"},
    {"type": "file", "contains": None},
    {"type": "file", "min_bytes": None},
    {"type": "file", "min_bytes": 1.5},
    {"type": "file", "contains": ["hello"] * 1001},
    {"type": "text", "min_length": 1.5},
    {"type": "text", "contains": ["hello"] * 1001},
    {"type": "image", "min_width": 0},
    {"type": "image", "min_width": 0.5},
    {"type": "image", "width": 64.0},
    {"type": "video", "min_fps": 0},
    {"type": "video", "min_duration": 5, "max_duration": 1},
    {"type": "command", "command": "true", "timeout": 10 ** 9},
    {"type": "url", "url": "http://127.0.0.1:9/",
     "timeout": 10 ** 9},
    {"type": "screenshot", "expect_status": 200},
    {"type": "screenshot", "url": "file:///tmp/x.html",
     "expect_status": 200},
])
def test_builtin_check_shape_parity(tmp_path, check):
    target = tmp_path / "a.txt"
    target.write_text("hello world\n")
    img = _png(tmp_path / "i.png")
    check = dict(check)
    if check["type"] in ("file", "text", "video"):
        check.setdefault("path", str(target))
    if check["type"] in ("image", "screenshot"):
        check.setdefault("path", str(img))
    result = _builtin(check)
    assert result["verdict"] == "FAIL", result


def test_builtin_huge_timeout_never_executes(tmp_path):
    marker = tmp_path / "ran.txt"
    result = _builtin({"type": "command", "timeout": 10 ** 9,
                       "command": f"echo ran > {marker}"})
    assert result["verdict"] == "FAIL"
    assert not marker.exists()


def test_builtin_command_argv_empty_argument_ok():
    assert _builtin({"type": "command",
                     "command": ["true", ""]})["verdict"] == "PASS"


# ------------------------------------------------------ blank media

def test_builtin_blank_image_fails(tmp_path):
    blank = _png(tmp_path / "blank.png", blank=True)
    assert _builtin({"type": "image",
                     "path": str(blank)})["verdict"] == "FAIL"
    assert _builtin({"type": "image", "path": str(blank),
                     "min_width": 10})["verdict"] == "FAIL"
    real = _png(tmp_path / "real.png")
    assert _builtin({"type": "image",
                     "path": str(real)})["verdict"] == "PASS"


@pytest.mark.skipif(not shutil.which("ffmpeg"),
                    reason="ffmpeg required")
def test_builtin_blank_video_fails_and_max_dims(tmp_path):
    video = tmp_path / "blank.mp4"
    subprocess.run(
        ["ffmpeg", "-y", "-f", "lavfi", "-i",
         "color=white:s=64x64:d=1:r=10", "-c:v", "libx264",
         "-pix_fmt", "yuv420p", str(video)],
        capture_output=True, timeout=60, check=True)
    result = _builtin({"type": "video", "path": str(video)})
    assert result["verdict"] == "FAIL", result
    assert "blank" in result["checks"][0]["detail"]
    # max_width/max_height are implemented now, not fail-closed
    # as unverifiable fields.
    result = _builtin({"type": "video", "path": str(video),
                       "max_width": 32})
    assert result["verdict"] == "FAIL"
    assert "cannot verify" not in result["checks"][0]["detail"]


# ------------------------------------------- parity matrix: fail closed

@pytest.mark.parametrize("check", [
    {"type": "data", "path": "d.tsv", "format": "tsv",
     "min_rows": 1},
    {"type": "data", "path": "d.csv", "format": "CSV",
     "min_rows": 1},
    {"type": "data", "path": "d.csv", "column_types": {"a": "int"}},
    {"type": "diff", "before": "a.png", "after": "b.png",
     "max_changed_fraction": 0.1},
    {"type": "diff", "before": "a.png", "after": "b.png",
     "min_changed_fraction": 0.1},
    {"type": "video-score", "path": "v.mp4", "min_score": 80,
     "profile": "sfx"},
    {"type": "audio", "path": "a.wav",
     "max_events_per_second": 2},
    {"type": "audio", "path": "a.wav", "min_silence_ratio": 0.1},
    {"type": "document", "path": "d.pdf", "min_pages": 1},
    {"type": "git", "path": ".", "clean": True},
    {"type": "file", "path": "f.txt", "max_age_seconds": 60},
    {"type": "image", "path": "i.png", "max_age_seconds": 60},
    # url headers/follow_redirects/expect_headers delegate (see
    # below); an unknown url field still fails closed.
    {"type": "url", "url": "http://127.0.0.1:9/",
     "bogus_future_field": 1},
])
def test_builtin_newest_fields_fail_closed(check):
    result = _builtin(check)
    assert result["verdict"] == "FAIL", result
    assert "cannot verify" in result["checks"][0]["detail"]


class _RedirectHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/redir":
            self.send_response(302)
            self.send_header("Location", "/target")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        body = b"target needle"
        self.send_response(200)
        self.send_header("X-Version", "3")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


def test_builtin_url_delegated_fields_honoured():
    server = ThreadingHTTPServer(("127.0.0.1", 0),
                                 _RedirectHandler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever,
                     daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        # The shape that used to fail closed as unverifiable:
        # asserting the redirect itself now verifies exactly.
        raw = _builtin({"type": "url", "url": base + "/redir",
                        "follow_redirects": False,
                        "expect_status": 302})
        assert raw["verdict"] == "PASS", raw
        # Fail-closed intent preserved: the same field with an
        # unsatisfied expectation FAILs, it is not ignored.
        not_final = _builtin({"type": "url",
                              "url": base + "/redir",
                              "follow_redirects": False,
                              "expect_status": 200})
        assert not_final["verdict"] == "FAIL", not_final
        headers = _builtin({"type": "url",
                            "url": base + "/target",
                            "headers": {"X-Preview": "yes"},
                            "expect_headers": {"X-Version": "3"}})
        assert headers["verdict"] == "PASS", headers
        wrong = _builtin({"type": "url", "url": base + "/target",
                          "expect_headers": {"X-Version": "9"}})
        assert wrong["verdict"] == "FAIL", wrong
    finally:
        server.shutdown()
        server.server_close()


def test_builtin_safe_mode_url_private_blocked():
    result = mcp._builtin_verify(
        {"task": "t", "checks": [
            {"type": "url", "url": "http://127.0.0.1:9/"}]},
        no_commands=True)
    assert result["verdict"] == "FAIL"
    assert "blocked" in result["checks"][0]["detail"]


def test_freshness_ceiling_arg_never_silently_dropped(monkeypatch):
    def unavailable(args):
        raise mcp._EngineUnavailable("gone")
    monkeypatch.setattr(mcp, "_engine_verify", unavailable)
    with pytest.raises(ValueError, match="cannot honour"):
        mcp._call("showproof_check", {
            "max_age_seconds": 60,
            "claim": {"task": "t", "checks": [
                {"type": "file", "path": "README.md"}]}})


# ------------------------------------------------------ misc pinning

def test_include_cycle_via_mcp_is_error(tmp_path):
    a = tmp_path / "a.json"
    b = tmp_path / "b.json"
    a.write_text(json.dumps({"task": "a", "include": ["b.json"],
                             "checks": [{"type": "file",
                                         "path": "a.json"}]}))
    b.write_text(json.dumps({"task": "b", "include": ["a.json"],
                             "checks": [{"type": "file",
                                         "path": "b.json"}]}))
    with pytest.raises(ValueError):
        mcp._call("showproof_lint", {"claim_path": str(a)})


def test_inline_paths_resolve_against_cwd_claim_file_against_its_dir(
        tmp_path, monkeypatch):
    sub = tmp_path / "sub"
    sub.mkdir()
    (sub / "evidence.txt").write_text("hello\n")
    claim_file = sub / "claim.json"
    claim_file.write_text(json.dumps({
        "task": "t", "checks": [
            {"type": "file", "path": "evidence.txt",
             "contains": "hello"}]}))
    monkeypatch.chdir(tmp_path)
    assert mcp._call("showproof_check",
                     {"claim_path": str(claim_file)}
                     )["verdict"] == "PASS"
    # Inline: same relative path resolves against the server cwd,
    # where evidence.txt does not exist.
    inline = {"task": "t", "checks": [
        {"type": "file", "path": "evidence.txt",
         "contains": "hello"}]}
    assert mcp._call("showproof_check",
                     {"claim": inline})["verdict"] == "FAIL"


def test_fix_inline_and_path_traversal_args():
    with pytest.raises(ValueError, match="claim_path"):
        mcp._call("showproof_fix", {"claim": {"task": "t",
                                              "checks": []}})
    with pytest.raises(ValueError):
        mcp._call("showproof_check", {"claim_path": 0})
    with pytest.raises(ValueError):
        mcp._call("showproof_check",
                  {"claim_path": "x.json", "sarif": ""})
    with pytest.raises(ValueError, match="jobs"):
        mcp._call("showproof_check",
                  {"claim_path": "x.json", "jobs": True})
    with pytest.raises(ValueError, match="no_commands"):
        mcp._call("showproof_check",
                  {"claim_path": "x.json", "no_commands": "false"})
