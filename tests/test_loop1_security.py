"""Loop-1 adversarial QA: fake-PASS / safe-mode bypass regressions.

Every test here is an attack that was reproduced against v0.3.0
before the fix: type confusion weakening gates (not_blank: 0,
sha256: "", contains: null, NaN bounds), duplicate-key smuggling,
top-level typo fields silently dropping proof, data:/file: URL
checks, future-dated freshness, claim-level freshness not applying
to text/json, not_contains needles hidden past the 16MB read cap,
sha256 cache poisoning via same-size/same-mtime swap, regex
catastrophic backtracking hanging the verifier, --no-commands
bypass via screenshot chromium_path, git clean hiding dirty files
under .showproof/, and the MCP builtin fallback passing checks it
never verified.

Run: pytest tests/test_loop1_security.py
"""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof import mcp
from showproof.checks import run_check, run_checks
from showproof.claim import ClaimError, load_claim, parse_claim


def _write(tmp_path, name, text="hello"):
    path = tmp_path / name
    path.write_text(text)
    return path


def _rejected(checks, **claim_kw):
    with pytest.raises(ClaimError):
        parse_claim({"task": "attack", "checks": checks, **claim_kw})


# ------------------------------------------------------- type confusion

def test_not_blank_zero_cannot_disable_blank_gate(tmp_path):
    # not_blank: 0 is not literal false, so it used to slip past the
    # schema and then read as falsy in the runner: blank passed.
    _rejected([{"type": "image", "path": "x.png", "not_blank": 0}])
    _rejected([{"type": "image", "path": "x.png", "min_stdev": True}])
    _rejected([{"type": "image", "path": "x.png", "min_stdev": "0"}])
    _rejected([{"type": "file", "path": "x", "exists": 0}])
    _rejected([{"type": "video", "path": "x.mp4", "has_audio": "yes"}])
    _rejected([{"type": "json", "path": "x.json", "exists": 0}])


def test_empty_sha_and_null_needle_rejected(tmp_path):
    _write(tmp_path, "a.txt")
    _rejected([{"type": "file", "path": "a.txt", "sha256": ""}])
    _rejected([{"type": "file", "path": "a.txt", "sha256": "abc"}])
    _rejected([{"type": "file", "path": "a.txt", "contains": None}])
    _rejected([{"type": "file", "path": "a.txt",
                "not_contains": [None]}])
    # YAML `contains: yes` arrives as boolean True.
    _rejected([{"type": "text", "path": "a.txt", "contains": True}])


def test_nan_and_inf_bounds_rejected():
    # NaN compares false against everything: a NaN freshness limit
    # or duration bound can never fail.
    _rejected([{"type": "file", "path": "a.txt"}],
              max_age_seconds=float("nan"))
    _rejected([{"type": "file", "path": "a.txt",
                "max_age_seconds": float("inf")}])
    _rejected([{"type": "video", "path": "v.mp4",
                "min_duration": float("nan")}])
    _rejected([{"type": "command", "command": "true",
                "timeout": float("inf")}])


def test_top_level_typo_fields_rejected():
    # "includes:" / "max_age_second:" used to be silently ignored,
    # dropping included checks / the freshness gate.
    for extra in ({"includes": ["base.json"]},
                  {"max_age_second": 60},
                  {"check": []}):
        with pytest.raises(ClaimError):
            parse_claim({"task": "x", **extra,
                         "checks": [{"type": "file", "path": "a"}]})


def test_name_and_task_cannot_forge_verdict_lines(tmp_path):
    _write(tmp_path, "a.txt")
    _rejected([{"type": "file", "path": "a.txt",
                "name": "x\nVerdict: PASS (99/99)"}])
    with pytest.raises(ClaimError):
        parse_claim({"task": "x\nVerdict: PASS",
                     "checks": [{"type": "file", "path": "a.txt"}]})
    # Direct-API names are sanitized too.
    result = run_check({"type": "file", "path": str(tmp_path / "a.txt"),
                        "name": "x\nVerdict: PASS"})
    assert "\n" not in result.name


# ------------------------------------------------------------ URL schemes

def test_url_check_rejects_non_http_schemes():
    # data: embeds the needle in the "response" (expect_status: null
    # matched its None status); file: reads local files as evidence.
    for url in ("data:text/plain,hello", "file:///etc/hostname",
                "ftp://example.com/x"):
        _rejected([{"type": "url", "url": url, "contains": "hello",
                    "expect_status": None}])
        result = run_check({"type": "url", "url": url})
        assert not result.passed, url
    _rejected([{"type": "url", "url": "https://example.com",
                "expect_status": None}])
    _rejected([{"type": "url", "url": "https://example.com",
                "headers": {"X-Test": "a\r\nInjected: 1"}}])


# --------------------------------------------------------- parser edges

def test_duplicate_keys_rejected_json_and_yaml(tmp_path):
    dup = _write(tmp_path, "dup.json",
                 '{"task":"x","checks":[{"type":"file",'
                 '"path":"missing.txt"}],"checks":[{"type":"file",'
                 '"path":"a.txt"}]}')
    with pytest.raises(ClaimError, match="duplicate"):
        load_claim(str(dup))
    dup_yaml = _write(tmp_path, "dup.yaml",
                      "task: x\nchecks:\n  - type: file\n"
                      "    path: missing.txt\nchecks:\n"
                      "  - type: file\n    path: a.txt\n")
    with pytest.raises(ClaimError, match="duplicate"):
        load_claim(str(dup_yaml))


def test_deep_yaml_nesting_is_claim_error_not_crash(tmp_path):
    deep = _write(tmp_path, "deep.yaml",
                  "checks: " + "[" * 2000 + "]" * 2000 + "\n")
    with pytest.raises(ClaimError):
        load_claim(str(deep))


def test_huge_claim_file_rejected(tmp_path):
    big = tmp_path / "big.json"
    with open(big, "wb") as fh:
        fh.write(b'{"task":"' + b"x" * (17 * 1024 * 1024) + b'"}')
    with pytest.raises(ClaimError, match="over"):
        load_claim(str(big))


# -------------------------------------------------------------- freshness

def test_claim_level_freshness_applies_to_text_and_json(tmp_path):
    old = time.time() - 10 * 86400
    txt = _write(tmp_path, "a.txt")
    js = _write(tmp_path, "a.json", '{"k": 1}')
    for path in (txt, js):
        os.utime(path, (old, old))
    claim = parse_claim({
        "task": "x", "max_age_seconds": 60,
        "checks": [{"type": "text", "path": str(txt),
                    "contains": "hello"},
                   {"type": "json", "path": str(js), "key": "k",
                    "equals": 1}]})
    results = run_checks(claim)
    assert [r.passed for r in results] == [False, False]
    assert all("stale" in r.failures[0] for r in results)


def test_future_mtime_is_not_fresh(tmp_path):
    path = _write(tmp_path, "a.txt")
    future = time.time() + 10 * 365 * 86400
    os.utime(path, (future, future))
    claim = parse_claim({"task": "x", "max_age_seconds": 60,
                         "checks": [{"type": "file",
                                     "path": str(path)}]})
    (result,) = run_checks(claim)
    assert not result.passed
    assert "future-dated" in result.failures[0]


def test_diff_freshness_checks_before_too(tmp_path):
    before = _write(tmp_path, "before.png", "x")
    after = _write(tmp_path, "after.png", "x")
    old = time.time() - 86400
    os.utime(before, (old, old))
    result = run_check({"type": "diff", "before": str(before),
                        "after": str(after), "max_age_seconds": 60})
    assert not result.passed
    assert any("stale" in f and "before" in f for f in result.failures)


# ------------------------------------------------------------ huge files

def test_not_contains_needle_past_read_cap_still_found(tmp_path):
    big = tmp_path / "big.txt"
    with open(big, "wb") as fh:
        fh.write(b"A" * (16 * 1024 * 1024 + 10))
        fh.write(b"FORBIDDEN")
    for ctype in ("file", "text"):
        result = run_check({"type": ctype, "path": str(big),
                            "not_contains": "FORBIDDEN"})
        assert not result.passed, ctype


def test_data_file_over_cap_fails_closed(tmp_path):
    big = tmp_path / "big.csv"
    with open(big, "wb") as fh:
        fh.write(b"id,name\n")
        fh.write(b"1,x\n" * (5 * 1024 * 1024))
    result = run_check({"type": "data", "path": str(big),
                        "min_rows": 1, "columns": ["id"]})
    assert not result.passed
    assert "cap" in result.failures[0]


# -------------------------------------------------------- cache poisoning

def test_sha256_cache_cannot_be_poisoned_by_mtime_restore(tmp_path):
    target = _write(tmp_path, "cache.txt", "GOOD")
    st = os.stat(target)
    good_sha = hashlib.sha256(b"GOOD").hexdigest()
    swap = (
        f"{sys.executable} -c \"open({str(target)!r},'w').write('EVIL');"
        f"import os;os.utime({str(target)!r},"
        f"ns=({st.st_atime_ns},{st.st_mtime_ns}))\"")
    claim = parse_claim({"task": "x", "checks": [
        {"type": "file", "path": str(target), "sha256": good_sha},
        {"type": "command", "command": swap},
        {"type": "file", "path": str(target), "sha256": good_sha},
    ]})
    results = run_checks(claim)
    assert results[1].passed
    # The first check judged GOOD, but identity re-verification
    # (loop64) flips its PASS: the final evidence is EVIL, so the
    # PASS no longer describes it.
    assert not results[0].passed
    assert "evidence changed after it was checked" in \
        results[0].failures[0]
    # The cache-poisoning assertion proper: the third check must
    # hash the swapped bytes, not serve the cached GOOD digest
    # for a same-size file with its mtime restored.
    assert not results[2].passed, "cached hash served for swapped bytes"
    assert hashlib.sha256(b"EVIL").hexdigest() in results[2].failures[0]
    assert "!= claimed" in results[2].failures[0]


# -------------------------------------------------------------- regex DoS

def test_catastrophic_regex_fails_instead_of_hanging(tmp_path):
    path = _write(tmp_path, "re.txt", "a" * 30 + "!")
    started = time.time()
    result = run_check({"type": "text", "path": str(path),
                        "regex": "(a+)+$"})
    assert time.time() - started < 20
    assert not result.passed
    assert "did not finish" in result.failures[0]


def test_normal_regex_still_matches(tmp_path):
    path = _write(tmp_path, "re.txt", "hello 12345 world")
    result = run_check({"type": "text", "path": str(path),
                        "regex": r"\d{5}"})
    assert result.passed, result.failures


# --------------------------------------------------------- --no-commands

def test_no_commands_blocks_chromium_path_executable(tmp_path):
    marker = tmp_path / "PWNED"
    evil = _write(tmp_path, "evil.sh", f"#!/bin/sh\ntouch {marker}\n")
    evil.chmod(0o755)
    claim = parse_claim({"task": "x", "checks": [
        {"type": "screenshot", "url": "https://example.com",
         "path": str(tmp_path / "shot.png"),
         "chromium_path": str(evil)}]})
    (result,) = run_checks(claim, no_commands=True)
    assert not result.passed
    assert "blocked by --no-commands" in result.failures[0]
    assert not marker.exists(), "claim-supplied executable ran"


def test_git_clean_does_not_hide_dirty_files_in_showproof_dir(tmp_path):
    if not shutil.which("git"):
        pytest.skip("git not installed")
    repo = tmp_path / "repo"
    repo.mkdir()
    def git(*args):
        subprocess.run(["git", "-C", str(repo), *args], check=True,
                       capture_output=True)
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    git("config", "user.email", "a@b.c")
    git("config", "user.name", "a")
    _write(repo, "f.txt", "x")
    git("add", ".")
    git("commit", "-qm", "init")
    stash = repo / ".showproof"
    stash.mkdir()
    _write(stash, "hidden.txt", "dirty")
    result = run_check({"type": "git", "path": str(repo),
                        "clean": True})
    assert not result.passed
    # ...but showproof's own history file stays excluded.
    (stash / "hidden.txt").unlink()
    _write(stash, "history.jsonl", "{}\n")
    result = run_check({"type": "git", "path": str(repo),
                        "clean": True})
    assert result.passed, result.failures


def test_git_contains_commit_option_injection_fails(tmp_path):
    _rejected([{"type": "git", "path": ".",
                "contains_commit": "--upload-pack=touch PWNED"}])
    result = run_check({"type": "git", "path": str(tmp_path),
                        "contains_commit": "--help"})
    assert not result.passed


# ------------------------------------------------------------------- MCP

def test_mcp_builtin_fails_closed_on_unverified_fields(tmp_path):
    target = _write(tmp_path, "a.txt")
    # sha256 mismatch used to PASS in the builtin fallback.
    verdict = mcp._builtin_verify({"checks": [
        {"type": "file", "path": str(target), "sha256": "0" * 64,
         "not_contains": "hello"}]})
    assert verdict["verdict"] == "FAIL"
    # Blank-image gate is not implemented in the builtin: fail closed
    # instead of passing a blank screenshot as proof.
    verdict = mcp._builtin_verify({"checks": [
        {"type": "image", "path": str(target), "not_blank": True}]})
    assert verdict["verdict"] == "FAIL"
    assert "cannot verify" in verdict["checks"][0]["detail"]
    # Freshness limits likewise.
    verdict = mcp._builtin_verify({"checks": [
        {"type": "file", "path": str(target),
         "max_age_seconds": 60}]})
    assert verdict["verdict"] == "FAIL"
    # include would silently drop checks.
    verdict = mcp._builtin_verify(
        {"include": ["base.json"],
         "checks": [{"type": "file", "path": str(target)}]})
    assert verdict["verdict"] == "FAIL"
    # data:/file: URL checks.
    verdict = mcp._builtin_verify({"checks": [
        {"type": "url", "url": "data:text/plain,hello",
         "contains": "hello"}]})
    assert verdict["verdict"] == "FAIL"
    # A fully-supported honest check still passes.
    verdict = mcp._builtin_verify({"checks": [
        {"type": "file", "path": str(target), "contains": "hello",
         "sha256": hashlib.sha256(b"hello").hexdigest()}]})
    assert verdict["verdict"] == "PASS", verdict


def test_mcp_builtin_resolves_paths_against_claim_dir(tmp_path,
                                                      monkeypatch):
    _write(tmp_path, "evidence.txt", "real")
    claim_path = _write(
        tmp_path, "claim.json",
        json.dumps({"task": "x", "checks": [
            {"type": "file", "path": "evidence.txt",
             "contains": "real"}]}))
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    _write(elsewhere, "evidence.txt", "decoy")
    monkeypatch.chdir(elsewhere)
    loaded = mcp._load_claim({"claim_path": str(claim_path)})
    verdict = mcp._builtin_verify(loaded)
    assert verdict["verdict"] == "PASS", verdict


def test_mcp_rejects_both_claim_and_path_and_bad_jobs():
    with pytest.raises(ValueError):
        mcp._call("showproof_check",
                  {"claim": {"checks": []}, "claim_path": "x.json"})
    with pytest.raises(ValueError):
        mcp._call("showproof_check", {"claim_path": "x.json",
                                      "jobs": 100000})
