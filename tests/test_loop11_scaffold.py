"""Loop cycle-11 adversarial tests: scaffold round 2.

Heterogeneous JSONL quadratic blowup in column stats, UTF-16 (and
UTF-32) artifacts the checks accept but scaffolding rejected, and
the generated recount command counting blank lines the data parser
skips (dropped rows padded with blanks passed the recount).

Plain-assert test_* functions; run with pytest or directly:
    python3 tests/test_loop11_scaffold.py
"""
import json
import os
import sys
import tempfile
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.checks import run_checks  # noqa: E402
from showproof.claim import parse_claim  # noqa: E402
from showproof.scaffold import (  # noqa: E402
    ScaffoldError, _document_needles, scaffold_from_artifact)


def _tmp():
    return tempfile.mkdtemp(prefix="showproof-loop11-scaffold-")


def _write(directory, name, data):
    path = os.path.join(directory, name)
    mode = "wb" if isinstance(data, bytes) else "w"
    kwargs = {} if isinstance(data, bytes) else {"encoding": "utf-8"}
    with open(path, mode, **kwargs) as fh:
        fh.write(data)
    return path


def _scaffold(directory, name, data):
    path = _write(directory, name, data)
    claim = scaffold_from_artifact(
        path, claim_path=os.path.join(directory, "c.json"),
        task="Exported the dataset")
    return path, claim


def _run(claim_dict, directory):
    claim = parse_claim(claim_dict)
    claim.base_dir = directory
    return run_checks(claim)


def _by_type(claim, ctype):
    return [c for c in claim["checks"] if c["type"] == ctype]


def _assert_all_pass(claim, directory):
    results = _run(claim, directory)
    assert all(r.passed for r in results), \
        [(r.check.get("type"), r.failures) for r in results]


def _recount_result(claim, directory):
    (command,) = _by_type(claim, "command")
    results = _run({"task": "t", "claim": "c", "checks": [command]},
                   directory)
    return results[0]


# ------------------------------------------------------- heterogeneous --

def test_heterogeneous_jsonl_scaffold_not_quadratic():
    d = _tmp()
    # A fresh key per row: columns ~= rows, and the per-column
    # rescan was O(rows x columns) (4000 rows ~6s, 12000 would be
    # ~50s; the 16MB cap allows ~500k such rows).
    rows = 12000
    path = _write(d, "het.jsonl", "".join(
        json.dumps({f"k{i}": i}) + "\n" for i in range(rows)))
    start = time.monotonic()
    claim = scaffold_from_artifact(
        path, claim_path=os.path.join(d, "c.json"), task="t")
    elapsed = time.monotonic() - start
    assert elapsed < 10, elapsed
    (data,) = _by_type(claim, "data")
    assert data["min_rows"] == rows
    assert len(data["columns"]) == rows
    assert data["columns"][0] == "k0"
    assert data["columns"][-1] == f"k{rows - 1}"
    # Every sparse column still gets its type from its one value;
    # none is null-free (each is missing from rows-1 rows).
    assert len(data["column_types"]) == rows
    assert data["column_types"]["k42"] == "int"
    assert "no_nulls_in" not in data


def test_sparse_column_stats_semantics_preserved():
    d = _tmp()
    # Types come from present non-null values only; an all-null
    # column proves no type; bool is never int/number.
    _, claim = _scaffold(d, "sparse.jsonl", "\n".join(json.dumps(r)
                         for r in [
                             {"id": 1, "flag": True, "when": "2026-01-02",
                              "mix": 1, "empty": None, "both": True},
                             {"id": 2, "flag": False, "mix": 1.5,
                              "empty": None, "both": 1},
                             {"id": 3, "extra": "x"}]) + "\n")
    (data,) = _by_type(claim, "data")
    assert data["no_nulls_in"] == ["id"]
    assert data["column_types"] == {
        "id": "int", "flag": "bool", "when": "date", "mix": "number",
        "extra": "string"}  # no "empty" (all null), no "both"
    _assert_all_pass(claim, d)
    # CSV values are strings: "true"/"1" still proves string.
    _, claim = _scaffold(d, "types.csv",
                         "a,b,c,e\ntrue,1,2026-01-02,\nfalse,2.5,x,\n")
    (data,) = _by_type(claim, "data")
    assert data["column_types"] == {"a": "bool", "b": "number",
                                    "c": "string"}
    assert data["no_nulls_in"] == ["a", "b", "c"]
    _assert_all_pass(claim, d)


def test_document_needles_not_quadratic():
    # Distinct-line dedupe was `line not in lines`: 10k lines ~3.4s.
    text = "# Quarterly Rendering Report\n" + "\n".join(
        f"distinctive line number {i} xyz" for i in range(30000))
    start = time.monotonic()
    needles = _document_needles(text)
    assert time.monotonic() - start < 5
    assert needles[0] == "Quarterly Rendering Report"
    assert len(needles) == 3 and len(set(needles)) == 3


# ---------------------------------------------------------------- UTF-16 --

def test_utf16_csv_scaffolds_and_passes():
    d = _tmp()
    body = "id,name,score\n1,alpha,9\n2,beta,7\n"
    # Excel/Windows UTF-16LE, UTF-16BE, and UTF-32 exports: the
    # data check decodes all three, scaffolding rejected them.
    for name, raw in (("le.csv", body.encode("utf-16")),
                      ("be.csv", b"\xfe\xff" + body.encode("utf-16-be")),
                      ("u32.csv", body.encode("utf-32"))):
        path, claim = _scaffold(d, name, raw)
        (data,) = _by_type(claim, "data")
        assert data["columns"] == ["id", "name", "score"], name
        assert data["column_types"] == {"id": "int", "name": "string",
                                        "score": "int"}, name
        assert data["min_rows"] == 2, name
        (text,) = _by_type(claim, "text")
        assert text["contains"] == "id,name,score", name
        # Includes the recount command: it must decode UTF-16 too,
        # not crash or count NUL-padded bytes.
        _assert_all_pass(claim, d)
        # A dropped row still fails in UTF-16.
        _write(d, name, "id,name,score\n1,alpha,9\n".encode(
            "utf-32" if name == "u32.csv" else "utf-16"))
        assert not _recount_result(claim, d).passed, name
        assert not all(r.passed for r in _run(claim, d)), name


def test_utf16_jsonl_json_and_generic_text():
    d = _tmp()
    _, claim = _scaffold(d, "rows.jsonl",
                         '{"id": 1}\n{"id": 2}\n'.encode("utf-16"))
    assert _by_type(claim, "data")[0]["min_rows"] == 2
    _assert_all_pass(claim, d)

    _, claim = _scaffold(d, "status.json",
                         '{"status": "ok", "count": 42}'.encode("utf-16"))
    assert {c["key"]: c["equals"] for c in _by_type(claim, "json")} == \
        {"status": "ok", "count": 42}
    _assert_all_pass(claim, d)

    _, claim = _scaffold(d, "list.json", json.dumps(
        [{"id": i} for i in range(3)]).encode("utf-16"))
    assert _by_type(claim, "data")[0]["min_rows"] == 3
    _assert_all_pass(claim, d)

    # Unknown extension, UTF-16 text: content needle, not binary.
    _, claim = _scaffold(
        d, "notes.log",
        ("A distinctive line about the finished migration.\n" * 10)
        .encode("utf-16"))
    assert _by_type(claim, "text")
    _assert_all_pass(claim, d)


def test_truncated_utf16_raises_scaffold_error():
    d = _tmp()
    path = _write(d, "bad.csv",
                  "id,name\n1,alpha\n".encode("utf-16") + b"\x00")
    try:
        scaffold_from_artifact(path, task="t")
    except ScaffoldError:
        pass
    else:
        raise AssertionError("truncated UTF-16 scaffolded")


# ------------------------------------------------------- recount blanks --

def test_csv_recount_ignores_blank_lines():
    d = _tmp()
    # Leading, interior, and trailing blank lines are not rows to
    # the parser; the recount counted them, so dropped rows could
    # be padded back with blank lines. Leading blanks also dropped
    # the verbatim header pin (it read line 1).
    path, claim = _scaffold(
        d, "b.csv", "\n\nid,name,score\n1,alpha,9\n\n2,beta,7\n\n\n")
    (data,) = _by_type(claim, "data")
    assert data["min_rows"] == 2
    (text,) = _by_type(claim, "text")
    assert text["contains"] == "id,name,score"
    _assert_all_pass(claim, d)
    # One real row plus blank padding: recount must FAIL.
    _write(d, "b.csv", "id,name,score\n1,alpha,9\n\n\n\n\n")
    recount = _recount_result(claim, d)
    assert not recount.passed, recount.evidence
    assert not all(r.passed for r in _run(claim, d))


def test_csv_recount_all_empty_row_and_quoted_newline():
    d = _tmp()
    # ",," is a real row of nulls; a quoted embedded newline is one
    # row, not two; a >128KB field must recount, not crash on
    # csv's default field-size limit.
    path, claim = _scaffold(
        d, "q.csv",
        'id,note\n1,"a\nb"\n,\n2,' + "x" * 200_000 + "\n")
    (data,) = _by_type(claim, "data")
    assert data["min_rows"] == 3
    _assert_all_pass(claim, d)
    # Removing the all-empty row and padding with blanks fails.
    _write(d, "q.csv", 'id,note\n1,"a\nb"\n\n\n2,short\n')
    assert not _recount_result(claim, d).passed


def test_csv_header_with_embedded_newline_not_pinned_as_fragment():
    d = _tmp()
    _, claim = _scaffold(d, "h.csv", 'id,"full\nname"\n1,alpha\n')
    # No single verbatim header line exists; pinning `id,"full`
    # would prove nothing about the schema.
    assert not _by_type(claim, "text")
    _assert_all_pass(claim, d)


def test_jsonl_recount_blank_lines_and_unicode_separators():
    d = _tmp()
    # U+2028 inside a string is not a line terminator; a recount
    # using splitlines() counts it as extra rows.
    path, claim = _scaffold(
        d, "s.jsonl",
        '{"id": 1, "n": "a\u2028b"}\n\n{"id": 2, "n": "c"}\n\n')
    assert _by_type(claim, "data")[0]["min_rows"] == 2
    _assert_all_pass(claim, d)
    _write(d, "s.jsonl",
           '{"id": 1, "n": "a\u2028b\u2028c"}\n\n\n')
    assert not _recount_result(claim, d).passed


def test_json_recount_no_wrapper_fallthrough():
    d = _tmp()
    path, claim = _scaffold(d, "rows.json", json.dumps(
        [{"id": i} for i in range(3)]))
    _assert_all_pass(claim, d)
    # The parser rejects ambiguous wrappers / reads the first row
    # list; `rows or data` fallthrough counted the second list and
    # passed a file whose "rows" is empty.
    _write(d, "rows.json", json.dumps(
        {"rows": [], "data": [{"id": i} for i in range(3)]}))
    assert not _recount_result(claim, d).passed
    assert not all(r.passed for r in _run(claim, d))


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
