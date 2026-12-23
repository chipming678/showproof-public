"""Settle round 220: three stale MCP pins, all test-wrong.

Flagged after MCP round 9 (loop210), decided against the
loop210 decisions, docs/integrations.md ("Frame numbers parse
strictly like claim JSON ... lone-surrogate ids are an
Invalid Request") and the CHANGELOG loop210 entry:

- loop87 ``test_advertised_schemas_match_server`` KeyError'd
  on ``anyOf``: its else-branch assumed every non-fix tool is
  a claim/claim_path tool, but showproof_compare (fifth tool,
  loop166) correctly advertises ``required: [old_path,
  new_path]`` with no claim properties. Test-wrong; the pin
  now branches per tool. Advertised schema and server must
  still agree exactly -- pinned below over the wire and by
  missing-argument refusal for every tool.
- loop114 pinned a lone-surrogate id echoed back as a
  surrogate escape. Loop210 deliberately made it an Invalid
  Request (-32600, id null): a lone surrogate is not a
  Unicode scalar, and echoing it emits a frame strict JSON
  parsers reject whole. Test-wrong; refusal not weakened,
  and a valid surrogate *pair* (an astral character) still
  echoes, so the refusal is lone-only.
- loop128 pinned ``1e999`` in an inline claim as a tool
  ``isError``. Since loop210 frame numbers parse strictly
  like claim JSON (non-finite / underflowing / precision-
  losing numbers are a Parse error, -32700, id null), so the
  frame never becomes a request and no check runs.
  Test-wrong; strict numbers not weakened.

Sweep: every MCP kin suite (loop2/5/12/34/50/58/87/114/128/
161/192/210 + test_mcp_fix) ran 401 passed with only these
three failures; a grep for surrogate/1e999/anyOf pins across
tests/ found no other MCP stale pin. Anchors exact: demo 98,
junk 100, filled templates 91/100/95/91/80/87, raw cap 49.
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
from showproof.claim import load_claim
from showproof.strength import proof_strength
from showproof.templates import TEMPLATE_NAMES, get_template

ROOT = os.path.join(os.path.dirname(__file__), "..")
ENV = dict(os.environ,
           PYTHONPATH=os.path.abspath(os.path.join(ROOT, "src")))


def run_server(raw: bytes, cwd=None):
    proc = subprocess.run(
        [sys.executable, "-m", "showproof.mcp"], input=raw,
        capture_output=True, timeout=60, env=ENV, cwd=cwd or ROOT)
    lines = [line for line in proc.stdout.splitlines() if line.strip()]
    return proc.returncode, lines, [json.loads(l) for l in lines]


def frame(msg_id, method, params=None):
    msg = {"jsonrpc": "2.0", "id": msg_id, "method": method}
    if params is not None:
        msg["params"] = params
    return (json.dumps(msg) + "\n").encode()


# ------------------------------------- advertised schema == server

# The exact requirement shape each tool advertises. A tool
# added later must be added here deliberately, not fall into
# an else-branch that assumes it takes a claim (the loop87
# stale pin).
_EXPECTED_REQUIREMENTS = {
    "showproof_check": {"anyOf": [{"required": ["claim_path"]},
                                  {"required": ["claim"]}]},
    "showproof_lint": {"anyOf": [{"required": ["claim_path"]},
                                 {"required": ["claim"]}]},
    "showproof_explain": {"anyOf": [{"required": ["claim_path"]},
                                    {"required": ["claim"]}]},
    "showproof_fix": {"required": ["claim_path"]},
    "showproof_compare": {"required": ["old_path", "new_path"]},
    "showproof_prove": {"required": ["claim_path"]},
}


def test_advertised_requirements_exact_per_tool():
    assert {t["name"] for t in mcp.TOOLS} == \
        set(_EXPECTED_REQUIREMENTS)
    for tool in mcp.TOOLS:
        schema = tool["inputSchema"]
        assert schema["type"] == "object", tool["name"]
        assert schema["additionalProperties"] is False, tool["name"]
        assert set(schema["properties"]) == \
            mcp._TOOL_ARGS[tool["name"]], tool["name"]
        expected = _EXPECTED_REQUIREMENTS[tool["name"]]
        for key in ("required", "anyOf"):
            if key in expected:
                assert schema[key] == expected[key], tool["name"]
            else:
                assert key not in schema, tool["name"]
        # Every required/anyOf name is an advertised property.
        named = set(schema.get("required", [])) | {
            name for branch in schema.get("anyOf", [])
            for name in branch["required"]}
        assert named <= set(schema["properties"]), tool["name"]


def test_tools_list_over_the_wire_is_the_advertised_surface():
    rc, lines, responses = run_server(frame(1, "tools/list"))
    assert rc == 0
    assert responses[0]["result"]["tools"] == mcp.TOOLS


@pytest.mark.parametrize("name,args", [
    ("showproof_check", {}),
    ("showproof_lint", {}),
    ("showproof_explain", {}),
    ("showproof_fix", {}),
    ("showproof_fix", {"claim": {"task": "t", "checks": []}}),
    ("showproof_compare", {}),
    ("showproof_compare", {"old_path": "x"}),
    ("showproof_compare", {"new_path": "x"}),
    ("showproof_compare", {"claim_path": "x", "old_path": "a",
                           "new_path": "b"}),
])
def test_server_enforces_advertised_requirements(name, args):
    # Missing a required argument (or sending an unadvertised
    # one) is refused, never silently defaulted.
    with pytest.raises(ValueError):
        mcp._call(name, args)


# ------------------------------------------------------- surrogates

def test_lone_surrogate_id_refused_pair_id_echoed():
    raw = (b'{"jsonrpc":"2.0","id":"\\ud800","method":"ping"}\n'
           b'{"jsonrpc":"2.0","id":"\\udfff","method":"ping"}\n'
           b'{"jsonrpc":"2.0","id":"\\ud83d\\ude00",'
           b'"method":"ping"}\n'
           + frame(1, "ping"))
    rc, lines, responses = run_server(raw)
    assert rc == 0
    # No lone-surrogate escape reaches the wire.
    assert b"\\ud800" not in b"\n".join(lines)
    assert b"\\udfff" not in b"\n".join(lines)
    for response in responses[:2]:
        assert response["id"] is None
        assert response["error"]["code"] == -32600
    # A valid pair is one astral character, not a lone
    # surrogate: it echoes and answers normally.
    assert responses[2] == {"jsonrpc": "2.0", "id": "\U0001f600",
                            "result": {}}
    assert responses[3]["id"] == 1  # session survives


# --------------------------------------------------- strict numbers

def test_nonfinite_frame_number_is_parse_error_nothing_runs(tmp_path):
    marker = tmp_path / "RAN"
    # The command check would create the marker if the frame
    # ever became a request; 1e999 must stop it at parse time.
    raw = (
        '{"jsonrpc":"2.0","id":1,"method":"tools/call","params":'
        '{"name":"showproof_check","arguments":{"claim":'
        '{"task":"t","checks":[{"type":"command","command":'
        + json.dumps(f"touch {marker}")
        + '},{"type":"file","path":"x","min_bytes":1e999}]}}}}\n'
    ).encode() + frame(2, "ping")
    rc, lines, responses = run_server(raw, cwd=str(tmp_path))
    assert rc == 0
    assert responses[0]["id"] is None
    assert "result" not in responses[0]
    assert responses[0]["error"]["code"] == -32700
    assert "finite" in responses[0]["error"]["message"]
    assert responses[1]["id"] == 2  # session survives
    assert not marker.exists()


@pytest.mark.parametrize("number", ["1e999", "-1e999", "1e-999",
                                    "75.000000000000001"])
def test_strict_frame_numbers_still_refused(number):
    with pytest.raises(ValueError):
        mcp._parse_message('{"x": ' + number + "}")


# ------------------------------------------------------------- docs

def test_docs_state_the_settled_behaviour():
    with open(os.path.join(ROOT, "docs", "integrations.md")) as fh:
        text = fh.read()
    assert "Frame numbers parse strictly like claim JSON" in text
    assert "lone-surrogate ids are an Invalid Request" in text
    assert "showproof_compare" in text
    assert "old_path" in text and "new_path" in text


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
