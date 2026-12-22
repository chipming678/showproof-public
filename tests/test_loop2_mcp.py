"""Loop-2 adversarial tests for the MCP stdio server.

Protocol abuse (malformed JSON-RPC, duplicate keys, deep nesting,
huge messages, notification tool calls, bad ids/methods), argument
validation, inline-vs-path claims, the fix tool, lint/explain tools,
error codes, and concurrent calls (a slow check must not head-of-line
block ping). The server must answer or error -- never crash, never
hang silently, never execute a notification.
"""
import json
import os
import select
import subprocess
import sys
import types
from unittest import mock

import pytest

import showproof as _pkg
from showproof import mcp

ROOT = os.path.join(os.path.dirname(__file__), "..")
ENV = dict(os.environ, PYTHONPATH=os.path.abspath(os.path.join(ROOT, "src")))


def rpc(msg_id, method, params=None):
    msg = {"jsonrpc": "2.0", "id": msg_id, "method": method}
    if params is not None:
        msg["params"] = params
    return json.dumps(msg)


def call(msg_id, name, arguments):
    return rpc(msg_id, "tools/call", {"name": name, "arguments": arguments})


def run_server(lines, timeout=30):
    """Feed lines, close stdin (EOF), return (rc, [parsed responses])."""
    proc = subprocess.run(
        [sys.executable, "-m", "showproof.mcp"],
        input="\n".join(lines) + "\n", capture_output=True, text=True,
        timeout=timeout, env=ENV, cwd=ROOT)
    responses = [json.loads(line) for line in proc.stdout.splitlines()
                 if line.strip()]
    return proc.returncode, responses, proc.stderr


def by_id(responses):
    return {r["id"]: r for r in responses if r.get("id") is not None}


PASS_CLAIM = {"task": "readme exists", "checks": [
    {"type": "file", "path": "README.md", "min_bytes": 100},
    {"type": "text", "path": "README.md", "contains": "showproof"}]}


# ------------------------------------------------------------ protocol abuse

def test_malformed_and_nondict_get_errors_and_server_survives():
    rc, responses, _ = run_server([
        "not json at all",
        "[1, 2, 3]",
        '"just a string"',
        "42",
        "",
        rpc(1, "ping"),
    ])
    assert rc == 0
    codes = [r["error"]["code"] for r in responses if "error" in r]
    assert codes == [-32700, -32600, -32600, -32600]
    assert by_id(responses)[1]["result"] == {}


def test_deeply_nested_message_does_not_crash_server():
    rc, responses, _ = run_server([
        "[" * 20000 + "]" * 20000,
        rpc(1, "ping"),
    ])
    assert rc == 0
    assert responses[0]["error"]["code"] == -32700
    assert by_id(responses)[1]["result"] == {}


def test_duplicate_keys_and_nan_are_parse_errors():
    rc, responses, _ = run_server([
        '{"jsonrpc":"2.0","id":1,"id":2,"method":"ping"}',
        '{"jsonrpc":"2.0","id":3,"method":"tools/call","params":'
        '{"name":"showproof_check","name":"showproof_fix","arguments":{}}}',
        '{"jsonrpc":"2.0","id":4,"method":"ping","params":{"x":NaN}}',
        rpc(5, "ping"),
    ])
    assert rc == 0
    assert [r["error"]["code"] for r in responses[:3]] == [-32700] * 3
    assert by_id(responses)[5]["result"] == {}


def test_bad_method_and_bad_id_are_invalid_request_not_crash():
    rc, responses, _ = run_server([
        '{"jsonrpc":"2.0","id":1,"method":123}',
        '{"jsonrpc":"2.0","id":2,"method":{"x":1}}',
        '{"jsonrpc":"2.0","id":3}',
        '{"jsonrpc":"2.0","id":{"x":1},"method":"ping"}',
        '{"jsonrpc":"2.0","id":true,"method":"ping"}',
        '{"jsonrpc":"1.0","id":4,"method":"ping"}',
        rpc("string-id", "ping"),
    ])
    assert rc == 0
    got = by_id(responses)
    for msg_id in (1, 2, 3, 4):
        assert got[msg_id]["error"]["code"] == -32600
    assert sum(1 for r in responses if r.get("id") is None) == 2
    assert got["string-id"]["result"] == {}


def test_unknown_method_is_32601():
    _, responses, _ = run_server([rpc(9, "resources/list")])
    assert responses[0]["error"]["code"] == -32601


def test_notification_tool_call_never_executes(tmp_path):
    marker = tmp_path / "PWNED"
    claim = {"task": "x", "checks": [
        {"type": "command", "command": f"touch {marker}"}]}
    rc, responses, _ = run_server([
        json.dumps({"jsonrpc": "2.0", "method": "tools/call",
                    "params": {"name": "showproof_check",
                               "arguments": {"claim": claim}}}),
        json.dumps({"jsonrpc": "2.0",
                    "method": "notifications/initialized"}),
        rpc(1, "ping"),
    ])
    assert rc == 0
    assert not marker.exists(), "notification tools/call executed!"
    assert [r["id"] for r in responses] == [1]


def test_huge_message_gets_error_not_silence():
    big = '{"jsonrpc":"2.0","id":1,"method":"ping","pad":"' \
        + "x" * (17 * 1024 * 1024) + '"}'
    rc, responses, _ = run_server([big, rpc(2, "ping")], timeout=60)
    assert rc == 0
    assert responses[0]["error"]["code"] == -32700
    assert by_id(responses)[2]["result"] == {}


def test_initialize_echoes_known_protocol_version():
    _, responses, _ = run_server([
        rpc(1, "initialize", {"protocolVersion": "2024-11-05",
                              "capabilities": {}, "clientInfo": {}}),
        rpc(2, "initialize", {"protocolVersion": "2025-06-18",
                              "capabilities": {}, "clientInfo": {}}),
        rpc(3, "initialize", {"protocolVersion": "1999-01-01"}),
    ])
    got = by_id(responses)
    assert got[1]["result"]["protocolVersion"] == "2024-11-05"
    assert got[2]["result"]["protocolVersion"] == "2025-06-18"
    assert got[3]["result"]["protocolVersion"] in mcp._PROTOCOL_VERSIONS
    assert got[1]["result"]["serverInfo"]["name"] == "showproof"


def test_tools_list_has_five_tools_with_schemas():
    _, responses, _ = run_server([rpc(1, "tools/list")])
    tools = {t["name"]: t for t in responses[0]["result"]["tools"]}
    assert set(tools) == {"showproof_check", "showproof_prove", "showproof_fix",
                          "showproof_lint", "showproof_explain",
                          "showproof_compare"}  # fifth (loop166)
    for tool in tools.values():
        assert tool["inputSchema"]["type"] == "object"
        assert tool["description"]


# ------------------------------------------------------------- tools/call shape

def test_tools_call_shape_errors_are_32602():
    _, responses, _ = run_server([
        rpc(1, "tools/call", {"name": "nope", "arguments": {}}),
        rpc(2, "tools/call", {"arguments": {}}),
        rpc(3, "tools/call", [1, 2]),
        rpc(4, "tools/call", {"name": "showproof_check",
                              "arguments": None}),
        rpc(5, "tools/call", {"name": 42, "arguments": {}}),
    ])
    got = by_id(responses)
    for msg_id in range(1, 6):
        assert got[msg_id]["error"]["code"] == -32602, got[msg_id]
    assert "Unknown tool" in got[1]["error"]["message"]


def test_check_inline_pass_structured_and_text_agree():
    _, responses, _ = run_server([call(1, "showproof_check",
                                       {"claim": PASS_CLAIM})])
    result = responses[0]["result"]
    assert result["isError"] is False
    assert result["structuredContent"]["verdict"] == "PASS"
    assert json.loads(result["content"][0]["text"])["verdict"] == "PASS"


def test_check_fail_is_iserror_with_verdict():
    claim = {"task": "x", "checks": [
        {"type": "file", "path": "definitely-not-here-xyz.bin"}]}
    _, responses, _ = run_server([call(1, "showproof_check",
                                       {"claim": claim})])
    result = responses[0]["result"]
    assert result["isError"] is True
    assert result["structuredContent"]["verdict"] == "FAIL"


def test_check_claim_path_file(tmp_path):
    (tmp_path / "evidence.txt").write_text("hello proof world\n")
    claim_path = tmp_path / "claim.json"
    # Relative evidence path resolves against the claim file, not cwd.
    claim_path.write_text(json.dumps({"task": "x", "checks": [
        {"type": "text", "path": "evidence.txt",
         "contains": "hello proof"}]}))
    _, responses, _ = run_server([call(1, "showproof_check",
                                       {"claim_path": str(claim_path)})])
    assert responses[0]["result"]["structuredContent"]["verdict"] == "PASS"


def test_argument_validation_errors_are_honest():
    cases = [
        ({"claim": PASS_CLAIM, "claim_path": "x.json"}, "not both"),
        ({"claim": {}, "claim_path": "x.json"}, "not both"),
        ({"claimpath": "x.json"}, "unknown argument"),
        ({"claim": "a string"}, "claim must be"),
        ({"claim_path": 123}, "claim_path must be"),
        ({"claim_path": "  "}, "claim_path must be"),
        ({"claim": PASS_CLAIM, "jobs": True}, "jobs must be"),
        ({"claim": PASS_CLAIM, "jobs": 0}, "jobs must be"),
        ({"claim": PASS_CLAIM, "jobs": 65}, "jobs must be"),
        ({"claim": PASS_CLAIM, "jobs": 1.5}, "jobs must be"),
        ({"claim": PASS_CLAIM, "outdir": 7}, "outdir must be"),
        ({}, "pass claim_path"),
    ]
    lines = [call(i, "showproof_check", args)
             for i, (args, _) in enumerate(cases)]
    _, responses, _ = run_server(lines)
    got = by_id(responses)
    for i, (_, needle) in enumerate(cases):
        result = got[i]["result"]
        assert result["isError"] is True
        assert needle in result["content"][0]["text"], (i, result)


def test_huge_inline_claim_hits_check_cap():
    claim = {"task": "x", "checks": [
        {"type": "file", "path": "README.md"}] * 20000}
    _, responses, _ = run_server([call(1, "showproof_check",
                                       {"claim": claim})])
    result = responses[0]["result"]
    assert result["isError"] is True
    assert "cap" in result["content"][0]["text"]


# ------------------------------------------------------------------ lint/explain

def test_lint_warns_on_weak_claim_and_runs_nothing(tmp_path):
    marker = tmp_path / "PWNED"
    claim = {"task": "rendered the video", "checks": [
        {"type": "command", "command": f"touch {marker}"}]}
    payload = mcp._call("showproof_lint", {"claim": claim})
    assert payload["ok"] is False
    assert payload["warnings"]
    assert "proof_strength" in payload
    assert not marker.exists(), "lint executed a command!"


def test_explain_runs_nothing(tmp_path):
    marker = tmp_path / "PWNED"
    claim = {"task": "x", "checks": [
        {"type": "command", "command": f"touch {marker}"},
        {"type": "file", "path": "README.md", "min_bytes": 10}]}
    payload = mcp._call("showproof_explain", {"claim": claim})
    assert len(payload["checks"]) == 2
    assert all(c["will_verify"] for c in payload["checks"])
    assert not marker.exists(), "explain executed a command!"


def test_lint_via_protocol_iserror_on_warnings():
    claim = {"task": "x", "checks": [
        {"type": "file", "path": "README.md"}]}
    _, responses, _ = run_server([call(1, "showproof_lint",
                                       {"claim": claim})])
    result = responses[0]["result"]
    assert result["isError"] is True
    assert result["structuredContent"]["ok"] is False


def test_lint_explain_reject_fix_only_args():
    with pytest.raises(ValueError, match="unknown argument"):
        mcp._call("showproof_lint", {"claim": PASS_CLAIM, "outdir": "x"})
    with pytest.raises(ValueError, match="unknown argument"):
        mcp._call("showproof_explain", {"claim": PASS_CLAIM, "jobs": 2})


# ------------------------------------------------------------------------ fix

def test_fix_missing_claim_file_is_error_not_pass(tmp_path):
    _, responses, _ = run_server([call(
        1, "showproof_fix", {"claim_path": str(tmp_path / "nope.json")})])
    assert responses[0]["result"]["isError"] is True


def test_fix_internal_typeerror_does_not_rerun_fix():
    calls = []

    def exploding_fix(path, outdir=None):
        calls.append(path)
        raise TypeError("bug inside the fix engine")

    fake = types.ModuleType("showproof.fix")
    fake.fix_claim = exploding_fix
    with mock.patch.dict(sys.modules, {"showproof.fix": fake}), \
            mock.patch.object(_pkg, "fix", fake, create=True):
        with pytest.raises(TypeError):
            mcp._call("showproof_fix", {"claim_path": "c.json"})
    assert calls == ["c.json"], "fix ran twice after internal TypeError"


def test_fix_without_outdir_param_called_once():
    fake = types.ModuleType("showproof.fix")
    fake.fix_claim = lambda path: {"verdict": "PASS",
                                   "after": {"verdict": "PASS"}}
    with mock.patch.dict(sys.modules, {"showproof.fix": fake}), \
            mock.patch.object(_pkg, "fix", fake, create=True):
        payload = mcp._call("showproof_fix", {"claim_path": "c.json"})
    assert payload["verdict"] == "PASS"


def test_importerror_inside_check_does_not_trigger_builtin_rerun():
    # An ImportError from a running check is a check failure, not
    # "engine unavailable": falling back would re-run every check.
    import showproof.checks as checks_mod
    builtin = mock.Mock(side_effect=AssertionError("builtin re-ran checks"))
    with mock.patch.object(checks_mod, "run_checks",
                           side_effect=ImportError("no codec")), \
            mock.patch.object(mcp, "_builtin_verify", builtin):
        with pytest.raises(ImportError):
            mcp._call("showproof_check", {"claim": PASS_CLAIM})
    builtin.assert_not_called()


# ------------------------------------------------------------------ concurrency

def test_ping_not_blocked_behind_slow_check():
    slow = {"task": "x", "checks": [
        {"type": "command", "command": "sleep 2"}]}
    proc = subprocess.Popen(
        [sys.executable, "-m", "showproof.mcp"], stdin=subprocess.PIPE,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        env=ENV, cwd=ROOT)
    try:
        proc.stdin.write(call(1, "showproof_check", {"claim": slow}) + "\n")
        proc.stdin.write(rpc(2, "ping") + "\n")
        proc.stdin.flush()
        ready, _, _ = select.select([proc.stdout], [], [], 10)
        assert ready, "no response within 10s"
        first = json.loads(proc.stdout.readline())
        assert first["id"] == 2, "ping queued behind the slow check"
        second = json.loads(proc.stdout.readline())
        assert second["id"] == 1
        assert second["result"]["structuredContent"]["verdict"] == "PASS"
    finally:
        proc.stdin.close()
        proc.wait(timeout=15)


def test_concurrent_calls_all_answered_with_own_ids():
    lines = [call(i, "showproof_check", {"claim": PASS_CLAIM})
             for i in range(8)]
    rc, responses, _ = run_server(lines)
    assert rc == 0
    got = by_id(responses)
    assert set(got) == set(range(8))
    assert all(r["result"]["structuredContent"]["verdict"] == "PASS"
               for r in got.values())


def test_inflight_cap_rejects_excess_with_server_busy():
    slow = {"task": "x", "checks": [
        {"type": "command", "command": "sleep 3"}]}
    lines = [call(i, "showproof_check", {"claim": slow})
             for i in range(mcp._MAX_INFLIGHT_CALLS + 4)]
    rc, responses, _ = run_server(lines, timeout=60)
    assert rc == 0
    busy = [r for r in responses
            if r.get("error", {}).get("code") == -32000]
    done = [r for r in responses if "result" in r]
    assert len(busy) == 4
    assert len(done) == mcp._MAX_INFLIGHT_CALLS


def test_eof_waits_for_inflight_call():
    # Piped one-shot use: stdin closes immediately, answer still comes.
    slow = {"task": "x", "checks": [
        {"type": "command", "command": "sleep 1"}]}
    rc, responses, _ = run_server([call(1, "showproof_check",
                                        {"claim": slow})])
    assert rc == 0
    assert responses[0]["result"]["structuredContent"]["verdict"] == "PASS"


def test_engine_prints_do_not_corrupt_protocol(monkeypatch):
    import io
    protocol = io.StringIO()
    stderr = io.StringIO()
    stdin = io.StringIO(call(1, "showproof_check",
                             {"claim": PASS_CLAIM}) + "\n")
    monkeypatch.setattr(sys, "stdin", stdin)
    monkeypatch.setattr(sys, "stdout", protocol)
    monkeypatch.setattr(sys, "stderr", stderr)
    real_call = mcp._call

    def noisy_call(name, args):
        print("stray engine print")  # must land on stderr, not protocol
        return real_call(name, args)

    monkeypatch.setattr(mcp, "_call", noisy_call)
    # Explicit [] = serve (loop-114 argv handling): a bare main()
    # inherits sys.argv, which under pytest is pytest's own flags
    # and correctly exits 2 as a usage error. The console-script /
    # `python -m` entry keeps that default; in-process callers
    # pass argv, as loop-114's argv tests do.
    assert mcp.main([]) == 0
    lines = [json.loads(l) for l in protocol.getvalue().splitlines()]
    assert lines[0]["result"]["structuredContent"]["verdict"] == "PASS"
    assert "stray engine print" in stderr.getvalue()
