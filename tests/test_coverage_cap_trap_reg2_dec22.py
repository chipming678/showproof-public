"""Coverage-cap trap (Dec 22 R2 quality-gate re-gate 2, bdc78d7).

0/3 receipts: lint capped strength at 79 in 3/3 runs for
"README (weak bound only)", `next:` said fix the warning and
re-lint, and the warning never named a sufficient bound -- so
the weak model added other checks and re-linted up to 10x,
never reaching interrogate. Final claims already checked
README (min_bytes 100-200 + needles) and sample.

Fixes pinned here: the warning names the sufficient bound with
an exact example (first-run + re-run example-number needles,
min_bytes/min_length 500, or consistent_values) and those
bounds really clear the cap -- a short complete README needs
no padding to 500, a truncated one fails the number needles
at check time. When only the cap-79 coverage gap blocks, lint
next is fix the named bound in place OR interrogate next
naming it an honest non-claim, never a re-lint loop. Skill +
code recipe: deliverable at exact task path/root, README
written fence-safe (printf/python, no nested heredoc), re-read
with numbers matching the sample; byte budgets unchanged.
"""
import copy
import json
import os
import re
import sys

ROOT = os.path.join(os.path.dirname(__file__), "..")
sys.path.insert(0, os.path.join(ROOT, "src"))

from showproof.claim import parse_claim  # noqa: E402
from showproof.explain import (lint_claim, lint_next_action,  # noqa: E402
                               lint_text)
from showproof.strength import (  # noqa: E402
    deliverable_coverage_gap, deliverable_coverage_message,
    proof_strength)

BASE = {
    "input_lock": {
        "manifest_env": "SHOWPROOF_INPUT_LOCK",
        "manifest_sha256": "b" * 64,
        "inputs": ["tests/test_backup.py"]},
    "task": "Build backup.py in the current folder with "
            "sample_in, README.md example run, manifest.json "
            "and tests",
    "claim": "backup.py copies txt, writes manifest.json, "
             "skips unchanged, README example numbers match "
             "sample, tests pass",
    "max_age_seconds": 86400,
    "checks": [
        {"type": "file", "name": "impl", "path": "backup.py",
         "min_bytes": 500,
         "contains": ["def backup_files(src_dir, dest_dir):",
                      "sha256", "manifest.json"],
         "not_contains": ["TODO"]},
        {"type": "file", "name": "tests",
         "path": "tests/test_backup.py", "min_bytes": 300,
         # locked above: runner anchors (sha pin alone does not)
         "contains": ["TestBackupTool", "test_initial_backup",
                      "test_rerun_skipped"]},
        {"type": "file", "name": "manifest",
         "path": "backup_out/manifest.json", "min_bytes": 100,
         "contains": ["file1.txt", "file2.txt", "file3.txt",
                      "sha256"]},
        {"type": "file", "name": "sample",
         "path": "sample_in/file1.txt", "min_bytes": 10,
         "contains": ["hello sample one"]},
        {"type": "command", "name": "suite",
         "command": "python3 -m unittest tests/test_backup.py",
         "min_tests_passed": 2, "max_tests_skipped": 0,
         "stderr_contains": "Ran 2 tests"},
        {"type": "command", "name": "entry",
         "command": "python3 backup.py sample_in backup_out",
         "stdout_contains": "Copied: 3, Skipped: 0"},
    ],
}

GENERIC_README = {"type": "file", "name": "readme",
                  "path": "README.md", "min_bytes": 150,
                  "contains": ["File Backup Tool",
                               "Example Run"]}


def _claim(readme=GENERIC_README):
    claim = copy.deepcopy(BASE)
    if readme is not None:
        claim["checks"].append(copy.deepcopy(readme))
    return parse_claim(claim)


def _coverage_warnings(claim):
    return [w["message"] for w in lint_claim(claim)
            if w["message"].startswith(
                "deliverable coverage gap:")]


def test_weak_readme_warning_names_sufficient_bound_exactly():
    claim = _claim()
    gaps = deliverable_coverage_gap(claim, claim.checks)
    assert len(gaps) == 1 and gaps[0]["weak"], gaps
    assert proof_strength(claim)["score"] == 79
    warnings = _coverage_warnings(claim)
    assert len(warnings) == 1, warnings
    warning = warnings[0]
    # Exact example needles, both floors, consistent route --
    # and the anti-padding instruction for the 500 floor.
    assert 'contains: ["Copied: 3, Skipped: 0", ' \
           '"Copied: 0, Skipped: 3"]' in warning
    assert "real first-run + re-run example-number lines" \
        in warning
    assert "headings/generic needles do not clear it" in warning
    assert "min_bytes: 500 (file)" in warning
    assert "min_length: 500 (text/document)" in warning
    assert "never just raise the number" in warning
    assert 'consistent_values: [{"label": "Copied"' in warning
    assert '"value": 3' in warning
    # Strength suggestion carries the same named bound.
    suggestions = proof_strength(claim)["suggestions"]
    assert any("Copied: 3, Skipped: 0" in s
               and "consistent_values" in s
               for s in suggestions), suggestions


def test_exact_example_number_needles_clear_cap_short_readme():
    # Run-3 shape: min_bytes 100, both number lines needled.
    claim = _claim({"type": "file", "name": "readme",
                    "path": "README.md", "min_bytes": 100,
                    "contains": ["Copied: 3, Skipped: 0",
                                 "Copied: 0, Skipped: 3"]})
    assert deliverable_coverage_gap(claim, claim.checks) == []
    assert proof_strength(claim)["score"] > 79
    assert _coverage_warnings(claim) == []


def test_one_number_line_or_headings_still_weak():
    for needles in (["Copied: 3, Skipped: 0", "Example Run"],
                    ["First run", "Re-run (no changes):"],
                    ["Copied: 3", "Copied: 3"]):
        claim = _claim({"type": "file", "name": "readme",
                        "path": "README.md", "min_bytes": 200,
                        "contains": needles})
        gaps = deliverable_coverage_gap(claim, claim.checks)
        assert len(gaps) == 1 and gaps[0]["weak"], needles
        assert proof_strength(claim)["score"] == 79


def test_consistent_and_floor_bounds_clear_cap():
    consistent = _claim({
        "type": "document", "name": "readme",
        "path": "README.md", "contains": ["Example Run"],
        "consistent_values": [{
            "label": "Copied",
            "files": ["backup_out/summary.txt"], "value": 3}]})
    assert deliverable_coverage_gap(
        consistent, consistent.checks) == []
    assert proof_strength(consistent)["score"] > 79
    for readme in (
            {"type": "text", "name": "readme",
             "path": "README.md", "min_length": 500,
             "contains": ["Example Run"]},
            {"type": "file", "name": "readme",
             "path": "README.md", "min_bytes": 500,
             "contains": ["Example Run"]}):
        claim = _claim(readme)
        assert deliverable_coverage_gap(
            claim, claim.checks) == [], readme
        assert proof_strength(claim)["score"] > 79


def test_missing_deliverable_fix_names_path_and_needles():
    claim = _claim(None)
    gaps = deliverable_coverage_gap(claim, claim.checks)
    assert len(gaps) == 1 and not gaps[0]["weak"], gaps
    assert "Copied: 3, Skipped: 0" in gaps[0]["fix"]
    # Sample/manifest gaps name their own exact bound shape.
    claim = copy.deepcopy(BASE)
    claim["checks"] = [c for c in claim["checks"]
                       if c["name"] not in ("manifest",
                                            "sample")]
    claim["checks"].append({
        "type": "file", "name": "readme", "path": "README.md",
        "min_bytes": 100,
        "contains": ["Copied: 3, Skipped: 0",
                     "Copied: 0, Skipped: 3"]})
    gaps = deliverable_coverage_gap(parse_claim(claim))
    by_label = {g["deliverable"]: g["fix"] for g in gaps}
    assert '"path": "manifest.json"' in \
        by_label["manifest.json"]
    assert '"sha256"' in by_label["manifest.json"]
    assert '"path": "sample_in/<one real sample file>"' in \
        by_label["sample_in"]
    message = deliverable_coverage_message(gaps)
    assert "sufficient bound" in message


class _Claim:
    source_path = "claim.json"
    checks = []


COVERAGE_WARN = [{
    "level": "warn", "check": "claim",
    "message": "deliverable coverage gap: README (weak bound "
               "only) named in task/claim, strength caps at 79"}]
GATE_WARN = {"level": "warn", "check": "claim",
             "message": "proof strength 79/100 is under the "
                        "--min-strength 80 final gate"}


def test_lint_next_coverage_cap_only_offers_honest_exit():
    action = lint_next_action(
        _Claim(), COVERAGE_WARN + [GATE_WARN], "claim.json",
        strength={"score": 79,
                  "cap": {"points": 79,
                          "reason": "named deliverable "
                                    "unchecked"}})
    assert action.startswith(
        "fix the named coverage bound in place"), action
    assert "OR showproof interrogate claim.json next" in action
    assert "honest non-claim" in action
    assert "do not loop re-linting" in action
    assert "re-run: showproof lint" not in action
    assert "never rewrite wholesale" in action


def test_lint_next_coverage_plus_other_cap_still_fix_first():
    # Final3: coverage + self-pin now names the one-line
    # contains_commit deletion first (see final3 traps test).
    action = lint_next_action(
        _Claim(),
        COVERAGE_WARN + [{"level": "warn", "check": "claim",
                          "message": "git contains_commit "
                                     "self-pin: repo pins "
                                     "'HEAD', caps at 79"}],
        "claim.json", strength={"score": 79})
    assert action.startswith(
        "delete the contains_commit line"), action
    for other in ("provided-input coverage gap: seed unpinned",
                  "no independent anchor: every expected value "
                  "can be copied"):
        action = lint_next_action(
            _Claim(),
            COVERAGE_WARN + [{"level": "warn",
                              "check": "claim",
                              "message": other}],
            "claim.json", strength={"score": 79})
        assert action.startswith(
            "fix strength-blocking warning in place"), action
    # Not at the cap, and errors, keep the old routes.
    action = lint_next_action(_Claim(), COVERAGE_WARN,
                              "claim.json",
                              strength={"score": 78})
    assert action.startswith(
        "fix strength-blocking warning in place")
    action = lint_next_action(
        _Claim(),
        COVERAGE_WARN + [{"level": "error", "check": "claim",
                          "message": "REPLACE_ME"}],
        "claim.json", strength={"score": 79})
    assert action.startswith("fix [error]s first")


def test_lint_text_reg2_shape_next_is_not_relint():
    claim = _claim()
    strength = proof_strength(claim)
    text = lint_text(claim, lint_claim(claim,
                                       strength=strength),
                     strength=strength,
                     claim_path="claim.json")
    assert "Copied: 0, Skipped: 3" in text
    last = text.rstrip().splitlines()[-1]
    assert last.startswith(
        "next: fix the named coverage bound in place"), last
    assert "interrogate claim.json next" in last
    assert "honest non-claim" in last


def test_interrogate_gap_names_same_sufficient_bound(tmp_path):
    from showproof.interrogate import interrogate_claim
    files = {
        "backup.py": (
            "import hashlib\n"
            "def backup_files(src_dir, dest_dir):\n"
            "    return hashlib.sha256(b'x').hexdigest()\n"
            "# manifest.json padding\n" * 40),
        "tests/test_backup.py": (
            "import unittest\n"
            "class TestBackupTool(unittest.TestCase):\n"
            "    def test_initial_backup(self):\n"
            "        self.assertTrue(True)\n"
            "    def test_rerun_skipped(self):\n"
            "        self.assertTrue(True)\n"),
        "backup_out/manifest.json": json.dumps(
            {"file1.txt": {"sha256": "a"}, "file2.txt": {},
             "file3.txt": {}}) + " " * 100,
        "README.md": "# File Backup Tool\nExample Run\n",
        "sample_in/file1.txt": "hello sample one\n",
    }
    for rel, text in files.items():
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    claim = copy.deepcopy(BASE)
    claim["checks"].append(copy.deepcopy(GENERIC_README))
    claim["checks"][-2] = {
        "type": "command", "name": "entry",
        "command": "python3 -c \"print('Copied: 3, "
                   "Skipped: 0')\" sample_in backup_out",
        "stdout_contains": "Copied: 3, Skipped: 0"}
    claim_path = tmp_path / "claim.json"
    claim_path.write_text(json.dumps(claim), encoding="utf-8")
    report = interrogate_claim(str(claim_path))
    gaps = [r for r in report["risks"]
            if r["attack"] == "deliverable-gap"]
    assert len(gaps) == 1, report["risks"]
    assert "Copied: 0, Skipped: 3" in gaps[0]["detail"]
    assert "min_length: 500" in gaps[0]["detail"]
    assert "consistent_values" in gaps[0]["detail"]


def test_skill_recipe_fence_safe_root_reread_within_budgets():
    def flat(rel):
        with open(os.path.join(ROOT, rel),
                  encoding="utf-8") as fh:
            return re.sub(r"\s+", " ", fh.read())
    core_path = os.path.join(ROOT, "skills/showproof/SKILL.md")
    code_path = os.path.join(
        ROOT, "skills/showproof/recipes/code.md")
    assert os.path.getsize(core_path) == 4639
    assert os.path.getsize(code_path) == 8170
    core = flat("skills/showproof/SKILL.md")
    assert "exact named path" in core
    assert "Deliverable at exact task path/root" in flat("skills/showproof/recipes/code.md")
    assert "fence-safe" in flat("skills/showproof/recipes/code.md")
    assert "numbers match sample" in flat("skills/showproof/recipes/code.md")
    code = flat("skills/showproof/recipes/code.md")
    assert "Deliverable at exact task path/root" in code
    assert "`./backup.py`, never `src/backup.py`/new subdir" \
        in code
    assert "write fence-safe via `printf` or python " \
           "file-write, never nested ``` inside heredoc" in code
    assert "truncates README at fence" in code
    assert "re-read README, check first-run/re-run numbers " \
           "match sample" in code
    assert "needle those exact number lines" in code
