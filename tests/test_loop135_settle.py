"""Loop-135 settle: the four test_loop2_ci failures, root-caused.

- test_schema_bounds_match_runtime: url expect_status grew an
  anyOf (exact int | "2xx" class | distinct list, loop110), so the
  flat minimum/maximum the test read no longer exist; the bounds
  moved inside. The schema side also had three real drifts, fixed
  there: the status list and not_expect_headers lacked
  uniqueItems (runtime rejects duplicates), not_expect_headers
  carried an invented maxItems 1000 (runtime accepts more, like
  expect_headers), and archive format used a bare \\s (ECMA \\s
  blesses \\ufeffzip and rejects \\x85zip, opposite the runtime's
  str.strip()).
- test_schema_runtime_boundary_parity: KeyError 'archive' -- the
  walker never learned the 15th check type (or the loop110 url
  header fields). Coverage added in test_loop2_ci; this file pins
  the decisions that coverage now enforces.
- test_fresh_types_agree_everywhere: explain/strength include
  archive and they are right -- runtime fields, _freshness_failures,
  schema, MCP and docs all treat archive as file-backed. The
  test's want-set was stale.
- test_precommit_value_flags_and_worst_code: precommit_main([])
  discovers tracked claims from the git index (always_run,
  loop119), so from the repo root it judged this repo's claims
  and returned their worst code (1), not 2. The test now runs
  that assertion from a fresh tmp dir; the contract (no tracked
  claims -> exit 2) is pinned here too.
"""
import json
import os
import sys
import tempfile
import time
import zipfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.checks import run_check  # noqa: E402
from showproof.claim import parse_claim  # noqa: E402
from showproof.precommit import main as precommit_main  # noqa: E402

ROOT = os.path.join(os.path.dirname(__file__), "..")


def _branches():
    with open(os.path.join(ROOT, "claim.schema.json"),
              encoding="utf-8") as fh:
        schema = json.load(fh)
    items = schema["properties"]["checks"]["items"]["oneOf"]
    return {b["properties"]["type"]["const"]: b for b in items}


def _tmp():
    return tempfile.mkdtemp(prefix="showproof-loop135-")


def test_archive_freshness_agrees_on_every_surface():
    from showproof.explain import FRESH_TYPES as explain_fresh
    from showproof.explain import lint_claim
    from showproof.mcp import _builtin_verify
    from showproof.strength import FRESH_TYPES as strength_fresh
    from showproof.strength import proof_strength

    assert "archive" in explain_fresh
    assert "archive" in strength_fresh
    assert "max_age_seconds" in \
        _branches()["archive"]["properties"]
    # docs name archive in the freshness list, not just the type list
    with open(os.path.join(ROOT, "docs", "claim-format.md"),
              encoding="utf-8") as fh:
        docs = fh.read()
    fresh_row = next(line for line in docs.splitlines()
                     if "Accepted on every file-backed type" in line)
    assert "`archive`" in fresh_row, fresh_row
    # lint warns and strength scores 0 without a limit; both
    # clear with one
    bare = parse_claim({"task": "t", "checks": [
        {"type": "archive", "path": "a.zip",
         "contains": "dist/app.py"}]})
    messages = " | ".join(w["message"] for w in lint_claim(bare))
    assert "freshness" in messages, messages
    assert proof_strength(bare)["components"]["freshness"][
        "points"] == 0
    aged = parse_claim({"task": "t", "checks": [
        {"type": "archive", "path": "a.zip",
         "contains": "dist/app.py", "max_age_seconds": 3600}]})
    assert proof_strength(aged)["components"]["freshness"][
        "points"] > 0
    # MCP builtin fallback fails closed on claim-level freshness
    # for archive instead of silently dropping the limit
    result = _builtin_verify(
        {"task": "t", "max_age_seconds": 60, "checks": [
            {"type": "archive", "path": "a.zip"}]})
    assert result["verdict"] == "FAIL", result
    assert "freshness" in result["checks"][0]["detail"], result


def test_archive_stale_evidence_fails_at_runtime():
    d = _tmp()
    path = os.path.join(d, "release.zip")
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("dist/app.py", "print('hi')\n")
    fresh = run_check(
        {"type": "archive", "path": "release.zip",
         "contains": "dist/app.py", "max_age_seconds": 3600},
        base_dir=d)
    assert fresh.passed, fresh.failures
    old = time.time() - 86400
    os.utime(path, (old, old))
    stale = run_check(
        {"type": "archive", "path": "release.zip",
         "contains": "dist/app.py", "max_age_seconds": 60},
        base_dir=d)
    assert not stale.passed
    assert any("stale evidence" in f for f in stale.failures), \
        stale.failures


def test_schema_settle_decisions():
    branches = _branches()
    url = branches["url"]["properties"]
    # distinctness is schema-expressible: uniqueItems, not a
    # runtime-only note
    status_list = url["expect_status"]["anyOf"][2]
    assert status_list["uniqueItems"] is True
    assert status_list["maxItems"] == 500  # the whole 100-599 range
    assert url["not_expect_headers"]["uniqueItems"] is True
    # no invented caps: the runtime accepts >1000 header names
    # on both assertion fields, so the schema must too
    assert "maxItems" not in url["not_expect_headers"]
    assert "maxProperties" not in url["expect_headers"]
    parse_claim({"task": "t", "checks": [
        {"type": "url", "url": "https://example.com",
         "not_expect_headers": [f"X-{i}" for i in range(1001)],
         "expect_status": list(range(100, 600))}]})
    # archive format whitespace is Python str.strip()'s set,
    # spelled out -- never a bare \s (ECMA \s differs both ways)
    pattern = branches["archive"]["properties"]["format"]["pattern"]
    assert r"\s" not in pattern, pattern
    assert r"\u001c-\u001f" in pattern, pattern
    assert r"\ufeff" not in pattern, pattern


def test_precommit_no_claims_is_hermetic_exit_2():
    # Empty argv discovers tracked claims from the git index
    # (loop119); with none tracked it is exit 2, never a vacuous
    # pass. Run outside any repo so the result cannot depend
    # on the caller's repo (the original failure: repo root
    # returned this repo's own worst verdict, 1). A fresh tmp
    # dir is not enough (loop242): with TMPDIR inside a repo
    # it is inside one too, and only cwd-relative ls-files
    # kept this green.
    import shutil
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from conftest import make_non_repo_dir
    d = str(make_non_repo_dir())
    cwd = os.getcwd()
    os.chdir(d)
    try:
        assert precommit_main([]) == 2
    finally:
        os.chdir(cwd)
        shutil.rmtree(d, ignore_errors=True)
