"""R3 Dec 22-11: false-pass holes (owner quality gate).

1. Test-runner anchor requires the test files it runs pinned
   (claim input_lock inputs; a sha256 pin in the claim is
   stability, not provenance -- round 14),
   else cap 79: green over tests the claimant can rewrite to
   match a wrong deliverable is own-checks.
2. Declared requirements must map the deliverables (template-
   generated ones included): a requirement naming a deliverable
   mapped to a check that never checks it, and a content-
   checked deliverable no requirement maps to, cap at 79 --
   the full route (prove, gate 80) cannot PASS complete over
   an unmapped/unchecked deliverable.
3. Padding checks lint warns about (size-only / stock-needle /
   exists-only) earn nothing: no specificity, no coverage.
No gate is lowered anywhere; every fix only removes credit
or adds a cap below the existing 80 gate.
"""
import copy
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.claim import parse_claim  # noqa: E402
from showproof.explain import lint_claim  # noqa: E402
from showproof.strength import (  # noqa: E402
    deliverable_coverage_gap, independent_anchor, proof_strength)
from showproof.templates import get_light_template, get_template  # noqa: E402

STRONG = {
    "task": "build checkout calculator",
    "claim": "checkout calculator computes discount total",
    "max_age_seconds": 3600,
    "checks": [
        {"type": "file", "name": "impl", "path": "src/checkout.py",
         "min_bytes": 2000,
         "contains": ["def compute_checkout_total(items, discount):",
                      "return round(subtotal * (1 - discount), 2)"],
         "not_contains": "TODO"},
        {"type": "file", "name": "tests",
         "path": "tests/test_checkout.py", "min_bytes": 2000,
         "contains": ["def test_checkout_total_applies_discount():",
                      "assert compute_checkout_total(sample) "
                      "== 128400"]},
        {"type": "command", "name": "suite",
         "command": "python3 -m pytest tests/ -q",
         "min_tests_passed": 42, "max_tests_skipped": 0,
         "stdout_contains": "42 passed"},
        {"type": "command", "name": "entry",
         "command": "python3 src/checkout.py --sample",
         "stdout_contains": "checkout total ready"},
        {"type": "file", "name": "report", "path": "report.md",
         "min_bytes": 2000,
         "contains": ["Checkout total computed correctly for "
                      "sample basket",
                      "Discount applied before tax in every "
                      "region"]},
    ],
}


def _lint(claim):
    return [w["message"] for w in lint_claim(parse_claim(claim))]


# --- 1. runner anchor needs pinned test files -------------------

def test_unpinned_runner_is_not_an_anchor_and_caps_79():
    anchor = independent_anchor(STRONG)
    assert not anchor["has_anchor"], anchor
    assert anchor["unpinned_runner"] == ["suite"]
    assert anchor["unpinned_test_files"] == [
        "tests/test_checkout.py"]
    result = proof_strength(STRONG)
    assert result["score"] == 79, result
    assert "unpinned" in result["cap"]["reason"]
    assert any("input_lock" in s and "sha256" in s
               for s in result["suggestions"])
    messages = _lint(STRONG)
    own = [m for m in messages
           if m.startswith("test-runner anchor unpinned:")]
    assert len(own) == 1, messages
    assert "tests/test_checkout.py" in own[0]
    assert "input_lock" in own[0] and "sha256" in own[0]


def test_sha256_pinned_test_file_does_not_anchor():
    # Round 14: the pin is written after the work, so pinning
    # rewritten tests only freezes the rewrite.
    claim = copy.deepcopy(STRONG)
    claim["checks"][1]["sha256"] = "a" * 64
    assert not independent_anchor(claim)["has_anchor"]
    assert proof_strength(claim)["score"] == 79


def test_input_lock_pinned_test_file_anchors():
    claim = copy.deepcopy(STRONG)
    claim["input_lock"] = {
        "manifest_env": "SHOWPROOF_INPUT_LOCK",
        "manifest_sha256": "b" * 64,
        "inputs": ["tests/test_checkout.py"]}
    assert independent_anchor(claim)["kinds"] == [
        "runner-provenance"]
    assert proof_strength(claim)["score"] > 79


def test_pin_must_cover_the_tests_actually_run():
    # Pinning some other file, a trivial hash, or only one of
    # two checked test files under the run directory: no anchor.
    claim = copy.deepcopy(STRONG)
    claim["checks"][1]["sha256"] = \
        "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08"  # sha256("test") trivial pin
    assert not independent_anchor(claim)["has_anchor"]
    claim = copy.deepcopy(STRONG)
    claim["input_lock"] = {
        "manifest_env": "SHOWPROOF_INPUT_LOCK",
        "manifest_sha256": "b" * 64,
        "inputs": ["data/orders.csv"]}
    assert not independent_anchor(claim)["has_anchor"]
    claim = copy.deepcopy(STRONG)
    claim["input_lock"] = {
        "manifest_env": "SHOWPROOF_INPUT_LOCK",
        "manifest_sha256": "b" * 64,
        "inputs": ["tests/test_checkout.py"]}
    claim["checks"].append(
        {"type": "file", "name": "more tests",
         "path": "tests/test_more.py", "min_bytes": 500,
         "contains": ["def test_more_checkout_cases():"]})
    anchor = independent_anchor(claim)
    assert not anchor["has_anchor"], anchor
    assert anchor["unpinned_test_files"] == ["tests/test_more.py"]
    # A runner naming one file needs that file pinned.
    claim = copy.deepcopy(STRONG)
    claim["checks"][2]["command"] = (
        "python3 -m pytest tests/test_checkout.py -q")
    assert not independent_anchor(claim)["has_anchor"]
    claim["input_lock"] = {
        "manifest_env": "SHOWPROOF_INPUT_LOCK",
        "manifest_sha256": "b" * 64,
        "inputs": ["tests/test_checkout.py"]}
    assert independent_anchor(claim)["kinds"] == [
        "runner-provenance"]
    # A runner naming no test path (npm test) still needs a
    # pinned test file named in the claim.
    claim = copy.deepcopy(STRONG)
    claim["checks"][2] = {
        "type": "command", "name": "suite", "command": "npm test",
        "min_tests_passed": 42, "stdout_contains": "42 passed"}
    assert not independent_anchor(claim)["has_anchor"]
    claim["input_lock"] = {
        "manifest_env": "SHOWPROOF_INPUT_LOCK",
        "manifest_sha256": "b" * 64,
        "inputs": ["tests/test_checkout.py"]}
    assert independent_anchor(claim)["kinds"] == [
        "runner-provenance"]


def test_pinning_one_file_does_not_anchor_unpinned_suite_on_disk(
        tmp_path):
    # Explicit claim location: the suite on disk is enumerated.
    # Pinning the checked test file while a second test file
    # (or conftest) stays rewriteable is still own-checks.
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_checkout.py").write_text(
        "def test_a():\n    assert True\n", encoding="utf-8")
    (tmp_path / "tests" / "test_more.py").write_text(
        "def test_b():\n    assert True\n", encoding="utf-8")
    claim = copy.deepcopy(STRONG)
    claim["input_lock"] = {
        "manifest_env": "SHOWPROOF_INPUT_LOCK",
        "manifest_sha256": "b" * 64,
        "inputs": ["tests/test_checkout.py"]}
    claim["source_path"] = str(tmp_path / "claim.json")
    anchor = independent_anchor(claim)
    assert not anchor["has_anchor"], anchor
    assert anchor["unpinned_test_files"] == ["tests/test_more.py"]
    claim["input_lock"] = {
        "manifest_env": "SHOWPROOF_INPUT_LOCK",
        "manifest_sha256": "b" * 64,
        "inputs": ["tests/test_checkout.py",
                   "tests/test_more.py"]}
    assert independent_anchor(claim)["kinds"] == [
        "runner-provenance"]


def test_unpinned_runner_beside_real_anchor_caps_79():
    # The recount anchors its own facet, but it cannot prove
    # the visible tests this claim presents were not deleted
    # or weakened -- the false-pass shape. An unpinned runner
    # caps at 79 even beside a real anchor; pin the test
    # files or drop the runner check.
    claim = copy.deepcopy(STRONG)
    claim["checks"].append(
        {"type": "json", "name": "summary", "path": "summary.json",
         "key": "total", "equals": 128400})
    claim["checks"].append(
        {"type": "command", "name": "recount",
         "command": "python3 -c \"import json; "
                    "d=json.load(open('summary.json')); "
                    "print(d['total'], 'recount')\"",
         "stdout_contains": "128400 recount"})
    anchor = independent_anchor(claim)
    assert anchor["kinds"] == ["derived-recount"], anchor
    assert anchor["unpinned_runner"] == ["suite"]
    result = proof_strength(claim)
    assert result["score"] == 79, result
    assert "unpinned" in result["cap"]["reason"]


def test_templates_anchor_only_once_test_files_pinned():
    # Code/api templates carry the pin slot, but a bare sha256
    # pin is not provenance: unfilled, the runner does not
    # anchor. Locking the template's test file anchors.
    for name in ("code", "api"):
        anchor = independent_anchor(get_template(name))
        assert "runner-provenance" not in anchor["kinds"], (
            name, anchor)
    assert independent_anchor(
        get_light_template())["kinds"] == []
    code = get_template("code")
    for check in code["checks"]:
        if "tests/" in str(check.get("path", "")):
            check["path"] = "tests/test_module.py"
        if check.get("type") == "command" and \
                "pytest" in str(check.get("command", "")):
            check["command"] = "python3 -m pytest tests/ -q"
    code["input_lock"] = {
        "manifest_env": "SHOWPROOF_INPUT_LOCK",
        "manifest_sha256": "b" * 64,
        "inputs": ["tests/test_module.py"]}
    assert "runner-provenance" in independent_anchor(
        code)["kinds"]


# --- 2. requirements map the deliverables -----------------------

def _with_readme_requirements(mapping):
    claim = copy.deepcopy(STRONG)
    claim["task"] = "ship checkout calculator with README"
    claim["input_lock"] = {
        "manifest_env": "SHOWPROOF_INPUT_LOCK",
        "manifest_sha256": "b" * 64,
        "inputs": ["tests/test_checkout.py"]}
    claim["checks"].append(
        {"type": "file", "name": "readme", "path": "README.md",
         "min_bytes": 2000,
         "contains": ["Checkout calculator",
                      "Install and run the checkout calculator"]})
    claim["requirements"] = [
        {"id": "R1",
         "text": "checkout calculator computes discount total"},
        {"id": "R2",
         "text": "README.md documents install and usage"}]
    claim["requirement_map"] = mapping
    return claim


def test_requirement_mapped_to_check_that_never_checks_it_caps():
    claim = _with_readme_requirements([
        {"id": "R1", "checks": ["impl", "suite", "tests",
                                "entry", "report"]},
        {"id": "R2", "checks": ["impl"]}])
    gaps = deliverable_coverage_gap(claim)
    assert [g["deliverable"] for g in gaps] == ["README.md"], gaps
    assert "R2" in gaps[0]["fix"]
    result = proof_strength(claim)
    assert result["score"] == 79, result
    assert any(m.startswith("deliverable coverage gap:")
               and "README.md" in m for m in _lint(claim))


def test_checked_deliverable_unmapped_caps():
    # README checked (template slot filled) but no requirement
    # maps to it, and report.md likewise: complete coverage
    # over a bar that skipped deliverables caps at 79.
    claim = _with_readme_requirements([
        {"id": "R1", "checks": ["impl", "suite", "tests",
                                "entry"]},
        {"id": "R2", "checks": ["impl"]}])
    gaps = deliverable_coverage_gap(claim)
    labels = {g["deliverable"] for g in gaps}
    assert "README.md" in labels and "report.md" in labels, gaps
    assert proof_strength(claim)["score"] == 79


def test_requirements_mapping_every_deliverable_uncaps():
    claim = _with_readme_requirements([
        {"id": "R1", "checks": ["impl", "suite", "tests",
                                "entry", "report"]},
        {"id": "R2", "checks": ["readme"]}])
    assert deliverable_coverage_gap(claim) == []
    # Inline (self-declared) requirements still cap at 89 --
    # the existing bar, not lowered or raised by this fix.
    result = proof_strength(claim)
    assert result["score"] == 89, result


def test_no_requirements_no_mapping_gap():
    # Back-compat: without declared requirements there is no
    # map to be incomplete; named-deliverable coverage is the
    # guard that applies.
    claim = copy.deepcopy(STRONG)
    claim["input_lock"] = {
        "manifest_env": "SHOWPROOF_INPUT_LOCK",
        "manifest_sha256": "b" * 64,
        "inputs": ["tests/test_checkout.py"]}
    assert deliverable_coverage_gap(claim) == []
    assert proof_strength(claim)["score"] > 79


# --- 3. padding checks earn nothing -----------------------------

PAD_BASE = {
    "task": "build widget report",
    "claim": "widget report totals correct",
    "max_age_seconds": 3600,
    "checks": [
        {"type": "file", "name": "report", "path": "report.md",
         "min_bytes": 2000,
         "contains": ["Widget report totals computed correctly",
                      "Discount applied before tax everywhere"]},
        {"type": "json", "name": "summary", "path": "summary.json",
         "key": "total", "equals": 128400},
        {"type": "command", "name": "recount",
         "command": "python3 -c \"import json; "
                    "d=json.load(open('summary.json')); "
                    "print(d['total'], 'recount')\"",
         "stdout_contains": "128400 recount"},
    ],
}

PADDING = [
    {"type": "file", "name": "pad-size", "path": "pad.bin",
     "min_bytes": 100000},
    {"type": "text", "name": "pad-text", "path": "pad.txt",
     "min_length": 5000},
    {"type": "document", "name": "pad-doc", "path": "pad.pdf",
     "min_pages": 10, "min_length": 5000},
    {"type": "data", "name": "pad-data", "path": "pad.csv",
     "min_rows": 1000},
    {"type": "archive", "name": "pad-zip", "path": "pad.zip",
     "min_members": 10},
    {"type": "file", "name": "pad-stock", "path": "stock.md",
     "min_bytes": 100000, "contains": ["Introduction"]},
    {"type": "file", "name": "pad-exists", "path": "exists.bin"},
]


def test_padding_pile_earns_nothing():
    base = proof_strength(PAD_BASE)
    padded = copy.deepcopy(PAD_BASE)
    padded["checks"] += copy.deepcopy(PADDING)
    for i in range(8):
        padded["checks"].append(
            {"type": "file", "name": f"pad{i}",
             "path": f"pad{i}.bin", "min_bytes": 100000})
    result = proof_strength(padded)
    assert result["score"] == base["score"], (base, result)
    assert result["components"]["specificity"]["points"] == \
        base["components"]["specificity"]["points"]
    assert result["components"]["coverage"]["points"] == \
        base["components"]["coverage"]["points"]
    # Lint still warns, and now says the true price: nothing.
    messages = _lint(padded)
    assert any("asserts size only" in m
               and "no strength credit" in m for m in messages)


def test_size_floor_beside_content_check_still_fine():
    # A truncation guard beside a real content check on the
    # same artifact is not padding proof; the content check
    # earns, the floor adds nothing, nothing is capped.
    claim = copy.deepcopy(PAD_BASE)
    claim["checks"].append(
        {"type": "file", "name": "report size",
         "path": "report.md", "min_bytes": 2000})
    assert proof_strength(claim)["score"] == \
        proof_strength(PAD_BASE)["score"]
    assert not any("asserts size only" in m
                   for m in _lint(claim))


# --- full route: prove cannot PASS over any of the three --------

def test_prove_fails_unpinned_runner_claim(tmp_path):
    from showproof.cli import main
    files = {
        "src/checkout.py": (
            "def compute_checkout_total(items, discount):\n"
            "    subtotal = sum(items)\n"
            "    return round(subtotal * (1 - discount), 2)\n"
            + "# detail\n" * 200
            + "if __name__ == '__main__':\n"
              "    print('checkout total ready')\n"),
        "tests/test_checkout.py": (
            "def test_checkout_total_applies_discount():\n"
            "    assert compute_checkout_total(sample) "
            "== 128400\n" + "# detail\n" * 200),
        "report.md": (
            "Checkout total computed correctly for sample "
            "basket\nDiscount applied before tax in every "
            "region\n" + "detail line\n" * 100),
    }
    for rel, text in files.items():
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    claim_path = tmp_path / "claim.json"
    claim_path.write_text(json.dumps(STRONG), encoding="utf-8")
    # Gate 80 is the full-route bar; cap 79 fails it at the
    # lint stage, before interrogate/check can PASS anything.
    assert main(["prove", str(claim_path)]) == 1
    receipt = json.loads(
        (tmp_path / ".showproof" / "receipt.json").read_text(
            encoding="utf-8"))
    assert receipt["verdict"] != "PASS", receipt.get("verdict")
