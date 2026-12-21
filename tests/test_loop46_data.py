"""Loop-46 adversarial tests: data check round 3.

Bugs exposed and fixed here: a forbidden needle split by a
zero-width character inside a JSON/JSONL string cell evaded
not_contains (the ASCII fast-skip trusted the raw value, while
search normalization removes the invisible character; the raw
file text only holds the \\u200b escape, so the raw gate missed
it too) and the per-cell/per-needle scan took ~14s on 20k rows
x 200 needles; invisible/control/ANSI-only cells counted as
non-null data proving no_nulls_in and a string column, and
"N\\u200bULL" dodged the null spellings; invisible-only CSV
headers / JSON keys were not empty column names, and a
zero-width line padded a one-column CSV; evidence column names
rendered "id\\u200b" as a second "id" and composed/decomposed
duplicates identically; lone surrogates in JSON strings passed
(consumers disagree: Go replaces, Rust rejects); a date offset
of +05:60 normalized to +06:00 instead of failing.

Run: pytest tests/test_loop46_data.py OR
     python3 tests/test_loop46_data.py
"""
import codecs
import json
import os
import sys
import tempfile
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.checks import run_check  # noqa: E402


def _tmp():
    return tempfile.mkdtemp(prefix="showproof-loop46-data-")


def _write(directory, name, data):
    path = os.path.join(directory, name)
    with open(path, "wb") as fh:
        fh.write(data if isinstance(data, bytes) else data.encode())
    return path


def _run(directory, name, **kw):
    return run_check({"type": "data", "path": name, **kw},
                     base_dir=directory)


# ------------------------------------------------------- not_contains --

def test_not_contains_invisible_split_in_json_string_cell():
    d = _tmp()
    # The raw file holds the \u200b escape, not the character, so
    # only the parsed-value scan can catch these. It skipped
    # ASCII needles not literally present in the value.
    cases = [
        ("a.jsonl", r'{"id": 1, "name": "SE\u200bCRET"}' + "\n",
         ["SECRET"]),
        ("b.json", r'[{"id": 1, "name": "SE\ufeffCRET"}]',
         ["SECRET"]),
        ("c.jsonl", r'{"id": 1, "name": "a\r\nb"}' + "\n",
         ["a\nb"]),
        ("e.jsonl", r'{"id": 1, "name": "SE\u202eCRET"}' + "\n",
         ["SECRET"]),
    ]
    for name, text, needles in cases:
        _write(d, name, text)
        result = _run(d, name, not_contains=needles)
        assert not result.passed, (name, result.failures)
        assert any("forbidden" in f for f in result.failures)
    # Absent needle still passes; key/nested hits still caught.
    _write(d, "ok.jsonl", '{"id": 1, "name": "alpha"}\n')
    assert _run(d, "ok.jsonl", not_contains=["SECRET"]).passed
    _write(d, "nest.jsonl",
           r'{"id": 1, "x": [{"y": "SE\u200bCRET"}]}' + "\n")
    assert not _run(d, "nest.jsonl",
                    not_contains=["SECRET"]).passed


def test_not_contains_many_rows_many_needles_not_quadratic():
    d = _tmp()
    # 20k rows x 200 needles took ~12-14s (a full parsed scan
    # per cell per needle, non-string cells included).
    _write(d, "big.jsonl", "".join(
        json.dumps({"id": i, "name": f"val{i}"}) + "\n"
        for i in range(20000)))
    start = time.monotonic()
    result = _run(d, "big.jsonl",
                  not_contains=[f"needle{i}" for i in range(200)])
    elapsed = time.monotonic() - start
    assert result.passed, result.failures
    assert elapsed < 6, elapsed


# ------------------------------------------------------------ nulls --

def test_invisible_only_cells_are_null():
    d = _tmp()
    cells = ["\u200b\u200b", "\ufeff", "\u2060", "\u202e",
             "\x01\x02", "\x1b[31m\x1b[0m", "\u0301", " \u200b "]
    for cell in cells:
        _write(d, "a.csv", f"id,name\n1,{cell}\n")
        _write(d, "a.jsonl",
               json.dumps({"id": 1, "name": cell}) + "\n")
        for name in ("a.csv", "a.jsonl"):
            result = _run(d, name, no_nulls_in=["name"],
                          column_types={"name": "string"})
            assert not result.passed, (repr(cell), name)
            assert result.evidence["null_counts"]["name"] == 1, \
                (repr(cell), name, result.evidence)
    # Visible content is still data, however decorated.
    for cell in ("cafe\u0301", "a b", "n u l l", "null\u0301",
                 "\x1b[31mRED\x1b[0m", "\ufffd",
                 "\U0001f468\u200d\U0001f469\u200d\U0001f467"):
        _write(d, "ok.jsonl",
               json.dumps({"id": 1, "name": cell}) + "\n")
        result = _run(d, "ok.jsonl", no_nulls_in=["name"],
                      column_types={"name": "string"})
        assert result.passed, (repr(cell), result.failures)


def test_null_spelling_invisible_padding_still_null():
    d = _tmp()
    _write(d, "a.csv", "id,name\n1,N\u200bULL\n2,N\x01ULL\n")
    result = _run(d, "a.csv", no_nulls_in=["name"])
    assert not result.passed
    assert result.evidence["null_counts"]["name"] == 2
    _write(d, "a.jsonl", r'{"id": 1, "name": "N\u200bULL"}' + "\n")
    assert not _run(d, "a.jsonl", no_nulls_in=["name"]).passed


def test_invisible_header_and_blank_line():
    d = _tmp()
    # Invisible-only header/key is an empty column name.
    _write(d, "a.csv", "\u200b,name\n1,alpha\n")
    result = _run(d, "a.csv", columns=["name"])
    assert not result.passed
    assert any("empty column name" in f for f in result.failures)
    _write(d, "a.jsonl", '{"\\u200b": 1, "name": "alpha"}\n')
    result = _run(d, "a.jsonl", columns=["name"])
    assert not result.passed
    assert any("empty column name" in f for f in result.failures)
    # A zero-width line does not pad a one-column CSV's rows.
    _write(d, "b.csv", "id\n\u200b\n1\n")
    result = _run(d, "b.csv", min_rows=2, columns=["id"])
    assert not result.passed and result.evidence["rows"] == 1
    _write(d, "c.csv", "id\n\u200b\n")
    assert not _run(d, "c.csv", columns=["id"]).passed


def test_evidence_column_names_do_not_look_alike():
    d = _tmp()
    _write(d, "a.csv", "id,id\u200b,first name\n1,2,alpha\n")
    result = _run(d, "a.csv", columns=["id"])
    assert result.passed, result.failures
    assert result.evidence["columns"] == \
        ["id", "id\\u200b", "first name"], result.evidence
    # Composed vs decomposed duplicates render identically;
    # the receipt suffixes the second.
    _write(d, "b.csv", "\u00c5,A\u030a\n1,2\n")
    result = _run(d, "b.csv")
    assert result.passed, result.failures
    columns = result.evidence["columns"]
    assert len(columns) == 2 and columns[1].endswith("#2"), columns
    assert len(result.evidence["null_counts"]) == 2


# ---------------------------------------------------------- surrogates --

def test_lone_surrogates_are_not_valid_data():
    d = _tmp()
    bad = [
        ("a.jsonl", r'{"id": 1, "name": "\ud800"}' + "\n"),
        ("b.jsonl", r'{"id": 1, "name": "\ude00"}' + "\n"),
        ("c.json", r'[{"id": 1, "name": "\ud83dX"}]'),
        ("e.jsonl", r'{"\ud800": 1}' + "\n"),
        ("f.jsonl", r'{"id": 1, "x": {"y": "\ud800"}}' + "\n"),
    ]
    for name, text in bad:
        _write(d, name, text)
        result = _run(d, name)
        assert not result.passed, name
        assert any("surrogate" in f for f in result.failures), \
            (name, result.failures)
    # A valid pair is one astral character; a literal backslash-u
    # in the value is ordinary text.
    _write(d, "ok.jsonl", r'{"id": 1, "name": "\ud83d\ude00"}'
           + "\n" + r'{"id": 2, "name": "\\ud800"}' + "\n")
    result = _run(d, "ok.jsonl", min_rows=2, columns=["name"],
                  no_nulls_in=["name"])
    assert result.passed, result.failures


# --------------------------------------------------------------- dates --

def test_date_offset_minutes_and_seconds_bounded():
    d = _tmp()
    for value, passes in (
            ("2026-01-02T10:30+05:60", False),
            ("2026-01-02T10:30+0560", False),
            ("2026-01-02T10:30+05:30:60", False),
            ("2026-01-02T10:30+05:30", True),
            ("2026-01-02T10:30+0530", True),
            ("2026-01-02T10:30:00Z", True),
            ("2024-02-29", True),
            ("2026-02-29", False)):
        _write(d, "a.csv", f"d\n{value}\n")
        result = _run(d, "a.csv", column_types={"d": "date"})
        assert result.passed is passes, (value, result.failures)


# ------------------------------------------- attacked, already sound --

def test_encoding_and_delimiter_honesty_pins():
    d = _tmp()
    _write(d, "u16.csv",
           codecs.BOM_UTF16_LE + "id,name\n1,a\n".encode("utf-16-le"))
    _write(d, "u32.csv",
           codecs.BOM_UTF32_LE + "id,name\n1,a\n".encode("utf-32-le"))
    for name in ("u16.csv", "u32.csv"):
        assert _run(d, name, columns=["id", "name"]).passed, name
    for name, raw in (("latin.csv", "id,name\n1,caf\xe9\n"
                       .encode("latin-1")),
                      ("bad.csv", b"id,name\n1,a\xff\n"),
                      ("over.csv", b"id,name\n1,\xc0\xaf\n")):
        _write(d, name, raw)
        assert not _run(d, name).passed, name
    # No delimiter sniffing: semicolon/pipe/tab files claimed as
    # CSV prove one literal column, never the guessed shape.
    for text in ("id;name\n1;alpha\n", "id|name\n1|alpha\n",
                 "id\tname\n1\talpha\n"):
        _write(d, "semi.csv", text)
        result = _run(d, "semi.csv", columns=["id", "name"])
        assert not result.passed
        assert result.evidence["column_count"] == 1


def test_quoting_and_number_pins():
    d = _tmp()
    _write(d, "q.csv", 'id,name\n1,"unterminated\n')
    assert not _run(d, "q.csv").passed
    _write(d, "q.csv", 'id,name\n1,"line1\nline2"\n2,beta\r\n'
           '3,gamma\r')
    result = _run(d, "q.csv", min_rows=3, columns=["id", "name"])
    assert result.passed and result.evidence["rows"] == 3, \
        result.failures
    for value, passes in (("1e5", True), ("+5", True), ("-0", True),
                          ("1_000", False), ("inf", False),
                          ("5%", False), ("0x10", False),
                          ('"1,000"', False)):
        _write(d, "n.csv", f"v\n{value}\n")
        result = _run(d, "n.csv", column_types={"v": "number"})
        assert result.passed is passes, (value, result.failures)
    # Duplicate/case-mismatched headers do not prove columns.
    _write(d, "h.csv", "id,id\n1,2\n")
    assert not _run(d, "h.csv", columns=["id"]).passed
    _write(d, "h.csv", "ID,Name\n1,alpha\n")
    assert not _run(d, "h.csv", columns=["id"]).passed


def test_jsonl_shape_pins():
    d = _tmp()
    for text in ('{"id": 1},\n', '[1, 2]\n', '42\n',
                 '{"id": 1, "id": 2}\n', '{"id": 1} {"id": 2}\n'):
        _write(d, "a.jsonl", text)
        assert not _run(d, "a.jsonl").passed, text
    _write(d, "a.jsonl", '{"id": 1}\n\n{"id": 2}\n')
    result = _run(d, "a.jsonl", min_rows=2, columns=["id"])
    assert result.passed and result.evidence["rows"] == 2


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
