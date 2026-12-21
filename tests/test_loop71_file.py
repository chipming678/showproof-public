"""Loop 71: file check adversarial round 3.

Proven before the fix:
- exists: false + sha256/contains/min_bytes/max_age_seconds PASSed
  on a missing file with every other assertion silently dropped
  (claim layer and runner and MCP builtin).
- procfs size lie: /proc/version stats 0 bytes over 182 real
  bytes, so max_bytes: 0 PASSed and evidence said "bytes": 0 next
  to a hash of the real content. The sha256 cache key never moved
  for /proc/uptime, so a stale hash PASSed while content changed.
- Huge/sparse hang: a bare min_bytes claim hashed the whole file
  for unclaimed evidence (2GB sparse ~8s; 1TB sparse ~an hour).
- Unreadable file FAILed as a bare "check errored: PermissionError"
  with empty evidence.
- Direct-runner type confusion: exists: "false" flipped meaning,
  sha256: "" skipped the pin, NaN/negative/bool bounds vacated
  the size gate (claim layer already rejected all of these).

Fix: size is bytes actually read while hashing (stat_bytes
recorded when they differ), such files are never hash-cached,
unclaimed hashing stops at the 256MB identity cap (stat-judged,
sha256_skipped recorded; a claimed pin always hashes),
exists: false combinations are rejected, unreadable evidence
FAILs with its receipt intact, runner shape guards mirror the
claim layer, symlink evidence names the target kind. MCP builtin
verifier gets the same semantics.
"""
import hashlib
import os
import socket
import sys
import time

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof import checks as checks_mod  # noqa: E402
from showproof import mcp as mcp_mod  # noqa: E402
from showproof.checks import run_check, run_checks  # noqa: E402
from showproof.claim import ClaimError, parse_claim  # noqa: E402


def _claim(tmp_path, checks, **extra):
    claim = parse_claim({"task": "t", "checks": checks, **extra})
    claim.base_dir = str(tmp_path)
    return claim


def _run(tmp_path, check):
    return run_checks(_claim(tmp_path, [check]))[0]


# ------------------------------------------------ exists: false combos

@pytest.mark.parametrize("extra", [
    {"sha256": "0" * 64},
    {"contains": "hello"},
    {"not_contains": "hello"},
    {"min_bytes": 1},
    {"max_bytes": 1},
    {"max_age_seconds": 60},
])
def test_exists_false_combination_rejected_at_claim_layer(tmp_path, extra):
    with pytest.raises(ClaimError, match="exists: false cannot combine"):
        _claim(tmp_path, [{"type": "file", "path": "nope.txt",
                           "exists": False, **extra}])


@pytest.mark.parametrize("extra", [
    {"sha256": "0" * 64}, {"contains": "hello"}, {"min_bytes": 9999},
])
def test_exists_false_combination_fails_in_runner(tmp_path, extra):
    result = run_check({"type": "file", "path": "nope.txt",
                        "exists": False, **extra},
                       base_dir=str(tmp_path))
    assert not result.passed
    assert "exists: false cannot combine" in result.failures[0]


def test_exists_false_combination_fails_in_mcp_builtin(tmp_path):
    ok, detail = mcp_mod._check_file(
        {"path": str(tmp_path / "nope.txt"), "exists": False,
         "sha256": "0" * 64, "contains": "hello"})
    assert not ok
    assert "cannot combine" in detail


def test_claim_level_max_age_with_exists_false_still_passes(tmp_path):
    # Claim-level freshness is composition, not a per-check
    # assertion about the absent file: it must not trip the
    # combination rule (freshness skips absent evidence).
    result = run_checks(_claim(
        tmp_path,
        [{"type": "file", "path": "nope.txt", "exists": False}],
        max_age_seconds=60))[0]
    assert result.passed, result.failures
    assert result.evidence["identity_reverified"] == {
        "method": "absence", "ok": True}


def test_exists_false_plain_absence_passes(tmp_path):
    assert _run(tmp_path, {"type": "file", "path": "nope.txt",
                           "exists": False}).passed


# --------------------------------------------------- procfs / size honesty

@pytest.mark.skipif(not os.path.exists("/proc/version"),
                    reason="Linux procfs (/proc) required")
def test_procfs_size_is_bytes_actually_read(tmp_path):
    real = len(open("/proc/version", "rb").read())
    assert real > 0 and os.stat("/proc/version").st_size == 0
    result = _run(tmp_path, {"type": "file", "path": "/proc/version",
                             "min_bytes": 0, "max_bytes": 0})
    assert not result.passed  # max_bytes: 0 over real content
    assert result.evidence["bytes"] == real
    assert result.evidence["stat_bytes"] == 0
    ok = _run(tmp_path, {"type": "file", "path": "/proc/version",
                         "contains": "Linux"})
    assert ok.passed, ok.failures
    assert ok.evidence["bytes"] == real


@pytest.mark.skipif(not os.path.exists("/proc/uptime"),
                    reason="Linux procfs (/proc) required")
def test_procfs_hash_is_never_served_stale_from_cache(tmp_path):
    first = _run(tmp_path, {"type": "file", "path": "/proc/uptime",
                            "min_bytes": 0})
    time.sleep(1.2)
    second = _run(tmp_path, {"type": "file", "path": "/proc/uptime",
                             "min_bytes": 0})
    assert first.passed and second.passed
    assert first.evidence["sha256"] != second.evidence["sha256"]
    # Kernel pseudo-file content moves on its own, so identity
    # re-verification is existence-only and says so; it must
    # never flip the PASS on tick timing (regression: shard run
    # failed when uptime ticked between judge and re-verify).
    assert second.evidence["identity_reverified"] == {
        "method": "volatile", "ok": True}
    for _ in range(20):
        again = _run(tmp_path, {"type": "file",
                                "path": "/proc/uptime",
                                "min_bytes": 0})
        assert again.passed, again.failures


@pytest.mark.skipif(not os.path.exists("/proc/version"),
                    reason="Linux procfs (/proc) required")
def test_procfs_size_honesty_in_mcp_builtin():
    ok, detail = mcp_mod._check_file(
        {"path": "/proc/version", "min_bytes": 0, "max_bytes": 0})
    assert not ok
    assert "want <= 0" in detail


# ------------------------------------------------------ huge / sparse cap

def test_unclaimed_hash_skipped_over_cap(tmp_path, monkeypatch):
    monkeypatch.setattr(checks_mod, "_IDENTITY_HASH_CAP", 10)
    (tmp_path / "big.bin").write_bytes(b"x" * 100)
    result = _run(tmp_path, {"type": "file", "path": "big.bin",
                             "min_bytes": 50})
    assert result.passed, result.failures
    assert "sha256" not in result.evidence
    assert "sha256_skipped" in result.evidence
    assert result.evidence["bytes"] == 100
    assert result.evidence["identity_reverified"]["method"] == \
        "stat-size-mtime"


def test_claimed_sha_always_hashes_over_cap(tmp_path, monkeypatch):
    monkeypatch.setattr(checks_mod, "_IDENTITY_HASH_CAP", 10)
    data = b"x" * 100
    (tmp_path / "big.bin").write_bytes(data)
    result = _run(tmp_path, {
        "type": "file", "path": "big.bin",
        "sha256": hashlib.sha256(data).hexdigest()})
    assert result.passed, result.failures
    assert result.evidence["sha256"] == hashlib.sha256(data).hexdigest()


def test_sparse_huge_min_bytes_does_not_hash(tmp_path):
    path = tmp_path / "sparse.bin"
    with open(path, "wb") as fh:
        fh.truncate(2 * 1024 ** 3)
    started = time.time()
    result = _run(tmp_path, {"type": "file", "path": "sparse.bin",
                             "min_bytes": 1000})
    elapsed = time.time() - started
    assert result.passed, result.failures
    assert elapsed < 5  # hashing 2GB of zeros took ~8s before
    assert "sha256_skipped" in result.evidence


# --------------------------------------------------------- unreadable

def test_unreadable_file_fails_with_evidence(tmp_path):
    path = tmp_path / "secret.txt"
    path.write_text("hello world")
    os.chmod(path, 0)
    try:
        if os.access(path, os.R_OK):
            pytest.skip("running with read override (root)")
        result = _run(tmp_path, {"type": "file", "path": "secret.txt",
                                 "contains": "hello"})
    finally:
        os.chmod(path, 0o644)
    assert not result.passed
    assert "cannot be read" in result.failures[0]
    assert "check errored" not in result.failures[0]
    assert result.evidence["exists"] is True
    assert result.evidence["kind"] == "file"
    assert result.evidence["bytes"] == 11


# ------------------------------------------------- runner shape guards

@pytest.mark.parametrize("check", [
    {"exists": "false"},
    {"exists": 0},
    {"sha256": ""},
    {"sha256": "abc"},
    {"min_bytes": True},
    {"min_bytes": -1},
    {"min_bytes": "999"},
    {"max_bytes": float("nan")},
])
def test_runner_rejects_type_confused_fields(tmp_path, check):
    (tmp_path / "a.txt").write_text("hello")
    result = run_check({"type": "file", "path": "a.txt", **check},
                       base_dir=str(tmp_path))
    assert not result.passed
    assert "check errored" not in result.failures[0]


# ------------------------------------------- attacked but already sound

def test_special_files_fail_without_hanging(tmp_path):
    os.mkfifo(tmp_path / "fifo")
    os.symlink("fifo", tmp_path / "linkfifo")
    os.symlink("ghost", tmp_path / "broken")
    (tmp_path / "dir").mkdir()
    sock = socket.socket(socket.AF_UNIX)
    cwd = os.getcwd()
    os.chdir(tmp_path)  # AF_UNIX paths cap ~107 chars; bind short
    try:
        sock.bind("sock")
    finally:
        os.chdir(cwd)
    try:
        for name, kind in [("fifo", "fifo"), ("dir", "directory"),
                           ("sock", "socket"),
                           ("broken", "broken symlink")]:
            result = _run(tmp_path, {"type": "file", "path": name,
                                     "contains": "x"})
            assert not result.passed, name
            assert result.evidence["kind"] == kind, name
            absent = _run(tmp_path, {"type": "file", "path": name,
                                     "exists": False})
            assert not absent.passed, name
        link = _run(tmp_path, {"type": "file", "path": "linkfifo",
                               "contains": "x"})
        assert not link.passed
        assert link.evidence["kind"] == "symlink"
        assert link.evidence["target_kind"] == "fifo"
    finally:
        sock.close()
    for device in ("/dev/null", "/dev/zero"):
        if os.path.exists(device):
            result = _run(tmp_path, {"type": "file", "path": device,
                                     "contains": "x"})
            assert not result.passed
            assert result.evidence["kind"] == "device"


def test_bounds_exact_and_sha_case_and_prefix(tmp_path):
    (tmp_path / "a.txt").write_text("hello")
    digest = hashlib.sha256(b"hello").hexdigest()
    assert _run(tmp_path, {"type": "file", "path": "a.txt",
                           "min_bytes": 5, "max_bytes": 5}).passed
    assert _run(tmp_path, {"type": "file", "path": "a.txt",
                           "sha256": digest.upper()}).passed
    with pytest.raises(ClaimError, match="64 hex"):
        _claim(tmp_path, [{"type": "file", "path": "a.txt",
                           "sha256": digest[:16]}])


def test_empty_needles_fail_in_runner_too(tmp_path):
    (tmp_path / "a.txt").write_text("hello")
    for field in ("contains", "not_contains"):
        for value in ([], ""):
            result = run_check({"type": "file", "path": "a.txt",
                                field: value},
                               base_dir=str(tmp_path))
            assert not result.passed, (field, value)


def test_needle_across_chunk_boundary_and_binary(tmp_path):
    (tmp_path / "big.bin").write_bytes(
        b"x" * ((1 << 20) - 3) + b"NEEDLE" + b"y" * 100)
    assert _run(tmp_path, {"type": "file", "path": "big.bin",
                           "contains": "NEEDLE"}).passed
    (tmp_path / "big2.bin").write_bytes(
        b"x" * ((1 << 20) - 3) + b"FORBIDDEN" + b"y" * 100)
    assert not _run(tmp_path, {"type": "file", "path": "big2.bin",
                               "not_contains": "FORBIDDEN"}).passed
    (tmp_path / "bin.dat").write_bytes(b"\x00\x01hello\x00world")
    assert _run(tmp_path, {"type": "file", "path": "bin.dat",
                           "contains": "hello"}).passed


def test_tilde_and_env_var_paths_are_literal(tmp_path):
    (tmp_path / "a.txt").write_text("hello")
    for path in ("~/a.txt", "$HOME/a.txt"):
        result = _run(tmp_path, {"type": "file", "path": path})
        assert not result.passed, path
        assert result.evidence["kind"] == "missing"


def test_hardlink_is_a_regular_file(tmp_path):
    (tmp_path / "a.txt").write_text("hello")
    os.link(tmp_path / "a.txt", tmp_path / "hard.txt")
    assert _run(tmp_path, {"type": "file", "path": "hard.txt",
                           "contains": "hello"}).passed
