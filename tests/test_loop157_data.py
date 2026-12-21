"""Loop-157 adversarial tests: data check round 7.

Bugs exposed and fixed here: a credential duplicated in an
innocent column printed verbatim as a type-mismatch example
whenever it was numeric (PIN/float), shorter than 6 chars, a
list item under the credential key, nested under an innocent
key, a wrapper sibling beside the row list, or past the scrub
set's 256-value cap (the 300th distinct password) -- exact
credential scalars are now recorded and masked, and past the
exact cap examples mask whole; evidence column_types /
type_mismatches copied a claim's 20,000 entries (or one 100KB
name) into the receipt, the blowup the assertion cap exists to
prevent -- now first 100, names bounded, truncation counted;
whitespace-twin columns ("id" beside "id ") rendered
indistinguishably in evidence -- the twin suffix now applies;
a column named exactly a credential value past the scrub cap
rode evidence/failures verbatim. The credential-name hint
pre-filter (wide heterogeneous rows paid the full word-part
walk per distinct key) is pinned equivalent on samples.

Pins for deliberate limits: CSV doubled-quote escapes and
embedded CRLF parse, backslash-quote/space-before-quote/
single-quote forms fail, quoted NUL fails; TSV/PSV are not
formats (claim error, no extension inference, tab/pipe content
in a .csv proves no named columns); JSON arrays of scalars and
nested arrays are not rows, nested objects do not flatten
("a.b" is missing, "a" is not int), empty containers are
non-null but prove no type; column names are case-sensitive,
CSV whitespace twins collapse to a duplicate header, JSON
whitespace/NFC twins are distinct columns; header-only CSV at
min_rows 0 proves columns and vacuous no_nulls_in, a missing
no_nulls_in column fails even at min_rows 0; type boundaries
(leap dates, 24:00, leap seconds, offsets, fullwidth digits,
yes/1 bools, JSON 1.0/true/"42" are not int); huge row width
proves its last column with evidence capped at 100; duplicate
rows pass and a uniqueness field is a claim error; evidence
sha256/bytes describe the bytes parsed (symlink target);
parquet/arrow/feather/xlsx/sqlite bytes fail as data and do
not infer, while an explicit format on text content overrides
the extension (the claim, not the filename, says how to
parse); credential columns contribute only null counts, no
sample/min/max/mean stats; a JSON string may carry an escaped
NUL (valid JSON, unlike CSV's binary-in-text-costume refusal).

Run: pytest tests/test_loop157_data.py OR
     python3 tests/test_loop157_data.py
"""
import hashlib
import io
import json
import os
import sys
import tempfile
import zipfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.checks import (  # noqa: E402
    _is_credential_name, _value_matches_type, run_check)
from showproof.claim import ClaimError, parse_claim  # noqa: E402
from showproof.strength import _is_sensitive_key  # noqa: E402

CANARY = "hunter2secret"


def _tmp():
    return tempfile.mkdtemp(prefix="showproof-loop157-data-")


def _write(directory, name, data):
    path = os.path.join(directory, name)
    with open(path, "wb") as fh:
        fh.write(data if isinstance(data, bytes) else data.encode())
    return path


def _run(directory, name, **kw):
    return run_check({"type": "data", "path": name, **kw},
                     base_dir=directory)


# ------------------------------------------- credential duplicates --

def test_credential_duplicate_examples_mask():
    d = _tmp()
    cases = [
        # numeric PIN / float / short string duplicated innocently
        ('[{"password":12345678,"note":12345678}]', "string",
         "12345678"),
        ('[{"password":1234.5678,"note":1234.5678}]', "string",
         "1234.5678"),
        ('[{"password":"abc12","note":"abc12"}]', "int", "abc12"),
        # list item under the credential key
        (f'[{{"password":["{CANARY}"],"note":"{CANARY}"}}]', "int",
         CANARY),
        # nested under an innocent key inside the example
        ('[{"password":12345678,"note":{"x":12345678}}]', "string",
         "12345678"),
        # substring duplicate of a numeric PIN
        ('[{"password":12345678,"note":"x12345678y"}]', "int",
         "12345678"),
    ]
    for i, (content, typename, secret) in enumerate(cases):
        _write(d, f"c{i}.json", content)
        result = _run(d, f"c{i}.json",
                      column_types={"note": typename})
        assert not result.passed, content
        assert secret not in " ".join(result.failures), \
            (content, result.failures)
        assert "***" in result.failures[0], result.failures


def test_wrapper_sibling_credential_masks():
    d = _tmp()
    _write(d, "w.json",
           f'{{"rows":[{{"note":"{CANARY}"}}],'
           f'"password":"{CANARY}"}}')
    result = _run(d, "w.json", column_types={"note": "int"})
    assert not result.passed
    assert CANARY not in " ".join(result.failures), result.failures
    _write(d, "w2.json",
           '{"rows":[{"note":12345678}],'
           '"cfg":{"password":12345678}}')
    result = _run(d, "w2.json", column_types={"note": "string"})
    assert "12345678" not in " ".join(result.failures), \
        result.failures


def test_credential_past_scrub_cap_masks():
    d = _tmp()
    rows = [{"password": f"secret-{i:04d}-xxxx", "note": i}
            for i in range(300)]
    rows.append({"password": "secret-9999-xxxx",
                 "note": "secret-0299-xxxx"})
    _write(d, "cap.json", json.dumps(rows))
    result = _run(d, "cap.json", column_types={"note": "int"})
    assert not result.passed
    assert "secret-0299" not in " ".join(result.failures), \
        result.failures
    # Substring form past the cap masks too.
    rows[-1] = {"password": "secret-9999-xxxx",
                "note": "xxsecret-0299-xxxxxx"}
    _write(d, "cap2.json", json.dumps(rows))
    result = _run(d, "cap2.json", column_types={"note": "int"})
    assert "secret-0299" not in " ".join(result.failures), \
        result.failures
    # A column named the 300th password: evidence and the
    # actual-columns failure must not carry it.
    rows[-1] = {"password": "secret-9999-xxxx",
                "secret-0299-xxxx": 1}
    _write(d, "cap3.json", json.dumps(rows))
    result = _run(d, "cap3.json", columns=["missing"])
    assert "secret-0299" not in " ".join(result.failures), \
        result.failures
    assert "secret-0299" not in json.dumps(result.evidence), \
        result.evidence["columns"]
    assert "***" in result.evidence["columns"]


def test_credential_overflow_masks_example_whole():
    d = _tmp()
    # A nested container past the collection budget could hide
    # a credential; the mismatch example masks whole rather
    # than risk printing its duplicate.
    _write(d, "big.json", json.dumps(
        [{"note": "notanint", "blob": list(range(21000))}]))
    result = _run(d, "big.json", column_types={"note": "int"})
    assert not result.passed
    assert "(first: ***)" in result.failures[0], result.failures


def test_credential_column_stats_are_counts_only():
    d = _tmp()
    _write(d, "cred.csv",
           f"id,password\n1,{CANARY}\n2,\n3,anotherSecret\n")
    result = _run(d, "cred.csv", columns=["id", "password"])
    assert result.passed, result.failures
    assert result.evidence["null_counts"]["password"] == 1
    blob = json.dumps(result.evidence)
    assert CANARY not in blob and "anotherSecret" not in blob
    for key in ("sample", "samples", "min", "max", "mean",
                "distinct", "values"):
        assert key not in result.evidence, key


def test_credential_name_hint_filter_equivalent():
    names = [
        "token", "secret", "password", "passwd", "pwd", "pass",
        "passcode", "auth", "authorization", "credential",
        "creds", "session", "cookie", "signature", "private",
        "otp", "totp", "mfa", "pin", "cvv", "ssn", "mnemonic",
        "dsn", "jwt", "bearer", "apikey", "database_url",
        "connection_string", "connstring", "seedphrase",
        "recovery_code", "backupcode", "author", "monkey",
        "keyboard", "secretary", "tokenizer", "passwordless",
        "p@ssword", "s3cret", "t0ken", "p455w0rd", "password1",
        "passwordhash", "secretkey", "sessionid", "dbpassword",
        "tokenvalue", "pass_word", "passWord", "apiKey",
        "x-api-key", "PWD", "OLDPWD", "db_pwd", "hotp",
        "compass", "hairpin", "oauth", "possession", "k12345",
        "id", "name", "revenue", "created_at", "key",
    ]
    for name in names:
        want = _is_sensitive_key(name) and name.lower() != "key"
        assert _is_credential_name(name) is want, name


# ------------------------------------------------ evidence bounds --

def test_column_types_evidence_bounded():
    d = _tmp()
    _write(d, "small.csv", "id\n1\n")
    result = _run(d, "small.csv", column_types={
        f"missing{i}": "int" for i in range(5000)})
    assert not result.passed
    assert len(result.failures) == 21, len(result.failures)
    assert len(result.evidence["column_types"]) == 100
    assert result.evidence["column_types_truncated"] == 4900
    assert len(json.dumps(result.evidence)) < 10000
    # One huge claimed name is length-bounded in evidence.
    result = _run(d, "small.csv",
                  column_types={"x" * 100000: "int"})
    (shown,) = result.evidence["column_types"]
    assert len(shown) <= 217, len(shown)
    # Existing wide columns: mismatches capped the same way.
    cols = [f"c{i}" for i in range(5000)]
    _write(d, "wide.csv",
           ",".join(cols) + "\n" + ",".join(["x"] * 5000) + "\n")
    result = _run(d, "wide.csv",
                  column_types={c: "int" for c in cols})
    assert not result.passed
    assert len(result.evidence["type_mismatches"]) == 100
    assert result.evidence["type_mismatches_truncated"] == 4900
    assert len(json.dumps(result.evidence)) < 20000


def test_whitespace_twin_evidence_suffixed():
    d = _tmp()
    _write(d, "ws.json", '[{"id":1,"id ":2," id":3}]')
    result = _run(d, "ws.json", columns=["id", "id ", " id"])
    assert result.passed, result.failures
    columns = result.evidence["columns"]
    assert columns[0] == "id" and columns[1].endswith("#2") \
        and columns[2].endswith("#3"), columns
    assert len(result.evidence["null_counts"]) == 3


# ------------------------------------------------------------ pins --

def test_csv_quote_escapes():
    d = _tmp()
    _write(d, "ok.csv", 'id,note\n1,"a""b"\n2,"x\r\ny"\n')
    result = _run(d, "ok.csv", columns=["id", "note"],
                  no_nulls_in=["note"], min_rows=2)
    assert result.passed, result.failures
    for name, content in [
            ("backslash.csv", 'id,note\n1,"a\\"b"\n'),
            ("space.csv", 'id,note\n1, "a,b"\n'),
            ("single.csv", "id,note\n1,'a,b'\n"),
            ("unclosed.csv", 'id,note\n1,"a\n'),
            ("nul.csv", 'id,note\n1,"a\x00b"\n')]:
        _write(d, name, content)
        assert not _run(d, name, columns=["id", "note"]).passed, \
            name


def test_tsv_psv_not_formats():
    d = _tmp()
    _write(d, "t.tsv", "id\tname\n1\tx\n")
    _write(d, "t.psv", "id|name\n1|x\n")
    for name, fmt in [("t.tsv", "tsv"), ("t.psv", "psv")]:
        assert not _run(d, name, columns=["id"]).passed, name
        assert not _run(d, name, format=fmt).passed, name
        try:
            parse_claim({"task": "t", "checks": [
                {"type": "data", "path": name, "format": fmt}]})
        except ClaimError:
            pass
        else:
            raise AssertionError(f"format {fmt} accepted")
    # Tab/pipe content under a .csv name is one literal column.
    _write(d, "tabs.csv", "id\tname\n1\tx\n")
    assert not _run(d, "tabs.csv", columns=["id"]).passed


def test_json_scalars_and_nesting():
    d = _tmp()
    for i, content in enumerate(
            ["[1,2,3]", '["a","b"]', "[[1,2],[3]]", "[null]",
             "[true,false]", '{"rows":[1,2]}']):
        _write(d, f"s{i}.json", content)
        assert not _run(d, f"s{i}.json").passed, content
    _write(d, "nest.json", '[{"a":{"b":1}}]')
    assert not _run(d, "nest.json", columns=["a.b"]).passed
    assert not _run(d, "nest.json",
                    column_types={"a": "int"}).passed
    # Empty containers are values (non-null) proving no type.
    _write(d, "empty.json", '[{"a":{}},{"a":[]}]')
    assert _run(d, "empty.json", columns=["a"],
                no_nulls_in=["a"]).passed
    for typename in ("int", "number", "bool", "string", "date"):
        assert not _run(d, "empty.json",
                        column_types={"a": typename}).passed, \
            typename


def test_column_name_twins():
    d = _tmp()
    _write(d, "case.csv", "ID,id,Id\n1,2,3\n")
    assert _run(d, "case.csv",
                columns=["ID", "id", "Id"]).passed
    assert not _run(d, "case.csv", columns=["iD"]).passed
    # CSV headers strip: whitespace twins are one duplicate.
    _write(d, "ws.csv", " id ,id\n1,2\n")
    assert not _run(d, "ws.csv", columns=["id"]).passed
    # NFC twins in JSON are distinct columns, receipt-suffixed.
    _write(d, "nfc.json",
           json.dumps([{"caf\u00e9": 1, "cafe\u0301": 2}]))
    result = _run(d, "nfc.json",
                  columns=["caf\u00e9", "cafe\u0301"])
    assert result.passed, result.failures
    assert result.evidence["columns"][1].endswith("#2")


def test_header_only_and_vacuous_no_nulls():
    d = _tmp()
    _write(d, "head.csv", "id,name\n")
    assert not _run(d, "head.csv").passed  # default min_rows 1
    assert _run(d, "head.csv", min_rows=0, columns=["id"],
                no_nulls_in=["id"]).passed
    assert not _run(d, "head.csv", min_rows=0,
                    no_nulls_in=["missing"]).passed
    _write(d, "empty.json", "[]")
    assert _run(d, "empty.json", min_rows=0).passed
    assert not _run(d, "empty.json", min_rows=0,
                    columns=["id"]).passed
    assert not _run(d, "empty.json", min_rows=0,
                    no_nulls_in=["id"]).passed


def test_type_boundaries():
    table = [
        ("date", "csv", "2024-02-29", True),
        ("date", "csv", "2026-02-29", False),
        ("date", "csv", "0001-01-01", True),
        ("date", "csv", "9999-12-31", True),
        ("date", "csv", "0000-01-01", False),
        ("date", "csv", "2026-01-02T24:00", False),
        ("date", "csv", "2026-01-02T23:59:60", False),
        ("date", "csv", "2026-01-02T10:00+24:00", False),
        ("date", "csv", "2026-01-02T10:00+14:00", True),
        ("date", "csv", "2026-01-02T10:00+5", False),
        ("date", "csv", "2026-01-02T10:00+05", True),
        ("date", "csv", "2026-1-2", False),
        ("date", "csv", "10:00", False),
        ("int", "csv", "+0", True),
        ("int", "csv", "007", True),
        ("int", "csv", " 42 ", True),
        ("int", "csv", "42.0", False),
        ("int", "csv", "\uff14\uff12", False),   # fullwidth digits
        ("int", "csv", "\u22121", False),        # unicode minus
        ("int", "csv", "1e3", False),
        ("number", "csv", ".5", True),
        ("number", "csv", "5.", True),
        ("number", "csv", "1e+5", True),
        ("number", "csv", "1e", False),
        ("number", "csv", "inf", False),
        ("number", "csv", "1_0", False),
        ("number", "csv", "1e999", False),
        ("bool", "csv", "TRUE", True),
        ("bool", "csv", " true ", True),
        ("bool", "csv", "yes", False),
        ("bool", "csv", "1", False),
        ("int", "json", 1, True),
        ("int", "json", 1.0, False),
        ("int", "json", True, False),
        ("int", "json", "42", False),
        ("number", "json", 1.5, True),
        ("number", "json", True, False),
        ("bool", "json", True, True),
        ("bool", "json", 1, False),
        ("string", "json", "x", True),
        ("string", "json", [], False),
    ]
    for typename, fmt, value, ok in table:
        assert _value_matches_type(value, typename, fmt) is ok, \
            (typename, fmt, value)


def test_huge_row_width():
    d = _tmp()
    cols = [f"c{i}" for i in range(5000)]
    _write(d, "wide.csv", ",".join(cols) + "\n"
           + ",".join(["1"] * 5000) + "\n")
    result = _run(d, "wide.csv", columns=["c4999"],
                  no_nulls_in=["c4999"],
                  column_types={"c4999": "int"})
    assert result.passed, result.failures
    assert result.evidence["column_count"] == 5000
    assert len(result.evidence["columns"]) == 100
    assert result.evidence["columns_truncated"] == 4900
    assert len(result.evidence["null_counts"]) == 100
    _write(d, "wide.json",
           json.dumps([{f"k{i}": i for i in range(5000)}]))
    result = _run(d, "wide.json", columns=["k4999"],
                  column_types={"k4999": "int"})
    assert result.passed, result.failures
    assert result.evidence["column_count"] == 5000


def test_duplicate_rows_no_uniqueness_field():
    d = _tmp()
    _write(d, "dup.csv", "id\n1\n1\n1\n")
    assert _run(d, "dup.csv", min_rows=3, columns=["id"]).passed
    try:
        parse_claim({"task": "t", "checks": [
            {"type": "data", "path": "dup.csv", "unique": True}]})
    except ClaimError:
        pass
    else:
        raise AssertionError("unique field accepted")


def test_evidence_identity_is_parsed_bytes():
    d = _tmp()
    content = "id,name\n1,x\n"
    _write(d, "real.csv", content)
    os.symlink(os.path.join(d, "real.csv"),
               os.path.join(d, "link.csv"))
    result = _run(d, "link.csv", columns=["id"])
    assert result.passed, result.failures
    assert result.evidence["is_symlink"] is True
    assert result.evidence["sha256"] == hashlib.sha256(
        content.encode()).hexdigest()
    assert result.evidence["bytes"] == len(content.encode())


def test_binary_formats_honest():
    d = _tmp()
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("xl/worksheets/sheet1.xml", "<x/>")
    cases = [
        ("a.parquet", b"PAR1" + b"\x15\x00" * 20 + b"PAR1"),
        ("a.arrow", b"ARROW1\x00\x00" + b"\xff" * 50),
        ("a.feather", b"ARROW1\x00\x00" + b"\xff" * 50),
        ("book.xlsx", buf.getvalue()),
        ("db.sqlite", b"SQLite format 3\x00" + b"\x00" * 100),
    ]
    for name, content in cases:
        _write(d, name, content)
        assert not _run(d, name).passed, name          # no infer
        assert not _run(d, name, format="csv").passed, name
        assert not _run(d, name, format="json").passed, name
    # Explicit format overrides the extension for text content:
    # the claim, not the filename, says how to parse.
    _write(d, "fake.parquet", "id\n1\n")
    assert _run(d, "fake.parquet", format="csv",
                columns=["id"]).passed
    _write(d, "fake.xlsx", "id,name\n1,x\n")
    assert _run(d, "fake.xlsx", format="csv",
                columns=["id"]).passed
    _write(d, "fake.sqlite", '[{"id":1}]')
    assert _run(d, "fake.sqlite", format="json",
                columns=["id"]).passed


def test_json_escaped_nul_is_a_value():
    d = _tmp()
    _write(d, "nul.json", '[{"id":1,"note":"a\\u0000b"}]')
    assert _run(d, "nul.json", columns=["id", "note"],
                no_nulls_in=["note"],
                column_types={"note": "string"}).passed
    _write(d, "nulkey.json", '[{"i\\u0000d":1}]')
    result = _run(d, "nulkey.json")
    assert result.passed, result.failures
    assert result.evidence["columns"] == ["i\\x00d"]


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
