"""Document completeness: sections in order, title, min_words,
no_placeholders (code exemption opt-in), tables non-empty.

The majority deliverable is a written document; contains alone
passes a stub with TODOs and an empty table.
"""
import json
import os
import sys

import pytest

ROOT = os.path.join(os.path.dirname(__file__), "..")
sys.path.insert(0, os.path.join(ROOT, "src"))

from showproof.checks import run_checks  # noqa: E402
from showproof.claim import ClaimError, parse_claim  # noqa: E402
from showproof.explain import explain_claim, lint_claim  # noqa: E402
from showproof.strength import proof_strength  # noqa: E402

REPORT = """# Q4 Revenue Report

## Summary
Revenue grew strongly this quarter across all regions and
product lines, beating the forecast the board approved.

## Results
| Region | Revenue |
|---|---|
| North | 120 |
| South | 98 |

## Risks
Supply chain delays remain the main risk for next quarter
planning and hiring across every operating region.
"""

FULL = {"sections": ["Summary", "Results", "Risks"],
        "title": "Q4 Revenue Report", "min_words": 30,
        "no_placeholders": True, "min_tables": 1,
        "tables_non_empty": True}


def _run(tmp_path, body, check, ctype="document"):
    (tmp_path / "report.md").write_text(body, encoding="utf-8")
    claim = parse_claim({"task": "report", "checks": [
        {"type": ctype, "path": "report.md", **check}]})
    claim.base_dir = str(tmp_path)
    results = run_checks(claim)
    return results[0]


def test_complete_document_passes(tmp_path):
    result = _run(tmp_path, REPORT, FULL)
    assert result.passed, result
    ev = result.evidence
    assert ev["sections_found"] == FULL["sections"]
    assert ev["title_found"] == "Q4 Revenue Report"
    assert ev["word_count"] >= 30
    assert ev["placeholders_found"] == []
    assert ev["tables_found"] == 1
    assert ev["table_data_rows"] == [2]


def test_complete_text_check_passes(tmp_path):
    result = _run(tmp_path, REPORT, FULL, ctype="text")
    assert result.passed, result


def test_missing_and_out_of_order_sections_fail(tmp_path):
    result = _run(tmp_path, REPORT,
                  {"sections": ["Risks", "Summary"]})
    assert not result.passed
    assert any("Summary" in f and "order" in f
               for f in result.failures)
    result = _run(tmp_path, REPORT, {"sections": ["Appendix"]})
    assert not result.passed
    assert any("Appendix" in f for f in result.failures)


def test_numbered_plain_headings_match(tmp_path):
    body = ("Quarterly Report\n\n1. Summary\n"
            "Words here to make a real opening section body.\n\n"
            "2) Risks\nMore real words about the risks ahead.\n")
    result = _run(tmp_path, body,
                  {"sections": ["Summary", "Risks"],
                   "require_title": True}, ctype="text")
    assert result.passed, result


def test_placeholders_fail_each_kind(tmp_path):
    for bad in ("TODO: finish", "TBD", "FIXME later",
                "REPLACE_ME", "Lorem ipsum dolor", "XXX",
                "[insert date here]", "T\u041eDO hidden"):
        result = _run(tmp_path, REPORT + "\n" + bad + "\n",
                      {"no_placeholders": True})
        assert not result.passed, bad
        assert result.evidence["placeholders_found"], bad


def test_placeholder_in_code_strict_by_default(tmp_path):
    body = REPORT + "\n```\nTODO example\n```\nUse `TBD`.\n"
    strict = _run(tmp_path, body, {"no_placeholders": True})
    assert not strict.passed
    exempt = _run(tmp_path, body,
                  {"no_placeholders": True,
                   "allow_placeholders_in_code": True})
    assert exempt.passed, exempt
    # Exemption never covers prose placeholders.
    prose = _run(tmp_path, body + "\nTODO in prose\n",
                 {"no_placeholders": True,
                  "allow_placeholders_in_code": True})
    assert not prose.passed


def test_title_and_min_words_fail(tmp_path):
    result = _run(tmp_path, REPORT, {"title": "Other Title"})
    assert not result.passed
    assert any("title is" in f for f in result.failures)
    result = _run(tmp_path, "# T\n\nshort body\n",
                  {"min_words": 100})
    assert not result.passed
    assert result.evidence["word_count"] < 100
    # Code padding does not count as words.
    padded = "# T\n\n```\n" + "word " * 200 + "\n```\n"
    result = _run(tmp_path, padded, {"min_words": 50})
    assert not result.passed


def test_empty_table_fails(tmp_path):
    body = REPORT.replace("| North | 120 |\n| South | 98 |\n",
                          "")
    result = _run(tmp_path, body, {"tables_non_empty": True})
    assert not result.passed
    assert any("empty table" in f for f in result.failures)
    result = _run(tmp_path, REPORT, {"min_tables": 2})
    assert not result.passed
    # Tab-separated table (extracted DOCX/PDF shape) counts.
    tsv = "# T\n\nRegion\tRevenue\nNorth\t120\n"
    result = _run(tmp_path, tsv,
                  {"min_tables": 1, "tables_non_empty": True})
    assert result.passed, result


def test_claim_validation_rejects_trivial_shapes():
    for check in ({"sections": []},
                  {"sections": "Summary"},
                  {"title": "  "},
                  {"require_title": False},
                  {"no_placeholders": False},
                  {"min_words": 0},
                  {"min_tables": True},
                  {"allow_placeholders_in_code": True}):
        with pytest.raises(ClaimError):
            parse_claim({"task": "r", "checks": [
                {"type": "document", "path": "r.md", **check}]})


def test_strength_explain_lint():
    bare = parse_claim({"task": "report", "checks": [
        {"type": "document", "path": "report.md",
         "contains": "Summary"}]})
    full = parse_claim({"task": "report", "checks": [
        {"type": "document", "path": "report.md", **FULL}]})
    assert proof_strength(full)["score"] > \
        proof_strength(bare)["score"]
    text = json.dumps(explain_claim(full))
    for needle in ("in that order", "no placeholders remain",
                   "words outside code", "data row"):
        assert needle in text
    warnings = json.dumps(lint_claim(full))
    assert "no_placeholders" not in warnings.split(
        "without")[-1] or "without" not in warnings
    weak = parse_claim({"task": "report", "checks": [
        {"type": "document", "path": "report.md",
         "sections": ["Summary"], "min_words": 10}]})
    weak_warnings = json.dumps(lint_claim(weak))
    assert "stock headings" in weak_warnings
    assert "no_placeholders" in weak_warnings
    assert "min_words is 10" in weak_warnings
