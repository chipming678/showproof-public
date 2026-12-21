"""Loop-50 MCP adversarial round 3.

Bugs proven then fixed here:
- MCP called the SARIF/JUnit/bundle writers directly, bypassing
  the CLI output guard: ``sarif=<claim>`` destroyed the claim,
  ``junit=<evidence>`` replaced the verified evidence,
  ``outdir=<evidence dir>`` overwrote an evidence ``index.html``,
  and ``sarif`` == ``junit`` silently kept only the second report
  -- all with a PASS verdict. A directory/FIFO output was only
  rejected after command checks had already run.
- The builtin fallback file check searched raw bytes, so a UTF-16
  file, CRLF endings, a decomposed accent, or a zero-width split
  carried a forbidden needle past ``not_contains`` (builtin PASS
  where the engine FAILs); ``exists: false`` PASSed over a
  directory/broken symlink; NaN bounds PASSed every size; and the
  fallback claim loader accepted NaN/Infinity/1e999 JSON numbers.
- Check/fix results echoed labelled credentials verbatim (task
  ``Bearer ...`` / ``?api_key=...``) and bare claim env/header
  values a command printed; lint/explain already scrubbed these.
"""
import json
import os
import subprocess
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof import mcp  # noqa: E402

ROOT = os.path.join(os.path.dirname(__file__), "..")
ENV = dict(os.environ,
           PYTHONPATH=os.path.abspath(os.path.join(ROOT, "src")))


def _claim_file(tmp_path, claim, name="claim.json"):
    path = tmp_path / name
    path.write_text(json.dumps(claim))
    return path


def _evidence(tmp_path, name="evidence.txt", text="hello world\n"):
    path = tmp_path / name
    path.write_text(text)
    return path


def run_server_bytes(payload: bytes, timeout=30):
    proc = subprocess.run(
        [sys.executable, "-m", "showproof.mcp"], input=payload,
        capture_output=True, timeout=timeout, env=ENV, cwd=ROOT)
    responses = [json.loads(line) for line in
                 proc.stdout.decode().splitlines() if line.strip()]
    return proc.returncode, responses, proc.stderr


def rpc(msg_id, method, params=None):
    msg = {"jsonrpc": "2.0", "id": msg_id, "method": method}
    if params is not None:
        msg["params"] = params
    return json.dumps(msg)


# --------------------------------------- output overwrite guard

def test_sarif_cannot_overwrite_claim(tmp_path):
    evidence = _evidence(tmp_path)
    claim_path = _claim_file(tmp_path, {
        "task": "t", "checks": [
            {"type": "file", "path": str(evidence),
             "contains": "hello"}]})
    before = claim_path.read_text()
    with pytest.raises(ValueError, match="must not overwrite"):
        mcp._call("showproof_check",
                  {"claim_path": str(claim_path),
                   "sarif": str(claim_path)})
    assert claim_path.read_text() == before


def test_junit_cannot_overwrite_evidence(tmp_path):
    evidence = _evidence(tmp_path)
    claim = {"task": "t", "checks": [
        {"type": "file", "path": str(evidence), "contains": "hello"}]}
    with pytest.raises(ValueError, match="must not overwrite"):
        mcp._call("showproof_check",
                  {"claim": claim, "junit": str(evidence)})
    assert evidence.read_text() == "hello world\n"


def test_sarif_and_junit_same_file_refused(tmp_path):
    evidence = _evidence(tmp_path)
    same = tmp_path / "same.out"
    claim = {"task": "t", "checks": [
        {"type": "file", "path": str(evidence), "contains": "hello"}]}
    with pytest.raises(ValueError, match="same file"):
        mcp._call("showproof_check",
                  {"claim": claim, "sarif": str(same),
                   "junit": str(tmp_path / "." / "same.out")})
    assert not same.exists()


def test_bundle_cannot_overwrite_evidence_index(tmp_path):
    index = _evidence(tmp_path, "index.html", "EVIDENCE hello\n")
    claim = {"task": "t", "checks": [
        {"type": "file", "path": str(index), "contains": "hello"}]}
    with pytest.raises(ValueError, match="must not overwrite"):
        mcp._call("showproof_check",
                  {"claim": claim, "outdir": str(tmp_path)})
    assert index.read_text() == "EVIDENCE hello\n"


def test_output_guard_runs_before_command_checks(tmp_path):
    marker = tmp_path / "ran"
    evidence = _evidence(tmp_path)
    claim_path = _claim_file(tmp_path, {
        "task": "t", "checks": [
            {"type": "command",
             "command": ["python3", "-c",
                         f"open({str(marker)!r},'w').write('x')"]},
            {"type": "file", "path": str(evidence)}]})
    with pytest.raises(ValueError, match="must not overwrite"):
        mcp._call("showproof_check",
                  {"claim_path": str(claim_path),
                   "sarif": str(claim_path)})
    assert not marker.exists()
    # A directory output is likewise refused up front, not after
    # the command's side effects.
    with pytest.raises(ValueError, match="not a regular file"):
        mcp._call("showproof_check",
                  {"claim_path": str(claim_path),
                   "sarif": str(tmp_path)})
    assert not marker.exists()


def test_fix_outdir_cannot_overwrite_evidence(tmp_path):
    index = _evidence(tmp_path, "index.html", "EVIDENCE hello\n")
    claim_path = _claim_file(tmp_path, {
        "task": "t", "checks": [
            {"type": "file", "path": str(index),
             "contains": "hello"}]})
    with pytest.raises(ValueError, match="must not overwrite"):
        mcp._call("showproof_fix",
                  {"claim_path": str(claim_path),
                   "outdir": str(tmp_path)})
    assert index.read_text() == "EVIDENCE hello\n"


def test_distinct_outputs_still_write(tmp_path):
    evidence = _evidence(tmp_path)
    claim = {"task": "t", "checks": [
        {"type": "file", "path": str(evidence), "contains": "hello"}]}
    payload = mcp._call("showproof_check", {
        "claim": claim, "sarif": str(tmp_path / "r.sarif"),
        "junit": str(tmp_path / "r.xml"),
        "outdir": str(tmp_path / "bundle")})
    assert payload["verdict"] == "PASS"
    assert (tmp_path / "r.sarif").is_file()
    assert (tmp_path / "r.xml").is_file()
    assert (tmp_path / "bundle" / "receipt.json").is_file()


# --------------------------------------- builtin fallback parity

@pytest.mark.parametrize("raw,needle", [
    (b"alpha\r\nbeta\r\n", "alpha\nbeta"),          # CRLF hiding
    ("forbidden needle here".encode("utf-16"), "forbidden"),
    ("cafe\u0301 secret".encode(), "caf\u00e9"),    # decomposed
    ("for\u200bbidden".encode(), "forbidden"),      # zero-width
])
def test_builtin_file_not_contains_normalized(tmp_path, raw, needle):
    path = tmp_path / "evidence.bin"
    path.write_bytes(raw)
    result = mcp._builtin_verify({"task": "t", "checks": [
        {"type": "file", "path": str(path), "not_contains": needle}]})
    assert result["verdict"] == "FAIL", result


def test_builtin_file_contains_normalized_passes(tmp_path):
    path = tmp_path / "evidence.txt"
    path.write_bytes(b"alpha\r\nbeta\r\n")
    result = mcp._builtin_verify({"task": "t", "checks": [
        {"type": "file", "path": str(path),
         "contains": "alpha\nbeta"}]})
    assert result["verdict"] == "PASS", result
    assert result["claim"] == "t"


@pytest.mark.parametrize("kind", ["dir", "broken"])
def test_builtin_exists_false_means_nothing_there(tmp_path, kind):
    target = tmp_path / kind
    if kind == "dir":
        target.mkdir()
    else:
        target.symlink_to(tmp_path / "gone")
    result = mcp._builtin_verify({"task": "t", "checks": [
        {"type": "file", "path": str(target), "exists": False}]})
    assert result["verdict"] == "FAIL", result


@pytest.mark.parametrize("check", [
    {"min_bytes": float("nan")},
    {"max_bytes": float("inf")},
    {"min_bytes": True},
    {"min_bytes": "999"},
    {"exists": "false"},
])
def test_builtin_file_bad_bounds_fail(tmp_path, check):
    evidence = _evidence(tmp_path)
    result = mcp._builtin_verify({"task": "t", "checks": [
        {"type": "file", "path": str(evidence), **check}]})
    assert result["verdict"] == "FAIL", result


def test_builtin_path_must_be_string_not_fd():
    result = mcp._builtin_verify({"task": "t", "checks": [
        {"type": "file", "path": 0, "min_bytes": 0}]})
    assert result["verdict"] == "FAIL"
    assert "path must be" in result["checks"][0]["detail"]


@pytest.mark.parametrize("number", ["NaN", "Infinity", "1e999"])
def test_builtin_claim_file_rejects_nonfinite_json(tmp_path, number):
    evidence = _evidence(tmp_path)
    claim_path = tmp_path / "claim.json"
    claim_path.write_text(
        '{"task":"t","checks":[{"type":"file","path":%s,'
        '"min_bytes":%s}]}' % (json.dumps(str(evidence)), number))
    with pytest.raises(ValueError):
        mcp._load_claim({"claim_path": str(claim_path)})


def test_builtin_command_validates_before_executing(tmp_path):
    marker = tmp_path / "ran"
    result = mcp._builtin_verify({"task": "t", "checks": [
        {"type": "command",
         "command": ["python3", "-c",
                     f"open({str(marker)!r},'w').write('x')"],
         "expect_exit": "0"}]})
    assert result["verdict"] == "FAIL"
    assert not marker.exists()


def test_builtin_url_validates_before_fetching():
    result = mcp._builtin_verify({"task": "t", "checks": [
        {"type": "url", "url": "https://example.invalid/",
         "expect_status": "200", "timeout": float("nan")}]})
    assert result["verdict"] == "FAIL"
    assert "timeout" in result["checks"][0]["detail"]


# --------------------------------------- secret redaction parity

MARKER = "ZZQMARKERVALUE123"


def test_check_result_scrubs_labelled_secrets(tmp_path):
    evidence = _evidence(tmp_path)
    claim = {"task": f"deploy Bearer {MARKER}token "
                     f"https://x.test/?api_key={MARKER}",
             "checks": [{"type": "file", "path": str(evidence),
                         "contains": "hello"}]}
    result = mcp._tool_result(mcp._call("showproof_check",
                                        {"claim": claim}))
    # Silent secret scan FAILs a claim carrying credentials;
    # the values stay scrubbed from the result either way.
    assert result["structuredContent"]["verdict"] == "FAIL"
    assert MARKER not in json.dumps(result)


def test_check_result_scrubs_claim_env_value_printed():
    claim = {"task": "t", "checks": [
        {"type": "command",
         "command": ["python3", "-c",
                     "import os; print(os.environ['MY_TOKEN'])"],
         "env": {"MY_TOKEN": MARKER},
         "stdout_contains": "nope"}]}
    result = mcp._tool_result(mcp._call("showproof_check",
                                        {"claim": claim}))
    assert result["structuredContent"]["verdict"] == "FAIL"
    assert MARKER not in json.dumps(result)


def test_check_result_scrubs_server_env_credential(monkeypatch):
    monkeypatch.setenv("SHOWPROOF_CHAIN_KEY", MARKER)
    claim = {"task": "t", "checks": [
        {"type": "command",
         "command": ["python3", "-c",
                     "import os; "
                     "print(os.environ['SHOWPROOF_CHAIN_KEY'])"],
         "stdout_contains": "nope"}]}
    result = mcp._tool_result(mcp._call("showproof_check",
                                        {"claim": claim}))
    assert MARKER not in json.dumps(result)


# --------------------------------------- protocol soundness

def test_protocol_crlf_float_and_string_ids_no_trailing_newline():
    payload = (rpc(1.5, "ping") + "\r\n"
               + rpc("abc", "ping")).encode()  # no final newline
    rc, responses, _ = run_server_bytes(payload)
    assert rc == 0
    assert [r["id"] for r in responses] == [1.5, "abc"]
    assert all(r["result"] == {} for r in responses)


def test_protocol_batch_rejected_and_server_survives():
    payload = (json.dumps([{"jsonrpc": "2.0", "id": 1,
                            "method": "ping"}]) + "\n"
               + rpc(2, "ping") + "\n").encode()
    rc, responses, _ = run_server_bytes(payload)
    assert rc == 0
    assert responses[0]["error"]["code"] == -32600
    assert responses[1] == {"jsonrpc": "2.0", "id": 2, "result": {}}


def test_protocol_null_id_tool_call_never_executes(tmp_path):
    marker = tmp_path / "ran"
    claim = {"task": "t", "checks": [
        {"type": "command",
         "command": ["python3", "-c",
                     f"open({str(marker)!r},'w').write('x')"]}]}
    lines = [json.dumps({"jsonrpc": "2.0", "id": None,
                         "method": "tools/call",
                         "params": {"name": "showproof_check",
                                    "arguments": {"claim": claim}}}),
             rpc(9, "ping")]
    rc, responses, _ = run_server_bytes(
        ("\n".join(lines) + "\n").encode())
    assert rc == 0
    # Explicit id: null is an invalid request, not a notification
    # (a missing id is the notification form; MCP ids must not be
    # null). Loop-87 settled this: answer -32600 with id null
    # instead of silence that hangs the client -- but the tool
    # call still never executes. Server stays alive for the ping.
    assert [r["id"] for r in responses] == [None, 9]
    assert responses[0]["error"]["code"] == -32600
    assert "must not be null" in responses[0]["error"]["message"]
    assert responses[1] == {"jsonrpc": "2.0", "id": 9, "result": {}}
    assert not marker.exists()


def test_protocol_initialize_variants_and_call_before_initialize(
        tmp_path):
    evidence = _evidence(tmp_path)
    claim = {"task": "t", "checks": [
        {"type": "file", "path": str(evidence), "contains": "hello"}]}
    lines = [
        # tools/call before initialize: answered, not hung/crashed.
        rpc(1, "tools/call", {"name": "showproof_check",
                              "arguments": {"claim": claim}}),
        # Unknown protocol version: answer with newest we speak.
        rpc(2, "initialize", {"protocolVersion": "1999-01-01"}),
        # Missing params entirely.
        rpc(3, "initialize"),
        # Duplicate ids: both answered (ids correlate, client's job).
        rpc(4, "ping"),
        rpc(4, "ping"),
    ]
    rc, responses, _ = run_server_bytes(
        ("\n".join(lines) + "\n").encode())
    assert rc == 0
    by_id = {}
    for response in responses:
        by_id.setdefault(response["id"], []).append(response)
    assert by_id[1][0]["result"]["structuredContent"]["verdict"] \
        == "PASS"
    assert by_id[2][0]["result"]["protocolVersion"] == "2025-06-18"
    assert by_id[3][0]["result"]["serverInfo"]["name"] == "showproof"
    assert len(by_id[4]) == 2


def test_fail_verdict_vs_tool_error_distinguishable(tmp_path):
    evidence = _evidence(tmp_path)
    claim = {"task": "t", "checks": [
        {"type": "file", "path": str(evidence),
         "contains": "absent needle"}]}
    lines = [
        rpc(1, "tools/call", {"name": "showproof_check",
                              "arguments": {"claim": claim}}),
        rpc(2, "tools/call", {"name": "showproof_check",
                              "arguments": {"claim": claim,
                                            "no_commands": "false"}}),
    ]
    rc, responses, _ = run_server_bytes(
        ("\n".join(lines) + "\n").encode())
    assert rc == 0
    by_id = {r["id"]: r for r in responses}
    fail = by_id[1]["result"]
    # A FAIL receipt: isError, but structuredContent carries the
    # verdict -- not a transport error.
    assert fail["isError"] is True
    assert fail["structuredContent"]["verdict"] == "FAIL"
    assert json.loads(fail["content"][0]["text"])["verdict"] == "FAIL"
    error = by_id[2]["result"]
    assert error["isError"] is True
    assert "structuredContent" not in error
    assert "no_commands must be a boolean" in error["content"][0]["text"]


def test_no_commands_blocks_command_in_included_suite(tmp_path):
    marker = tmp_path / "ran"
    suite = {"task": "suite", "checks": [
        {"type": "command",
         "command": ["python3", "-c",
                     f"open({str(marker)!r},'w').write('x')"]}]}
    (tmp_path / "suite.json").write_text(json.dumps(suite))
    evidence = _evidence(tmp_path)
    claim_path = _claim_file(tmp_path, {
        "task": "t", "include": ["suite.json"], "checks": [
            {"type": "file", "path": str(evidence)}]})
    payload = mcp._call("showproof_check",
                        {"claim_path": str(claim_path),
                         "no_commands": True})
    assert payload["verdict"] == "FAIL"
    assert not marker.exists()
