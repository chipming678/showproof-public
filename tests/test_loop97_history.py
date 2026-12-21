"""Loop 97: history/chain/badge/log adversarial round 4.

Proven before fixing:
- a sealed entry nested >100 deep verified VALID while read_history
  skipped it as corrupt; the next honest append chained onto the
  entry before it and forked the chain. append_history itself
  happily wrote such an entry.
- seal_entry hashed repr() of sets/bytes/objects (default=str): a
  hash no reader could recompute from the written line.
- verify_history_file loaded every entry and every corrupt line
  number into memory to verify a years-old history.
- append_history wrote an entry quoting SHOWPROOF_CHAIN_KEY in
  plaintext next to the sig it produced; a badge --label equal to
  a bare env credential rendered verbatim into the SVG.
- render_badge stamped impossible dates (9999-99-99, T99:99:99Z),
  allowed invisible format characters in labels, and rendered a
  green "PASS 0/5" / red "FAIL 5/5" contradicting its own counts.
- `log` on a directory/FIFO at the default history path printed
  "No showproof history yet" and exited 0; --verify-chain said
  NOTHING TO VERIFY. Explicit non-regular paths said "not found".
- `log -n 1_0` / `+5` / non-ASCII digits parsed via int().
- .showproof was created world-writable under umask 0, and appends
  were never fsynced, so a crash could drop a recorded verdict.

Pinned honest limits (documented in docs/chain.md): tail truncation
and whole-file unsigned rewrites still verify (anchor head_hash or
sign), a merged fork verifies BROKEN, key rotation needs a fresh
history file, plain `log` skips corrupt lines (verify-chain is the
fail-closed reader), strength equality is not a drop.
"""
import json
import os
import stat

import pytest

from showproof.badge import render_badge, validate_label
from showproof.chain import seal_entry, verify_entries, verify_history_file
from showproof.cli import main as cli_main
from showproof.history import (analyze_trend, append_history,
                               read_history)


def _deep(levels):
    value = 1
    for _ in range(levels):
        value = {"a": value}
    return value


def _entry(task="t", status="pass", at="2026-01-01T00:00:00Z",
           strength=50):
    passed = 1 if status == "pass" else 0
    return {"checked_at": at, "task": task, "claim": "claim.json",
            "claim_hash": "a" * 64,
            "verdict": "PASS" if passed else "FAIL",
            "passed": passed, "total": 1,
            "score_percent": 100 * passed,
            "proof_strength": strength, "source": "check",
            "checks": [{"type": "file", "name": "out",
                        "status": status}]}


# ------------------------------------------------------- depth agreement

def test_deep_sealed_entry_is_corrupt_to_both_readers(tmp_path):
    path = tmp_path / "h.jsonl"
    sealed = seal_entry({"task": "ok", "verdict": "PASS"})
    deep_line = json.dumps(
        {"task": "deep", "extra": _deep(150),
         "chain_v": 1, "prev_hash": sealed["entry_hash"],
         "entry_hash": "b" * 64})
    path.write_text(json.dumps(sealed) + "\n" + deep_line + "\n")
    report = verify_history_file(str(path))
    assert report["status"] == "broken"
    assert report["corrupt_lines"] == [2]
    assert [e["task"] for e in read_history(str(path))] == ["ok"]


def test_append_refuses_entry_read_history_would_skip(tmp_path, capsys):
    path = str(tmp_path / "h.jsonl")
    assert append_history(_entry(), path=path)
    assert append_history({"task": "deep", "extra": _deep(150)},
                          path=path) is None
    assert "nested past" in capsys.readouterr().err
    # The refusal must not fork anything: next append chains clean.
    assert append_history(_entry("next"), path=path)
    assert verify_history_file(path)["ok"]
    assert [e["task"] for e in read_history(path)] == ["t", "next"]


def test_seal_entry_rejects_non_json_values():
    for bad in ({"x": {1, 2}}, {"x": b"abc"}, {"x": object()},
                {1: "int key"}, {"x": _deep(150)}):
        with pytest.raises((TypeError, ValueError)):
            seal_entry(bad)
    # Tuples canonicalise as arrays, exactly as the file reads back.
    sealed = seal_entry({"x": (1, 2)})
    reread = json.loads(json.dumps(sealed))
    assert verify_entries([reread])["ok"]


# ------------------------------------------------------------ streaming

def test_verify_streams_and_caps_corrupt_lines(tmp_path):
    path = tmp_path / "h.jsonl"
    lines = []
    prev = None
    for i in range(50):
        sealed = seal_entry({"task": f"t{i}", "n": i},
                            prev_hash=prev) if prev else \
            seal_entry({"task": f"t{i}", "n": i})
        prev = sealed["entry_hash"]
        lines.append(json.dumps(sealed))
    lines += ["{corrupt"] * 30
    path.write_text("\n".join(lines) + "\n")
    report = verify_history_file(str(path))
    assert report["status"] == "broken"  # corrupt tail, chain intact
    assert report["entries"] == 50 and report["chained"] == 50
    assert report["corrupt_count"] == 30
    assert report["corrupt_lines"] == list(range(51, 71))


def test_verify_broken_report_counts_whole_file(tmp_path):
    # Counters freeze at the break; entries still counts the file.
    a = seal_entry({"task": "a"})
    b = seal_entry({"task": "b"}, prev_hash=a["entry_hash"])
    forged = dict(b, task="edited")
    path = tmp_path / "h.jsonl"
    path.write_text("\n".join(
        json.dumps(e) for e in (a, forged, b, b)) + "\n")
    report = verify_history_file(str(path))
    assert report["entries"] == 4
    assert report["chained"] == 1
    assert report["first_bad_index"] == 1
    assert report["head_hash"] == a["entry_hash"]


# ---------------------------------------------------------- key leakage

def test_append_scrubs_chain_key_from_entry(tmp_path, monkeypatch):
    key = "supersecretkey123"
    monkeypatch.setenv("SHOWPROOF_CHAIN_KEY", key)
    path = str(tmp_path / "h.jsonl")
    assert append_history(
        {"task": f"token is {key} ok", "verdict": "PASS",
         "checks": [{"type": "file", "name": key, "status": "pass"}]},
        path=path)
    text = open(path).read()
    assert key not in text and "***" in text
    assert verify_history_file(path, key=key)["ok"]


def test_badge_label_scrubs_bare_env_credential(monkeypatch):
    monkeypatch.setenv("SHOWPROOF_CHAIN_KEY", "supersecretkey123")
    svg = render_badge("PASS", 1, 1, label="supersecretkey123")
    assert "supersecretkey123" not in svg and "***" in svg


# ---------------------------------------------------------------- badge

@pytest.mark.parametrize("checked_at", [
    "9999-99-99", "2026-02-31", "0000-01-01",
    "2026-01-01T99:99:99Z", "2026-01-01T23:59:60Z",
])
def test_badge_impossible_checked_at_rejected(checked_at):
    with pytest.raises(ValueError):
        render_badge("PASS", 1, 1, checked_at=checked_at)
    assert "2026-01-02T03:04:05Z" in render_badge(
        "PASS", 1, 1, checked_at="2026-01-02T03:04:05Z")


@pytest.mark.parametrize("ch", [
    "\u00ad", "\u061c", "\u180e", "\u2028", "\u2029", "\u2060",
    "\u2061", "\u206a", "\ufff9", "\U000e0001", "\U000e0041",
])
def test_badge_invisible_label_chars_rejected(ch):
    with pytest.raises(ValueError):
        validate_label(f"a{ch}b")
    # ZWJ (emoji sequences) stays legal.
    assert validate_label("a\u200db")


@pytest.mark.parametrize("verdict,passed,total", [
    ("PASS", 0, 5), ("PASS", 4, 5), ("FAIL", 5, 5), ("FAIL", 1, 1),
])
def test_badge_verdict_must_match_counts(verdict, passed, total):
    with pytest.raises(ValueError):
        render_badge(verdict, passed, total)
    # 0/0 keeps either verdict (no checks ran; caller word only).
    assert "PASS 0/0" in render_badge("PASS", 0, 0)
    assert "FAIL 0/0" in render_badge("FAIL", 0, 0)


# ------------------------------------------------------------- log paths

def test_log_nonregular_default_history_is_error(tmp_path, monkeypatch,
                                                  capsys):
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".showproof" / "history.jsonl").mkdir(parents=True)
    assert cli_main(["log"]) == 2
    assert "not a regular file" in capsys.readouterr().err
    assert cli_main(["log", "--verify-chain"]) == 2
    assert "not a regular file" in capsys.readouterr().err
    assert cli_main(["log", "--trend"]) == 2


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="mkfifo unavailable on this platform")
def test_log_explicit_fifo_says_not_regular(tmp_path, capsys):
    fifo = tmp_path / "h.fifo"
    os.mkfifo(fifo)
    assert cli_main(["log", "--history-file", str(fifo)]) == 2
    err = capsys.readouterr().err
    assert "not a regular file" in err and "not found" not in err


@pytest.mark.parametrize("limit", ["1_0", "+5", " 5", "٥", "9" * 19])
def test_log_limit_plain_ascii_digits_only(limit):
    with pytest.raises(SystemExit) as exc:
        cli_main(["log", "-n", limit])
    assert exc.value.code == 2


# ------------------------------------------------- permissions / fsync

@pytest.mark.skipif(os.name != "posix", reason="POSIX file modes required")
def test_history_dir_not_world_writable_under_umask_0(tmp_path):
    old = os.umask(0)
    try:
        path = str(tmp_path / ".showproof" / "history.jsonl")
        assert append_history(_entry(), path=path)
    finally:
        os.umask(old)
    mode = stat.S_IMODE(os.stat(tmp_path / ".showproof").st_mode)
    # Setgid may be inherited from the parent; permission bits are
    # the point: never world-writable.
    assert mode & 0o777 == 0o755, oct(mode)


def test_append_fsyncs_regular_file(tmp_path, monkeypatch):
    calls = []
    real_fsync = os.fsync
    monkeypatch.setattr(os, "fsync",
                        lambda fd: calls.append(fd) or real_fsync(fd))
    assert append_history(_entry(), path=str(tmp_path / "h.jsonl"))
    assert calls


# ------------------------------------------------------- pinned limits

def test_tail_truncation_and_fork_merge_honesty():
    a = seal_entry(_entry("a"))
    b = seal_entry(_entry("b", status="fail"),
                   prev_hash=a["entry_hash"])
    # Tail truncation: shorter chain still verifies; head_hash is
    # the anchor that catches it (docs/chain.md).
    truncated = verify_entries([a])
    assert truncated["ok"] and truncated["head_hash"] != b["entry_hash"]
    # Merged fork (two branches appended onto one head): BROKEN,
    # never silently merged.
    fork = seal_entry(_entry("fork"), prev_hash=a["entry_hash"])
    merged = verify_entries([a, b, fork])
    assert merged["status"] == "broken"
    assert merged["first_bad_index"] == 2
    # Exact duplicate line: also a break, not a second run.
    assert verify_entries([a, a])["status"] == "broken"


def test_plain_log_skips_corrupt_verify_chain_fails_closed(
        tmp_path, capsys):
    path = str(tmp_path / "h.jsonl")
    assert append_history(_entry(), path=path)
    with open(path, "a") as fh:
        fh.write("{torn FAIL line\n")
    assert cli_main(["log", "--history-file", path]) == 0
    assert "PASS" in capsys.readouterr().out
    assert cli_main(["log", "--verify-chain",
                     "--history-file", path]) == 1


def test_strength_equality_is_not_a_drop_and_backdating_flagged():
    same = analyze_trend([_entry(strength=50),
                          _entry(at="2026-01-02T00:00:00Z",
                                 strength=50)])
    assert same["strength_delta"] == 0
    assert not same["strength_dropped"]
    dropped = analyze_trend([_entry(strength=50),
                             _entry(at="2026-01-02T00:00:00Z",
                                    strength=49)])
    assert dropped["strength_dropped"]
    backdated = analyze_trend([
        _entry(status="fail", at="2026-06-01T00:00:00Z"),
        _entry(at="2020-01-01T00:00:00Z")])
    assert backdated["timestamps_out_of_order"]
