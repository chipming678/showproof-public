"""R2 Dec 22 quality-gate post-merge defects.

1. Git contains_commit self-pin loop: pinning HEAD (symbolic, or
   the current HEAD SHA while clean:true forces committing
   claim.json, which changes HEAD) sent a weak model into an
   amend loop chasing a pin that moves every time it is updated.
   Lint/interrogate warn, strength caps at 79, fix is pin the
   parent/pre-claim commit or branch+clean only. A parent/
   ancestor pin, a HEAD pin with the claim outside the repo, and
   a gitignored claim are not self-pins.
2. README/sample coverage: the backup-task runs checked the
   manifest but no README or sample content, at strength 93,
   because the agent paraphrased README/sample_in out of its
   task/claim text. Named README/sample_in (full task text) and
   the structural bundle shape (sample_in command arg + checked
   manifest + README on disk, unchecked) both cap at 79 even
   when the manifest is checked. Prose sample/example and a
   checked README/sample clear it.
"""
import copy
import json
import os
import subprocess
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.claim import load_claim, parse_claim  # noqa: E402
from showproof.explain import lint_claim  # noqa: E402
from showproof.strength import (  # noqa: E402
    deliverable_coverage_gap, git_self_pin_gap, proof_strength)

BACKUP_TASK = (
    "Build a small Python file-backup tool in the current folder: "
    "backup.py takes a source folder and a destination folder, "
    "copies every .txt file from source to destination, writes "
    "manifest.json in the destination listing each copied file "
    "with its sha256 and size in bytes, and on a re-run skips "
    "files whose content is unchanged, printing how many files "
    "were copied and how many were skipped. Include a sample_in "
    "folder with at least three .txt files and one non-.txt "
    "file, a README.md with a real example run (first run and "
    "re-run) whose numbers match the sample, and tests.")

# Run-2 shape: manifest checked, README/sample unchecked, task
# paraphrased so README/sample are never named in task/claim.
BACKUP_CLAIM = {
    "input_lock": {
        "manifest_env": "SHOWPROOF_INPUT_LOCK",
        "manifest_sha256": "b" * 64,
        "inputs": ["tests/test_backup.py"]},
    "task": "Build a small Python file-backup tool that copies "
            ".txt files and writes manifest.json",
    "claim": "backup.py copies .txt files, writes manifest.json "
             "with shas and sizes, skips unchanged files on "
             "re-run, and tests pass",
    "max_age_seconds": 86400,
    "checks": [
        {"type": "file", "name": "impl", "path": "src/backup.py",
         "min_bytes": 500,
         "contains": ["def backup_files(src_dir, dest_dir):",
                      "sha256", "manifest.json"],
         "not_contains": ["TODO", "NotImplementedError"]},
        {"type": "file", "name": "tests",
         "path": "tests/test_backup.py", "min_bytes": 300,
         # locked above: runner anchors (sha pin alone does not)
         "contains": ["TestBackupTool", "test_initial_backup",
                      "test_rerun_skipped"]},
        {"type": "file", "name": "manifest",
         "path": "backup_out/manifest.json", "min_bytes": 100,
         "contains": ["file1.txt", "file2.txt", "file3.txt",
                      "sha256"]},
        {"type": "command", "name": "suite",
         "command": "python3 -m unittest tests/test_backup.py",
         "min_tests_passed": 2, "max_tests_skipped": 0,
         "stderr_contains": "Ran 2 tests"},
        {"type": "command", "name": "entry",
         "command": "python3 src/backup.py sample_in backup_out",
         "stdout_contains": "Copied: 0, Skipped: 3"},
    ],
}


def _lint_messages(claim):
    return [w["message"] for w in lint_claim(parse_claim(claim))]


def _write(tmp_path, claim, files=None):
    for rel, text in (files or {}).items():
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    claim_path = tmp_path / "claim.json"
    claim_path.write_text(json.dumps(claim), encoding="utf-8")
    return claim_path


# --- README/sample coverage ------------------------------------

def test_full_task_readme_sample_gap_despite_manifest_check():
    claim = copy.deepcopy(BACKUP_CLAIM)
    claim["task"] = BACKUP_TASK
    gaps = deliverable_coverage_gap(claim)
    labels = {g["deliverable"].lower() for g in gaps}
    # README (once, not README + README.md) and sample_in; the
    # checked manifest is not a gap and "non-.txt" is prose.
    assert labels == {"readme.md", "sample_in"}, gaps
    result = proof_strength(claim)
    assert result["score"] == 79, result
    assert "deliverable" in result["cap"]["reason"]


def test_structural_bundle_readme_sample_gap(tmp_path):
    # Task paraphrased (README/sample unnamed): sample_in arg +
    # checked manifest + README.md on disk unchecked still caps.
    claim_path = _write(tmp_path, copy.deepcopy(BACKUP_CLAIM), {
        "README.md": "# backup\nCopied: 3, Skipped: 0\n",
        "sample_in/file1.txt": "one\n"})
    claim = load_claim(str(claim_path))
    gaps = deliverable_coverage_gap(claim, claim.checks)
    labels = {g["deliverable"].lower() for g in gaps}
    assert labels == {"readme", "sample_in"}, gaps
    result = proof_strength(claim)
    assert result["score"] == 79, result
    messages = [w["message"] for w in lint_claim(claim)]
    gap = [m for m in messages
           if m.startswith("deliverable coverage gap:")]
    assert len(gap) == 1 and "README" in gap[0], messages


def test_checked_readme_and_sample_clear_gap(tmp_path):
    claim = copy.deepcopy(BACKUP_CLAIM)
    claim["task"] = BACKUP_TASK
    claim["checks"] += [
        {"type": "file", "name": "readme", "path": "README.md",
         "min_bytes": 2000,
         "contains": ["Copied: 3, Skipped: 0",
                      "Copied: 0, Skipped: 3"]},
        {"type": "file", "name": "sample",
         "path": "sample_in/file1.txt", "min_bytes": 10,
         "contains": ["hello sample one"]},
    ]
    assert deliverable_coverage_gap(claim) == []
    assert proof_strength(claim)["score"] > 79


def test_sample_out_manifest_does_not_clear_sample():
    # Run-3 shape: manifest checked under sample_out/ is the
    # tool's output, not a check of the sample_in contents.
    claim = copy.deepcopy(BACKUP_CLAIM)
    claim["checks"][2]["path"] = "sample_out/manifest.json"
    claim["checks"][4]["command"] = \
        "python3 backup.py sample_in sample_out"
    gaps = deliverable_coverage_gap(claim)
    assert {g["deliverable"].lower() for g in gaps} == \
        {"sample_in"}, gaps


def test_no_bundle_no_readme_gap(tmp_path):
    # A README on disk alone is not a deliverable gap: no sample
    # arg, no manifest check, nothing named. Existing-repo work
    # must not cap for an unrelated README.
    claim = copy.deepcopy(BACKUP_CLAIM)
    claim["task"] = "fix backup copy bug"
    claim["claim"] = "backup copies .txt files, tests pass"
    claim["checks"] = [c for c in claim["checks"]
                       if c.get("name") not in ("manifest",
                                                "entry")]
    claim_path = _write(tmp_path, claim, {"README.md": "# x\n"})
    loaded = load_claim(str(claim_path))
    assert deliverable_coverage_gap(loaded, loaded.checks) == []
    # Sample prose / fixture sample input is not a bundle.
    claim = {"task": "checkout calculator with sample basket",
             "claim": "total computed",
             "checks": [{"type": "command",
                         "command": "python3 tool.py "
                                    "tests/fixtures/sample_in out",
                         "stdout_contains": "done"},
                        {"type": "file", "path": "out/manifest.json",
                         "contains": ["sha256"]}]}
    assert deliverable_coverage_gap(claim) == []


# --- git self-pin ----------------------------------------------

def _git_claim(pin, **git_extra):
    git = {"type": "git", "name": "repo", "path": ".",
           "clean": True, "branch": "main",
           "contains_commit": pin}
    git.update(git_extra)
    claim = copy.deepcopy(BACKUP_CLAIM)
    claim["checks"].append(git)
    return claim


def test_symbolic_head_pin_caps_and_warns():
    for pin in ("HEAD", "@", "HEAD~0", "HEAD^{commit}",
                "refs/heads/main", "main"):
        claim = _git_claim(pin)
        gaps = git_self_pin_gap(claim)
        assert len(gaps) == 1, (pin, gaps)
        result = proof_strength(claim)
        assert result["score"] == 79, (pin, result)
        assert "self-pin" in result["cap"]["reason"], result
        messages = _lint_messages(claim)
        warn = [m for m in messages if "self-pin" in m]
        assert len(warn) == 1, (pin, messages)
        assert "parent" in warn[0] and "branch" in warn[0], warn
        assert "ancestry" in warn[0], warn


def _repo(tmp_path, claim, gitignore=None):
    subprocess.run(["git", "init", "-q", "-b", "main"],
                   cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.email", "t@t"],
                   cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.name", "t"],
                   cwd=tmp_path, check=True)
    (tmp_path / "backup.py").write_text("x = 1\n")
    if gitignore:
        (tmp_path / ".gitignore").write_text(gitignore)
    subprocess.run(["git", "add", "."], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-qm", "work"],
                   cwd=tmp_path, check=True)
    head = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=tmp_path, check=True,
        capture_output=True, text=True).stdout.strip()
    return head


def test_head_sha_pin_with_clean_claim_in_repo_caps(tmp_path):
    head = _repo(tmp_path, None)
    claim_path = _write(tmp_path, _git_claim(head))
    claim = load_claim(str(claim_path))
    gaps = git_self_pin_gap(claim, claim.checks)
    assert len(gaps) == 1 and gaps[0]["kind"] == "head-sha", gaps
    assert proof_strength(claim)["score"] == 79
    messages = [w["message"] for w in lint_claim(claim)]
    assert any("self-pin" in m and "parent" in m
               for m in messages), messages


def test_parent_pin_and_gitignored_claim_do_not_cap(tmp_path):
    head = _repo(tmp_path, None)
    # Pin an ancestor (here: a non-HEAD sha shape) -- no gap.
    claim_path = _write(tmp_path, _git_claim("a" * 40))
    claim = load_claim(str(claim_path))
    assert git_self_pin_gap(claim, claim.checks) == []
    # HEAD pin but no clean requirement: committing the claim
    # only makes the pin an ancestor; no loop is forced.
    claim_path = _write(tmp_path, _git_claim(head, clean=False))
    claim = load_claim(str(claim_path))
    assert git_self_pin_gap(claim, claim.checks) == []


def test_head_sha_pin_gitignored_claim_no_gap(tmp_path):
    head = _repo(tmp_path, None, gitignore="claim.json\n")
    claim_path = _write(tmp_path, _git_claim(head))
    claim = load_claim(str(claim_path))
    assert git_self_pin_gap(claim, claim.checks) == []


def test_interrogate_reports_self_pin_and_deliverable_gap(tmp_path):
    from showproof.interrogate import interrogate_claim
    files = {
        "src/backup.py": (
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
        "README.md": "# backup\nCopied: 3, Skipped: 0\n",
        "sample_in/file1.txt": "one\n",
    }
    claim = copy.deepcopy(BACKUP_CLAIM)
    claim["checks"][4] = {
        "type": "command", "name": "entry",
        "command": "python3 -c \"import sys; "
                   "print('Copied: 0, Skipped: 3')\" "
                   "sample_in backup_out",
        "stdout_contains": "Copied: 0, Skipped: 3"}
    claim["checks"].append(
        {"type": "git", "name": "repo", "path": ".",
         "clean": True, "contains_commit": "HEAD"})
    report = interrogate_claim(
        _write(tmp_path, claim, files).as_posix())
    attacks = {r["attack"] for r in report["risks"]}
    assert "git-self-pin" in attacks, report["risks"]
    assert "deliverable-gap" in attacks, report["risks"]
    assert not report["ok"]
