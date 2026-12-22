"""Loop-282 adversarial tests: data check round 11.

Bugs exposed and fixed here:
- Distinct-row canon used Decimal.normalize(), whose 28-digit
  context precision collapsed distinct high-precision decimals
  into one canonical row (a 50-row dataset floored at 1 distinct
  and could be gutted to a single record); grouped numerals
  ("1,000" / "1 000" / "1_000") and padding with private-use /
  unassigned / skin-tone codepoints (invisible to every other
  reader in the system) minted distinct rows from one record.
- PII/secret shapes glued to a word character
  ("note_123-45-6789_x" as a header or cell) leaked verbatim in
  evidence/failures and scaffolded into shared claims: the
  \\b anchors never matched there. Digit-only boundaries plus
  telegram/Bearer/Basic shapes now mask on data surfaces, with
  an overshoot retry for a glued IBAN suffix and bounded email
  patterns (the unbounded local part rescanned a huge field
  from every position).
- A credential duplicated as a substring of a header name past
  the 256-value scrub cap leaked in evidence columns (failures
  already masked it); a splitter-respelled duplicate leaked in
  the type-mismatch example. Exact forms now mask on every
  quoted surface, truncation straddles included.
- Masking a huge mismatch example / header name whole hung the
  check in the shaped scan (200KB hex field); shown surfaces
  mask a 512-char window, which covers every shape that can
  reach the shown cut.

Pins: type lies (comma-fraction/week/basic datetimes prove
date, 24:00 and offset-less Z do not, grouped/hex/underscore
numerals are not int/number, huge decimal is not a finite
number), duplicate/twin headers, encoding/BOM shapes, quoted
bombs, ragged rows, null spellings outside the documented set,
padding near-duplicates staying distinct, bounds, and anchors.

Run: pytest tests/test_loop282_data.py OR
     python3 tests/test_loop282_data.py
"""
import hashlib
import json
import os
import re
import sys
import tempfile
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.checks import (  # noqa: E402
    _is_null, _mask_pii_text, _mask_secret_shaped_text,
    _value_matches_type, run_check)
from showproof.claim import ClaimError, load_claim, parse_claim  # noqa: E402
from showproof.scaffold import (  # noqa: E402
    ScaffoldError, _canon_value, scaffold_from_artifact)
from showproof.strength import proof_strength  # noqa: E402
from showproof.templates import TEMPLATE_NAMES, get_template  # noqa: E402

ROOT = os.path.join(os.path.dirname(__file__), "..")


def _tmp():
    return tempfile.mkdtemp(prefix="showproof-loop282-data-")


def _write(directory, name, data):
    path = os.path.join(directory, name)
    with open(path, "wb") as fh:
        fh.write(data if isinstance(data, bytes) else data.encode())
    return path


def _run(directory, name, **kw):
    return run_check({"type": "data", "path": name, **kw},
                     base_dir=directory)


def _scaffold(directory, name, content):
    path = _write(directory, name, content)
    claim = scaffold_from_artifact(
        path, os.path.join(directory, "claim.json"), task="t")
    own = [run_check(check, base_dir=directory).passed
           for check in claim["checks"]]
    assert all(own), (name, own)
    return claim


def _after(directory, name, claim, content):
    _write(directory, name, content)
    return [(check["type"],
             run_check(check, base_dir=directory).passed)
            for check in claim["checks"]]


# ------------------------------------------------ distinct canon --

def test_canon_high_precision_decimals_stay_distinct():
    assert _canon_value("123456789012345678901234567890.5") != \
        _canon_value("123456789012345678901234567891.5")
    assert _canon_value("1.0000000000000000000000000001") != \
        _canon_value("1.0000000000000000000000000002")
    # Exact respellings still fold.
    assert _canon_value("1.50") == _canon_value("1.5")
    assert _canon_value("-0.0") == _canon_value("0")
    assert _canon_value("1e16") == _canon_value("10000000000000000")
    assert _canon_value("0.00001") == _canon_value("1e-05")
    assert _canon_value("1.5e999") == _canon_value("15e998")


def test_canon_grouped_numerals_and_invisible_padding_fold():
    for spelling in ("1,000", "1 000", "1_000", "1000.0"):
        assert _canon_value(spelling) == _canon_value(1000), spelling
    assert _canon_value("1,000.50") == _canon_value("1000.5")
    # Not folded: decimal comma, hex, currency, percent, yes/no.
    for other, base in (("1,5", "1.5"), ("0x10", "16"),
                        ("$100", "100"), ("50%", "0.5"),
                        ("yes", "true")):
        assert _canon_value(other) != _canon_value(base), other
    base = {"id": 1, "name": "person1"}
    for pad in ("\u0378", "\ue000", "\U0001f3fb", "\u200b"):
        variant = {"id": 1, "name": "person1" + pad}
        assert _canon_value(variant) == _canon_value(base), repr(pad)


def test_gutted_dataset_padded_with_invisible_codepoints_fails():
    d = _tmp()
    rows = [{"id": 1, "name": f"person{i}"} for i in range(20)]
    claim = _scaffold(
        d, "d.jsonl",
        "\n".join(json.dumps(r) for r in rows) + "\n")
    for pad in ("\u0378", "\ue000", "\U0001f3fb"):
        gutted = [{"id": 1, "name": "person0" + pad * i}
                  for i in range(20)]
        result = _after(
            d, "d.jsonl", claim,
            "\n".join(json.dumps(r) for r in gutted) + "\n")
        assert ("command", False) in result, (repr(pad), result)


def test_padding_near_duplicates_stay_distinct():
    # Visible padding is content: trailing punctuation, an
    # accent, a combining mark, an emoji all mint a distinct
    # row (the floor is computed from the same canon, so a
    # legit dataset differing only that way passes its own).
    base = _canon_value({"name": "person1"})
    for variant in ("person1.", "person1!", "pers\u00f3n1",
                    "person1\u0301", "person1\U0001f600",
                    "person-1", "person_1"):
        assert _canon_value({"name": variant}) != base, variant


# --------------------------------------------------- glued masking --

_GLUED = {
    "ssn": "123-45-6789",
    "card": "4111 1111 1111 1111",
    "cardbare": "4111111111111111",
    "iban": "DE89370400440532013000",
    "tg": "123456:AA" + "a" * 33,
    "bearer": "Bearer " + "a" * 20,
    "basic": "Basic QUJDREVGR0hJSktMTU5PUA==",
    "email": "jane.doe@example.com",
}


def test_glued_pii_and_token_shapes_mask():
    for label, secret in _GLUED.items():
        for glue in ("{}", "note_{}_x", "x{}y", "note {} end",
                     "({})", "id={};"):
            out = _mask_secret_shaped_text(glue.format(secret))
            assert secret not in out, (label, glue, out)
    # Longer digit sequences are not the shape: a 5-digit SSN
    # serial and an unissued area stay readable.
    assert _mask_secret_shaped_text("order 123-45-67890") == \
        "order 123-45-67890"
    assert _mask_secret_shaped_text("666-45-6789") == "666-45-6789"
    # The data PII pass itself keeps Basic prose readable (the
    # value needs a digit/+/=, like the token pattern).
    assert _mask_pii_text("basic characterization notes") == \
        "basic characterization notes"


def test_glued_pii_header_cell_and_scaffold_parity():
    for label, secret in _GLUED.items():
        if label in ("bearer", "basic"):
            continue  # space in the shape: not a header name
        d = _tmp()
        _write(d, "h.csv", f'"note_{secret}_x",v\n1,2\n')
        result = _run(d, "h.csv", columns=["missing"])
        blob = json.dumps(result.evidence) + " ".join(result.failures)
        assert secret not in blob, (label, blob)
        _write(d, "c.csv", f'v\n"note_{secret}_x"\n')
        result = _run(d, "c.csv", column_types={"v": "int"})
        assert secret not in " ".join(result.failures), label
        # Scaffold must refuse the glued header, not copy it
        # into a shared claim.
        path = _write(d, "s.csv", f'"note_{secret}_x",v\n1,2\n3,4\n')
        try:
            scaffold_from_artifact(
                path, os.path.join(d, "claim.json"), task="t")
        except ScaffoldError:
            pass
        else:
            raise AssertionError(f"scaffold accepted {label} header")


def test_credential_substring_in_header_past_scrub_cap_masks():
    d = _tmp()
    passwords = [hashlib.sha256(f"pw-{i}".encode()).hexdigest()[:20]
                 for i in range(300)]
    target = passwords[299]
    _write(d, "d.csv", f"password,note_{target}_x\n"
           + "\n".join(p + ",y" for p in passwords) + "\n")
    result = _run(d, "d.csv", columns=["missing"])
    blob = json.dumps(result.evidence) + " ".join(result.failures)
    assert target not in blob, blob
    assert result.evidence["columns"][1] == "note_***_x"
    # Short PIN substring in a header masks the same way.
    _write(d, "p.csv", "pin,note_8472_x\n8472,a\n1234,b\n")
    result = _run(d, "p.csv")
    assert result.evidence["columns"][1] == "note_***_x"


def test_split_credential_duplicate_in_example_masks():
    d = _tmp()
    _write(d, "d.jsonl",
           '{"password":"hunter2secret",'
           '"note":"hunter2\\u200bsecret"}\n'
           '{"password":"otherpass99","note":"x"}\n')
    result = _run(d, "d.jsonl", column_types={"note": "int"})
    assert "hunter2" not in " ".join(result.failures), result.failures
    assert "(first: ***)" in result.failures[0]


# ------------------------------------------------------ huge fields --

def test_huge_field_example_and_header_do_not_hang():
    d = _tmp()
    for label, content, kw in (
            ("digit", "v\n" + "1" * 200000 + ".5\n",
             {"column_types": {"v": "number"}}),
            ("hex", "v\n" + "0123456789abcdef" * 12500 + "\n",
             {"column_types": {"v": "int"}}),
            ("at", "v\n" + "x" * 100000 + "@" + "y" * 100000 + "\n",
             {"column_types": {"v": "int"}}),
            ("header", "x" * 200000 + ",v\n1,2\n",
             {"columns": ["missing"]})):
        _write(d, "d.csv", content)
        start = time.time()
        result = _run(d, "d.csv", **kw)
        elapsed = time.time() - start
        assert not result.passed, label
        # Masking the whole field hung for minutes; the shown
        # window settles in well under this bound.
        assert elapsed < 10, (label, elapsed)
    # Truncation count states the real cell size.
    _write(d, "d.csv", "v\n" + "1" * 200000 + ".5\n")
    result = _run(d, "d.csv", column_types={"v": "number"})
    assert "...<+199922 chars>" in result.failures[0]


# ------------------------------------------------------------ types --

def test_type_lies_boundaries():
    date_ok = ("2026-01-02", "20260102", "2026-W01-5",
               "2026-01-02T12:00:00,5", "2026-W01-5T12:00:00",
               "20260102T120000", "2026-01-02T12:00:00+0000",
               "2026-01-02T12:00:00+00", "2026-01-02t12:00:00z")
    for value in date_ok:
        assert _value_matches_type(value, "date", "csv"), value
    for value in ("2026-01-02T24:00:00", "2026-02-29",
                  "2026-01-02Z", "01/02/2026", "Jan 2, 2026",
                  "2026-01-02T12:00:60"):
        assert not _value_matches_type(value, "date", "csv"), value
    for value, typename in (("1_000", "int"), ("1,000", "int"),
                            ("\uff11\uff12", "int"), ("0x10", "number"),
                            ("1e999", "number"), ("yes", "bool"),
                            ("1", "bool")):
        assert not _value_matches_type(value, typename, "csv"), value
    assert _value_matches_type("1e-999", "number", "csv")
    assert _value_matches_type(".5", "number", "csv")
    # A huge integer literal is a number; a huge decimal is not
    # a finite float.
    d = _tmp()
    _write(d, "d.csv", "v\n" + "9" * 5000 + "\n")
    assert _run(d, "d.csv", column_types={"v": "number"}).passed
    _write(d, "d.csv", "v\n" + "9" * 5000 + ".5\n")
    assert not _run(d, "d.csv", column_types={"v": "number"}).passed


def test_null_spellings_outside_documented_set_stay_values():
    for value in ("<NA>", "#N/A", "-", "--", "?", "missing",
                  "unknown", "N / A", "null;", "(null)", "\\N",
                  "n.a."):
        assert not _is_null(value), value
    for value in ("", "null", "NULL", "n/a", "NaN", "nil",
                  "\u00a0null\u00a0", "null\u200b"):
        assert _is_null(value), repr(value)


# ------------------------------------------- duplicates and renames --

def test_twin_headers_pass_with_disambiguated_evidence():
    d = _tmp()
    for label, content in (
            ("nfc", "caf\u00e9,cafe\u0301\n1,2\n3,4\n"),
            ("homoglyph", "id,\u0456d\n1,2\n3,4\n"),
            ("case", "ID,id\n1,2\n3,4\n")):
        claim = _scaffold(d, "d.csv", content)
        result = _run(d, "d.csv")
        assert result.passed, label
        assert len(set(result.evidence["columns"])) == 2, \
            (label, result.evidence["columns"])
        assert claim["checks"][0]["columns"] is not None
    # Exact duplicate keys in JSON/JSONL fail the parse.
    _write(d, "d.json", '[{"id":1,"id":2}]')
    assert not _run(d, "d.json").passed
    _write(d, "d.jsonl", '{"id":1,"id":2}\n')
    assert not _run(d, "d.jsonl").passed


def test_renamed_or_added_column_fails_scaffolded_claim():
    d = _tmp()
    claim = _scaffold(d, "d.jsonl",
                      '{"id":1,"name":"a"}\n{"id":2,"name":"b"}\n')
    for label, content in (
            ("case rename", '{"id":1,"Name":"a"}\n'
                            '{"id":2,"Name":"b"}\n'),
            ("junk column", '{"id":1,"name":"a","junk":0}\n'
                            '{"id":2,"name":"b","junk":0}\n'),
            ("dropped column", '{"id":1}\n{"id":2}\n')):
        result = _after(d, "d.jsonl", claim, content)
        assert not all(passed for _t, passed in result), \
            (label, result)


# ---------------------------------------------- encoding and quotes --

def test_encoding_and_bom_shapes():
    d = _tmp()
    cases = (
        ("utf16 csv", "d.csv",
         "id,name\n1,a\n2,b\n".encode("utf-16"), True),
        ("utf32 csv", "d.csv",
         "id,name\n1,a\n".encode("utf-32"), True),
        ("utf16 no bom", "d.csv",
         "id,name\n1,a\n".encode("utf-16-le"), False),
        ("utf8 bom jsonl", "d.jsonl",
         b'\xef\xbb\xbf{"id":1}\n{"id":2}\n', True),
        ("double bom jsonl", "d.jsonl",
         b'\xef\xbb\xbf\xef\xbb\xbf{"id":1}\n', False),
        ("bom line2 jsonl", "d.jsonl",
         b'{"id":1}\n\xef\xbb\xbf{"id":2}\n', False),
        ("latin1 csv", "d.csv", b"id,name\n1,caf\xe9\n", False),
        ("overlong utf8", "d.csv", b"id,name\n1,\xc0\xaf\n", False),
        ("cr only csv", "d.csv", "id,name\r1,a\r2,b\r", True),
        ("cr only jsonl", "d.jsonl", '{"id":1}\r{"id":2}\r', True),
        ("u2028 in jsonl string", "d.jsonl",
         '{"id":1,"n":"a\u2028b"}\n{"id":2,"n":"c"}\n', True),
    )
    for label, name, content, want in cases:
        _write(d, name, content)
        assert _run(d, name).passed is want, label


def test_quoted_bombs_and_ragged_rows():
    d = _tmp()
    cases = (
        ("unclosed quote", 'id,n\n1,"abc\n2,def\n', False),
        ("junk after quote", 'id,n\n1,"a"x\n2,c\n', False),
        ("escaped quotes", 'id,n\n1,"a""b"\n2,c\n', True),
        ("embedded newline", 'id,n\n1,"a\nb"\n2,c\n', True),
        ("ragged short", "id,n,v\n1,a\n2,b,3\n", False),
        ("ragged long", "id,n\n1,a,extra\n2,b\n", False),
        ("trailing delim header", "id,n,\n1,a,\n", False),
        ("all-empty row counts", "id,n\n,\n1,a\n", True),
    )
    for label, content, want in cases:
        _write(d, "d.csv", content)
        assert _run(d, "d.csv").passed is want, label
    # The all-empty row is a row of nulls, not skipped.
    _write(d, "d.csv", "id,n\n,\n1,a\n")
    result = _run(d, "d.csv", no_nulls_in=["id"])
    assert not result.passed
    assert result.evidence["rows"] == 2


# ------------------------------------------------------------ bounds --

def test_claim_bounds_and_nfc_subset():
    # Subset spelling is exact at the claim layer (loop126 pin):
    # a decomposed no_nulls_in twin is not the columns entry,
    # even though the engine resolves NFC names against data.
    for check in (
            {"type": "data", "path": "d.csv",
             "columns": ["caf\u00e9"],
             "no_nulls_in": ["cafe\u0301"]},
            {"type": "data", "path": "d.csv",
             "columns": ["caf\u00e9"],
             "column_types": {"cafe\u0301": "int"}},
            {"type": "data", "path": "d.csv", "columns": ["id"],
             "no_nulls_in": ["nope"]},
            {"type": "data", "path": "d.csv", "columns": ["id"],
             "column_types": {"nope": "int"}},
            {"type": "data", "path": "d.csv", "min_rows": -1},
            {"type": "data", "path": "d.csv", "max_rows": 5}):
        try:
            parse_claim({"checks": [check]})
        except ClaimError:
            pass
        else:
            raise AssertionError(f"claim accepted {check}")
    # min_rows is a floor only; 0 is claimable and a header-only
    # CSV then passes (scaffold never emits it).
    d = _tmp()
    _write(d, "d.csv", "id,name\n")
    assert _run(d, "d.csv", min_rows=0).passed
    assert not _run(d, "d.csv").passed


def test_anchors():
    demo = proof_strength(load_claim(os.path.join(
        ROOT, "examples", "demo", "real.claim.json")))
    assert demo["score"] == 98, demo
    # examples/junks is a local-only fixture (git-ignored, absent
    # from the public export): pin its score where it exists,
    # never fail a clean checkout for lacking it.
    junk_path = os.path.join(
        ROOT, "examples", "junks", "junk-01-bouncing-ball",
        "claim.json")
    if os.path.exists(junk_path):
        junk = proof_strength(load_claim(junk_path))
        assert junk["score"] == 100, junk
    exact = {"code": 91, "video": 100, "web": 98, "api": 91,
             "document": 80, "data": 87}
    for name in TEMPLATE_NAMES:
        raw = proof_strength(get_template(name))
        assert raw["score"] == 49, (name, raw)
        blob = re.sub(r"REPLACE_ME[A-Z_]*",
                      "a realistic filled value here",
                      json.dumps(get_template(name)))
        filled = proof_strength(json.loads(blob))
        assert filled["score"] == exact[name], (name, filled)


if __name__ == "__main__":
    for name, fn in sorted(list(globals().items())):
        if name.startswith("test_"):
            fn()
            print("ok", name)
