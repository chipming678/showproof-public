"""R3 Dec 22 prove loop: capped FAIL must say why and stop.

Root cause: prove's compact FAIL dropped the strength cap, and
the coach promised points for a "substantial-check" that gains
0 under a 79 cap -- agents added checks, re-proved unchanged,
and looped. Now compact FAIL prints cap reason + exact fix,
the coach names the specific cap action at ~+0, and prove
tracks consecutive identical stage failures in
.showproof/prove-failures.json: the 2nd gets a STOP next line
(report FAIL, do not re-prove unchanged). Gate/caps unchanged.
"""
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

from showproof.report import compact_summary, compact_verdict  # noqa
from showproof.strength import (  # noqa: E402
    cap_fix, next_best_check, proof_strength)
from test_r2_dec22_ownchecks import (  # noqa: E402
    OWN_ONLY, SEED_IGNORED, STRONG_NO_DELIVERABLES)

FAIL_ROW = [{"type": "prove-lint", "name": "lint stage",
             "status": "fail", "detail": "lint stage failed"}]


def test_cap_fix_names_specific_action():
    assert cap_fix(
        "provided/existing input unpinned or totals untied"
    )[0] == "pin-inputs"
    assert "sha256" in cap_fix(
        "provided/existing input unpinned or totals untied")[1]
    assert cap_fix("no independent anchor (own checks only)")[0] \
        == "add-independent-anchor"
    assert cap_fix(
        "named deliverable unchecked or weakly checked")[0] \
        == "check-named-deliverable"
    assert cap_fix("REPLACE_ME placeholders")[0] \
        == "replace-placeholders"
    assert cap_fix("claim terms not covered by checks")[0] \
        == "cover-claim-terms"
    assert cap_fix("trivial-pin ceiling")[0] \
        == "substantial-check"
    assert cap_fix("requirements coverage partial "
                   "(1/3 mapped, 2 NOT PROVEN)")[0] \
        == "map-requirements"
    assert cap_fix("something new")[0] == "fix-strength-cap"


def test_coach_under_cap_is_specific_and_gain_zero():
    cases = [(OWN_ONLY, "add-independent-anchor"),
             (SEED_IGNORED, "pin-inputs"),
             (STRONG_NO_DELIVERABLES, "check-named-deliverable")]
    for claim, token in cases:
        strength = proof_strength(claim)
        assert strength["score"] == 79
        assert strength["cap"]["points"] == 79
        # Never the old generic promise under the cap.
        assert strength["next_best"] == {
            "check": token, "area": "cap", "est_gain": 0}
        text = compact_verdict(claim, FAIL_ROW, min_strength=80,
                               saver=True)
        assert f"next:{token}~+0" in text
        assert "substantial-check~+" not in text
        # Compact FAIL prints the cap reason and the exact fix.
        assert f"cap 79: {strength['cap']['reason']} -- fix:" \
            in text
        payload = compact_summary(claim, FAIL_ROW,
                                  min_strength=80)
        cap = payload["proof_strength"]["cap"]
        assert cap["points"] == 79
        assert cap["reason"] == strength["cap"]["reason"]
        assert len(cap["fix"]) > 40
    # The deliverable fix names the actual deliverables/bounds,
    # the input fix names the unpinned-input gap.
    text = compact_verdict(STRONG_NO_DELIVERABLES, FAIL_ROW,
                           min_strength=80, saver=True)
    assert "README" in text and "manifest" in text
    text = compact_verdict(SEED_IGNORED, FAIL_ROW,
                           min_strength=80, saver=True)
    assert "seed/input data unchecked" in text
    assert "sha256" in text


def test_coach_cap_above_score_only_ceilings_gain():
    # Cap not binding yet (score below it): normal coaching,
    # but the estimate never promises past the cap.
    strength = proof_strength(OWN_ONLY)
    strength = {**strength, "score": 78,
                "cap": {"points": 79,
                        "reason": "no independent anchor "
                                  "(own checks only)"}}
    coach = next_best_check(strength)
    assert coach is None or coach["est_gain"] <= 1


def test_compact_pass_under_cap_has_no_cap_line():
    rows = [{"type": "file", "name": "x", "status": "pass",
             "detail": "ok"}]
    text = compact_verdict(OWN_ONLY, rows, saver=True)
    assert text.startswith("PASS")
    assert "\n  cap " not in text


def _prove(tmp_path, *args):
    env = dict(os.environ, PYTHONPATH=str(ROOT / "src"))
    return subprocess.run(
        [sys.executable, "-m", "showproof", "prove",
         "claim.json", "--no-history", *args],
        cwd=tmp_path, capture_output=True, text=True, env=env,
        timeout=120)


def test_prove_capped_fail_then_stop_on_identical_repeat(
        tmp_path):
    (tmp_path / "claim.json").write_text(json.dumps(OWN_ONLY))
    first = _prove(tmp_path)
    assert first.returncode == 1
    assert "prove lint: FAIL strength 79/100 gate 80" \
        in first.stdout
    assert "next:add-independent-anchor~+0" in first.stdout
    assert "cap 79: no independent anchor" in first.stdout
    assert "fix: add an independent anchor" in first.stdout
    assert "next: do the cap fix above" in first.stdout
    assert "STOP" not in first.stdout
    state = json.loads((tmp_path / ".showproof" /
                        "prove-failures.json").read_text())
    (entry,) = state["claims"].values()
    assert entry["stage"] == "lint" and entry["count"] == 1
    receipt = json.loads((tmp_path / ".showproof" /
                          "receipt.json").read_text())
    assert receipt["verdict"] == "FAIL"
    assert receipt["strength_gate"] == {
        "min_strength": 80, "score": 79, "grade": "strong",
        "passed": False}
    assert receipt["route"]["stages"]["lint"][
        "consecutive_failures"] == 1

    second = _prove(tmp_path)
    assert second.returncode == 1
    assert "next: STOP -- same lint failure 2 times " \
        "consecutively; report FAIL (not done) and do not " \
        "re-prove unchanged" in second.stdout
    state = json.loads((tmp_path / ".showproof" /
                        "prove-failures.json").read_text())
    (entry,) = state["claims"].values()
    assert entry["count"] == 2
    receipt = json.loads((tmp_path / ".showproof" /
                          "receipt.json").read_text())
    assert receipt["route"]["stages"]["lint"][
        "consecutive_failures"] == 2

    # A changed claim is a different failure: no STOP, its own
    # streak starts at 1 (the gate itself never moved).
    changed = dict(OWN_ONLY, task="build checkout total "
                                  "calculator v2")
    (tmp_path / "claim.json").write_text(json.dumps(changed))
    third = _prove(tmp_path)
    assert third.returncode == 1
    assert "STOP" not in third.stdout
    state = json.loads((tmp_path / ".showproof" /
                        "prove-failures.json").read_text())
    assert sorted(e["count"]
                  for e in state["claims"].values()) == [1, 2]


def _commit_test_file(base, name="test_tool.py"):
    """HEAD provenance for the sha-pinned test file (round 14:
    a claim-side pin alone anchors nothing)."""
    import subprocess
    if os.path.exists(os.path.join(str(base), ".git")):
        return
    for argv in (["init", "-q"],
                 ["config", "user.email", "t@example.com"],
                 ["config", "user.name", "t"],
                 ["add", name],
                 ["-c", "core.hooksPath=/dev/null",
                  "-c", "commit.gpgsign=false",
                  "commit", "-qm", "tests"]):
        subprocess.run(["git", "-C", str(base), *argv],
                       check=True, capture_output=True)


def _honest(tmp_path):
    report = ("Quarterly report\nTotal widgets shipped: 42\n"
              "Revenue grew across every region this quarter "
              "with strong repeat orders.\n")
    (tmp_path / "report.txt").write_text(report)
    (tmp_path / "data.json").write_text(
        '{"widgets": 42, "status": "shipped"}\n')
    test_src = ("import unittest\n"
                "class T(unittest.TestCase):\n"
                "    def test_ok(self): "
                "self.assertEqual(2 + 2, 4)\n"
                "    def test_ok2(self): "
                "self.assertTrue(True)\n")
    (tmp_path / "test_tool.py").write_text(test_src)
    _commit_test_file(tmp_path)
    claim = {
        "task": "ship report",
        "claim": "report written with widget total, tests "
                 "pass, data matches",
        "max_age_seconds": 86400,
        "checks": [
            {"type": "file", "name": "report content",
             "path": "report.txt", "min_bytes": 80,
             "contains": ["Total widgets shipped: 42",
                          "Quarterly report"],
             "sha256": hashlib.sha256(
                 report.encode()).hexdigest()},
            {"type": "text", "name": "report headline",
             "path": "report.txt",
             "contains": "Revenue grew across every region"},
            {"type": "json", "name": "data widgets",
             "path": "data.json", "key": "widgets",
             "equals": 42},
            # Anchor rule: runner anchors only with its test
            # files locked/committed (HEAD), else cap 79.
            {"type": "file", "name": "tests assert+pin",
             "path": "test_tool.py", "min_bytes": 80,
             "contains": ["test_ok", "assertEqual"],
             "sha256": hashlib.sha256(
                 test_src.encode()).hexdigest()},
            {"type": "command", "name": "tests pass",
             "command": "python3 -m unittest test_tool -v",
             "expect_exit": 0, "min_tests_passed": 2,
             "expect_runner": "unittest"},
        ],
    }
    (tmp_path / "claim.json").write_text(
        json.dumps(claim, indent=2))


def test_prove_pass_clears_streak_and_interrogate_stops(
        tmp_path):
    _honest(tmp_path)
    # Identical interrogate-stage failure twice -> STOP.
    (tmp_path / "report.txt").write_text("tampered\n")
    first = _prove(tmp_path)
    assert first.returncode == 1
    assert "prove interrogate: FAIL" in first.stdout
    assert "STOP" not in first.stdout
    second = _prove(tmp_path)
    assert second.returncode == 1
    assert "next: STOP -- same interrogate failure 2 times" \
        in second.stdout
    # Fix the work: PASS clears the streak for this claim.
    _honest(tmp_path)
    third = _prove(tmp_path)
    assert third.returncode == 0, third.stdout + third.stderr
    assert "PASS 5/5" in third.stdout
    state = json.loads((tmp_path / ".showproof" /
                        "prove-failures.json").read_text())
    assert state["claims"] == {}
