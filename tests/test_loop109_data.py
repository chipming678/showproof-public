"""Loop-109 adversarial tests: data check round 5.

Bugs exposed and fixed here: credential masking recognised only
the canonical spellings -- a data column named pwd / passcode /
passphrase / pass_word / passWord / db_pass / tokens / passwords
/ otp / pin, or password respelled with a homoglyph, zero-width
padding, or fullwidth letters, printed its first type-mismatch
value verbatim in the failure (and redact_secrets' trigger gate
never even scanned "pwd=..."); a non-credential column carrying
a nested credential ({"config": {"password": 123456}}) printed
the nested value raw, numeric/list values included, because the
example was only masked when the column itself was credential-
named and the shared masker only masked strings.

Pins for deliberate limits: no CSV dialect sniffing (semicolon /
tab / pipe files prove only their one literal column), strict
quoting, JSONL has no rows/data/records wrapper (that is JSON
only, and a wrapper sibling is not a row), parquet/tsv/gz are
refused by name rather than guessed, unknown claim fields
(contains / max_rows / unique / distinct / delimiter) are
rejected at claim validation instead of silently ignored,
duplicate rows count as rows (no uniqueness claim exists),
not_contains is a case-sensitive substring gate that does not
join across cells, null spellings are the documented set only,
date/number/bool edges, BOM encodings honoured while latin-1 /
cp1252 / BOM-less UTF-16 fail honestly, and an over-cap file is
refused on size without a hash.

Run: pytest tests/test_loop109_data.py OR
     python3 tests/test_loop109_data.py
"""
import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.checks import run_check  # noqa: E402
from showproof.claim import ClaimError, parse_claim  # noqa: E402
from showproof.strength import _is_sensitive_key, redact_secrets  # noqa: E402

CANARY = "S3CR3T-VALUE-109"


def _tmp():
    return tempfile.mkdtemp(prefix="showproof-loop109-data-")


def _write(directory, name, data):
    path = os.path.join(directory, name)
    with open(path, "wb") as fh:
        fh.write(data if isinstance(data, bytes) else data.encode())
    return path


def _run(directory, name, **kw):
    return run_check({"type": "data", "path": name, **kw},
                     base_dir=directory)


# ------------------------------------------------- credential masking --

def test_credential_column_spellings_mask_first_bad():
    d = _tmp()
    names = ["pwd", "passcode", "passphrase", "pass_word",
             "passWord", "pass word", "db_pass", "user_pwd_hash",
             "tokens", "passwords", "secrets", "otp", "pin",
             "private", "p\u0430ssword", "pass\u200bword",
             "\uff50\uff41\uff53\uff53\uff57\uff4f\uff52\uff44"]
    for i, name in enumerate(names):
        fn = f"c{i}.jsonl"
        _write(d, fn, json.dumps({name: CANARY}) + "\n")
        result = _run(d, fn, column_types={name: "int"})
        assert not result.passed, name
        assert CANARY not in " ".join(result.failures), \
            (name, result.failures)
        assert "***" in " ".join(result.failures), name
    # Word-part matching still spares lookalike ordinary names.
    for name in ("author", "monkey", "keyboard", "secretary",
                 "tokenizer", "passwordless", "authentic",
                 "passage", "compass", "key"):
        assert not _is_sensitive_key(name) or name == "key", name
    # The receipt scrubber's trigger gate must scan these labels.
    for text in (f"pwd={CANARY}", f"passcode: {CANARY}",
                 f"otp={CANARY}", f"pin={CANARY}"):
        assert CANARY not in redact_secrets(text), text


def test_nested_credential_in_example_masked_any_type():
    d = _tmp()
    cases = [{"password": 123456109},
             {"password": [CANARY, 123]},
             {"pwd": CANARY},
             {"config": {"api_key": 999888109}},
             [{"passphrase": CANARY}]]
    for i, value in enumerate(cases):
        fn = f"n{i}.jsonl"
        _write(d, fn, json.dumps({"config": value}) + "\n")
        result = _run(d, fn, column_types={"config": "int"})
        blob = " ".join(result.failures)
        assert CANARY not in blob, (value, blob)
        assert "123456109" not in blob and "999888109" not in blob
    # A plain nested example still shows (masking is targeted).
    _write(d, "ok.jsonl", '{"config": {"region": "eu-109"}}\n')
    result = _run(d, "ok.jsonl", column_types={"config": "int"})
    assert "eu-109" in " ".join(result.failures)


# ------------------------------------------------------- dialect pins --

def test_no_dialect_sniffing_literal_column_only():
    d = _tmp()
    for name, body, literal in [
            ("semi.csv", "a;b\n1;2\n", "a;b"),
            ("tab.csv", "a\tb\n1\t2\n", "a\tb"),
            ("pipe.csv", "a|b\n1|2\n", "a|b")]:
        _write(d, name, body)
        assert not _run(d, name, columns=["a", "b"]).passed, name
        result = _run(d, name, columns=[literal])
        assert result.passed and result.evidence["rows"] == 1, name
        assert result.evidence["column_count"] == 1, name


def test_quoted_fields_strict():
    d = _tmp()
    _write(d, "q.csv",
           'a,b\n"x,y","line1\nline2"\n"say ""hi""",2\n')
    result = _run(d, "q.csv", columns=["a", "b"], min_rows=2)
    assert result.passed and result.evidence["rows"] == 2
    _write(d, "bad.csv", 'a,b\n"x"y,2\n')
    assert not _run(d, "bad.csv").passed
    _write(d, "trail.csv", "a,b,\n1,2,3\n")
    assert not _run(d, "trail.csv").passed  # empty header name
    _write(d, "ragged.csv", "a,b\n1,2,\n")
    assert not _run(d, "ragged.csv").passed
    # Quoted "" is an explicit empty field: rows of nulls.
    _write(d, "empty.csv", 'a\n""\n""\n')
    result = _run(d, "empty.csv", min_rows=2)
    assert result.passed and result.evidence["null_counts"] == {"a": 2}


def test_jsonl_has_no_wrapper_and_json_wrapper_is_exact():
    d = _tmp()
    _write(d, "w.jsonl", '{"rows":[{"id":1},{"id":2}]}\n')
    assert not _run(d, "w.jsonl", columns=["id"]).passed
    result = _run(d, "w.jsonl", columns=["rows"], min_rows=1)
    assert result.passed and result.evidence["rows"] == 1
    # JSON wrapper: exactly one non-null row key; a null sibling
    # is absent-ish, a second list (or junk) is ambiguous.
    _write(d, "a.json", '{"rows":[{"id":1}],"data":null}')
    assert _run(d, "a.json", columns=["id"]).passed
    _write(d, "b.json", '{"Rows":[{"id":1}]}')
    assert not _run(d, "b.json", columns=["id"]).passed
    _write(d, "c.json", '{"rows":[[1],[2]]}')
    assert not _run(d, "c.json", columns=["id"]).passed
    # Wrapper metadata does not inflate the row count.
    _write(d, "e.json", '{"rows":[{"id":1}],"meta":{"total":999}}')
    assert not _run(d, "e.json", columns=["id"], min_rows=2).passed
    # JSONL shape: concatenated / pretty / trailing-comma fail.
    for name, body in [("j1.jsonl", '{"id":1}{"id":2}\n'),
                       ("j2.jsonl", '{\n"id":1\n}\n'),
                       ("j3.jsonl", '{"id":1},\n')]:
        _write(d, name, body)
        assert not _run(d, name, columns=["id"]).passed, name


def test_parquet_and_unknown_formats_refused_honestly():
    d = _tmp()
    _write(d, "x.parquet", b"PAR1\x15\x00\x15\x00\x00\x00PAR1")
    result = _run(d, "x.parquet")
    assert not result.passed
    assert "cannot infer data format" in result.failures[0]
    result = _run(d, "x.parquet", format="parquet")
    assert not result.passed
    assert "must be csv, json, jsonl, or sqlite" in result.failures[0]
    # Forcing csv on binary parquet fails as binary, not a pass.
    assert not _run(d, "x.parquet", format="csv").passed
    _write(d, "x.tsv", "a\tb\n1\t2\n")
    assert not _run(d, "x.tsv").passed
    assert not _run(d, "x.tsv", format="tsv").passed
    _write(d, "x.csv.gz", "id\n1\n")
    assert not _run(d, "x.csv.gz", columns=["id"]).passed
    # Claim layer rejects the same names end-to-end.
    for fmt in ("parquet", "tsv", "json-lines", ".csv", "text/csv"):
        try:
            parse_claim({"task": "t", "checks": [
                {"type": "data", "path": "x.csv", "format": fmt}]})
        except ClaimError:
            pass
        else:
            raise AssertionError(f"format {fmt!r} accepted")


def test_unknown_data_fields_rejected_not_ignored():
    # contains/unique/distinct/delimiter do not exist on data;
    # claiming them must error, never silently pass. max_rows
    # exists but is sqlite-only: on csv it must error too, never
    # ride along unenforced.
    for extra in ({"contains": "x"},
                  {"unique": ["id"]}, {"distinct": True},
                  {"delimiter": ";"}):
        try:
            parse_claim({"task": "t", "checks": [
                {"type": "data", "path": "x.csv", **extra}]})
        except ClaimError as exc:
            assert "unknown field" in str(exc), (extra, exc)
        else:
            raise AssertionError(f"{extra} accepted")
    try:
        parse_claim({"task": "t", "checks": [
            {"type": "data", "path": "x.csv", "max_rows": 1}]})
    except ClaimError as exc:
        assert "only applies to format sqlite" in str(exc), exc
    else:
        raise AssertionError("max_rows on csv accepted")


def test_duplicate_rows_count_no_uniqueness_claim():
    d = _tmp()
    _write(d, "dup.csv", "id,name\n1,a\n1,a\n1,a\n")
    result = _run(d, "dup.csv", min_rows=3, columns=["id"])
    assert result.passed and result.evidence["rows"] == 3
    _write(d, "dup.jsonl", '{"id":1}\n{"id":1}\n')
    assert _run(d, "dup.jsonl", min_rows=2).passed
    # min_rows is a floor only on csv; ceiling (max_rows) is sqlite-only.
    assert _run(d, "dup.csv", min_rows=0).passed
    assert not _run(d, "dup.csv", min_rows=4).passed


def test_not_contains_substring_case_sensitive_no_join():
    d = _tmp()
    _write(d, "a.csv", "a\nSECRETXYZ\n")
    assert not _run(d, "a.csv", not_contains=["SECRET"]).passed
    assert _run(d, "a.csv", not_contains=["secret"]).passed
    _write(d, "b.csv", "a,b\nSE,CRET\n")
    assert _run(d, "b.csv", not_contains=["SECRET"]).passed
    _write(d, "c.jsonl", '{"SE":"CRET"}\n')
    assert _run(d, "c.jsonl", not_contains=["SECRET"]).passed
    _write(d, "e.csv", 'a\n"SE\nCRET"\n')
    assert _run(d, "e.csv", not_contains=["SECRET"]).passed
    assert not _run(d, "e.csv", not_contains=["SE\nCRET"]).passed
    # Numeric/boolean cells are raw text too.
    _write(d, "f.jsonl", '{"a":12345}\n')
    assert not _run(d, "f.jsonl", not_contains=["12345"]).passed


# ------------------------------------------------------------ types --

def test_column_type_edges_round5():
    d = _tmp()

    def csv_type(values, typename):
        _write(d, "t.csv", "a\n" + "\n".join(
            f'"{v}"' if "," in v else v for v in values) + "\n")
        return _run(d, "t.csv", column_types={"a": typename}).passed

    assert csv_type(["+42", "0042", " 42 "], "int")
    assert not csv_type(["42.0"], "int")
    assert not csv_type(["1e3"], "int")
    assert csv_type(["1e3", ".5", "5.", "-0"], "number")
    assert not csv_type(["1e999"], "number")   # overflows float
    assert not csv_type(["0x10"], "number")
    assert not csv_type(["1,000"], "number")
    assert csv_type(["TRUE", "False", " true "], "bool")
    assert not csv_type(["yes"], "bool")
    assert not csv_type(["1"], "bool")
    assert csv_type(["2024-02-29", "2026-01-02T12:00:00+05",
                     "2026-01-02 12:00"], "date")
    assert not csv_type(["2026-02-29"], "date")
    assert not csv_type(["2026-01-02T24:00:00"], "date")
    assert not csv_type(["2026-01-02T12:00:00+05:60"], "date")
    assert not csv_type(["01/02/2026"], "date")
    # JSON values must be natively typed.
    _write(d, "t.jsonl", '{"a":1.0}\n')
    assert not _run(d, "t.jsonl", column_types={"a": "int"}).passed
    assert _run(d, "t.jsonl", column_types={"a": "number"}).passed
    _write(d, "t2.jsonl", '{"a":true}\n')
    assert not _run(d, "t2.jsonl", column_types={"a": "int"}).passed
    assert _run(d, "t2.jsonl", column_types={"a": "bool"}).passed


def test_null_spellings_documented_set_only():
    d = _tmp()
    _write(d, "n.csv",
           "a,b\nnull,1\nNA,2\nn/a,3\nNaN,4\nnil,5\nNone,6\n,7\n")
    result = _run(d, "n.csv", columns=["a", "b"])
    assert result.evidence["null_counts"] == {"a": 7, "b": 0}
    assert not _run(d, "n.csv", no_nulls_in=["a"]).passed
    # Lookalike spellings outside the set are real string values.
    _write(d, "m.csv", "a\n<NA>\n#N/A\nmissing\n-\nundefined\n")
    result = _run(d, "m.csv", no_nulls_in=["a"],
                  column_types={"a": "string"})
    assert result.passed, result.failures
    # 0 and false are values, never nulls.
    _write(d, "z.jsonl", '{"a":0}\n{"a":false}\n{"a":""}\n{}\n')
    result = _run(d, "z.jsonl", columns=["a"])
    assert result.evidence["null_counts"] == {"a": 2}


def test_distinct_resolution_in_no_nulls_and_types():
    # Claimed columns must resolve distinct in every column
    # field: NFC twins naming one actual column are duplicate/
    # ambiguous assertions, not a two-column proof. (Earlier
    # pin let no_nulls_in/column_types twins pass; unified with
    # columns so proof counting stays honest.)
    d = _tmp()
    _write(d, "one.csv", "caf\u00e9\n42\n")
    assert not _run(d, "one.csv",
                    columns=["caf\u00e9", "cafe\u0301"]).passed
    assert not _run(d, "one.csv",
                    no_nulls_in=["caf\u00e9", "cafe\u0301"]).passed
    assert not _run(d, "one.csv", column_types={
        "caf\u00e9": "int", "cafe\u0301": "string"}).passed
    # Honest single spelling still passes.
    assert _run(d, "one.csv",
                no_nulls_in=["caf\u00e9"]).passed
    assert _run(d, "one.csv", column_types={
        "caf\u00e9": "int"}).passed


def test_format_aliases_and_extensions():
    d = _tmp()
    _write(d, "A.CSV", "id\n1\n")
    assert _run(d, "A.CSV", columns=["id"]).passed
    _write(d, "a.NDJSON", '{"id":1}\n')
    result = _run(d, "a.NDJSON", columns=["id"])
    assert result.passed and result.evidence["format"] == "jsonl"
    _write(d, "f.csv", "id\n1\n")
    for fmt in ("csv", "CSV", " csv ", "CsV"):
        assert _run(d, "f.csv", format=fmt,
                    columns=["id"]).passed, fmt
    assert not _run(d, "f.csv", format="cs\u200bv").passed
    _write(d, "a.csv ", "id\n1\n")
    assert not _run(d, "a.csv ", columns=["id"]).passed


def test_encoding_bom_honoured_others_fail_honestly():
    d = _tmp()
    cases = [("u16.csv", "id,name\n1,caf\u00e9\n".encode("utf-16"),
              True),
             ("u32.csv", "id,name\n1,x\n".encode("utf-32"), True),
             ("u16.jsonl", '{"id":1}\n'.encode("utf-16"), True),
             ("nobom.csv", "id,name\n1,x\n".encode("utf-16-le"),
              False),
             ("latin.csv", "id,name\n1,caf\xe9\n".encode("latin-1"),
              False),
             ("cp.csv", "id,name\n1,\u201chello\u201d\n".encode(
                 "cp1252"), False),
             ("dbom.csv", b"\xef\xbb\xbf\xef\xbb\xbfid,name\n1,x\n",
              False)]
    for name, body, ok in cases:
        _write(d, name, body)
        result = _run(d, name, columns=["id"])
        assert result.passed is ok, (name, result.failures)


def test_huge_file_refused_on_size_and_evidence_capped():
    d = _tmp()
    path = os.path.join(d, "big.csv")
    with open(path, "wb") as fh:
        fh.write(b"id\n")
        fh.truncate(16 * 1024 * 1024 + 1)
    result = _run(d, "big.csv")
    assert not result.passed
    assert "over the 16MB verification cap" in result.failures[0]
    assert "sha256" not in result.evidence
    # Wide evidence: names capped, counts honest.
    cols = [f"c{i}" for i in range(5000)]
    _write(d, "wide.csv", ",".join(cols) + "\n"
           + ",".join(["1"] * 5000) + "\n")
    result = _run(d, "wide.csv", columns=["c4999"])
    assert result.passed
    assert len(result.evidence["columns"]) == 100
    assert result.evidence["column_count"] == 5000
    assert result.evidence["columns_truncated"] == 4900
    # No sample rows leak into evidence.
    assert "sample" not in result.evidence
    assert "rows_data" not in result.evidence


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
