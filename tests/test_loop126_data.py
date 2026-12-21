"""Loop-126 adversarial tests: data check round 6.

Bugs exposed and fixed here: credential masking recognised
separated labels only -- a column named password1 / passwordhash
/ secretkey / authkey / sessionid / token1 / dbpassword /
tokenvalue / creds / totp / recovery_code / database_url / dsn /
connection_string, a leet respelling (p@ssword, s3cret, t0ken),
or a squared-letter / small-caps PASSWORD printed its first
type-mismatch value verbatim (and the report receipt gate never
scanned pwd=/creds=/totp= at all); a lookalike null spelling
(fullwidth/circled/math/small-caps NULL, Greek-upsilon nUll,
fraction-slash n/a, fullwidth na) proved no_nulls_in while the
zero-width spelling was already null; an invisible-only blank
line (zero-width, ANSI colour alone) failed a JSONL dataset as
invalid JSON while CSV and whitespace blanks were skipped; a
400-digit CSV integer failed column_types number (float overflow)
while passing int, and a JSON int of the same size proves number;
a bidi-override split needle in logical order (SE<RLO>CRET)
passed not_contains because only the displayed-order view
(SETERC) was searched.

Pins for deliberate limits: compressed/binary bytes claimed as
CSV fail on decode/NUL, never parse; format inference reads the
last suffix only (dotfile/.bak cannot infer) while an explicit
format overrides the extension; JSONL/array confusion fails both
ways; a one-column text file is a literal one-column CSV and
proves no named columns; semicolon decimal-comma exports are
ragged, not sniffed; header-only CSV proves columns at
min_rows 0 while empty JSON/JSONL prove none; heterogeneous
JSON null counts are honest; duplicate/unsorted rows pass (no
uniqueness/sort/max_rows field exists -- claiming one is a claim
error); evidence carries no sample rows or min/max/mean stats;
UTF-16/32 BE BOMs are honoured; ambiguous dates and epochs are
not dates, ISO week/basic forms are; claim-layer duplicate
columns, NFC-twin subset spelling, and format "" are claim
errors; id beside id+zero-width are distinct columns and the
receipt escapes the twin.

Run: pytest tests/test_loop126_data.py OR
     python3 tests/test_loop126_data.py
"""
import codecs
import gzip
import json
import os
import sys
import tempfile
import zipfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.checks import run_check  # noqa: E402
from showproof.claim import ClaimError, parse_claim  # noqa: E402
from showproof.strength import _is_sensitive_key, redact_secrets  # noqa: E402

CANARY = "S3CR3T-VALUE-126"


def _tmp():
    return tempfile.mkdtemp(prefix="showproof-loop126-data-")


def _write(directory, name, data):
    path = os.path.join(directory, name)
    with open(path, "wb") as fh:
        fh.write(data if isinstance(data, bytes) else data.encode())
    return path


def _run(directory, name, **kw):
    return run_check({"type": "data", "path": name, **kw},
                     base_dir=directory)


# ------------------------------------------------- credential masking --

def test_credential_concatenated_digit_leet_names_mask():
    d = _tmp()
    squared = "".join(chr(0x1F170 + ord(c) - ord("A"))
                      for c in "PASSWORD")
    names = ["password1", "passwordhash", "secretkey", "authkey",
             "sessionid", "token1", "secret2", "pwd2", "pin1",
             "dbpassword", "admintoken", "tokenvalue", "creds",
             "cred", "totp", "mfa_code", "recovery_code",
             "backup_codes", "seed_phrase", "mnemonic", "dsn",
             "database_url", "connection_string", "pincode",
             "key1", "p@ssword", "passw0rd", "s3cret", "t0ken",
             squared, "\u1d18\u1d00ssword"]
    for i, name in enumerate(names):
        fn = f"c{i}.jsonl"
        _write(d, fn, json.dumps({name: CANARY}) + "\n")
        result = _run(d, fn, column_types={name: "int"})
        assert not result.passed, name
        assert CANARY not in " ".join(result.failures), \
            (name, result.failures)
        assert "***" in " ".join(result.failures), name
        # Nested under an innocuous column, same masking.
        _write(d, fn, json.dumps({"config": {name: CANARY}}) + "\n")
        result = _run(d, fn, column_types={"config": "int"})
        assert CANARY not in " ".join(result.failures), name
    # The receipt scrubber scans these labels too.
    for text in (f"creds={CANARY}", f"totp={CANARY}",
                 f"pwd={CANARY}", f"p@ssword={CANARY}",
                 f"s3cret={CANARY}", f"password1={CANARY}",
                 f"secretkey: {CANARY}",
                 f"recovery_code={CANARY}"):
        assert CANARY not in redact_secrets(text), text
    # Ordinary lookalike names stay unmasked.
    for name in ("author", "monkey", "keyboard", "secretary",
                 "tokenizer", "passwordless", "authentic",
                 "passage", "compass", "oauth", "hairpin", "spin",
                 "keynote", "donkey", "turnkey", "publickey",
                 "possession", "PWD", "OLDPWD"):
        assert not _is_sensitive_key(name), name
    for text in (f"author={CANARY}", f"passwordless={CANARY}",
                 f"tokenizer={CANARY}"):
        assert CANARY in redact_secrets(text), text


# ------------------------------------------------------------ nulls --

def test_lookalike_null_spellings_are_null():
    d = _tmp()
    spellings = ["\uff2e\uff35\uff2c\uff2c",          # fullwidth NULL
                 "\u24c3\u24ca\u24c1\u24c1",          # circled NULL
                 "\U0001d40d\U0001d414\U0001d40b\U0001d40b",
                 "\u0274\u1d1c\u029f\u029f",          # small-caps null
                 "n\u03c5ll",                          # Greek upsilon
                 "n\u2044a",                           # fraction slash
                 "\uff4e\uff41"]                       # fullwidth na
    for i, value in enumerate(spellings):
        _write(d, "n.csv", "a,b\n" + value + ",1\n")
        result = _run(d, "n.csv", columns=["a", "b"])
        assert result.evidence["null_counts"] == {"a": 1, "b": 0}, \
            (value, result.evidence)
        assert not _run(d, "n.csv", no_nulls_in=["a"]).passed, value
        _write(d, "n.jsonl", json.dumps({"a": value}) + "\n")
        assert not _run(d, "n.jsonl", no_nulls_in=["a"]).passed, value
    # Outside the documented set stays a real string value, leet
    # spellings included: folding is lookalikes, not fuzzy match.
    _write(d, "m.csv", "a\n<null>\nnull.\nnu11\nnulI\nN0NE\n-\n")
    result = _run(d, "m.csv", no_nulls_in=["a"],
                  column_types={"a": "string"})
    assert result.passed, result.failures
    assert result.evidence["null_counts"] == {"a": 0}


def test_jsonl_invisible_blank_lines_are_blank():
    d = _tmp()
    _write(d, "a.jsonl",
           '{"id":1}\n\u200b\n\x1b[31m\n\u00a0\n{"id":2}\n')
    result = _run(d, "a.jsonl", columns=["id"], min_rows=2)
    assert result.passed and result.evidence["rows"] == 2, \
        result.failures
    # Invisible padding around real content is not a blank line:
    # it still fails as invalid JSON, nothing is swallowed.
    _write(d, "b.jsonl", '{"id":1}\n\u200b{"id":2}\n')
    assert not _run(d, "b.jsonl", columns=["id"]).passed
    # CSV consistency: the same invisible lines are blank there.
    _write(d, "a.csv", "id\n1\n\u200b\n\x1b[31m\n2\n")
    result = _run(d, "a.csv", columns=["id"], min_rows=2)
    assert result.passed and result.evidence["rows"] == 2


def test_not_contains_bidi_override_both_orders():
    d = _tmp()
    # Logical order spells the needle split by an RLO override;
    # displayed order spells it reversed under the override.
    # Either reading is the forbidden text in the cell.
    _write(d, "a.jsonl", r'{"name": "SE\u202eCRET"}' + "\n")
    assert not _run(d, "a.jsonl",
                    not_contains=["SECRET"]).passed
    _write(d, "b.jsonl", r'{"name": "\u202eTERCES\u202c"}' + "\n")
    assert not _run(d, "b.jsonl",
                    not_contains=["SECRET"]).passed
    _write(d, "c.csv", "name\nSE\u202eCRET\n")
    assert not _run(d, "c.csv", not_contains=["SECRET"]).passed
    # Ordinary text beside an override still passes.
    _write(d, "e.jsonl", r'{"name": "hello\u202eworld"}' + "\n")
    assert _run(d, "e.jsonl", not_contains=["SECRET"]).passed


def test_csv_huge_integer_is_a_number():
    d = _tmp()
    _write(d, "big.csv", "a\n" + "9" * 400 + "\n-42\n")
    assert _run(d, "big.csv", column_types={"a": "int"}).passed
    assert _run(d, "big.csv", column_types={"a": "number"}).passed
    # Decimal/exponent forms still must fit a finite float.
    _write(d, "big2.csv", "a\n" + "9" * 400 + ".0\n")
    assert not _run(d, "big2.csv",
                    column_types={"a": "number"}).passed
    _write(d, "exp.csv", "a\n1e999\n")
    assert not _run(d, "exp.csv",
                    column_types={"a": "number"}).passed
    _write(d, "tiny.csv", "a\n1e-999\n")
    assert _run(d, "tiny.csv", column_types={"a": "number"}).passed


# ------------------------------------------------------- format pins --

def test_compressed_and_binary_claimed_csv_fail():
    d = _tmp()
    _write(d, "g.csv", gzip.compress(b"id,name\n1,x\n"))
    assert not _run(d, "g.csv", columns=["id"]).passed
    _write(d, "g.csv.gz", gzip.compress(b"id\n1\n"))
    assert not _run(d, "g.csv.gz", columns=["id"]).passed
    assert not _run(d, "g.csv.gz", format="csv",
                    columns=["id"]).passed
    with zipfile.ZipFile(os.path.join(d, "z.csv"), "w") as zf:
        zf.writestr("data.csv", "id\n1\n")
    assert not _run(d, "z.csv", columns=["id"]).passed
    _write(d, "p.csv", b"PAR1" + bytes(range(256)) * 2 + b"PAR1")
    assert not _run(d, "p.csv").passed


def test_format_inference_and_override_pins():
    d = _tmp()
    for name in (".csv", "data.csv.bak", "data"):
        _write(d, name, "id\n1\n")
        result = _run(d, name, columns=["id"])
        assert not result.passed, name
        assert "cannot infer data format" in result.failures[0]
    # Last suffix wins.
    _write(d, "data.json.csv", "id\n1\n")
    assert _run(d, "data.json.csv", columns=["id"]).passed
    _write(d, "data.csv.json", '[{"id":1}]')
    assert _run(d, "data.csv.json", columns=["id"]).passed
    # Explicit format overrides the extension (deliberate: the
    # claim, not the filename, says how to parse).
    _write(d, "x.json", "id,name\n1,x\n")
    assert _run(d, "x.json", format="csv",
                columns=["id"]).passed
    _write(d, "x.csv", '{"id":1}\n')
    assert _run(d, "x.csv", format="jsonl",
                columns=["id"]).passed
    # JSONL/array confusion fails both ways without an override.
    _write(d, "y.json", '{"id":1}\n{"id":2}\n')
    assert not _run(d, "y.json", columns=["id"]).passed
    _write(d, "y.jsonl", '[{"id":1},{"id":2}]')
    assert not _run(d, "y.jsonl", columns=["id"]).passed
    # A one-column text file is a literal one-column CSV: it
    # proves its literal header, never named columns inside it.
    _write(d, "j.csv", '{"id":1}\n{"id":2}\n')
    assert not _run(d, "j.csv", columns=["id"]).passed
    result = _run(d, "j.csv", columns=['{"id":1}'])
    assert result.passed and result.evidence["rows"] == 1
    # Semicolon decimal-comma export: ragged, not sniffed.
    _write(d, "eu.csv", "a;b\n1,5;2,5\n")
    assert not _run(d, "eu.csv", columns=["a", "b"]).passed


# -------------------------------------------------------- shape pins --

def test_shape_and_evidence_pins():
    d = _tmp()
    # Header-only CSV proves its columns at min_rows 0; empty
    # JSON/JSONL prove no columns at all.
    _write(d, "only.csv", "id,name\n")
    assert _run(d, "only.csv", min_rows=0, columns=["id"],
                no_nulls_in=["id"]).passed
    assert not _run(d, "only.csv", min_rows=0,
                    column_types={"id": "int"}).passed
    _write(d, "empty.jsonl", "")
    assert _run(d, "empty.jsonl", min_rows=0).passed
    assert not _run(d, "empty.jsonl", min_rows=0,
                    columns=["id"]).passed
    _write(d, "empty.json", "[]")
    assert not _run(d, "empty.json", min_rows=0,
                    columns=["id"]).passed
    # Heterogeneous JSON: missing keys are nulls, counted honestly.
    _write(d, "het.jsonl", '{"id":1,"x":1}\n{"id":2}\n{"id":3}\n')
    result = _run(d, "het.jsonl", columns=["x"])
    assert result.evidence["null_counts"] == {"id": 0, "x": 2}
    assert not _run(d, "het.jsonl", no_nulls_in=["x"]).passed
    # Duplicate and unsorted rows count; no uniqueness/sort/
    # ceiling field exists to claim otherwise.
    _write(d, "u.csv", "id\n3\n1\n1\n2\n")
    result = _run(d, "u.csv", min_rows=4,
                  column_types={"id": "int"})
    assert result.passed and result.evidence["rows"] == 4
    for extra in ({"sorted_by": "id"}, {"order": "asc"},
                  {"unique": ["id"]}, {"max_rows": 2}):
        try:
            parse_claim({"task": "t", "checks": [
                {"type": "data", "path": "u.csv", **extra}]})
        except ClaimError:
            pass
        else:
            raise AssertionError(f"{extra} accepted")
    # Evidence carries shape only: no sample rows, no stats that
    # could leak a credential column's min/max/mean.
    for key in ("sample", "rows_data", "min", "max", "mean",
                "stats"):
        assert key not in result.evidence, key
    # Blank lines before the header and at EOF are not rows.
    _write(d, "blanks.csv", "\n\nid,name\n1,x\n\n\n")
    result = _run(d, "blanks.csv", columns=["id"])
    assert result.passed and result.evidence["rows"] == 1
    # id beside id+zero-width: distinct columns, receipt escapes
    # the twin so it cannot read as a second id.
    _write(d, "twin.csv", "id,id\u200b\n1,2\n")
    result = _run(d, "twin.csv", columns=["id", "id\u200b"])
    assert result.passed, result.failures
    assert result.evidence["columns"] == ["id", "id\\u200b"]


def test_encoding_and_date_pins():
    d = _tmp()
    for name, bom, enc in [
            ("be16.csv", codecs.BOM_UTF16_BE, "utf-16-be"),
            ("be32.csv", codecs.BOM_UTF32_BE, "utf-32-be")]:
        _write(d, name, bom + "id,name\n1,x\n".encode(enc))
        assert _run(d, name, columns=["id"]).passed, name
    for value, ok in [("20260102", True), ("2026-W01-1", True),
                      ("2026-W01", True),
                      ("2026-01-02T12:00:00+05:00", True),
                      ("2026-01-02T12:00:00", True),
                      ("01/02/03", False), ("2026/01/02", False),
                      ("Jan 2 2026", False), ("1767225600", False),
                      ("2026-01-02T12:00:00,5", False),
                      ("2026-01-02T12:00:00+05:00[Europe/Paris]",
                       False)]:
        _write(d, "dt.csv", "a\n" + value + "\n")
        result = _run(d, "dt.csv", column_types={"a": "date"})
        assert result.passed is ok, (value, result.failures)


def test_claim_layer_data_pins():
    for check in (
            {"type": "data", "path": "x.csv",
             "columns": ["id", "id"]},
            # Subset spelling is exact at the claim layer: an NFC
            # twin in no_nulls_in is not the columns entry.
            {"type": "data", "path": "x.csv",
             "columns": ["caf\u00e9"],
             "no_nulls_in": ["cafe\u0301"]},
            {"type": "data", "path": "x.csv", "format": ""}):
        try:
            parse_claim({"task": "t", "checks": [check]})
        except ClaimError:
            pass
        else:
            raise AssertionError(f"{check} accepted")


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
