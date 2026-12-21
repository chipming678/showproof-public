"""Loop cycle-10 adversarial tests: data round 2 (CSV/JSONL edges).

JSONL unicode line separators inside strings, CR terminators,
heterogeneous-key quadratic blowup, parse-failure floods, unknown
format falling through to JSONL, unicode-digit column types, NFC
column matching, ambiguous JSON wrappers, and bounded failure
messages for huge/nested first-bad values.

Plain-assert test_* functions; run with pytest or directly:
    python3 tests/test_loop10_data.py
"""
import json
import os
import sys
import tempfile
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.checks import run_check  # noqa: E402


def _tmp():
    return tempfile.mkdtemp(prefix="showproof-loop10-data-")


def _write(directory, name, data):
    path = os.path.join(directory, name)
    mode = "wb" if isinstance(data, bytes) else "w"
    kwargs = {} if isinstance(data, bytes) else {"encoding": "utf-8"}
    with open(path, mode, **kwargs) as fh:
        fh.write(data)
    return path


# ---------------------------------------------------------------- JSONL --

def test_jsonl_unicode_separators_inside_strings_are_not_lines():
    d = _tmp()
    # U+2028/U+2029/U+0085 are legal unescaped in a JSON string and
    # are NOT JSONL line terminators; splitlines() broke the row
    # into two invalid lines. CR and CRLF are terminators.
    _write(d, "a.jsonl",
           '{"id": 1, "name": "a\u2028b\u2029c\x85d"}\r'
           '{"id": 2, "name": "e"}\r\n'
           '{"id": 3, "name": "f"}')
    result = run_check({"type": "data", "path": "a.jsonl",
                        "min_rows": 3, "columns": ["id", "name"],
                        "no_nulls_in": ["name"]}, base_dir=d)
    assert result.passed, result.failures
    assert result.evidence["rows"] == 3
    # A raw control character (VT) inside a string is invalid JSON,
    # reported on its real line, not split into phantom lines.
    _write(d, "b.jsonl", '{"id": 1}\n{"id": 2, "name": "a\x0bb"}\n')
    bad = run_check({"type": "data", "path": "b.jsonl"}, base_dir=d)
    assert not bad.passed
    assert len(bad.failures) == 1 and "line 2" in bad.failures[0], \
        bad.failures


def test_jsonl_garbage_first_char_and_scalar_types():
    d = _tmp()
    _write(d, "a.jsonl",
           '{"id": 1}\nNaN\nInfinity\n+1\n.5\n\'x\'\n')
    result = run_check({"type": "data", "path": "a.jsonl"},
                       base_dir=d)
    assert not result.passed
    assert result.evidence["rows"] == 1
    assert len(result.failures) == 5, result.failures
    assert all("invalid JSON" in f for f in result.failures)
    # Valid JSON scalars still report their type, not "invalid".
    _write(d, "b.jsonl", '1\n"x"\ntrue\nnull\n[1]\n')
    scalars = run_check({"type": "data", "path": "b.jsonl"},
                        base_dir=d)
    assert not scalars.passed and scalars.evidence["rows"] == 0
    assert "int" in scalars.failures[0]
    assert any("list" in f for f in scalars.failures)


def test_parse_failure_flood_stops_early_and_skips_downstream():
    d = _tmp()
    # 200k bad lines took ~6s of doomed parse attempts before; the
    # verdict is FAIL long before the exact count matters.
    _write(d, "bad.jsonl", "x\n" * 200_000)
    start = time.monotonic()
    bad = run_check({"type": "data", "path": "bad.jsonl",
                     "min_rows": 5, "columns": ["id"]}, base_dir=d)
    elapsed = time.monotonic() - start
    assert not bad.passed and elapsed < 3, elapsed
    assert bad.evidence["parse_truncated"] is True
    assert len(bad.failures) <= 21, len(bad.failures)
    assert "stopped early" in bad.failures[-1]
    # No downstream claims stated from partial counts.
    assert not any("min_rows" in f or "missing column" in f
                   for f in bad.failures), bad.failures
    # Same for a ragged-CSV flood; good rows after the flood are a
    # lower bound, never silently counted or denied.
    _write(d, "ragged.csv",
           "id,name\n" + "1\n" * 200_000 + "2,beta\n")
    start = time.monotonic()
    ragged = run_check({"type": "data", "path": "ragged.csv",
                        "min_rows": 1, "columns": ["id", "name"]},
                       base_dir=d)
    assert not ragged.passed and time.monotonic() - start < 3
    assert ragged.evidence["parse_truncated"] is True
    assert len(ragged.failures) <= 21
    # Under the stop threshold the count stays exact.
    _write(d, "few.json", json.dumps([1] * 5000))
    few = run_check({"type": "data", "path": "few.json"}, base_dir=d)
    assert not few.passed
    assert any("4980 more parse failure" in f
               for f in few.failures), few.failures
    assert "parse_truncated" not in few.evidence


def test_heterogeneous_keys_not_quadratic_and_evidence_capped():
    d = _tmp()
    # A fresh key per row: column collection and null counting were
    # O(rows x columns) (4000 rows ~6s, failure message 35KB).
    _write(d, "het.jsonl", "".join(
        json.dumps({f"k{i}": i}) + "\n" for i in range(6000)))
    start = time.monotonic()
    result = run_check({"type": "data", "path": "het.jsonl",
                        "columns": ["k5999", "missing"],
                        "no_nulls_in": ["k5999"]}, base_dir=d)
    elapsed = time.monotonic() - start
    assert elapsed < 5, elapsed
    assert not result.passed  # missing column + k5999 nulls
    ev = result.evidence
    assert ev["rows"] == 6000 and ev["column_count"] == 6000
    assert len(ev["columns"]) == 100
    assert ev["columns_truncated"] == 5900
    assert len(ev["null_counts"]) == 100
    # Null total is still exact over all 6000 columns, and checks
    # still see columns past the evidence cap (k5999 was found,
    # its 5999 nulls counted).
    assert ev["null_total"] == 6000 * 5999
    assert any("5999 null" in f for f in result.failures)
    assert all(len(f) < 300 for f in result.failures), result.failures


# ---------------------------------------------------------------- format --

def test_unknown_format_rejected_not_parsed_as_jsonl():
    d = _tmp()
    _write(d, "a.txt", "id,name\n1,alpha\n")
    _write(d, "b.txt", '{"id": 1}\n')
    # Case/space-insensitive explicit format and ndjson alias work
    # through the direct API (claim files stay strict).
    for check in ({"type": "data", "path": "a.txt", "format": "CSV",
                   "columns": ["id", "name"]},
                  {"type": "data", "path": "a.txt", "format": " csv ",
                   "columns": ["id", "name"]},
                  {"type": "data", "path": "b.txt", "format": "ndjson",
                   "columns": ["id"]}):
        result = run_check(check, base_dir=d)
        assert result.passed, (check, result.failures)
    assert run_check({"type": "data", "path": "b.txt",
                      "format": "ndjson"},
                     base_dir=d).evidence["format"] == "jsonl"
    # Anything else fails as a format error. Before, tsv/CSV/123 all
    # fell into the JSONL branch and b.txt "passed" as tsv.
    for fmt in ("tsv", "xlsx", 123, ["csv"], {"f": "csv"}):
        result = run_check({"type": "data", "path": "b.txt",
                            "format": fmt}, base_dir=d)
        assert not result.passed, fmt
        assert "data format must be" in result.failures[0], \
            result.failures


def test_json_wrapper_ambiguity_fails():
    d = _tmp()
    _write(d, "amb.json", json.dumps(
        {"rows": [{"id": 1}], "data": [{"id": 2}, {"id": 3}]}))
    amb = run_check({"type": "data", "path": "amb.json",
                     "columns": ["id"]}, base_dir=d)
    assert not amb.passed and "ambiguous" in amb.failures[0]
    # One row list plus metadata is fine; a null rows key does not
    # mask a real data list.
    _write(d, "ok.json", json.dumps(
        {"rows": None, "data": [{"id": 1}], "total": 1}))
    ok = run_check({"type": "data", "path": "ok.json",
                    "columns": ["id"], "min_rows": 1}, base_dir=d)
    assert ok.passed, ok.failures


# ------------------------------------------------------------ column types --

def test_column_types_ascii_digits_only():
    d = _tmp()
    # \d matched Arabic-Indic/fullwidth digits and float() parses
    # them, so these proved int/number columns before.
    _write(d, "a.csv", "id,revenue\n\u0664\u0662,\uff11\uff12.5\n")
    bad = run_check({"type": "data", "path": "a.csv",
                     "column_types": {"id": "int",
                                      "revenue": "number"}},
                    base_dir=d)
    assert not bad.passed
    assert bad.evidence["type_mismatches"] == {"id": 1, "revenue": 1}
    _write(d, "b.csv", "id,revenue\n+0042,.5\n-7,5.\n0,1e3\n")
    ok = run_check({"type": "data", "path": "b.csv",
                    "column_types": {"id": "int",
                                     "revenue": "number"}},
                   base_dir=d)
    assert ok.passed, ok.failures
    _write(d, "c.csv", "revenue\n1e999\n")
    overflow = run_check({"type": "data", "path": "c.csv",
                          "column_types": {"revenue": "number"}},
                         base_dir=d)
    assert not overflow.passed


def test_column_types_huge_json_int_and_bounded_first_bad():
    d = _tmp()
    # 4000-digit int: math.isfinite() raised OverflowError on it,
    # and its repr blew past the failure message's 80-char budget.
    _write(d, "big.jsonl", '{"id": ' + "1" * 4000 + "}\n")
    number = run_check({"type": "data", "path": "big.jsonl",
                        "column_types": {"id": "number"}}, base_dir=d)
    assert number.passed, number.failures
    string = run_check({"type": "data", "path": "big.jsonl",
                        "column_types": {"id": "string"}}, base_dir=d)
    assert not string.passed
    assert len(string.failures[0]) < 250, string.failures
    assert "digit integer" in string.failures[0]
    # Nested/huge first-bad values stay bounded too.
    _write(d, "nest.jsonl",
           '{"id": ' + "[" * 200 + "1" + "]" * 200 + "}\n")
    _write(d, "huge.jsonl", json.dumps({"id": "x" * 200_000}) + "\n")
    for name in ("nest.jsonl", "huge.jsonl"):
        result = run_check({"type": "data", "path": name,
                            "column_types": {"id": "int"}},
                           base_dir=d)
        assert not result.passed, name
        assert len(result.failures[0]) < 250, (name,
                                               result.failures)


def test_date_type_edges():
    d = _tmp()
    for value, passes in (("2026-02-30", False),
                          ("2026-01-02T10:30:00+99:00", False),
                          ("2026-1-2", False),
                          ("20260102", True),
                          ("2026-W01-1", True),
                          ("2026-01-02 10:30", True),
                          ("2026-01-02t10:30z", True)):
        _write(d, "a.csv", f"d\n{value}\n")
        result = run_check({"type": "data", "path": "a.csv",
                            "column_types": {"d": "date"}},
                           base_dir=d)
        assert result.passed is passes, (value, result.failures)


# ------------------------------------------------------------------- CSV --

def test_csv_cr_terminators_and_semicolon_honesty():
    d = _tmp()
    _write(d, "cr.csv", "id,name\r1,alpha\r2,beta\r")
    cr = run_check({"type": "data", "path": "cr.csv", "min_rows": 2,
                    "columns": ["id", "name"]}, base_dir=d)
    assert cr.passed, cr.failures
    # A semicolon export is one comma-column; evidence says so and a
    # columns claim fails instead of the delimiter being guessed.
    _write(d, "semi.csv", "id;name\n1;alpha\n2;beta\n")
    semi = run_check({"type": "data", "path": "semi.csv",
                      "columns": ["id", "name"]}, base_dir=d)
    assert not semi.passed
    assert semi.evidence["columns"] == ["id;name"]
    assert semi.evidence["rows"] == 2


def test_nfc_column_matching_and_ambiguity():
    d = _tmp()
    # Decomposed header (macOS/Excel) proves a composed claim,
    # across columns/no_nulls_in/column_types.
    _write(d, "a.csv", "id,cafe\u0301\n1,10\n2,20\n")
    result = run_check(
        {"type": "data", "path": "a.csv",
         "columns": ["id", "caf\u00e9"],
         "no_nulls_in": ["caf\u00e9"],
         "column_types": {"caf\u00e9": "int"}}, base_dir=d)
    assert result.passed, result.failures
    _write(d, "a.jsonl", '{"cafe\\u0301": 1}\n{"cafe\\u0301": null}\n')
    jsonl = run_check({"type": "data", "path": "a.jsonl",
                       "columns": ["caf\u00e9"],
                       "no_nulls_in": ["caf\u00e9"]}, base_dir=d)
    assert not jsonl.passed  # matched, and its null was counted
    assert any("1 null" in f for f in jsonl.failures), jsonl.failures
    # Two actual columns canonicalizing alike (Å vs A+ring): an
    # exact claim still resolves, a third spelling (angstrom sign,
    # canonically equivalent to both) is ambiguous, not a guess.
    _write(d, "amb.csv", "\u00c5,A\u030a\n1,2\n")
    exact = run_check({"type": "data", "path": "amb.csv",
                       "columns": ["\u00c5"]}, base_dir=d)
    assert exact.passed, exact.failures
    amb = run_check({"type": "data", "path": "amb.csv",
                     "columns": ["\u212b"]}, base_dir=d)
    assert not amb.passed and "missing column" in amb.failures[0]


def test_empty_dataset_explicit_min_rows_zero():
    d = _tmp()
    for name, text in (("e.jsonl", ""), ("e.json", "[]"),
                       ("h.csv", "id,name\n")):
        _write(d, name, text)
        result = run_check({"type": "data", "path": name,
                            "min_rows": 0}, base_dir=d)
        assert result.passed, (name, result.failures)
        assert result.evidence["rows"] == 0
    # But a CSV with no header at all is not a dataset at any
    # min_rows, and an empty JSONL proves no columns.
    _write(d, "noheader.csv", "")
    noheader = run_check({"type": "data", "path": "noheader.csv",
                          "min_rows": 0}, base_dir=d)
    assert not noheader.passed
    empty_cols = run_check({"type": "data", "path": "e.jsonl",
                            "min_rows": 0, "columns": ["id"]},
                           base_dir=d)
    assert not empty_cols.passed


if __name__ == "__main__":
    tests = [(n, f) for n, f in sorted(globals().items())
             if n.startswith("test_") and callable(f)]
    failed = 0
    for name, fn in tests:
        try:
            fn()
            print(f"PASS {name}")
        except AssertionError as exc:
            failed += 1
            print(f"FAIL {name}: {exc}")
        except Exception as exc:
            failed += 1
            print(f"ERROR {name}: {type(exc).__name__}: {exc}")
    print(f"\n{len(tests) - failed}/{len(tests)} passed")
    sys.exit(1 if failed else 0)
