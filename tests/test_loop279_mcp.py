"""MCP round 11 (loop279): parity after badge --check / RE-ENCODED.

Defects proven before fixing:

- The CLI text report prints [RE-ENCODED] for an encode whose
  file still fails (loop-269), but the MCP fix payload carried
  only ok=true + still_failing and the tool description never
  mentioned either: an agent skimming fixes[].ok read a capped
  letterbox re-encode as repaired. Entries now carry the CLI
  label (FIXED / RE-ENCODED / UNFIXABLE) on both the engine and
  CLI-fallback routes (the fallback also lacked the top-level
  verdict), the description names still_failing, the cap legs
  and taste bounds, and isError fires on a still_failing entry
  or failed gate even under a contradictory PASS headline.
- badge --check is CLI-only and no MCP description claimed it,
  but the unknown-tool error suggested showproof_compare for
  showproof_badge (showproof_check for showproof_watch,
  showproof_fix for showproof_verify_dir): difflib pointed
  agents at tools that cannot do the job. CLI-only names now
  say so; CLI spellings as arguments (bundle, badge_check,
  history_file) name the MCP form or its absence.
- Report outputs were refused over the cwd history file only:
  with the server cwd at the repo root and the claim in a
  subdirectory, sarif=<claim dir>/.showproof/history.jsonl
  replaced the committed recorded verdicts under PASS. The
  claim directory's history is protected too, preflighted
  before any check runs.

Pinned sound: masking parity after loop-270/276 (url/screenshot
scheme errors, task/check-name labels, command env echoes, and
compare task/name echoes never carry the secret); safe-mode and
min_strength parity across check/fix/lint (blocked commands
never execute, an unclearable gate stays FAIL/isError);
arg type confusion (huge jobs, non-integral min_strength,
string fail_on_regression, min_strength on explain); protocol
edges (batch array rejected, bogus tools/list cursor returns
the list with no nextCursor, a cancelled id's response is
suppressed and cancelling an unknown id does not poison it,
unknown badge tool over the
wire answers CLI-only). Relay auth parity is pinned by
loop-256's builtin forgery tests.
Anchors exact: demo 98, junk 100, templates 91/100/95/91/80/87,
raw cap 49 (unchanged; asserted by the anchor suites).
"""
import json
import os
import subprocess
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import pytest

from showproof import mcp
from showproof.mcp import _call as mcp_call

SECRET = "s3cr3t-value-123456789"


def _tool(name):
    return next(t for t in mcp.TOOLS if t["name"] == name)


# ------------------------------------------------------- descriptions

def test_no_mcp_tool_claims_badge():
    assert [t["name"] for t in mcp.TOOLS] == [
        "showproof_check", "showproof_prove", "showproof_fix", "showproof_lint",
        "showproof_explain", "showproof_compare"]
    for tool in mcp.TOOLS:
        assert "badge" not in tool["description"]
        assert "badge" not in json.dumps(tool["inputSchema"])


def test_fix_description_names_re_encoded_honesty():
    desc = _tool("showproof_fix")["description"]
    for needle in ("RE-ENCODED", "still_failing", "FIXED",
                   "picture-area", "decode-errors",
                   "structural-change", "stream-coverage",
                   "not auto-fixable", "isError"):
        assert needle in desc, needle


# ------------------------------------------------- unknown tool / arg

@pytest.mark.parametrize("name,bare", [
    ("showproof_badge", "badge"), ("badge", "badge"),
    ("showproof_watch", "watch"), ("showproof_doctor", "doctor"),
    ("showproof_verify_dir", "verify-dir"),
    ("verify-dir", "verify-dir"), ("showproof_init", "init"),
    ("showproof_log", "log"),
    ("showproof_completions", "completions"),
])
def test_cli_only_tool_names_say_cli_only(name, bare):
    with pytest.raises(ValueError) as exc:
        mcp_call(name, {})
    text = str(exc.value)
    assert "CLI-only" in text and f"showproof {bare}" in text
    assert "did you mean" not in text


def test_bare_suffix_suggestion_still_works():
    with pytest.raises(ValueError) as exc:
        mcp_call("check", {})
    assert "did you mean 'showproof_check'" in str(exc.value)


@pytest.mark.parametrize("tool,key,needle", [
    ("showproof_check", "bundle", "outdir"),
    ("showproof_fix", "bundle", "outdir"),
    ("showproof_check", "badge_check", "CLI-only"),
    ("showproof_check", "badge", "CLI-only"),
    ("showproof_check", "label", "CLI-only"),
    ("showproof_check", "history_file", "never append"),
    ("showproof_fix", "no_history", "never append"),
])
def test_cli_spelling_arguments_name_the_fix(tool, key, needle):
    with pytest.raises(ValueError) as exc:
        mcp_call(tool, {key: 1})
    assert needle in str(exc.value)


# ------------------------------------------------------ fix labelling

def _fix_payload(**over):
    payload = {
        "before": {"verdict": "FAIL", "passed": 0, "total": 1},
        "after": {"verdict": "FAIL", "passed": 0, "total": 1},
        "fixes": [{"ok": True, "path": "v.mp4",
                   "fixed_path": "v.fixed.mp4",
                   "still_failing": True}],
        "unfixable": [],
    }
    payload.update(over)
    return payload


def test_still_failing_entry_is_re_encoded_not_fixed():
    payload = mcp._annotate_fix_payload(_fix_payload())
    assert payload["fixes"][0]["label"] == "RE-ENCODED"
    assert payload["verdict"] == "FAIL"
    result = mcp._tool_result(payload)
    assert result["isError"] is True
    assert "RE-ENCODED" in result["content"][0]["text"]


def test_passing_recheck_entry_is_fixed():
    payload = _fix_payload(
        after={"verdict": "PASS", "passed": 1, "total": 1},
        fixes=[{"ok": True, "still_failing": False}])
    payload = mcp._annotate_fix_payload(payload)
    assert payload["fixes"][0]["label"] == "FIXED"
    assert mcp._tool_result(payload)["isError"] is False


def test_gate_failure_makes_entry_re_encoded():
    payload = _fix_payload(
        after={"verdict": "PASS", "passed": 1, "total": 1},
        fixes=[{"ok": True, "still_failing": False}],
        strength_gate={"passed": False, "score": 40,
                       "min_strength": 80})
    payload = mcp._annotate_fix_payload(payload)
    assert payload["fixes"][0]["label"] == "RE-ENCODED"


def test_unfixable_and_missing_still_failing_default():
    payload = _fix_payload(fixes=[{"ok": False, "error": "nope"},
                                  {"ok": True}])
    payload = mcp._annotate_fix_payload(payload)
    assert [e["label"] for e in payload["fixes"]] == [
        "UNFIXABLE", "RE-ENCODED"]  # after FAIL is the default


def test_annotate_refuses_non_object_payload():
    with pytest.raises(ValueError, match="unusable"):
        mcp._annotate_fix_payload(["not", "a", "report"])


def test_engine_fix_route_labels_entries(tmp_path, monkeypatch):
    claim = tmp_path / "claim.json"
    claim.write_text(json.dumps(
        {"task": "t", "checks": [{"type": "file",
                                  "path": "v.mp4"}]}))
    from showproof import fix as fix_mod
    monkeypatch.setattr(fix_mod, "fix_claim",
                        lambda path, **kw: _fix_payload())
    payload = mcp_call("showproof_fix",
                       {"claim_path": str(claim)})
    assert payload["fixes"][0]["label"] == "RE-ENCODED"
    assert payload["verdict"] == "FAIL"


def test_is_error_under_contradictory_pass_headline():
    for payload in (
            {"verdict": "PASS", "after": {"verdict": "FAIL"}},
            {"verdict": "PASS",
             "fixes": [{"ok": True, "still_failing": True}]},
            {"ok": True, "verdict": "PASS",
             "strength_gate": {"passed": False}},
            {"ok": True, "gate": {"passed": False,
                                  "exit_code": 1}}):
        assert mcp._tool_result(payload)["isError"] is True, payload
    # before FAIL + after PASS is a successful fix, not an error.
    assert mcp._tool_result(
        {"before": {"verdict": "FAIL"},
         "after": {"verdict": "PASS"},
         "verdict": "PASS"})["isError"] is False


# ------------------------------------------- claim-dir history guard

def test_sarif_cannot_overwrite_claim_dir_history(tmp_path):
    claim_dir = tmp_path / "sub"
    hist_dir = claim_dir / ".showproof"
    hist_dir.mkdir(parents=True)
    history = hist_dir / "history.jsonl"
    history.write_text('{"verdict": "PASS"}\n')
    marker = tmp_path / "marker"
    claim = {"task": "t", "checks": [
        {"type": "command",
         "command": f"touch {marker}; echo hi",
         "stdout_contains": "hi"}]}
    claim_path = claim_dir / "claim.json"
    claim_path.write_text(json.dumps(claim))
    for args in ({"sarif": str(history)},
                 {"junit": str(history)},
                 {"sarif": str(claim_dir / ".." / "sub" /
                               ".showproof" / "history.jsonl")}):
        with pytest.raises(ValueError, match="must not overwrite"):
            mcp_call("showproof_check",
                     {"claim_path": str(claim_path), **args})
    # Preflighted: no check ran, history intact.
    assert not marker.exists()
    assert history.read_text() == '{"verdict": "PASS"}\n'


# ---------------------------------------------------- masking parity

def test_secret_masking_parity_across_tools(tmp_path):
    url_claim = {"task": "t", "checks": [
        {"type": "url",
         "url": f"ftp://user:{SECRET}@example.com/?token={SECRET}",
         "expect_status": 200}]}
    for tool in ("showproof_check", "showproof_explain",
                 "showproof_lint"):
        with pytest.raises(Exception) as exc:
            mcp_call(tool, {"claim": url_claim})
        assert SECRET not in str(exc.value), tool
    builtin = mcp._builtin_verify(url_claim)
    assert SECRET not in json.dumps(builtin)

    labelled = {"task": f"deploy Bearer {SECRET}", "checks": [
        {"type": "file", "path": "README.md",
         "name": f"api_key={SECRET}"}]}
    for tool in ("showproof_check", "showproof_explain",
                 "showproof_lint"):
        result = mcp._tool_result(mcp_call(tool,
                                           {"claim": labelled}))
        assert SECRET not in json.dumps(result), tool

    env_claim = {"task": "t", "checks": [
        {"type": "command",
         "command": "python3 -c \"import os;"
                    "print(os.environ['MY_TOKEN'])\"",
         "env": {"MY_TOKEN": SECRET},
         "stdout_contains": "never-present"}]}
    result = mcp._tool_result(mcp_call("showproof_check",
                                       {"claim": env_claim}))
    assert SECRET not in json.dumps(result)

    def receipt():
        return {"receipt_version": 1, "claim_hash": "abc",
                "verdict": "PASS", "passed": 1, "total": 1,
                "proof_strength": {"score": 90},
                "checked_at": "2026-01-01T00:00:00+00:00",
                "task": f"Bearer {SECRET}",
                "checks": [{"type": "file",
                            "name": f"api_key={SECRET}",
                            "status": "pass",
                            "detail": f"Bearer {SECRET}",
                            "evidence": {"x": SECRET}}]}

    old = tmp_path / "old.json"
    new = tmp_path / "new.json"
    old.write_text(json.dumps(receipt()))
    new.write_text(json.dumps(receipt()))
    result = mcp._tool_result(mcp_call(
        "showproof_compare",
        {"old_path": str(old), "new_path": str(new)}))
    assert SECRET not in json.dumps(result)


# ------------------------------------------ safe mode / gate parity

def test_safe_mode_and_min_strength_parity(tmp_path):
    marker = tmp_path / "marker"
    claim = {"task": "t", "checks": [
        {"type": "command",
         "command": f"touch {marker}; echo hi",
         "stdout_contains": "hi"}]}
    claim_path = tmp_path / "claim.json"
    claim_path.write_text(json.dumps(claim))
    for tool, args in (
            ("showproof_check", {"claim": claim,
                                 "no_commands": True}),
            ("showproof_fix", {"claim_path": str(claim_path),
                               "no_commands": True}),
            ("showproof_lint", {"claim": claim}),
            ("showproof_explain", {"claim": claim})):
        mcp_call(tool, args)
        assert not marker.exists(), tool

    weak = {"task": "t", "checks": [
        {"type": "file", "path": str(claim_path)}]}
    checked = mcp_call("showproof_check",
                       {"claim": weak, "min_strength": 100})
    assert checked["verdict"] == "FAIL"
    assert checked["strength_gate"]["passed"] is False
    linted = mcp_call("showproof_lint",
                      {"claim": weak, "min_strength": 100})
    assert linted["ok"] is False
    assert linted["strength_gate"]["passed"] is False
    fixed = mcp_call("showproof_fix",
                     {"claim_path": str(claim_path),
                      "min_strength": 100, "no_commands": True})
    assert fixed["after"]["verdict"] == "FAIL"
    assert fixed["strength_gate"]["passed"] is False
    assert mcp._tool_result(fixed)["isError"] is True
    assert not marker.exists()


# --------------------------------------------------- type confusion

@pytest.mark.parametrize("tool,args", [
    ("showproof_check",
     {"claim": {"task": "t", "checks": [
         {"type": "file", "path": "x"}]}, "jobs": 2 ** 70}),
    ("showproof_check",
     {"claim": {"task": "t", "checks": [
         {"type": "file", "path": "x"}]}, "min_strength": 75.5}),
    ("showproof_check",
     {"claim": {"task": "t", "checks": [
         {"type": "file", "path": "x"}]},
      "max_age_seconds": 10 ** 400}),
    ("showproof_explain",
     {"claim": {"task": "t", "checks": [
         {"type": "file", "path": "x"}]}, "min_strength": 50}),
    ("showproof_compare",
     {"old_path": "a", "new_path": "b",
      "fail_on_regression": "yes"}),
    ("showproof_fix",
     {"claim": {"task": "t", "checks": [
         {"type": "file", "path": "x"}]}}),
])
def test_arg_type_confusion_refused(tool, args):
    with pytest.raises(ValueError):
        mcp_call(tool, args)


# ------------------------------------------------------ protocol wire

def _serve(frames):
    env = dict(os.environ,
               PYTHONPATH=os.path.join(
                   os.path.dirname(__file__), "..", "src"))
    proc = subprocess.run(
        [sys.executable, "-m", "showproof.mcp"],
        input="\n".join(json.dumps(f) for f in frames) + "\n",
        capture_output=True, text=True, env=env, timeout=60)
    assert proc.returncode == 0, proc.stderr
    return [json.loads(line)
            for line in proc.stdout.splitlines() if line.strip()]


def test_wire_badge_tool_and_batch_and_cursor():
    frames = [
        {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
         "params": {"name": "showproof_badge", "arguments": {}}},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list",
         "params": {"cursor": "bogus-cursor"}},
    ]
    # A batch array frame rides along as raw JSON via a ping
    # wrapped in a list: sent as its own line by _serve only if
    # json.dumps of the list -- frames are dicts, so append the
    # list itself.
    frames.append([{"jsonrpc": "2.0", "id": 3, "method": "ping"}])
    replies = _serve(frames)
    by_id = {r.get("id"): r for r in replies}
    assert "CLI-only" in by_id[1]["error"]["message"]
    assert "did you mean" not in by_id[1]["error"]["message"]
    assert len(by_id[2]["result"]["tools"]) == 6
    assert "nextCursor" not in by_id[2]["result"]
    assert by_id[None]["error"]["code"] == -32600


def test_wire_cancelled_id_suppressed_unknown_cancel_harmless():
    claim = {"task": "t", "checks": [
        {"type": "command", "command": "sleep 2; echo hi",
         "stdout_contains": "hi"}]}
    frames = [
        # Cancelling an id not in flight must not poison a
        # later request that legitimately uses it.
        {"jsonrpc": "2.0", "method": "notifications/cancelled",
         "params": {"requestId": 7}},
        {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
         "params": {"name": "showproof_check",
                    "arguments": {"claim": claim}}},
        {"jsonrpc": "2.0", "method": "notifications/cancelled",
         "params": {"requestId": 1}},
        {"jsonrpc": "2.0", "id": 7, "method": "tools/call",
         "params": {"name": "showproof_lint",
                    "arguments": {"claim": {
                        "task": "t", "checks": [
                            {"type": "file", "path": "x"}]}}}},
    ]
    replies = _serve(frames)
    assert [r for r in replies if r.get("id") == 1] == []
    sevens = [r for r in replies if r.get("id") == 7]
    assert len(sevens) == 1
    assert "warnings" in sevens[0]["result"]["content"][0]["text"]
