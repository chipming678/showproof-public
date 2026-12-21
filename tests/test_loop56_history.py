"""Loop 56: history/chain/badge/watch adversarial round 3.

Proven before fixing:
- badge -o followed a planted symlink and overwrote an unprotected
  victim (README.md); a FIFO badge path hung the run on open.
- a planted .showproof *directory* symlink redirected the default
  history append into another directory's history.jsonl.
- a lone surrogate in a claim task crashed append_history with
  UnicodeEncodeError and turned a PASS check into exit 2.
  (Contract update, loop59: a surrogate in a JSON claim file is
  now rejected loudly at load, exit 2, recording nothing; history
  recording still sanitizes surrogate-bearing legacy/direct-API
  entries instead of crashing.)
- --fail-on-regression exited 0 while the latest verdict was FAIL
  (added failing check, or still-failing), a fake green gate.
- sig: null was chain malleability that verified VALID.
- watch re-ran forever at poll rate when a check rewrote its own
  evidence every run (named-capture mode had no anti-storm cap).
- the badge carried no date, so a stale green badge was
  indistinguishable from a fresh one; labels were unbounded.
"""
import json
import os

import pytest

from showproof.badge import render_badge, validate_label
from showproof.chain import verify_entries, verify_history_file
from showproof.cli import main as cli_main
from showproof.history import append_history, make_entry, read_history
from showproof.watch import snapshot, watch


def _claim(tmp_path, checks=None):
    (tmp_path / "out.txt").write_text("hello\n")
    claim = tmp_path / "claim.json"
    claim.write_text(json.dumps({
        "task": "t",
        "checks": checks or [{"type": "file", "name": "out",
                              "path": "out.txt", "exists": True}]}))
    return str(claim)


def _entry(checks, verdict=None, strength=50, claim_hash="a" * 64,
           at="2026-01-01T00:00:00+00:00"):
    passed = sum(1 for c in checks if c["status"] == "pass")
    return {
        "checked_at": at, "task": "t", "claim": "claim.json",
        "claim_hash": claim_hash,
        "verdict": verdict or ("PASS" if passed == len(checks)
                               and checks else "FAIL"),
        "passed": passed, "total": len(checks),
        "score_percent": round(100 * passed / len(checks))
        if checks else 0,
        "proof_strength": strength, "source": "check",
        "checks": checks}


def _gate(tmp_path, entries):
    path = str(tmp_path / "h.jsonl")
    for entry in entries:
        assert append_history(entry, path=path)
    return cli_main(["log", "--fail-on-regression",
                     "--history-file", path])


# ---------------------------------------------------------------- badge

def test_badge_symlink_does_not_overwrite_victim(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    claim = _claim(tmp_path)
    victim = tmp_path / "README.md"
    victim.write_text("PRECIOUS\n")
    os.symlink("README.md", tmp_path / "badge.svg")
    assert cli_main(["badge", claim, "-o", "badge.svg",
                     "--no-history"]) == 0
    assert victim.read_text() == "PRECIOUS\n"
    assert not os.path.islink(tmp_path / "badge.svg")
    assert "<svg" in (tmp_path / "badge.svg").read_text()


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="mkfifo unavailable on this platform")
def test_badge_fifo_output_refused_not_hung(tmp_path, monkeypatch,
                                            capsys):
    monkeypatch.chdir(tmp_path)
    claim = _claim(tmp_path)
    os.mkfifo(tmp_path / "badge.svg")
    assert cli_main(["badge", claim, "-o", "badge.svg",
                     "--no-history"]) == 2
    assert "not a regular file" in capsys.readouterr().err


def test_badge_carries_checked_date_and_label_capped(tmp_path,
                                                     monkeypatch):
    svg = render_badge("PASS", 1, 1, checked_at="2026-01-02T03:04:05Z")
    assert "checked 2026-01-02T03:04:05Z" in svg
    with pytest.raises(ValueError):
        render_badge("PASS", 1, 1, checked_at='2026"><script>')
    with pytest.raises(ValueError):
        validate_label("x" * 1001)
    monkeypatch.chdir(tmp_path)
    claim = _claim(tmp_path)
    assert cli_main(["badge", claim, "-o", "b.svg",
                     "--no-history"]) == 0
    assert ", checked 20" in (tmp_path / "b.svg").read_text()


def test_badge_label_injection_escaped():
    svg = render_badge("PASS", 1, 1,
                       label="</text><script>alert(1)</script>")
    assert "<script>" not in svg
    assert "&lt;script&gt;" in svg


# -------------------------------------------------------------- history

def test_default_history_dir_symlink_refused(tmp_path, monkeypatch,
                                             capsys):
    monkeypatch.chdir(tmp_path)
    claim = _claim(tmp_path)
    victim = tmp_path / "victimdir"
    victim.mkdir()
    (victim / "history.jsonl").write_text("VICTIMLINE\n")
    os.symlink("victimdir", tmp_path / ".showproof")
    assert cli_main(["check", claim]) == 0  # verdict still PASSes
    assert "symlink" in capsys.readouterr().err
    assert (victim / "history.jsonl").read_text() == "VICTIMLINE\n"


def test_surrogate_claim_json_rejected_and_records_nothing(
        tmp_path, monkeypatch, capsys):
    # Strict claim JSON (loop59): a lone surrogate in a JSON claim
    # file is rejected loudly at load (exit 2) -- not sanitized
    # into a PASS, and no history entry is recorded for it.
    monkeypatch.chdir(tmp_path)
    (tmp_path / "out.txt").write_text("x")
    claim = tmp_path / "claim.json"
    claim.write_text(json.dumps({
        "task": "bad\ud800task",
        "checks": [{"type": "file", "name": "n\ud800",
                    "path": "out.txt", "exists": True}]}))
    assert cli_main(["check", str(claim)]) == 2
    # Error contract (loop176): the file is named once, as the
    # "{path}: " prefix, like every other claim-load error
    # (display-redacted to the cwd-relative name here).
    assert "error: claim.json: lone surrogate in claim JSON " \
           "string; not valid Unicode text" \
        in capsys.readouterr().err
    assert read_history() == []
    assert not (tmp_path / ".showproof" / "history.jsonl").exists()


def test_surrogate_entry_records_sanitized_and_verifies(tmp_path):
    # The original crash coverage, via a legitimate path: claim
    # files reject surrogates, but a legacy/direct-API entry can
    # still carry them into history recording. append_history must
    # sanitize (U+FFFD), keep the PASS verdict, and seal an entry
    # strict verification reads back -- never UnicodeEncodeError.
    claim = {"task": "bad\ud800task",
             "checks": [{"type": "file", "name": "n\ud800",
                         "path": "out.txt", "exists": True}]}
    results = [{"type": "file", "name": "n\ud800", "status": "pass",
                "detail": "ok \udfff", "evidence": {},
                "duration_seconds": 0.1}]
    entry = make_entry(claim, results, claim_path="claim.json")
    path = str(tmp_path / ".showproof" / "history.jsonl")
    assert append_history(entry, path=path) == path
    raw = (tmp_path / ".showproof" / "history.jsonl").read_text(
        encoding="utf-8")
    assert "\\ud800" not in raw
    entries = read_history(path=path)
    assert len(entries) == 1
    assert entries[0]["verdict"] == "PASS"
    assert entries[0]["task"] == "bad\ufffdtask"
    assert entries[0]["checks"][0]["name"] == "n\ufffd"
    assert "\ud800" not in json.dumps(entries)
    assert verify_history_file(path)["ok"]


def test_append_onto_corrupt_tail_warns_not_crashes(tmp_path, capsys):
    path = tmp_path / "h.jsonl"
    path.write_text('{"task": "bad\\ud800", "verdict": "PASS"}\n')
    # Legacy tail cannot be canonicalised for the anchor; the
    # append must warn and return None, never raise.
    assert append_history({"task": "t", "verdict": "PASS"},
                          path=str(path)) is None
    assert "warning" in capsys.readouterr().err


def test_sig_null_is_broken(tmp_path):
    path = str(tmp_path / "h.jsonl")
    assert append_history(_entry(
        [{"type": "file", "name": "a", "status": "pass"}]), path=path)
    entry = json.loads(open(path).read())
    entry["sig"] = None
    assert verify_entries([entry])["status"] == "broken"
    open(path, "w").write(json.dumps(entry) + "\n")
    assert verify_history_file(path)["status"] == "broken"


def test_chain_tamper_matrix(tmp_path):
    path = str(tmp_path / "h.jsonl")
    for i, status in enumerate(("pass", "fail", "pass")):
        assert append_history(_entry(
            [{"type": "file", "name": "a", "status": status}],
            at=f"2026-01-0{i + 1}T00:00:00+00:00"), path=path)
    lines = open(path).read().splitlines()
    trial = str(tmp_path / "trial.jsonl")

    def status_of(rows):
        open(trial, "w").write("\n".join(rows) + "\n" if rows else "")
        return verify_history_file(trial)["status"]

    assert status_of(lines) == "valid"
    assert status_of([lines[0], lines[2]]) == "broken"      # delete
    assert status_of([lines[1], lines[0], lines[2]]) == "broken"
    assert status_of(lines + [lines[-1]]) == "broken"        # duplicate
    edited = json.loads(lines[1])
    edited["verdict"] = "PASS"
    assert status_of([lines[0], json.dumps(edited),
                      lines[2]]) == "broken"                 # edit
    assert status_of([]) == "empty"
    assert status_of(["{nope"]) == "broken"                  # corrupt
    # Documented honest limit: tail truncation alone still verifies
    # (anchor head_hash externally; see docs/chain.md).
    assert status_of(lines[:2]) == "valid"


# ----------------------------------------------------------------- gate

def test_gate_fails_when_added_check_fails(tmp_path, monkeypatch,
                                           capsys):
    monkeypatch.chdir(tmp_path)
    before = _entry([{"type": "file", "name": "a", "status": "pass"}])
    after = _entry([{"type": "file", "name": "a", "status": "pass"},
                    {"type": "file", "name": "b", "status": "fail"}],
                   strength=60, claim_hash="b" * 64,
                   at="2026-01-02T00:00:00+00:00")
    assert _gate(tmp_path, [before, after]) == 1
    capsys.readouterr()


def test_gate_fails_when_still_failing(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    fail = [{"type": "file", "name": "a", "status": "fail"}]
    assert _gate(tmp_path, [_entry(fail),
                            _entry(fail,
                                   at="2026-01-02T00:00:00+00:00")]) == 1
    capsys.readouterr()


def test_gate_passes_fail_then_pass(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    before = _entry([{"type": "file", "name": "a", "status": "fail"}])
    after = _entry([{"type": "file", "name": "a", "status": "pass"}],
                   at="2026-01-02T00:00:00+00:00")
    assert _gate(tmp_path, [before, after]) == 0
    capsys.readouterr()


# ---------------------------------------------------------------- watch

def test_watch_self_rewriting_evidence_stops_with_warning(tmp_path):
    claim = tmp_path / "claim.json"
    claim.write_text("{}")
    evidence = tmp_path / "ev.txt"
    evidence.write_text("v0")
    paths = [str(claim), str(evidence)]
    state = {"runs": 0, "sleeps": 0}
    emitted = []

    def run_once(_path):
        before = snapshot(paths)
        state["runs"] += 1
        # A command check regenerating the evidence it verifies.
        evidence.write_text(f"v{state['runs']}-rewritten-longer")
        return ({"task": "t"},
                [{"type": "command", "name": "make", "status": "pass"}],
                paths, "PASS", before, [])  # CLI shape: no captures

    def sleep(_interval):
        state["sleeps"] += 1
        if state["sleeps"] > 20:
            raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        watch(str(claim), interval=0.05, run_once=run_once,
              sleep=sleep, emit=lambda t, c, r: emitted.append(t),
              settle_polls=0)
    # Initial run + 2 scheduled reruns, then the anti-storm cap
    # stops the loop instead of re-executing forever.
    assert state["runs"] == 3
    assert any("changed during 3 consecutive" in t for t in emitted)
    assert emitted.count("PASS") == 1  # no verdict/history spam
