"""Loop-161 MCP round 7: adversarial protocol + argument types.

Defects proven then fixed here:

- ``min_strength: 75.0`` (and ``jobs: 2.0``) rejected, although
  JSON Schema ``integer`` admits integral floats and the
  engine's ``validate_min_strength`` accepts them "as JSON
  numbers sometimes arrive" -- MCP is exactly where they
  arrive, so the schema advertised a call the server refused.
  Integral floats now normalize; 75.5/NaN/"75"/True still error,
  and the builtin fallback still refuses the gate rather than
  dropping it.
- Cancellation keyed on ``json.dumps(id)`` spelled id ``1`` and
  ``requestId: 1.0`` apart, so the cancelled call's response
  was sent anyway. Numeric ids now correlate by value.
- Client response/error frames (``{id, result}``) were answered
  with -32600. This server never sends requests (no sampling/
  roots/elicitation), so there is nothing to correlate, and
  JSON-RPC responses must never be answered.
- Error messages echoed client input unbounded and unscrubbed:
  a 200KB unknown tool/argument name made a 200KB error frame,
  a claim dict in ``claim_path`` was repr'd whole, and an
  unknown tool/method/argument named with a server-environment
  credential value echoed it verbatim (successful results
  already scrubbed exact secrets; errors bypassed that).
  Echoes are now bounded with a marked truncation and error
  text gets the same exact-secret scrub.
- Unknown tool/method/argument names now suggest the near miss
  (``showproof_chek``, bare ``check``, ``tools/lis``,
  ``min_strenght``); real MCP methods for undeclared
  capabilities (roots/sampling/elicitation/logging/...) say
  the server declares tools only instead of suggesting a typo.
  ``claim`` as a string / ``claim_path`` as an object name the
  right field.

Probed sound and pinned: initialize negotiation (known version
echoed, unknown answered with newest supported, capabilities
declare tools only), ping, progress/roots notifications ignored
without a response, tool descriptions carry no environment
values, isError for FAIL vs PASS vs lint-ok vs fix
before/after, structuredContent identical to the text block on
a 300-check response with no truncation, relative
claim_path/outdir resolving against the server cwd while claim
evidence resolves against the claim file, and the 16-call
concurrency cap answering the 17th with -32000.
"""
import json
import os
import subprocess
import sys
import time

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof import mcp  # noqa: E402

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SECRET = "envsecretvalue123"


def run_server(payload: bytes, cwd=ROOT, env_extra=None, timeout=60):
    env = dict(os.environ,
               PYTHONPATH=os.path.abspath(os.path.join(ROOT, "src")),
               SHOWPROOF_CHAIN_KEY=SECRET)
    env.update(env_extra or {})
    proc = subprocess.run(
        [sys.executable, "-m", "showproof.mcp"], input=payload,
        capture_output=True, timeout=timeout, env=env, cwd=cwd)
    lines = [line for line in proc.stdout.decode().splitlines()
             if line.strip()]
    return proc.returncode, [json.loads(line) for line in lines], \
        proc.stdout


def frame(msg_id, method, params=None):
    msg = {"jsonrpc": "2.0", "id": msg_id, "method": method}
    if params is not None:
        msg["params"] = params
    return (json.dumps(msg) + "\n").encode()


def call(msg_id, name, arguments):
    return frame(msg_id, "tools/call",
                 {"name": name, "arguments": arguments})


def _claim(tmp_path):
    evidence = tmp_path / "ev.txt"
    evidence.write_text("hello world evidence\n")
    return {"task": "t", "checks": [
        {"type": "file", "path": str(evidence),
         "contains": "hello"}]}


# ------------------------------------------ min_strength / jobs parity

def test_min_strength_integral_float_matches_engine(tmp_path):
    claim = _claim(tmp_path)
    args = {"claim": claim, "min_strength": 75.0}
    payload = mcp._call("showproof_check", args)
    assert payload["strength_gate"]["min_strength"] == 75
    assert isinstance(payload["strength_gate"]["min_strength"], int)
    assert payload["verdict"] == "FAIL"  # weak claim, gate applied
    assert args["min_strength"] == 75.0  # caller dict not mutated
    payload = mcp._call("showproof_lint",
                        {"claim": claim, "min_strength": 0.0})
    assert payload["strength_gate"] == {
        "min_strength": 0,
        "score": payload["proof_strength"]["score"],
        "grade": payload["proof_strength"]["grade"],
        "passed": True}
    for bad in (75.5, float("nan"), float("inf"), "75", True,
                -1.0, 101.0):
        with pytest.raises(ValueError, match="min_strength"):
            mcp._call("showproof_check",
                      {"claim": claim, "min_strength": bad})


def test_min_strength_float_builtin_refuses_not_drops(
        tmp_path, monkeypatch):
    def unavailable(args):
        raise mcp._EngineUnavailable("gone")
    monkeypatch.setattr(mcp, "_engine_verify", unavailable)
    with pytest.raises(ValueError, match="cannot honour"):
        mcp._call("showproof_check",
                  {"claim": _claim(tmp_path), "min_strength": 75.0})


def test_jobs_integral_float(tmp_path):
    claim = _claim(tmp_path)
    assert mcp._call("showproof_check",
                     {"claim": claim, "jobs": 2.0})["verdict"] \
        == "PASS"
    for bad in (1.5, "2", True, 0.0, 65.0):
        with pytest.raises(ValueError, match="jobs"):
            mcp._call("showproof_check",
                      {"claim": claim, "jobs": bad})


# ------------------------------------------------- did-you-mean / types

def test_unknown_names_suggest_near_miss():
    rc, out, _ = run_server(b"".join([
        call(1, "showproof_chek", {}),
        call(2, "check", {}),
        frame(3, "tools/lis"),
        frame(4, "Ping"),
        call(5, "showproof_check", {"min_strenght": 75}),
    ]))
    assert rc == 0
    messages = [m.get("error", {}).get("message")
                or m["result"]["content"][0]["text"] for m in out]
    assert "did you mean 'showproof_check'?" in messages[0]
    assert "did you mean 'showproof_check'?" in messages[1]
    assert "did you mean 'tools/list'?" in messages[2]
    assert "did you mean 'ping'?" in messages[3]
    assert "did you mean 'min_strength'?" in messages[4]


def test_undeclared_capability_methods_name_the_surface():
    methods = ["roots/list", "sampling/createMessage",
               "elicitation/create", "logging/setLevel",
               "resources/list", "prompts/get"]
    rc, out, _ = run_server(b"".join(
        frame(i, method) for i, method in enumerate(methods)))
    assert rc == 0
    assert [m["error"]["code"] for m in out] == [-32601] * len(methods)
    for msg in out:
        assert "tools" in msg["error"]["message"]
        assert "did you mean" not in msg["error"]["message"]


def test_claim_string_and_claim_path_object_name_right_field(tmp_path):
    claim = _claim(tmp_path)
    with pytest.raises(ValueError, match="claim_path"):
        mcp._call("showproof_check", {"claim": "claim.json"})
    with pytest.raises(ValueError, match="claim_path"):
        mcp._call("showproof_check", {"claim": json.dumps(claim)})
    with pytest.raises(ValueError, match="as claim instead"):
        mcp._call("showproof_check", {"claim_path": claim})
    with pytest.raises(ValueError, match="got list"):
        mcp._call("showproof_check", {"claim": [claim]})


# --------------------------------------------- response frames dropped

def test_client_response_frames_are_never_answered():
    rc, out, _ = run_server(b"".join([
        b'{"jsonrpc":"2.0","id":99,"result":{"roots":[]}}\n',
        b'{"jsonrpc":"2.0","id":100,"error":{"code":-1,'
        b'"message":"x"}}\n',
        b'{"jsonrpc":"2.0","method":"notifications/progress",'
        b'"params":{"progressToken":"t","progress":1}}\n',
        b'{"jsonrpc":"2.0","method":'
        b'"notifications/roots/list_changed"}\n',
        # No method and no result/error is still a broken request.
        b'{"jsonrpc":"2.0","id":7}\n',
        frame(1, "ping"),
    ]))
    assert rc == 0
    assert [m["id"] for m in out] == [7, 1]
    assert out[0]["error"]["code"] == -32600
    assert out[1] == {"jsonrpc": "2.0", "id": 1, "result": {}}


# ------------------------------------------------------ cancellation

@pytest.mark.parametrize("call_id,cancel_id", [(1, 1.0), (2.0, 2)])
def test_cancellation_numeric_id_forms_correlate(call_id, cancel_id):
    env = dict(os.environ,
               PYTHONPATH=os.path.abspath(os.path.join(ROOT, "src")))
    proc = subprocess.Popen(
        [sys.executable, "-m", "showproof.mcp"],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE,
        stderr=subprocess.PIPE, env=env, cwd=ROOT)
    slow = {"task": "t", "checks": [{"type": "command", "command": [
        sys.executable, "-c", "import time; time.sleep(0.8)"]}]}
    proc.stdin.write(call(call_id, "showproof_check",
                          {"claim": slow}))
    proc.stdin.flush()
    time.sleep(0.2)
    proc.stdin.write((json.dumps({
        "jsonrpc": "2.0", "method": "notifications/cancelled",
        "params": {"requestId": cancel_id}}) + "\n").encode())
    proc.stdin.write(frame(99, "ping"))
    out, _ = proc.communicate(timeout=30)
    ids = [json.loads(line)["id"]
           for line in out.decode().splitlines() if line.strip()]
    assert ids == [99]  # cancelled response suppressed either way


# ------------------------------------------- bounded, scrubbed errors

def test_error_echoes_bounded_and_secret_scrubbed():
    huge = "x" * 200_000
    rc, out, raw = run_server(b"".join([
        call(1, SECRET, {}),
        frame(2, SECRET),
        call(3, "showproof_check", {SECRET: 1}),
        call(4, huge, {}),
        call(5, "showproof_check", {huge: 1}),
        call(6, "showproof_check",
             {"claim_path": {"task": huge, "checks": []}}),
    ]))
    assert rc == 0
    assert SECRET.encode() not in raw
    assert len(raw) < 4000  # no 200KB error frames
    text = raw.decode()
    assert "200000 chars" in text  # truncation is marked


# ------------------------------------------------------- probed sound

def test_initialize_negotiation_and_no_env_in_descriptions():
    rc, out, raw = run_server(b"".join([
        frame(1, "initialize", {
            "protocolVersion": "2024-11-05",
            "capabilities": {"roots": {"listChanged": True},
                             "sampling": {}, "elicitation": {}},
            "clientInfo": {"name": "probe", "version": "1"}}),
        frame(2, "initialize", {"protocolVersion": "2999-01-01"}),
        frame(3, "tools/list"),
    ]))
    assert rc == 0
    assert out[0]["result"]["protocolVersion"] == "2024-11-05"
    assert out[1]["result"]["protocolVersion"] == "2025-06-18"
    for msg in out[:2]:
        assert msg["result"]["capabilities"] == {
            "tools": {"listChanged": False}}
    assert SECRET.encode() not in raw
    names = [t["name"] for t in out[2]["result"]["tools"]]
    assert names == ["showproof_check", "showproof_prove", "showproof_fix",
                     "showproof_lint", "showproof_explain",
                     "showproof_compare"]


def test_is_error_matrix_and_structured_matches_text():
    cases = [({"verdict": "PASS"}, False),
             ({"verdict": "FAIL"}, True),
             ({"ok": True}, False),
             ({"ok": False}, True),
             ({"before": {"verdict": "FAIL"},
               "after": {"verdict": "PASS"}}, False),
             ({"verdict": "PASS", "after": {"verdict": "FAIL"}}, True),
             ({"checks": [{"will_verify": ["x"]}]}, False)]
    for payload, want in cases:
        result = mcp._tool_result(payload)
        assert result["isError"] is want
        assert json.loads(result["content"][0]["text"]) == \
            result["structuredContent"]


def test_large_response_complete_and_consistent(tmp_path):
    evidence = tmp_path / "ev.txt"
    evidence.write_text("hello evidence\n")
    checks = [{"type": "file", "name": f"check-{i}-" + "x" * 200,
               "path": str(evidence), "contains": "hello"}
              for i in range(300)]
    payload = mcp._call("showproof_check", {"claim": {
        "task": "t", "checks": checks}})
    result = mcp._tool_result(payload)
    structured = result["structuredContent"]
    assert structured["verdict"] == "PASS"
    assert (structured["passed"], structured["total"]) == (300, 300)
    assert json.loads(result["content"][0]["text"]) == structured
    assert "truncat" not in result["content"][0]["text"].lower()


def test_relative_claim_path_and_outdir_resolve_against_cwd(tmp_path):
    sub = tmp_path / "sub"
    sub.mkdir()
    (sub / "ev.txt").write_text("hello\n")
    (sub / "claim.json").write_text(json.dumps({
        "task": "t", "checks": [
            {"type": "file", "path": "ev.txt",
             "contains": "hello"}]}))
    rc, out, _ = run_server(
        call(1, "showproof_check",
             {"claim_path": "sub/claim.json",
              "outdir": "bundle-rel"}),
        cwd=str(tmp_path))
    assert rc == 0
    assert out[0]["result"]["structuredContent"]["verdict"] == "PASS"
    assert (tmp_path / "bundle-rel").is_dir()       # outdir: cwd
    assert not (sub / "bundle-rel").exists()        # not claim dir


def test_concurrent_cap_answers_17th_with_busy():
    slow = {"task": "t", "checks": [{"type": "command", "command": [
        sys.executable, "-c", "import time; time.sleep(1)"]}]}
    rc, out, _ = run_server(b"".join(
        call(i, "showproof_check", {"claim": slow})
        for i in range(17)))
    assert rc == 0
    assert len(out) == 17
    errors = [m for m in out if "error" in m]
    assert len(errors) == 1
    assert errors[0]["error"]["code"] == -32000
    assert "retry" in errors[0]["error"]["message"]
