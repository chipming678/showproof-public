"""SQLite data check: database state proof (swarm round 2).

Honest pass, lying fail, malformed claim, write attempts denied,
credential columns masked in evidence.
"""
import sqlite3
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from showproof.checks import run_check  # noqa: E402
from showproof.claim import ClaimError, parse_claim  # noqa: E402


@pytest.fixture()
def db(tmp_path):
    path = tmp_path / "app.db"
    conn = sqlite3.connect(path)
    conn.execute(
        "create table users (id integer, email text, password text)")
    conn.executemany(
        "insert into users values (?, ?, ?)",
        [(1, "a@example.io", "hunter2secret"),
         (2, "b@example.io", "pw2secretvalue"),
         (3, None, "pw3secretvalue")])
    conn.commit()
    conn.close()
    return path


def check(db, **extra):
    base = {"type": "data", "format": "sqlite", "path": str(db)}
    base.update(extra)
    return run_check(base, base_dir=str(db.parent))


def test_count_equals_passes(db):
    result = check(db, query="select count(*) from users", equals=3)
    assert result.passed, result.failures
    assert result.evidence["rows"] == 1
    assert result.evidence["sha256"]


def test_migration_proof_null_emails(db):
    result = check(
        db, query="select count(*) from users where email is null",
        equals=1)
    assert result.passed, result.failures
    lying = check(
        db, query="select count(*) from users where email is null",
        equals=0)
    assert not lying.passed


def test_params_bound_not_spliced(db):
    result = check(
        db, query="select email from users where id = ?",
        params=[1], columns=["email"], no_nulls_in=["email"])
    assert result.passed, result.failures
    injection = check(
        db, query="select email from users where id = ?",
        params=["1 or 1=1"], min_rows=1)
    assert not injection.passed


def test_row_bounds_and_columns(db):
    assert check(db, query="select id from users",
                 min_rows=3, max_rows=3).passed
    assert not check(db, query="select id from users",
                     max_rows=2).passed
    assert not check(db, query="select id from users",
                     columns=["nope"]).passed
    assert not check(db, query="select email from users",
                     no_nulls_in=["email"]).passed


def test_writes_denied_and_db_unchanged(db):
    for query in ("delete from users",
                  "update users set email = 'x'",
                  "insert into users values (9, 'x', 'y')",
                  "drop table users",
                  "select id from users; delete from users",
                  "pragma user_version = 5"):
        assert not check(db, query=query).passed, query
    conn = sqlite3.connect(db)
    assert conn.execute("select count(*) from users").fetchone()[0] == 3
    conn.close()


def test_trivial_query_fails(db):
    assert not check(db, query="select 1", equals=1).passed
    assert not check(db, query="select 'x'", equals="x").passed


def test_credential_columns_masked(db):
    result = check(db, query="select password from users")
    assert result.passed, result.failures
    assert "hunter2secret" not in str(result.evidence)
    assert result.evidence["sample_rows"][0]["password"] == "***"


def test_not_a_database_fails(tmp_path):
    fake = tmp_path / "fake.db"
    fake.write_text("not a database at all")
    result = run_check(
        {"type": "data", "path": str(fake),
         "query": "select count(*) from users"},
        base_dir=str(tmp_path))
    assert not result.passed
    assert "not a SQLite database" in result.failures[0]


def test_extension_infers_sqlite(db):
    claim = parse_claim({"task": "t", "checks": [
        {"type": "data", "path": "app.db",
         "query": "select count(*) from users", "equals": 3}]})
    result = run_check(claim.checks[0], base_dir=str(db.parent))
    assert result.passed, result.failures


def test_malformed_claims_rejected(db):
    bad = [
        {"type": "data", "format": "sqlite", "path": "app.db"},
        {"type": "data", "format": "csv", "path": "x.csv",
         "query": "select 1 from t"},
        {"type": "data", "format": "sqlite", "path": "app.db",
         "query": "select id from users", "params": "nope"},
        {"type": "data", "format": "sqlite", "path": "app.db",
         "query": "select id from users", "params": [[1]]},
        {"type": "data", "format": "sqlite", "path": "app.db",
         "query": "select id from users",
         "min_rows": 5, "max_rows": 2},
        {"type": "data", "format": "csv", "path": "x.csv",
         "equals": 1},
    ]
    for entry in bad:
        with pytest.raises(ClaimError):
            parse_claim({"task": "t", "checks": [entry]})


def test_not_contains_scans_result(db):
    assert not check(db, query="select email from users",
                     not_contains=["a@example.io"]).passed
    assert check(db, query="select email from users",
                 not_contains=["zzz-absent"]).passed
