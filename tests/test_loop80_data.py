"""Loop-80 adversarial tests: data check round 4.

Bugs exposed and fixed here: a forbidden needle spelled with a
unicode-escaped lookalike (homoglyph/fullwidth/NBSP) or split by
an SGR colour code inside a JSON/JSONL cell, key, nested value,
wrapper sibling, or CSV header evaded not_contains (the parsed
scan used plain search normalization, not the forbidden
lookalike folding the json check already used, and header-only /
wrapper-sibling content was never scanned at all); two claimed
columns resolving to one actual column (composed+decomposed, or
"id"+" id " in CSV) proved a two-column shape on a one-column
dataset; format "CSV"/"ndjson" was accepted by the engine but
rejected by claim validation and the JSON schema, so it could
never be claimed end-to-end; a credential column's first bad
value leaked verbatim when it was nested/a list/a number (only
strings were masked); homoglyph/fullwidth twin columns rendered
identically in the evidence; a directory/FIFO/broken symlink at
the dataset path was reported as "does not exist", exists:false.

Pins for deliberate limits: nested/empty-container JSON values
are non-null values (typed columns still reject them), CSV has
no comment lines, not_contains does not join across cells, ISO
week/basic dates and +23:59 offsets are dates, header-only with
explicit min_rows 0 passes shape but proves no type, and the MCP
builtin fallback fails closed on data checks.

Run: pytest tests/test_loop80_data.py OR
     python3 tests/test_loop80_data.py
"""
import json
import os
import re
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.checks import run_check  # noqa: E402
from showproof.claim import ClaimError, parse_claim  # noqa: E402


def _tmp():
    return tempfile.mkdtemp(prefix="showproof-loop80-data-")


def _write(directory, name, data):
    path = os.path.join(directory, name)
    with open(path, "wb") as fh:
        fh.write(data if isinstance(data, bytes) else data.encode())
    return path


def _run(directory, name, **kw):
    return run_check({"type": "data", "path": name, **kw},
                     base_dir=directory)


# ------------------------------------------------------- not_contains --

def test_not_contains_escaped_lookalike_in_parsed_values():
    d = _tmp()
    # Raw file holds the \uXXXX escape, so only the parsed scan
    # can catch these; it folded invisibles but not lookalikes.
    cases = [
        ("a.jsonl", r'{"a":"S\u0415CRET"}' + "\n", ["SECRET"]),
        ("b.jsonl",
         r'{"a":"\uff33\uff25\uff23\uff32\uff25\uff34"}' + "\n",
         ["SECRET"]),
        ("c.jsonl", r'{"\u0456d":1}' + "\n", ["id"]),
        ("e.json", r'[{"a":"S\u0415CRET"}]', ["SECRET"]),
        ("f.jsonl", r'{"a":{"b":["S\u0415CRET"]}}' + "\n",
         ["SECRET"]),
        ("g.jsonl", r'{"a":"REPLACE\u00a0ME"}' + "\n",
         ["REPLACE ME"]),
        # Wrapper siblings beside the row list are file content.
        ("h.json", r'{"rows":[{"id":1}],"note":"S\u0415CRET"}',
         ["SECRET"]),
        ("i.json", r'{"rows":[{"id":1}],"S\u0415CRET":2}',
         ["SECRET"]),
    ]
    for name, body, needles in cases:
        _write(d, name, body)
        result = _run(d, name, not_contains=needles)
        assert not result.passed, (name, result.evidence)
    # A clean dataset with the same shapes still passes.
    _write(d, "ok.jsonl", '{"a":"public","id":1}\n')
    assert _run(d, "ok.jsonl", not_contains=["SECRET"]).passed


def test_not_contains_sgr_split_and_header_only():
    d = _tmp()
    _write(d, "a.jsonl", r'{"a":"SE\u001b[31mCRET"}' + "\n")
    assert not _run(d, "a.jsonl", not_contains=["SECRET"]).passed
    _write(d, "b.csv", "a\nSE\x1b[31mCRET\n")
    assert not _run(d, "b.csv", not_contains=["SECRET"]).passed
    # Header-only: no row ever carries the column name to the sink.
    _write(d, "c.csv", "SE\x1b[31mCRET,name\n")
    result = _run(d, "c.csv", min_rows=0, not_contains=["SECRET"])
    assert not result.passed, result.evidence
    _write(d, "e.csv", "S\u0415CRET,name\n")
    result = _run(d, "e.csv", min_rows=0, not_contains=["SECRET"])
    assert not result.passed, result.evidence


def test_not_contains_does_not_join_across_cells():
    # Pin: the gate is raw text + each parsed value/key; two
    # adjacent cells are not concatenated into a needle.
    d = _tmp()
    _write(d, "a.csv", "a,b\nSE,CRET\n")
    assert _run(d, "a.csv", not_contains=["SECRET"]).passed
    _write(d, "b.jsonl", '{"a":"SE","b":"CRET"}\n')
    assert _run(d, "b.jsonl", not_contains=["SECRET"]).passed


# --------------------------------------------------- claimed columns --

def test_claimed_columns_must_resolve_distinct():
    d = _tmp()
    composed, decomposed = "caf\u00e9", "cafe\u0301"
    _write(d, "one.csv", composed + "\n1\n")
    result = _run(d, "one.csv", columns=[composed, decomposed])
    assert not result.passed, result.evidence
    assert "resolve to the same column" in result.failures[0]
    _write(d, "id.csv", "id\n1\n")
    result = _run(d, "id.csv", columns=["id", " id "])
    assert not result.passed, result.evidence
    # A dataset really carrying both twins proves both, exactly.
    _write(d, "twin.csv", composed + "," + decomposed + "\n1,2\n")
    result = _run(d, "twin.csv", columns=[composed, decomposed],
                  no_nulls_in=[composed, decomposed])
    assert result.passed, result.failures
    # JSON keys are exact: "id" and " id " are two columns there.
    _write(d, "ws.jsonl", '{"id":1," id ":2}\n')
    assert _run(d, "ws.jsonl", columns=["id", " id "]).passed


def test_evidence_lookalike_twin_columns_are_distinguished():
    d = _tmp()
    _write(d, "homo.csv", "id,\u0456d\n1,\n")  # Cyrillic i twin
    result = _run(d, "homo.csv", columns=["id"], no_nulls_in=["id"])
    assert result.passed, result.failures
    assert result.evidence["columns"][1].endswith("#2"), \
        result.evidence["columns"]
    assert list(result.evidence["null_counts"].values()) == [0, 1]
    _write(d, "fw.csv", "id,\uff49\uff44\n1,\n")  # fullwidth twin
    result = _run(d, "fw.csv", columns=["id"])
    assert result.evidence["columns"][1].endswith("#2"), \
        result.evidence["columns"]


# ------------------------------------------------------------ format --

def test_format_aliases_claimable_end_to_end():
    d = _tmp()
    _write(d, "a.txt", "id\n1\n")
    _write(d, "b.txt", '{"id":1}\n')
    for fmt, name in (("CSV", "a.txt"), (" csv ", "a.txt"),
                      ("ndjson", "b.txt"), ("JSONL", "b.txt")):
        claim = parse_claim({"checks": [
            {"type": "data", "path": name, "format": fmt,
             "columns": ["id"]}]})
        result = run_check(claim.checks[0], base_dir=d)
        assert result.passed, (fmt, result.failures)
    for fmt in ("tsv", "csv2", "", 123, None):
        if fmt is None:
            continue  # omitted format infers from extension
        try:
            parse_claim({"checks": [
                {"type": "data", "path": "a.txt", "format": fmt}]})
        except ClaimError:
            pass
        else:
            raise AssertionError(f"format {fmt!r} accepted")
    # Schema parity: the published pattern accepts the same set.
    schema_path = os.path.join(os.path.dirname(__file__), "..",
                               "claim.schema.json")
    with open(schema_path, encoding="utf-8") as fh:
        schema = json.load(fh)
    data_schema = [s for s in
                   schema["properties"]["checks"]["items"]["oneOf"]
                   if s["properties"]["type"].get("const") == "data"][0]
    pattern = data_schema["properties"]["format"]["pattern"]
    for fmt in ("csv", "CSV", " csv ", "json", "JSONL", "ndjson"):
        assert re.fullmatch(pattern, fmt), fmt
    for fmt in ("tsv", "csv2", "", "json5"):
        assert not re.fullmatch(pattern, fmt), fmt


# ------------------------------------------------------- credential --

def test_credential_first_bad_masked_any_type():
    d = _tmp()
    for i, value in enumerate(
            ('{"x":"hunter2secret"}', '["hunter2secret"]',
             "12345", "true", '"hunter2secret"')):
        name = f"cred{i}.jsonl"
        _write(d, name, '{"api_key":' + value + "}\n")
        result = _run(d, name, column_types={"api_key": "string"}
                      if i < 4 else {"api_key": "int"})
        assert not result.passed
        joined = " ".join(result.failures)
        assert "hunter2secret" not in joined, joined
        assert "12345" not in joined, joined
        assert "***" in joined, joined
    # Non-credential columns still show the example value.
    _write(d, "plain.jsonl", '{"note":{"x":1}}\n')
    result = _run(d, "plain.jsonl", column_types={"note": "string"})
    assert "'x': 1" in " ".join(result.failures), result.failures


# ------------------------------------------------------------- paths --

def test_non_regular_dataset_path_is_honest():
    d = _tmp()
    os.mkdir(os.path.join(d, "dir.csv"))
    result = _run(d, "dir.csv")
    assert not result.passed
    assert result.evidence["exists"] is True
    assert result.evidence["kind"] == "directory"
    assert "not a regular file (directory)" in result.failures[0]
    if hasattr(os, "mkfifo"):
        os.mkfifo(os.path.join(d, "fifo.csv"))
        result = _run(d, "fifo.csv")
        assert not result.passed
        assert result.evidence["kind"] == "fifo"
        assert "not a regular file (fifo)" in result.failures[0]
    os.symlink(os.path.join(d, "nope.csv"),
               os.path.join(d, "broken.csv"))
    result = _run(d, "broken.csv")
    assert not result.passed
    assert result.evidence["kind"] == "broken symlink"
    assert result.evidence["target_kind"] == "missing"
    # Missing stays missing; a symlink to a real dataset passes.
    result = _run(d, "missing.csv")
    assert result.evidence["exists"] is False
    assert "does not exist" in result.failures[0]
    _write(d, "real.csv", "id\n1\n")
    os.symlink(os.path.join(d, "real.csv"),
               os.path.join(d, "link.csv"))
    result = _run(d, "link.csv", columns=["id"])
    assert result.passed, result.failures
    assert result.evidence["kind"] == "symlink"
    assert result.evidence["target_kind"] == "file"


# -------------------------------------------------------------- pins --

def test_nested_and_empty_container_values_pin():
    # Pin: a nested/empty-container JSON value is a present
    # value, not a null; a typed column still rejects it, so
    # shape-only claims pass and typed claims fail honestly.
    d = _tmp()
    _write(d, "a.jsonl", '{"id":{},"name":[],"tags":["x"]}\n')
    result = _run(d, "a.jsonl", columns=["id", "name", "tags"],
                  no_nulls_in=["id", "name", "tags"])
    assert result.passed, result.failures
    assert not _run(d, "a.jsonl",
                    column_types={"id": "string"}).passed


def test_csv_comment_lines_are_data_rows_pin():
    # Pin: CSV has no comment syntax here; a "# ..." line is a
    # data row (and fails an int column), never silently dropped.
    d = _tmp()
    _write(d, "a.csv", "id,name\n# x,y\n1,alpha\n")
    result = _run(d, "a.csv", min_rows=2)
    assert result.passed and result.evidence["rows"] == 2
    _write(d, "b.csv", "id\n# comment\n1\n")
    assert not _run(d, "b.csv", column_types={"id": "int"}).passed


def test_type_and_shape_edge_pins():
    d = _tmp()
    _write(d, "n.csv", "a,b,c\n007,+0,-0\n")
    result = _run(d, "n.csv", column_types={
        "a": "int", "b": "int", "c": "number"})
    assert result.passed, result.failures
    # ISO week/basic dates are dates; leap seconds are not.
    _write(d, "dates.csv",
           "d\n2026-W01-1\n20260102\n2026-01-02T10:00:00+23:59\n")
    assert _run(d, "dates.csv",
                column_types={"d": "date"}).passed
    _write(d, "leap.csv", "d\n2026-01-02T23:59:60Z\n")
    assert not _run(d, "leap.csv",
                    column_types={"d": "date"}).passed
    # Header-only with explicit min_rows 0: shape passes, a type
    # claim stays unproven (no values to prove it with).
    _write(d, "head.csv", "id,name\n")
    result = _run(d, "head.csv", min_rows=0, columns=["id"],
                  no_nulls_in=["id"])
    assert result.passed and result.evidence["rows"] == 0
    assert not _run(d, "head.csv", min_rows=0,
                    column_types={"id": "int"}).passed


def test_mcp_builtin_fallback_fails_closed_on_data():
    from showproof.mcp import _builtin_verify
    verdict = _builtin_verify({"checks": [
        {"type": "data", "path": "x.csv", "columns": ["id"],
         "column_types": {"id": "int"}}]})
    assert verdict["verdict"] == "FAIL", verdict
    assert "cannot verify" in verdict["checks"][0]["detail"]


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
