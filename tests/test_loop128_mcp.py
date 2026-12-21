"""Loop-128 MCP round 6: adversarial protocol + output paths.

Bug proven then fixed here: `showproof_check` with `outdir` plus
`sarif`/`junit` aimed inside the bundle overwrote bundle-owned
files after the receipt hashed them. `sarif:
<outdir>/evidence/<evidence name>` replaced the bundle's evidence
copy with SARIF, so evidence_map/evidence_sha256 described bytes
no longer in the bundle -- under PASS; a per-check copy name
(`<outdir>/data-<name>`) had the same hole, and a report path
equal to the outdir itself only failed in the writer, after the
checks and the bundle already ran. Report paths at/inside the
outdir are now refused before any check runs; reports go beside
the bundle.

Probed sound and pinned: huge/float/empty-string response-id
preservation, duplicate keys spelled with unicode escapes
(``meth\\u006fd``), resources/prompts as -32601 (capabilities
declare tools only), deeply nested ``_meta`` (5000 levels),
non-finite claim numbers via ``1e999``, and inline-claim
``include`` refusal. Already pinned in earlier rounds, not
repeated: batch/Content-Length rejection, notification
tools/call never executing, cancellation suppression, lenient
initialize/cursor, duplicate ids.
"""
import hashlib
import json
import os
import subprocess
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
ENV = dict(os.environ,
           PYTHONPATH=os.path.abspath(os.path.join(ROOT, "src")))


def run_server(payload: bytes, timeout=30):
    proc = subprocess.run(
        [sys.executable, "-m", "showproof.mcp"], input=payload,
        capture_output=True, timeout=timeout, env=ENV, cwd=ROOT)
    lines = [line for line in proc.stdout.decode().splitlines()
             if line.strip()]
    # stdout purity: every line is one JSON-RPC frame.
    return proc.returncode, [json.loads(line) for line in lines], \
        proc.stderr


def call(msg_id, name, arguments):
    msg = {"jsonrpc": "2.0", "id": msg_id, "method": "tools/call",
           "params": {"name": name, "arguments": arguments}}
    return (json.dumps(msg) + "\n").encode()


def _evidence(tmp_path):
    evidence = tmp_path / "ev.txt"
    evidence.write_text("evidence-body")
    return evidence


def _claim_with_marker(tmp_path, evidence):
    """File check that PASSes plus a command check whose marker
    proves whether any check ran before a refusal."""
    marker = tmp_path / "RAN"
    claim = {"task": "t", "checks": [
        {"type": "file", "path": str(evidence),
         "contains": "evidence"},
        {"type": "command",
         "command": [sys.executable, "-c",
                     f"open({str(marker)!r}, 'w').write('x')"]}]}
    return claim, marker


# ------------------------------------------- report inside bundle

@pytest.mark.parametrize("flag", ["sarif", "junit"])
@pytest.mark.parametrize("inside", [
    "evidence/ev.txt",        # the bundle evidence copy itself
    "evidence/report.out",    # anywhere in the copy area
    "report.out",             # bundle root (per-check copies live here)
    "check-0/image-ev.txt",   # per-check copy area
    "evidence",               # the copy directory itself
    ".",                      # the outdir itself
])
def test_report_at_or_inside_outdir_refused_before_checks(
        tmp_path, flag, inside):
    evidence = _evidence(tmp_path)
    claim, marker = _claim_with_marker(tmp_path, evidence)
    bundle = tmp_path / "bundle"
    report = os.path.normpath(os.path.join(str(bundle), inside))
    rc, out, _ = run_server(call(1, "showproof_check", {
        "claim": claim, "outdir": str(bundle), flag: report}))
    assert rc == 0
    assert out[0]["result"]["isError"] is True
    text = out[0]["result"]["content"][0]["text"]
    assert "inside it" in text or "must not be the outdir" in text
    assert not marker.exists()       # refused before any check ran
    assert not bundle.exists()       # and before the bundle was made


def test_report_inside_outdir_via_dotdot_and_symlink_parent(tmp_path):
    evidence = _evidence(tmp_path)
    claim, marker = _claim_with_marker(tmp_path, evidence)
    bundle = tmp_path / "bundle"
    bundle.mkdir()
    link = tmp_path / "link-to-bundle"
    try:
        os.symlink(bundle, link, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks unavailable")
    spellings = [
        str(tmp_path / "elsewhere" / ".." / "bundle"
            / "evidence" / "ev.txt"),
        str(link / "evidence" / "ev.txt"),
    ]
    payload = b"".join(
        call(i, "showproof_check", {
            "claim": claim, "outdir": str(bundle), "sarif": path})
        for i, path in enumerate(spellings))
    rc, out, _ = run_server(payload)
    assert rc == 0
    assert len(out) == len(spellings)
    assert all(m["result"]["isError"] for m in out)
    assert not marker.exists()
    # A sarif path that IS a symlink to the bundle is the writer's
    # documented neutralisation, not an overwrite: the no-follow
    # writer replaces the link entry itself with the report and
    # the bundle stays intact.
    rc, out, _ = run_server(call(9, "showproof_check", {
        "claim": claim, "outdir": str(bundle), "sarif": str(link)}))
    assert rc == 0
    assert out[0]["result"]["structuredContent"]["verdict"] == "PASS"
    assert not link.is_symlink() and link.is_file()
    assert (bundle / "receipt.json").is_file()
    assert (bundle / "evidence" / "ev.txt").read_text() == \
        "evidence-body"


def test_report_beside_bundle_still_writes_and_copy_hash_holds(tmp_path):
    evidence = _evidence(tmp_path)
    claim = {"task": "t", "checks": [
        {"type": "file", "path": str(evidence),
         "contains": "evidence"}]}
    bundle = tmp_path / "bundle"
    rc, out, _ = run_server(call(1, "showproof_check", {
        "claim": claim, "outdir": str(bundle),
        "sarif": str(tmp_path / "report.sarif"),
        "junit": str(tmp_path / "report.xml")}))
    assert rc == 0
    payload = out[0]["result"]["structuredContent"]
    assert payload["verdict"] == "PASS"
    assert (tmp_path / "report.sarif").is_file()
    assert (tmp_path / "report.xml").is_file()
    # The receipt's evidence hash describes the copy in the bundle.
    copied = bundle / "evidence" / "ev.txt"
    assert copied.read_text() == "evidence-body"
    assert payload["evidence_sha256"]["evidence/ev.txt"] == \
        hashlib.sha256(copied.read_bytes()).hexdigest()


def test_report_without_outdir_unaffected(tmp_path):
    evidence = _evidence(tmp_path)
    claim = {"task": "t", "checks": [
        {"type": "file", "path": str(evidence)}]}
    # A path that merely contains an "evidence" component is fine
    # when no bundle is being written.
    report = tmp_path / "evidence" / "report.sarif"
    report.parent.mkdir()
    rc, out, _ = run_server(call(1, "showproof_check", {
        "claim": claim, "sarif": str(report)}))
    assert rc == 0
    assert out[0]["result"]["structuredContent"]["verdict"] == "PASS"
    assert report.is_file()


# ------------------------------------------------- probed sound

def test_response_id_types_preserved():
    rc, out, _ = run_server(
        b'{"jsonrpc":"2.0","id":123456789012345678901234567890,'
        b'"method":"ping"}\n'
        b'{"jsonrpc":"2.0","id":1.5,"method":"ping"}\n'
        b'{"jsonrpc":"2.0","id":"","method":"ping"}\n'
        b'{"jsonrpc":"2.0","id":"\\u00e9\\u2028","method":"ping"}\n')
    assert rc == 0
    assert [m["id"] for m in out] == [
        123456789012345678901234567890, 1.5, "", "é\u2028"]


def test_duplicate_key_via_unicode_escape_is_parse_error():
    rc, out, _ = run_server(
        b'{"jsonrpc":"2.0","id":1,"method":"ping",'
        b'"meth\\u006fd":"tools/call"}\n'
        b'{"jsonrpc":"2.0","id":2,"method":"ping"}\n')
    assert rc == 0
    assert out[0]["error"]["code"] == -32700
    assert out[1] == {"jsonrpc": "2.0", "id": 2, "result": {}}


def test_undeclared_capability_methods_are_32601():
    payload = b"".join(
        (json.dumps({"jsonrpc": "2.0", "id": i, "method": method})
         + "\n").encode()
        for i, method in enumerate(
            ["resources/list", "resources/read", "prompts/list",
             "prompts/get", "logging/setLevel",
             "completion/complete"]))
    rc, out, _ = run_server(payload)
    assert rc == 0
    assert [m["error"]["code"] for m in out] == [-32601] * 6


def test_deeply_nested_meta_does_not_kill_session():
    deep = "[" * 5000 + "]" * 5000
    frame = ('{"jsonrpc":"2.0","id":1,"method":"ping",'
             '"params":{"_meta":' + deep + '}}\n').encode()
    rc, out, _ = run_server(
        frame + b'{"jsonrpc":"2.0","id":2,"method":"ping"}\n')
    assert rc == 0
    assert [m["id"] for m in out] == [1, 2]
    assert all("result" in m for m in out)


def test_nonfinite_claim_number_via_exponent_rejected(tmp_path):
    evidence = _evidence(tmp_path)
    # 1e999 is valid JSON syntax but not a finite number.
    # Settle 220: since loop210 frame numbers parse strictly
    # like claim JSON, so this is a frame Parse error
    # (-32700, id null -- the frame never became a request),
    # not a tool result; it must never reach claim validation
    # as inf and PASS a bound that compares False both ways.
    frame = (
        '{"jsonrpc":"2.0","id":1,"method":"tools/call","params":'
        '{"name":"showproof_check","arguments":{"claim":'
        '{"task":"t","checks":[{"type":"file","path":'
        + json.dumps(str(evidence))
        + ',"min_bytes":1e999}]}}}}\n').encode()
    ping = b'{"jsonrpc":"2.0","id":2,"method":"ping"}\n'
    rc, out, _ = run_server(frame + ping)
    assert rc == 0
    assert out[0]["id"] is None
    assert "result" not in out[0]
    assert out[0]["error"]["code"] == -32700
    assert "finite" in out[0]["error"]["message"]
    assert out[1] == {"jsonrpc": "2.0", "id": 2, "result": {}}


def test_inline_claim_include_refused(tmp_path):
    evidence = _evidence(tmp_path)
    included = tmp_path / "inc.json"
    marker = tmp_path / "INC_RAN"
    included.write_text(json.dumps({"task": "inc", "checks": [
        {"type": "command",
         "command": [sys.executable, "-c",
                     f"open({str(marker)!r}, 'w').write('x')"]}]}))
    claim = {"task": "t", "include": str(included), "checks": [
        {"type": "file", "path": str(evidence)}]}
    rc, out, _ = run_server(
        call(1, "showproof_check", {"claim": claim}))
    assert rc == 0
    assert out[0]["result"]["isError"] is True
    assert "include" in out[0]["result"]["content"][0]["text"]
    assert not marker.exists()
