"""Final2 traps (Dec 22 R2 quality-gate final2, master 3285784).

Run 1 pinned every sample_in file by sha256 yet the
provided-input cap (79) never cleared: the claim called
sample_in an "un-claimed seed fixture", sample_in was not
recognised as command-read input, and the interrogate guard
converted 10/10 real passes into FAIL 10/11. Runs 2/3 burned
turns on HEAD contains_commit amend churn and clean-tree
failures from proof-generated artifacts.

Fixes pinned here: the provided-input cap does not fire when
every command-read sample file is sha256-pinned (partial pins
keep the gap and name the exact exit); a warn-level coverage
cap alone does not make the interrogate guard FAIL real
passes (cap named, check proceeds); skill/recipe ban HEAD
commit-pins and say to gitignore proof artifacts before a
clean-tree check, byte-neutral.
"""
import copy
import json
import os
import re
import subprocess
import sys

ROOT = os.path.join(os.path.dirname(__file__), "..")
sys.path.insert(0, os.path.join(ROOT, "src"))

from showproof.strength import provided_input_gap  # noqa: E402

# Run-1 shape, verbatim in structure: seed framing in the
# claim text, command reads sample_in, all four sample files
# sha256-pinned, README + manifest + both run numbers checked.
RUN1 = {
    "task": "Build a file backup tool with manifest and skipping",
    "claim": "backup.py copies .txt files, writes manifest.json, "
             "skips unchanged on re-run, and tests pass "
             "(sample_in is un-claimed seed fixture)",
    "max_age_seconds": 86400,
    "checks": [
        {"type": "file", "path": "backup.py", "min_bytes": 500,
         "contains": ["def backup_files", "manifest.json",
                      "sha256"],
         "not_contains": ["TODO", "NotImplementedError"]},
        {"type": "file", "path": "README.md",
         "contains": ["Copied: 3, Skipped: 0",
                      "Copied: 0, Skipped: 3"],
         "not_contains": ["TODO"]},
        {"type": "command",
         "command": "python3 -m unittest tests/test_backup.py",
         "expect_exit": 0, "min_tests_passed": 2,
         "max_tests_skipped": 0,
         "stdout_not_contains": ["FAILED", "Traceback"]},
        {"type": "command",
         "command": "python3 backup.py sample_in sample_out",
         "expect_exit": 0,
         "stdout_contains": ["Copied: 3", "Skipped: 0"]},
        {"type": "file", "path": "sample_out/manifest.json",
         "min_bytes": 50,
         "contains": ["file1.txt", "sha256"],
         "not_contains": ["TODO"]},
        {"type": "file", "path": "sample_in/file1.txt",
         "contains": ["Hello world from file 1 uniquely "
                      "identifiable"]},
        {"type": "file", "path": "sample_in/file1.txt",
         "sha256": "d" * 64},
        {"type": "file", "path": "sample_in/file2.txt",
         "sha256": "a" * 64},
        {"type": "file", "path": "sample_in/file3.txt",
         "sha256": "1" * 64},
        {"type": "file", "path": "sample_in/image.png",
         "sha256": "3" * 64},
    ],
}


def test_all_command_read_sample_files_pinned_clears_cap():
    assert provided_input_gap(copy.deepcopy(RUN1)) == []


def test_sample_data_file_arg_pinned_clears_cap():
    claim = copy.deepcopy(RUN1)
    claim["checks"][3] = {
        "type": "command",
        "command": "python3 backup.py sample/orders.csv out",
        "expect_exit": 0, "stdout_contains": ["Copied: 3"]}
    claim["checks"] = [c for c in claim["checks"]
                       if not str(c.get("path", "")).startswith(
                           "sample_in/")]
    claim["checks"].append(
        {"type": "file", "path": "sample/orders.csv",
         "sha256": "b" * 64})
    assert provided_input_gap(claim) == []


def test_partial_sample_pin_keeps_gap_and_names_exact_exit():
    claim = copy.deepcopy(RUN1)
    claim["checks"] = [c for c in claim["checks"]
                       if c.get("path") != "sample_in/image.png"]
    claim["checks"].append(
        {"type": "file", "path": "sample_in/image.png",
         "min_bytes": 10})
    gaps = provided_input_gap(claim)
    assert gaps, "one unpinned command-read sample file must gap"
    joined = "; ".join(gaps)
    assert "sha256-pin every sample file the command reads" \
        in joined, gaps
    assert "drop the seed" in joined, gaps


def test_no_sample_pin_keeps_gap():
    claim = copy.deepcopy(RUN1)
    for check in claim["checks"]:
        check.pop("sha256", None)
    assert provided_input_gap(claim)


# --- interrogate guard: warn-cap alone -----------------------

def _report(risks, baseline="PASS", strength=79):
    return {"claim": "claim.json", "ok": False,
            "baseline": {"verdict": baseline, "passed": 10,
                         "total": 10, "failures": []},
            "proof_strength": strength, "attacks_run": 5,
            "attacks_survived": 5, "risks": risks}


WARN_CAP = [{"attack": "input-coverage-gap", "check": "claim",
             "severity": "warn",
             "detail": "provided-input coverage gap: seed"}]


def test_warn_cap_only_detection():
    from showproof.interrogate import warn_cap_only
    assert warn_cap_only(_report(WARN_CAP))
    assert warn_cap_only(_report(
        WARN_CAP + [{"attack": "deliverable-gap",
                     "check": "claim", "severity": "warn",
                     "detail": "README weak"}]))
    # Any real risk beside the cap, a high severity, a weak
    # bound, or a failing baseline is not warn-cap alone.
    assert not warn_cap_only(_report(
        WARN_CAP + [{"attack": "weak-bound", "check": "claim",
                     "severity": "warn", "detail": "lint"}]))
    assert not warn_cap_only(_report(
        [{"attack": "input-coverage-gap", "check": "claim",
          "severity": "high", "detail": "seed"}]))
    assert not warn_cap_only(_report(WARN_CAP, baseline="FAIL"))
    assert not warn_cap_only(_report([]))


def test_warn_cap_only_next_is_check_not_fix_loop():
    from showproof.interrogate import (
        format_interrogate, interrogate_next_action)
    report = _report(WARN_CAP)
    action = interrogate_next_action(report, "claim.json")
    assert action.startswith("showproof check claim.json"), action
    assert "--min-strength 80" not in action, action
    assert "warn" in action and "cap" in action, action
    text = format_interrogate(report, claim_path="claim.json")
    assert "INTERROGATE WARN" in text, text
    assert "INTERROGATE FAIL" not in text, text


def test_guard_passes_warn_cap_only_names_cap(tmp_path):
    from showproof.cli import (
        _interrogate_guard_result, _record_interrogate_state)
    claim_path = tmp_path / "claim.json"
    claim_path.write_text(json.dumps(RUN1), encoding="utf-8")
    _record_interrogate_state(str(claim_path), _report(WARN_CAP))
    guard = _interrogate_guard_result(str(claim_path))
    assert guard is not None
    assert guard["status"] == "pass", guard
    assert guard["passed"] is True
    assert any("warn" in w and "cap" in w
               for w in guard["warnings"]), guard


def test_guard_still_fails_real_risk(tmp_path):
    from showproof.cli import (
        _interrogate_guard_result, _record_interrogate_state)
    claim_path = tmp_path / "claim.json"
    claim_path.write_text(json.dumps(RUN1), encoding="utf-8")
    risks = WARN_CAP + [{"attack": "weak-bound",
                         "check": "claim", "severity": "warn",
                         "detail": "lint warning"}]
    _record_interrogate_state(str(claim_path), _report(risks))
    guard = _interrogate_guard_result(str(claim_path))
    assert guard["status"] == "fail", guard


def test_check_proceeds_after_warn_cap_only_interrogate(tmp_path):
    (tmp_path / "out.txt").write_text(
        "hello world distinctive\n", encoding="utf-8")
    claim = {"task": "t", "claim": "out exists",
             "checks": [{"type": "file", "path": "out.txt",
                         "contains": ["hello world distinctive"]}]}
    claim_path = tmp_path / "claim.json"
    claim_path.write_text(json.dumps(claim), encoding="utf-8")
    from showproof.cli import _record_interrogate_state
    _record_interrogate_state(str(claim_path), _report(WARN_CAP))
    env = dict(os.environ,
               PYTHONPATH=os.path.join(ROOT, "src"))
    result = subprocess.run(
        [sys.executable, "-m", "showproof", "check", "claim.json"],
        cwd=tmp_path, env=env, capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "PASS" in result.stdout, result.stdout


# --- skill / recipe guidance, byte-neutral -------------------

def _flat(rel):
    with open(os.path.join(ROOT, rel), encoding="utf-8") as fh:
        return re.sub(r"\s+", " ", fh.read())


def test_skill_recipe_git_traps_byte_neutral():
    core_path = os.path.join(ROOT, "skills/showproof/SKILL.md")
    code_path = os.path.join(
        ROOT, "skills/showproof/recipes/code.md")
    assert os.path.getsize(core_path) == 8997
    assert os.path.getsize(code_path) == 8170
    core = _flat("skills/showproof/SKILL.md")
    code = _flat("skills/showproof/recipes/code.md")
    for text in (core, code):
        # Never pin HEAD/current commit in the same repo.
        assert "never `contains_commit` head" in text.lower(), text
        # Gitignore proof artifacts before clean-tree checks.
        assert ".gitignore" in text
        assert "__pycache__/" in text
        assert ".showproof/" in text
        assert "clean" in text
    assert "backup_out/" in code
    assert "sample_out/" in code
    # Warn-cap-only interrogate proceeds to check, capped.
    assert "warn-cap" in core
