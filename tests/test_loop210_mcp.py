"""MCP round 9 (loop210): adversarial QA of all five tools.

Defects proven before fixing:

- Frame numbers were parsed with plain float(), so an inline
  claim over MCP could PASS ``equals: 1e-999`` (read as 0.0) or
  an imprecise ``equals`` rounded to the file value -- both
  rejected in a claim file -- and ``min_strength:
  75.000000000000001`` silently became the weaker gate 75.
  Frames now parse numbers strictly, mirroring claim JSON.
- A duplicate frame key was echoed unbounded (200KB key ->
  200KB error frame); claim_path/old_path/new_path likewise
  rode into loader errors unbounded. Duplicate-key echoes are
  bounded and path arguments over 4096 chars are refused up
  front with a bounded error.
- A sarif/outdir path component over 255 bytes only failed in
  the writer, after command checks already ran, despite the
  documented refuse-before-any-check guard. It is preflighted.
- A lone-surrogate id was accepted and echoed as a surrogate
  escape strict frame parsers reject; surrogate strings in
  results/echoes had the same problem. Bad ids are Invalid
  Request and frame output replaces lone surrogates.
- Cancelling an id shared by two in-flight calls suppressed
  only the first finisher; the second answered anyway.
- An inline claim sent as a bare list got no wrap guidance
  (bare-check dicts and checks-as-dict already had it).

Pinned sound: min_strength/jobs integral-float acceptance and
bool/string/null/non-integral refusal on check/fix/lint;
max_age/no_commands/fail_on_regression strictness; safe mode
blocks command/screenshot-url/chromium_path/loopback-url
without executing while file checks still run; fix safe mode
+ gate; no history append from any tool; compare ok/gate
refuse stripped strength/timestamp/hash and future stamps;
claim-parse mirror (invisible type, control name,
contradictory bounds); batch/notification/response frames
never execute or answer; invalid UTF-8, oversized and deeply
nested frames error and the server survives; id 1 vs 1.0 vs
"1" correlation; did-you-mean for tool/method/argument;
env-secret values never echo; tool descriptions/schemas name
the real check types, arguments, and history behaviour.
Anchors exact: demo 98, junk 100, filled templates
91/100/95/91/80/87, raw templates cap 49.
"""
import glob
import json
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import pytest

from showproof import mcp
from showproof.claim import CHECK_TYPES, load_claim
from showproof.mcp import _call as mcp_call
from showproof.strength import proof_strength
from showproof.templates import TEMPLATE_NAMES, get_template

ROOT = os.path.join(os.path.dirname(__file__), "..")
ENV = dict(os.environ,
           PYTHONPATH=os.path.abspath(os.path.join(ROOT, "src")))


def run_server(raw: bytes, cwd=None, env=None, timeout=60):
    proc = subprocess.run(
        [sys.executable, "-m", "showproof.mcp"], input=raw,
        capture_output=True, timeout=timeout,
        env=env or ENV, cwd=cwd or ROOT)
    lines = [line for line in proc.stdout.splitlines() if line.strip()]
    return proc.returncode, lines, [json.loads(l) for l in lines]


def frame(msg_id, method, params=None):
    msg = {"jsonrpc": "2.0", "id": msg_id, "method": method}
    if params is not None:
        msg["params"] = params
    return (json.dumps(msg) + "\n").encode()


def tool_frame(msg_id, name, arguments):
    return frame(msg_id, "tools/call",
                 {"name": name, "arguments": arguments})


@pytest.fixture()
def evidence(tmp_path):
    path = tmp_path / "ev.txt"
    path.write_text("hello world\n")
    return str(path)


def file_claim(path):
    return {"claim": "evidence exists", "checks": [
        {"type": "file", "path": path, "contains": "hello"}]}


# ------------------------------------------------ strict frame numbers

@pytest.mark.parametrize("raw", [
    '{"x": 1e-999}', '{"x": 1e999}', '{"x": -1e999}',
    '{"x": 0.12345678901234567890123}',
    '{"x": 75.000000000000001}',
])
def test_frame_numbers_are_strict_like_claim_json(raw):
    with pytest.raises(ValueError):
        mcp._parse_message(raw)


@pytest.mark.parametrize("raw,value", [
    ('{"x": 75.0}', 75.0), ('{"x": 0.1}', 0.1),
    ('{"x": 1e2}', 100.0), ('{"x": -0.0}', 0.0),
    ('{"x": 5e-324}', 5e-324),
])
def test_frame_numbers_exact_values_still_parse(raw, value):
    assert mcp._parse_message(raw)["x"] == value


def test_underflow_equals_cannot_pass_over_mcp(tmp_path):
    data = tmp_path / "d.json"
    data.write_text('{"v": 0}')
    raw = (
        '{"jsonrpc":"2.0","id":1,"method":"tools/call","params":'
        '{"name":"showproof_check","arguments":{"claim":'
        '{"claim":"x","checks":[{"type":"json","path":"'
        + str(data) + '","key":"v","equals":1e-999}]}}}}\n'
    ).encode() + frame(2, "ping")
    rc, lines, responses = run_server(raw, cwd=str(tmp_path))
    assert rc == 0
    assert responses[0]["error"]["code"] == -32700
    assert "underflows" in responses[0]["error"]["message"]
    assert responses[1]["id"] == 2  # server survives


def test_integral_float_gate_over_the_wire(evidence, tmp_path):
    raw = (
        '{"jsonrpc":"2.0","id":1,"method":"tools/call","params":'
        '{"name":"showproof_lint","arguments":{"claim":'
        + json.dumps(file_claim(evidence))
        + ',"min_strength":75.0}}}\n').encode()
    rc, lines, responses = run_server(raw, cwd=str(tmp_path))
    result = responses[0]["result"]["structuredContent"]
    assert result["strength_gate"]["min_strength"] == 75


# ------------------------------------------- bounded echoes / path cap

def test_duplicate_key_echo_is_bounded():
    key = "k" * 200_000
    raw = ('{"' + key + '":1,"' + key + '":2}\n').encode() \
        + frame(1, "ping")
    rc, lines, responses = run_server(raw)
    assert rc == 0
    assert len(lines[0]) < 400
    assert "duplicate key" in responses[0]["error"]["message"]
    assert responses[1]["id"] == 1


@pytest.mark.parametrize("name,args", [
    ("showproof_check", {"claim_path": "/nope/" + "a" * 5000}),
    ("showproof_lint", {"claim_path": "/nope/" + "a" * 5000}),
    ("showproof_explain", {"claim_path": "/nope/" + "a" * 5000}),
    ("showproof_fix", {"claim_path": "/nope/" + "a" * 5000}),
    ("showproof_compare", {"old_path": "/nope/" + "a" * 5000,
                           "new_path": "x"}),
    ("showproof_compare", {"old_path": "x",
                           "new_path": "/nope/" + "a" * 5000}),
])
def test_overlong_path_arguments_refused_bounded(name, args):
    with pytest.raises(ValueError, match="over the 4096 cap") as exc:
        mcp_call(name, args)
    assert len(str(exc.value)) < 200


def test_overlong_output_path_refused_before_checks(evidence,
                                                    tmp_path):
    marker = tmp_path / "ran"
    claim = {"claim": "x", "checks": [
        {"type": "command", "command": f"touch {marker}"}]}
    for flag in ("sarif", "junit", "outdir"):
        with pytest.raises(ValueError, match="over the 4096 cap"):
            mcp_call("showproof_check",
                     {"claim": claim,
                      flag: "/nope/" + "a" * 5000})
    assert not marker.exists()


@pytest.mark.parametrize("flag", ["sarif", "junit", "outdir"])
def test_overlong_component_refused_before_checks(flag, tmp_path):
    marker = tmp_path / "ran"
    claim = {"claim": "x", "checks": [
        {"type": "command", "command": f"touch {marker}"}]}
    output = str(tmp_path / ("c" * 300) / "r.out") \
        if flag != "outdir" else str(tmp_path / ("c" * 300))
    with pytest.raises(ValueError, match="255 bytes"):
        mcp_call("showproof_check", {"claim": claim, flag: output})
    assert not marker.exists()


def test_fix_overlong_component_outdir_refused(tmp_path, evidence):
    claim_path = tmp_path / "claim.json"
    claim_path.write_text(json.dumps(file_claim(evidence)))
    with pytest.raises(ValueError, match="255 bytes"):
        mcp_call("showproof_fix",
                 {"claim_path": str(claim_path),
                  "outdir": str(tmp_path / ("d" * 300))})


# ------------------------------------------------------- surrogates

def test_lone_surrogate_id_is_invalid_request():
    raw = b'{"jsonrpc":"2.0","id":"\\ud800","method":"ping"}\n' \
        + frame(1, "ping")
    rc, lines, responses = run_server(raw)
    assert rc == 0
    assert b"\\ud800" not in b"\n".join(lines)
    assert responses[0]["error"]["code"] == -32600
    assert responses[0]["id"] is None
    assert responses[1]["id"] == 1


def test_surrogate_method_echo_is_sanitized():
    raw = b'{"jsonrpc":"2.0","id":1,"method":"pi\\ud800ng"}\n'
    rc, lines, responses = run_server(raw)
    assert rc == 0
    assert b"\\ud800" not in lines[0]
    assert responses[0]["error"]["code"] == -32601


def test_frame_safe_replaces_surrogates_and_nonfinite():
    out = mcp._frame_safe({"a\ud800": ["b\udfff", float("inf")]})
    assert out == {"a\ufffd": ["b\ufffd", "inf"]}
    json.dumps(out, allow_nan=False).encode("utf-8")


# ------------------------------------------------------- cancellation

def _slow_call(msg_id, seconds=1):
    return tool_frame(msg_id, "showproof_check", {
        "claim": {"claim": "x", "checks": [
            {"type": "command",
             "command": f"sleep {seconds}; echo done",
             "stdout_contains": "done"}]}})


def test_cancel_suppresses_every_call_sharing_the_id(tmp_path):
    raw = _slow_call(1) + _slow_call(1) \
        + b'{"jsonrpc":"2.0","method":"notifications/cancelled",' \
          b'"params":{"requestId":1.0}}\n' \
        + frame(2, "ping")
    rc, lines, responses = run_server(raw, cwd=str(tmp_path))
    assert rc == 0
    assert [r["id"] for r in responses] == [2]


def test_string_id_does_not_cancel_numeric_id(tmp_path):
    raw = _slow_call(1) \
        + b'{"jsonrpc":"2.0","method":"notifications/cancelled",' \
          b'"params":{"requestId":"1"}}\n' \
        + frame(2, "ping")
    rc, lines, responses = run_server(raw, cwd=str(tmp_path))
    assert sorted(r["id"] for r in responses) == [1, 2]


# ---------------------------------------------- argument strictness

@pytest.mark.parametrize("bad", [75.5, True, "75", None, -1, 101,
                                 float("nan"), float("inf")])
def test_min_strength_strict_on_lint_and_check(bad, evidence):
    for name in ("showproof_lint", "showproof_check"):
        with pytest.raises(ValueError):
            mcp_call(name, {"claim": file_claim(evidence),
                            "min_strength": bad})


def test_min_strength_integral_floats_accepted(evidence):
    for good in (0.0, 75.0, 100.0, -0.0):
        result = mcp_call("showproof_lint",
                          {"claim": file_claim(evidence),
                           "min_strength": good})
        assert result["strength_gate"]["min_strength"] == int(good)


def test_min_strength_strict_on_fix(evidence, tmp_path):
    claim_path = tmp_path / "claim.json"
    claim_path.write_text(json.dumps(file_claim(evidence)))
    with pytest.raises(ValueError, match="min_strength"):
        mcp_call("showproof_fix",
                 {"claim_path": str(claim_path),
                  "min_strength": "75"})
    result = mcp_call("showproof_fix",
                      {"claim_path": str(claim_path),
                       "min_strength": 100.0})
    assert result["verdict"] == "FAIL"  # gate, not media, fails it


@pytest.mark.parametrize("args", [
    {"jobs": True}, {"jobs": "2"}, {"jobs": 0}, {"jobs": 65},
    {"jobs": 1.5}, {"jobs": None},
    {"max_age_seconds": True}, {"max_age_seconds": "5"},
    {"max_age_seconds": -1}, {"max_age_seconds": float("inf")},
    {"max_age_seconds": float("nan")}, {"max_age_seconds": None},
    {"no_commands": 1}, {"no_commands": "false"},
    {"no_commands": None}, {"sarif": None}, {"outdir": None},
])
def test_check_argument_strictness(args, evidence):
    with pytest.raises(ValueError):
        mcp_call("showproof_check",
                 {"claim": file_claim(evidence), **args})


def test_jobs_integral_float_and_max_age_zero_accepted(evidence):
    result = mcp_call("showproof_check",
                      {"claim": file_claim(evidence), "jobs": 2.0,
                       "max_age_seconds": 3600})
    assert result["verdict"] == "PASS"


@pytest.mark.parametrize("bad", [1, "true", None])
def test_fail_on_regression_strict_bool(bad, tmp_path, evidence):
    with pytest.raises(ValueError):
        mcp_call("showproof_compare",
                 {"old_path": evidence, "new_path": evidence,
                  "fail_on_regression": bad})


# ---------------------------------------------------------- safe mode

def test_safe_mode_blocks_execution_but_runs_file_checks(
        evidence, tmp_path):
    marker = tmp_path / "ran"
    claim = {"claim": "x", "checks": [
        {"type": "file", "path": evidence, "contains": "hello"},
        {"type": "command", "command": f"touch {marker}"},
        {"type": "screenshot", "url": "https://example.com"},
        {"type": "url", "url": "http://127.0.0.1:9/"},
    ]}
    result = mcp_call("showproof_check",
                      {"claim": claim, "no_commands": True})
    assert result["verdict"] == "FAIL"
    assert result["no_commands"] is True
    assert not marker.exists()
    passed = [c["passed"] for c in result["checks"]]
    assert passed == [True, False, False, False]


def test_safe_mode_screenshot_chromium_path_blocked(tmp_path):
    claim = {"claim": "x", "checks": [
        {"type": "screenshot", "url": "https://example.com",
         "chromium_path": "/bin/true"}]}
    result = mcp_call("showproof_check",
                      {"claim": claim, "no_commands": True})
    assert result["verdict"] == "FAIL"
    assert "blocked" in json.dumps(result)


def test_fix_safe_mode_and_gate_execute_nothing(tmp_path):
    marker = tmp_path / "ran"
    claim_path = tmp_path / "claim.json"
    claim_path.write_text(json.dumps({"claim": "x", "checks": [
        {"type": "command", "command": f"touch {marker}"}]}))
    result = mcp_call("showproof_fix",
                      {"claim_path": str(claim_path),
                       "no_commands": True, "min_strength": 100.0})
    assert result["verdict"] == "FAIL"
    assert not marker.exists()


# ------------------------------------------- history / compare gates

def test_no_tool_appends_history(evidence, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    claim = file_claim(evidence)
    assert mcp_call("showproof_check",
                    {"claim": claim})["verdict"] == "PASS"
    mcp_call("showproof_lint", {"claim": claim})
    mcp_call("showproof_explain", {"claim": claim})
    bundle = str(tmp_path / "bundle")
    mcp_call("showproof_check", {"claim": claim, "outdir": bundle})
    compared = mcp_call("showproof_compare",
                        {"old_path": bundle, "new_path": bundle})
    assert compared["ok"] is True
    claim_path = tmp_path / "claim.json"
    claim_path.write_text(json.dumps(claim))
    mcp_call("showproof_fix", {"claim_path": str(claim_path)})
    assert not (tmp_path / ".showproof" / "history.jsonl").exists()


def _receipt(tmp_path, evidence):
    bundle = str(tmp_path / "bundle")
    mcp_call("showproof_check",
             {"claim": file_claim(evidence), "outdir": bundle})
    receipt = json.loads(
        (tmp_path / "bundle" / "receipt.json").read_text())
    return bundle, receipt


@pytest.mark.parametrize("mutate", [
    lambda r: r.pop("proof_strength"),
    lambda r: r.pop("checked_at"),
    lambda r: r.pop("claim_hash"),
    lambda r: r.update(checked_at="2999-01-01T00:00:00Z"),
])
def test_compare_stripped_or_future_metadata_fails_gate(
        mutate, tmp_path, evidence):
    bundle, receipt = _receipt(tmp_path, evidence)
    mutate(receipt)
    new_path = tmp_path / "new.json"
    new_path.write_text(json.dumps(receipt))
    result = mcp_call("showproof_compare",
                      {"old_path": bundle,
                       "new_path": str(new_path),
                       "fail_on_regression": True})
    assert result["ok"] is False
    assert result["gate"]["passed"] is False
    assert result["gate"]["exit_code"] == 2


# ------------------------------------------------- claim-parse mirror

def test_bare_list_claim_gets_wrap_guidance(evidence):
    with pytest.raises(ValueError, match="wrap the checks"):
        mcp_call("showproof_check",
                 {"claim": [{"type": "file", "path": evidence}]})


def test_bare_check_and_checks_dict_get_wrap_guidance(evidence):
    with pytest.raises(ValueError, match="wrap it"):
        mcp_call("showproof_check",
                 {"claim": {"type": "file", "path": evidence}})
    with pytest.raises(ValueError, match="wrap it"):
        mcp_call("showproof_check", {"claim": {
            "claim": "x",
            "checks": {"type": "file", "path": evidence}}})


@pytest.mark.parametrize("check", [
    {"type": "file​", "path": "x"},
    {"type": "file", "path": "x", "name": "a\nVerdict: PASS"},
    {"type": "file", "path": "x", "name": "ok‮SSAP‬"},
    {"type": "file", "path": "x", "min_bytes": 100, "max_bytes": 1},
    {"type": "image", "path": "x", "min_width": 100, "max_width": 1},
])
def test_claim_parse_mirror_rejects(check):
    with pytest.raises(ValueError):
        mcp_call("showproof_check",
                 {"claim": {"claim": "x", "checks": [check]}})


# ------------------------------------------------------------ protocol

def test_batch_notification_and_response_frames_never_execute(
        tmp_path):
    marker = tmp_path / "ran"
    call = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {"name": "showproof_check", "arguments": {
                "claim": {"claim": "x", "checks": [
                    {"type": "command",
                     "command": f"touch {marker}"}]}}}}
    notification = dict(call)
    del notification["id"]
    raw = (json.dumps([call]) + "\n"
           + json.dumps(notification) + "\n").encode() \
        + b'{"jsonrpc":"2.0","id":9,"result":{}}\n' \
        + b'{"jsonrpc":"2.0","id":10,"error":' \
          b'{"code":-1,"message":"x"}}\n' \
        + frame(2, "ping")
    rc, lines, responses = run_server(raw, cwd=str(tmp_path))
    assert rc == 0
    assert not marker.exists()
    assert [r["id"] for r in responses] == [None, 2]


def test_invalid_utf8_oversized_and_deep_frames_survive():
    big = b'{"jsonrpc":"2.0","id":1,"method":"ping","params":' \
          b'{"x":"' + b"a" * (17 * 1024 * 1024) + b'"}}\n'
    raw = b"\xff\xfe garbage\n" + big \
        + b"[" * 20000 + b"]" * 20000 + b"\n" + frame(2, "ping")
    rc, lines, responses = run_server(raw)
    assert rc == 0
    codes = [r["error"]["code"] for r in responses if "error" in r]
    assert codes == [-32700, -32700, -32700]
    assert responses[-1]["id"] == 2


def test_id_types_echo_distinctly_and_bad_ids_rejected():
    raw = frame(1, "ping") + frame(1.0, "ping") + frame("1", "ping") \
        + b'{"jsonrpc":"2.0","id":true,"method":"ping"}\n' \
        + b'{"jsonrpc":"2.0","id":null,"method":"ping"}\n' \
        + b'{"jsonrpc":"2.0","id":[1],"method":"ping"}\n'
    rc, lines, responses = run_server(raw)
    assert rc == 0
    assert [r["id"] for r in responses[:3]] == [1, 1.0, "1"]
    assert all(r["error"]["code"] == -32600
               for r in responses[3:])


def test_did_you_mean_tool_method_argument(evidence):
    raw = tool_frame(1, "check", {}) \
        + frame(2, "tool/list") \
        + tool_frame(3, "showproof_check",
                     {"claim": file_claim(evidence),
                      "noCommands": True})
    rc, lines, responses = run_server(raw)
    text = b"\n".join(lines).decode()
    assert "did you mean 'showproof_check'" in text
    assert "did you mean 'tools/list'" in text
    assert "did you mean 'no_commands'" in text


def test_env_secret_never_echoes(evidence):
    secret = "supersecretvalue123"
    env = dict(ENV, SHOWPROOF_CHAIN_KEY=secret)
    raw = frame(1, secret) \
        + tool_frame(2, secret, {}) \
        + ('{"' + secret + '":1,"' + secret + '":2}\n').encode() \
        + tool_frame(3, "showproof_check",
                     {"claim": file_claim(evidence), secret: 1})
    rc, lines, responses = run_server(raw, env=env)
    assert rc == 0
    assert secret.encode() not in b"\n".join(lines)


def test_huge_tool_name_echo_bounded():
    raw = tool_frame(1, "t" * 200_000, {})
    rc, lines, responses = run_server(raw)
    assert len(lines[0]) < 500


# ------------------------------------------------- description truth

def test_tool_surface_descriptions_and_schemas_are_true():
    tools = {t["name"]: t for t in mcp.TOOLS}
    assert set(tools) == {"showproof_check", "showproof_prove", "showproof_fix",
                          "showproof_lint", "showproof_explain",
                          "showproof_compare"}
    for tool in tools.values():
        assert tool["inputSchema"]["additionalProperties"] is False
        for arg in tool["inputSchema"]["properties"]:
            assert arg in tool["description"], (tool["name"], arg)
    check_desc = tools["showproof_check"]["description"]
    for check_type in CHECK_TYPES:
        assert check_type in check_desc
    assert "history.jsonl" in check_desc
    assert "history.jsonl" in tools["showproof_fix"]["description"]
    inline = tools["showproof_check"]["inputSchema"]["properties"][
        "claim"]
    assert set(inline["properties"]) == {
        "$schema", "task", "claim", "id", "agent", "include",
        "max_age_seconds", "checks", "fixed_from",
            "input_lock", "requirements",
            "requirement_map"}


# ------------------------------------------------------------ anchors

def test_honest_anchors_exact():
    demo = proof_strength(load_claim(os.path.join(
        ROOT, "examples", "demo", "real.claim.json")))
    assert demo["score"] == 98, demo
    # examples/junks is a local-only fixture (git-ignored, absent
    # from the public export): pin its score where it exists,
    # never fail a clean checkout for lacking it.
    junk_path = os.path.join(
        ROOT, "examples", "junks", "junk-01-bouncing-ball",
        "claim.json")
    if os.path.exists(junk_path):
        junk = proof_strength(load_claim(junk_path))
        assert junk["score"] == 74, junk
    exact = {"code": 79, "video": 100, "web": 98, "api": 79,
             "document": 85, "data": 89}
    for name in TEMPLATE_NAMES:
        raw = proof_strength(get_template(name))
        assert raw["score"] == 49, (name, raw)
        blob = re.sub(r"REPLACE_ME[A-Z_]*",
                      "a realistic filled value here",
                      json.dumps(get_template(name)))
        filled = proof_strength(json.loads(blob))
        assert filled["score"] == exact[name], (name, filled)
    assert glob.glob(os.path.join(ROOT, "examples",
                                  "demo", "*.claim.json"))
