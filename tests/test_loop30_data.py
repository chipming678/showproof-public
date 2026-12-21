"""Loop cycle-30 adversarial tests: data round 3 (CSV/TSV/JSON).

Whitespace-blank CSV lines padding min_rows, streaming row stats
(memory), bounded evidence column names, assertion-failure floods,
date-with-offset-but-no-time, empty JSON keys, non-list wrapper
siblings, over-cap hashing, and honest delimiter/type semantics.

Plain-assert test_* functions; run with pytest or directly:
    python3 tests/test_loop30_data.py
"""
import json
import os
import sys
import tempfile
import tracemalloc

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.checks import run_check  # noqa: E402


def _tmp():
    return tempfile.mkdtemp(prefix="showproof-loop30-data-")


def _write(directory, name, data):
    path = os.path.join(directory, name)
    mode = "wb" if isinstance(data, bytes) else "w"
    kwargs = {} if isinstance(data, bytes) else {"encoding": "utf-8"}
    with open(path, mode, **kwargs) as fh:
        fh.write(data)
    return path


def _data(directory, name, **check):
    return run_check({"type": "data", "path": name, **check},
                     base_dir=directory)


def test_csv_whitespace_blank_lines_are_not_rows():
    d = _tmp()
    # Header plus spaces passed the default min_rows=1 with zero
    # real data; trailing/interior whitespace lines padded counts
    # in one-column files while failing ragged in wider ones.
    _write(d, "a.csv", "id\n   \n\t\n")
    empty = _data(d, "a.csv", columns=["id"])
    assert not empty.passed and empty.evidence["rows"] == 0, \
        empty.failures
    _write(d, "b.csv", "id\n1\n   \n2\n\n")
    two = _data(d, "b.csv", min_rows=2, columns=["id"],
                no_nulls_in=["id"], column_types={"id": "int"})
    assert two.passed and two.evidence["rows"] == 2, two.failures
    # Whitespace before the header is blank too, not an empty header.
    _write(d, "c.csv", "   \nid,name\n1,x\n")
    headed = _data(d, "c.csv", columns=["id", "name"])
    assert headed.passed and headed.evidence["rows"] == 1
    # Same in a multi-column file: blank, not ragged.
    _write(d, "e.csv", "id,name\n1,x\n   \n2,y\n")
    wide = _data(d, "e.csv", min_rows=2)
    assert wide.passed and wide.evidence["rows"] == 2, wide.failures
    # A quoted "" is an explicit empty field: a null row in a
    # one-column file, ragged in a two-column file. An all-empty
    # ",," row is still a real row of nulls.
    _write(d, "f.csv", 'id\n1\n""\n')
    quoted = _data(d, "f.csv", min_rows=2)
    assert quoted.passed and quoted.evidence["rows"] == 2
    assert quoted.evidence["null_counts"] == {"id": 1}
    _write(d, "g.csv", 'id,name\n1,x\n""\n')
    ragged = _data(d, "g.csv")
    assert not ragged.passed and "field" in ragged.failures[0]
    _write(d, "h.csv", "id,name\n,\n")
    null_row = _data(d, "h.csv", min_rows=1)
    assert null_row.passed and null_row.evidence["null_total"] == 2


def test_delimiter_sniffing_never_lies():
    d = _tmp()
    # Semicolon/TSV content claimed as CSV columns fails; it only
    # proves the single literal column it actually is. No sniffing.
    _write(d, "a.csv", "id;name\n1;x\n")
    assert not _data(d, "a.csv", columns=["id", "name"]).passed
    single = _data(d, "a.csv", columns=["id;name"], min_rows=1)
    assert single.passed, single.failures
    _write(d, "b.tsv", "id\tname\n1\tx\n")
    assert not _data(d, "b.tsv", format="csv",
                     columns=["id", "name"]).passed
    # Quoted delimiters/newlines are one field/one row, not more.
    _write(d, "c.csv", 'id,note\n1,"a,b\nc;d"\n2,plain\n')
    quoted = _data(d, "c.csv", min_rows=2, columns=["id", "note"],
                   no_nulls_in=["note"])
    assert quoted.passed and quoted.evidence["rows"] == 2
    # Ragged: trailing delimiter and missing field both fail.
    _write(d, "e.csv", "id,name\n1,x,\n")
    assert not _data(d, "e.csv").passed
    _write(d, "f.csv", "id,name\n1\n")
    assert not _data(d, "f.csv").passed


def test_header_case_whitespace_and_bom_are_exact():
    d = _tmp()
    # CSV headers are stripped, so a verbatim claim is stripped too;
    # case is not folded (ID/Id/id are three distinct columns).
    _write(d, "a.csv", " id , name \n1,x\n")
    assert _data(d, "a.csv", columns=[" id ", "name"]).passed
    _write(d, "b.csv", "ID,Id,id\n1,2,3\n")
    exact = _data(d, "b.csv", columns=["id"],
                  column_types={"id": "int"})
    assert exact.passed and exact.evidence["column_count"] == 3
    _write(d, "c.csv", "ID,name\n1,x\n")
    assert not _data(d, "c.csv", columns=["id"]).passed
    # A second BOM is content glued to the name, not a signature.
    _write(d, "e.csv", "\ufeff\ufeffid,name\n1,x\n")
    assert not _data(d, "e.csv", columns=["id"]).passed
    _write(d, "f.csv", "id,\ufeffname\n1,x\n")
    assert not _data(d, "f.csv", columns=["name"]).passed
    # JSON keys are exact: " id" does not prove "id" by stripping,
    # and claiming the spaced key verbatim works.
    _write(d, "g.json", '[{" id": 1}]')
    assert not _data(d, "g.json", columns=["id"]).passed
    assert _data(d, "g.json", columns=[" id"]).passed


def test_json_empty_keys_and_wrapper_siblings_fail():
    d = _tmp()
    # CSV fails an empty header name; JSON/JSONL empty or
    # whitespace keys are columns no claim can name (and broke
    # scaffolded claims, whose validation rejects blank names).
    _write(d, "a.json", '[{"": 1, "id": 2}]')
    bad = _data(d, "a.json", columns=["id"])
    assert not bad.passed and "empty column" in bad.failures[0]
    _write(d, "b.jsonl", '{"id": 1}\n{" ": 2, "id": 3}\n')
    bad = _data(d, "b.jsonl", columns=["id"])
    assert not bad.passed and "empty column" in bad.failures[0]
    # A non-null non-list wrapper sibling is ambiguous; a null
    # sibling remains absent-ish (prior round's semantics).
    _write(d, "c.json", '{"rows": "junk", "data": [{"id": 1}]}')
    amb = _data(d, "c.json", columns=["id"])
    assert not amb.passed and "ambiguous" in amb.failures[0]
    _write(d, "e.json", '{"rows": null, "data": [{"id": 1}]}')
    assert _data(d, "e.json", columns=["id"]).passed


def test_numeric_and_date_type_edges():
    d = _tmp()
    _write(d, "a.csv",
           "i,n,b,when\n007,1e3,true,2026-01-02\n"
           "+42,.5,False,2026-01-02T03:04:05Z\n"
           "-0,5.,TRUE,20260102\n")
    ok = _data(d, "a.csv", column_types={
        "i": "int", "n": "number", "b": "bool", "when": "date"})
    assert ok.passed, ok.failures
    for value, typename in [("42.0", "int"), ("1e3", "int"),
                            ("0x10", "int"), ("1_000", "int"),
                            ("1e999", "number"), ("NaN", "number"),
                            ("inf", "number"), ("1", "bool"),
                            ("yes", "bool"),
                            ("2026-01-02+05:00", "date"),
                            ("2026-01-02Z", "date"),
                            ("01/02/2026", "date"),
                            ("2026-02-30", "date")]:
        _write(d, "x.csv", f"v\n{value}\n")
        result = _data(d, "x.csv", column_types={"v": typename})
        assert not result.passed, (value, typename)
    # JSON native typing: 1.0/true/"1" never prove int; 1 and 1.0
    # both prove number.
    _write(d, "j.json", '[{"v": 1}, {"v": 1.0}]')
    assert _data(d, "j.json", column_types={"v": "number"}).passed
    assert not _data(d, "j.json", column_types={"v": "int"}).passed
    _write(d, "k.json", '[{"v": true}, {"v": "1"}]')
    assert not _data(d, "k.json", column_types={"v": "int"}).passed


def test_null_missing_empty_distinctions():
    d = _tmp()
    # 0/false are values; missing/null/"" are nulls; a present
    # empty string in JSONL and a missing key count the same.
    _write(d, "a.jsonl",
           '{"id": 0, "flag": false, "name": "x"}\n'
           '{"id": null, "flag": true}\n'
           '{"id": 2, "flag": false, "name": ""}\n')
    result = _data(d, "a.jsonl", min_rows=3,
                   columns=["id", "flag", "name"])
    assert result.passed, result.failures
    assert result.evidence["null_counts"] == {
        "id": 1, "flag": 0, "name": 2}
    assert result.evidence["null_total"] == 3
    assert not _data(d, "a.jsonl", no_nulls_in=["name"]).passed
    assert _data(d, "a.jsonl", no_nulls_in=["flag"],
                 column_types={"flag": "bool"}).passed


def test_streaming_stats_do_not_retain_rows():
    d = _tmp()
    _write(d, "big.csv", "id\n" + "1\n" * 500_000 + "x\n")
    tracemalloc.start()
    try:
        result = _data(d, "big.csv", min_rows=500_001,
                       column_types={"id": "int"})
        _current, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    # The bad value at the very end is still caught, and peak
    # allocation stays far below retaining 500k row dicts.
    assert not result.passed and "not int" in result.failures[-1]
    assert result.evidence["rows"] == 500_001
    assert peak < 32 * 1024 * 1024, peak


def test_evidence_and_failure_floods_are_bounded():
    d = _tmp()
    # One huge/control-carrying header name must not duplicate
    # into a multi-MB receipt or forge terminal output.
    _write(d, "a.csv", "x" * 500_000 + ",i\x1bd\n1,2\n")
    result = _data(d, "a.csv", min_rows=1)
    assert result.passed, result.failures
    assert len(json.dumps(result.evidence)) < 10_000
    assert "\x1b" not in json.dumps(result.evidence["columns"])
    # A claim naming 20k missing columns caps its failures.
    _write(d, "b.csv", "id\n1\n")
    flood = _data(d, "b.csv",
                  columns=[f"missing{i}" for i in range(20_000)])
    assert not flood.passed
    assert len(flood.failures) == 21, len(flood.failures)
    assert "more data assertion" in flood.failures[-1]


def test_over_cap_rejected_without_hashing():
    d = _tmp()
    path = os.path.join(d, "big.csv")
    with open(path, "wb") as fh:
        fh.seek(17 * 1024 * 1024)
        fh.write(b"\n")
    result = _data(d, "big.csv")
    assert not result.passed and "cap" in result.failures[0]
    # Rejected on size alone: no sha256 was computed over the
    # whole file just to refuse it.
    assert "sha256" not in result.evidence
    assert result.evidence["bytes"] > 16 * 1024 * 1024


def test_json_equals_type_coercion_stays_strict():
    d = _tmp()
    # Data has no equals field; the json check is where 1 vs "1"
    # vs 1.0 vs true is decided. Only 1.0 equals 1.
    _write(d, "a.json", '{"v": 1}')
    for claimed, passes in [(1, True), (1.0, True), ("1", False),
                            (True, False), (None, False)]:
        result = run_check({"type": "json", "path": "a.json",
                            "key": "v", "equals": claimed},
                           base_dir=d)
        assert result.passed is passes, (claimed, result.failures)


if __name__ == "__main__":
    for name, fn in sorted(dict(globals()).items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
