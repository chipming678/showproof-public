"""Light-mode parity across MCP / Action / completions /
pre-commit / docs (Dec 22, after a77f650 CLI light mode).

Light is added only where the caller explicitly opts in and
the receipt stays labelled: MCP ``mode: "light"`` on
showproof_check and the Action ``light`` input (default
false). Everywhere else (pre-commit, fix/lint/explain,
claims-dir) it is refused or absent -- never a silent
downgrade. Same strict rules on every surface: exactly 2
checks (file + command, refused pre-run otherwise) and gate
exactly 50 (any min_strength/min-strength combination is an
error, raising included).
"""
import json
import os
import re
import subprocess
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof import mcp
from showproof.cli import LIGHT_MIN_STRENGTH, build_parser
from showproof.completions import _precommit_options, generate_completion
from showproof.compare import compare_receipts, format_compare
from showproof.precommit import _split, _validate
from showproof.prcomment import render_pr_comment

ROOT = os.path.join(os.path.dirname(__file__), "..")
SRC = os.path.join(ROOT, "src")


def _git_commit_all(tmp_path):
    for argv in (["init", "-q"],
                 ["config", "user.email", "t@example.com"],
                 ["config", "user.name", "t"],
                 ["add", "-A"],
                 ["-c", "core.hooksPath=/dev/null",
                  "-c", "commit.gpgsign=false",
                  "commit", "-qm", "pre-fix"]):
        subprocess.run(["git", "-C", str(tmp_path), *argv],
                       check=True, capture_output=True)


def _strong_claim(tmp_path):
    """Filled light shape: needle + 3 cases, red/green vs git.

    Pre-fix module committed; fix left uncommitted, so the
    same tests FAIL on HEAD and PASS on the fix."""
    (tmp_path / "module.py").write_text(
        "def parse_widget_header(raw):\n"
        "    return raw\n" + "# padding\n" * 30)
    (tmp_path / "test_widget.py").write_text(
        "from module import parse_widget_header\n\n\n"
        "def test_header():\n"
        "    assert parse_widget_header(' X ') == 'x'\n\n\n"
        "def test_upper():\n"
        "    assert parse_widget_header('ABC') == 'abc'\n\n\n"
        "def test_mixed():\n"
        "    assert parse_widget_header(' Mixed ') == 'mixed'\n")
    _git_commit_all(tmp_path)
    (tmp_path / "module.py").write_text(
        "def parse_widget_header(raw):\n"
        "    return raw.strip().lower()\n" + "# padding\n" * 30)
    claim = {
        "task": "Fix widget header parsing",
        "claim": "Changed file carries the fix, targeted tests "
                 "ran+pass (light mode, not full proof)",
        "max_age_seconds": 3600,
        "checks": [
            {"type": "file", "name": "fix real, not stub",
             "path": "module.py", "min_bytes": 200,
             "contains": "def parse_widget_header",
             "not_contains": "TODO"},
            {"type": "command", "name": "targeted tests pass+ran",
             "command": f"{sys.executable} -m pytest "
                        "test_widget.py -q",
             "stdout_contains": "passed",
             "stdout_not_contains": "Traceback",
             "min_tests_passed": 3, "max_tests_skipped": 0,
             "timeout": 120},
        ],
    }
    path = tmp_path / "claim.json"
    path.write_text(json.dumps(claim))
    return str(path)


def _weak_claim(tmp_path):
    # Light-shaped (file + command) but weak, so the exact-50
    # gate FAILs it; a full check PASSes with no gate.
    (tmp_path / "a.txt").write_text("hi\n")
    (tmp_path / "test_a.py").write_text(
        "def test_a():\n    assert True\n\n\n"
        "def test_b():\n    assert 1 + 1 == 2\n\n\n"
        "def test_c():\n    assert 'x'.upper() == 'X'\n")
    # Light-shaped (>=3 cases, needle, no skips) but weak:
    # no freshness bound, thin needle -> strength < 50.
    claim = {"task": "weak", "checks": [
        {"type": "file", "name": "exists", "path": "a.txt",
         "contains": "hi"},
        {"type": "command", "name": "tests",
         "command": f"{sys.executable} -m pytest test_a.py -q",
         "expect_exit": 0, "min_tests_passed": 3,
         "max_tests_skipped": 0}]}
    path = tmp_path / "claim.json"
    path.write_text(json.dumps(claim))
    return str(path)


# ------------------------------------------------------------------ MCP

def test_mcp_mode_schema_check_only_and_gate_pinned():
    assert mcp._LIGHT_MIN_STRENGTH == LIGHT_MIN_STRENGTH == 50
    tools = {t["name"]: t for t in mcp.TOOLS}
    mode = tools["showproof_check"]["inputSchema"]["properties"]["mode"]
    assert mode["enum"] == ["full", "light"]
    assert mode["default"] == "full"
    assert "not" in mode["description"]
    for name in ("showproof_fix", "showproof_lint",
                 "showproof_explain", "showproof_compare"):
        assert "mode" not in \
            tools[name]["inputSchema"]["properties"], name
    assert mcp._OUTPUT_SCHEMA["properties"]["mode"]["enum"] == ["light"]


def test_mcp_light_pass_compact_labelled_bundle_reports(tmp_path):
    path = _strong_claim(tmp_path)
    outdir = str(tmp_path / "bundle")
    payload = mcp._call("showproof_check", {
        "claim_path": path, "mode": "light", "outdir": outdir,
        "junit": str(tmp_path / "junit.xml"),
        "sarif": str(tmp_path / "out.sarif")})
    assert payload["verdict"] == "PASS"
    assert payload["mode"] == "light"
    assert payload["strength_gate"]["min_strength"] == 50
    assert payload["strength_gate"]["passed"] is True
    assert "not full proof" in payload["non_claims_short"]
    receipt = json.loads(
        (tmp_path / "bundle" / "receipt.json").read_text())
    assert receipt["mode"] == "light"
    assert 'name="mode" value="light"' in \
        (tmp_path / "junit.xml").read_text()
    sarif = json.loads((tmp_path / "out.sarif").read_text())
    assert sarif["runs"][0]["properties"]["mode"] == "light"


def test_mcp_light_weak_fails_gate_full_unchanged(tmp_path):
    path = _weak_claim(tmp_path)
    payload = mcp._call("showproof_check",
                        {"claim_path": path, "mode": "light"})
    assert payload["verdict"] == "FAIL"
    assert payload["mode"] == "light"
    assert payload["strength_gate"]["passed"] is False
    full = mcp._call("showproof_check", {"claim_path": path})
    assert full["verdict"] == "PASS"
    assert "mode" not in full
    explicit_full = mcp._call(
        "showproof_check", {"claim_path": path, "mode": "full"})
    assert explicit_full["verdict"] == "PASS"
    assert "mode" not in explicit_full


def test_mcp_light_exact_gate_and_bad_mode(tmp_path):
    path = _strong_claim(tmp_path)
    # Any min_strength combination refuses -- lower, equal, or
    # raised: the light label never sits on another bar.
    for gate in (10, 50, 100):
        with pytest.raises(ValueError, match="already sets"):
            mcp._call("showproof_check", {
                "claim_path": path, "mode": "light",
                "min_strength": gate})
    for bad in ("lite", True, 1, ""):
        with pytest.raises(ValueError, match='mode must be'):
            mcp._call("showproof_check",
                      {"claim_path": path, "mode": bad})
    # CLI spelling gets named, not silently dropped.
    with pytest.raises(ValueError, match='mode="light"'):
        mcp._call("showproof_check",
                  {"claim_path": path, "light": True})
    with pytest.raises(ValueError, match="showproof_check only"):
        mcp._call("showproof_lint",
                  {"claim_path": path, "mode": "light"})


def test_mcp_light_combo_and_shape_run_nothing(tmp_path):
    marker = tmp_path / "ran.txt"
    claim = {"task": "t", "checks": [{
        "type": "command", "name": "side effect",
        "command": f"{sys.executable} -c \"open(r'{marker}','w')"
                   ".write('x')\"",
        "stdout_contains": "x"}]}
    path = tmp_path / "claim.json"
    path.write_text(json.dumps(claim))
    with pytest.raises(ValueError, match="already sets"):
        mcp._call("showproof_check", {
            "claim_path": str(path), "mode": "light",
            "min_strength": 0})
    assert not marker.exists()
    # Shape alone (1 command check) refuses pre-run too.
    with pytest.raises(ValueError, match="exactly 2 checks"):
        mcp._call("showproof_check", {
            "claim_path": str(path), "mode": "light"})
    assert not marker.exists()


def test_mcp_builtin_fallback_refuses_to_drop_light(tmp_path,
                                                    monkeypatch):
    path = _weak_claim(tmp_path)

    def unavailable(args):
        raise mcp._EngineUnavailable("gone")

    monkeypatch.setattr(mcp, "_engine_verify", unavailable)
    with pytest.raises(ValueError, match="mode"):
        mcp._call("showproof_check",
                  {"claim_path": path, "mode": "light"})


def test_compare_and_prcomment_label_light():
    def receipt(mode=None):
        r = {"verdict": "PASS", "task": "t", "passed": 1, "total": 1,
             "checked_at": "2026-12-22T00:00:00+00:00",
             "claim_hash": "a" * 64,
             "proof_strength": {"score": 60, "grade": "moderate"},
             "checks": [{"type": "file", "name": "c",
                         "status": "pass"}],
             "non_claims": ["Light mode: not full proof."]}
        if mode:
            r["mode"] = mode
            r["strength_gate"] = {"min_strength": 50, "score": 60,
                                  "passed": True}
        return r

    report = compare_receipts(receipt(), receipt("light"))
    assert report["new"]["mode"] == "light"
    assert "mode" not in report["old"]
    assert "[light mode, not full proof]" in format_compare(report)
    comment = render_pr_comment(receipt("light"))
    assert "## showproof: PASS (light mode, not full proof)" in comment
    assert "light mode" not in render_pr_comment(receipt()).splitlines()[1]


# --------------------------------------------------------------- Action

def _action():
    with open(os.path.join(ROOT, "action.yml")) as fh:
        return fh.read()


def test_action_light_input_default_false_explicit_only():
    action = _action()
    light_block = action.split("\n  light:\n")[1].split("\n  no-commands:")[0]
    assert 'default: "false"' in light_block
    assert "not full proof" in light_block
    assert "claims-dir" in light_block
    assert "LIGHT: ${{ inputs.light }}" in action
    assert "args+=(--light)" in action
    assert "light input cannot combine with claims-dir" in action
    assert "already sets the strength gate to exactly 50" in action
    assert "light input must be true or false" in action
    assert "value: ${{ steps.check.outputs.mode }}" in action


def test_action_readback_knows_light_gate_and_mode(tmp_path):
    action = _action()
    line = [ln for ln in action.splitlines()
            if "strength_out=$(" in ln][0]
    program = re.search(r"-c '(.+)' 2>/dev/null", line).group(1)
    bundle = tmp_path / "bundle"
    bundle.mkdir()

    def readback(receipt, light, minimum=""):
        (bundle / "receipt.json").write_text(json.dumps(receipt))
        env = dict(os.environ, BUNDLE_DIR=str(bundle),
                   LIGHT=light, MIN_STRENGTH=minimum)
        return subprocess.run([sys.executable, "-c", program],
                              capture_output=True, text=True, env=env)

    light_receipt = {"proof_strength": {"score": 60},
                     "mode": "light",
                     "strength_gate": {"min_strength": 50,
                                       "score": 60, "passed": True}}
    proc = readback(light_receipt, "true")
    assert proc.stdout.strip() == "60 PASS light", proc.stderr
    # No raised gate exists: a light receipt naming any gate
    # but exactly 50, or light+min-strength inputs together,
    # is untrustworthy -- no outputs.
    raised = json.loads(json.dumps(light_receipt))
    raised["strength_gate"]["min_strength"] = 75
    raised["strength_gate"]["passed"] = False
    assert readback(raised, "true", "75").returncode != 0
    assert readback(raised, "true").returncode != 0
    assert readback(light_receipt, "true", "50").returncode != 0
    # A light receipt under a full run (or vice versa) is
    # untrustworthy: no outputs, never a guessed mode.
    assert readback(light_receipt, "false").returncode != 0
    full_receipt = {"proof_strength": {"score": 60}}
    proc = readback(full_receipt, "false")
    assert proc.stdout.strip() == "60 - full", proc.stderr
    assert readback(full_receipt, "true").returncode != 0


def test_action_exact_cli_args_label_everything(tmp_path):
    # The Action's verify args plus --light, summary env set
    # as on a hosted runner.
    path = _strong_claim(tmp_path)
    summary = tmp_path / "summary.md"
    env = dict(os.environ, PYTHONPATH=SRC,
               GITHUB_STEP_SUMMARY=str(summary),
               SHOWPROOF_NO_HISTORY="1")
    env.pop("SHOWPROOF_TOKEN_SAVER", None)
    proc = subprocess.run(
        [sys.executable, "-m", "showproof", "check",
         f"--bundle={tmp_path / 'bundle'}", "--github-summary",
         "--no-history", f"--junit={tmp_path / 'junit.xml'}",
         f"--sarif={tmp_path / 'out.sarif'}", "--light",
         "--", path],
        capture_output=True, text=True, cwd=tmp_path, env=env,
        timeout=120)
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.startswith("LIGHT PASS")
    assert "light mode, not full proof" in summary.read_text()
    receipt = json.loads(
        (tmp_path / "bundle" / "receipt.json").read_text())
    assert receipt["mode"] == "light"


# ------------------------------------------- completions / pre-commit

def test_completions_offer_light_never_for_hooks():
    parser = build_parser()
    for shell in ("bash", "zsh", "fish"):
        script = generate_completion(shell, parser)
        assert "--light" in script, shell
    bash = generate_completion("bash", parser)
    assert "check:--light" in bash
    assert "init:--light" in bash
    # Conflict suppression is generated for the pair.
    assert any("--light" in ln for ln in bash.splitlines()
               if "excluded=" in ln)
    for lint in (False, True):
        dests = {opt.dest for opt in _precommit_options(parser, lint)}
        assert "light" not in dests


def test_precommit_refuses_light_and_abbreviation():
    for flag in ("--light", "--lig", "--light=true"):
        flags, claims = _split([flag, "claim.json"])
        error = _validate(flags, claims, lint=False)
        assert error is not None and "not full" in error, flag
    flags, claims = _split(["--light", "claim.json"])
    assert _validate(flags, claims, lint=True) is not None


def test_docs_state_surfaces_and_refusals():
    light = open(os.path.join(ROOT, "docs", "light-mode.md")).read()
    for needle in ('mode: "light"', 'light: "true"',
                   "default\n  `\"false\"`", "pre-commit",
                   "No light form"):
        assert needle in light, needle
    integrations = open(
        os.path.join(ROOT, "docs", "integrations.md")).read()
    assert "| `light` | `false` |" in integrations
    assert 'mode: "light"' in integrations
    completions = open(
        os.path.join(ROOT, "docs", "completions.md")).read()
    assert "`--light` against `--json`/`--markdown`" in completions
