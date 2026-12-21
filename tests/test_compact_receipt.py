"""Compact receipt: one-line verdict, failures only, delta mode."""
import json
import os
import subprocess
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.report import compact_summary, compact_verdict


def _claim(tmp_path, checks):
    path = tmp_path / "claim.json"
    path.write_text(json.dumps(
        {"task": "compact test", "checks": checks}))
    return str(path)


def _run(*argv, cwd):
    env = dict(os.environ, PYTHONPATH=os.path.join(
        os.path.dirname(__file__), "..", "src"))
    return subprocess.run(
        [sys.executable, "-m", "showproof", *argv],
        capture_output=True, text=True, cwd=cwd, env=env,
        timeout=60)


def _results(*statuses):
    return [{"type": "file", "name": f"check-{i}", "status": s,
             "detail": f"detail {i}", "evidence": {"sha256": str(i)}}
            for i, s in enumerate(statuses)]


CLAIM = {"task": "t", "checks": [
    {"type": "file", "path": "a.txt", "exists": True}]}


def test_compact_pass_is_one_line():
    text = compact_verdict(CLAIM, _results("pass", "pass"))
    lines = text.splitlines()
    assert len(lines) == 1
    assert lines[0].startswith("PASS 2/2 strength ")
    assert "does not prove:" in lines[0]
    assert "check-0" not in text


def test_compact_fail_lists_only_failures():
    text = compact_verdict(CLAIM, _results("pass", "fail", "error"))
    lines = text.splitlines()
    assert lines[0].startswith("FAIL 1/3 strength ")
    assert "check-0" not in text
    assert "[FAIL] check-1: detail 1" in text
    assert "[ERROR] check-2: detail 2" in text


def test_compact_summary_payload():
    payload = compact_summary(CLAIM, _results("pass", "fail"))
    assert payload["verdict"] == "FAIL"
    assert payload["passed"] == 1 and payload["total"] == 2
    assert [f["name"] for f in payload["failed"]] == ["check-1"]
    assert payload["non_claims_short"]


def test_delta_unchanged_and_changed():
    before = {"verdict": "FAIL", "checks": _results("pass", "fail")}
    same = compact_verdict(CLAIM, _results("pass", "fail"),
                           since=before)
    assert "no check changes since FAIL (2 unchanged)" in same
    changed = compact_verdict(CLAIM, _results("pass", "pass"),
                              since=before)
    assert "[fail->pass] check-1" in changed
    assert "check-0" not in changed
    payload = compact_summary(CLAIM, _results("pass", "pass"),
                              since=before)
    assert payload["unchanged"] == 1
    assert payload["changed"][0]["change"] == "fail->pass"


def test_delta_added_removed_and_bad_since():
    before = {"verdict": "PASS", "checks": _results("pass", "pass")}
    text = compact_verdict(CLAIM, _results("pass"), since=before)
    assert "[removed] check-1" in text
    with pytest.raises(ValueError, match="no checks list"):
        compact_summary(CLAIM, _results("pass"), since={"verdict": "PASS"})


def test_cli_compact_pass_and_fail(tmp_path):
    (tmp_path / "a.txt").write_text("hi")
    claim = _claim(tmp_path, [
        {"type": "file", "path": "a.txt", "exists": True},
        {"type": "text", "path": "a.txt", "contains": "hi"}])
    ok = _run("check", claim, "--compact", "--no-history",
              cwd=tmp_path)
    assert ok.returncode == 0, ok.stdout + ok.stderr
    assert len(ok.stdout.strip().splitlines()) == 1
    assert ok.stdout.startswith("PASS 2/2 strength ")

    bad = _claim(tmp_path, [
        {"type": "file", "path": "a.txt", "exists": True},
        {"type": "file", "path": "missing.txt", "exists": True}])
    fail = _run("check", bad, "--compact", "--no-history",
                cwd=tmp_path)
    assert fail.returncode == 1
    assert fail.stdout.startswith("FAIL 1/2 strength ")
    assert "missing.txt" in fail.stdout


def test_cli_since_delta(tmp_path):
    (tmp_path / "a.txt").write_text("hi")
    claim = _claim(tmp_path, [
        {"type": "file", "path": "a.txt", "exists": True}])
    full = _run("check", claim, "--json", "--no-history",
                cwd=tmp_path)
    assert full.returncode == 0, full.stdout + full.stderr
    receipt = tmp_path / "receipt.json"
    receipt.write_text(full.stdout)
    delta = _run("check", claim, "--since", str(receipt),
                 "--no-history", cwd=tmp_path)
    assert delta.returncode == 0, delta.stdout + delta.stderr
    assert delta.stdout.startswith("PASS 1/1 strength ")
    assert "no check changes" in delta.stdout

    bad = _run("check", claim, "--since", str(tmp_path / "nope.json"),
               "--no-history", cwd=tmp_path)
    assert bad.returncode == 2


def test_cli_compact_conflicts(tmp_path):
    (tmp_path / "a.txt").write_text("hi")
    claim = _claim(tmp_path, [
        {"type": "file", "path": "a.txt", "exists": True}])
    for extra in (["--json"], ["--markdown"], ["--dry-run"]):
        proc = _run("check", claim, "--compact", *extra,
                    "--no-history", cwd=tmp_path)
        assert proc.returncode == 2, extra


def test_mcp_compact(tmp_path):
    from showproof.mcp import _call
    (tmp_path / "a.txt").write_text("hi")
    claim = _claim(tmp_path, [
        {"type": "file", "path": "a.txt", "exists": True},
        {"type": "file", "path": "missing.txt", "exists": True}])
    payload = _call("showproof_check",
                    {"claim_path": claim, "compact": True})
    assert payload["verdict"] == "FAIL"
    assert payload["passed"] == 1 and payload["total"] == 2
    assert len(payload["failed"]) == 1
    assert "checks" not in payload
    with pytest.raises(ValueError, match="compact must be a boolean"):
        _call("showproof_check",
              {"claim_path": claim, "compact": "yes"})
