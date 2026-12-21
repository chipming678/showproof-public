"""Round-2 wrong-fix audit of the Dec 16 swarm round 1.

Each round-1 fix gets an honest twin: the legitimate use that
must keep working. Two genuine gaps found and fixed here:

- Bare home descendant in prose ("/home/alice/secret-proj", no
  label) still leaked the project name; round 1 only closed
  labelled assignments and the home root itself.
- sha256 pins of "success\\n"/"done\\n" earned full specificity
  (5.0, same as a specific output) because the trivial-content
  list had the bare words but not their newline spellings,
  while "hello\\n"/"ok\\n" correctly earned nothing.
"""
import hashlib
import os
import subprocess
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import showproof
from showproof.claim import parse_claim
from showproof.report import redact_text
from showproof.strength import command_assessment, proof_strength


# --- fixes from this audit ---

def test_bare_home_descendant_directory_does_not_leak():
    for text in ("at /home/alice/secret-proj end",
                 "at /Users/alice/secret-proj end",
                 "at ~/secret-proj end",
                 "at /root/secret-proj end",
                 r"at C:\Users\alice\secret-proj end"):
        out = redact_text(text)
        assert "secret-proj" not in out, text
        assert "<outside working directory>" in out, text
    # Honest twin: a file under home keeps its bare name.
    assert redact_text("file /home/alice/secret/x.txt end") == \
        "file x.txt end"


def test_trivial_sha_newline_spellings_earn_nothing():
    for word in ("success\n", "done\n", "passed\n", "complete\n",
                 "failed\n"):
        digest = hashlib.sha256(word.encode()).hexdigest()
        result = proof_strength({"task": "t", "checks": [
            {"type": "file", "path": "a.txt", "sha256": digest}]})
        assert result["components"]["specificity"]["points"] == 0, word
    # Honest twin: a specific output pin still earns credit.
    digest = hashlib.sha256(b"order ord_918273 total 42.5\n").hexdigest()
    result = proof_strength({"task": "t", "checks": [
        {"type": "file", "path": "a.txt", "sha256": digest}]})
    assert result["components"]["specificity"]["points"] == 5.0


# --- honest twins for round-1 fixes (verdict: correct) ---

def test_svg_honest_hrefs_unaffected():
    from showproof.checks import _svg_text_active
    for href in ("https://example.com", "mailto:a@b.c", "tel:+123",
                 "#fragment", "data:image/png;base64,iVBORw0KGgo=",
                 "data:image/svg+xml,%3Csvg%3E%3Crect/%3E%3C/svg%3E"):
        svg = f'<svg><a href="{href}"><rect/></a></svg>'
        assert not _svg_text_active(svg), href


def test_masked_scoring_honest_twins():
    base = {"type": "command", "min_tests_passed": 10,
            "stdout_contains": "42 passed specific"}
    for cmd in ("pytest -q", "(cd sub && pytest -q)",
                "cd sub\npytest -q", "make test && echo done",
                "set -o pipefail; pytest -q | grep -v FAIL",
                "trap 'rm -rf tmp' EXIT; pytest -q"):
        a = command_assessment({**base, "command": cmd})
        assert a["masked"] is False and a["points"] == 20, cmd
    # Pipe to a pass-through tail really does mask the exit
    # code in shell; capped, with needle credit kept (6 not 4).
    a = command_assessment({**base, "command": "pytest -q | tee log"})
    assert a["masked"] is True and a["points"] == 6


def test_strength_ordering_honest_beats_weak_and_masked():
    strong = proof_strength({"task": "fix checkout",
                             "max_age_seconds": 3600, "checks": [
        {"type": "command", "command": "pytest -q tests/test_checkout.py",
         "min_tests_passed": 42, "stdout_contains": "42 passed"},
        {"type": "file", "path": "src/checkout.py",
         "contains": "def apply_discount(order_id, coupon_code):"},
        {"type": "json", "path": "out.json",
         "equals": {"order_id": "ord_918273", "total": 42.5}}]})
    weak = proof_strength({"task": "done", "checks": [
        {"type": "file", "path": f"f{i}.txt"} for i in range(10)]})
    masked = proof_strength({"task": "fix", "checks": [
        {"type": "command", "command": "pytest -q || true",
         "min_tests_passed": 42, "stdout_contains": "42 passed"}]})
    assert strong["score"] > masked["score"] > weak["score"]
    # json equals boilerplate earns less than a specific pin.
    generic = proof_strength({"task": "t", "checks": [
        {"type": "json", "path": "o.json",
         "equals": {"status": "success"}}]})
    specific = proof_strength({"task": "t", "checks": [
        {"type": "json", "path": "o.json",
         "equals": {"status": "success", "order_id": "ord_918273"}}]})
    assert generic["score"] < specific["score"]


def test_git_reverify_ignored_artifact_still_passes(tmp_path):
    subprocess.run(["git", "init", "-q", "-b", "main", str(tmp_path)],
                   check=True)
    subprocess.run(["git", "-C", str(tmp_path), "config",
                    "user.email", "a@b.c"])
    subprocess.run(["git", "-C", str(tmp_path), "config",
                    "user.name", "A"])
    (tmp_path / "f.txt").write_text("hi\n")
    (tmp_path / ".gitignore").write_text("build/\n")
    subprocess.run(["git", "-C", str(tmp_path), "add", "."])
    subprocess.run(["git", "-C", str(tmp_path), "commit", "-qm", "init"])
    claim = parse_claim({"task": "t", "checks": [
        {"type": "git", "path": ".", "clean": True},
        {"type": "command",
         "command": "mkdir -p build && echo x > build/out.txt"}]})
    claim.base_dir = str(tmp_path)
    results = showproof.run_checks(claim)
    assert all(r.passed for r in results)
