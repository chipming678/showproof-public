"""R3 Dec 22 worker 2: requirements coverage.

Requirements defined by a person/separate process (pinned
manifest) or inline, each mapped to named check(s) or explicit
NOT PROVEN. Partial coverage verdicts PARTIAL (exit 1, strength
capped below the 80 gate), never a plain PASS -- including the
strength-93-but-payment-unproven case. Unmapped/duplicate/
unknown mapping fails at load, so lint and check both fail.
Claims without requirements behave as before, except the
receipt says requirements were not declared.
"""
import copy
import hashlib
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.claim import ClaimError, load_claim, parse_claim  # noqa: E402
from showproof.cli import main as cli_main  # noqa: E402
from showproof.explain import lint_claim  # noqa: E402
from showproof.report import (  # noqa: E402
    compact_verdict, markdown_receipt, summarize, terminal_verdict)
from showproof.strength import proof_strength  # noqa: E402

STRONG = {
    "task": "build checkout payment total calculator",
    "claim": "checkout payment total calculator computes "
             "discount payment total correctly",
    "max_age_seconds": 3600,
    "checks": [
        {"type": "file", "name": "impl", "path": "src/checkout.py",
         "min_bytes": 2000,
         "contains": ["def compute_checkout_total(items, discount):",
                      "return round(subtotal * (1 - discount), 2)"],
         "not_contains": "TODO"},
        {"type": "file", "name": "report", "path": "report.md",
         "min_bytes": 2000,
         "contains": ["Checkout total computed correctly for "
                      "sample basket",
                      "Discount applied before tax in every region"]},
        {"type": "json", "name": "summary", "path": "summary.json",
         "key": "total", "equals": 128400},
        {"type": "command", "name": "entry",
         "command": "python3 src/checkout.py --sample",
         "stdout_contains": "total 128400",
         "stdout_not_contains": "Traceback"},
        {"type": "git", "name": "repo", "path": ".",
         "clean": True, "branch": "main", "changed_files_max": 0},
        {"type": "command", "name": "recount",
         "command": "python3 -c \"import json; "
                    "d=json.load(open('summary.json')); "
                    "print(d['total'], 'recount')\"",
         "stdout_contains": "128400 recount"},
    ],
}

REQS = [
    {"id": "REQ-1", "text": "checkout total applies discount"},
    {"id": "REQ-2", "text": "report states the sample total"},
    {"id": "REQ-3", "text": "payment actually charges the card"},
]
PARTIAL_MAP = [
    {"id": "REQ-1", "checks": ["impl", "entry"]},
    {"id": "REQ-2", "checks": ["report", "summary"]},
    {"id": "REQ-3", "not_proven": "no payment sandbox; charging "
                                 "was never exercised"},
]
FULL_MAP = [
    {"id": "REQ-1", "checks": ["impl", "entry"]},
    {"id": "REQ-2", "checks": ["report", "summary"]},
    {"id": "REQ-3", "checks": ["recount"]},
]


def _passing(claim_dict):
    return [{"type": c["type"], "name": c["name"], "status": "pass",
             "detail": "evidence verified", "evidence": {}}
            for c in claim_dict["checks"]]


def _write_claim(tmp_path, claim, manifest=None):
    if manifest is not None:
        raw = json.dumps({"requirements": manifest}).encode()
        (tmp_path / "requirements.json").write_bytes(raw)
        claim = copy.deepcopy(claim)
        claim["requirements"] = {
            "file": "requirements.json",
            "sha256": hashlib.sha256(raw).hexdigest()}
    path = tmp_path / "claim.json"
    path.write_text(json.dumps(claim))
    return path


def test_strength_93_but_payment_unproven_is_partial_and_capped():
    assert proof_strength(STRONG)["score"] == 93
    claim = parse_claim({**copy.deepcopy(STRONG),
                         "requirements": REQS,
                         "requirement_map": PARTIAL_MAP})
    strength = proof_strength(claim)
    # 2/3 mapped: floor(79 * 2/3) = 52, far below the 80 gate.
    assert strength["score"] == 52, strength
    assert strength["cap"]["points"] == 52
    assert "NOT PROVEN" in strength["cap"]["reason"]
    summary = summarize(claim.to_dict(), _passing(STRONG),
                        min_strength=80)
    assert summary["verdict"] == "PARTIAL"
    assert summary["strength_gate"]["passed"] is False
    cov = summary["requirements"]
    assert cov["status"] == "partial"
    assert (cov["proven"], cov["not_proven"], cov["total"]) == (2, 1, 3)
    assert cov["items"][2]["status"] == "not_proven"
    text = terminal_verdict(claim.to_dict(), _passing(STRONG))
    assert "Verdict: PARTIAL" in text
    assert "REQ-3" in text and "not a PASS" in text
    assert compact_verdict(claim.to_dict(),
                           _passing(STRONG)).startswith("PARTIAL")
    assert "PARTIAL" in markdown_receipt(claim.to_dict(),
                                         _passing(STRONG))


def test_pinned_manifest_complete_keeps_strength_and_passes(tmp_path):
    claim = {**copy.deepcopy(STRONG), "requirement_map": FULL_MAP}
    path = _write_claim(tmp_path, claim, manifest=REQS)
    loaded = load_claim(str(path))
    assert loaded.requirements["pinned"] is True
    assert proof_strength(loaded)["score"] == 93
    summary = summarize(loaded.to_dict(), _passing(STRONG))
    assert summary["verdict"] == "PASS"
    assert summary["requirements"]["status"] == "complete"
    assert summary["requirements"]["complete"] is True


def test_inline_complete_caps_89_and_receipt_says_self_declared():
    claim = parse_claim({**copy.deepcopy(STRONG),
                         "requirements": REQS,
                         "requirement_map": FULL_MAP})
    strength = proof_strength(claim)
    assert strength["score"] == 89
    assert "self-declared" in strength["cap"]["reason"]
    summary = summarize(claim.to_dict(), _passing(STRONG))
    assert summary["verdict"] == "PASS"
    assert any("self-declared in the claim" in item
               for item in summary["non_claims"])


def test_no_requirements_behaves_as_before_but_receipt_says_so():
    claim = parse_claim(copy.deepcopy(STRONG))
    assert proof_strength(claim)["score"] == 93
    summary = summarize(claim.to_dict(), _passing(STRONG))
    assert summary["verdict"] == "PASS"
    assert summary["requirements"] == {
        "declared": False, "status": "not_declared", "total": 0,
        "proven": 0, "failed": 0, "not_proven": 0,
        "complete": False, "items": []}
    assert any("Requirements not declared" in item
               for item in summary["non_claims"])
    assert "Requirements: not declared" in terminal_verdict(
        claim.to_dict(), _passing(STRONG))
    # Lint stays silent: no nagging every legacy claim.
    assert not any("requirement" in w["message"]
                   for w in lint_claim(claim))


@pytest.mark.parametrize("mapping,match", [
    # unmapped requirement
    (PARTIAL_MAP[:2], "no mapping"),
    # duplicate mapping entry
    (PARTIAL_MAP + [{"id": "REQ-1", "checks": ["impl"]}],
     "more than once"),
    # unknown requirement id
    ([{"id": "REQ-9", "checks": ["impl"]}] + PARTIAL_MAP[1:],
     "not a declared requirement"),
    # unknown check name
    ([{"id": "REQ-1", "checks": ["nope"]}] + PARTIAL_MAP[1:],
     "no check carries that name"),
    # both checks and not_proven
    ([{"id": "REQ-1", "checks": ["impl"],
       "not_proven": "x"}] + PARTIAL_MAP[1:],
     "exactly one of"),
    # neither
    ([{"id": "REQ-1"}] + PARTIAL_MAP[1:], "exactly one of"),
])
def test_mapping_holes_fail_load(mapping, match):
    with pytest.raises(ClaimError, match=match):
        parse_claim({**copy.deepcopy(STRONG),
                     "requirements": REQS,
                     "requirement_map": mapping})


def test_missing_map_or_requirements_fail_load():
    with pytest.raises(ClaimError, match="without 'requirement_map'"):
        parse_claim({**copy.deepcopy(STRONG),
                     "requirements": REQS})
    with pytest.raises(ClaimError, match="without 'requirements'"):
        parse_claim({**copy.deepcopy(STRONG),
                     "requirement_map": FULL_MAP})


def test_duplicate_requirement_ids_and_check_names_fail():
    with pytest.raises(ClaimError, match="duplicate requirement id"):
        parse_claim({**copy.deepcopy(STRONG),
                     "requirements": REQS + [REQS[0]],
                     "requirement_map": FULL_MAP})
    dup = copy.deepcopy(STRONG)
    dup["checks"][1]["name"] = "impl"
    with pytest.raises(ClaimError, match="ambiguous"):
        parse_claim({**dup, "requirements": REQS,
                     "requirement_map": FULL_MAP})


def test_manifest_pin_required_and_mismatch_fails(tmp_path):
    claim = {**copy.deepcopy(STRONG), "requirement_map": FULL_MAP,
             "requirements": {"file": "requirements.json"}}
    path = _write_claim(tmp_path, claim)
    (tmp_path / "requirements.json").write_text(
        json.dumps({"requirements": REQS}))
    with pytest.raises(ClaimError, match="pin is required"):
        load_claim(str(path))
    claim["requirements"]["sha256"] = "0" * 64
    path.write_text(json.dumps(claim))
    with pytest.raises(ClaimError, match="sha256 mismatch"):
        load_claim(str(path))


def test_partial_cli_check_exits_1_and_lint_errors(tmp_path, capsys):
    (tmp_path / "out.txt").write_text("checkout total ready\n")
    claim = {
        "task": "checkout", "claim": "checkout total ready",
        "checks": [{"type": "file", "name": "impl",
                    "path": "out.txt", "contains": "checkout total"}],
        "requirement_map": [
            {"id": "REQ-1", "checks": ["impl"]},
            {"id": "REQ-2", "not_proven": "payment not exercised"}],
    }
    path = _write_claim(tmp_path, claim, manifest=REQS[:2])
    assert cli_main(["check", str(path), "--json"]) == 1
    receipt = json.loads(capsys.readouterr().out)
    assert receipt["verdict"] == "PARTIAL"
    assert receipt["requirements"]["not_proven"] == 1
    assert any(c["type"] == "requirement" and c["status"] == "fail"
               for c in receipt["checks"])
    assert cli_main(["lint", str(path)]) == 1
    out = capsys.readouterr().out
    assert "REQ-2 NOT PROVEN" in out and "[error]" in out


def test_complete_cli_check_passes(tmp_path, capsys):
    (tmp_path / "out.txt").write_text("checkout total ready\n")
    claim = {
        "task": "checkout", "claim": "checkout total ready",
        "checks": [{"type": "file", "name": "impl",
                    "path": "out.txt", "contains": "checkout total"}],
        "requirement_map": [{"id": "REQ-1", "checks": ["impl"]}],
    }
    path = _write_claim(tmp_path, claim, manifest=REQS[:1])
    assert cli_main(["check", str(path), "--json"]) == 0
    receipt = json.loads(capsys.readouterr().out)
    assert receipt["verdict"] == "PASS"
    assert receipt["requirements"]["status"] == "complete"
    assert receipt["requirements"]["pinned"] is True


def test_mapped_check_failing_is_fail_not_partial():
    claim = parse_claim({**copy.deepcopy(STRONG),
                         "requirements": REQS,
                         "requirement_map": PARTIAL_MAP})
    results = _passing(STRONG)
    results[0]["status"] = "fail"
    summary = summarize(claim.to_dict(), results)
    assert summary["verdict"] == "FAIL"
    assert summary["requirements"]["status"] == "failed"
    assert summary["requirements"]["failed"] == 1


def test_missing_mapped_result_cannot_pass():
    # Forged/hand-built result list omitting a mapped check.
    claim = parse_claim({**copy.deepcopy(STRONG),
                         "requirements": REQS,
                         "requirement_map": FULL_MAP})
    summary = summarize(claim.to_dict(), _passing(STRONG)[:2])
    assert summary["verdict"] == "FAIL"
    assert summary["requirements"]["failed"] >= 1


def test_included_suite_cannot_declare_requirements(tmp_path):
    (tmp_path / "suite.json").write_text(json.dumps({
        "task": "suite",
        "checks": [{"type": "file", "name": "impl",
                    "path": "out.txt", "contains": "ready"}],
        "requirements": REQS[:1],
        "requirement_map": [{"id": "REQ-1", "checks": ["impl"]}],
    }))
    (tmp_path / "out.txt").write_text("ready\n")
    root = tmp_path / "claim.json"
    root.write_text(json.dumps({
        "task": "root", "include": ["suite.json"],
        "checks": [{"type": "file", "name": "own",
                    "path": "out.txt", "contains": "ready"}]}))
    with pytest.raises(ClaimError, match="included claim file"):
        load_claim(str(root))


def test_root_requirements_can_map_included_check(tmp_path):
    (tmp_path / "suite.json").write_text(json.dumps({
        "task": "suite",
        "checks": [{"type": "file", "name": "impl",
                    "path": "out.txt", "contains": "ready"}]}))
    (tmp_path / "out.txt").write_text("ready\n")
    root = tmp_path / "claim.json"
    root.write_text(json.dumps({
        "task": "root", "claim": "ready", "include": ["suite.json"],
        "checks": [{"type": "file", "name": "own",
                    "path": "out.txt", "contains": "ready"}],
        "requirements": REQS[:1],
        "requirement_map": [
            {"id": "REQ-1", "checks": ["[suite] impl", "own"]}]}))
    loaded = load_claim(str(root))
    assert loaded.requirements["items"][0]["id"] == "REQ-1"


def test_schema_advertises_requirements_fields():
    root = os.path.join(os.path.dirname(__file__), "..")
    with open(os.path.join(root, "claim.schema.json")) as fh:
        schema = json.load(fh)
    assert "requirements" in schema["properties"]
    assert "requirement_map" in schema["properties"]


def test_raw_unresolved_manifest_fails_closed():
    raw = {**copy.deepcopy(STRONG),
           "requirements": {"file": "requirements.json",
                            "sha256": "a" * 64},
           "requirement_map": FULL_MAP}
    assert proof_strength(raw)["score"] <= 49
    summary = summarize(raw, _passing(STRONG))
    assert summary["verdict"] == "FAIL"
    assert summary["requirements"]["status"] == "invalid"


def test_compare_and_history_accept_partial_receipt():
    from showproof.compare import compare_receipts
    from showproof.history import _derived_verdict, _inconsistent
    claim = parse_claim({**copy.deepcopy(STRONG),
                         "requirements": REQS,
                         "requirement_map": PARTIAL_MAP})
    results = _passing(STRONG) + [{
        "type": "requirement", "name": "requirement REQ-3: "
        "NOT PROVEN", "status": "fail",
        "detail": "requirement REQ-3 NOT PROVEN",
        "evidence": {}}]
    summary = summarize(claim.to_dict(), results)
    assert summary["verdict"] == "PARTIAL"
    report = compare_receipts(summary, summary)
    assert report["new"]["verdict"] == "PARTIAL"
    assert not report["new"]["inconsistent"]
    entry = {"verdict": "PARTIAL", "passed": summary["passed"],
             "total": summary["total"],
             "requirements": {k: summary["requirements"][k]
                              for k in ("declared", "status",
                                        "total", "proven",
                                        "failed", "not_proven")},
             "checks": [{"type": c["type"], "name": c["name"],
                         "status": c["status"]}
                        for c in summary["checks"]]}
    assert _derived_verdict(entry) == "PARTIAL"
    assert not _inconsistent(entry)
