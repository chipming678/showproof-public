"""Round-2 integrations: MCP outputSchema/annotations/instructions.

Modern MCP clients validate structuredContent against outputSchema
and use tool annotations to warn before tools that execute or write.
These pin that every tool carries both, with honest hints: lint,
explain and compare run nothing (read-only, closed world); check
and fix execute and may fetch/write (not read-only, open world).
"""
import json
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _rpc(requests):
    env = dict(os.environ, PYTHONPATH=os.path.join(ROOT, "src"))
    proc = subprocess.Popen(
        [sys.executable, "-m", "showproof.mcp"],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE,
        text=True, env=env, cwd=ROOT)
    out = []
    for req in requests:
        proc.stdin.write(json.dumps(req) + "\n")
        proc.stdin.flush()
        out.append(json.loads(proc.stdout.readline()))
    proc.stdin.close()
    assert proc.wait(timeout=10) == 0
    return out


def test_initialize_carries_instructions():
    (resp,) = _rpc([{"jsonrpc": "2.0", "id": 1, "method": "initialize",
                     "params": {"protocolVersion": "2025-03-26"}}])
    result = resp["result"]
    assert "showproof_check" in result["instructions"]
    assert "PASS" in result["instructions"]
    assert result["capabilities"]["tools"]["listChanged"] is False


def test_every_tool_has_output_schema_title_annotations():
    (resp,) = _rpc([{"jsonrpc": "2.0", "id": 1, "method": "tools/list"}])
    tools = resp["result"]["tools"]
    assert len(tools) == 6
    for tool in tools:
        assert tool["title"]
        schema = tool["outputSchema"]
        assert schema["type"] == "object"
        # Open schema: additive receipt fields must not make clients
        # reject valid structuredContent.
        assert schema["additionalProperties"] is True
        ann = tool["annotations"]
        assert set(ann) == {"readOnlyHint", "destructiveHint",
                            "idempotentHint", "openWorldHint"}


def test_annotation_hints_are_honest():
    (resp,) = _rpc([{"jsonrpc": "2.0", "id": 1, "method": "tools/list"}])
    by_name = {t["name"]: t["annotations"]
               for t in resp["result"]["tools"]}
    for name in ("showproof_lint", "showproof_explain",
                 "showproof_compare"):
        assert by_name[name]["readOnlyHint"] is True
        assert by_name[name]["openWorldHint"] is False
        assert by_name[name]["idempotentHint"] is True
    for name in ("showproof_check", "showproof_fix",
                 "showproof_prove"):
        # These execute command checks / write files: a host must
        # not treat them as read-only.
        assert by_name[name]["readOnlyHint"] is False
        assert by_name[name]["openWorldHint"] is True
    assert all(a["destructiveHint"] is False
               for a in by_name.values())


def test_structured_content_matches_output_schema_keys():
    (resp,) = _rpc([{"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                     "params": {"name": "showproof_check",
                                "arguments": {"claim": {
                                    "claim": "x",
                                    "checks": [{"type": "file",
                                                "path": "README.md",
                                                "exists": True}]}}}}])
    result = resp["result"]
    assert result["isError"] is False
    payload = result["structuredContent"]
    assert payload["verdict"] in ("PASS", "FAIL")
    assert isinstance(payload["passed"], int)
    assert isinstance(payload["total"], int)
