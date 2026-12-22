"""Light mode (`check --light` / `init --light`), Dec 22.

Light is an explicit tiny low-risk preset, not a weaker
verdict: exactly 2 checks (file + command, other shapes
refused pre-run), stdout is compact, the strength gate is
exactly 50 (any --min-strength combination is a usage
error), and every receipt format is labelled not-full-proof.
Full checks are unchanged (no ``mode`` key, no default gate).
"""
import json
import os
import subprocess
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.completions import _CONFLICTS
from showproof.history import format_log
from showproof.precommit import _FORBIDDEN_FLAGS
from showproof.report import (LIGHT_NON_CLAIM, compact_summary,
                              compact_verdict, github_summary_md,
                              junit_xml, markdown_receipt,
                              non_claims, sarif_report, summarize,
                              terminal_verdict)
from showproof.strength import proof_strength
from showproof.templates import get_light_template

SRC = os.path.join(os.path.dirname(__file__), "..", "src")


def _run(*argv, cwd, env_extra=None):
    env = dict(os.environ, PYTHONPATH=SRC,
               SHOWPROOF_NO_HISTORY="1")
    env.pop("SHOWPROOF_TOKEN_SAVER", None)
    env.pop("GITHUB_STEP_SUMMARY", None)
    if env_extra:
        env.update(env_extra)
    return subprocess.run(
        [sys.executable, "-m", "showproof", *argv],
        capture_output=True, text=True, cwd=cwd, env=env,
        timeout=120)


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
    return claim, str(path)


def _weak_claim(tmp_path):
    # Light-shaped (file + command) but weak: existence plus an
    # inline snippet earns almost nothing, so the exact-50 gate
    # FAILs it while a full check PASSes with no gate.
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
    return claim, str(path)


RESULTS = [{"type": "file", "name": "c", "status": "pass",
            "detail": "ok", "evidence": {}},
           {"type": "command", "name": "tests", "status": "pass",
            "detail": "ok", "evidence": {}}]
# Strong enough (60) to PASS the light gate, like a filled
# init --light claim.
_CHECKS = [
    {"type": "file", "path": "module.py", "min_bytes": 200,
     "contains": "def parse_widget_header",
     "not_contains": "TODO"},
    {"type": "command",
     "command": "python3 -m pytest test_widget.py -q",
     "stdout_contains": "passed",
     "stdout_not_contains": "Traceback",
     "min_tests_passed": 3, "max_tests_skipped": 0}]
LIGHT_CLAIM = {"task": "t", "_light_mode": True,
               "max_age_seconds": 3600, "checks": _CHECKS}
FULL_CLAIM = {"task": "t", "max_age_seconds": 3600,
              "checks": _CHECKS}


# ---------------------------------------------------------- report

def test_report_labels_light_everywhere_and_full_nowhere():
    summary = summarize(LIGHT_CLAIM, RESULTS, min_strength=50)
    assert summary["mode"] == "light"
    assert summary["non_claims"][0] == LIGHT_NON_CLAIM
    assert "mode" not in summarize(FULL_CLAIM, RESULTS)
    assert LIGHT_NON_CLAIM not in summarize(
        FULL_CLAIM, RESULTS)["non_claims"]

    payload = compact_summary(LIGHT_CLAIM, RESULTS,
                              min_strength=50)
    assert payload["mode"] == "light"
    head = compact_verdict(LIGHT_CLAIM, RESULTS,
                           min_strength=50).splitlines()[0]
    assert head.startswith("LIGHT PASS 2/2 ")
    assert "not full proof" in head
    # Saver stdout suppresses the non-claim tail; the LIGHT
    # prefix must still label it.
    saver_head = compact_verdict(
        LIGHT_CLAIM, RESULTS, min_strength=50,
        saver=True).splitlines()[0]
    assert saver_head.startswith("LIGHT PASS ")

    assert "Verdict: PASS (light mode, not full proof)" in \
        terminal_verdict(LIGHT_CLAIM, RESULTS, min_strength=50)
    assert "receipt: PASS (light mode, not full proof)" in \
        markdown_receipt(LIGHT_CLAIM, RESULTS, min_strength=50)
    assert "showproof: PASS (light mode, not full proof)" in \
        github_summary_md(LIGHT_CLAIM, RESULTS, min_strength=50)
    assert 'name="mode" value="light"' in junit_xml(
        LIGHT_CLAIM, RESULTS, min_strength=50)
    sarif = sarif_report(LIGHT_CLAIM, RESULTS, min_strength=50)
    assert sarif["runs"][0]["properties"]["mode"] == "light"


def test_history_log_labels_light():
    entry = {"checked_at": "2026-12-22T00:00:00Z",
             "verdict": "PASS", "passed": 2, "total": 2,
             "task": "small fix", "claim": "claim.json",
             "mode": "light"}
    assert "[light mode, not full proof]" in format_log([entry])
    del entry["mode"]
    assert "light mode" not in format_log([entry])


def test_non_claims_light_first_on_fail_too():
    failed = [dict(RESULTS[0], status="fail")]
    assert non_claims(LIGHT_CLAIM, failed)[0] == LIGHT_NON_CLAIM
    assert non_claims(FULL_CLAIM, failed)[0] != LIGHT_NON_CLAIM


# ------------------------------------------------------------- CLI

def test_light_pass_compact_receipt_bundle_history(tmp_path):
    claim, path = _strong_claim(tmp_path)
    assert proof_strength(claim)["score"] >= 50
    summary_file = tmp_path / "summary.md"
    proc = _run("check", path, "--light",
                "--receipt-out", "receipt.json",
                "--bundle", "evidence",
                "--junit", "junit.xml", "--sarif", "out.sarif",
                "--github-summary", cwd=tmp_path,
                env_extra={"SHOWPROOF_NO_HISTORY": "0",
                           "GITHUB_STEP_SUMMARY":
                           str(summary_file)})
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert proc.stdout.splitlines()[0].startswith("LIGHT PASS 2/2 ")
    assert "not full proof" in proc.stdout

    receipt = json.loads((tmp_path / "receipt.json").read_text())
    assert receipt["mode"] == "light"
    assert receipt["verdict"] == "PASS"
    assert receipt["strength_gate"]["min_strength"] == 50
    assert receipt["strength_gate"]["passed"] is True
    assert receipt["non_claims"][0] == LIGHT_NON_CLAIM

    bundle_receipt = json.loads(
        (tmp_path / "evidence" / "receipt.json").read_text())
    assert bundle_receipt["mode"] == "light"
    assert "light mode" in (
        tmp_path / "evidence" / "index.html").read_text()
    assert "light mode, not full proof" in (
        tmp_path / "evidence" / "receipt.md").read_text()
    assert 'name="mode" value="light"' in (
        tmp_path / "junit.xml").read_text()
    sarif = json.loads((tmp_path / "out.sarif").read_text())
    assert sarif["runs"][0]["properties"]["mode"] == "light"
    assert "light mode, not full proof" in \
        summary_file.read_text()

    history = (tmp_path / ".showproof"
               / "history.jsonl").read_text().splitlines()
    entry = json.loads(history[-1])
    assert entry["mode"] == "light"
    assert entry["strength_gate"]["min_strength"] == 50


def test_light_weak_claim_fails_gate_full_check_unchanged(tmp_path):
    claim, path = _weak_claim(tmp_path)
    assert proof_strength(claim)["score"] < 50
    proc = _run("check", path, "--light", cwd=tmp_path)
    assert proc.returncode == 1
    assert proc.stdout.splitlines()[0].startswith("LIGHT FAIL ")
    assert "gate 50 not met" in proc.stdout

    # The same claim under a full check still PASSes with no
    # default gate and no light label: light weakened nothing.
    proc = _run("check", path, "--json", cwd=tmp_path)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    receipt = json.loads(proc.stdout)
    assert receipt["verdict"] == "PASS"
    assert "mode" not in receipt
    assert "strength_gate" not in receipt


def test_light_gate_exactly_50_no_min_strength_combo(tmp_path):
    _claim, path = _strong_claim(tmp_path)
    for gate in ("10", "50", "100"):
        proc = _run("check", path, "--light",
                    "--min-strength", gate, cwd=tmp_path)
        assert proc.returncode == 2, gate
        assert "--light already sets" in proc.stderr
        assert "exactly 50" in proc.stderr
        assert "drop --light" in proc.stderr


def test_light_gate_combo_and_shape_run_nothing(tmp_path):
    marker = tmp_path / "ran.txt"
    claim = {"task": "side effect", "checks": [
        {"type": "command", "name": "touch",
         "command": f"{sys.executable} -c \"open('ran.txt',"
                    "'w').write('x')\""}]}
    path = tmp_path / "claim.json"
    path.write_text(json.dumps(claim))
    proc = _run("check", str(path), "--light",
                "--min-strength", "0", cwd=tmp_path)
    assert proc.returncode == 2
    assert not marker.exists()
    # Shape alone (1 command check, no file check) also refuses
    # pre-run: the marker command never executes.
    proc = _run("check", str(path), "--light", cwd=tmp_path)
    assert proc.returncode == 2
    assert "exactly 2 checks" in proc.stderr
    assert not marker.exists()


def test_light_stdout_conflicts(tmp_path):
    _claim, path = _weak_claim(tmp_path)
    for flag in ("--json", "--markdown"):
        proc = _run("check", path, "--light", flag, cwd=tmp_path)
        assert proc.returncode == 2, flag
        assert "--light" in proc.stderr
        assert "--receipt-out" in proc.stderr
    proc = _run("check", path, "--light", "--github-summary",
                cwd=tmp_path)
    assert proc.returncode == 2
    assert "--light" in proc.stderr


def test_light_token_saver_and_since_compatible(tmp_path):
    _claim, path = _strong_claim(tmp_path)
    proc = _run("check", path, "--light", "--token-saver",
                cwd=tmp_path)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert proc.stdout.splitlines()[0].startswith("LIGHT PASS ")
    receipt = tmp_path / ".showproof" / "receipt.json"
    assert json.loads(receipt.read_text())["mode"] == "light"

    proc = _run("check", path, "--light", "--compact",
                "--since", str(receipt), cwd=tmp_path)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert proc.stdout.splitlines()[0].startswith("LIGHT PASS ")


def test_light_dry_run_previews_gate(tmp_path):
    _claim, path = _strong_claim(tmp_path)
    proc = _run("check", path, "--light", "--dry-run", "--json",
                cwd=tmp_path)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    payload = json.loads(proc.stdout)
    assert payload["mode"] == "light"
    assert payload["executed"] is False
    assert payload["strength_gate"]["min_strength"] == 50
    assert "not full proof" in payload["note"]

    proc = _run("check", path, "--light", "--dry-run",
                cwd=tmp_path)
    assert proc.returncode == 0
    assert "light mode, not full proof" in proc.stdout
    assert "--light" in proc.stdout


def test_init_light_two_checks_and_conflicts(tmp_path):
    proc = _run("init", "claim.json", "--light", cwd=tmp_path)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "check claim.json --light" in proc.stdout
    assert "not full proof" in proc.stdout
    claim = json.loads((tmp_path / "claim.json").read_text())
    assert len(claim["checks"]) == 2
    assert [c["type"] for c in claim["checks"]] == \
        ["file", "command"]

    # Untouched placeholders FAIL light, like every template.
    proc = _run("check", "claim.json", "--light", cwd=tmp_path)
    assert proc.returncode == 1
    assert proc.stdout.splitlines()[0].startswith("LIGHT FAIL ")

    for extra in (("--template", "code"), ("--from", "x.mp4"),
                  ("--suggest",)):
        proc = _run("init", "other.json", "--light", *extra,
                    cwd=tmp_path)
        assert proc.returncode == 2, extra
        assert "--light" in proc.stderr


def test_filled_light_template_clears_gate():
    filled = json.loads(json.dumps(get_light_template())
                        .replace("REPLACE_ME/src/module.py",
                                 "src/parser.py")
                        .replace(
                            "REPLACE_ME_FUNCTION_OR_CLASS_NAME",
                            "def parse_widget_header")
                        .replace("REPLACE_ME/tests",
                                 "tests/test_parser.py")
                        .replace("REPLACE_ME: small fix done",
                                 "Fix widget header parsing"))
    assert "REPLACE_ME" not in json.dumps(filled)
    assert proof_strength(filled)["score"] >= 50


def test_help_and_flag_surfaces(tmp_path):
    proc = _run("check", "--help", cwd=tmp_path)
    assert "--light" in proc.stdout
    assert "not full proof" in proc.stdout
    proc = _run("init", "--help", cwd=tmp_path)
    assert "--light" in proc.stdout
    # Hook judges in full; completions suppress conflict pairs.
    assert "--light" in _FORBIDDEN_FLAGS
    assert ("json", "light") in _CONFLICTS["check"]
    assert ("markdown", "light") in _CONFLICTS["check"]
    assert ("light", "min_strength") in _CONFLICTS["check"]
    assert ("light", "template") in _CONFLICTS["init"]
