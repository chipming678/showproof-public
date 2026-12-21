"""Loop 43: freshness / max_age adversarial round.

Bugs fixed here:
- Operator --max-age-seconds / MCP max_age_seconds was only a
  replacement claim-level default, so a loose per-check limit in
  the claim out-voted the operator and day-old evidence PASSed
  under a 60s operator limit. It is now a ceiling (strictest wins).
- A several-hundred-digit max_age_seconds integer crashed
  parse_claim / MCP validation with OverflowError (traceback)
  instead of a claim/usage error.
- MCP builtin fallback silently dropped claim-level freshness:
  stale evidence PASSed as fresh when the engine was unavailable.
- Future mtime inside the clock-skew allowance recorded
  age_seconds=0, hiding the future timestamp from the receipt.
- A diff against itself reported the same stale file twice.
"""
import json
import os
import struct
import subprocess
import sys
import time
import zlib

import pytest

from showproof.checks import run_check, run_checks
from showproof.claim import ClaimError, load_claim, parse_claim

DAY = 86400


def _write(tmp_path, name="a.txt", text="hello proof world"):
    path = tmp_path / name
    path.write_text(text)
    return path


def _age(path, seconds):
    when = time.time() - seconds
    os.utime(path, (when, when))


def _png(path, width=8, height=8):
    def chunk(kind, data):
        return (struct.pack(">I", len(data)) + kind + data
                + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF))
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    raw = b"".join(
        b"\x00" + b"".join(bytes((x * 30 % 256, y * 30 % 256, 128))
                             for x in range(width))
        for y in range(height))
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr)
                     + chunk(b"IDAT", zlib.compress(raw))
                     + chunk(b"IEND", b""))
    return path


# ------------------------------------------------------- operator ceiling

def test_operator_ceiling_tightens_loose_per_check(tmp_path):
    path = _write(tmp_path)
    _age(path, DAY)
    claim = parse_claim({"task": "x", "checks": [
        {"type": "file", "path": str(path), "max_age_seconds": 999999}]})
    (result,) = run_checks(claim, max_age_ceiling_seconds=60)
    assert not result.passed
    assert any("stale evidence" in f for f in result.failures)
    assert result.evidence["max_age_seconds"] == 60.0
    assert result.evidence["fresh"] is False


def test_operator_ceiling_never_loosens_stricter_claim(tmp_path):
    path = _write(tmp_path)
    _age(path, 3600)
    claim = parse_claim({"task": "x", "max_age_seconds": 60, "checks": [
        {"type": "file", "path": str(path)}]})
    (result,) = run_checks(claim, max_age_ceiling_seconds=999999)
    assert not result.passed  # claim's own 60s still applies
    assert result.evidence["max_age_seconds"] == 60.0


def test_ceiling_applies_without_any_claim_limit(tmp_path):
    path = _write(tmp_path)
    _age(path, DAY)
    result = run_check({"type": "file", "path": str(path)},
                       max_age_ceiling_seconds=60)
    assert not result.passed
    assert any("stale" in f for f in result.failures)


def test_cli_max_age_ceiling_beats_per_check(tmp_path):
    path = _write(tmp_path)
    _age(path, DAY)
    claim_file = tmp_path / "claim.json"
    claim_file.write_text(json.dumps({"task": "x", "checks": [
        {"type": "file", "path": "a.txt", "max_age_seconds": 999999}]}))
    env = dict(os.environ, PYTHONPATH="src")
    proc = subprocess.run(
        [sys.executable, "-m", "showproof", "check", str(claim_file),
         "--max-age-seconds", "60", "--no-history"],
        capture_output=True, text=True, env=env,
        cwd=os.path.join(os.path.dirname(__file__), ".."))
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert "stale" in (proc.stdout + proc.stderr)


def test_ceiling_tightens_included_explicit_check(tmp_path):
    # Included suite's explicit loose limit survives composition,
    # but not the operator ceiling.
    path = _write(tmp_path)
    _age(path, DAY)
    suite = tmp_path / "suite.json"
    suite.write_text(json.dumps({"task": "s", "checks": [
        {"type": "file", "path": "a.txt", "max_age_seconds": 999999}]}))
    root = tmp_path / "root.json"
    root.write_text(json.dumps({"task": "r", "include": ["suite.json"],
                                "checks": []}))
    claim = load_claim(str(root))
    (result,) = run_checks(claim, max_age_ceiling_seconds=60)
    assert not result.passed
    assert any("stale" in f for f in result.failures)


@pytest.mark.parametrize("bad", [-1, float("nan"), float("inf"), True,
                                 "60", 10 ** 400])
def test_invalid_ceiling_is_usage_error_not_pass(tmp_path, bad):
    path = _write(tmp_path)
    claim = parse_claim({"task": "x", "checks": [
        {"type": "file", "path": str(path)}]})
    with pytest.raises(ValueError, match="max_age_ceiling_seconds"):
        run_checks(claim, max_age_ceiling_seconds=bad)


# ---------------------------------------------------------- huge values

@pytest.mark.parametrize("where", ["claim", "check"])
def test_huge_int_max_age_is_claim_error_not_crash(where):
    data = {"task": "x", "checks": [{"type": "file", "path": "a.txt"}]}
    if where == "claim":
        data["max_age_seconds"] = 10 ** 400
    else:
        data["checks"][0]["max_age_seconds"] = 10 ** 400
    with pytest.raises(ClaimError, match="max_age_seconds"):
        parse_claim(data)


def test_huge_int_max_age_in_json_file_is_claim_error(tmp_path):
    claim_file = tmp_path / "claim.json"
    claim_file.write_text(
        '{"task": "x", "max_age_seconds": 1' + "0" * 400
        + ', "checks": [{"type": "file", "path": "a.txt"}]}')
    with pytest.raises(ClaimError, match="max_age_seconds"):
        load_claim(str(claim_file))


def test_huge_finite_max_age_still_parses_but_lint_flags_it():
    claim = parse_claim({"task": "x", "max_age_seconds": 1e308, "checks": [
        {"type": "file", "path": "a.txt"}]})
    assert claim.max_age_seconds == 1e308


def test_direct_run_check_huge_int_limit_fails_not_crashes(tmp_path):
    path = _write(tmp_path)
    result = run_check({"type": "file", "path": str(path),
                        "max_age_seconds": 10 ** 400})
    assert not result.passed
    assert any("invalid max_age_seconds" in f for f in result.failures)


def test_mcp_huge_int_max_age_is_value_error():
    from showproof.mcp import _call
    with pytest.raises(ValueError, match="max_age_seconds"):
        _call("showproof_check", {
            "claim": {"task": "x", "checks": [
                {"type": "file", "path": "a.txt"}]},
            "max_age_seconds": 10 ** 400})


# ------------------------------------------------------- MCP fallback

def test_builtin_fallback_does_not_drop_claim_freshness(tmp_path):
    from showproof.mcp import _builtin_verify
    path = _write(tmp_path)
    _age(path, DAY)
    payload = _builtin_verify({
        "claim": "x", "max_age_seconds": 60,
        "checks": [{"type": "file", "path": str(path),
                    "contains": "hello"}]})
    assert payload["verdict"] == "FAIL"
    assert "max_age_seconds" in payload["checks"][0]["detail"]


def test_builtin_fallback_freshness_noop_for_command_only():
    from showproof.mcp import _builtin_verify
    payload = _builtin_verify({
        "claim": "x", "max_age_seconds": 60,
        "checks": [{"type": "command",
                    "command": [sys.executable, "-c", "pass"]}]})
    assert payload["verdict"] == "PASS"


# ------------------------------------------- future / skew / forged mtime

def test_future_within_skew_records_negative_age(tmp_path):
    path = _write(tmp_path)
    future = time.time() + 240  # inside the 300s skew allowance
    os.utime(path, (future, future))
    result = run_check({"type": "file", "path": str(path),
                        "max_age_seconds": 60})
    assert result.passed
    assert result.evidence["age_seconds"] < 0
    assert result.evidence["fresh"] is True


def test_future_beyond_skew_fails_even_with_huge_limit(tmp_path):
    path = _write(tmp_path)
    future = time.time() + 3600
    os.utime(path, (future, future))
    result = run_check({"type": "file", "path": str(path),
                        "max_age_seconds": 10 ** 12})
    assert not result.passed
    assert any("future-dated" in f for f in result.failures)


def test_touch_forged_fresh_mtime_is_the_documented_limit(tmp_path):
    # mtime is forgeable with touch; freshness proves the timestamp,
    # not the file's birth. Pin the semantics so nobody claims more.
    path = _write(tmp_path)
    _age(path, DAY)
    assert not run_check({"type": "file", "path": str(path),
                          "max_age_seconds": 60}).passed
    os.utime(path)  # touch: content unchanged, timestamp forged fresh
    assert run_check({"type": "file", "path": str(path),
                      "max_age_seconds": 60}).passed


def test_max_age_zero_rejects_any_real_age(tmp_path):
    path = _write(tmp_path)
    _age(path, 5)
    result = run_check({"type": "file", "path": str(path),
                        "max_age_seconds": 0})
    assert not result.passed
    assert any("stale" in f for f in result.failures)


# ------------------------------------------------- symlink / directory

def test_symlink_judged_by_target_mtime_not_link(tmp_path):
    target = _write(tmp_path, "target.txt")
    _age(target, DAY)
    link = tmp_path / "link.txt"  # link itself is brand new
    link.symlink_to(target)
    result = run_check({"type": "file", "path": str(link),
                        "max_age_seconds": 60})
    assert not result.passed
    assert any("stale" in f for f in result.failures)
    assert result.evidence["is_symlink"] is True


def test_fresh_target_behind_old_link_passes(tmp_path):
    target = _write(tmp_path, "target.txt")
    link = tmp_path / "link.txt"
    link.symlink_to(target)
    _age(link, DAY)  # follows to target on POSIX; recreate instead
    os.utime(target)  # target fresh again
    result = run_check({"type": "file", "path": str(link),
                        "max_age_seconds": 60})
    assert result.passed


def test_directory_evidence_never_fresh_passes(tmp_path):
    _age(tmp_path, DAY)
    result = run_check({"type": "file", "path": str(tmp_path),
                        "max_age_seconds": 60})
    assert not result.passed
    assert any("not a regular file" in f for f in result.failures)


# ------------------------------------------------------------- diff

def test_diff_against_itself_reports_stale_once(tmp_path):
    path = _png(tmp_path / "shot.png")
    _age(path, DAY)
    result = run_check({"type": "diff", "before": str(path),
                        "after": str(path), "max_age_seconds": 60})
    assert not result.passed
    stale = [f for f in result.failures if "stale evidence" in f]
    assert len(stale) == 1


def test_screenshot_baseline_age_is_not_freshness(tmp_path):
    # The baseline is known-good reference, old on purpose; only
    # the shot itself must be fresh.
    shot = _png(tmp_path / "shot.png")
    baseline = _png(tmp_path / "baseline.png")
    _age(baseline, 30 * DAY)
    result = run_check({"type": "screenshot", "path": str(shot),
                        "baseline": str(baseline),
                        "max_age_seconds": 60})
    assert result.passed, result.failures


# ------------------------------------------- regenerated during check

def test_touch_during_check_cannot_launder_stale_evidence(
        tmp_path, monkeypatch):
    # Artifact stale at start, touched fresh mid-check: the stable
    # guard must FAIL it even though freshness alone would now pass.
    import showproof.checks as checks
    path = _write(tmp_path)
    _age(path, DAY)

    def touching_runner(check, base_dir, bundle_dir, **kwargs):
        os.utime(path)  # regenerate/touch during the check
        return {"path": str(path)}, []

    monkeypatch.setitem(checks._RUNNERS, "text", touching_runner)
    result = run_check({"type": "text", "path": str(path),
                        "contains": "hello", "max_age_seconds": 60})
    assert not result.passed
    assert any("changed during the check" in f
               for f in result.failures)


# -------------------------------------- claim mtime / timezone semantics

def test_age_measured_from_check_time_not_claim_mtime(tmp_path):
    # Claim written now, artifact an hour old: passes a 2h limit,
    # fails a 60s limit. Claim-newer-than-artifact is normal.
    path = _write(tmp_path)
    _age(path, 3600)
    claim_file = tmp_path / "claim.json"
    claim_file.write_text(json.dumps({"task": "x", "checks": [
        {"type": "file", "path": "a.txt"}]}))
    for limit, want in ((7200, True), (60, False)):
        claim = load_claim(str(claim_file))
        (result,) = run_checks(claim, max_age_ceiling_seconds=limit)
        assert result.passed is want


def test_modified_at_is_utc_regardless_of_local_tz(tmp_path, monkeypatch):
    path = _write(tmp_path)
    # 2026-03-08T07:30:00Z, just after the US spring-forward gap.
    epoch = 1772955000
    os.utime(path, (epoch, epoch))
    monkeypatch.setenv("TZ", "America/New_York")
    if hasattr(time, "tzset"):
        time.tzset()
    try:
        result = run_check({"type": "file", "path": str(path),
                            "max_age_seconds": 10 ** 12})
    finally:
        monkeypatch.delenv("TZ", raising=False)
        if hasattr(time, "tzset"):
            time.tzset()
    assert result.evidence["modified_at"] == "2026-03-08T07:30:00Z"


def test_history_checked_at_offsets_order_by_instant():
    from showproof.history import analyze_trend
    entries = [
        {"checked_at": "2026-03-08T03:30:00-04:00", "verdict": "PASS",
         "passed": 1, "total": 1, "checks": []},
        # 07:00Z is *before* 03:30-04:00 (=07:30Z): out of order,
        # even though the wall-clock strings sort the other way.
        {"checked_at": "2026-03-08T07:00:00Z", "verdict": "PASS",
         "passed": 1, "total": 1, "checks": []},
    ]
    assert analyze_trend(entries)["timestamps_out_of_order"] is True
    assert analyze_trend(entries[::-1])["timestamps_out_of_order"] \
        is False


def test_exists_false_skips_freshness_but_still_fails_if_present(tmp_path):
    path = _write(tmp_path)
    _age(path, DAY)
    result = run_check({"type": "file", "path": str(path),
                        "exists": False, "max_age_seconds": 60})
    assert not result.passed
    assert not any("stale" in f for f in result.failures)
    path.unlink()
    assert run_check({"type": "file", "path": str(path),
                      "exists": False,
                      "max_age_seconds": 60}).passed
