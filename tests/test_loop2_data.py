"""Loop cycle-2 adversarial tests: data/json/text edge cases.

BOM/UTF-16 exports, CSV quoting (embedded commas/newlines, unclosed
quotes, all-null rows, huge fields, empty header names), strict JSON
(duplicate keys, NaN/Infinity, overflow, bool-vs-int at depth, dotted
keys), JSONL malformed lines, and column_types assertions.

Plain-assert test_* functions; run with pytest or directly:
    python3 tests/test_loop2_data.py
"""
import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.claim import ClaimError, parse_claim  # noqa: E402
from showproof.checks import run_check  # noqa: E402


def _tmp():
    return tempfile.mkdtemp(prefix="showproof-loop2-data-")


def _write(directory, name, data):
    path = os.path.join(directory, name)
    mode = "wb" if isinstance(data, bytes) else "w"
    kwargs = {} if isinstance(data, bytes) else {"encoding": "utf-8"}
    with open(path, mode, **kwargs) as fh:
        fh.write(data)
    return path


# ------------------------------------------------------------------ BOM --

def test_utf8_bom_csv_json_jsonl_and_json_check():
    d = _tmp()
    _write(d, "a.csv", b"\xef\xbb\xbfid,name\n1,alpha\n")
    _write(d, "a.json", b'\xef\xbb\xbf[{"id": 1}]')
    _write(d, "a.jsonl", b'\xef\xbb\xbf{"id": 1}\n{"id": 2}\n')
    _write(d, "b.json", b'\xef\xbb\xbf{"total": 3}')
    for check in (
            {"type": "data", "path": "a.csv", "columns": ["id", "name"],
             "no_nulls_in": ["id"]},
            {"type": "data", "path": "a.json", "columns": ["id"]},
            {"type": "data", "path": "a.jsonl", "min_rows": 2,
             "columns": ["id"]},
            {"type": "json", "path": "b.json", "key": "total",
             "equals": 3}):
        result = run_check(check, base_dir=d)
        assert result.passed, (check, result.failures)


def test_utf16_csv_and_text_bom_regex_anchor():
    d = _tmp()
    _write(d, "a.csv", "id,name\n1,alpha\n".encode("utf-16"))
    _write(d, "a.txt", b"\xef\xbb\xbfhello world\n")
    data = run_check({"type": "data", "path": "a.csv",
                      "columns": ["id", "name"]}, base_dir=d)
    assert data.passed, data.failures
    text = run_check({"type": "text", "path": "a.txt",
                      "regex": "^hello"}, base_dir=d)
    assert text.passed, text.failures


def test_invalid_utf8_data_fails_not_mojibake_pass():
    d = _tmp()
    _write(d, "latin.csv", b"id,name\n1,caf\xe9\n")
    _write(d, "latin.json", b'[{"id": 1, "name": "caf\xe9"}]')
    for name in ("latin.csv", "latin.json"):
        result = run_check({"type": "data", "path": name,
                            "columns": ["id", "name"]}, base_dir=d)
        assert not result.passed, name
        assert "not valid" in result.failures[0], result.failures


# ------------------------------------------------------------------ CSV --

def test_csv_all_null_row_is_a_row_not_a_blank_line():
    d = _tmp()
    _write(d, "a.csv", "id,name\n1,alpha\n,\n2,beta\n\n")
    result = run_check({"type": "data", "path": "a.csv", "min_rows": 3,
                        "columns": ["id", "name"],
                        "no_nulls_in": ["id"]}, base_dir=d)
    assert not result.passed
    assert result.evidence["rows"] == 3, result.evidence
    assert result.evidence["null_counts"] == {"id": 1, "name": 1}
    assert any("null" in f for f in result.failures)


def test_csv_quoted_commas_newlines_and_unicode_breaks():
    d = _tmp()
    _write(d, "a.csv",
           'id,note\n1,"a,b"\n2,"line1\nline2"\n3,"x\u2028y"\n')
    result = run_check({"type": "data", "path": "a.csv", "min_rows": 3,
                        "columns": ["id", "note"],
                        "no_nulls_in": ["note"]}, base_dir=d)
    assert result.passed, result.failures
    assert result.evidence["rows"] == 3


def test_csv_unclosed_quote_and_empty_header_name_fail():
    d = _tmp()
    _write(d, "unclosed.csv", 'id,name\n1,"alpha\n2,beta\n')
    _write(d, "emptycol.csv", "id,,name\n1,x,alpha\n")
    unclosed = run_check({"type": "data", "path": "unclosed.csv"},
                         base_dir=d)
    assert not unclosed.passed
    assert "CSV parse error" in unclosed.failures[0], unclosed.failures
    empty = run_check({"type": "data", "path": "emptycol.csv",
                       "columns": ["id", "name"]}, base_dir=d)
    assert not empty.passed
    assert "empty column name" in empty.failures[0], empty.failures


def test_csv_huge_field_and_real_ragged_line_number():
    d = _tmp()
    _write(d, "huge.csv", "id,note\n1," + "x" * 200_000 + "\n")
    huge = run_check({"type": "data", "path": "huge.csv",
                      "min_rows": 1}, base_dir=d)
    assert huge.passed, huge.failures
    # Blank lines and a quoted multi-line field shift the physical
    # line of the ragged row to 6; the failure must say so.
    _write(d, "ragged.csv", 'id,name\n\n1,"a\nb"\n\n2\n')
    ragged = run_check({"type": "data", "path": "ragged.csv"},
                       base_dir=d)
    assert not ragged.passed
    assert "line 6" in ragged.failures[0], ragged.failures


def test_csv_duplicate_columns_after_strip_and_empty_file():
    d = _tmp()
    _write(d, "dup.csv", "id, id ,name\n1,2,alpha\n")
    _write(d, "only-blanks.csv", "\n\n\n")
    dup = run_check({"type": "data", "path": "dup.csv"}, base_dir=d)
    assert not dup.passed and "duplicate" in dup.failures[0]
    blanks = run_check({"type": "data", "path": "only-blanks.csv"},
                       base_dir=d)
    assert not blanks.passed and "empty" in blanks.failures[0]


# ------------------------------------------------------------- JSON strict --

def test_json_duplicate_keys_nan_infinity_overflow_fail():
    d = _tmp()
    cases = {
        "dup.json": '{"a": 1, "a": 2}',
        "nan.json": '{"a": NaN}',
        "inf.json": '{"a": Infinity}',
        "overflow.json": '{"a": 1e999}',
        "bigint.json": '{"a": ' + "1" * 5000 + "}",
    }
    for name, text in cases.items():
        _write(d, name, text)
        result = run_check({"type": "json", "path": name, "key": "a"},
                           base_dir=d)
        assert not result.passed, name
        assert "invalid JSON" in result.failures[0], (name,
                                                     result.failures)
    _write(d, "duprows.json", '[{"id": 1, "id": 2}]')
    _write(d, "nanrows.jsonl", '{"id": NaN}\n')
    for name in ("duprows.json", "nanrows.jsonl"):
        result = run_check({"type": "data", "path": name,
                            "columns": ["id"]}, base_dir=d)
        assert not result.passed, name


def test_json_bool_never_equals_int_at_any_depth():
    d = _tmp()
    _write(d, "a.json", '{"list": [true], "obj": {"x": true},'
                        ' "nums": [1], "n": 1}')
    for check in (
            {"type": "json", "path": "a.json", "key": "list",
             "equals": [1]},
            {"type": "json", "path": "a.json", "key": "obj",
             "equals": {"x": 1}},
            {"type": "json", "path": "a.json", "key": "nums",
             "contains": True},
            {"type": "json", "path": "a.json", "key": "n",
             "equals": True}):
        result = run_check(check, base_dir=d)
        assert not result.passed, check
    # ...while 1 still equals 1.0, and true equals true.
    for check in (
            {"type": "json", "path": "a.json", "key": "n",
             "equals": 1.0},
            {"type": "json", "path": "a.json", "key": "list",
             "equals": [True]},
            {"type": "json", "path": "a.json", "key": "nums",
             "contains": 1}):
        result = run_check(check, base_dir=d)
        assert result.passed, (check, result.failures)


def test_json_dotted_and_empty_keys_and_nested_paths():
    d = _tmp()
    _write(d, "a.json", json.dumps(
        {"a.b": 5, "a": {"b": 6}, "": 7,
         "items": [{"name": "x"}, {"name": "y"}]}))
    for key, equals in (("a\\.b", 5), ("a.b", 6), ("", 7),
                        ("items.1.name", "y"), ("items.-1.name", "y")):
        result = run_check({"type": "json", "path": "a.json",
                            "key": key, "equals": equals}, base_dir=d)
        assert result.passed, (key, result.failures)
    missing = run_check({"type": "json", "path": "a.json",
                         "key": "items.9.name"}, base_dir=d)
    assert not missing.passed


def test_jsonl_malformed_lines_capped_and_empty():
    d = _tmp()
    _write(d, "bad.jsonl", "".join("not json\n" for _ in range(50)))
    _write(d, "empty.jsonl", "\n\n")
    bad = run_check({"type": "data", "path": "bad.jsonl"}, base_dir=d)
    assert not bad.passed
    assert len(bad.failures) <= 22, len(bad.failures)
    assert any("more parse failure" in f for f in bad.failures)
    empty = run_check({"type": "data", "path": "empty.jsonl"},
                      base_dir=d)
    assert not empty.passed and empty.evidence["rows"] == 0


def test_data_unicode_values_and_null_spellings():
    d = _tmp()
    _write(d, "a.csv", "id,name\n1,caf\u00e9 \U0001f600\n2,NULL\n"
                       "3, n/a \n4,0\n")
    result = run_check({"type": "data", "path": "a.csv", "min_rows": 4,
                        "columns": ["id", "name"]}, base_dir=d)
    assert result.passed, result.failures
    # NULL and " n/a " are nulls; "0" is a value.
    assert result.evidence["null_counts"]["name"] == 2


# ------------------------------------------------------------ column_types --

def test_column_types_csv_parse_checked():
    d = _tmp()
    _write(d, "a.csv",
           "id,revenue,active,joined,name\n"
           "1,100.5,true,2026-01-02,alpha\n"
           "2,200,false,2026-01-03T10:30:00Z,beta\n"
           "3,,true,,gamma\n")
    ok = run_check(
        {"type": "data", "path": "a.csv",
         "columns": ["id", "revenue", "active", "joined", "name"],
         "column_types": {"id": "int", "revenue": "number",
                          "active": "bool", "joined": "date",
                          "name": "string"}}, base_dir=d)
    assert ok.passed, ok.failures
    assert ok.evidence["type_mismatches"] == {
        "id": 0, "revenue": 0, "active": 0, "joined": 0, "name": 0}
    _write(d, "b.csv", "id,revenue,active\n1.0,1_000,yes\n")
    bad = run_check(
        {"type": "data", "path": "b.csv",
         "column_types": {"id": "int", "revenue": "number",
                          "active": "bool"}}, base_dir=d)
    assert not bad.passed
    assert bad.evidence["type_mismatches"] == {
        "id": 1, "revenue": 1, "active": 1}


def test_column_types_json_must_be_native():
    d = _tmp()
    _write(d, "a.json", json.dumps(
        [{"id": 1, "revenue": 100, "active": True},
         {"id": 2, "revenue": 2.5, "active": False}]))
    ok = run_check({"type": "data", "path": "a.json",
                    "column_types": {"id": "int",
                                     "revenue": "number",
                                     "active": "bool"}}, base_dir=d)
    assert ok.passed, ok.failures
    # Stringly-typed JSON does not prove the claimed types; bool is
    # not an int either.
    _write(d, "b.json", json.dumps(
        [{"id": "1", "revenue": "100", "active": "true"},
         {"id": True, "revenue": 1, "active": 1}]))
    bad = run_check({"type": "data", "path": "b.json",
                     "column_types": {"id": "int",
                                      "revenue": "number",
                                      "active": "bool"}}, base_dir=d)
    assert not bad.passed
    assert bad.evidence["type_mismatches"] == {
        "id": 2, "revenue": 1, "active": 2}


def test_column_types_all_null_or_missing_column_fails():
    d = _tmp()
    _write(d, "a.csv", "id,revenue\n1,\n2,null\n")
    unproven = run_check({"type": "data", "path": "a.csv",
                          "column_types": {"revenue": "number"}},
                         base_dir=d)
    assert not unproven.passed
    assert "unproven" in unproven.failures[0], unproven.failures
    missing = run_check({"type": "data", "path": "a.csv",
                         "column_types": {"profit": "number"}},
                        base_dir=d)
    assert not missing.passed
    assert "not in data" in missing.failures[0]


def test_column_types_claim_validation():
    for bad_check in (
            {"type": "data", "path": "d.csv", "column_types": {}},
            {"type": "data", "path": "d.csv",
             "column_types": {"id": "integer"}},
            {"type": "data", "path": "d.csv",
             "column_types": ["id"]},
            {"type": "data", "path": "d.csv", "columns": ["id"],
             "column_types": {"revenue": "number"}}):
        try:
            parse_claim({"checks": [bad_check]})
        except ClaimError:
            continue
        raise AssertionError(f"bad data claim accepted: {bad_check}")
    ok = parse_claim({"checks": [
        {"type": "data", "path": "d.csv", "columns": ["id"],
         "column_types": {"id": "int"}}]})
    assert ok.checks[0]["column_types"] == {"id": "int"}
    # The JSON schema must know the field too (additionalProperties).
    root = os.path.join(os.path.dirname(__file__), "..")
    with open(os.path.join(root, "claim.schema.json"),
              encoding="utf-8") as fh:
        schema = json.load(fh)
    assert "column_types" in json.dumps(schema)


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
