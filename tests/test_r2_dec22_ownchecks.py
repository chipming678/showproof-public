"""R2 Dec 22: agent-writes-own-checks guard.

Expected values copied from the deliverable (needles, equals,
entry-point stdout) pass by construction however specific they
are. A strong-looking claim with no independent anchor caps at
79 (below the --min-strength 80 final gate), lint warns, and
interrogate reports an own-checks risk. Tests the task asked to
write, anchored only by their own runner, cap at 89. Anchors:
runner provenance with a count bound, derived recount/fetch,
external/source cross-check, baseline/pinned commit, external
tool judgement, measured-spec bundle. Template shape alone is
not an anchor; every template anchors through a check inside it.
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
from showproof.templates import (  # noqa: E402
    TEMPLATE_NAMES, get_light_template, get_template)

OWN_ONLY = {
    "task": "build checkout total calculator",
    "claim": "checkout total calculator computes discount "
             "total correctly",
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
    ],
}

RECOUNT = {
    "type": "command", "name": "recount",
    "command": "python3 -c \"import json; "
               "d=json.load(open('summary.json')); "
               "print(d['total'], 'recount')\"",
    "stdout_contains": "128400 recount"}


def _lint_messages(claim):
    return [w["message"] for w in lint_claim(parse_claim(claim))]


def test_own_only_claim_caps_below_final_gate():
    result = proof_strength(OWN_ONLY)
    assert result["score"] == 79, result
    assert result["cap"]["points"] == 79
    assert "no independent anchor" in result["cap"]["reason"]
    assert any("no independent anchor" in s
               for s in result["suggestions"])
    anchor = independent_anchor(OWN_ONLY)
    assert not anchor["has_anchor"] and anchor["kinds"] == []
    # The repeated exact total is also named as copied.
    assert anchor["copied_expected"] == ["entry"]


def test_own_only_claim_lint_warns_with_fix_route():
    messages = _lint_messages(OWN_ONLY)
    own = [m for m in messages
           if m.startswith("no independent anchor:")]
    assert len(own) == 1, messages
    for route in ("template route", "derived recount",
                  "consistent_values", "baseline",
                  "min_tests_passed"):
        assert route in own[0], own[0]
    # Honest non-claim wording: pass != values right.
    assert "not that the values are right" in own[0]


def test_derived_recount_anchors_and_uncaps():
    claim = copy.deepcopy(OWN_ONLY)
    claim["checks"].append(RECOUNT)
    anchor = independent_anchor(claim)
    assert anchor["kinds"] == ["derived-recount"], anchor
    assert anchor["copied_expected"] == []
    assert proof_strength(claim)["score"] > 79
    assert not any("independent anchor" in m
                   or "self-referential" in m
                   for m in _lint_messages(claim))


def test_entry_point_and_plain_grep_are_not_recounts():
    # Entry run printing its own result, and grep re-asserting
    # the needle in the file, derive nothing.
    for command in ("python3 src/checkout.py --sample",
                    "grep -q 'compute_checkout_total' "
                    "src/checkout.py",
                    "python3 recount.py summary.json",
                    "sha256sum summary.json"):
        claim = {"task": "t", "claim": "c", "checks": [
            {"type": "file", "path": "summary.json",
             "contains": "total"},
            {"type": "command", "command": command,
             "stdout_contains": "total"}]}
        assert not independent_anchor(claim)["has_anchor"], command
    # Counting grep does derive.
    claim["checks"][1] = {
        "type": "command",
        "command": "grep -c total summary.json",
        "stdout_contains": "3"}
    assert independent_anchor(claim)["kinds"] == ["derived-recount"]


def test_runner_provenance_needs_bound_and_no_weak_mode():
    def kinds(check, pinned=True):
        claim = {"task": "t", "claim": "c", "checks": [check]}
        if pinned:
            # Round 13: the runner anchors only with its test
            # files pinned (input_lock/sha256); unpinned is
            # own-checks however green.
            claim["input_lock"] = {
                "manifest_env": "SHOWPROOF_INPUT_LOCK",
                "manifest_sha256": "b" * 64,
                "inputs": ["tests/test_x.py"]}
        return independent_anchor(claim)["kinds"]

    base = {"type": "command",
            "command": "python3 -m pytest tests/ -q",
            "stdout_contains": "passed"}
    assert kinds(base) == []  # no count bound
    assert kinds({**base, "min_tests_passed": 42}) == \
        ["runner-provenance"]
    assert kinds({**base, "min_tests_passed": 42},
                 pinned=False) == []  # unpinned tests: no anchor
    assert kinds({**base, "min_tests_passed": 42,
                  "command": "python3 -m pytest tests/ -q "
                             "--deselect tests/test_x.py"}) == []
    assert kinds({**base, "min_tests_passed": 42,
                  "command": "./run_tests.sh",
                  "expect_runner": "custom"}) == []
    assert kinds({**base, "min_tests_passed": 42,
                  "command": "python3 -m pytest tests/ -q "
                             "|| true"}) == []


def test_anchor_kinds():
    def kinds(checks):
        claim = {"task": "t", "claim": "c", "checks": checks}
        return independent_anchor(claim)["kinds"]

    assert kinds([{"type": "document", "path": "report.md",
                   "contains": ["Revenue"],
                   "consistent_values": [{
                       "label": "Revenue", "value": 128400,
                       "files": ["source.csv", "report.md"]}]}]) \
        == ["external-source"]
    # Single-file consistent_values is the deliverable agreeing
    # with itself.
    assert kinds([{"type": "document", "path": "report.md",
                   "contains": ["Revenue"],
                   "consistent_values": [{
                       "label": "Revenue", "value": 128400,
                       "files": ["report.md"]}]}]) == []
    assert kinds([{"type": "text", "path": "research.md",
                   "contains": ["finding"], "citations": True}]) \
        == ["external-source"]
    assert kinds([{"type": "url",
                   "url": "https://status.acme-corp.com/health",
                   "expect_status": 200,
                   "contains": ["operational"]}]) \
        == ["external-source"]
    # Localhost is the agent's own server; reserved domains are
    # stock pages. Neither is external.
    for url in ("http://localhost:8000/", "https://example.com/"):
        assert kinds([{"type": "url", "url": url,
                       "expect_status": 200,
                       "contains": ["Welcome"]}]) == [], url
    assert kinds([{"type": "diff", "before": "before.png",
                   "after": "after.png",
                   "min_changed_fraction": 0.05}]) == ["baseline"]
    assert kinds([{"type": "diff", "before": "same.png",
                   "after": "same.png",
                   "max_mean_diff": 2.0}]) == []
    assert kinds([{"type": "git", "path": ".", "clean": True,
                   "contains_commit": "9f2c41ab7e03"}]) \
        == ["baseline"]
    assert kinds([{"type": "git", "path": ".", "clean": True,
                   "branch": "main"}]) == []
    assert kinds([{"type": "video", "path": "final.mp4",
                   "width": 1080, "height": 1920,
                   "min_duration": 10, "not_static": True}]) \
        == ["measured-spec"]
    # A bare sha256 pin is copied from the deliverable.
    assert kinds([{"type": "file", "path": "out.bin",
                   "sha256": "b" * 64}]) == []
    assert kinds([{"type": "command", "command": "ruff check src/",
                   "stdout_contains": "All checks passed"}]) \
        == ["tool-judgement"]


def test_every_template_anchors():
    for name in TEMPLATE_NAMES:
        anchor = independent_anchor(get_template(name))
        if name in ("code", "api"):
            # Pin slot alone is not provenance: runner does
            # not anchor until tests are locked/committed;
            # external-source anchor still present.
            assert "runner-provenance" not in anchor["kinds"], (
                name, anchor)
            assert anchor["has_anchor"], (name, anchor)
            continue
        assert anchor["has_anchor"], (name, anchor)
        assert not anchor["own_tests"], name
    assert independent_anchor(get_light_template())["kinds"] == []


OWN_TESTS = {
    "input_lock": {
        "manifest_env": "SHOWPROOF_INPUT_LOCK",
        "manifest_sha256": "b" * 64,
        "inputs": ["tests/test_checkout.py"]},
    "task": "write tests for checkout total calculator",
    "claim": "tests for checkout total calculator added and passing",
    "max_age_seconds": 3600,
    "checks": [
        {"type": "file", "name": "tests",
         "path": "tests/test_checkout.py", "min_bytes": 2000,
         "contains": ["def test_checkout_total_applies_discount():",
                      "assert compute_checkout_total(sample) "
                      "== 128400"]},
        {"type": "file", "name": "impl", "path": "src/checkout.py",
         "min_bytes": 2000,
         "contains": ["def compute_checkout_total(items, discount):",
                      "return round(subtotal * (1 - discount), 2)"]},
        {"type": "command", "name": "suite",
         "command": "python3 -m pytest tests/ -q",
         "min_tests_passed": 42, "max_tests_skipped": 0,
         "stdout_contains": "42 passed"},
        {"type": "command", "name": "entry",
         "command": "python3 src/checkout.py --sample",
         "stdout_contains": "checkout total ready"},
    ],
}


def test_own_tests_sole_runner_caps_at_89():
    anchor = independent_anchor(OWN_TESTS)
    assert anchor["own_tests"] and anchor["kinds"] == \
        ["runner-provenance"]
    result = proof_strength(OWN_TESTS)
    assert result["score"] == 89, result
    assert "acceptance spec" in result["cap"]["reason"]
    messages = _lint_messages(OWN_TESTS)
    assert any(m.startswith("tests written and claimed")
               for m in messages), messages


def test_own_tests_with_spec_check_or_second_route_uncaps():
    claim = copy.deepcopy(OWN_TESTS)
    claim["checks"].append(
        {"type": "file", "name": "spec",
         "path": "docs/acceptance.md", "min_bytes": 500,
         "contains": ["discount applies before tax"]})
    assert not independent_anchor(claim)["own_tests"]
    assert proof_strength(claim)["score"] > 89
    claim = copy.deepcopy(OWN_TESTS)
    claim["checks"].append(
        {"type": "json", "name": "summary", "path": "summary.json",
         "key": "total", "equals": 128400})
    claim["checks"].append(RECOUNT)
    assert not independent_anchor(claim)["own_tests"]


def test_feature_task_with_runner_is_not_own_tests():
    claim = copy.deepcopy(OWN_TESTS)
    claim["task"] = "fix checkout total calculator discount bug"
    claim["claim"] = "checkout total calculator discount fixed, " \
                     "tests pass"
    assert not independent_anchor(claim)["own_tests"]


def test_copied_expected_warns_even_with_runner_anchor():
    claim = copy.deepcopy(OWN_ONLY)
    claim["checks"][-1] = {
        "type": "command", "name": "suite",
        "command": "python3 -m pytest tests/ -q",
        "min_tests_passed": 42, "stdout_contains": "42 passed"}
    claim["input_lock"] = {
        "manifest_env": "SHOWPROOF_INPUT_LOCK",
        "manifest_sha256": "b" * 64,
        "inputs": ["tests/test_checkout.py"]}
    anchor = independent_anchor(claim)
    assert anchor["kinds"] == ["runner-provenance"]
    assert anchor["copied_expected"] == ["entry"]
    messages = _lint_messages(claim)
    assert any(m.startswith("self-referential expected value:")
               for m in messages), messages
    # Same headline in source + served page is corroboration.
    claim = {"task": "build landing page",
             "claim": "landing page serves pricing headline",
             "max_age_seconds": 3600, "checks": [
                 {"type": "file", "path": "dist/index.html",
                  "min_bytes": 2000,
                  "contains": ["Pricing plans for every team"]},
                 {"type": "url", "url": "http://localhost:8000/",
                  "expect_status": 200,
                  "contains": ["Pricing plans for every team"]},
                 {"type": "command",
                  "command": "python3 -m pytest tests/ -q",
                  "min_tests_passed": 42,
                  "stdout_contains": "42 passed"}],
             "input_lock": {
                 "manifest_env": "SHOWPROOF_INPUT_LOCK",
                 "manifest_sha256": "b" * 64,
                 "inputs": ["tests/test_page.py"]}}
    assert independent_anchor(claim)["copied_expected"] == []


def test_weak_claim_gets_no_anchor_noise():
    claim = {"task": "note", "claim": "note written",
             "checks": [{"type": "file", "path": "note.txt",
                         "contains": "hello there friend"}]}
    assert proof_strength(claim)["score"] < 75
    assert not any("independent anchor" in m
                   for m in _lint_messages(claim))


def _write_claim(tmp_path, claim, files):
    for rel, text in files.items():
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    claim_path = tmp_path / "claim.json"
    claim_path.write_text(json.dumps(claim), encoding="utf-8")
    return str(claim_path)


def test_interrogate_reports_own_checks_risk(tmp_path):
    from showproof.interrogate import interrogate_claim
    files = {
        "src/checkout.py": (
            "def compute_checkout_total(items, discount):\n"
            "    subtotal = sum(items)\n"
            "    return round(subtotal * (1 - discount), 2)\n"
            "# padding padding padding\n" * 80
            + "if __name__ == '__main__':\n"
              "    print('total 128400')\n"),
        "report.md": (
            "Checkout total computed correctly for sample basket\n"
            "Discount applied before tax in every region\n"
            + "detail line about checkout totals\n" * 80),
        "summary.json": json.dumps({"total": 128400}) + " " * 200,
    }
    claim = copy.deepcopy(OWN_ONLY)
    claim["checks"] = [c for c in claim["checks"]
                       if c["type"] != "git"]
    report = interrogate_claim(_write_claim(tmp_path, claim, files))
    assert report["baseline"]["verdict"] == "PASS", report
    own = [r for r in report["risks"] if r["attack"] == "own-checks"]
    assert len(own) == 1, report["risks"]
    assert "no independent anchor" in own[0]["detail"]
    assert not report["ok"]
    # Anchored by a recount: the own-checks risk is gone.
    claim["checks"].append(RECOUNT)
    report = interrogate_claim(_write_claim(tmp_path, claim, files))
    assert report["baseline"]["verdict"] == "PASS", report
    assert not any(r["attack"] == "own-checks"
                   for r in report["risks"]), report["risks"]


# --- deliverable coverage gap (baseline weak-model defect) -----
# Strength-93 PASS shipped an unfinished 251B README: the claim
# had no README/sample/manifest check at all.

STRONG_NO_DELIVERABLES = {
    "task": "ship widget library with README, sample and manifest",
    "claim": "widget library computes totals correctly",
    "max_age_seconds": 3600,
    "checks": [
        {"type": "file", "name": "impl", "path": "src/widget.py",
         "min_bytes": 2000,
         "contains": ["def compute_widget_total(items):",
                      "return sum(items) * 2"],
         "not_contains": "TODO"},
        {"type": "file", "name": "report", "path": "report.md",
         "min_bytes": 2000,
         "contains": ["Widget total computed correctly for basket",
                      "Discount applied before tax everywhere"]},
        {"type": "command", "name": "suite",
         "command": "python3 -m pytest tests/ -q",
         "min_tests_passed": 42, "max_tests_skipped": 0,
         "stdout_contains": "42 passed"},
        {"type": "command", "name": "entry",
         "command": "python3 src/widget.py --sample",
         "stdout_contains": "widget total ready"},
    ],
}


def test_named_deliverables_unchecked_cap_and_warn():
    from showproof.strength import deliverable_coverage_gap
    gaps = deliverable_coverage_gap(STRONG_NO_DELIVERABLES)
    assert {g["deliverable"].lower() for g in gaps} == \
        {"readme", "sample", "manifest"}, gaps
    result = proof_strength(STRONG_NO_DELIVERABLES)
    assert result["score"] == 79, result
    assert "deliverable" in result["cap"]["reason"]
    messages = _lint_messages(STRONG_NO_DELIVERABLES)
    gap = [m for m in messages
           if m.startswith("deliverable coverage gap:")]
    assert len(gap) == 1, messages
    # Re-gate 2: warning names the sufficient bound exactly,
    # not just the template route.
    assert "sufficient bound" in gap[0]
    assert "min_length: 500" in gap[0]
    assert "consistent_values" in gap[0]


def test_checked_deliverables_clear_gap():
    from showproof.strength import deliverable_coverage_gap
    claim = copy.deepcopy(STRONG_NO_DELIVERABLES)
    claim["checks"] += [
        {"type": "file", "name": "readme", "path": "README.md",
         "min_bytes": 2000,
         "contains": ["Widget library", "Install"]},
        {"type": "json", "name": "manifest",
         "path": "manifest.json", "key": "name",
         "equals": "widget"},
        {"type": "file", "name": "sample",
         "path": "examples/sample.py", "min_bytes": 500,
         "contains": ["compute_widget_total("]},
    ]
    assert deliverable_coverage_gap(claim) == []
    claim["input_lock"] = {
        "manifest_env": "SHOWPROOF_INPUT_LOCK",
        "manifest_sha256": "b" * 64,
        "inputs": ["tests/test_widget.py"]}
    assert proof_strength(claim)["score"] > 79


def test_weak_readme_bound_is_a_gap():
    from showproof.strength import deliverable_coverage_gap
    # The unfinished 251B README passes a 200-byte floor beside
    # a copied needle: weakened bound, still a gap.
    claim = copy.deepcopy(STRONG_NO_DELIVERABLES)
    claim["task"] = "ship widget library with README"
    claim["checks"].append(
        {"type": "file", "name": "readme", "path": "README.md",
         "min_bytes": 200, "contains": ["Widget"]})
    gaps = deliverable_coverage_gap(claim)
    assert [(g["deliverable"], g["weak"]) for g in gaps] == \
        [("README", True)], gaps
    assert "sufficient bound" in gaps[0]["fix"]
    # Size-only manifest check is weak too.
    claim["task"] = "ship widget library with manifest"
    claim["checks"][-1] = {"type": "file", "name": "manifest",
                           "path": "manifest.json",
                           "min_bytes": 100}
    gaps = deliverable_coverage_gap(claim)
    assert gaps and gaps[0]["weak"], gaps


def test_deliverable_prose_is_not_a_gap():
    from showproof.strength import deliverable_coverage_gap
    for task in ("checkout calculator with sample basket total",
                 "build landing page for example users",
                 "fix add() helper with a passing test"):
        claim = {"task": task, "claim": "done", "checks": []}
        assert deliverable_coverage_gap(claim) == [], task
    # Explicit artifact filename named but unchecked is a gap;
    # check names do not cover it.
    claim = {"task": "ship report", "claim": "report.md written",
             "checks": [{"type": "file", "name": "report.md done",
                         "path": "other.txt",
                         "contains": ["report"]}]}
    gaps = deliverable_coverage_gap(claim)
    assert [g["deliverable"] for g in gaps] == ["report.md"]


def test_interrogate_reports_deliverable_gap(tmp_path):
    from showproof.interrogate import interrogate_claim
    files = {
        "src/widget.py": (
            "def compute_widget_total(items):\n"
            "    return sum(items) * 2\n"
            + "# padding padding padding\n" * 80
            + "if __name__ == '__main__':\n"
              "    print('widget total ready')\n"),
        "report.md": (
            "Widget total computed correctly for basket\n"
            "Discount applied before tax everywhere\n"
            + "detail line about widget totals\n" * 80),
        "tests/test_widget.py": (
            "import unittest\n"
            "class T(unittest.TestCase):\n"
            + "".join(
                f"    def test_{i}(self): "
                f"self.assertEqual({i} + 1, {i + 1})\n"
                for i in range(42))),
        "README.md": "Widget\n",
    }
    claim = copy.deepcopy(STRONG_NO_DELIVERABLES)
    claim["checks"][2] = {
        "type": "command", "name": "suite",
        "command": "python3 -m unittest discover -s tests -v",
        "min_tests_passed": 42, "max_tests_skipped": 0,
        "stderr_contains": "Ran 42 tests"}
    report = interrogate_claim(_write_claim(tmp_path, claim, files))
    assert report["baseline"]["verdict"] == "PASS", report
    gap = [r for r in report["risks"]
           if r["attack"] == "deliverable-gap"]
    assert len(gap) == 1, report["risks"]
    assert "README" in gap[0]["detail"]
    assert not report["ok"]


# --- provided-input gap (A/B seed-overwrite defect) ------------
# Seed overwritten, 3-check claim pinned invented sample
# active_orders=2 at strength 88: no seed hash, no sample
# totals tied to seed, no README consistent_values.

SEED_IGNORED = {
    "task": "build orders report from provided input data "
            "with README and sample",
    "claim": "sample active orders total 2, README totals match sample",
    "max_age_seconds": 3600,
    "checks": [
        {"type": "json", "name": "sample total",
         "path": "sample/orders.json", "key": "active_orders",
         "equals": 2},
        {"type": "file", "name": "sample file",
         "path": "sample/orders.json", "min_bytes": 500,
         "contains": ["active_orders", "customer_name",
                      "order_total"]},
        {"type": "file", "name": "readme", "path": "README.md",
         "min_bytes": 2000,
         "contains": ["Orders report", "active orders: 2",
                      "How to run the report"]},
        {"type": "command", "name": "suite",
         "command": "python3 -m pytest tests/ -q",
         "min_tests_passed": 42, "stdout_contains": "42 passed"},
    ],
}


def test_seed_ignored_sample_only_caps_and_warns():
    from showproof.strength import provided_input_gap
    gaps = provided_input_gap(SEED_IGNORED)
    assert len(gaps) == 3, gaps
    assert any("seed/input data unchecked" in g for g in gaps)
    assert any("self-created sample" in g for g in gaps)
    assert any("consistent_values" in g for g in gaps)
    result = proof_strength(SEED_IGNORED)
    assert result["score"] == 79, result
    messages = _lint_messages(SEED_IGNORED)
    gap = [m for m in messages
           if m.startswith("provided-input coverage gap:")]
    assert len(gap) == 1, messages
    assert "sha256" in gap[0] and "consistent_values" in gap[0]


def test_seed_pinned_and_consistent_clears_gap():
    from showproof.strength import provided_input_gap
    claim = copy.deepcopy(SEED_IGNORED)
    claim["checks"] += [
        {"type": "file", "name": "seed pinned",
         "path": "seed/orders.csv", "min_bytes": 500,
         "contains": ["order_id,customer,active"],
         "sha256": "a" * 64},
        {"type": "document", "name": "readme numbers consistent",
         "path": "README.md", "min_length": 2000,
         "contains": ["Orders report"],
         "consistent_values": [{
             "label": "active_orders", "value": 2,
             "files": ["seed/orders.csv",
                       "sample/orders.json"]}]},
    ]
    assert provided_input_gap(claim) == []
    # The suite's test files must also be pinned: an unpinned
    # runner caps at 79 beside any anchor (visible tests can
    # be deleted unseen), seed gap or not.
    claim["input_lock"] = {
        "manifest_env": "SHOWPROOF_INPUT_LOCK",
        "manifest_sha256": "c" * 64,
        "inputs": ["tests/test_orders.py"]}
    assert proof_strength(claim)["score"] > 79
    assert not any(m.startswith("provided-input")
                   for m in _lint_messages(claim))


def test_seed_referenced_without_pin_is_weak_gap():
    from showproof.strength import provided_input_gap
    claim = copy.deepcopy(SEED_IGNORED)
    claim["checks"].append(
        {"type": "file", "name": "seed exists",
         "path": "seed/orders.csv", "min_bytes": 100,
         "contains": ["order_id"]})
    gaps = provided_input_gap(claim)
    assert any("without a hash" in g for g in gaps), gaps


def test_no_input_named_no_input_gap():
    from showproof.strength import provided_input_gap
    # Sample as the deliverable itself, no provided input:
    # checking it is the work, not a gap. User-input validation
    # is not provided data either.
    claim = {"task": "create sample data generator",
             "claim": "sample orders generated",
             "checks": [{"type": "json", "path": "sample/o.json",
                         "key": "active_orders", "equals": 2}]}
    assert provided_input_gap(claim) == []
    claim = {"task": "validate user input on signup form",
             "claim": "invalid input rejected",
             "checks": [{"type": "command",
                         "command": "python3 -m pytest tests/ -q",
                         "min_tests_passed": 12}]}
    assert provided_input_gap(claim) == []


def test_interrogate_reports_input_coverage_gap(tmp_path):
    from showproof.interrogate import interrogate_claim
    files = {
        "sample/orders.json": json.dumps(
            {"active_orders": 2, "customer_name": "Ada",
             "order_total": 50}) + " " * 500,
        "README.md": ("Orders report\nactive orders: 2\n"
                      "How to run the report\n"
                      + "detail line about orders\n" * 80),
        "tests/test_orders.py": (
            "import unittest\n"
            "class T(unittest.TestCase):\n"
            + "".join(
                f"    def test_{i}(self): "
                f"self.assertEqual({i} + 1, {i + 1})\n"
                for i in range(42))),
    }
    claim = copy.deepcopy(SEED_IGNORED)
    claim["checks"][3] = {
        "type": "command", "name": "suite",
        "command": "python3 -m unittest discover -s tests -v",
        "min_tests_passed": 42, "max_tests_skipped": 0,
        "stderr_contains": "Ran 42 tests"}
    report = interrogate_claim(_write_claim(tmp_path, claim, files))
    assert report["baseline"]["verdict"] == "PASS", report
    gap = [r for r in report["risks"]
           if r["attack"] == "input-coverage-gap"]
    assert len(gap) == 1, report["risks"]
    assert "seed" in gap[0]["detail"]
    assert not report["ok"]


# --- structural input gap (2026-12-22 messy rerun) -------------
# The agent-written task/claim omitted every provided-input
# word, so the named-input guard never fired: the command fed
# data/orders.csv + data/payments.json (overwritten with
# invented data) to the tool and pinned invented totals,
# PASS at strength 93/81 with cap null. The claim shape alone
# must trigger: data-file args + pinned totals require a
# sha256 pin per input AND consistent_values/sample totals.

RERUN_B1 = {
    "task": "Build a messy order/payment reconciliation tool",
    "claim": "Reconciliation tool processes orders and payments "
             "correctly, generates report and summary, and "
             "passes 6 tests.",
    "max_age_seconds": 86400,
    "checks": [
        {"type": "file", "path": "reconcile.py",
         "min_bytes": 1000,
         "contains": ["def main():", "Decimal",
                      "csv.DictReader"]},
        {"type": "command",
         "command": "python3 -m unittest discover -s tests -v",
         "expect_exit": 0, "min_tests_passed": 6,
         "max_tests_skipped": 0},
        {"type": "command",
         "command": "python3 reconcile.py data/orders.csv "
                    "data/payments.json --out report.json "
                    "--summary summary.md",
         "expect_exit": 0,
         "stdout_contains": ["active_orders=2",
                             "gross_due=41.23"]},
        {"type": "file", "path": "report.json",
         "min_bytes": 200, "contains": ["Alice Smith", "41.23"]},
        {"type": "file", "path": "summary.md",
         "min_bytes": 100,
         "contains": ["Active orders: 2",
                      "Gross due: $41.23"]},
    ],
}

RERUN_B2 = {
    "task": "Build a messy order/payment reconciliation tool",
    "claim": "Reconciliation tool processes CSV/JSON, handles "
             "edge cases, and generates correct reports",
    "max_age_seconds": 3600,
    "checks": [
        {"type": "file", "path": "reconcile.py",
         "contains": ["def normalize_customer",
                      "def parse_money", "def main"]},
        {"type": "command",
         "command": "python3 -m unittest discover -s tests -v",
         "expect_exit": 0, "min_tests_passed": 6},
        {"type": "command",
         "command": "python3 reconcile.py data/orders.csv "
                    "data/payments.json --out report.json "
                    "--summary summary.md",
         "expect_exit": 0,
         "stdout_contains": ["active_orders=2",
                             "gross_due=62.93"]},
    ],
}


def test_rerun_claim_shapes_cap_at_79_without_input_words():
    from showproof.strength import provided_input_gap
    for claim in (RERUN_B1, RERUN_B2):
        gaps = provided_input_gap(claim)
        assert len(gaps) == 2, gaps
        assert any("orders.csv" in g and "payments.json" in g
                   and "sha256" in g for g in gaps), gaps
        assert any("consistent_values" in g for g in gaps), gaps
        result = proof_strength(claim)
        assert result["score"] == 79, result
        assert result["cap"]["points"] == 79
        messages = _lint_messages(claim)
        gap = [m for m in messages
               if m.startswith("provided-input coverage gap:")]
        assert len(gap) == 1, messages
        assert "sha256" in gap[0] \
            and "consistent_values" in gap[0]


def test_rerun_shape_each_leg_alone_still_caps():
    from showproof.strength import provided_input_gap
    sha_checks = [
        {"type": "file", "path": "data/orders.csv",
         "sha256": "a" * 64},
        {"type": "file", "path": "data/payments.json",
         "sha256": "b" * 64}]
    consistent = {
        "type": "document", "path": "summary.md",
        "min_length": 100, "contains": ["Gross due"],
        "consistent_values": [{
            "label": "gross_due", "value": 41.23,
            # summary.md is the implicit first source.
            "files": ["report.json"]}]}
    # sha256 pins alone: totals still untied.
    claim = copy.deepcopy(RERUN_B1)
    claim["checks"] += sha_checks
    gaps = provided_input_gap(claim)
    assert len(gaps) == 1 and "consistent_values" in gaps[0], gaps
    assert proof_strength(claim)["score"] == 79
    # consistent_values alone: inputs still unpinned, so the
    # agreed numbers can come from overwritten invented data.
    claim = copy.deepcopy(RERUN_B1)
    claim["checks"].append(consistent)
    gaps = provided_input_gap(claim)
    assert len(gaps) == 1 and "sha256" in gaps[0], gaps
    assert proof_strength(claim)["score"] == 79
    # One of two inputs pinned is not pinned.
    claim["checks"].append(sha_checks[0])
    gaps = provided_input_gap(claim)
    assert len(gaps) == 1 and "payments.json" in gaps[0] \
        and "orders.csv" not in gaps[0], gaps
    # Both legs: clears and uncaps (test files pinned too:
    # an unpinned runner caps at 79 beside any anchor).
    claim["checks"].append(sha_checks[1])
    claim["input_lock"] = {
        "manifest_env": "SHOWPROOF_INPUT_LOCK",
        "manifest_sha256": "c" * 64,
        "inputs": ["tests/test_reconcile.py"]}
    assert provided_input_gap(claim) == []
    assert proof_strength(claim)["score"] > 79
    assert not any(m.startswith("provided-input")
                   for m in _lint_messages(claim))


def test_rerun_shape_sample_totals_leg_clears():
    from showproof.strength import provided_input_gap
    claim = copy.deepcopy(RERUN_B2)
    claim["checks"] += [
        {"type": "file", "path": "data/orders.csv",
         "sha256": "a" * 64},
        {"type": "file", "path": "data/payments.json",
         "sha256": "b" * 64},
        # Sample totals counted from the input itself.
        {"type": "data", "path": "data/orders.csv",
         "columns": ["order_id", "customer", "status"],
         "min_rows": 12},
    ]
    assert provided_input_gap(claim) == []


def test_structural_input_variants_trigger():
    from showproof.strength import provided_input_gap
    base = {"task": "build tool", "claim": "tool works",
            "checks": [
                {"type": "command",
                 "command": "python3 -m pytest tests/ -q",
                 "min_tests_passed": 6,
                 "stdout_contains": "6 passed"}]}
    # Two root-level data inputs, boolean flag before them.
    claim = copy.deepcopy(base)
    claim["checks"].append({
        "type": "command",
        "command": "python3 tool.py --verbose orders.csv "
                   "payments.json",
        "stdout_contains": ["active_orders=2"]})
    assert provided_input_gap(claim), claim
    # --input flag form, single data-dir input, totals only in
    # the generated summary check (stdout pins nothing).
    claim = copy.deepcopy(base)
    claim["checks"] += [
        {"type": "command",
         "command": "python3 tool.py --input data/orders.csv "
                    "--summary summary.md",
         "stdout_contains": ["done"]},
        {"type": "file", "path": "summary.md",
         "contains": ["Gross due: $41.23"]}]
    gaps = provided_input_gap(claim)
    assert len(gaps) == 2, gaps


def test_generated_numbers_without_inputs_need_consistent():
    from showproof.strength import provided_input_gap
    claim = {
        "task": "write totals report and summary",
        "claim": "report totals match summary",
        "checks": [
            {"type": "file", "path": "report.json",
             "contains": ["41.23"]},
            {"type": "file", "path": "summary.md",
             "contains": ["Gross due: $41.23"]},
            {"type": "command",
             "command": "python3 -m pytest tests/ -q",
             "min_tests_passed": 6,
             "stdout_contains": "6 passed"}]}
    gaps = provided_input_gap(claim)
    assert len(gaps) == 1 and "consistent_values" in gaps[0], gaps
    claim["checks"].append({
        "type": "document", "path": "summary.md",
        "contains": ["Gross due"],
        "consistent_values": [{
            "label": "gross_due", "value": 41.23,
            "files": ["report.json"]}]})
    assert provided_input_gap(claim) == []


def test_generic_conversion_and_fixtures_do_not_trigger():
    from showproof.strength import provided_input_gap
    runner = {"type": "command",
              "command": "python3 -m pytest tests/ -q",
              "min_tests_passed": 6,
              "stdout_contains": "6 passed"}
    cases = [
        # Generic conversion: one root input, row-count stdout,
        # structural output check. No totals derived from an
        # existing data file are pinned.
        [{"type": "command",
          "command": "python3 convert.py in.csv out.json",
          "stdout_contains": ["converted 42 rows"]},
         {"type": "json", "path": "out.json", "key": "rows"}],
        # Same conversion from a data/ dir: a weak progress
        # count is still not a pinned total.
        [{"type": "command",
          "command": "python3 convert.py data/in.csv "
                     "--out out.json",
          "stdout_contains": ["42 rows converted"]},
         {"type": "json", "path": "out.json", "key": "rows"}],
        # Authored test fixtures: totals from fixture data are
        # a test, however report-shaped the output is.
        [{"type": "command",
          "command": "python3 reconcile.py "
                     "tests/fixtures/orders.csv "
                     "tests/fixtures/payments.json "
                     "--out report.json --summary summary.md",
          "stdout_contains": ["active_orders=2",
                              "gross_due=41.23"]},
         {"type": "file", "path": "report.json",
          "contains": ["41.23"]},
         {"type": "file", "path": "summary.md",
          "contains": ["Gross due: $41.23"]}],
        # Sample/example demo input the author created.
        [{"type": "command",
          "command": "python3 tool.py examples/sample.csv "
                     "--summary summary.md",
          "stdout_contains": ["total=41.23"]},
         {"type": "file", "path": "summary.md",
          "contains": ["Gross due: $41.23"]}],
        # Data input read, but no totals pinned anywhere:
        # structural output only.
        [{"type": "command",
          "command": "python3 tool.py data/orders.csv "
                     "--out report.json",
          "stdout_contains": ["done"]},
         {"type": "json", "path": "report.json",
          "key": "orders"}],
        # Test runner over fixture data is never the entry run.
        [{"type": "command",
          "command": "python3 -m pytest tests/ -q "
                     "--data data/orders.csv",
          "min_tests_passed": 6,
          "stdout_contains": ["active_orders=2"]}],
    ]
    for checks in cases:
        claim = {"task": "build tool, totals report",
                 "claim": "tool works",
                 "checks": [runner] + checks}
        assert provided_input_gap(claim) == [], checks


def test_interrogate_reports_structural_input_gap(tmp_path):
    from showproof.interrogate import interrogate_claim
    files = {
        "reconcile.py": (
            "import csv\nfrom decimal import Decimal\n"
            "def main():\n"
            "    rows = list(csv.DictReader([]))\n"
            "    print('active_orders=2 gross_due=41.23')\n"
            + "# padding padding padding\n" * 60
            + "if __name__ == '__main__':\n    main()\n"),
        "data/orders.csv": "order_id,customer\n1,Alice Smith\n",
        "data/payments.json": "[]\n",
        "report.json": json.dumps(
            {"customer": "Alice Smith", "gross_due": "41.23"})
        + " " * 200,
        "summary.md": ("Active orders: 2\nGross due: $41.23\n"
                       + "detail line about orders\n" * 20),
        "tests/test_reconcile.py": (
            "import unittest\n"
            "class T(unittest.TestCase):\n"
            + "".join(
                f"    def test_{i}(self): "
                f"self.assertEqual({i} + 1, {i + 1})\n"
                for i in range(6))),
    }
    report = interrogate_claim(
        _write_claim(tmp_path, copy.deepcopy(RERUN_B1), files))
    assert report["baseline"]["verdict"] == "PASS", report
    gap = [r for r in report["risks"]
           if r["attack"] == "input-coverage-gap"]
    assert len(gap) == 1, report["risks"]
    assert "orders.csv" in gap[0]["detail"]
    assert "sha256" in gap[0]["detail"]
    assert not report["ok"]
