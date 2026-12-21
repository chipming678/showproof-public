"""Loop 138: history/chain/badge/watch adversarial round 5.

Proven before fixing:
- the PASS badge green (#2ea44f) gave white 11px text 3.21:1
  contrast, under the WCAG AA 4.5:1 floor for small text -- the
  verdict word was the least readable text on the badge.
- render_badge stamped a future checked_at ("checked 2999-01-01")
  into title/aria: a freshness claim that cannot be true yet, so a
  stale PASS read as fresh forever. Trend likewise never flagged a
  future-stamped latest run and --fail-on-regression passed on it.
- `badge -o $'bad\\n::error::forged\\x1b[31m.svg'` printed the output
  path raw: a forged CI workflow-command line plus ESC repaint in
  both the Badge line and the README snippet. `log` error lines and
  append_history warnings carried history paths raw the same way.
- `log --json` re-emitted a hand-edited entry verbatim (verdict
  PASS over a failing check): text/trend recompute and flag it,
  but a machine consumer gating on .verdict trusted the lie.

Pinned sound / honest limits: duplicate timestamps verify and gate
(file order is the truth); backdated-but-appended-latest warns in
trend but does not fail the gate (append order, not the stamp,
decides the diff; cross-machine clock skew is honest); an errored
badge run exits 2 and leaves the previous badge file untouched
(deleting a user's file on a typo'd claim would be worse; the
non-zero exit is the signal); HMAC present/absent/wrong-key and
mixed signed/unsigned histories all verify BROKEN; claim rename
starts a fresh trend (gate needs 2 runs under the new name);
watch survives atomic rename-swap, invalid claim, deletion and
recreation; concurrent appends keep one chain.
"""
import json
import os
import threading
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone

import pytest

from showproof.badge import COLORS, render_badge
from showproof.chain import verify_history_file
from showproof.cli import main as cli_main
from showproof.history import (analyze_trend, append_history,
                               format_trend, read_history,
                               select_trend_entries)
from showproof.watch import snapshot, watch


def _entry(at="2026-01-01T00:00:00Z", status="pass", strength=50,
           claim="claim.json", claim_hash="a" * 64, **extra):
    passed = 1 if status == "pass" else 0
    entry = {"checked_at": at, "task": "t", "claim": claim,
             "claim_hash": claim_hash,
             "verdict": "PASS" if passed else "FAIL",
             "passed": passed, "total": 1,
             "score_percent": 100 * passed,
             "proof_strength": strength, "source": "check",
             "checks": [{"type": "file", "name": "out",
                         "status": status}]}
    entry.update(extra)
    return entry


def _contrast_vs_white(hex_color):
    channels = [int(hex_color[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    channels = [c / 12.92 if c <= 0.03928
                else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    luminance = (0.2126 * channels[0] + 0.7152 * channels[1]
                 + 0.0722 * channels[2])
    return 1.05 / (luminance + 0.05)


# ---------------------------------------------------------------- badge

def test_badge_colours_meet_wcag_aa_for_white_text():
    for verdict, color in COLORS.items():
        assert _contrast_vs_white(color) >= 4.5, (verdict, color)
    assert _contrast_vs_white("#555555") >= 4.5  # label segment


@pytest.mark.parametrize("checked_at", ["2999-01-01",
                                        "2999-01-01T00:00:00Z"])
def test_badge_future_checked_at_rejected(checked_at):
    with pytest.raises(ValueError, match="future"):
        render_badge("PASS", 1, 1, checked_at=checked_at)


def test_badge_near_future_stamp_within_skew_allowed():
    soon = datetime.now(timezone.utc) + timedelta(hours=1)
    stamp = soon.strftime("%Y-%m-%dT%H:%M:%SZ")
    assert stamp in render_badge("PASS", 1, 1, checked_at=stamp)


def test_badge_label_markup_is_escaped_xml():
    svg = render_badge("PASS", 1, 1,
                       label='x"/><script>alert(1)</script>')
    assert "<script>" not in svg
    ET.fromstring(svg)  # well-formed despite the label


def _write_claim(tmp_path):
    (tmp_path / "out.txt").write_text("hello\n")
    (tmp_path / "claim.json").write_text(json.dumps(
        {"task": "t", "checks": [{"type": "file", "name": "out",
                                  "path": "out.txt"}]}))


def test_badge_output_path_cannot_forge_log_lines(tmp_path, capsys,
                                                  monkeypatch):
    monkeypatch.chdir(tmp_path)
    _write_claim(tmp_path)
    evil = "bad\n::error::forged\x1b[31m.svg"
    assert cli_main(["badge", "claim.json", "-o", evil,
                     "--no-history"]) == 0
    out = capsys.readouterr().out
    assert "\x1b" not in out
    assert not any(line.startswith("::error::")
                   for line in out.splitlines())
    assert len(out.strip().splitlines()) == 2  # Badge + README only


def test_badge_errored_claim_exits_2_and_keeps_old_badge(
        tmp_path, capsys, monkeypatch):
    monkeypatch.chdir(tmp_path)
    _write_claim(tmp_path)
    assert cli_main(["badge", "claim.json", "-o", "badge.svg",
                     "--no-history"]) == 0
    capsys.readouterr()
    before = (tmp_path / "badge.svg").read_text()
    (tmp_path / "claim.json").write_text("{not json")
    # Even --exit-zero must not turn an errored claim into success.
    assert cli_main(["badge", "claim.json", "-o", "badge.svg",
                     "--exit-zero", "--no-history"]) == 2
    assert (tmp_path / "badge.svg").read_text() == before


# ------------------------------------------------------- log path safety

def test_log_error_path_cannot_forge_log_lines(tmp_path, capsys,
                                               monkeypatch):
    monkeypatch.chdir(tmp_path)
    evil = "bad\n::error::forged\x1b[31m.jsonl"
    assert cli_main(["log", "--history-file", evil]) == 2
    err = capsys.readouterr().err
    assert "\x1b" not in err
    assert not any(line.startswith("::error::")
                   for line in err.splitlines())


def test_history_warning_path_cannot_forge_log_lines(tmp_path, capsys):
    evil_dir = tmp_path / "bad\n::error::forged\x1b[31m"
    evil_dir.mkdir()
    assert append_history(_entry(), path=str(evil_dir)) is None
    err = capsys.readouterr().err
    assert "\x1b" not in err
    assert not any(line.startswith("::error::")
                   for line in err.splitlines())


# ------------------------------------------------------------- log --json

def test_log_json_flags_inconsistent_entries(tmp_path, capsys,
                                             monkeypatch):
    monkeypatch.chdir(tmp_path)
    forged = _entry(status="fail", verdict="PASS", passed=1,
                    score_percent=100, inconsistent=False)
    hist = tmp_path / "h.jsonl"
    hist.write_text(json.dumps(_entry()) + "\n"
                    + json.dumps(forged) + "\n")
    assert cli_main(["log", "--history-file", "h.jsonl",
                     "--json"]) == 0
    entries = json.loads(capsys.readouterr().out)
    assert entries[0]["inconsistent"] is False
    # Computed flag overwrites the recorded false: PASS over a
    # failing check must not reach a machine consumer unflagged.
    assert entries[1]["inconsistent"] is True


# ------------------------------------------------- future / duplicate ts

def test_trend_flags_future_latest_and_gate_refuses(tmp_path, capsys,
                                                    monkeypatch):
    monkeypatch.chdir(tmp_path)
    hist = str(tmp_path / "h.jsonl")
    append_history(_entry(), path=hist)
    append_history(_entry(at="2999-01-01T00:00:00Z"), path=hist)
    report = analyze_trend(read_history(hist))
    assert report["latest_in_future"] is True
    assert "in the future" in format_trend(report)
    assert cli_main(["log", "--fail-on-regression",
                     "--history-file", "h.jsonl"]) == 2
    assert "future" in capsys.readouterr().err


def test_duplicate_timestamps_verify_and_gate(tmp_path, capsys,
                                              monkeypatch):
    monkeypatch.chdir(tmp_path)
    hist = str(tmp_path / "h.jsonl")
    append_history(_entry(), path=hist)
    append_history(_entry(), path=hist)
    assert verify_history_file(hist)["ok"]
    report = analyze_trend(read_history(hist))
    assert report["timestamps_out_of_order"] is False
    assert report["latest_in_future"] is False
    assert cli_main(["log", "--fail-on-regression",
                     "--history-file", "h.jsonl"]) == 0


def test_backdated_latest_warns_but_gate_uses_append_order(
        tmp_path, capsys, monkeypatch):
    monkeypatch.chdir(tmp_path)
    hist = str(tmp_path / "h.jsonl")
    append_history(_entry(at="2026-06-01T00:00:00Z"), path=hist)
    append_history(_entry(at="2020-01-01T00:00:00Z"), path=hist)
    report = analyze_trend(read_history(hist))
    assert report["timestamps_out_of_order"] is True
    assert "backwards" in format_trend(report)
    # File order decides the diff; honest cross-machine skew must
    # not fail the gate. The warning above is the signal.
    assert cli_main(["log", "--fail-on-regression",
                     "--history-file", "h.jsonl"]) == 0


def test_strength_only_drop_fails_gate(tmp_path, capsys, monkeypatch):
    monkeypatch.chdir(tmp_path)
    hist = str(tmp_path / "h.jsonl")
    append_history(_entry(strength=80), path=hist)
    append_history(_entry(at="2026-01-02T00:00:00Z", strength=10,
                          claim_hash="b" * 64), path=hist)
    assert cli_main(["log", "--fail-on-regression",
                     "--history-file", "h.jsonl"]) == 1


def test_claim_rename_starts_fresh_trend(tmp_path, capsys,
                                         monkeypatch):
    monkeypatch.chdir(tmp_path)
    hist = str(tmp_path / "h.jsonl")
    append_history(_entry(claim="old.json"), path=hist)
    append_history(_entry(at="2026-01-02T00:00:00Z",
                          claim="old.json"), path=hist)
    append_history(_entry(at="2026-01-03T00:00:00Z",
                          claim="new.json"), path=hist)
    entries = read_history(hist)
    assert [e["claim"] for e in select_trend_entries(entries)] == \
        ["new.json"]
    # One run under the new name: no baseline, gate must not pass.
    assert cli_main(["log", "--fail-on-regression",
                     "--history-file", "h.jsonl"]) == 2
    assert cli_main(["log", "--fail-on-regression", "--claim",
                     "old.json", "--history-file", "h.jsonl"]) == 0


# ------------------------------------------------------------------ HMAC

def test_hmac_key_mismatch_combinations_all_broken(
        tmp_path, capsys, monkeypatch):
    monkeypatch.chdir(tmp_path)
    signed = str(tmp_path / "signed.jsonl")
    monkeypatch.setenv("SHOWPROOF_CHAIN_KEY", "key-one-123456")
    append_history(_entry(), path=signed)
    monkeypatch.delenv("SHOWPROOF_CHAIN_KEY")
    # Signed history, no key to verify with.
    assert cli_main(["log", "--verify-chain", "--history-file",
                     "signed.jsonl"]) == 1
    # Signed history, wrong key.
    monkeypatch.setenv("SHOWPROOF_CHAIN_KEY", "key-two-123456")
    assert cli_main(["log", "--verify-chain", "--history-file",
                     "signed.jsonl"]) == 1
    # Unsigned history, key set: downgrade.
    unsigned = str(tmp_path / "unsigned.jsonl")
    monkeypatch.delenv("SHOWPROOF_CHAIN_KEY")
    append_history(_entry(), path=unsigned)
    monkeypatch.setenv("SHOWPROOF_CHAIN_KEY", "key-one-123456")
    assert cli_main(["log", "--verify-chain", "--history-file",
                     "unsigned.jsonl"]) == 1
    # Mixed: unsigned then signed (key appeared mid-history) fails
    # with the key set, and without it too.
    mixed = str(tmp_path / "mixed.jsonl")
    monkeypatch.delenv("SHOWPROOF_CHAIN_KEY")
    append_history(_entry(), path=mixed)
    monkeypatch.setenv("SHOWPROOF_CHAIN_KEY", "key-one-123456")
    append_history(_entry(at="2026-01-02T00:00:00Z"), path=mixed)
    assert cli_main(["log", "--verify-chain", "--history-file",
                     "mixed.jsonl"]) == 1
    monkeypatch.delenv("SHOWPROOF_CHAIN_KEY")
    assert cli_main(["log", "--verify-chain", "--history-file",
                     "mixed.jsonl"]) == 1
    capsys.readouterr()


# ------------------------------------------------------- huge / concurrent

def test_huge_task_entry_verifies_and_log_truncates(tmp_path, capsys,
                                                    monkeypatch):
    monkeypatch.chdir(tmp_path)
    hist = str(tmp_path / "h.jsonl")
    assert append_history(_entry(task="x" * 5_000_000), path=hist)
    assert verify_history_file(hist)["ok"]
    assert cli_main(["log", "--history-file", "h.jsonl"]) == 0
    assert len(capsys.readouterr().out) < 1000


def test_concurrent_appends_keep_one_chain(tmp_path):
    hist = str(tmp_path / "h.jsonl")

    def worker(base):
        for i in range(10):
            append_history(_entry(task=f"t{base + i}"), path=hist)

    threads = [threading.Thread(target=worker, args=(base,))
               for base in range(0, 40, 10)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len(read_history(hist)) == 40
    assert verify_history_file(hist)["ok"]


# ------------------------------------------------------------------ watch

def test_watch_atomic_save_invalid_delete_recreate(tmp_path):
    claim = tmp_path / "claim.json"
    claim.write_text('{"v": 1}')
    claim_abs = str(claim.resolve())

    def run_once(path):
        text = claim.read_text()  # raises when deleted
        if "BAD" in text:
            raise ValueError("claim invalid")
        return ({"task": text},
                [{"type": "file", "name": "f", "status": "pass"}],
                [claim_abs], f"PASS {text}",
                snapshot([claim_abs]), [])

    sleeps = {"n": 0}

    def sleep(seconds):
        sleeps["n"] += 1
        if sleeps["n"] == 2:  # editor atomic save: temp + rename
            tmp = tmp_path / ".tmp"
            tmp.write_text('{"v": 2}')
            os.replace(tmp, claim)
        elif sleeps["n"] == 6:
            claim.write_text("BAD")
        elif sleeps["n"] == 10:
            claim.write_text('{"v": 2}')
        elif sleeps["n"] == 14:
            claim.unlink()
        elif sleeps["n"] == 18:
            claim.write_text('{"v": 3}')

    emitted = []
    watch(str(claim), interval=0.05, run_once=run_once, sleep=sleep,
          emit=lambda text, c, r: emitted.append(text),
          max_runs=6, settle_polls=1)
    assert emitted[0] == 'PASS {"v": 1}'
    assert 'PASS {"v": 2}' in emitted
    assert any(text.startswith("ERROR: claim invalid")
               for text in emitted)
    assert emitted[-1] == 'PASS {"v": 3}'
    # The verdict after fixing the claim is re-printed, not
    # suppressed as "same as before the error".
    assert emitted.count('PASS {"v": 2}') == 2
