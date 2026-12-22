"""History/compare/badge adversarial round 7 (loop204).

Defects proven before fixing -- metadata stripping evaded both
regression gates, which only fired on a *known* new strength:

- compare: old receipt gate-failed at min 90 / strength 50, new
  receipt with proof_strength AND strength_gate deleted, checks
  passing, same claim hash -> strength_gate_lowered False,
  inconsistent False, --fail-on-regression exit 0. Same for a
  plain 90 -> (strength deleted) drop. And a new receipt keeping
  only its gate (score 50, proof_strength deleted) diffed as
  "strength unknown" against an old 90, gate green.
- history/trend: the same stripping on the latest entry evaded
  `log --fail-on-regression` identically, gate-only strength
  included.
- compare: a new receipt stamped in the future gated green
  (badge/trend already refuse future stamps), and a missing/
  unparseable checked_at on either side gated green -- stripping
  one stamp evaded the swapped-arguments refusal, the only order
  evidence a receipt pair carries.

Fixes: effective strength = recorded score else the gate's score
(delta/drop/lowering judged on it in compare and trend);
strength_missing (old recorded, new records none) refuses the
gate as untrustworthy (exit 2, MCP ok=false); compare also
refuses future-stamped and stamp-less pairs. Plain compare/trend
stay reports (exit 0) and name the problem in text and JSON.

Pinned sound: watch --min-strength history records carry the
gate and a later ungated weak PASS reads as gate-lowered;
concurrent appends keep one valid chain; a torn line stays
broken after the next append (appending never heals); replaying
a sealed line breaks verification; HMAC wrong/absent key breaks;
badge refuses gate-contradicting PASS and future stamps and
redacts secret labels; bundle-dir vs receipt-file compare agree;
claim files are refused as receipts; receipt_version variants
are inconsistent; removed/added/error checks diff honestly;
secrets/home paths stay out of log/trend/compare/badge output;
oversize/corrupt/duplicate-key receipts error without echoing
content. Anchors exact: demo 98, junk 100, filled templates
91/100/95/91/80/87, raw templates cap 49.
"""
import glob
import json
import os
import re
import sys
import threading
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import pytest

from showproof.badge import render_badge
from showproof.chain import verify_history_file
from showproof.claim import load_claim
from showproof.cli import main as cli_main
from showproof.compare import (CompareError, compare_gate,
                               compare_receipts, format_compare,
                               load_receipt)
from showproof.history import (analyze_trend, append_history,
                               format_log, format_trend,
                               read_history)
from showproof.mcp import _call as mcp_call
from showproof.strength import proof_strength
from showproof.templates import TEMPLATE_NAMES, get_template

ROOT = os.path.join(os.path.dirname(__file__), "..")
SECRET = "sk-" + "live-abcdef1234567890"


def _receipt(**kw):
    receipt = {"task": "t", "verdict": "PASS", "passed": 1,
               "total": 1, "checked_at": "2026-01-01T00:00:00Z",
               "claim_hash": "a" * 64, "receipt_version": 1,
               "proof_strength": {"score": 90},
               "checks": [{"type": "file", "name": "out",
                           "status": "pass"}]}
    receipt.update(kw)
    return receipt


def _entry(**kw):
    entry = {"checked_at": "2026-01-01T00:00:00Z", "task": "t",
             "claim": "claim.json", "claim_hash": "a" * 64,
             "verdict": "PASS", "passed": 1, "total": 1,
             "score_percent": 100, "proof_strength": 90,
             "source": "check",
             "checks": [{"type": "file", "name": "out",
                         "status": "pass"}]}
    entry.update(kw)
    return entry


def _write(tmp_path, name, obj):
    path = tmp_path / name
    path.write_text(json.dumps(obj))
    return str(path)


@pytest.fixture(autouse=True)
def _no_chain_key(monkeypatch):
    monkeypatch.delenv("SHOWPROOF_CHAIN_KEY", raising=False)
    monkeypatch.delenv("SHOWPROOF_NO_HISTORY", raising=False)


# ------------------------------------------------- strength stripping

def test_compare_stripped_strength_and_gate_refused():
    old = _receipt(verdict="FAIL", proof_strength={"score": 50},
                   strength_gate={"min_strength": 90, "score": 50,
                                  "passed": False})
    new = _receipt(checked_at="2026-01-02T00:00:00Z")
    del new["proof_strength"]
    report = compare_receipts(old, new)
    assert report["strength_missing"] is True
    assert compare_gate(report)[0] == 2
    assert "records none" in format_compare(report)


def test_compare_stripped_strength_drop_refused():
    new = _receipt(checked_at="2026-01-02T00:00:00Z")
    del new["proof_strength"]
    report = compare_receipts(_receipt(), new)  # old strength 90
    assert report["strength_missing"] is True
    assert compare_gate(report)[0] == 2


def test_compare_gate_only_strength_counts_for_drop():
    new = _receipt(checked_at="2026-01-02T00:00:00Z",
                   strength_gate={"min_strength": 40, "score": 50,
                                  "passed": True})
    del new["proof_strength"]
    report = compare_receipts(_receipt(), new)
    assert report["strength_delta"] == -40
    assert report["strength_dropped"] is True
    assert report["strength_missing"] is False
    assert compare_gate(report)[0] == 1
    assert "90 -> 50" in format_compare(report)


def test_compare_both_strengthless_legacy_pair_still_gates():
    old = _receipt()
    new = _receipt(checked_at="2026-01-02T00:00:00Z")
    del old["proof_strength"], new["proof_strength"]
    report = compare_receipts(old, new)
    assert report["strength_missing"] is False
    assert compare_gate(report) == (0, None)


def test_trend_stripped_strength_flagged_and_log_gate_refuses(
        tmp_path, capsys):
    prev = _entry(verdict="FAIL", proof_strength=50,
                  strength_gate={"min_strength": 90, "score": 50,
                                 "passed": False})
    latest = _entry(checked_at="2026-01-02T00:00:00Z")
    del latest["proof_strength"]
    report = analyze_trend([prev, latest])
    assert report["strength_missing"] is True
    assert "records none" in format_trend(report)
    hist = tmp_path / "hist.jsonl"
    hist.write_text(json.dumps(prev) + "\n"
                    + json.dumps(latest) + "\n")
    rc = cli_main(["log", "--fail-on-regression",
                   "--history-file", str(hist)])
    assert rc == 2
    assert "records" in capsys.readouterr().err


def test_trend_gate_only_strength_counts_for_drop(tmp_path):
    latest = _entry(checked_at="2026-01-02T00:00:00Z",
                    strength_gate={"min_strength": 40, "score": 50,
                                   "passed": True})
    del latest["proof_strength"]
    report = analyze_trend([_entry(), latest])  # prev strength 90
    assert report["strength_delta"] == -40
    assert report["strength_dropped"] is True
    assert "90 -> 50" in format_trend(report)
    hist = tmp_path / "hist.jsonl"
    hist.write_text(json.dumps(_entry()) + "\n"
                    + json.dumps(latest) + "\n")
    assert cli_main(["log", "--fail-on-regression",
                     "--history-file", str(hist)]) == 1


# ------------------------------------------------------- watch records

def test_watch_gate_record_then_ungated_pass_is_lowered(
        tmp_path, monkeypatch, capsys):
    import showproof.watch as watch_mod
    (tmp_path / "out.txt").write_text("# real content\nvalue = 1\n")
    claim = {"task": "made the file",
             "checks": [{"type": "file", "path": "out.txt"}]}
    claim_path = tmp_path / "claim.json"
    claim_path.write_text(json.dumps(claim))
    assert proof_strength(claim)["score"] < 75

    def fake_watch(path, interval=None, run_once=None, emit=None):
        claim_dict, results, _p, render, *_ = run_once(path)
        emit(render, claim_dict, results)
        raise KeyboardInterrupt

    monkeypatch.setattr(watch_mod, "watch", fake_watch)
    monkeypatch.chdir(tmp_path)
    hist = str(tmp_path / "hist.jsonl")
    rc = cli_main(["watch", str(claim_path), "--interval", "0.2",
                   "--history-file", hist, "--min-strength", "75"])
    assert rc == 0
    capsys.readouterr()
    (watch_entry,) = read_history(path=hist)
    assert watch_entry["source"] == "watch"
    assert watch_entry["verdict"] == "FAIL"
    assert watch_entry["strength_gate"]["passed"] is False
    # A later ungated check of the same weak claim must not read
    # as progress: the bar was removed below the old one.
    assert cli_main(["check", str(claim_path),
                     "--history-file", hist]) == 0
    capsys.readouterr()
    report = analyze_trend(read_history(path=hist))
    assert report["strength_gate_lowered"] is True
    assert cli_main(["log", "--fail-on-regression",
                     "--history-file", hist]) == 1


# ------------------------------------------------------------ stamps

def test_compare_future_new_receipt_refused():
    future = (datetime.now(timezone.utc)
              + timedelta(days=10)).strftime("%Y-%m-%dT%H:%M:%SZ")
    report = compare_receipts(
        _receipt(), _receipt(checked_at=future))
    assert report["new_in_future"] is True
    assert compare_gate(report)[0] == 2
    assert "future" in format_compare(report)


@pytest.mark.parametrize("side", ["old", "new"])
@pytest.mark.parametrize("stamp", [None, "", "not-a-date",
                                   "2026-13-99T99:99:99Z", 12345])
def test_compare_missing_or_bad_stamp_refused(side, stamp):
    old, new = _receipt(), _receipt(
        checked_at="2026-01-02T00:00:00Z")
    (old if side == "old" else new)["checked_at"] = stamp
    if stamp is None:
        del (old if side == "old" else new)["checked_at"]
    report = compare_receipts(old, new)
    assert report["timestamps_missing"] is True
    assert compare_gate(report)[0] == 2


def test_compare_swapped_still_refused_and_equal_stamps_ok():
    old = _receipt(checked_at="2026-01-02T00:00:00Z")
    new = _receipt()
    assert compare_gate(compare_receipts(old, new))[0] == 2
    same = compare_receipts(_receipt(), _receipt())
    assert compare_gate(same) == (0, None)


# --------------------------------------------------------- MCP parity

def test_mcp_compare_parity_on_stripped_and_future(tmp_path):
    old = _receipt(verdict="FAIL", proof_strength={"score": 50},
                   strength_gate={"min_strength": 90, "score": 50,
                                  "passed": False})
    new = _receipt(checked_at="2026-01-02T00:00:00Z")
    del new["proof_strength"]
    payload = mcp_call("showproof_compare", {
        "old_path": _write(tmp_path, "old.json", old),
        "new_path": _write(tmp_path, "new.json", new),
        "fail_on_regression": True})
    assert payload["ok"] is False
    assert payload["gate"]["exit_code"] == 2
    assert payload["strength_missing"] is True
    # CLI agrees on the same pair.
    assert cli_main(["compare", str(tmp_path / "old.json"),
                     str(tmp_path / "new.json"),
                     "--fail-on-regression"]) == 2


# ------------------------------------------- chain / append integrity

def test_concurrent_appends_keep_one_valid_chain(tmp_path):
    hist = str(tmp_path / "hist.jsonl")
    threads = [threading.Thread(
        target=append_history,
        args=(_entry(task=f"t{i}"),), kwargs={"path": hist})
        for i in range(16)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len(read_history(path=hist)) == 16
    assert verify_history_file(hist)["status"] == "valid"


def test_torn_line_stays_broken_after_append(tmp_path):
    hist = tmp_path / "hist.jsonl"
    append_history(_entry(), path=str(hist))
    with open(hist, "ab") as fh:
        fh.write(b'{"verdict":"PASS","che')  # torn, no newline
    append_history(_entry(checked_at="2026-01-02T00:00:00Z"),
                   path=str(hist))
    assert len(read_history(path=str(hist))) == 2
    report = verify_history_file(str(hist))
    assert report["status"] == "broken"
    assert report["corrupt_lines"] == [2]


def test_replayed_sealed_line_and_hmac_key_mismatch(tmp_path,
                                                      monkeypatch):
    hist = tmp_path / "hist.jsonl"
    monkeypatch.setenv("SHOWPROOF_CHAIN_KEY", "chain-key-123456")
    append_history(_entry(), path=str(hist))
    append_history(_entry(checked_at="2026-01-02T00:00:00Z"),
                   path=str(hist))
    assert verify_history_file(
        str(hist), key="chain-key-123456")["status"] == "valid"
    assert verify_history_file(
        str(hist), key="wrong-key-123456")["status"] == "broken"
    assert verify_history_file(str(hist))["status"] == "broken"
    lines = hist.read_bytes().splitlines()
    with open(hist, "ab") as fh:
        fh.write(lines[0] + b"\n")  # replay the first PASS
    assert verify_history_file(
        str(hist), key="chain-key-123456")["status"] == "broken"


def test_duplicate_and_reordered_records_flagged():
    fail = _entry(checked_at="2026-01-02T00:00:00Z",
                  verdict="FAIL", passed=0, score_percent=0,
                  checks=[{"type": "file", "name": "out",
                           "status": "fail"}])
    report = analyze_trend([fail, _entry()])  # earlier PASS last
    assert report["timestamps_out_of_order"] is True
    assert "backwards" in format_trend(report)


# ------------------------------------------------- compare input shapes

def test_bundle_dir_and_receipt_file_agree(tmp_path):
    bundle = tmp_path / "bundle"
    bundle.mkdir()
    (bundle / "receipt.json").write_text(json.dumps(_receipt()))
    plain = _write(tmp_path, "receipt.json", _receipt(
        checked_at="2026-01-02T00:00:00Z"))
    via_bundle = compare_receipts(load_receipt(str(bundle)),
                                  load_receipt(plain))
    via_file = compare_receipts(
        load_receipt(str(bundle / "receipt.json")),
        load_receipt(plain))
    for key in ("verdict_changed", "regressed", "weakened",
                "strength_delta", "inconsistent"):
        assert via_bundle[key] == via_file[key]
    assert compare_gate(via_bundle) == (0, None)


def test_claim_file_refused_as_receipt(tmp_path):
    claim = {"task": "t", "checks": [
        {"type": "file", "name": "out", "path": "out.txt"}]}
    with pytest.raises(CompareError, match="claim"):
        load_receipt(_write(tmp_path, "claim.json", claim))


@pytest.mark.parametrize("version", [0, 2, "1", 1.0, True, None])
def test_receipt_version_variants_inconsistent(version):
    new = _receipt(checked_at="2026-01-02T00:00:00Z",
                   receipt_version=version)
    report = compare_receipts(_receipt(), new)
    assert report["inconsistent"] is True
    assert compare_gate(report)[0] == 2


def test_removed_added_error_checks_diff_honestly():
    old = _receipt(passed=2, total=2, checks=[
        {"type": "file", "name": "a", "status": "pass"},
        {"type": "file", "name": "b", "status": "pass"}])
    new = _receipt(checked_at="2026-01-02T00:00:00Z",
                   verdict="FAIL", passed=1, total=2, checks=[
                       {"type": "file", "name": "a",
                        "status": "pass"},
                       {"type": "file", "name": "c",
                        "status": "error"}])
    report = compare_receipts(old, new)
    assert [c["name"] for c in report["removed_checks"]] == ["b"]
    assert [(c["name"], c["status"])
            for c in report["added_checks"]] == [("c", "error")]
    assert report["weakened"] is True
    assert compare_gate(report)[0] == 1


def test_corrupt_and_oversize_receipts_error_without_echo(tmp_path):
    dup = tmp_path / "dup.json"
    dup.write_text('{"verdict":"FAIL","verdict":"PASS",'
                   f'"task":"{SECRET}"}}')
    with pytest.raises(CompareError) as excinfo:
        load_receipt(str(dup))
    assert SECRET not in str(excinfo.value)
    big = tmp_path / "big.json"
    big.write_bytes(b'{"task":"' + b"x" * (17 * 1024 * 1024)
                    + b'"}')
    with pytest.raises(CompareError, match="too large"):
        load_receipt(str(big))
    fifo = tmp_path / "fifo.json"
    os.mkfifo(fifo)
    with pytest.raises(CompareError):
        load_receipt(str(fifo))


# ------------------------------------------------------------ badge

def test_badge_refuses_forged_and_stale_forms(monkeypatch):
    monkeypatch.setenv("MY_API_KEY", SECRET)
    with pytest.raises(ValueError, match="strength gate"):
        render_badge("PASS", 1, 1, strength_gate={
            "min_strength": 90, "score": 50, "passed": False})
    future = (datetime.now(timezone.utc)
              + timedelta(days=10)).strftime("%Y-%m-%dT%H:%M:%SZ")
    with pytest.raises(ValueError, match="future"):
        render_badge("PASS", 1, 1, checked_at=future)
    svg = render_badge("FAIL", 1, 1, strength_gate={
        "min_strength": 90, "score": 50, "passed": False},
        label=SECRET)
    assert SECRET not in svg
    assert "strength gate FAILED" in svg


# ---------------------------------------------------------- redaction

def test_secret_and_home_path_out_of_every_output(monkeypatch):
    monkeypatch.setenv("MY_API_KEY", SECRET)
    old = _receipt(task=f"deploy {SECRET}", checked_at=SECRET,
                   claim_hash=SECRET, checks=[
                       {"type": "file",
                        "name": f"/home/someone/{SECRET}",
                        "status": "pass"}])
    new = _receipt(task=f"deploy {SECRET}",
                   checked_at="2026-01-02T00:00:00Z",
                   claim_hash=SECRET, verdict="FAIL", passed=0,
                   checks=[{"type": "file", "name": "other",
                            "status": "fail"}])
    report = compare_receipts(
        old, new, old_source=f"/home/someone/{SECRET}/old.json",
        new_source="/home/someone/new.json")
    blob = json.dumps(report) + format_compare(report)
    assert SECRET not in blob and "/home/someone" not in blob

    entry = _entry(task=f"t {SECRET}", checked_at=SECRET,
                   claim=f"/home/someone/{SECRET}/claim.json",
                   claim_hash=SECRET, checks=[
                       {"type": "file", "name": SECRET,
                        "status": "pass"}])
    latest = _entry(task=f"t {SECRET}",
                    checked_at="2026-01-02T00:00:00Z",
                    claim=entry["claim"], claim_hash=SECRET,
                    verdict="FAIL", passed=0, score_percent=0,
                    checks=[{"type": "file", "name": "x",
                             "status": "fail"}])
    trend = analyze_trend([entry, latest])
    blob = (json.dumps(trend) + format_trend(trend)
            + format_log([entry]))
    assert SECRET not in blob and "/home/someone" not in blob


# ------------------------------------------------------------ anchors

def test_honest_anchors_exact():
    demo = proof_strength(load_claim(os.path.join(
        ROOT, "examples", "demo", "real.claim.json")))
    assert demo["score"] == 98, demo
    # examples/junks is a local-only fixture (git-ignored, absent
    # from the public export): pin its score where it exists,
    # never fail a clean checkout for lacking it.
    junk_path = os.path.join(
        ROOT, "examples", "junks", "junk-01-bouncing-ball",
        "claim.json")
    if os.path.exists(junk_path):
        junk = proof_strength(load_claim(junk_path))
        assert junk["score"] == 100, junk
    exact = {"code": 91, "video": 100, "web": 98, "api": 91,
             "document": 80, "data": 87}
    for name in TEMPLATE_NAMES:
        raw = proof_strength(get_template(name))
        assert raw["score"] == 49, (name, raw)
        blob = re.sub(r"REPLACE_ME[A-Z_]*",
                      "a realistic filled value here",
                      json.dumps(get_template(name)))
        filled = proof_strength(json.loads(blob))
        assert filled["score"] == exact[name], (name, filled)
    assert glob.glob(os.path.join(ROOT, "examples",
                                  "demo", "*.claim.json"))
