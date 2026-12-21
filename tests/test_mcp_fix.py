"""Wiring tests for the fix feature: MCP tool, doctor honesty, completions."""
import json
import sys
import types
from unittest import mock

import showproof as _pkg
from showproof import mcp


def test_mcp_lists_fix_tool_with_claim_path_required():
    tools = {t["name"]: t for t in mcp.TOOLS}
    assert "showproof_check" in tools
    fix = tools["showproof_fix"]
    assert fix["inputSchema"]["required"] == ["claim_path"]
    assert "never overwritten" in fix["description"]


def test_mcp_fix_rejects_inline_claim():
    try:
        mcp._call("showproof_fix", {"claim": {"task": "x", "checks": []}})
    except ValueError as exc:
        assert "claim_path" in str(exc)
    else:
        raise AssertionError("inline fix claim accepted")


def test_mcp_fix_delegates_to_fix_module():
    fake = types.ModuleType("showproof.fix")
    fake.fix_claim = lambda path, outdir=None: {
        "verdict": "PASS", "before": {"verdict": "FAIL"},
        "after": {"verdict": "PASS"}, "fixed_claim": "c.fixed.json"}
    with mock.patch.dict(sys.modules, {"showproof.fix": fake}), \
            mock.patch.object(_pkg, "fix", fake, create=True):
        payload = mcp._call("showproof_fix", {"claim_path": "c.json"})
    assert payload["after"]["verdict"] == "PASS"


def test_mcp_fix_cli_fallback_parses_json():
    proc = types.SimpleNamespace(
        returncode=0, stderr="",
        stdout=json.dumps({"verdict": "FAIL",
                           "after": {"verdict": "FAIL"}}))
    with mock.patch.dict(sys.modules, {"showproof.fix": None}), \
            mock.patch.object(_pkg, "fix", None, create=True), \
            mock.patch.object(mcp.subprocess, "run", return_value=proc) as run:
        payload = mcp._call("showproof_fix", {"claim_path": "c.json"})
    assert payload["verdict"] == "FAIL"
    assert run.call_args[0][0][3:6] == ["fix", "c.json", "--json"]


def test_mcp_fix_unavailable_is_honest_error_never_pass():
    proc = types.SimpleNamespace(returncode=2, stdout="",
                                 stderr="error: no such command fix")
    with mock.patch.dict(sys.modules, {"showproof.fix": None}), \
            mock.patch.object(_pkg, "fix", None, create=True), \
            mock.patch.object(mcp.subprocess, "run", return_value=proc):
        try:
            mcp._call("showproof_fix", {"claim_path": "c.json"})
        except ValueError as exc:
            assert "unavailable or failed" in str(exc)
        else:
            raise AssertionError("missing fix engine silently passed")


def test_doctor_slopgone_vendored_engine_is_ready():
    from showproof.doctor import run_doctor
    results = run_doctor(which=lambda name: None,
                         run=lambda *a, **k: types.SimpleNamespace(
                             stdout="", stderr=""),
                         find_chromium=lambda: None,
                         find_spec=lambda name: None)
    slop = [r for r in results if r.name == "slopgone"][0]
    # Engine is vendored: ready with no real slopgone install, and no
    # hint pointing at a pip install that cannot work.
    assert slop.ok
    assert "vendored" in slop.detail
    assert "showproof fix" in slop.detail
    assert "pip install slopgone" not in slop.hint


def test_completions_cover_fix_when_cli_has_it():
    from showproof.cli import build_parser
    from showproof.completions import generate_completion
    sub = [a for a in build_parser()._actions
           if getattr(a, "choices", None) and isinstance(a.choices, dict)]
    commands = set(sub[0].choices) if sub else set()
    for shell in ("bash", "zsh", "fish"):
        script = generate_completion(shell, build_parser())
        assert "check" in script
        if "fix" in commands:  # completions are parser-generated: no drift
            assert "fix" in script
