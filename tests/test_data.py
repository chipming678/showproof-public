"""Data check tests: CSV/JSON/JSONL rows, columns, null counts.

Plain-assert test_* functions; run with pytest or directly:
    python3 tests/test_data.py
"""
import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.claim import ClaimError, parse_claim  # noqa: E402
from showproof.checks import run_check  # noqa: E402

CSV = "id,name,revenue\n1,alpha,100\n2,beta,\n3,,300\n"
JSON_ROWS = [{"id": 1, "name": "alpha", "revenue": 100},
             {"id": 2, "name": None, "revenue": 0},
             {"id": 3, "name": "gamma"}]
JSONL = ('{"id": 1, "name": "alpha"}\n'
         '{"id": 2, "name": ""}\n'
         '\n'
         '{"id": 3, "name": "gamma"}\n')


def _tmp():
    return tempfile.mkdtemp(prefix="showproof-data-")


def _write(directory, name, text):
    path = os.path.join(directory, name)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)
    return path


def test_csv_pass_rows_columns_null_counts():
    d = _tmp()
    _write(d, "data.csv", CSV)
    result = run_check({"type": "data", "path": "data.csv", "min_rows": 3,
                        "columns": ["id", "name", "revenue"],
                        "no_nulls_in": ["id"]}, base_dir=d)
    assert result.passed, result.failures
    ev = result.evidence
    assert ev["format"] == "csv" and ev["rows"] == 3
    assert ev["columns"] == ["id", "name", "revenue"]
    assert ev["null_counts"] == {"id": 0, "name": 1, "revenue": 1}
    assert ev["null_total"] == 2 and len(ev["sha256"]) == 64


def test_csv_failures_min_rows_missing_column_nulls():
    d = _tmp()
    _write(d, "data.csv", CSV)
    result = run_check({"type": "data", "path": "data.csv", "min_rows": 10,
                        "columns": ["id", "profit"],
                        "no_nulls_in": ["name", "revenue"]}, base_dir=d)
    assert not result.passed
    assert len(result.failures) == 4, result.failures


def test_csv_ragged_and_empty_fail():
    d = _tmp()
    _write(d, "ragged.csv", "id,name\n1,alpha\n2\n")
    _write(d, "empty.csv", "")
    _write(d, "header-only.csv", "id,name\n")
    ragged = run_check({"type": "data", "path": "ragged.csv"}, base_dir=d)
    empty = run_check({"type": "data", "path": "empty.csv"}, base_dir=d)
    header = run_check({"type": "data", "path": "header-only.csv"},
                       base_dir=d)
    assert not ragged.passed and "line 3" in ragged.failures[0]
    assert not empty.passed
    assert not header.passed and "min_rows 1" in header.failures[0]


def test_json_pass_and_null_semantics():
    d = _tmp()
    _write(d, "data.json", json.dumps(JSON_ROWS))
    result = run_check({"type": "data", "path": "data.json", "min_rows": 3,
                        "columns": ["id", "name", "revenue"],
                        "no_nulls_in": ["id"]}, base_dir=d)
    assert result.passed, result.failures
    # name: one None; revenue: one missing; 0 is a value, not null.
    assert result.evidence["null_counts"] == {
        "id": 0, "name": 1, "revenue": 1}


def test_json_wrapper_and_bad_shapes_fail():
    d = _tmp()
    _write(d, "wrapped.json", json.dumps({"rows": JSON_ROWS}))
    _write(d, "scalar.json", json.dumps({"total": 3}))
    _write(d, "broken.json", "{not json")
    wrapped = run_check({"type": "data", "path": "wrapped.json",
                         "min_rows": 3}, base_dir=d)
    scalar = run_check({"type": "data", "path": "scalar.json"}, base_dir=d)
    broken = run_check({"type": "data", "path": "broken.json"}, base_dir=d)
    assert wrapped.passed, wrapped.failures
    assert not scalar.passed and not broken.passed


def test_jsonl_pass_and_bad_line_fails():
    d = _tmp()
    _write(d, "data.jsonl", JSONL)
    _write(d, "bad.ndjson", '{"id": 1}\nnot json\n')
    result = run_check({"type": "data", "path": "data.jsonl",
                        "min_rows": 3, "columns": ["id", "name"],
                        "no_nulls_in": ["id"]}, base_dir=d)
    assert result.passed, result.failures
    assert result.evidence["format"] == "jsonl"
    assert result.evidence["null_counts"] == {"id": 0, "name": 1}
    bad = run_check({"type": "data", "path": "bad.ndjson"}, base_dir=d)
    assert not bad.passed and "line 2" in bad.failures[0]


def test_format_override_and_unknown_extension():
    d = _tmp()
    _write(d, "export.txt", CSV)
    ok = run_check({"type": "data", "path": "export.txt", "format": "csv",
                    "min_rows": 3}, base_dir=d)
    unknown = run_check({"type": "data", "path": "export.txt"}, base_dir=d)
    missing = run_check({"type": "data", "path": "gone.csv"}, base_dir=d)
    assert ok.passed, ok.failures
    assert not unknown.passed and "format" in unknown.failures[0]
    assert not missing.passed


def test_schema_rejects_bad_data_claims():
    for bad_check in (
            {"type": "data"},
            {"type": "data", "path": "d.csv", "format": "xlsx"},
            {"type": "data", "path": "d.csv", "min_rows": -1},
            {"type": "data", "path": "d.csv", "min_rows": "many"},
            {"type": "data", "path": "d.csv", "columns": "id"},
            {"type": "data", "path": "d.csv", "columns": []},
            {"type": "data", "path": "d.csv", "columns": ["id", "id"]},
            {"type": "data", "path": "d.csv", "columns": ["id"],
             "no_nulls_in": ["name"]},
            {"type": "data", "path": "d.csv", "row_count": 3}):
        try:
            parse_claim({"checks": [bad_check]})
        except ClaimError:
            continue
        raise AssertionError(f"bad data claim accepted: {bad_check}")
    ok = parse_claim({"checks": [{"type": "data", "path": "d.csv",
                                  "min_rows": 3, "columns": ["id"],
                                  "no_nulls_in": ["id"]}]})
    assert ok.checks[0]["type"] == "data"


def test_stale_data_fails_freshness():
    import time
    d = _tmp()
    path = _write(d, "old.csv", CSV)
    old = time.time() - 7200
    os.utime(path, (old, old))
    result = run_check({"type": "data", "path": "old.csv",
                        "max_age_seconds": 3600}, base_dir=d)
    assert not result.passed
    assert "stale evidence" in result.failures[-1]


def test_cli_data_claim_pass_and_fail():
    import subprocess
    d = _tmp()
    _write(d, "data.csv", CSV)
    claim = _write(d, "claim.json", json.dumps({
        "task": "Export the revenue dataset",
        "checks": [{"type": "data", "path": "data.csv", "min_rows": 3,
                    "columns": ["id", "name", "revenue"],
                    "no_nulls_in": ["id"]}]}))
    env = dict(os.environ, PYTHONPATH=os.path.join(
        os.path.dirname(__file__), "..", "src"))
    proc = subprocess.run([sys.executable, "-m", "showproof", "check",
                           claim, "--json"],
                          capture_output=True, text=True, env=env)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    payload = json.loads(proc.stdout)
    assert payload["verdict"] == "PASS"
    ev = payload["checks"][0]["evidence"]
    assert ev["rows"] == 3 and ev["null_counts"]["name"] == 1
    bad = _write(d, "bad.claim.json", json.dumps({
        "checks": [{"type": "data", "path": "data.csv",
                    "no_nulls_in": ["revenue"]}]}))
    proc = subprocess.run([sys.executable, "-m", "showproof", "check", bad],
                          capture_output=True, text=True, env=env)
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert "Verdict: FAIL" in proc.stdout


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
