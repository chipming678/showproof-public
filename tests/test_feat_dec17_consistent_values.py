"""Numbers-consistency on the document check (feat2/dec17-2).

consistent_values proves the same named value agrees across the
document and other files (report vs README vs site copy), with
formatting variants ($1,000 vs 1000) counting as agreement and
missing/ambiguous/differing values FAILing with evidence.
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.checks import run_check  # noqa: E402
from showproof.claim import ClaimError, parse_claim  # noqa: E402
from showproof.explain import explain_text, lint_claim  # noqa: E402
from showproof.strength import proof_strength  # noqa: E402


def _write(tmp_path, name, text):
    path = tmp_path / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return name


def _check(tmp_path, entries, primary="report.md"):
    return run_check(
        {"type": "document", "path": primary,
         "consistent_values": entries},
        base_dir=str(tmp_path))


def test_agreement_across_formatting_variants(tmp_path):
    _write(tmp_path, "report.md", "# Report\nPrice: $1,000\n")
    _write(tmp_path, "README.md", "Price: 1000.00 for the plan.\n")
    _write(tmp_path, "site.html", "<p>Price $1 000</p>\n")
    result = _check(tmp_path, [{
        "label": "Price", "files": ["README.md", "site.html"],
        "value": 1000}])
    assert result.passed, result.failures
    record = result.evidence["consistent_values"][0]
    assert record["normalized"] == "1000"
    assert record["values"]["report.md"] == "1,000"
    assert record["sources"] == 3


def test_mismatch_fails_with_each_files_value(tmp_path):
    _write(tmp_path, "report.md", "Total users: 1,250\n")
    _write(tmp_path, "README.md", "Total users: 1200\n")
    result = _check(tmp_path, [{
        "label": "Total users", "files": ["README.md"]}])
    assert not result.passed
    assert any("differs across files" in f
               and "report.md=1,250" in f
               and "README.md=1200" in f
               for f in result.failures), result.failures


def test_missing_label_and_missing_file_fail(tmp_path):
    _write(tmp_path, "report.md", "Price: 10\n")
    _write(tmp_path, "README.md", "No figures here.\n")
    result = _check(tmp_path, [{
        "label": "Price", "files": ["README.md", "gone.md"]}])
    assert not result.passed
    assert any("not found in README.md" in f
               for f in result.failures), result.failures
    assert any("gone.md does not exist" in f
               for f in result.failures), result.failures


def test_ambiguous_within_one_file_fails(tmp_path):
    _write(tmp_path, "report.md", "Price: 10\nPrice: 12\n")
    _write(tmp_path, "README.md", "Price: 10\n")
    result = _check(tmp_path, [{
        "label": "Price", "files": ["README.md"]}])
    assert not result.passed
    assert any("ambiguous in report.md" in f
               for f in result.failures), result.failures


def test_pattern_extracts_date_and_version(tmp_path):
    _write(tmp_path, "report.md",
           "Released 2026-12-17 as v1.2.3 for everyone.\n")
    _write(tmp_path, "README.md",
           "Release date: 2026-12-17\nVersion 1.2.3\n")
    result = _check(tmp_path, [
        {"label": "release date", "files": ["README.md"],
         "pattern": r"(\d{4}-\d{2}-\d{2})",
         "value": "2026-12-17"},
        {"label": "version", "files": ["README.md"],
         "pattern": r"[Vv]ersion:?\s*(v?\d+\.\d+\.\d+)|as (v\d+\.\d+\.\d+)",
         "value": "1.2.3"},
    ])
    # The version pattern has two groups: rejected honestly.
    assert not result.passed
    result = _check(tmp_path, [
        {"label": "release date", "files": ["README.md"],
         "pattern": r"(\d{4}-\d{2}-\d{2})",
         "value": "2026-12-17"},
        {"label": "version", "files": ["README.md"],
         "pattern": r"(?:[Vv]ersion:?|as)\s*(v?\d+\.\d+\.\d+)",
         "value": "1.2.3"},
    ])
    assert result.passed, result.failures


def test_expected_value_pin_fails_when_all_agree_wrong(tmp_path):
    _write(tmp_path, "report.md", "Seats: 40\n")
    _write(tmp_path, "README.md", "Seats: 40\n")
    result = _check(tmp_path, [{
        "label": "Seats", "files": ["README.md"], "value": 50}])
    assert not result.passed
    assert any("want 50 everywhere" in f
               for f in result.failures), result.failures


def test_json_source_and_percent(tmp_path):
    _write(tmp_path, "report.md", "Coverage: 87.5%\n")
    _write(tmp_path, "data.json", '{"coverage": 87.50}\n')
    result = _check(tmp_path, [{
        "label": "Coverage", "files": ["data.json"]}])
    assert result.passed, result.failures


def test_claim_validation(tmp_path):
    base = {"task": "t", "checks": [{
        "type": "document", "path": "report.md",
        "consistent_values": [{
            "label": "Price", "files": ["README.md"]}]}]}
    parse_claim(base)  # honest shape loads
    for entries in (
            [], [{"label": "Price", "files": []}],
            [{"label": "Price", "files": ["README.md"],
              "pattern": r"\d+"}],
            [{"label": "Price", "files": ["README.md"],
              "value": "soon"}],
            [{"label": "Price", "files": ["report.md"]}],
            [{"label": "Price", "files": ["a.md"]},
             {"label": "price", "files": ["b.md"]}],
            [{"label": "Price", "files": ["a.md"], "bogus": 1}],
    ):
        bad = {"task": "t", "checks": [{
            "type": "document", "path": "report.md",
            "consistent_values": entries}]}
        with pytest.raises(ClaimError):
            parse_claim(bad)


def test_strength_lint_explain(tmp_path):
    claim = parse_claim({"task": "t", "checks": [{
        "type": "document", "path": "report.md",
        "consistent_values": [{
            "label": "Total", "files": ["README.md"],
            "value": 1000}]}]})
    bare = parse_claim({"task": "t", "checks": [{
        "type": "document", "path": "report.md"}]})
    assert proof_strength(claim)["score"] \
        > proof_strength(bare)["score"]
    warnings = lint_claim(claim)
    assert any("generic" in str(w) for w in warnings), warnings
    assert not any("asserts no content" in str(w)
                   for w in warnings), warnings
    text = explain_text(claim)
    assert "Total" in text and "README.md" in text
