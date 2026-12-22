"""Loop 192 MCP round 8: compare ok, receipt_version, null args.

New surface since round 7: showproof_compare (fifth tool),
badge/fix min_strength, receipt_version. Defects proven:

- Plain showproof_compare ok/isError used a hand-rolled subset
  of the regression gate: a lowered/removed strength gate,
  swapped timestamps, a missing claim hash, and a changed claim
  with no recorded strength all read ok=true though
  --fail-on-regression refuses them.
- Compare ignored receipt_version entirely: a future/malformed
  version (2, 0, "1", 1.0, true, null) diffed and gated as a
  clean PASS.
- Explicit null MCP arguments silently dropped gates/writers
  (min_strength/max_age_seconds/sarif/junit/outdir) while
  jobs/no_commands already refused null.

Pinned sound: fix min_strength parity, structuredContent/text
identity, framing edges, initialize negotiation, notification
storms, concurrent compares, schema strictness.
"""
import io
import json
import os
import sys
import threading

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof import mcp  # noqa: E402
from showproof.compare import (compare_gate, compare_receipts,  # noqa: E402
                               format_compare)
from showproof.mcp import TOOLS, _call, _tool_result  # noqa: E402

PASS1 = [{"type": "file", "name": "a", "status": "pass"}]


def _receipt(checks=PASS1, strength=80, gate=None, **extra):
    passed = sum(1 for c in checks if c["status"] == "pass")
    receipt = {
        "task": "t",
        "verdict": "PASS" if checks and passed == len(checks)
        else "FAIL",
        "passed": passed, "total": len(checks),
        "checked_at": "2026-12-15T01:00:00Z",
        # valid sha256 shape; "h1" is malformed, flags inconsistent
        "claim_hash": "a" * 64,
        "proof_strength": {"score": strength},
        "checks": checks,
    }
    if gate is not None:
        receipt["strength_gate"] = gate
        if not gate["passed"]:
            receipt["verdict"] = "FAIL"
    receipt.update(extra)
    return receipt


def _write(tmp_path, name, receipt):
    path = tmp_path / name
    path.write_text(json.dumps(receipt), encoding="utf-8")
    return str(path)


def _compare(tmp_path, old, new, **kw):
    return _call("showproof_compare", {
        "old_path": _write(tmp_path, "old.json", old),
        "new_path": _write(tmp_path, "new.json", new), **kw})


# --- compare ok mirrors the gate ------------------------------------

def test_compare_gate_lowered_plain_not_ok(tmp_path):
    old = _receipt(strength=50, gate={
        "min_strength": 80, "score": 50, "passed": False})
    new = _receipt(strength=50,
                   checked_at="2026-12-15T02:00:00Z")
    payload = _compare(tmp_path, old, new)
    assert payload["strength_gate_lowered"] is True
    assert payload["new"]["verdict"] == "PASS"
    assert payload["ok"] is False
    assert _tool_result(payload)["isError"] is True
    assert "gate" not in payload  # detail only when requested


@pytest.mark.parametrize("mutate", [
    # swapped timestamps (arguments backwards)
    lambda old, new: old.update(
        checked_at="2026-12-15T03:00:00Z"),
    # missing claim hash
    lambda old, new: old.pop("claim_hash"),
    # claim changed, strength unrecorded
    lambda old, new: (old.pop("proof_strength"),
                      new.pop("proof_strength"),
                      new.update(claim_hash="h2")),
])
def test_compare_untrustworthy_plain_not_ok(tmp_path, mutate):
    old, new = _receipt(), _receipt(
        checked_at="2026-12-15T02:00:00Z")
    mutate(old, new)
    payload = _compare(tmp_path, old, new)
    assert payload["ok"] is False
    assert _tool_result(payload)["isError"] is True
    gated = _compare(tmp_path, old, new, fail_on_regression=True)
    assert gated["gate"]["exit_code"] == 2
    assert gated["ok"] is False


def test_compare_clean_fix_still_ok(tmp_path):
    old = _receipt([{"type": "file", "name": "a",
                     "status": "fail"}])
    new = _receipt(checked_at="2026-12-15T02:00:00Z")
    payload = _compare(tmp_path, old, new)
    assert payload["ok"] is True
    assert _tool_result(payload)["isError"] is False
    gated = _compare(tmp_path, old, new, fail_on_regression=True)
    assert gated["gate"] == {"passed": True, "exit_code": 0,
                             "reason": None}


# --- receipt_version -------------------------------------------------

@pytest.mark.parametrize("version", [2, 0, -1, 999, "1", 1.0,
                                     True, None, [1]])
def test_receipt_version_unknown_is_inconsistent(version):
    old = _receipt(receipt_version=version)
    new = _receipt(receipt_version=version,
                   checked_at="2026-12-15T02:00:00Z")
    report = compare_receipts(old, new)
    assert report["inconsistent"] is True
    assert compare_gate(report)[0] == 2


def test_receipt_version_one_and_absent_are_sound():
    for extra in ({"receipt_version": 1}, {}):
        report = compare_receipts(
            _receipt(**extra),
            _receipt(checked_at="2026-12-15T02:00:00Z", **extra))
        assert report["inconsistent"] is False
        assert compare_gate(report)[0] == 0
        assert report["new"]["receipt_version"] == \
            extra.get("receipt_version")


def test_receipt_version_future_named_in_text_and_mcp(tmp_path):
    old = _receipt(receipt_version=2)
    new = _receipt(receipt_version=2,
                   checked_at="2026-12-15T02:00:00Z")
    text = format_compare(compare_receipts(old, new))
    assert "receipt_version 2" in text
    payload = _compare(tmp_path, old, new)
    assert payload["ok"] is False
    assert payload["new"]["receipt_version"] == 2


# --- explicit null arguments -----------------------------------------

def _claim(tmp_path):
    evidence = tmp_path / "out.txt"
    evidence.write_text("hello world\n", encoding="utf-8")
    return {"task": "write out", "checks": [
        {"type": "file", "path": str(evidence),
         "contains": "hello"}]}


@pytest.mark.parametrize("name,extra", [
    ("showproof_check", {"min_strength": None}),
    ("showproof_check", {"max_age_seconds": None}),
    ("showproof_check", {"sarif": None}),
    ("showproof_check", {"junit": None}),
    ("showproof_check", {"outdir": None}),
    ("showproof_check", {"jobs": None}),
    ("showproof_check", {"no_commands": None}),
    ("showproof_check", {"claim_path": None}),
    ("showproof_lint", {"min_strength": None}),
    ("showproof_fix", {"min_strength": None}),
    ("showproof_fix", {"outdir": None}),
])
def test_explicit_null_argument_never_drops_gate(tmp_path, name,
                                                 extra):
    claim = _claim(tmp_path)
    claim_path = _write(tmp_path, "claim.json", claim)
    args = {"claim_path": claim_path} if name == "showproof_fix" \
        else {"claim": claim}
    args.update(extra)
    with pytest.raises(ValueError, match="must not be null"):
        _call(name, args)


def test_explicit_null_compare_arguments(tmp_path):
    path = _write(tmp_path, "r.json", _receipt())
    for extra in ({"old_path": None}, {"new_path": None},
                  {"fail_on_regression": None}):
        args = {"old_path": path, "new_path": path}
        args.update(extra)
        with pytest.raises(ValueError, match="must not be null"):
            _call("showproof_compare", args)


# --- pinned sound ------------------------------------------------------

def test_fix_min_strength_parity(tmp_path):
    claim_path = _write(tmp_path, "claim.json", _claim(tmp_path))
    gated = _call("showproof_fix", {"claim_path": claim_path,
                                    "min_strength": 100})
    assert gated["verdict"] == "FAIL"
    assert gated["after"]["verdict"] == "FAIL"
    assert _tool_result(gated)["isError"] is True
    # Integral float is the same gate, like check/lint.
    floated = _call("showproof_fix", {"claim_path": claim_path,
                                      "min_strength": 100.0})
    assert floated["verdict"] == "FAIL"
    ungated = _call("showproof_fix", {"claim_path": claim_path,
                                      "min_strength": 0})
    assert ungated["verdict"] == "PASS"
    assert _tool_result(ungated)["isError"] is False


def test_structured_content_matches_text(tmp_path):
    claim = _claim(tmp_path)
    payload = _call("showproof_check",
                    {"claim": claim, "min_strength": 100})
    assert payload["verdict"] == "FAIL"  # gate, checks pass
    result = _tool_result(payload)
    assert result["isError"] is True
    assert json.loads(result["content"][0]["text"]) == \
        result["structuredContent"]
    compared = _compare(tmp_path, _receipt(), _receipt(
        checked_at="2026-12-15T02:00:00Z"))
    result = _tool_result(compared)
    assert json.loads(result["content"][0]["text"]) == \
        result["structuredContent"]


def test_schema_strictness_all_tools():
    assert [t["name"] for t in TOOLS] == [
        "showproof_check", "showproof_prove", "showproof_fix", "showproof_lint",
        "showproof_explain", "showproof_compare"]
    for tool in TOOLS:
        schema = tool["inputSchema"]
        assert schema["additionalProperties"] is False
        props = schema["properties"]
        if "min_strength" in props:
            assert props["min_strength"]["type"] == "integer"
            assert props["min_strength"]["minimum"] == 0
            assert props["min_strength"]["maximum"] == 100
        if "jobs" in props:
            assert props["jobs"]["minimum"] == 1
            assert props["jobs"]["maximum"] == 64
    compare = TOOLS[-1]["inputSchema"]
    assert compare["required"] == ["old_path", "new_path"]
    assert compare["properties"]["fail_on_regression"][
        "type"] == "boolean"
    # Description names every engine check type, no more, no less.
    from showproof.claim import CHECK_TYPES
    description = TOOLS[0]["description"]
    for check_type in CHECK_TYPES:
        assert check_type in description


def _serve(raw: bytes):
    old_in, old_out = sys.stdin, sys.stdout
    sys.stdin = io.TextIOWrapper(io.BytesIO(raw))
    sys.stdout = io.StringIO()
    try:
        rc = mcp.main([])
        out = sys.stdout.getvalue()
    finally:
        sys.stdin, sys.stdout = old_in, old_out
    return rc, [json.loads(line) for line in out.splitlines()
                if line.strip()]


def test_framing_crlf_partial_line_and_bad_utf8():
    rc, frames = _serve(
        b'{"jsonrpc":"2.0","id":1,"method":"ping"}\r\n'
        b'\xff\xfe garbage\n'
        b'{"jsonrpc":"2.0","id":2,"method":"ping"}')  # no \n at EOF
    assert rc == 0
    assert [f.get("id") for f in frames] == [1, None, 2]
    assert frames[1]["error"]["code"] == -32700


def test_initialize_future_version_negotiates_down():
    rc, frames = _serve(
        b'{"jsonrpc":"2.0","id":1,"method":"initialize",'
        b'"params":{"protocolVersion":"2099-01-01"}}\n'
        b'{"jsonrpc":"2.0","id":2,"method":"initialize",'
        b'"params":{"protocolVersion":123}}\n'
        b'{"jsonrpc":"2.0","id":3,"method":"initialize",'
        b'"params":{"protocolVersion":"2024-11-05"}}\n')
    assert rc == 0
    versions = [f["result"]["protocolVersion"] for f in frames]
    assert versions == ["2025-06-18", "2025-06-18", "2024-11-05"]


def test_notification_storm_answered_once():
    raw = b"".join(
        b'{"jsonrpc":"2.0","method":"notifications/initialized"}\n'
        for _ in range(500))
    rc, frames = _serve(
        raw + b'{"jsonrpc":"2.0","id":9,"method":"ping"}\n')
    assert rc == 0
    assert [f["id"] for f in frames] == [9]


def test_concurrent_compares(tmp_path):
    path = _write(tmp_path, "r.json", _receipt())
    results = []
    threads = [threading.Thread(target=lambda: results.append(
        _call("showproof_compare",
              {"old_path": path, "new_path": path})["ok"]))
        for _ in range(16)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert results == [True] * 16
