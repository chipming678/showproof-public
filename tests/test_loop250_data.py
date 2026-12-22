"""Loop-250 adversarial tests: data check round 10.

Bugs exposed and fixed here: scaffold distinct-row counting was
still syntactic for lookalike respellings -- one record copied
with a Cyrillic homoglyph, a variation selector, a braille
blank, fullwidth/Arabic-Indic digits, an ANSI colour split, or
its date respelled basic/week/ordinal or as a midnight datetime
in another offset counted as many distinct rows and PASSed the
scaffolded claim on a gutted dataset. Canonical form now folds
NFKC + the checks confusables + default-ignorables and
normalizes date/instant spellings (aware datetimes to UTC).
The recount also had no schema pin: adding a junk column (JSON/
JSONL, or a short CSV header the verbatim pin skips) or
reordering CSV columns PASSed every scaffolded check; the
recount now digests the canonical column names (ordered for
CSV, a set for JSON/JSONL). And the recount's blank-line rule
had drifted from the parser's: an invisible-only JSONL blank
crashed it (the scaffolded claim FAILed its own artifact) and a
zero-width CSV blank inflated its row count. A 60k-column header
also paid seconds masking every column name for an
actual-columns list that prints at most eight.

Pins: type-inference boundaries (leading zeros are ints,
locale/hex/underscore/fullwidth numerals are not, 1e-999 is a
finite number literal while 1e999 is not, yes/1 are not bool,
basic/week dates prove date while slash dates and leap seconds
do not), null spellings outside the documented set stay values,
quoted-field/ragged/BOM shapes, duplicate and twin headers,
claim-layer bounds contradictions, header-vs-cell PII masking
parity, and anchors.

Run: pytest tests/test_loop250_data.py OR
     python3 tests/test_loop250_data.py
"""
import json
import os
import re
import sys
import tempfile
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.checks import (  # noqa: E402
    _CONFUSABLES, _is_null, _value_matches_type, run_check)
from showproof.claim import ClaimError, parse_claim  # noqa: E402
from showproof.scaffold import (  # noqa: E402
    _canon_value, scaffold_from_artifact)
from showproof.strength import proof_strength  # noqa: E402
from showproof.templates import TEMPLATE_NAMES, get_template  # noqa: E402
from showproof.claim import load_claim  # noqa: E402

ROOT = os.path.join(os.path.dirname(__file__), "..")


def _tmp():
    return tempfile.mkdtemp(prefix="showproof-loop250-data-")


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

def test_canon_lookalike_respellings_count_once():
    base = {"id": 1, "name": "person1", "when": "2026-01-02",
            "v": None}
    variants = [
        {"id": 1, "name": "pers\u043en1", "when": "2026-01-02"},
        {"id": 1, "name": "person1\ufe0f", "when": "2026-01-02"},
        {"id": 1, "name": "person1\u2800", "when": "2026-01-02"},
        {"id": 1, "name": "per\x1b[31mson1", "when": "2026-01-02"},
        {"id": "\uff11", "name": "person1", "when": "2026-01-02"},
        {"id": "\u0661", "name": "person1", "when": "2026-01-02"},
        {"id": 1, "name": "\uff50erson1", "when": "2026-01-02"},
        {"id": 1, "name": "person1", "when": "20260102"},
        {"id": 1, "name": "person1", "when": "2026-002"},
        {"id": 1, "name": "person1",
         "when": "2026-01-02T00:00:00Z"},
        {"id": 1, "name": "person1",
         "when": "2026-01-02T01:00:00+01:00"},
        {"id": 1, "name": "person1", "when": "2026-01-02",
         "v": "\uff2e\uff35\uff2c\uff2c"},
    ]
    for variant in variants:
        assert _canon_value(variant) == _canon_value(base), variant
    # One instant, two offset spellings; naive wall time differs.
    assert _canon_value("2026-01-02T12:00:00+02:00") == \
        _canon_value("2026-01-02T10:00:00Z")
    assert _canon_value("2026-01-02T12:00:00") != \
        _canon_value("2026-01-02T12:00:00Z")
    # Week date of the same day (2026-01-02 is 2026-W01-5).
    assert _canon_value("2026-W01-5") == _canon_value("2026-01-02")
    # Float/int/string spellings of a large round number agree.
    assert _canon_value(1e16) == _canon_value("10000000000000000")
    assert _canon_value(float("nan")) == ("null",)
    # Documented non-null spellings and visible decoration stay
    # distinct values, as do hex/underscore/yes respellings.
    for other in ("-", "<null>", "missing", "0x1", "1_0", "yes"):
        assert _canon_value(other) != _canon_value(None), other
    assert _canon_value("person1\u0301") != _canon_value("person1")
    assert _canon_value(True) != _canon_value(1)


def test_canon_confusables_mirror_checks():
    for code, folded in _CONFUSABLES.items():
        assert _canon_value(chr(code)) == _canon_value(folded), \
            hex(code)


def test_scaffold_lookalike_copies_fail_distinct_floor():
    d = _tmp()
    rows = [{"id": i, "name": f"person{i}", "when": "2026-01-02"}
            for i in range(10)]
    claim = _scaffold(d, "a.jsonl",
                      "\n".join(json.dumps(r) for r in rows) + "\n")
    copies = [
        {"id": 0, "name": "person0", "when": "2026-01-02"},
        {"id": 0, "name": "pers\u043en0", "when": "20260102"},
        {"id": "\uff10", "name": "person0\ufe0f",
         "when": "2026-002"},
        {"id": 0, "name": "PERSON0\u2800",
         "when": "2026-01-02T00:00:00Z"},
        {"id": 0.0, "name": "person0",
         "when": "2026-01-02T01:00:00+01:00"},
    ] * 2
    after = _after(d, "a.jsonl", claim,
                   "\n".join(json.dumps(r) for r in copies) + "\n")
    assert not all(passed for _type, passed in after), after
    assert ("command", False) in after, after


# ------------------------------------------------- schema pinning --

def test_scaffold_schema_drift_fails():
    d = _tmp()
    rows = [{"id": i, "name": f"person{i}"} for i in range(10)]
    claim = _scaffold(d, "a.jsonl",
                      "\n".join(json.dumps(r) for r in rows) + "\n")
    # Extra column: the data subset claim passes, recount fails.
    after = _after(d, "a.jsonl", claim, "\n".join(
        json.dumps({**r, "junk": 999}) for r in rows) + "\n")
    assert ("command", False) in after, after
    # Key reorder is not drift for JSONL.
    after = _after(d, "a.jsonl", claim, "\n".join(
        json.dumps({"name": r["name"], "id": r["id"]})
        for r in rows) + "\n")
    assert all(passed for _type, passed in after), after
    # Short CSV header (no verbatim pin): reorder and extra
    # column both fail the recount schema digest.
    claim = _scaffold(d, "b.csv", "id,x\n" + "\n".join(
        f"{i},v{i}" for i in range(10)) + "\n")
    after = _after(d, "b.csv", claim, "x,id\n" + "\n".join(
        f"v{i},{i}" for i in range(10)) + "\n")
    assert ("command", False) in after, after
    after = _after(d, "b.csv", claim, "id,x,junk\n" + "\n".join(
        f"{i},v{i},9" for i in range(10)) + "\n")
    assert ("command", False) in after, after
    # Case rename: recount canon folds case, but the data
    # check's exact column claim still fails overall.
    after = _after(d, "b.csv", claim, "ID,x\n" + "\n".join(
        f"{i},v{i}" for i in range(10)) + "\n")
    assert not all(passed for _type, passed in after), after


def test_recount_invisible_blank_lines_match_parser():
    d = _tmp()
    rows = [{"id": i, "name": f"person{i}"} for i in range(10)]
    body = "\n".join(json.dumps(r) for r in rows) + "\n"
    # Scaffolded on a file already carrying an invisible blank:
    # its own claim must pass (the recount used to crash on it).
    claim = _scaffold(d, "a.jsonl", "\u200b\n" + body + "\ufe0f\n")
    after = _after(d, "a.jsonl", claim, body)
    assert all(passed for _type, passed in after), after
    # CSV zero-width blank is not a recount row either.
    claim = _scaffold(d, "b.csv", "id,x\n" + "\n".join(
        f"{i},v{i}" for i in range(10)) + "\n\u200b\n")
    after = _after(d, "b.csv", claim, "id,x\n" + "\n".join(
        f"{i},v{i}" for i in range(10)) + "\n")
    assert all(passed for _type, passed in after), after


# -------------------------------------------------------- type pins --

def test_type_inference_boundaries():
    m = _value_matches_type
    assert m("007", "int", "csv") and m("+0", "int", "csv")
    assert m("-0", "int", "csv") and m("42\u00a0", "int", "csv")
    for bad in ("\u0663\u0664", "\uff14\uff12", "\u200b42",
                "1_000", "0x10"):
        assert not m(bad, "int", "csv"), bad
    assert m("1e-999", "number", "csv")  # finite literal
    assert m(".5", "number", "csv") and m("5.", "number", "csv")
    for bad in ("1e999", "1,000", "1.000,5", "inf", "NaN", "1e"):
        assert not m(bad, "number", "csv"), bad
    assert m("TRUE", "bool", "csv")
    assert not m("yes", "bool", "csv")
    assert not m("1", "bool", "csv")
    for good in ("20260102", "2026-W01-5", "2024-02-29",
                 "2026-01-02T12:00:00,5", "2026-01-02t12:00z",
                 "2026-01-02 12:00", "2026-01-02T12"):
        assert m(good, "date", "csv"), good
    for bad in ("2026-02-29", "0000-01-01", "2026-01-02T12:00:60",
                "2026-01-02T12:00+24:00", "2026/01/02",
                "01/02/2026", "2026-1-2", "2026-001"):
        assert not m(bad, "date", "csv"), bad
    assert not m(True, "int", "json")
    assert not m("42", "int", "json")
    # Null set is the documented one only.
    for value in ("-", "--", "<null>", "null.", "missing",
                  "unknown", "(null)", "#N/A"):
        assert not _is_null(value), value
    assert _is_null("nil") and _is_null("NaN")
    assert _is_null(" \u2800 ") and _is_null("\ufe0f")


def test_quoted_ragged_and_encoding_pins():
    d = _tmp()
    cases = [
        ("q1.csv", 'id,note\n1,"a\nb"\n2,c\n', 2, True),
        ("q2.csv", 'id,note\n1,"a"b\n', 0, False),
        ("q3.csv", 'id,note\n1,a"b\n', 1, True),
        ("q4.csv", 'id,note\n1,"a""b"\n', 1, True),
        ("q5.csv", "id,note\n1,a,\n", 0, False),
        ("q6.csv", "id,note,\n1,a,b\n", 1, False),
        ("q7.csv", "id,note\n1\n", 0, False),
        ("q8.csv", 'id,note\n"",x\n', 1, True),
        ("q9.csv", "id\n\u200b\n1\n", 1, True),
        ("t9.csv", b"id,name\r1,bob\r2,ann\r", 2, True),
        ("t13.csv", b"\xff\xfe" + "id,name\n1,bob\n".encode(
            "utf-16le"), 1, True),
        ("t14.csv", "id,name\n1,bob\n".encode("utf-16le"), 0, False),
        ("t15.jsonl", b"\xef\xbb\xbf{\"id\":1}\n", 1, True),
        ("t16.jsonl", b"\xef\xbb\xbf\xef\xbb\xbf{\"id\":1}\n",
         0, False),
        ("t11.jsonl", '{"id":1}\r{"id":2}\r', 2, True),
    ]
    for name, data, rows, ok in cases:
        _write(d, name, data)
        result = _run(d, name)
        assert result.evidence.get("rows") == rows, (name, result)
        assert result.passed == ok, (name, result.failures)


def test_duplicate_and_twin_headers():
    d = _tmp()
    _write(d, "t1.csv", "ID,id\n1,2\n")
    assert _run(d, "t1.csv", columns=["ID", "id"]).passed
    _write(d, "t2.csv", "caf\u00e9,cafe\u0301\n1,2\n")
    result = _run(d, "t2.csv",
                  columns=["caf\u00e9", "cafe\u0301"])
    assert result.passed, result.failures
    assert result.evidence["columns"][1].endswith("#2")
    _write(d, "t3.csv", "id, id \n1,2\n")
    assert not _run(d, "t3.csv").passed
    _write(d, "t4.jsonl", '{"id":1,"id":2}\n')
    assert not _run(d, "t4.jsonl").passed
    _write(d, "t6.csv", "id\tname\n1\tbob\n")
    result = _run(d, "t6.csv", columns=["id\tname"])
    assert result.passed, result.failures
    _write(d, "t7.tsv", "id\tname\n1\tbob\n")
    assert not _run(d, "t7.tsv").passed
    _write(d, "t8.parquet", b"PAR1" + b"\x15\x04" * 8 + b"PAR1")
    assert not _run(d, "t8.parquet").passed


def test_claim_bounds_contradictions():
    bad = [
        {"min_rows": -1}, {"min_rows": True}, {"min_rows": 1.5},
        {"columns": ["id", "id"]},
        {"columns": ["id"], "no_nulls_in": ["name"]},
        {"columns": ["id"], "column_types": {"name": "int"}},
        {"column_types": {"id": "integer"}},
        {"columns": "id"}, {"no_nulls_in": ["id", "id"]},
        {"format": "tsv"}, {"max_rows": 5},
    ]
    for extra in bad:
        check = {"type": "data", "path": "a.csv", **extra}
        try:
            parse_claim({"task": "t", "checks": [check]})
        except ClaimError:
            continue
        raise AssertionError(f"claim accepted {extra}")


def test_header_cell_masking_parity():
    d = _tmp()
    _write(d, "h1.csv", "jane.doe@example.com,note\nx,hello\n")
    result = _run(d, "h1.csv", columns=["missing"])
    assert result.evidence["columns"][0] == "j***@example.com"
    assert "jane.doe" not in " ".join(result.failures)
    _write(d, "h2.csv", "id,note\n1,jane.doe@example.com\n")
    result = _run(d, "h2.csv", column_types={"note": "int"})
    assert "j***@example.com" in " ".join(result.failures)
    assert "jane.doe" not in " ".join(result.failures)
    _write(d, "h3.csv", "password,note\nhunter2secret,hello\n")
    result = _run(d, "h3.csv",
                  column_types={"note": "int", "password": "int"})
    assert result.evidence["columns"][0] == "password"
    assert "hunter2secret" not in " ".join(result.failures)
    _write(d, "h4.csv", "123-45-6789,note\nx,y\n")
    result = _run(d, "h4.csv", not_contains=["123-45-6789"])
    assert result.evidence["columns"][0] == "***-**-6789"
    assert "123-45" not in " ".join(result.failures)


def test_glued_token_excerpt_masks_prose_readable():
    d = _tmp()
    secret = "ghp_" + "H" * 36
    _write(d, "cut.csv", "note\n" + "x" * 60 + secret + "\n")
    result = _run(d, "cut.csv", column_types={"note": "int"})
    assert not result.passed
    assert secret[:20] not in " ".join(result.failures)
    assert "***" in result.failures[0]
    # Honest prose with an sk- fragment stays readable.
    _write(d, "prose.csv", "note\ntask-force planning notes\n")
    result = _run(d, "prose.csv", column_types={"note": "int"})
    assert "task-force planning notes" in result.failures[0]


def test_wide_header_actual_columns_bounded():
    d = _tmp()
    cols = [f"c{i}" for i in range(60000)]
    _write(d, "wide.csv", ",".join(cols) + "\n"
           + ",".join(["1"] * 60000) + "\n")
    start = time.time()
    result = _run(d, "wide.csv", columns=["missing_col"])
    elapsed = time.time() - start
    assert result.evidence["column_count"] == 60000
    assert len(result.evidence["columns"]) == 100
    assert "...<+59992 items>" in result.failures[0], \
        result.failures[0]
    # Masking all 60k names took >3s; only the 8 shown are paid.
    assert elapsed < 2.5, elapsed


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
