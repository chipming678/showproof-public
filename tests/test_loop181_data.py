"""Loop-181 adversarial tests: data check round 8.

Bug exposed and fixed here: a secret-shaped value in an innocent
column (``note`` holding a ghp_/sk-/AKIA token, a DSN password, a
JWT, or ``password=...``) is not under a credential-named label,
so credential masking never saw it and the type-mismatch example
carried it verbatim into the shared receipt; a secret-shaped
column name likewise rode evidence ``columns``/``null_counts``
and the actual-columns failure lists, and a token glued to a
prefix near the example's 80-char repr cut left a usable prefix.
Secret-shaped substrings now mask (mirroring explain/scaffold
shapes) in the example, shown column names, and failures, before
any truncation; ordinary prose (``token count``, ``secret
recipe``, ``task-list``) stays readable.

Pins for deliberate limits: CR-only CSV line endings and blank
lines before the header parse (a ``#`` line is the header, not a
comment); quoted header names may carry commas/newlines (evidence
escapes the newline); empty-object JSON rows count as rows with
no columns; heterogeneous JSON rows null-count missing keys;
leading zeros / ``+42`` / exponent / ``.5`` / ``5.`` prove their
numeric types while ``Infinity``/``inf`` are non-null strings,
never numbers; ``-``/``?``/``missing``/``<null>`` are values, not
null spellings; a formula cell (``=cmd|...``) appears only as a
quoted repr inside a failure line, never as a bare cell; there
is no unique/distinct/sorted/min/max/mean/foreign-key field --
claiming one is a claim error.

Run: pytest tests/test_loop181_data.py OR
     python3 tests/test_loop181_data.py
"""
import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.checks import run_check  # noqa: E402
from showproof.claim import ClaimError, parse_claim  # noqa: E402


def _tmp():
    return tempfile.mkdtemp(prefix="showproof-loop181-data-")


def _write(directory, name, data):
    path = os.path.join(directory, name)
    with open(path, "wb") as fh:
        fh.write(data if isinstance(data, bytes) else data.encode())
    return path


def _run(directory, name, **kw):
    return run_check({"type": "data", "path": name, **kw},
                     base_dir=directory)


def _blob(result):
    return json.dumps(result.evidence, default=str) + \
        " ".join(result.failures)


# --------------------------------------- secret-shaped values --

def test_secret_shaped_example_masks():
    d = _tmp()
    secrets = [
        "ghp_" + "A" * 36,
        "sk-" + "B" * 32,
        "AKIA" + "C" * 16,
        "eyJ" + "a" * 15 + "." + "b" * 15 + ".sig",
        "https://user:p4ssw0rdvalue@example.com/x",
        "password=hunter2secret",
        "Bearer " + "D" * 24,
    ]
    for i, secret in enumerate(secrets):
        _write(d, f"s{i}.csv", f"note\n{secret}\n")
        result = _run(d, f"s{i}.csv", column_types={"note": "int"})
        assert not result.passed, secret
        assert secret not in _blob(result), (secret, result.failures)
        assert "p4ssw0rdvalue" not in _blob(result)
        assert "hunter2secret" not in _blob(result)
        assert "***" in result.failures[0], result.failures


def test_secret_shaped_nested_example_masks():
    d = _tmp()
    secret = "ghp_" + "E" * 36
    for i, note in enumerate([{"x": secret}, [secret],
                              {secret: 1}]):
        _write(d, f"n{i}.json", json.dumps([{"note": note}]))
        result = _run(d, f"n{i}.json",
                      column_types={"note": "int"})
        assert not result.passed
        assert secret not in _blob(result), result.failures


def test_secret_shaped_column_name_masks():
    d = _tmp()
    secret = "ghp_" + "F" * 36
    _write(d, "c.csv", f"{secret},id\nx,1\n")
    # Passing shape: evidence alone must not carry the name.
    result = _run(d, "c.csv", columns=["id"])
    assert result.passed, result.failures
    assert secret not in _blob(result), result.evidence
    assert result.evidence["columns"] == ["***", "id"]
    # Missing-column failure quotes actual columns.
    result = _run(d, "c.csv", columns=["missing"])
    assert not result.passed
    assert secret not in _blob(result), result.failures
    # Two secret-shaped names stay distinguishable in evidence.
    other = "sk-" + "G" * 32
    _write(d, "c2.csv", f"{secret},{other}\n1,2\n")
    result = _run(d, "c2.csv")
    assert result.passed, result.failures
    assert result.evidence["columns"] == ["***", "***#2"]
    assert set(result.evidence["null_counts"]) == {"***", "***#2"}


def test_secret_shaped_glued_and_cut_masks():
    d = _tmp()
    secret = "ghp_" + "H" * 36
    # Glued to a prefix and starting near the 80-char repr cut:
    # truncation must not leave a usable token prefix.
    _write(d, "cut.csv", "note\n" + "x" * 60 + secret + "\n")
    result = _run(d, "cut.csv", column_types={"note": "int"})
    assert not result.passed
    assert secret[:20] not in _blob(result), result.failures
    assert "***" in result.failures[0], result.failures


def test_secret_shaped_needle_and_claim_name_mask():
    d = _tmp()
    secret = "ghp_" + "I" * 36
    _write(d, "f.csv", f"note\n{secret}\n")
    result = _run(d, "f.csv", not_contains=[secret])
    assert not result.passed
    assert secret not in _blob(result), result.failures


def test_ordinary_prose_not_masked():
    d = _tmp()
    _write(d, "o.csv",
           "token_count,secret_recipe,task-list,author\n1,2,3,4\n")
    result = _run(d, "o.csv", columns=[
        "token_count", "secret_recipe", "task-list", "author"])
    assert result.passed, result.failures
    assert result.evidence["columns"] == [
        "token_count", "secret_recipe", "task-list", "author"]
    _write(d, "o2.csv", "note\nsecret recipe for soup\n")
    result = _run(d, "o2.csv", column_types={"note": "int"})
    assert "secret recipe for soup" in result.failures[0], \
        result.failures


# ------------------------------------------------------- pins --

def test_csv_cr_only_and_blank_before_header():
    d = _tmp()
    _write(d, "cr.csv", "id,name\r1,bob\r2,ann\r")
    assert _run(d, "cr.csv", columns=["id", "name"],
                min_rows=2).passed
    _write(d, "blank.csv", "\n   \nid,name\n1,bob\n")
    assert _run(d, "blank.csv", columns=["id", "name"]).passed
    # No comment lines: a leading # line IS the header.
    _write(d, "comment.csv", "# hello\nid\n1\n")
    result = _run(d, "comment.csv", columns=["id"])
    assert not result.passed
    assert result.evidence["columns"] == ["# hello"]
    assert result.evidence["rows"] == 2


def test_csv_quoted_header_comma_newline():
    d = _tmp()
    _write(d, "q.csv", '"a,b","c\nd"\n1,2\n')
    result = _run(d, "q.csv", columns=["a,b", "c\nd"])
    assert result.passed, result.failures
    assert result.evidence["columns"] == ["a,b", "c\\x0ad"]


def test_json_empty_objects_and_heterogeneous_rows():
    d = _tmp()
    _write(d, "e.json", "[{},{}]")
    result = _run(d, "e.json", min_rows=2)
    assert result.passed, result.failures
    assert result.evidence["columns"] == []
    _write(d, "h.json", '[{"a":1},{"b":2},{"a":3,"b":4}]')
    result = _run(d, "h.json", columns=["a", "b"])
    assert result.passed, result.failures
    assert result.evidence["null_counts"] == {"a": 1, "b": 1}
    result = _run(d, "h.json", no_nulls_in=["a"])
    assert not result.passed


def test_type_inference_edges():
    d = _tmp()
    _write(d, "t.csv",
           "a,b,c,d\n007,+42,1e3,TRUE\n-0,.5,5.,false\n")
    assert _run(d, "t.csv", column_types={
        "a": "int", "b": "number", "c": "number",
        "d": "bool"}).passed
    for spelling in ("Infinity", "inf", "-inf"):
        _write(d, "i.csv", f"a\n{spelling}\n")
        # Non-null string, never a number.
        assert _run(d, "i.csv", no_nulls_in=["a"],
                    column_types={"a": "string"}).passed
        assert not _run(d, "i.csv",
                        column_types={"a": "number"}).passed


def test_null_spelling_boundaries():
    d = _tmp()
    _write(d, "n.csv", "a,b,c,d\n-,?,missing,<null>\n")
    assert _run(d, "n.csv",
                no_nulls_in=["a", "b", "c", "d"]).passed


def test_formula_cell_only_quoted_in_failure():
    d = _tmp()
    _write(d, "fm.csv", "note\n\"=cmd|' /C calc'!A0\"\n")
    result = _run(d, "fm.csv", column_types={"note": "int"})
    assert not result.passed
    # Quoted repr inside a prose failure line: no bare cell a
    # spreadsheet paste could execute, and no sample in evidence.
    assert "(first: \"=cmd|" in result.failures[0], result.failures
    assert "=cmd" not in json.dumps(result.evidence)


def test_no_aggregate_sort_unique_fields():
    for field in ("unique", "distinct", "sorted", "min", "max",
                  "mean", "foreign_key", "max_rows"):
        try:
            parse_claim({"task": "t", "checks": [
                {"type": "data", "path": "x.csv", field: ["id"]}]})
        except ClaimError:
            continue
        raise AssertionError(f"{field} accepted as a data field")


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
