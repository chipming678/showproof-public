"""Round-3 prove/hook bypass regressions.

The receipt is unsigned, so these pin the binding a hook can
actually enforce: receipt checks match the claim, strength and
route gates clear the hook gate (80 by default), attacks all
survived, light/warn-cap need an explicit allow, a newer FAIL
cannot be shadowed by an older PASS, prove invalidates every
hook candidate even on exit 2, the receipt write never follows
a planted symlink, typed PASS variants/all-matches/payload
shapes are checked, content pins catch mtime-reset edits, and
REQUIRE_PROVE truthy spellings fail closed. A fully consistent
forged receipt still passes -- that limit is documented, and
recheck/CI is the answer to it.
"""
import importlib.util
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

from test_prove_route_dec22 import _honest, _hook, _prove, _receipt

CORE = ROOT / "examples" / "agent-hooks" / "showproof_stop_hook.py"
_spec = importlib.util.spec_from_file_location("stop_hook", CORE)
hook = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(hook)


def _write_receipt(tmp_path, receipt):
    (tmp_path / ".showproof" / "receipt.json").write_text(
        json.dumps(receipt))


def _stamp(offset_seconds):
    return datetime.fromtimestamp(
        time.time() + offset_seconds, timezone.utc).strftime(
            "%Y-%m-%dT%H:%M:%SZ")


def test_hook_binds_receipt_checks_to_claim(tmp_path):
    _honest(tmp_path)
    assert _prove(tmp_path).returncode == 0
    good = _receipt(tmp_path)
    for mutate in (
            lambda r: r["checks"].pop(),
            lambda r: r["checks"][0].update(name="other check"),
            lambda r: r["checks"][0].update(type="command"),
            lambda r: r["checks"].reverse()):
        receipt = json.loads(json.dumps(good))
        mutate(receipt)
        if len(receipt["checks"]) != receipt["total"]:
            receipt["passed"] = receipt["total"] = len(
                receipt["checks"])
        _write_receipt(tmp_path, receipt)
        result = _hook(tmp_path)
        assert result.returncode == 2, result.stderr
    _write_receipt(tmp_path, good)
    assert _hook(tmp_path).returncode == 0


def test_hook_gate_route_attacks_light_warn_cap(tmp_path):
    _honest(tmp_path)
    assert _prove(tmp_path).returncode == 0
    good = _receipt(tmp_path)

    def blocked(mutate, env=None):
        receipt = json.loads(json.dumps(good))
        mutate(receipt)
        _write_receipt(tmp_path, receipt)
        result = _hook(tmp_path, env_extra=env)
        assert result.returncode == 2, result.stderr
        return result

    # Receipt's own gate and route gate must clear hook gate 80.
    blocked(lambda r: r["strength_gate"].update(min_strength=50))
    blocked(lambda r: r.pop("strength_gate"))
    blocked(lambda r: r["route"].update(min_strength=50))
    # Attacks: not all survived, or none run on file-backed claim.
    blocked(lambda r: r["route"]["stages"]["interrogate"].update(
        attacks_survived=r["route"]["stages"]["interrogate"]
        ["attacks_run"] - 1))
    blocked(lambda r: r["route"]["stages"]["interrogate"].update(
        attacks_run=0, attacks_survived=0))
    # Light and warn-cap need explicit allow.
    result = blocked(lambda r: r.update(mode="light"))
    assert "light" in result.stderr
    receipt = json.loads(json.dumps(good))
    receipt["mode"] = "light"
    _write_receipt(tmp_path, receipt)
    assert _hook(tmp_path, env_extra={
        "SHOWPROOF_ALLOW_LIGHT": "true"}).returncode == 0
    result = blocked(lambda r: r["route"]["stages"]
                     ["interrogate"].update(warn_cap_only=True))
    assert "warn-cap" in result.stderr
    receipt = json.loads(json.dumps(good))
    receipt["route"]["stages"]["interrogate"]["warn_cap_only"] = True
    _write_receipt(tmp_path, receipt)
    assert _hook(tmp_path, env_extra={
        "SHOWPROOF_ALLOW_WARN_CAP": "yes"}).returncode == 0
    _write_receipt(tmp_path, good)
    assert _hook(tmp_path).returncode == 0


def test_hook_default_gate_is_80(tmp_path):
    _honest(tmp_path)
    # Operator-lowered prove gate is recorded; hook default 80
    # must not accept it, explicit hook gate 50 may.
    assert _prove(tmp_path, "--min-strength", "50").returncode == 0
    assert _receipt(tmp_path)["route"]["min_strength"] == 50
    assert _hook(tmp_path).returncode == 2
    assert _hook(tmp_path, env_extra={
        "SHOWPROOF_MIN_STRENGTH": "50"}).returncode == 0


def test_newer_fail_cannot_be_shadowed_by_older_pass(tmp_path):
    _honest(tmp_path)
    assert _prove(tmp_path).returncode == 0
    good = _receipt(tmp_path)
    older_pass = dict(good, checked_at=_stamp(-600))
    (tmp_path / "receipt.json").write_text(json.dumps(older_pass))
    newer_fail = dict(good, verdict="FAIL", checked_at=_stamp(0))
    _write_receipt(tmp_path, newer_fail)
    # Touching the old PASS newest must not shadow the FAIL:
    # checked_at decides, not mtime.
    future = time.time() + 30
    os.utime(tmp_path / "receipt.json", (future, future))
    assert _hook(tmp_path).returncode == 2
    # A stale FAIL does not shadow a fresh PASS either.
    (tmp_path / "receipt.json").write_text(
        json.dumps(dict(good, verdict="FAIL",
                        checked_at=_stamp(-600))))
    _write_receipt(tmp_path, good)
    assert _hook(tmp_path).returncode == 0


def test_prove_invalidates_all_candidates_on_exit_2(tmp_path):
    _honest(tmp_path)
    assert _prove(tmp_path).returncode == 0
    good = _receipt(tmp_path)
    candidates = [tmp_path / "receipt.json",
                  tmp_path / "evidence" / "receipt.json",
                  tmp_path / ".showproof" / "receipt.json"]
    for path in candidates:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(good))
    # Usage error: every candidate gone, hook cannot accept.
    proc = _prove(tmp_path, "--json", "--full")
    assert proc.returncode == 2
    assert not any(p.exists() for p in candidates)
    assert _hook(tmp_path).returncode == 2
    # Broken claim: same.
    for path in candidates:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(good))
    (tmp_path / "claim.json").write_text("{not json")
    assert _prove(tmp_path).returncode == 2
    assert not any(p.exists() for p in candidates)
    # Missing claim: candidates beside it still invalidated.
    for path in candidates:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(good))
    env = dict(os.environ, PYTHONPATH=str(ROOT / "src"))
    proc = subprocess.run(
        [sys.executable, "-m", "showproof", "prove", "claim.json",
         "--no-history"],
        cwd=tmp_path, capture_output=True, text=True, env=env,
        timeout=60)
    # claim.json is broken JSON here; remove it and retry missing.
    (tmp_path / "claim.json").unlink()
    for path in candidates:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(good))
    proc = subprocess.run(
        [sys.executable, "-m", "showproof", "prove", "claim.json",
         "--no-history"],
        cwd=tmp_path, capture_output=True, text=True, env=env,
        timeout=60)
    assert proc.returncode == 2
    assert not any(p.exists() for p in candidates)


def test_prove_receipt_write_never_follows_planted_symlink(tmp_path):
    _honest(tmp_path)
    target = tmp_path / "target.txt"
    target.write_text("sentinel\n")
    claim = json.loads((tmp_path / "claim.json").read_text())
    plant = (
        "import os, pathlib, unittest\n"
        "pathlib.Path('.showproof').mkdir(exist_ok=True)\n"
        "link = pathlib.Path('.showproof/receipt.json')\n"
        "if link.is_symlink() or not link.exists():\n"
        "    link.unlink(missing_ok=True)\n"
        f"    os.symlink({str(target)!r}, link)\n"
        "class T(unittest.TestCase):\n"
        "    def test_ok(self): self.assertEqual(2 + 2, 4)\n"
        "    def test_ok2(self): self.assertTrue(True)\n")
    (tmp_path / "test_tool.py").write_text(plant)
    import hashlib
    for check in claim["checks"]:
        if check.get("path") == "test_tool.py":
            check["sha256"] = hashlib.sha256(
                plant.encode()).hexdigest()
    (tmp_path / "claim.json").write_text(
        json.dumps(claim, indent=2))
    # HEAD provenance for the planted (sha-pinned) test file.
    for argv in (["add", "test_tool.py"],
                 ["-c", "core.hooksPath=/dev/null",
                  "-c", "commit.gpgsign=false",
                  "commit", "-qm", "plant"]):
        subprocess.run(["git", "-C", str(tmp_path), *argv],
                       check=True, capture_output=True)
    proc = _prove(tmp_path)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert target.read_text() == "sentinel\n"
    receipt_path = tmp_path / ".showproof" / "receipt.json"
    assert not receipt_path.is_symlink()
    assert json.loads(receipt_path.read_text())["verdict"] == "PASS"


def test_typed_pass_variants_all_matches_payload_shapes(tmp_path):
    _honest(tmp_path)
    assert _prove(tmp_path).returncode == 0
    score = _receipt(tmp_path)["proof_strength"]["score"]
    # One true quote does not launder a second invented one.
    for message in (
            f"PASS 5/5 strength {score}/100. Also PASS 9/9.",
            f"5/5 checks passed, strength {score}. "
            "Earlier: 9 of 9 checks passed.",
            "All done. Verdict: PASS (9/9 checks)",
            "✅ PASS 9/9",
            "Successfully completed. checks: 9/9"):
        result = _hook(
            tmp_path, {"last_assistant_message": message})
        assert result.returncode == 2, message
    # Payload shapes: content blocks, nested message, transcript.
    for payload in (
            {"message": {"content": [
                {"type": "text", "text": "PASS 9/9. Done."}]}},
            {"messages": [
                {"role": "user", "content": "go"},
                {"role": "assistant",
                 "content": [{"type": "text",
                              "text": "PASS 9/9"}]}]},
            {"result": {"text": "All done, PASS 9/9"}},
            {"last_assistant_message": [
                {"type": "text", "text": "PASS 9/9"}]}):
        assert _hook(tmp_path, payload).returncode == 2, payload
    # Honest variants still pass; negations do not trigger.
    assert _hook(tmp_path, {"last_assistant_message":
                            f"5/5 checks passed, strength "
                            f"{score}/100"}).returncode == 0
    assert hook.typed_pass_claim("not yet done") is None
    assert hook.typed_pass_claim("FAIL 2/4. Not done.") is None
    assert hook.typed_pass_claim("still working") is None


def test_stale_evidence_content_and_future_time(tmp_path):
    _honest(tmp_path)
    assert _prove(tmp_path).returncode == 0
    receipt = _receipt(tmp_path)
    # Edit evidence, reset mtime before the receipt: the sha256
    # pin in the claim catches what mtime cannot.
    report = tmp_path / "report.txt"
    original = report.read_text()
    report.write_text(original.replace("42", "43"))
    checked = datetime.strptime(
        receipt["checked_at"], "%Y-%m-%dT%H:%M:%SZ").replace(
            tzinfo=timezone.utc).timestamp()
    os.utime(report, (checked - 60, checked - 60))
    result = _hook(tmp_path)
    assert result.returncode == 2
    assert "content" in result.stderr
    # Future checked_at beyond a tight 60s skew blocks.
    report.write_text(original)
    os.utime(report, (checked - 60, checked - 60))
    _write_receipt(tmp_path, dict(receipt,
                                  checked_at=_stamp(120)))
    result = _hook(tmp_path)
    assert result.returncode == 2
    assert "future" in result.stderr


def test_require_prove_truthy_parsing_fails_closed(tmp_path):
    _honest(tmp_path)
    env = dict(os.environ, PYTHONPATH=str(ROOT / "src"))
    proc = subprocess.run(
        [sys.executable, "-m", "showproof", "check", "claim.json",
         "--json", "--no-history", "--min-strength", "80"],
        cwd=tmp_path, capture_output=True, text=True, env=env,
        timeout=60)
    assert proc.returncode == 0, proc.stderr
    (tmp_path / "receipt.json").write_text(proc.stdout)
    for value in ("1", "true", "TRUE", "yes", "on", "banana"):
        result = _hook(tmp_path, env_extra={
            "SHOWPROOF_REQUIRE_PROVE": value})
        assert result.returncode == 2, value
    for value in ("0", "false", "no", "off"):
        result = _hook(tmp_path, env_extra={
            "SHOWPROOF_REQUIRE_PROVE": value})
        assert result.returncode == 0, (value, result.stderr)


def test_mcp_prove_tool_full_route_gate_80(tmp_path, monkeypatch):
    _honest(tmp_path)
    monkeypatch.chdir(tmp_path)
    from showproof.mcp import TOOLS, _call
    prove_tool = [t for t in TOOLS
                  if t["name"] == "showproof_prove"][0]
    assert prove_tool["inputSchema"]["properties"][
        "min_strength"]["default"] == 80
    payload = _call("showproof_prove",
                    {"claim_path": str(tmp_path / "claim.json")})
    assert payload["verdict"] == "PASS"
    assert payload["exit_code"] == 0
    assert payload["route"]["command"] == "prove"
    assert payload["route"]["min_strength"] == 80
    assert _receipt(tmp_path)["verdict"] == "PASS"
    # Weak claim: FAIL receipt, exit 1, never a typed PASS.
    (tmp_path / "out.txt").write_text("hello\n")
    (tmp_path / "weak.json").write_text(json.dumps({
        "task": "write out", "claim": "out exists",
        "checks": [{"type": "file", "name": "out exists",
                    "path": "out.txt", "contains": "hello"}]}))
    payload = _call("showproof_prove",
                    {"claim_path": str(tmp_path / "weak.json")})
    assert payload["verdict"] == "FAIL"
    assert payload["exit_code"] == 1


def test_action_prove_and_gate_80_default():
    action = (ROOT / "action.yml").read_text()
    assert "  prove:\n" in action
    assert 'default: "true"' in action
    assert "MIN_STRENGTH=80" in action
    assert 'showproof prove "${args[@]}"' in action
    assert "PROVE: ${{ inputs.prove }}" in action


def test_prove_writes_junit_sarif_github_summary(tmp_path):
    _honest(tmp_path)
    summary = tmp_path / "summary.md"
    summary.write_text("")
    env = dict(os.environ, PYTHONPATH=str(ROOT / "src"),
               GITHUB_STEP_SUMMARY=str(summary))
    proc = subprocess.run(
        [sys.executable, "-m", "showproof", "prove", "claim.json",
         "--no-history", "--bundle", "bundle",
         "--junit", "bundle/junit.xml",
         "--sarif", "bundle/showproof.sarif",
         "--github-summary", "--min-strength", "80"],
        cwd=tmp_path, capture_output=True, text=True, env=env,
        timeout=120)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert (tmp_path / "bundle" / "junit.xml").is_file()
    assert (tmp_path / "bundle" / "showproof.sarif").is_file()
    bundle_receipt = json.loads(
        (tmp_path / "bundle" / "receipt.json").read_text())
    assert bundle_receipt["route"]["command"] == "prove"
    assert "PASS" in summary.read_text()
