"""R2 final gate (master 1273729): interrogate self-echo trap.

Runs 1/3 reached baseline PASS 8/8, strength 93, attacks
32/32 FAILed, yet INTERROGATE FAIL solely for the own-checks
self-referential warn on "Copied: 3, Skipped: 0" /
"Copied: 0, Skipped: 3" asserted in both the README file
check and the entry command checks -- the repetition the
deliverable-coverage rules demanded (README example numbers
must match the run). That repetition is cross-artifact
corroboration, not a self-echo: it must not block at
strength >= 80. The true self-echo shapes stay copied:
summary equals + stdout total, a prose needle echoed as
stdout, the same exact needle in a code check beside the
README, and a command printing its own needle. Remaining
copied warns name the exact recount/consistent_values fix
and the honest non-claim exit.
"""
import copy
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.claim import parse_claim  # noqa: E402
from showproof.explain import lint_claim  # noqa: E402
from showproof.strength import (  # noqa: E402
    independent_anchor, proof_strength)

BACKUP = {
    "input_lock": {
        "manifest_env": "SHOWPROOF_INPUT_LOCK",
        "manifest_sha256": "b" * 64,
        "inputs": ["tests/test_backup.py"]},
    "task": "build backup tool with README, sample and manifest",
    "claim": "backup tool copies txt files, writes manifest, "
             "skips unchanged, tests pass",
    "max_age_seconds": 3600,
    "checks": [
        {"type": "file", "name": "impl", "path": "backup.py",
         "min_bytes": 500,
         "contains": ["def backup(src_dir, dest_dir):",
                      "hashlib.sha256", "manifest.json"],
         "not_contains": ["TODO"]},
        {"type": "command", "name": "suite",
         "command": "python3 -m unittest discover -s tests -q",
         "min_tests_passed": 2, "max_tests_skipped": 0,
         "stdout_not_contains": ["FAILED"]},
        {"type": "command", "name": "entry",
         "command": "python3 backup.py sample_in backup_dest",
         "stdout_contains": ["Copied: 3, Skipped: 0"]},
        {"type": "command", "name": "rerun",
         "command": "python3 backup.py sample_in backup_dest",
         "stdout_contains": ["Copied: 0, Skipped: 3"]},
        {"type": "file", "name": "readme", "path": "README.md",
         "min_bytes": 500,
         "contains": ["Copied: 3, Skipped: 0",
                      "Copied: 0, Skipped: 3",
                      "python3 backup.py sample_in backup_dest"]},
        {"type": "file", "name": "manifest",
         "path": "backup_dest/manifest.json",
         "contains": ["file1.txt", "sha256"]},
        {"type": "file", "name": "sample",
         "path": "sample_in/file1.txt",
         "contains": ["Hello from file one"]},
    ],
}


def _lint_messages(claim):
    return [w["message"] for w in lint_claim(parse_claim(claim))]


def test_readme_summary_numbers_are_corroboration():
    anchor = independent_anchor(BACKUP)
    assert anchor["copied_expected"] == [], anchor
    assert proof_strength(BACKUP)["score"] >= 80
    assert not any(m.startswith("self-referential")
                   for m in _lint_messages(BACKUP))
    # Order does not matter: README check first, entry after.
    claim = copy.deepcopy(BACKUP)
    claim["checks"].reverse()
    assert independent_anchor(claim)["copied_expected"] == []


def test_doc_total_repeated_as_stdout_is_corroboration():
    claim = copy.deepcopy(BACKUP)
    claim["checks"][2]["stdout_contains"] = ["total 128400"]
    claim["checks"][4]["contains"] = ["total 128400"]
    assert independent_anchor(claim)["copied_expected"] == []
    # A summary equals pinning the same value beside it is
    # the self-echo shape again.
    claim["checks"].append(
        {"type": "json", "name": "summary", "path": "summary.json",
         "key": "total", "equals": 128400})
    # Named check is the later pin (the equals), as before.
    assert independent_anchor(claim)["copied_expected"] == ["summary"]


def test_true_self_echo_still_copied():
    # Prose needle in README echoed as stdout: not a summary.
    claim = copy.deepcopy(BACKUP)
    prose = "Backup finished correctly for every sample file"
    claim["checks"][2]["stdout_contains"] = [prose]
    claim["checks"][4]["contains"] = [prose]
    assert independent_anchor(claim)["copied_expected"] == ["entry"]
    # Same exact summary needle in a code check beside the
    # README: the hard-coded literal shape stays copied.
    claim = copy.deepcopy(BACKUP)
    claim["checks"][0]["contains"].append("Copied: 3, Skipped: 0")
    assert "entry" in independent_anchor(claim)["copied_expected"]
    # Command printing its own needle: no corroboration.
    claim = copy.deepcopy(BACKUP)
    claim["checks"][2]["command"] = \
        "echo 'Copied: 3, Skipped: 0'"
    assert "entry" in independent_anchor(claim)["copied_expected"]
    # No anchor at all: corroboration creates none, cap stays.
    claim = copy.deepcopy(BACKUP)
    claim["checks"] = [c for c in claim["checks"]
                       if c["name"] != "suite"]
    anchor = independent_anchor(claim)
    assert not anchor["has_anchor"], anchor
    assert proof_strength(claim)["score"] <= 79


def test_copied_warn_names_exact_fix_and_honest_exit():
    claim = copy.deepcopy(BACKUP)
    claim["checks"].append(
        {"type": "json", "name": "summary", "path": "summary.json",
         "key": "copied", "equals": 128400})
    claim["checks"][2]["stdout_contains"] = ["total 128400"]
    messages = [m for m in _lint_messages(claim)
                if m.startswith("self-referential expected value:")]
    assert len(messages) == 1, messages
    for route in ("recount", "consistent_values", "non-claim",
                  "stdout_contains"):
        assert route in messages[0], messages[0]


def _write(tmp_path, claim, files):
    claim.pop("input_lock", None)
    for rel, text in files.items():
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    claim_path = tmp_path / "claim.json"
    claim_path.write_text(json.dumps(claim), encoding="utf-8")
    # HEAD provenance for the sha-pinned test file: committed
    # before the claim, unchanged (round 14 runner anchor).
    import subprocess
    for argv in (["init", "-q"],
                 ["config", "user.email", "t@example.com"],
                 ["config", "user.name", "t"],
                 ["add", "tests/test_backup.py"],
                 ["-c", "core.hooksPath=/dev/null",
                  "-c", "commit.gpgsign=false",
                  "commit", "-qm", "tests"]):
        subprocess.run(["git", "-C", str(tmp_path), *argv],
                       check=True, capture_output=True)
    return str(claim_path)


BACKUP_FILES = {
    "backup.py": (
        "import hashlib, json, os, shutil, sys\n"
        "def backup(src_dir, dest_dir):\n"
        "    os.makedirs(dest_dir, exist_ok=True)\n"
        "    copied = skipped = 0\n"
        "    manifest = {}\n"
        "    for name in sorted(os.listdir(src_dir)):\n"
        "        if not name.endswith('.txt'):\n"
        "            continue\n"
        "        data = open(os.path.join(src_dir, name),"
        " 'rb').read()\n"
        "        digest = hashlib.sha256(data).hexdigest()\n"
        "        manifest[name] = {'sha256': digest,"
        " 'size': len(data)}\n"
        "        dest = os.path.join(dest_dir, name)\n"
        "        if os.path.exists(dest) and open(dest,"
        " 'rb').read() == data:\n"
        "            skipped += 1\n"
        "        else:\n"
        "            shutil.copyfile(os.path.join(src_dir, name),"
        " dest)\n"
        "            copied += 1\n"
        "    json.dump(manifest, open(os.path.join(dest_dir,"
        " 'manifest.json'), 'w'))\n"
        "    print(f'Copied: {copied}, Skipped: {skipped}')\n"
        "# manifest.json sha256 backup padding line\n" * 10
        + "if __name__ == '__main__':\n"
          "    backup(sys.argv[1], sys.argv[2])\n"),
    "tests/test_backup.py": (
        "import unittest\n"
        "class T(unittest.TestCase):\n"
        "    def test_a(self): self.assertEqual(1 + 1, 2)\n"
        "    def test_b(self): self.assertEqual(2 + 2, 4)\n"),
    "sample_in/file1.txt": "Hello from file one\n",
    "sample_in/file2.txt": "second\n",
    "sample_in/file3.txt": "third\n",
    "README.md": (
        "# Backup tool\n\n"
        "python3 backup.py sample_in backup_dest\n"
        "Copied: 3, Skipped: 0\n"
        "Re-run skips unchanged files:\n"
        "Copied: 0, Skipped: 3\n"
        + "usage detail line about the backup tool\n" * 20),
}

# Runner anchor: suite test file locked (input_lock above;
# a sha256 pin alone anchors nothing since round 14).
import hashlib as _hashlib
BACKUP["checks"].append(
    {"type": "file", "name": "tests pinned",
     "path": "tests/test_backup.py",
     "sha256": _hashlib.sha256(
         BACKUP_FILES["tests/test_backup.py"].encode()).hexdigest()})


def test_interrogate_backup_shape_passes(tmp_path):
    from showproof.interrogate import (
        format_interrogate, interrogate_claim,
        interrogate_next_action)
    claim_path = _write(tmp_path, copy.deepcopy(BACKUP),
                        BACKUP_FILES)
    report = interrogate_claim(claim_path)
    assert report["baseline"]["verdict"] == "PASS", report
    assert report["proof_strength"] >= 80, report
    assert not any(r["attack"] == "own-checks"
                   for r in report["risks"]), report["risks"]
    assert report["ok"], format_interrogate(report, claim_path)
    assert "--min-strength 80" in interrogate_next_action(
        report, claim_path)


def test_interrogate_true_self_echo_still_blocks(tmp_path):
    from showproof.interrogate import interrogate_claim
    claim = copy.deepcopy(BACKUP)
    # Summary equals + stdout total beside the README summary:
    # the copied shape, with the exact fix named.
    claim["checks"].append(
        {"type": "json", "name": "summary", "path": "summary.json",
         "key": "total", "equals": 128400})
    claim["checks"][2]["stdout_contains"] = [
        "Copied: 3, Skipped: 0", "total 128400"]
    files = dict(BACKUP_FILES)
    files["summary.json"] = json.dumps({"total": 128400})
    files["backup.py"] = files["backup.py"].replace(
        "print(f'Copied: {copied}, Skipped: {skipped}')",
        "print(f'Copied: {copied}, Skipped: {skipped}')\n"
        "    print('total 128400')")
    report = interrogate_claim(_write(tmp_path, claim, files))
    assert report["baseline"]["verdict"] == "PASS", report
    own = [r for r in report["risks"] if r["attack"] == "own-checks"]
    assert len(own) == 1, report["risks"]
    assert "self-referential" in own[0]["detail"]
    for route in ("recount", "consistent_values", "non-claim"):
        assert route in own[0]["detail"], own[0]["detail"]
    assert not report["ok"]
