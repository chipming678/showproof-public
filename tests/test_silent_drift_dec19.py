"""Silent claim-drift/freshness guard in `check` (drift.py).

No extra command/flag: a prior PASS receipt where one already
lives (.showproof/receipt.json, --receipt-out/--bundle target)
is compared against the current claim/evidence and drift is a
compact receipt warning. Warn-only: this run judges current
files, so honest edit->recheck still PASSes. Honest fixtures
(first run, unchanged/touched rerun, prior FAIL, another
claim's receipt) stay silent.
"""
import json
import os
import subprocess
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.drift import drift_warnings, snapshot_prior_receipts
from showproof.report import claim_hash, summarize

SRC = os.path.join(os.path.dirname(__file__), "..", "src")


def _run(*argv, cwd):
    env = dict(os.environ, PYTHONPATH=SRC)
    env.pop("SHOWPROOF_TOKEN_SAVER", None)
    return subprocess.run(
        [sys.executable, "-m", "showproof", *argv],
        capture_output=True, text=True, cwd=cwd, env=env,
        timeout=60)


def _claim(tmp_path, checks=None, **extra):
    path = tmp_path / "claim.json"
    path.write_text(json.dumps({
        "task": "drift demo",
        "checks": checks or [{"type": "file", "name": "a",
                               "path": "a.txt",
                               "contains": "hello"}],
        **extra}))
    return str(path)


def _seed_receipt(tmp_path, claim, mutate=None):
    """Real prior receipt at the saver-default location."""
    proc = _run("check", claim, "--json", "--no-history",
                cwd=tmp_path)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    receipt = json.loads(proc.stdout)
    if mutate:
        mutate(receipt)
    target = tmp_path / ".showproof" / "receipt.json"
    target.parent.mkdir(exist_ok=True)
    target.write_text(json.dumps(receipt))
    return receipt


def test_honest_first_and_unchanged_runs_stay_silent(tmp_path):
    (tmp_path / "a.txt").write_text("hello world\n")
    claim = _claim(tmp_path)
    first = _run("check", claim, "--compact", "--no-history",
                 cwd=tmp_path)
    assert first.returncode == 0
    assert "drift" not in first.stdout
    assert len(first.stdout.strip().splitlines()) == 1

    _seed_receipt(tmp_path, claim)
    # Bare touch: content identity wins over mtime, no warning.
    os.utime(tmp_path / "a.txt",
             (time.time() + 60, time.time() + 60))
    again = _run("check", claim, "--compact", "--no-history",
                 cwd=tmp_path)
    assert again.returncode == 0, again.stdout + again.stderr
    assert "drift" not in again.stdout
    assert len(again.stdout.strip().splitlines()) == 1


def test_evidence_changed_after_prior_pass_warns_not_fails(tmp_path):
    (tmp_path / "a.txt").write_text("hello world\n")
    claim = _claim(tmp_path)
    _seed_receipt(tmp_path, claim)
    (tmp_path / "a.txt").write_text("hello changed\n")

    compact = _run("check", claim, "--compact", "--no-history",
                   cwd=tmp_path)
    assert compact.returncode == 0, compact.stdout + compact.stderr
    assert compact.stdout.startswith("PASS ")
    assert "[warn] drift: evidence changed since prior PASS " \
        "receipt: a.txt" in compact.stdout

    full = _run("check", claim, "--json", "--no-history",
                cwd=tmp_path)
    assert full.returncode == 0
    warnings = json.loads(full.stdout)["warnings"]
    assert len(warnings) == 1 and "a.txt" in warnings[0]

    terminal = _run("check", claim, "--no-history", cwd=tmp_path)
    assert "[warn] drift:" in terminal.stdout
    markdown = _run("check", claim, "--markdown", "--no-history",
                    cwd=tmp_path)
    assert "**Warning:** drift:" in markdown.stdout


def test_claim_edited_same_task_warns_with_check_counts(tmp_path):
    (tmp_path / "a.txt").write_text("hello world\n")
    (tmp_path / "b.txt").write_text("hello b\n")
    claim = _claim(tmp_path)
    _seed_receipt(tmp_path, claim)
    _claim(tmp_path, checks=[
        {"type": "file", "name": "a", "path": "a.txt",
         "contains": "hello"},
        {"type": "file", "name": "b", "path": "b.txt",
         "contains": "hello"}])
    proc = _run("check", claim, "--compact", "--no-history",
                cwd=tmp_path)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "claim changed since prior PASS receipt " \
        "(checks 1->2)" in proc.stdout


def test_other_claim_and_prior_fail_receipts_stay_silent(tmp_path):
    (tmp_path / "a.txt").write_text("hello world\n")
    claim = _claim(tmp_path)
    # Another claim's PASS receipt sharing the directory.
    _seed_receipt(tmp_path, claim, mutate=lambda r: (
        r.update(task="someone else", claim_hash="0" * 64)))
    (tmp_path / "a.txt").write_text("hello changed\n")
    proc = _run("check", claim, "--compact", "--no-history",
                cwd=tmp_path)
    assert proc.returncode == 0
    assert "drift" not in proc.stdout
    # Prior FAIL proved nothing; fixing after it is honest.
    _seed_receipt(tmp_path, claim,
                  mutate=lambda r: r.update(verdict="FAIL"))
    (tmp_path / "a.txt").write_text("hello again\n")
    proc = _run("check", claim, "--compact", "--no-history",
                cwd=tmp_path)
    assert proc.returncode == 0
    assert "drift" not in proc.stdout


def test_stale_and_future_prior_receipts_warn(tmp_path):
    (tmp_path / "a.txt").write_text("hello world\n")
    claim = _claim(tmp_path, max_age_seconds=3600)
    _seed_receipt(tmp_path, claim, mutate=lambda r: r.update(
        checked_at="2020-01-01T00:00:00Z"))
    proc = _run("check", claim, "--compact", "--no-history",
                cwd=tmp_path)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "prior PASS receipt is stale" in proc.stdout
    assert "max_age_seconds 3600" in proc.stdout

    future = time.strftime("%Y-%m-%dT%H:%M:%SZ",
                           time.gmtime(time.time() + 86400))
    _seed_receipt(tmp_path, claim,
                  mutate=lambda r: r.update(checked_at=future))
    proc = _run("check", claim, "--compact", "--no-history",
                cwd=tmp_path)
    assert proc.returncode == 0
    assert "future-dated" in proc.stdout


def test_unreadable_explicit_receipt_warns_default_silent(tmp_path):
    (tmp_path / "a.txt").write_text("hello world\n")
    claim = _claim(tmp_path)
    target = tmp_path / "receipt.json"
    target.write_text("{not json")
    proc = _run("check", claim, "--compact", "--no-history",
                "--receipt-out", str(target), cwd=tmp_path)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "prior receipt" in proc.stdout
    assert "unreadable" in proc.stdout
    # The new receipt replaced it and carries the warning.
    assert json.loads(target.read_text())["warnings"]

    default = tmp_path / ".showproof" / "receipt.json"
    default.parent.mkdir(exist_ok=True)
    default.write_text("{not json")
    proc = _run("check", claim, "--compact", "--no-history",
                cwd=tmp_path)
    assert proc.returncode == 0
    assert "drift" not in proc.stdout


def test_token_saver_receipt_drift_warns_once_then_fresh(tmp_path):
    (tmp_path / "a.txt").write_text("hello world\n")
    claim = _claim(tmp_path)
    first = _run("check", claim, "--token-saver", "--no-history",
                 cwd=tmp_path)
    assert first.returncode == 0, first.stdout + first.stderr
    assert "drift" not in first.stdout
    (tmp_path / "a.txt").write_text("hello changed\n")
    second = _run("check", claim, "--token-saver", "--no-history",
                  cwd=tmp_path)
    assert second.returncode == 0
    assert "[warn] drift: evidence changed" in second.stdout
    # Saver overwrote the receipt: the next run is fresh/silent.
    third = _run("check", claim, "--token-saver", "--no-history",
                 cwd=tmp_path)
    assert third.returncode == 0
    assert "drift" not in third.stdout


def test_unit_mtime_only_and_modified_at_drift(tmp_path):
    evidence = tmp_path / "a.txt"
    evidence.write_text("hello\n")
    claim = {"task": "t", "checks": [
        {"type": "file", "name": "a", "path": "a.txt"}]}
    results = [{"type": "file", "name": "a", "status": "pass",
                "detail": "ok",
                "evidence": {"path": "a.txt"}}]
    prior = {"task": "t", "verdict": "PASS", "total": 1,
             "claim_hash": claim_hash(claim),
             "checked_at": "2020-01-01T00:00:00Z",
             "checks": [{"type": "file", "name": "a",
                         "status": "pass",
                         "evidence": {"path": "a.txt"}}]}
    snap = [{"path": "receipt.json", "explicit": False,
             "receipt": prior, "error": None}]
    warnings = drift_warnings(snap, claim, results,
                              claim_dir=str(tmp_path))
    assert len(warnings) == 1
    assert "evidence changed" in warnings[0]
    # No declared max_age: age alone never warns.
    prior["checks"][0]["evidence"] = {"path": "other.txt"}
    results[0]["evidence"] = {"path": "other.txt"}
    assert drift_warnings(snap, claim, results,
                          claim_dir=str(tmp_path)) == []
    # Recorded modified_at movement is drift without a hash pair.
    prior["checks"][0]["evidence"]["modified_at"] = \
        "2020-01-01T00:00:00Z"
    results[0]["evidence"]["modified_at"] = "2020-01-02T00:00:00Z"
    assert len(drift_warnings(snap, claim, results,
                              claim_dir=str(tmp_path))) == 1


def test_snapshot_dedupes_and_warnings_never_change_hash():
    claim = {"task": "t", "checks": []}
    claim["_drift_warnings"] = ["drift: x"] * 20 + [123, ""]
    summary = summarize(claim, [])
    assert summary["warnings"] == ["drift: x"] * 8
    assert summary["claim_hash"] == claim_hash(
        {"task": "t", "checks": []})
    assert snapshot_prior_receipts(
        [("/nonexistent/receipt.json", False),
         ("/nonexistent/receipt.json", True)]) == []
