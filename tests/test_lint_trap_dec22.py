"""Lint-warning trap (Dec 22 R2 quality gate, master a2f7883).

Post-merge gate: 0/3 receipts, all runs hit max turns looping in
lint. Run 1: template-route warning demanded
command:min_tests_passed + command:stdout_contains although both
fields were already present, split across the test and entry
command checks. Run 3: min_tests_passed=1 warning on a genuinely
1-test suite, re-set repeatedly. Both: `next: ... then
interrogate when clean` read as a hard gate, so interrogate
never ran at strength 85-93.

Fixes pinned here: route fields present on any same-type check
are not missing; the 1-test warning offers the honest exit;
lint next is interrogate even with warnings at strength >=80
(errors / strength <80, cap included, still fix first); skill
says the same compactly.
"""
import os
import re
import sys

ROOT = os.path.join(os.path.dirname(__file__), "..")
sys.path.insert(0, os.path.join(ROOT, "src"))

from showproof.claim import parse_claim  # noqa: E402
from showproof.explain import (lint_claim, lint_next_action,  # noqa: E402
                               lint_text)
from showproof.templates import template_route_gap  # noqa: E402


def _split_fields_claim():
    # R2 run 1 shape: min_tests_passed on the test command,
    # stdout_contains on the entry command, neither on both.
    return parse_claim({
        "task": "backup tool copies txt, manifest, skips unchanged",
        "claim": "backup tool built and tested",
        "max_age_seconds": 3600,
        "checks": [
            {"type": "file", "path": "backup.py", "min_bytes": 100,
             "contains": ["def backup_files", "sha256"]},
            {"type": "file", "path": "tests/test_backup.py",
             "min_bytes": 100, "contains": "test_backup"},
            {"type": "command",
             "command": "python3 -m unittest discover -s tests",
             "expect_exit": 0, "min_tests_passed": 2,
             "max_tests_skipped": 0},
            {"type": "command",
             "command": "python3 backup.py sample_in backup_out",
             "expect_exit": 0, "stdout_contains": "Copied: 3"},
        ],
    })


def test_route_fields_split_across_checks_not_missing():
    gap = template_route_gap(_split_fields_claim().checks)
    assert gap is None or not any(
        "min_tests_passed" in m or "stdout_contains" in m
        for m in gap["missing"]), gap
    messages = [w["message"]
                for w in lint_claim(_split_fields_claim())]
    assert not any(m.startswith("template route:")
                   and "min_tests_passed" in m for m in messages)


def test_route_genuinely_absent_fields_still_named_once():
    claim = parse_claim({
        "task": "word counter tool",
        "claim": "counts words, tests pass",
        "max_age_seconds": 3600,
        "checks": [
            {"type": "file", "path": "wordcount.py",
             "contains": "def main"},
            {"type": "file", "path": "README.md",
             "contains": "7 total words"},
            {"type": "command",
             "command": "python3 -m unittest discover -s tests",
             "stdout_contains": "Ran 3 tests"},
            {"type": "command",
             "command": "python3 wordcount.py sample.txt",
             "stdout_contains": "apple: 3"},
        ],
    })
    gap = template_route_gap(claim.checks)
    assert gap["template"] == "code"
    # Absent from every command check: still demanded, once.
    assert gap["missing"].count("command:min_tests_passed") == 1
    assert len(gap["missing"]) == len(set(gap["missing"]))
    route = [w["message"] for w in lint_claim(claim)
             if w["message"].startswith("template route:")]
    assert len(route) == 1
    assert "absent from every check of that type" in route[0]
    assert "add those in place" in route[0]


def test_min_tests_passed_one_offers_honest_exit():
    claim = parse_claim({
        "task": "backup tool", "claim": "tests pass",
        "max_age_seconds": 3600,
        "checks": [
            {"type": "command",
             "command": "python3 -m unittest discover -s tests",
             "expect_exit": 0, "min_tests_passed": 1,
             "max_tests_skipped": 0,
             "stdout_contains": "Ran 1 test"},
        ],
    })
    msgs = [w["message"] for w in lint_claim(claim)
            if "min_tests_passed is 1" in w["message"]]
    assert len(msgs) == 1
    assert "really has 1 test, keep 1" in msgs[0]
    assert "never raise it to silence lint" in msgs[0]
    assert "add tests" in msgs[0]


class _Claim:
    source_path = "claim.json"
    checks = []


WARN = [{"level": "warn", "check": "claim", "message": "w"}]
ERR = [{"level": "error", "check": "claim", "message": "e"}]


def test_lint_next_interrogate_even_with_warnings_at_80_plus():
    for score in (80, 85, 93):
        action = lint_next_action(
            _Claim(), WARN, "claim.json",
            strength={"score": score, "cap": None})
        assert action.startswith(
            "showproof interrogate claim.json next"), action
        assert "warnings are not a hard gate" in action
        assert "keep honest/intended" in action
        assert "do not loop re-linting" in action


def test_lint_next_fix_first_on_errors_or_under_80():
    # Cap below 80 (score capped at 79) blocks, like any <80.
    for strength in ({"score": 79,
                      "cap": {"points": 79, "reason": "x"}},
                     {"score": 49, "cap": None}):
        action = lint_next_action(_Claim(), WARN, "claim.json",
                                  strength=strength)
        assert action.startswith("fix strength-blocking warning in place")
        assert "<80 blocks; then interrogate" \
            in action
    action = lint_next_action(_Claim(), ERR, "claim.json",
                              strength={"score": 93})
    assert action.startswith("fix [error]s first")


def test_lint_next_clean_and_unknown_strength():
    assert lint_next_action(_Claim(), [], "claim.json") == \
        "showproof interrogate claim.json; check only if clean"
    # No strength known (library caller): warnings still do not
    # hard-gate interrogate.
    action = lint_next_action(_Claim(), WARN, "claim.json")
    assert "interrogate claim.json next" in action


def test_lint_text_next_uses_strength():
    claim = _split_fields_claim()
    warnings = [{"level": "warn", "check": "claim",
                 "message": "min_tests_passed is 1: honest"}]
    strong = {"score": 93, "grade": "strong", "weak": False,
              "suggestions": [], "cap": None}
    text = lint_text(claim, warnings, strength=strong,
                     claim_path="claim.json")
    assert text.rstrip().splitlines()[-1].startswith(
        "next: showproof interrogate claim.json next")
    capped = dict(strong, score=79,
                  cap={"points": 79, "reason": "deliverable"})
    text = lint_text(claim, warnings, strength=capped,
                     claim_path="claim.json")
    assert "next: fix strength-blocking warning in place" in text


def test_mcp_lint_carries_next_action():
    from showproof import mcp
    payload = mcp._call("showproof_lint", {"claim": {
        "task": "x", "claim": "y",
        "checks": [{"type": "file", "path": "a.txt"}]}})
    assert payload["next_action"].startswith(
        "fix strength-blocking warning in place")


def test_skill_says_warnings_not_a_gate_compactly():
    def flat(rel):
        with open(os.path.join(ROOT, rel), encoding="utf-8") as fh:
            return re.sub(r"\s+", " ", fh.read())
    core = flat("skills/showproof/SKILL.md")
    assert "Warnings not a gate: fix satisfiable, keep honest, " \
           "interrogate next (errors/<80 block)" in core
    workflow = flat("skills/showproof/recipes/workflow.md")
    assert "advice, not a gate" in workflow
    assert "interrogate next anyway unless errors/strength<80" \
        in workflow
