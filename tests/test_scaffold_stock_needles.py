"""init --from: stock-heading needles must not crowd out content.

A report shaped like real reports -- "# Introduction",
"# Executive Summary", "# Table of Contents" over distinctive
body sentences -- scaffolded a claim pinning only the three
stock headings. Lint warned three times (stock document
needles, size/shape beside only stock needles, size-only file
check beside the size floor/recount) while strength still
scored it 63/moderate: a warned shape the tool generated
itself. Stock needles now defer behind distinctive lines and
only fill a spare slot beside one; a stock-only document or
generic text file is refused like a trivial-only one instead
of emitting the warned claim. The scaffolded single-artifact
claim still scores 72-75 on these small fixtures, so lint's
under-80 final-gate warning is a true positive (the generic
fixture task also earns the claim-coverage warning) and the
only warnings allowed below: no stock/generic-needle warning may
ride along, and silencing the gate warning by stacking
duplicate checks on one artifact would be score padding.

Run: pytest tests/test_scaffold_stock_needles.py
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.checks import run_checks
from showproof.claim import parse_claim
from showproof.explain import lint_claim
from showproof.scaffold import (
    ScaffoldError, _document_needles, scaffold_from_artifact)
from showproof.strength import proof_strength

STOCK = ["Introduction", "Executive Summary", "Table of Contents"]
BODY = [
    "The harbour ledger reconciles 417 crates against the "
    "winter tide tables.",
    "Quayside cranes moved every crate before the dawn ferry "
    "departed north.",
    "Appendix notes record the brass key rotation for the "
    "lighthouse store.",
]
REPORT = "".join(
    f"# {heading}\n\n{sentence}\n\n"
    for heading, sentence in zip(STOCK, BODY))


def _scaffold(tmp_path, name, text):
    (tmp_path / name).write_text(text)
    return scaffold_from_artifact(
        str(tmp_path / name), claim_path=str(tmp_path / "c.json"),
        task="prove the artifact was produced as claimed")


def _lint(claim_dict, tmp_path):
    claim = parse_claim(claim_dict)
    claim.base_dir = str(tmp_path)
    return lint_claim(claim)


def _assert_only_under_80_warning(claim_dict, tmp_path):
    # Only honest warnings: the under-80 gate warning, plus
    # the claim-coverage warning (the fixture task is generic
    # -- "prove the artifact was produced" -- so its key terms
    # rightly do not appear in the body needles). A
    # stock/generic-needle (or any other) warning here is the
    # regression this file exists to pin shut.
    warnings = _lint(claim_dict, tmp_path)
    messages = [w["message"] for w in warnings]
    assert any("--min-strength 80" in m for m in messages), warnings
    assert all("--min-strength 80" in m
               or "do not mention the claimed work" in m
               for m in messages), warnings
    assert 70 <= proof_strength(claim_dict)["score"] < 80


def _passed(claim_dict, tmp_path):
    claim = parse_claim(claim_dict)
    claim.base_dir = str(tmp_path)
    return all(result.passed for result in run_checks(claim))


def test_stock_headings_do_not_crowd_out_body(tmp_path):
    claim = _scaffold(tmp_path, "report.md", REPORT)
    needles = claim["checks"][0]["contains"]
    assert needles == BODY
    _assert_only_under_80_warning(claim, tmp_path)
    assert _passed(claim, tmp_path)
    assert proof_strength(claim)["score"] > 63


def test_stock_headings_generic_text_lint_clean(tmp_path):
    claim = _scaffold(
        tmp_path, "notes.log",
        "".join(f"# {heading}\n" for heading in STOCK)
        + BODY[0] + "\n")
    text_check = next(c for c in claim["checks"]
                      if c["type"] == "text")
    assert text_check["contains"][0] == BODY[0]
    _assert_only_under_80_warning(claim, tmp_path)
    assert _passed(claim, tmp_path)


def test_stock_headings_fill_only_beside_distinctive(tmp_path):
    claim = _scaffold(
        tmp_path, "report.md",
        "# Introduction\n\n# Executive Summary\n\n"
        + BODY[0] + "\n")
    needles = claim["checks"][0]["contains"]
    assert needles[0] == BODY[0]
    assert set(needles[1:]) <= set(STOCK)
    _assert_only_under_80_warning(claim, tmp_path)
    assert _passed(claim, tmp_path)


@pytest.mark.parametrize("name", ["report.md", "notes.xyz"])
def test_stock_only_refused_not_warned(tmp_path, name):
    with pytest.raises(ScaffoldError, match="stock|distinctive"):
        _scaffold(
            tmp_path, name,
            "".join(f"# {heading}\n\n" for heading in STOCK)
            + "short line\nanother one\n")


def test_stock_only_html_refused(tmp_path):
    with pytest.raises(ScaffoldError, match="distinctive"):
        _scaffold(
            tmp_path, "page.html",
            "<html><body><h1>Introduction</h1>"
            "<p>Executive Summary</p>"
            "<p>Table of Contents</p></body></html>\n")


def test_document_needles_stock_only_is_empty():
    assert _document_needles(
        "# Introduction\n# Executive Summary\n"
        "# Table of Contents\n") == []


def test_distinctive_heading_still_first(tmp_path):
    claim = _scaffold(
        tmp_path, "report.md",
        "# Quarterly Harbour Rendering Report\n\n"
        "# Introduction\n\n" + BODY[0] + "\n\n" + BODY[1] + "\n")
    needles = claim["checks"][0]["contains"]
    assert needles[0] == "Quarterly Harbour Rendering Report"
    _assert_only_under_80_warning(claim, tmp_path)
    assert _passed(claim, tmp_path)


def test_placeholder_and_secret_stock_filler_never_pinned(tmp_path):
    # Both filler candidates score as stock (<= 1.0 points), so
    # their placeholder/secret verdicts run at fill time; neither
    # may ride into the claim beside the distinctive needle.
    claim = _scaffold(
        tmp_path, "report.md",
        "# REPLACE_ME_HEADING\n\n"
        "# Introduction password=hunter2secret\n\n"
        + BODY[0] + "\n")
    needles = claim["checks"][0]["contains"]
    assert needles == [BODY[0]]
    # No _passed: the placeholder gate correctly FAILs this
    # artifact until the placeholder heading is filled in.
