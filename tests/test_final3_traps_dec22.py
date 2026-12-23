"""Final3 traps (Dec 22 R2 quality-gate final3, master bd4bf28).

Run 1 sat at lint 79 (git HEAD contains_commit self-pin +
README weak bound) editing needles all run, removing the pin
only on turn 30 in a command that broke on quoting. Run 3
reached lint 93 with a README ending at ``## Usage`` and no
example numbers, then interrogate baseline FAILed on the
stateful backup command (destination already backed up) and
git clean-tree (``__pycache__/``/``backup_out/``), with the
``.gitignore`` fix arriving at turn 30.

Fixes pinned here: a self-pin warning makes lint ``next:``
the one-line contains_commit deletion itself (same-repo pin
forbidden, never replace with HEAD/branch/current sha), first
even beside a coverage gap; a README on disk without the
example numbers its check asserts (or with generic needles
cleared only by a 500 floor/consistent_values on an
example/sample/manifest task) is a coverage gap capping
strength at 79, not lint 93; skill/recipe say fresh
destination in the stateful command itself and
``.gitignore`` written+committed before first interrogate,
byte-neutral.
"""
import copy
import json
import os
import re
import sys

ROOT = os.path.join(os.path.dirname(__file__), "..")
sys.path.insert(0, os.path.join(ROOT, "src"))

from showproof.claim import load_claim  # noqa: E402
from showproof.explain import (  # noqa: E402
    lint_claim, lint_next_action, lint_text)
from showproof.strength import (  # noqa: E402
    deliverable_coverage_gap, git_self_pin_gap, proof_strength)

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
         "command": "rm -rf backup_out && python3 backup.py "
                    "sample_in backup_out",
         "stdout_contains": "Copied: 3, Skipped: 0"},
        {"type": "command", "name": "rerun",
         "command": "python3 backup.py sample_in backup_out",
         "stdout_contains": "Copied: 0, Skipped: 3"},
    ],
}

NUMBER_README = {
    "type": "file", "name": "readme", "path": "README.md",
    "min_bytes": 200,
    "contains": ["python3 backup.py sample_in backup_out",
                 "Copied: 3, Skipped: 0",
                 "Copied: 0, Skipped: 3"]}

STUB_README = ("# Python File Backup Tool\n\nCopies `.txt` "
               "files, writes a JSON manifest with SHA-256 "
               "hashes, skipping unchanged files.\n\n"
               "## Usage\n")
FULL_README = (STUB_README + "\npython3 backup.py sample_in "
               "backup_out\nCopied: 3, Skipped: 0\n"
               "Copied: 0, Skipped: 3\n")


def _loaded(tmp_path, readme_check, readme_text):
    claim = copy.deepcopy(BASE)
    claim["checks"].append(copy.deepcopy(readme_check))
    (tmp_path / "README.md").write_text(
        readme_text, encoding="utf-8")
    claim_path = tmp_path / "claim.json"
    claim_path.write_text(json.dumps(claim), encoding="utf-8")
    return load_claim(str(claim_path))


# --- 1. self-pin: one-line exit in lint next -----------------

class _Claim:
    source_path = "claim.json"
    checks = []


SELF_PIN_WARN = {
    "level": "warn", "check": "git#6",
    "message": "git contains_commit self-pin: git#6 pins "
               "'HEAD', the HEAD/claim commit itself, so "
               "strength caps at 79. To fix, delete the "
               "contains_commit line"}
COVERAGE_WARN = {
    "level": "warn", "check": "claim",
    "message": "deliverable coverage gap: README (weak bound "
               "only) named in task/claim, caps at 79"}


def test_lint_next_self_pin_is_one_line_deletion_first():
    for warnings in ([SELF_PIN_WARN],
                     [COVERAGE_WARN, SELF_PIN_WARN]):
        action = lint_next_action(
            _Claim(), warnings, "claim.json",
            strength={"score": 79})
        assert action.startswith(
            "delete the contains_commit line from the git "
            "check in claim.json now (one line;"), action
        assert "keep branch+clean only" in action
        assert "never replace it with HEAD/branch/current " \
               "sha" in action
        assert "same-repo pin forbidden" in action
        assert "re-run: showproof lint claim.json" in action
    # Beside a coverage gap the pin still goes first; the
    # coverage bound is named second, not chased first.
    action = lint_next_action(
        _Claim(), [COVERAGE_WARN, SELF_PIN_WARN], "claim.json",
        strength={"score": 79})
    assert "then fix the named coverage bound" in action
    assert "do not chase the 79 cap by editing " \
           "needles/README first" in action


def test_self_pin_fix_leads_with_deletion_not_new_pin():
    claim = {"task": "t", "claim": "c", "checks": [
        {"type": "git", "path": ".", "clean": True,
         "branch": "master", "contains_commit": "HEAD"}]}
    gaps = git_self_pin_gap(claim, claim["checks"])
    assert len(gaps) == 1, gaps
    fix = gaps[0]["fix"]
    assert fix.startswith(
        "delete the contains_commit line"), fix
    assert "same-repo" in fix and "forbidden" in fix
    assert "branch+clean only" in fix


def test_lint_text_run1_shape_next_is_deletion(tmp_path):
    # Run-1 shape: HEAD pin + one-number-line README check.
    claim = copy.deepcopy(BASE)
    claim["checks"].append(
        {"type": "file", "name": "readme", "path": "README.md",
         "min_bytes": 100,
         "contains": ["File Backup Tool",
                      "Copied: 3 files, Skipped: 0 files"]})
    claim["checks"].append(
        {"type": "git", "name": "git", "path": ".",
         "clean": True, "branch": "master",
         "contains_commit": "HEAD"})
    (tmp_path / "README.md").write_text(
        "# File Backup Tool\n", encoding="utf-8")
    claim_path = tmp_path / "claim.json"
    claim_path.write_text(json.dumps(claim), encoding="utf-8")
    loaded = load_claim(str(claim_path))
    strength = proof_strength(loaded)
    assert strength["score"] == 79, strength
    text = lint_text(loaded, lint_claim(
        loaded, strength=strength), strength=strength,
        claim_path="claim.json")
    last = text.rstrip().splitlines()[-1]
    assert last.startswith(
        "next: delete the contains_commit line"), last


# --- 2. README without example numbers: gap, not lint 93 -----

def test_readme_on_disk_without_numbers_gaps_despite_needles(
        tmp_path):
    # Run-3 shape: needles carry both number lines, the
    # README file itself has none. Was lint 93.
    claim = _loaded(tmp_path, NUMBER_README, STUB_README)
    gaps = deliverable_coverage_gap(claim, claim.checks)
    assert len(gaps) == 1, gaps
    assert "README" in gaps[0]["deliverable"]
    assert "write the real first-run + re-run " \
           "example-number lines into the README itself" \
           in gaps[0]["fix"], gaps
    assert "do not weaken/delete the needles" in gaps[0]["fix"]
    result = proof_strength(claim)
    assert result["score"] == 79, result
    warnings = [w["message"] for w in lint_claim(claim)
                if w["message"].startswith(
                    "deliverable coverage gap:")]
    assert len(warnings) == 1, warnings
    assert "example numbers" in warnings[0]


def test_generic_needle_floor_escape_still_gaps_on_stub_disk(
        tmp_path):
    # Needle lacks example numbers; min_bytes 500 used to
    # clear coverage even with a numbers-free README on disk.
    generic = {"type": "file", "name": "readme",
               "path": "README.md", "min_bytes": 500,
               "contains": ["File Backup Tool", "Example Run"]}
    claim = _loaded(tmp_path, generic, STUB_README)
    gaps = deliverable_coverage_gap(claim, claim.checks)
    assert len(gaps) == 1, gaps
    assert proof_strength(claim)["score"] == 79


def test_readme_with_example_numbers_on_disk_clears(tmp_path):
    claim = _loaded(tmp_path, NUMBER_README, FULL_README)
    assert deliverable_coverage_gap(claim, claim.checks) == []
    assert proof_strength(claim)["score"] > 79


def test_no_disk_readme_no_new_gap(tmp_path):
    # Claim file explicit but README absent: static rules
    # only (the file check itself FAILs at check time).
    claim = copy.deepcopy(BASE)
    claim["checks"].append(copy.deepcopy(NUMBER_README))
    claim_path = tmp_path / "claim.json"
    claim_path.write_text(json.dumps(claim), encoding="utf-8")
    loaded = load_claim(str(claim_path))
    assert deliverable_coverage_gap(
        loaded, loaded.checks) == []


# --- 3. skill / recipe guidance, byte-neutral ----------------

def _flat(rel):
    with open(os.path.join(ROOT, rel), encoding="utf-8") as fh:
        return re.sub(r"\s+", " ", fh.read())


def test_skill_recipe_final3_byte_neutral():
    core_path = os.path.join(ROOT, "skills/showproof/SKILL.md")
    code_path = os.path.join(
        ROOT, "skills/showproof/recipes/code.md")
    assert os.path.getsize(core_path) == 4639
    assert os.path.getsize(code_path) == 8170
    core = _flat("skills/showproof/SKILL.md")
    code = _flat("skills/showproof/recipes/code.md")
    for text in (code,):
        assert "never `contains_commit` head" in text.lower()
        assert "delete that line" in text or \
            "delete the contains_commit line" in text
        assert "branch+clean only" in text
        assert ".gitignore" in text
        assert "__pycache__/" in text
        assert ".showproof/" in text
        assert "rm -rf" in text
        assert "fresh dest" in text
    # Gitignore before interrogate, not after its FAIL.
    assert "warn-cap" in core
    assert "Before first interrogate, write+commit " \
           "`.gitignore`" in code
    assert "backup_out/" in code
    assert "backup_out*/" in code
    assert "sample_out/" in code
    # Fresh destination in the stateful command itself;
    # re-run is a separate check on the same destination.
    assert "rm -rf backup_out/ && python3 backup.py " \
           "sample_in backup_out" in code
    assert "re-run check separate, same dest" in code
    assert "Never `rm -rf` an input/sample dir" in code
    # The example claim no longer invites copying a pin.
    assert "REPLACE_ME_ANCESTOR_SHA" not in code
