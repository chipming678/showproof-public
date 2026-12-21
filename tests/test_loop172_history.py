"""Loop172 history/badge/chain round 6.

Proven defects fixed:
- A --min-strength gate-failed history entry (verdict FAIL, every
  check pass) derived PASS in log/trend and was flagged
  inconsistent, so plain log showed green and the regression gate
  exited 2 (untrustworthy) instead of 1 (latest FAIL).
- `badge` had no --min-strength at all: the README-facing badge
  rendered green for proof `check --min-strength` FAILs, and
  render_badge refused the honest FAIL n/n shape.
- `compare` ignored history chain fields: a forged sealed entry
  (invented prev/entry hashes) diffed and gated as a clean PASS.
- Lowering/removing the strength bar between runs to get green
  was invisible to trend/compare gates.

Sound behaviour pinned: chain detects edit/delete/reorder,
tail truncation only via head-hash change, concurrent appends
keep one chain, read-only history warns without failing,
badge label markup is escaped, chain key never lands in history.
"""
import json
import threading

import pytest

from showproof.badge import render_badge
from showproof.chain import seal_entry, verify_history_file
from showproof.cli import main
from showproof.compare import compare_gate, compare_receipts, format_compare
from showproof.history import (analyze_trend, append_history,
                               format_log, format_trend, make_entry,
                               read_history, _inconsistent)

CLAIM = {"task": "t", "checks": [{"type": "file", "path": "x"}]}
PASS = [{"type": "file", "name": "x", "status": "pass"}]


def gate_entry(min_strength=50):
    return make_entry(CLAIM, PASS, "claim.json",
                      min_strength=min_strength)


def receipt(**over):
    base = {"task": "t", "verdict": "PASS", "passed": 1, "total": 1,
            "claim_hash": "a" * 64,
            "checked_at": "2026-01-01T00:00:00Z",
            "proof_strength": {"score": 50},
            "checks": [{"type": "x", "name": "n", "status": "pass"}]}
    base.update(over)
    return base


# ------------------------------------------------ gate-fail history

def test_gate_failed_entry_logs_fail_not_pass():
    entry = gate_entry()
    assert entry["verdict"] == "FAIL"
    assert entry["strength_gate"]["passed"] is False
    line = format_log([entry])
    assert " FAIL " in line and "PASS" not in line
    assert "strength gate FAILED" in line
    assert _inconsistent(entry) is False


def test_gate_failed_entry_trend_fail_and_consistent():
    report = analyze_trend([gate_entry(), gate_entry()])
    assert report["verdicts"] == ["FAIL", "FAIL"]
    assert report["latest"]["verdict"] == "FAIL"
    assert report["latest"]["strength_gate"]["passed"] is False
    assert report["inconsistent"] is False
    assert "strength gate" in format_trend(report)


def test_pass_verdict_over_failed_gate_is_inconsistent():
    entry = gate_entry()
    entry["verdict"] = "PASS"  # hand-edited green
    assert _inconsistent(entry) is True
    assert " FAIL " in format_log([entry])


@pytest.mark.parametrize("gate", [
    "nope",
    {"min_strength": 100, "score": 9, "passed": True},
    {"min_strength": 101, "score": 9, "passed": False},
    {"min_strength": 100, "score": 99, "passed": False},  # != strength
    {"min_strength": True, "score": 9, "passed": False},
])
def test_malformed_gate_is_inconsistent(gate):
    entry = gate_entry()
    entry["strength_gate"] = gate
    assert _inconsistent(entry) is True


def test_gate_lowered_to_get_green_is_flagged():
    before = gate_entry(100)                 # FAIL, strength 9
    after = make_entry(CLAIM, PASS, "claim.json")  # ungated PASS
    report = analyze_trend([before, after])
    assert report["latest"]["verdict"] == "PASS"
    assert report["strength_gate_lowered"] is True
    assert "lowered or removed" in format_trend(report)


def test_gate_lowered_but_still_clears_old_bar_is_fine():
    before = make_entry(CLAIM, PASS, "claim.json", min_strength=5)
    after = make_entry(CLAIM, PASS, "claim.json")
    report = analyze_trend([before, after])
    assert report["strength_gate_lowered"] is False


def test_cli_log_gate_failed_latest_exits_1_not_2(tmp_path, monkeypatch,
                                                  capsys):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "x").write_text("hi")
    (tmp_path / "claim.json").write_text(json.dumps(CLAIM))
    for _ in range(2):
        assert main(["check", "claim.json",
                     "--min-strength", "100"]) == 1
    capsys.readouterr()
    assert main(["log", "--fail-on-regression"]) == 1
    assert main(["log"]) == 0
    out = capsys.readouterr().out
    assert "FAIL" in out and "strength gate FAILED" in out


# ------------------------------------------------------------- badge

def test_render_badge_gate_failed_is_red_fail_full_counts():
    svg = render_badge("FAIL", 1, 1, strength_gate={
        "min_strength": 100, "score": 9, "passed": False})
    assert "FAIL 1/1" in svg
    assert "strength gate FAILED (9 vs min 100)" in svg
    assert "#1a7f37" not in svg  # not the PASS green


def test_render_badge_pass_over_failed_gate_refused():
    with pytest.raises(ValueError):
        render_badge("PASS", 1, 1, strength_gate={
            "min_strength": 100, "score": 9, "passed": False})
    with pytest.raises(ValueError):  # malformed gate
        render_badge("FAIL", 1, 1, strength_gate={
            "min_strength": 100, "score": 9, "passed": True})
    with pytest.raises(ValueError):  # FAIL n/n without a gate
        render_badge("FAIL", 1, 1)


def test_cli_badge_min_strength_gate_fails(tmp_path, monkeypatch,
                                           capsys):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "x").write_text("hi")
    (tmp_path / "claim.json").write_text(json.dumps(CLAIM))
    code = main(["badge", "claim.json", "-o", "badge.svg",
                 "--min-strength", "100"])
    assert code == 1
    svg = (tmp_path / "badge.svg").read_text()
    assert "FAIL 1/1" in svg and "strength gate FAILED" in svg
    out = capsys.readouterr().out
    assert "Badge: FAIL" in out and "strength gate FAILED" in out
    entries = read_history()
    assert entries[-1]["source"] == "badge"
    assert entries[-1]["verdict"] == "FAIL"
    assert entries[-1]["strength_gate"]["passed"] is False
    # --exit-zero still writes the red badge, exits 0.
    assert main(["badge", "claim.json", "-o", "badge.svg",
                 "--min-strength", "100", "--exit-zero"]) == 0
    assert "FAIL 1/1" in (tmp_path / "badge.svg").read_text()
    # A bar the claim clears stays green.
    assert main(["badge", "claim.json", "-o", "badge.svg",
                 "--min-strength", "5"]) == 0
    assert "PASS 1/1" in (tmp_path / "badge.svg").read_text()


def test_badge_label_markup_escaped():
    svg = render_badge("PASS", 1, 1,
                       label='"><script>alert(1)</script>')
    assert "<script>" not in svg
    assert "&lt;script&gt;" in svg


# ------------------------------------------- compare chain interplay

def test_compare_forged_chain_fields_are_inconsistent():
    forged = receipt(prev_hash="0" * 64, entry_hash="f" * 64,
                     chain_v=1)
    report = compare_receipts(receipt(), forged)
    assert report["new"]["chain"] == "broken"
    assert report["inconsistent"] is True
    assert compare_gate(report)[0] == 2
    assert "chain fields that do not verify" in format_compare(report)


def test_compare_genuinely_sealed_entry_verifies():
    sealed = seal_entry(receipt())
    report = compare_receipts(receipt(), sealed)
    assert report["new"]["chain"] == "valid"
    assert report["inconsistent"] is False
    assert compare_gate(report)[0] == 0
    sealed["verdict"] = "FAIL"  # edited after sealing
    report = compare_receipts(receipt(), sealed)
    assert report["new"]["chain"] == "broken"
    assert compare_gate(report)[0] == 2


def test_compare_signed_entry_needs_key(monkeypatch):
    sealed = seal_entry(receipt(), key="s3cret-key-value")
    monkeypatch.delenv("SHOWPROOF_CHAIN_KEY", raising=False)
    report = compare_receipts(receipt(), sealed)
    assert report["new"]["chain"] == "broken"
    monkeypatch.setenv("SHOWPROOF_CHAIN_KEY", "wrong-key-value")
    assert compare_receipts(receipt(), sealed)["new"]["chain"] \
        == "broken"
    monkeypatch.setenv("SHOWPROOF_CHAIN_KEY", "s3cret-key-value")
    assert compare_receipts(receipt(), sealed)["new"]["chain"] \
        == "valid"
    # Unsigned sealed entry with a key set is a downgrade.
    unsigned = seal_entry(receipt())
    assert compare_receipts(receipt(), unsigned)["new"]["chain"] \
        == "broken"
    # A plain receipt (no chain fields) is unaffected by the key.
    report = compare_receipts(receipt(), receipt())
    assert "chain" not in report["new"]
    assert compare_gate(report)[0] == 0


def test_compare_gate_lowered_flagged_and_gated():
    old = receipt(verdict="FAIL", strength_gate={
        "min_strength": 100, "score": 50, "passed": False})
    report = compare_receipts(old, receipt())
    assert report["strength_gate_lowered"] is True
    assert compare_gate(report)[0] == 1
    assert "lowered or removed" in format_compare(report)


# ------------------------------------------------------- sound pins

def _history_file(tmp_path, n=3):
    path = str(tmp_path / "history.jsonl")
    for i in range(n):
        append_history({"task": f"t{i}", "verdict": "FAIL",
                        "passed": 0, "total": 1,
                        "checks": [{"type": "x", "name": "n",
                                    "status": "fail"}]},
                       path=path)
    return path


def test_chain_detects_edit_delete_reorder(tmp_path):
    path = _history_file(tmp_path)
    lines = open(path).read().splitlines()
    assert verify_history_file(path)["ok"] is True
    head = verify_history_file(path)["head_hash"]

    edited = [lines[0].replace('"FAIL"', '"PASS"')] + lines[1:]
    open(path, "w").write("\n".join(edited) + "\n")
    assert verify_history_file(path)["ok"] is False

    open(path, "w").write("\n".join([lines[0], lines[2]]) + "\n")
    assert verify_history_file(path)["ok"] is False  # deleted middle

    open(path, "w").write(
        "\n".join([lines[1], lines[0], lines[2]]) + "\n")
    assert verify_history_file(path)["ok"] is False  # reordered

    # Tail truncation: shorter chain verifies, head hash changes --
    # the documented anchor comparison is what catches it.
    open(path, "w").write("\n".join(lines[:2]) + "\n")
    report = verify_history_file(path)
    assert report["ok"] is True and report["head_hash"] != head


def test_concurrent_appends_keep_one_chain(tmp_path):
    path = str(tmp_path / "history.jsonl")
    threads = [threading.Thread(
        target=append_history,
        args=({"task": f"t{i}", "verdict": "PASS", "passed": 1,
               "total": 1,
               "checks": [{"type": "x", "name": "n",
                           "status": "pass"}]},),
        kwargs={"path": path}) for i in range(16)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(read_history(path=path)) == 16
    assert verify_history_file(path)["ok"] is True


def test_unwritable_history_warns_returns_none(tmp_path, capsys):
    # Parent is a regular file: makedirs fails even for root, the
    # same warn-and-continue path a read-only/full disk takes --
    # bookkeeping must not turn the verdict into an error.
    blocker = tmp_path / "blocker"
    blocker.write_text("x")
    result = append_history({"task": "t", "verdict": "PASS"},
                            path=str(blocker / "history.jsonl"))
    assert result is None
    assert "warning: could not write history" in capsys.readouterr().err


def test_chain_key_never_written_to_history(tmp_path, monkeypatch):
    key = "super-secret-chain-key-123"
    monkeypatch.setenv("SHOWPROOF_CHAIN_KEY", key)
    path = str(tmp_path / "history.jsonl")
    append_history({"task": f"leaked {key}", "verdict": "PASS",
                    "passed": 1, "total": 1,
                    "checks": [{"type": "x", "name": key,
                                "status": "pass"}]},
                   path=path)
    assert key not in open(path).read()
    assert verify_history_file(path, key=key)["ok"] is True
    wrong = verify_history_file(path, key="wrong-key-value")
    assert wrong["ok"] is False
    assert "wrong key" in wrong["reason"]
