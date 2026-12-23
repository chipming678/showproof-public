"""Interrogate: deterministic adversarial self-test of a claim.

An honest claim survives every mutation attack in the sandbox
copy; a weak claim (size-only file check, echo fake runner, no
freshness bound) is caught. Originals are never modified.
"""
import hashlib
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.cli import main
from showproof.interrogate import interrogate_claim

REPORT = ("Quarterly report\n"
          "Total widgets shipped: 42\n"
          "Revenue grew across every region this quarter with "
          "strong repeat orders.\n")
TEST_TOOL = ("import unittest\n"
             "class T(unittest.TestCase):\n"
             "    def test_ok(self): self.assertEqual(2 + 2, 4)\n"
             "    def test_ok2(self): self.assertTrue(True)\n")


def _write(base, name, text):
    path = os.path.join(base, name)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)
    return path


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


def _honest(base):
    _write(base, "report.txt", REPORT)
    _write(base, "data.json", '{"widgets": 42, "status": "shipped"}\n')
    _write(base, "test_tool.py", TEST_TOOL)
    _commit_test_file(base)
    sha = hashlib.sha256(REPORT.encode()).hexdigest()
    claim = {
        "task": "ship report",
        "claim": "report written with widget total, tests pass, "
                 "data matches",
        "max_age_seconds": 86400,
        "checks": [
            {"type": "file", "name": "report content",
             "path": "report.txt", "min_bytes": 80,
             "contains": ["Total widgets shipped: 42",
                          "Quarterly report"],
             "sha256": sha},
            {"type": "text", "name": "report headline",
             "path": "report.txt",
             "contains": "Revenue grew across every region"},
            {"type": "json", "name": "data widgets",
             "path": "data.json", "key": "widgets", "equals": 42},
            {"type": "file", "name": "tests assert+pin",
             "path": "test_tool.py", "min_bytes": 80,
             "contains": ["test_ok", "assertEqual"],
             "sha256": hashlib.sha256(
                 TEST_TOOL.encode()).hexdigest()},
            {"type": "command", "name": "tests pass",
             "command": "python3 -m unittest test_tool -v",
             "expect_exit": 0, "min_tests_passed": 2,
             "expect_runner": "unittest"},
        ],
    }
    return _write(base, "honest.json", json.dumps(claim, indent=2))


def _weak(base):
    _write(base, "report.txt", REPORT)
    claim = {
        "task": "ship report", "claim": "done",
        "checks": [
            {"type": "file", "name": "report exists",
             "path": "report.txt", "min_bytes": 10},
            {"type": "command", "name": "tests",
             "command": "echo '42 passed'",
             "stdout_contains": "42 passed"},
        ],
    }
    return _write(base, "weak.json", json.dumps(claim, indent=2))


def test_honest_claim_survives(tmp_path):
    claim = _honest(str(tmp_path))
    report = interrogate_claim(claim)
    assert report["baseline"] == {"verdict": "PASS", "passed": 5,
                                   "total": 5, "failures": []}
    assert report["attacks_run"] >= 10
    assert report["attacks_survived"] == report["attacks_run"]
    assert report["risks"] == []
    assert report["ok"] is True


def test_weak_claim_caught(tmp_path):
    claim = _weak(str(tmp_path))
    report = interrogate_claim(claim)
    assert report["baseline"]["verdict"] == "PASS"
    assert report["ok"] is False
    attacks = {r["attack"] for r in report["risks"]}
    # Size-only check survives content swap and staleness;
    # echo command is a fake runner; bounds/strength are weak.
    assert {"swap-evidence", "stale-evidence", "fake-runner",
            "weak-bound"} <= attacks
    assert report["attacks_survived"] < report["attacks_run"]


def test_originals_never_modified(tmp_path):
    claim = _weak(str(tmp_path))
    target = tmp_path / "report.txt"
    before = (target.read_bytes(), target.stat().st_mtime_ns)
    interrogate_claim(claim)
    after = (target.read_bytes(), target.stat().st_mtime_ns)
    assert before == after


def test_number_mutation_binds_numeric_claim(tmp_path):
    # A claim pinning only the number: flipping it in the
    # evidence must FAIL, so no mutate-number risk is reported,
    # while the same-size swap is also bound by contains.
    _write(str(tmp_path), "report.txt", REPORT)
    claim = {"task": "count", "claim": "42 widgets",
             "max_age_seconds": 86400,
             "checks": [{"type": "file", "name": "count",
                         "path": "report.txt",
                         "contains": "Total widgets shipped: 42"}]}
    path = _write(str(tmp_path), "claim.json", json.dumps(claim))
    report = interrogate_claim(path)
    assert not [r for r in report["risks"]
                if r["attack"] == "mutate-number"]


def test_stale_receipt_caught(tmp_path):
    claim = _honest(str(tmp_path))
    receipt = _write(str(tmp_path), "receipt.json", json.dumps({
        "verdict": "PASS", "claim_hash": "0" * 64,
        "checked_at": "2020-01-01T00:00:00Z"}))
    report = interrogate_claim(claim, receipt_path=receipt)
    stale = [r for r in report["risks"]
             if r["attack"] == "stale-receipt"]
    assert stale and report["ok"] is False


def test_baseline_fail_skips_mutations(tmp_path):
    _write(str(tmp_path), "report.txt", REPORT)
    claim = {"task": "x", "claim": "y",
             "checks": [{"type": "file", "name": "missing",
                         "path": "nope.txt", "min_bytes": 10}]}
    path = _write(str(tmp_path), "claim.json", json.dumps(claim))
    report = interrogate_claim(path)
    assert report["baseline"]["verdict"] == "FAIL"
    assert report["attacks_run"] == 0
    assert report["ok"] is False


def test_cli_exit_codes_and_json(tmp_path, capsys):
    honest = _honest(str(tmp_path))
    assert main(["interrogate", honest]) == 0
    out = capsys.readouterr().out
    assert "INTERROGATE PASS" in out
    weak = _weak(str(tmp_path))
    assert main(["interrogate", weak, "--json"]) == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is False
    assert payload["risks"]
    assert main(["interrogate", str(tmp_path / "missing.json")]) == 2
