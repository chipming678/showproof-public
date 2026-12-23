"""Loop cycle-245 adversarial tests: MCP server, round 10.

Defects proven before fixing:

- The builtin fallback verifier spawned command checks
  directly, so a setsid/double-fork daemon with closed pipes
  escaped a PASS and wrote afterwards -- the exact shape the
  engine's subreaper supervisor closed in loop229. The
  builtin now runs commands under its own self-contained
  subreaper anchor on Linux (spawn-on-SIGTERM and
  timeout/TERM-ignoring leaders included), kills lingering
  descendants, and names the kill in the detail.
- Output preflight lagged the CLI guard: sarif/junit/outdir
  spellings the writers cannot place (``nope/../out.sarif``,
  trailing slash) failed only in the writer, after command
  checks ran; a regular file at ``outdir/evidence``, a
  readonly report parent / bundle / evidence dir likewise.
  Spellings normalise like the CLI, and evidence-dir shape
  plus writability refuse before any check. The
  bundle-interior comparison case-folded only, so an
  NFD-spelled report path into an NFC bundle dir passed the
  guard the CLI refuses; it NFC-folds now.
- NUL/lone-surrogate path arguments (sarif/junit/outdir/
  old_path/new_path) died with a bare "embedded null byte"
  (compare echoed the raw NUL); every path argument now
  refuses up front naming the field.
- A frame that was both a request and a response (method
  plus result/error) dispatched on method -- tools/call
  executed -- while a client/proxy classifying by the
  result member read it as a response. Ambiguous frames
  are Invalid Request and never run.

Pinned sound: batch frames, id types/correlation, error
codes, argument type confusion (bool/float/huge/string/null
gates), deep inline nesting, safe mode (command/screenshot/
loopback+metadata url blocked, nothing executed),
min_strength weak-PASS renders FAIL/isError on check/fix/
lint, secret masking on explain/lint/check/compare frames,
invisible-set parity with the engine (loop228 sync holds),
tool schemas/descriptions naming the enforced surface.
Anchors exact: demo 98, junk 100, templates 91/100/95/91/
80/87, raw cap 49.
"""
import glob
import json
import os
import re
import subprocess
import sys
import time
import unicodedata

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import pytest

from showproof import checks, mcp
from showproof.claim import load_claim
from showproof.mcp import _builtin_verify, _call, _tool_result
from showproof.strength import proof_strength
from showproof.templates import TEMPLATE_NAMES, get_template

ROOT = os.path.join(os.path.dirname(__file__), "..")
ENV = dict(os.environ,
           PYTHONPATH=os.path.abspath(os.path.join(ROOT, "src")))
LINUX = sys.platform.startswith("linux") and os.path.isdir("/proc")
PY = sys.executable


def run_server(raw: bytes, cwd=None, timeout=60):
    proc = subprocess.run(
        [PY, "-m", "showproof.mcp"], input=raw,
        capture_output=True, timeout=timeout, env=ENV,
        cwd=cwd or ROOT)
    lines = [line for line in proc.stdout.splitlines()
             if line.strip()]
    return proc.returncode, [json.loads(l) for l in lines]


def frame(msg_id, method, params=None, extra=None):
    msg = {"jsonrpc": "2.0", "id": msg_id, "method": method}
    if params is not None:
        msg["params"] = params
    if extra:
        msg.update(extra)
    return (json.dumps(msg) + "\n").encode()


def marker_claim(marker):
    return {"task": "t", "checks": [{
        "type": "command",
        "command": [PY, "-c",
                    f"open({str(marker)!r}, 'w').write('ran')"]}]}


# ------------------------------------------- builtin daemon escape

def _daemon_leader(marker):
    daemon = ("import time;time.sleep(1.0);"
              f"open({str(marker)!r},'w').write('x')")
    return ("import subprocess,sys;"
            f"subprocess.Popen([sys.executable,'-c',{daemon!r}],"
            "stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,"
            "stderr=subprocess.DEVNULL,start_new_session=True);"
            "print('done')")


@pytest.mark.skipif(not LINUX, reason="subreaper anchor is Linux")
def test_builtin_daemon_does_not_escape_pass(tmp_path):
    marker = tmp_path / "escaped.txt"
    result = _builtin_verify({"task": "t", "checks": [{
        "type": "command",
        "command": [PY, "-c", _daemon_leader(marker)],
        "stdout_contains": "done"}]})
    assert result["verdict"] == "PASS", result
    assert "lingering" in result["checks"][0]["detail"]
    time.sleep(1.6)
    assert not marker.exists()


@pytest.mark.skipif(not LINUX, reason="subreaper anchor is Linux")
def test_builtin_spawn_on_sigterm_daemon_killed_on_timeout(tmp_path):
    marker = tmp_path / "escaped.txt"
    daemon = ("import time;time.sleep(1.0);"
              f"open({str(marker)!r},'w').write('x')")
    code = (
        "import signal,subprocess,sys,time\n"
        "def h(sig,frm):\n"
        f"    subprocess.Popen([sys.executable,'-c',{daemon!r}],"
        "stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,"
        "stderr=subprocess.DEVNULL,start_new_session=True)\n"
        "    sys.exit(0)\n"
        "signal.signal(signal.SIGTERM,h)\n"
        "time.sleep(30)\n")
    result = _builtin_verify({"task": "t", "checks": [{
        "type": "command", "command": [PY, "-c", code],
        "timeout": 0.5}]})
    assert result["verdict"] == "FAIL"
    assert "timed out" in result["checks"][0]["detail"]
    time.sleep(1.6)
    assert not marker.exists()


@pytest.mark.skipif(not LINUX, reason="subreaper anchor is Linux")
def test_builtin_term_ignoring_leader_times_out(tmp_path):
    result = _builtin_verify({"task": "t", "checks": [{
        "type": "command",
        "command": [PY, "-c",
                    "import signal,time;"
                    "signal.signal(signal.SIGTERM,"
                    "signal.SIG_IGN);time.sleep(30)"],
        "timeout": 0.5}]})
    assert result["verdict"] == "FAIL"
    assert "timed out" in result["checks"][0]["detail"]


def test_builtin_command_shapes_still_honest():
    ok = _builtin_verify({"task": "t", "checks": [{
        "type": "command", "command": "echo shell-ok",
        "stdout_contains": "shell-ok"}]})
    assert ok["verdict"] == "PASS", ok
    missing = _builtin_verify({"task": "t", "checks": [{
        "type": "command",
        "command": ["definitely-not-a-real-prog-xyz"]}]})
    assert missing["verdict"] == "FAIL"
    assert "could not run" in missing["checks"][0]["detail"]
    assert "No such file" in missing["checks"][0]["detail"]
    code = _builtin_verify({"task": "t", "checks": [{
        "type": "command",
        "command": [PY, "-c", "import sys;sys.exit(3)"],
        "expect_exit": 3}]})
    assert code["verdict"] == "PASS", code


# ---------------------------------------------- output preflight

@pytest.mark.parametrize("field", ["sarif", "junit", "outdir"])
@pytest.mark.parametrize("bad", ["x\x00y", "x\ud800y"])
def test_output_nul_surrogate_refused_before_checks(
        tmp_path, field, bad):
    marker = tmp_path / "ran.txt"
    with pytest.raises(ValueError, match=field):
        _call("showproof_check", {
            "claim": marker_claim(marker),
            field: str(tmp_path / bad)})
    assert not marker.exists()


@pytest.mark.parametrize("tool,args", [
    ("showproof_compare", {"old_path": "x\x00", "new_path": "y"}),
    ("showproof_compare", {"old_path": "x", "new_path": "y\ud800"}),
    ("showproof_fix", {"claim_path": "x\x00.json"}),
    ("showproof_lint", {"claim_path": "x\ud800.json"}),
])
def test_path_args_nul_surrogate_named(tool, args):
    with pytest.raises(ValueError, match="NUL byte or lone surrogate"):
        _call(tool, args)


def test_output_spellings_normalise_like_cli(tmp_path):
    marker = tmp_path / "ran.txt"
    result = _call("showproof_check", {
        "claim": marker_claim(marker),
        "sarif": str(tmp_path / "nope" / ".." / "out.sarif"),
        "junit": str(tmp_path / "out.xml") + "/"})
    assert result["verdict"] == "PASS", result
    assert (tmp_path / "out.sarif").is_file()
    assert (tmp_path / "out.xml").is_file()
    assert not (tmp_path / "nope").exists()


def test_bundle_evidence_file_refused_before_checks(tmp_path):
    bundle = tmp_path / "bundle"
    bundle.mkdir()
    (bundle / "evidence").write_text("a file, not a dir")
    marker = tmp_path / "ran.txt"
    with pytest.raises(ValueError, match="evidence bundle path"):
        _call("showproof_check", {
            "claim": marker_claim(marker),
            "outdir": str(bundle)})
    assert not marker.exists()


@pytest.mark.parametrize("shape", ["sarif-parent", "bundle",
                                   "bundle-evidence"])
def test_unwritable_output_refused_before_checks(tmp_path, shape):
    marker = tmp_path / "ran.txt"
    args = {"claim": marker_claim(marker)}
    chmod_back = []
    if shape == "sarif-parent":
        parent = tmp_path / "ro"
        parent.mkdir()
        args["sarif"] = str(parent / "out.sarif")
        chmod_back.append(parent)
    elif shape == "bundle":
        bundle = tmp_path / "bundle"
        bundle.mkdir()
        args["outdir"] = str(bundle)
        chmod_back.append(bundle)
    else:
        bundle = tmp_path / "bundle"
        (bundle / "evidence").mkdir(parents=True)
        args["outdir"] = str(bundle)
        chmod_back.append(bundle / "evidence")
    for path in chmod_back:
        os.chmod(path, 0o555)
    if all(os.access(p, os.W_OK | os.X_OK) for p in chmod_back):
        for path in chmod_back:
            os.chmod(path, 0o755)
        pytest.skip("directory modes do not bind this user")
    try:
        with pytest.raises(ValueError, match="not writable"):
            _call("showproof_check", args)
        assert not marker.exists()
    finally:
        for path in chmod_back:
            os.chmod(path, 0o755)


def test_fix_unwritable_outdir_refused_before_repair(tmp_path):
    evidence = tmp_path / "ev.txt"
    evidence.write_text("hello evidence")
    claim_path = tmp_path / "claim.json"
    claim_path.write_text(json.dumps({"task": "t", "checks": [{
        "type": "file", "path": "ev.txt",
        "contains": "hello"}]}))
    bundle = tmp_path / "bundle"
    bundle.mkdir()
    (bundle / "evidence").write_text("a file")
    with pytest.raises(ValueError, match="evidence bundle path"):
        _call("showproof_fix", {"claim_path": str(claim_path),
                                "outdir": str(bundle)})


def test_report_nfd_inside_nfc_bundle_refused(tmp_path):
    bundle = tmp_path / unicodedata.normalize(
        "NFC", "café-bundle")
    bundle.mkdir()
    marker = tmp_path / "ran.txt"
    sarif = unicodedata.normalize(
        "NFD", str(bundle / "evil.sarif"))
    with pytest.raises(ValueError, match="inside it"):
        _call("showproof_check", {
            "claim": marker_claim(marker),
            "outdir": str(bundle), "sarif": sarif})
    assert not marker.exists()


# ------------------------------------------------ protocol edges

def test_request_response_hybrid_never_executes(tmp_path):
    marker = tmp_path / "ran.txt"
    call = {"name": "showproof_check",
            "arguments": {"claim": marker_claim(marker)}}
    raw = b"".join([
        frame(1, "tools/call", call, {"result": {"ok": True}}),
        frame(2, "tools/call", call,
              {"error": {"code": 1, "message": "x"}}),
        frame(3, "ping", None, {"result": {}}),
        # Notification-shaped hybrid: silently dropped.
        (json.dumps({"jsonrpc": "2.0", "method": "tools/call",
                     "params": call, "result": {}}) + "\n"
         ).encode(),
        frame(4, "ping"),
    ])
    rc, msgs = run_server(raw, cwd=str(tmp_path))
    assert rc == 0
    by_id = {m["id"]: m for m in msgs}
    for msg_id in (1, 2, 3):
        assert by_id[msg_id]["error"]["code"] == -32600, by_id
    assert by_id[4]["result"] == {}
    assert not marker.exists()


def test_batch_and_id_shapes_and_error_codes():
    raw = b"".join([
        b'[{"jsonrpc":"2.0","id":1,"method":"ping"}]\n',
        frame(True, "ping"),
        frame(None, "ping"),
        frame(1.5, "ping"),
        frame("1", "ping"),
        frame(10 ** 40, "ping"),
        b'{"jsonrpc":"2.0","id":1e999,"method":"ping"}\n',
        frame(7, "nope/method"),
        frame(8, "tools/call", {"name": "nope"}),
        frame(9, "tools/call", {"name": 3}),
        frame(10, "tools/call",
              {"name": "showproof_check", "arguments": [1]}),
        frame(11, "ping", "not-an-object"),
    ])
    rc, msgs = run_server(raw)
    assert rc == 0
    codes = [m.get("error", {}).get("code") for m in msgs]
    assert codes[:3] == [-32600, -32600, -32600], msgs
    assert msgs[3]["id"] == 1.5 and msgs[3]["result"] == {}
    assert msgs[4]["id"] == "1" and msgs[4]["result"] == {}
    assert msgs[5]["id"] == 10 ** 40
    assert codes[6:] == [-32700, -32601, -32602, -32602,
                         -32602, -32602], msgs


# ------------------------------------------- argument confusion

def test_argument_type_confusion_refused(tmp_path):
    evidence = tmp_path / "ev.txt"
    evidence.write_text("hello")
    weak = {"task": "t", "checks": [{
        "type": "file", "path": str(evidence), "exists": True}]}
    bad = [
        {"jobs": True}, {"jobs": 2.5}, {"jobs": 10 ** 100},
        {"jobs": "2"}, {"jobs": None},
        {"min_strength": True}, {"min_strength": 75.5},
        {"min_strength": 10 ** 100}, {"min_strength": "75"},
        {"max_age_seconds": True},
        {"max_age_seconds": 10 ** 400},
        {"max_age_seconds": float("nan")},
        {"max_age_seconds": float("inf")},
        {"max_age_seconds": "5"},
        {"no_commands": 1}, {"no_commands": "false"},
        {"sarif": None}, {"outdir": 3}, {"claim_path": 3},
    ]
    for extra in bad:
        args = {"claim": weak, **extra}
        if "claim_path" in extra:
            args.pop("claim")
        with pytest.raises(ValueError):
            _call("showproof_check", args)
    # Integral floats are JSON-Schema integers: accepted.
    ok = _call("showproof_check", {
        "claim": weak, "jobs": 2.0, "min_strength": 0.0})
    assert ok["verdict"] == "PASS"
    deep = []
    cursor = deep
    for _ in range(300):
        nxt = []
        cursor.append(nxt)
        cursor = nxt
    with pytest.raises(ValueError, match="deep"):
        _call("showproof_check", {"claim": {
            "task": "t", "checks": [{
                "type": "json", "path": str(evidence),
                "key": "a", "equals": deep}]}})


# --------------------------------------- gates, safe mode, secrets

def test_min_strength_weak_pass_fails_everywhere(tmp_path):
    evidence = tmp_path / "ev.txt"
    evidence.write_text("hello")
    weak = {"task": "t", "checks": [{
        "type": "file", "path": str(evidence), "exists": True}]}
    for tool, args in (
            ("showproof_check",
             {"claim": weak, "min_strength": 100}),
            ("showproof_lint",
             {"claim": weak, "min_strength": 100})):
        result = _tool_result(_call(tool, args))
        assert result["isError"] is True, (tool, result)
    claim_path = tmp_path / "claim.json"
    claim_path.write_text(json.dumps(weak))
    result = _tool_result(_call("showproof_fix", {
        "claim_path": str(claim_path), "min_strength": 100}))
    assert result["isError"] is True
    assert result["structuredContent"]["after"]["verdict"] \
        == "FAIL"


def test_safe_mode_blocks_without_executing(tmp_path):
    marker = tmp_path / "ran.txt"
    claim = {"task": "t", "checks": [
        {"type": "command",
         "command": [PY, "-c",
                     f"open({str(marker)!r},'w')"]},
        {"type": "screenshot",
         "url": "https://example.com/",
         "path": str(tmp_path / "s.png")},
        {"type": "url", "url": "http://127.0.0.1:9/x"},
        {"type": "url",
         "url": "http://169.254.169.254/latest/meta-data/"},
    ]}
    result = _call("showproof_check",
                   {"claim": claim, "no_commands": True})
    assert result["verdict"] == "FAIL"
    assert result["no_commands"] is True
    assert not marker.exists()
    assert not (tmp_path / "s.png").exists()
    for check in result["checks"]:
        assert check["passed"] is False
        assert "blocked by --no-commands" in \
            " ".join(check["failures"]), check


def test_secret_masking_every_tool_surface(tmp_path, monkeypatch):
    secret = "supersecretvalue123"
    monkeypatch.setenv("MY_API_TOKEN", secret)
    evidence = tmp_path / "ev.txt"
    evidence.write_text("hello world evidence")
    claim = {"task": f"done Bearer {secret}", "checks": [
        {"type": "file", "name": f"check {secret}",
         "path": str(evidence), "contains": "hello"},
        {"type": "command", "name": "cmd",
         "command": [PY, "-c", f"print({secret!r})"],
         "env": {"MY_API_TOKEN": secret},
         "stdout_contains": "supersecret"},
        {"type": "url", "name": "u",
         "url": f"https://example.com/?api_key={secret}",
         "contains": "x"}]}
    for tool, args in (
            ("showproof_explain", {"claim": claim}),
            ("showproof_lint", {"claim": claim}),
            ("showproof_check",
             {"claim": claim, "no_commands": True})):
        frame_text = json.dumps(_tool_result(_call(tool, args)))
        assert secret not in frame_text, tool
    for name in ("old", "new"):
        bundle = tmp_path / name
        bundle.mkdir()
        (bundle / "receipt.json").write_text(json.dumps({
            "receipt_version": 1, "claim": f"task {secret}",
            "verdict": "PASS", "passed": 1, "total": 1,
            "claim_hash": "abc", "proof_strength": {"score": 90},
            "generated_at": "2026-01-01T00:00:00Z",
            "checks": [{"type": "file",
                        "name": f"n {secret} Bearer {secret}",
                        "pass": True, "detail": secret}]}))
    frame_text = json.dumps(_tool_result(_call(
        "showproof_compare",
        {"old_path": str(tmp_path / "old"),
         "new_path": str(tmp_path / "new")})))
    assert secret not in frame_text


def test_invisible_set_parity_with_engine():
    # Loop228 synced the builtin copies; drift would let the
    # fallback PASS a needle spelling the engine FAILs.
    for name in ("_INVISIBLE_RE", "_SHY_BREAK_RE", "_SGR_RE",
                 "_ANSI_SEQ_RE", "_SPLITTER_RE",
                 "_INVISIBLE_TAIL_RE"):
        assert getattr(mcp, name).pattern == \
            getattr(checks, name).pattern, name
    assert mcp._CONFUSABLES == checks._CONFUSABLES
    assert mcp._WS_FOLD == checks._WS_FOLD
    assert mcp._ENCLOSING_DELETE == checks._ENCLOSING_DELETE


def test_tool_surface_matches_enforcement():
    assert [t["name"] for t in mcp.TOOLS] == [
        "showproof_check", "showproof_prove", "showproof_fix", "showproof_lint",
        "showproof_explain", "showproof_compare"]
    for tool in mcp.TOOLS:
        schema = tool["inputSchema"]
        assert schema["additionalProperties"] is False
        for arg, spec in schema["properties"].items():
            assert "null" not in str(spec.get("type")), \
                (tool["name"], arg)
    check = mcp.TOOLS[0]["description"]
    for needle in ("no_commands", "min_strength",
                   "history.jsonl", "inside it"):
        assert needle in check
    for tool in mcp.TOOLS[:3]:
        assert "min_strength" in \
            tool["inputSchema"]["properties"], tool["name"]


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
    assert glob.glob(os.path.join(
        ROOT, "examples", "demo", "*.claim.json"))
