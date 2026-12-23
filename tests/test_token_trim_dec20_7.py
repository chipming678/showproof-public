"""Claim/receipt token trim (dec20-7): repetition only.

Templates got shorter names/claims with every check field,
placeholder, and guidance keyword intact (strength and lint
messages unchanged); identical compact-JSON failure rows and
identical terminal lines collapse with their count kept; a lint
group naming every check renders as ``all N checks`` while a
subset still lists names. Adversarial: trimmed PASS/FAIL
renderings still carry verdict, counts, strength, evidence,
non-claims, and the next step.
"""
import copy
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.claim import Claim
from showproof.explain import lint_claim, lint_lines, lint_text
from showproof.report import (compact_summary, compact_verdict,
                              terminal_verdict)
from showproof.strength import proof_strength
from showproof.templates import TEMPLATE_NAMES, get_template

# Pre-trim sizes at e1640c1 (init-written JSON, indent=2).
TEMPLATE_BYTES_BEFORE = {
    "code": 1651, "video": 2469, "web": 2740,
    "api": 2752, "document": 1310, "data": 1677,
}


def _claim_of(template):
    return Claim(task=template["task"], claim=template["claim"],
                 checks=template["checks"],
                 max_age_seconds=template.get("max_age_seconds"))


def test_templates_shrank_strength_and_lint_unchanged():
    total = 0
    for name in TEMPLATE_NAMES:
        template = get_template(name)
        size = len((json.dumps(template, indent=2) + "\n").encode())
        if name in ("code", "document", "data", "api"):
            # Dec 22 r3-12: sequence slots (input_lock +
            # requirements 1:1 + consistent_values) deliberately
            # grow these past the pre-trim size; Dec 23 api
            # grows for its pinned test-file check.
            assert size > TEMPLATE_BYTES_BEFORE[name], name
        else:
            assert size < TEMPLATE_BYTES_BEFORE[name], name
        total += size
        claim = _claim_of(template)
        # Same capped-weak strength and same lint verdicts as
        # pre-trim: shorter names must not weaken the proof.
        assert proof_strength(claim)["score"] == 49, name
        warnings = lint_claim(claim)
        assert warnings[-1]["level"] == "warn", name
        assert all(w["level"] == "error" for w in warnings[:-1]), name
        # Placeholders and opt-in guidance survive the trim.
        blob = json.dumps(template)
        assert "REPLACE_ME" in blob, name
        for check in template["checks"]:
            if "OPT-IN" in check["name"]:
                assert "DELETE" in check["name"], (name, check)
    assert total == 17319  # sequence slots + pinned-test name, measured


def test_templates_keep_distinctive_needle_guidance():
    for name in ("code", "api"):
        names = " ".join(c["name"]
                         for c in get_template(name)["checks"])
        assert "distinctive" in names, name
        assert "min_tests_passed" in names, name


STRONG = {
    "task": "log tool", "claim": "c", "max_age_seconds": 3600,
    "checks": [
        {"type": "file", "name": "tool", "path": "tool.py",
         "min_bytes": 2000, "contains": "def summarize_log(path):",
         "sha256": "a" * 64},
        {"type": "command", "name": "tests",
         "command": "python3 -m unittest discover -s tests -v",
         "stdout_contains": "Ran 12 tests", "min_tests_passed": 12},
    ],
}
PASS_RESULTS = [
    {"type": "file", "name": "tool", "status": "pass",
     "detail": "evidence verified", "duration_seconds": 0.001,
     "evidence": {}},
    {"type": "command", "name": "tests", "status": "pass",
     "detail": "evidence verified", "duration_seconds": 0.001,
     "evidence": {}},
]
FAIL_RESULTS = copy.deepcopy(PASS_RESULTS)
FAIL_RESULTS[1].update(
    status="fail", detail="command exited 1; missing 'Ran 12 tests'",
    evidence={"path": "tests/test_tool.py", "sha256": "b" * 64})


def test_trimmed_pass_and_fail_carry_everything():
    compact = compact_verdict(STRONG, PASS_RESULTS,
                              min_strength=70)
    assert compact.startswith("PASS 2/2 strength ")
    assert "/100" in compact and "does not prove:" in compact
    saver = compact_verdict(STRONG, PASS_RESULTS,
                            min_strength=70, saver=True)
    assert saver.startswith("PASS 2/2 strength ")

    compact = compact_verdict(STRONG, FAIL_RESULTS,
                              min_strength=70)
    for part in ("FAIL 1/2", "strength ", "does not prove:",
                 "[FAIL] tests:", "missing 'Ran 12 tests'",
                 "[tests/test_tool.py]"):
        assert part in compact, part
    saver = compact_verdict(STRONG, FAIL_RESULTS,
                            min_strength=70, saver=True)
    for part in ("FAIL 1/2", "[FAIL] tests:",
                 "[tests/test_tool.py]"):
        assert part in saver, part
    payload = compact_summary(STRONG, FAIL_RESULTS,
                              min_strength=70)
    assert payload["verdict"] == "FAIL"
    assert (payload["passed"], payload["total"]) == (1, 2)
    assert payload["proof_strength"]["score"] >= 0
    assert payload["non_claims_short"]
    assert payload["failed"][0]["evidence_refs"][0]["path"] == \
        "tests/test_tool.py"
    plain = terminal_verdict(STRONG, FAIL_RESULTS,
                             min_strength=70)
    assert "Not done. Fix the failing checks" in plain
    assert "does not prove" in plain


def test_weak_fail_keeps_gate_and_next_step():
    weak = {"task": "x", "claim": "y", "checks": [
        {"type": "file", "name": "f", "path": "a.txt"}]}
    results = [{"type": "file", "name": "f", "status": "fail",
                "detail": "missing: a.txt",
                "duration_seconds": 0.001,
                "evidence": {"path": "a.txt"}}]
    for saver in (False, True):
        text = compact_verdict(weak, results, min_strength=80,
                               saver=saver)
        assert text.startswith("FAIL 0/1 strength ")
        assert "gate 80 not met" in text
        assert "next:" in text
        assert "[FAIL] f: missing: a.txt" in text
    assert "does not prove:" in compact_verdict(
        weak, results, min_strength=80)


def test_duplicate_failures_collapse_with_count():
    weak = {"task": "x", "claim": "y", "checks": [
        {"type": "file", "name": "same", "path": "a.txt"}]}
    results = [{"type": "file", "name": "same", "status": "fail",
                "detail": "missing file", "duration_seconds": 0,
                "evidence": {"path": "a.txt", "sha256": "d" * 64}}
               for _ in range(5)]
    payload = compact_summary(weak, results)
    assert len(payload["failed"]) == 1
    row = payload["failed"][0]
    assert row["count"] == 5
    assert sum(r.get("count", 1) for r in payload["failed"]) == \
        payload["total"] - payload["passed"] == 5
    assert row["evidence_refs"][0]["path"] == "a.txt"
    assert "(x5)" in compact_verdict(weak, results)
    plain = terminal_verdict(weak, results)
    assert plain.count("[FAIL] same: missing file") == 1
    assert "(x5)" in plain
    assert "Verdict: FAIL (0/5 checks passed" in plain
    # Distinct evidence never merges.
    results[4] = dict(results[4], evidence={
        "path": "a.txt", "sha256": "e" * 64})
    payload = compact_summary(weak, results)
    assert len(payload["failed"]) == 2
    assert sorted(r.get("count", 1)
                  for r in payload["failed"]) == [1, 4]


def test_lint_all_checks_group_and_subset_names():
    template = get_template("code")
    claim = _claim_of(template)
    text = lint_text(claim, lint_claim(claim))
    assert "[error] all 6 checks:" in text
    assert "REPLACE_ME" in text
    assert "Proof strength: 49/100" in text
    # A subset group still names its checks.
    warnings = [
        {"level": "error", "check": "a", "message": "same msg"},
        {"level": "error", "check": "b", "message": "same msg"},
    ]
    lines = lint_lines(warnings, check_names=["a", "b", "c"])
    assert "a, b" in lines[0] and "all" not in lines[0]
    lines = lint_lines(warnings, check_names=["a", "b"])
    assert "all 2 checks" in lines[0]
    # No check_names: old behaviour, names listed.
    lines = lint_lines(warnings)
    assert "a, b" in lines[0]
    # A check named "claim" cannot fake full coverage via the
    # claim-level warning label.
    warnings = [
        {"level": "error", "check": "claim", "message": "same msg"},
        {"level": "error", "check": "a", "message": "same msg"},
    ]
    lines = lint_lines(warnings, check_names=["claim", "a"])
    assert "all 2 checks" not in lines[0]
