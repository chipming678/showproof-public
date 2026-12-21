"""Table-data consistency on the document check.

Every numeric cell of the matching markdown table must agree
with its data-file row/column within the rounding stated in the
claim. Lesson: a report table showed Venus period 224.7 while
the data said 225; headline consistent_values never saw it.
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.checks import run_check  # noqa: E402
from showproof.claim import ClaimError, parse_claim  # noqa: E402
from showproof.explain import explain_text, lint_claim  # noqa: E402
from showproof.strength import proof_strength  # noqa: E402

DATA = ("name,diameter_km,orbital_period_days\n"
        "Mercury,4879,88\n"
        "Venus,12104,225\n"
        "Earth,12742,365.25\n")


def _write(tmp_path, name, text):
    path = tmp_path / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return name


def _report(rows):
    return ("# Planets\n\n"
            "| Planet | Diameter (km) | Orbital period (days) |\n"
            "|---|---|---|\n" + rows)


def _check(tmp_path, entry, report=None):
    _write(tmp_path, "data/planets.csv", DATA)
    _write(tmp_path, "report.md", report or _report(
        "| Mercury | 4,879 | 88 |\n"
        "| Venus | 12,104 | 225 |\n"
        "| Earth | 12,742 | 365.25 |\n"))
    return run_check(
        {"type": "document", "path": "report.md",
         "table_data": [entry]},
        base_dir=str(tmp_path))


def test_exact_cells_pass_auto_matched(tmp_path):
    result = _check(tmp_path, {"data": "data/planets.csv"})
    assert result.passed, result.failures
    record = result.evidence["table_data"][0]
    assert record["cells_checked"] == 6
    assert record["rows_checked"] == 3
    assert record["tolerance"] == 0
    assert record["columns"]["Diameter (km)"] == "diameter_km"


def test_rounded_cells_pass_with_stated_decimals(tmp_path):
    # Earth 365.3 is 365.25 rounded to 1 decimal place.
    result = _check(
        tmp_path, {"data": "data/planets.csv", "decimals": 1},
        report=_report(
            "| Mercury | 4879.0 | 88.0 |\n"
            "| Venus | 12104.0 | 225.0 |\n"
            "| Earth | 12742.0 | 365.3 |\n"))
    assert result.passed, result.failures
    assert result.evidence["table_data"][0]["decimals"] == 1


def test_rounded_cells_pass_with_tolerance(tmp_path):
    result = _check(
        tmp_path, {"data": "data/planets.csv", "tolerance": 0.5},
        report=_report(
            "| Mercury | 4879 | 88 |\n"
            "| Venus | 12104 | 224.7 |\n"
            "| Earth | 12742 | 365 |\n"))
    assert result.passed, result.failures


def test_venus_drift_fails_naming_row_column_values(tmp_path):
    result = _check(
        tmp_path, {"data": "data/planets.csv"},
        report=_report(
            "| Mercury | 4879 | 88 |\n"
            "| Venus | 12104 | 224.7 |\n"
            "| Earth | 12742 | 365.25 |\n"))
    assert not result.passed
    assert any("row 'Venus'" in f
               and "Orbital period (days)" in f
               and "224.7" in f and "225" in f
               for f in result.failures), result.failures
    mismatch = result.evidence["table_data"][0]["mismatches"][0]
    assert mismatch["row"] == "Venus"
    assert mismatch["data_column"] == "orbital_period_days"


def test_explicit_columns_and_json_data(tmp_path):
    _write(tmp_path, "data/planets.json",
           '[{"name": "Venus", "period": 225},'
           ' {"name": "Earth", "period": 365.25}]')
    _write(tmp_path, "report.md",
           "| Planet | Days per year |\n|---|---|\n"
           "| Venus | 225 |\n| Earth | 365.25 |\n")
    result = run_check(
        {"type": "document", "path": "report.md",
         "table_data": [{"data": "data/planets.json",
                         "columns": {"Days per year": "period"}}]},
        base_dir=str(tmp_path))
    assert result.passed, result.failures


def test_unmatched_numeric_column_and_missing_row_fail(tmp_path):
    result = _check(
        tmp_path, {"data": "data/planets.csv"},
        report=("# Planets\n\n"
                "| Planet | Diameter (km) | Moons |\n"
                "|---|---|---|\n"
                "| Mercury | 4879 | 0 |\n"
                "| Venus | 12104 | 0 |\n"))
    assert not result.passed
    assert any("'Moons' is numeric but matches no column" in f
               for f in result.failures), result.failures
    assert any("omits 1 row(s)" in f and "Earth" in f
               for f in result.failures), result.failures
    # Explicitly ignoring the column and allowing a subset
    # passes the same table: the escape is stated, not silent.
    result = _check(
        tmp_path, {"data": "data/planets.csv",
                   "ignore_columns": ["Moons"],
                   "allow_subset": True},
        report=("# Planets\n\n"
                "| Planet | Diameter (km) | Moons |\n"
                "|---|---|---|\n"
                "| Mercury | 4879 | 0 |\n"
                "| Venus | 12104 | 0 |\n"))
    assert result.passed, result.failures


def test_unknown_row_and_duplicate_key_fail(tmp_path):
    result = _check(
        tmp_path, {"data": "data/planets.csv",
                   "allow_subset": True},
        report=_report(
            "| Venus | 12104 | 225 |\n"
            "| Venus | 12104 | 225 |\n"
            "| Pluto | 2377 | 90560 |\n"))
    assert not result.passed
    assert any("repeats row 'Venus'" in f
               for f in result.failures), result.failures
    assert any("row 'Pluto' is not in" in f
               for f in result.failures), result.failures


def test_claim_validation():
    base = {"task": "t", "checks": [{
        "type": "document", "path": "report.md",
        "table_data": [{"data": "data/planets.csv",
                        "decimals": 1}]}]}
    parse_claim(base)
    for entry in (
            {}, {"data": ""}, {"data": "x.csv", "bogus": 1},
            {"data": "x.csv", "tolerance": -1},
            {"data": "x.csv", "relative_tolerance": 2},
            {"data": "x.csv", "decimals": 1, "tolerance": 0.1},
            {"data": "x.csv", "decimals": 99},
            {"data": "x.csv", "allow_subset": False},
            {"data": "x.csv", "columns": {"A": "x", "B": "x"}},
            {"data": "x.csv", "format": "sqlite"},
    ):
        bad = {"task": "t", "checks": [{
            "type": "document", "path": "report.md",
            "table_data": [entry]}]}
        with pytest.raises(ClaimError):
            parse_claim(bad)


def test_strength_lint_explain():
    claim = parse_claim({"task": "t", "checks": [{
        "type": "document", "path": "report.md",
        "table_data": [{"data": "data/planets.csv",
                        "allow_subset": True,
                        "relative_tolerance": 0.2}]}]})
    bare = parse_claim({"task": "t", "checks": [{
        "type": "document", "path": "report.md"}]})
    assert proof_strength(claim)["score"] \
        > proof_strength(bare)["score"]
    warnings = lint_claim(claim)
    assert any("allow_subset" in str(w) for w in warnings), warnings
    assert any("relative_tolerance" in str(w)
               for w in warnings), warnings
    assert not any("asserts no content" in str(w)
                   for w in warnings), warnings
    text = explain_text(claim)
    assert "data/planets.csv" in text
    assert "every numeric cell" in text
