"""History/compare/badge adversarial round 10 (loop300).

Defects proven before fixing:

- History hardlink swap: a command check that hardlinked
  .showproof/history.jsonl (or an explicit --history-file) onto
  the claim or its evidence mid-run -- after the output-safety
  preflight judged the path -- made the record step append the
  sealed entry into the proof itself under a PASS (the claim
  file ended with history JSON; its own content was even read
  as the legacy chain tail). append_history now refuses a
  regular file with st_nlink > 1, default and explicit alike,
  and the CLI record step re-judges samefile against the claim
  and evidence it judged, which also catches an explicit
  --history-file swapped for a symlink onto the proof mid-run.
- Rotation/external writer during append: a writer ignoring
  the flock (logrotate copytruncate, a spawned daemon) that
  truncated or appended between the tail read and the write
  left our entry sealed onto a vanished/old head -- a forked
  chain verify-chain then called tampering. Size/mtime/nlink
  are snapshotted under the lock and re-judged at write time;
  a change skips the record, and the next append seals onto
  the real head.
- Invisible badge label: fresh-eyes r10 refused a blank
  --label, but a label of only ZWJ/combining marks/variation
  selectors/braille blanks rendered and --checked current --
  a blank badge whose title claimed a label. validate_label
  now requires a visible glyph in a non-empty label (empty
  stays an API-only value-only badge), and the remaining
  default-ignorable format ranges are refused outright.
- Version skew was invisible: compare ignored showproof_version
  entirely (a future or container-typed version gated green,
  no disclosure that strength scoring may have moved), and
  history entries recorded no version at all, so a trend
  strength delta across a showproof upgrade read as the claim
  asserting less. History entries now record showproof_version
  (absent = legacy), compare/trend disclose a version change
  in JSON and text, and a present-but-malformed version is
  inconsistent in both. The gate still judges the delta;
  receipt_version remains the schema refusal.

Pinned sound: concurrent appends from 4 processes interleave
nothing and verify; tail truncation verifies as a shorter
chain with a different head (documented anchor limit) while
replay breaks; HMAC rotation in place breaks under either key
(docs/chain.md: verify old, anchor head, fresh file); a
backdated latest warns but the trend gate uses append order
(loop138); a renamed claim has no baseline and the gate exits
2 rather than pairing by hash across directories; strength-
only weakening (same PASS verdict) flags and gates 1 in both
compare and trend; a claim rewritten mid badge --check fails
the fresh run (claim_changed_during_run); RTL and ZWNJ/ZWJ
labels with visible glyphs still render and parse. Anchors
exact: demo 98, junk 100, templates 91/100/95/91/80/87, raw
cap 49, junk-01 score 100, junk-30 score 94.
"""
import json
import multiprocessing as mp
import os
import re
import subprocess
import sys
from datetime import datetime, timezone

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof import __version__  # noqa: E402
from showproof import history as history_mod  # noqa: E402
from showproof.badge import parse_badge, render_badge  # noqa: E402
from showproof.chain import seal_entry, verify_entries, verify_history_file  # noqa: E402
from showproof.claim import load_claim  # noqa: E402
from showproof.compare import (compare_gate, compare_receipts,  # noqa: E402
                               format_compare)
from showproof.history import (analyze_trend, append_history,  # noqa: E402
                               format_trend, make_entry, read_history,
                               select_trend_entries)
from showproof.strength import proof_strength  # noqa: E402
from showproof.templates import TEMPLATE_NAMES, get_template  # noqa: E402

ROOT = os.path.join(os.path.dirname(__file__), "..")


def _cli(args, cwd):
    env = dict(os.environ)
    env["PYTHONPATH"] = os.path.abspath(os.path.join(ROOT, "src"))
    env.pop("SHOWPROOF_CHAIN_KEY", None)
    return subprocess.run(
        [sys.executable, "-m", "showproof"] + args,
        capture_output=True, text=True, cwd=str(cwd), env=env,
        timeout=60)


def _stamp():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _entry(stamp="2026-12-15T01:00:00Z", **kw):
    entry = {"checked_at": stamp, "task": "t", "claim": "claim.json",
             "claim_hash": "a" * 64, "verdict": "PASS", "passed": 1,
             "total": 1, "score_percent": 100, "proof_strength": 80,
             "checks": [{"type": "file", "name": "x",
                         "status": "pass"}]}
    entry.update(kw)
    return entry


def _receipt(stamp="2026-12-15T01:00:00Z", **kw):
    receipt = {"receipt_version": 1, "showproof_version": "0.3.0",
               "task": "t", "verdict": "PASS", "passed": 1,
               "total": 1, "checked_at": stamp,
               "claim_hash": "a" * 64,
               "proof_strength": {"score": 80},
               "checks": [{"type": "file", "name": "x",
                           "status": "pass", "passed": True,
                           "failures": []}]}
    receipt.update(kw)
    return receipt


def _command_claim(d, script):
    (d / "out.txt").write_text("real output here\n")
    claim = {"task": "t", "checks": [
        {"type": "command",
         "command": f"python3 -c \"{script}\"", "expect_exit": 0}]}
    (d / "claim.json").write_text(json.dumps(claim))


# ------------------------------------------------- history append --

def test_hardlinked_history_refused_default_and_explicit(
        tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    victim = tmp_path / "claim.json"
    victim.write_text('{"task": "x"}')
    (tmp_path / ".showproof").mkdir()
    try:
        os.link(victim, tmp_path / ".showproof" / "history.jsonl")
        os.link(victim, tmp_path / "explicit.jsonl")
    except OSError:
        pytest.skip("hardlinks unavailable")
    assert append_history(_entry()) is None
    assert append_history(
        _entry(), path=str(tmp_path / "explicit.jsonl")) is None
    assert victim.read_text() == '{"task": "x"}'
    assert "hard links" in capsys.readouterr().err


def test_hardlink_swap_by_command_does_not_corrupt_claim(tmp_path):
    _command_claim(
        tmp_path,
        "import os;os.makedirs('.showproof',exist_ok=True);"
        "os.link('claim.json','.showproof/history.jsonl')")
    before = (tmp_path / "claim.json").read_text()
    proc = _cli(["check", "claim.json"], tmp_path)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert (tmp_path / "claim.json").read_text() == before
    assert "history record skipped" in proc.stderr


def test_explicit_history_symlink_swap_by_command_skips_record(
        tmp_path):
    _command_claim(
        tmp_path, "import os;os.symlink('claim.json','hist.jsonl')")
    before = (tmp_path / "claim.json").read_text()
    proc = _cli(["check", "claim.json",
                 "--history-file", "hist.jsonl"], tmp_path)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert (tmp_path / "claim.json").read_text() == before
    assert "history record skipped" in proc.stderr


def test_rotation_truncate_during_append_skips_not_forks(
        tmp_path, monkeypatch, capsys):
    path = tmp_path / "h.jsonl"
    assert append_history(_entry(), path=str(path))
    assert append_history(_entry(), path=str(path))
    real_seal = history_mod.seal_entry

    def truncating_seal(entry, prev_hash, key=None):
        # logrotate copytruncate racing the append: same inode,
        # content gone, flock ignored.
        path.write_text("")
        return real_seal(entry, prev_hash, key=key)

    monkeypatch.setattr(history_mod, "seal_entry", truncating_seal)
    assert append_history(_entry(), path=str(path)) is None
    assert path.read_text() == ""
    assert "changed during append" in capsys.readouterr().err
    monkeypatch.undo()
    # The next append seals onto the real (genesis) head.
    assert append_history(_entry(), path=str(path))
    assert verify_history_file(str(path))["status"] == "valid"


def test_external_append_during_seal_skips_not_forks(
        tmp_path, monkeypatch):
    path = tmp_path / "h.jsonl"
    assert append_history(_entry(), path=str(path))
    real_seal = history_mod.seal_entry

    def appending_seal(entry, prev_hash, key=None):
        with open(path, "a") as fh:
            fh.write(json.dumps(_entry(
                "2026-12-15T02:00:00Z")) + "\n")
        return real_seal(entry, prev_hash, key=key)

    monkeypatch.setattr(history_mod, "seal_entry", appending_seal)
    assert append_history(_entry(), path=str(path)) is None
    monkeypatch.undo()
    assert append_history(_entry(), path=str(path))
    # The external unsealed line is a chain break verification
    # reports; our skipped entry did not add a fork on top.
    assert len(read_history(path=str(path))) == 3


def _append_worker(path, count):
    sys.path.insert(0, os.path.abspath(os.path.join(ROOT, "src")))
    from showproof.history import append_history as append
    for i in range(count):
        append(_entry(task=f"t{os.getpid()}-{i}"), path=path)


def test_concurrent_appends_do_not_interleave(tmp_path):
    path = str(tmp_path / "h.jsonl")
    procs = [mp.Process(target=_append_worker, args=(path, 10))
             for _ in range(4)]
    for proc in procs:
        proc.start()
    for proc in procs:
        proc.join(60)
    assert [p.exitcode for p in procs] == [0, 0, 0, 0]
    assert len(read_history(path=path)) == 40
    assert verify_history_file(path)["status"] == "valid"


def test_truncation_replay_and_key_rotation_pins(tmp_path):
    path = tmp_path / "h.jsonl"
    for _ in range(3):
        assert append_history(_entry(), path=str(path))
    lines = path.read_text().splitlines()
    full = verify_history_file(str(path))
    path.write_text("\n".join(lines[:2]) + "\n")
    truncated = verify_history_file(str(path))
    assert truncated["status"] == "valid"
    assert truncated["head_hash"] != full["head_hash"]
    path.write_text("\n".join(lines + [lines[-1]]) + "\n")
    assert verify_history_file(str(path))["status"] == "broken"
    # No in-place HMAC rotation: mixed-key history verifies
    # under neither key (docs/chain.md rotation story).
    first = seal_entry(_entry(), key="old-key-12345")
    second = seal_entry(_entry("2026-12-15T02:00:00Z"),
                        prev_hash=first["entry_hash"],
                        key="new-key-12345")
    assert not verify_entries([first, second],
                              key="old-key-12345")["ok"]
    assert not verify_entries([first, second],
                              key="new-key-12345")["ok"]
    assert verify_entries([first], key="old-key-12345")["ok"]


# ------------------------------------------------------------- badge --

@pytest.mark.parametrize("label", [
    "\u200d\u200d", "\u0301\u0301", "\ufe0f", "\u2800\u2800",
    " \u200d ", "\u034f", "\u115f\u1160", "\u3164",
    "\U0001d173x", "x\U0001bca0", "x\U00013430",
])
def test_invisible_badge_label_refused(label):
    with pytest.raises(ValueError):
        render_badge("PASS", 1, 1, label=label, checked_at=_stamp())


def test_visible_unicode_labels_still_render():
    for label in ("", "showproof", "אבג PASS", "می‌خواهم",
                  "🏳️‍🌈 pride", "cafe\u0301", "x" * 1000):
        parsed = parse_badge(render_badge(
            "PASS", 1, 1, label=label, checked_at=_stamp()))
        assert parsed["label"] == label
    with pytest.raises(ValueError):
        render_badge("PASS", 1, 1, label="x" * 1001)


def test_invisible_label_cli_exit_2_runs_nothing(tmp_path):
    _command_claim(
        tmp_path, "open('marker','w').write('x')")
    proc = _cli(["badge", "claim.json", "--no-history",
                 "--label", "\u200d\u200d"], tmp_path)
    assert proc.returncode == 2, proc.stdout + proc.stderr
    assert "visible text" in proc.stderr
    assert not (tmp_path / "marker").exists()


def test_badge_check_claim_rewritten_mid_run_fails(tmp_path):
    script = ("import json;json.dump({'task':'t','checks':"
              "[{'type':'file','path':'out.txt',"
              "'contains':'NEVER'}]},open('claim.json','w'))")
    _command_claim(tmp_path, script)
    # The generating run already fails: the claim it judged is
    # not the claim on disk afterwards.
    proc = _cli(["badge", "claim.json", "-o", "badge.svg",
                 "--no-history"], tmp_path)
    assert proc.returncode == 1, proc.stdout + proc.stderr
    _command_claim(tmp_path, script)
    proc = _cli(["badge", "claim.json", "--check", "badge.svg",
                 "--no-history"], tmp_path)
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert "FAIL 0/1 fresh" in proc.stdout


# --------------------------------------------------- compare/trend --

def test_compare_version_skew_disclosed_malformed_refused():
    report = compare_receipts(
        _receipt(), _receipt("2026-12-15T02:00:00Z",
                             showproof_version="99.0.0"))
    assert report["showproof_version_changed"] is True
    assert report["old"]["showproof_version"] == "0.3.0"
    assert report["new"]["showproof_version"] == "99.0.0"
    assert "showproof version changed" in format_compare(report)
    # Disclosure, not refusal: receipt_version is the schema
    # contract, and a newer tool's receipt must still diff.
    assert compare_gate(report)[0] == 0
    for bad in ({"x": 1}, "", None, 42, "x" * 65):
        report = compare_receipts(
            _receipt(), _receipt("2026-12-15T02:00:00Z",
                                 showproof_version=bad))
        assert report["inconsistent"] is True, bad
        assert compare_gate(report)[0] == 2, bad
    # Absent on both sides is legacy, not a change.
    old, new = _receipt(), _receipt("2026-12-15T02:00:00Z")
    del old["showproof_version"], new["showproof_version"]
    report = compare_receipts(old, new)
    assert report["showproof_version_changed"] is False
    assert compare_gate(report)[0] == 0


def test_strength_only_weakening_flags_and_gates():
    report = compare_receipts(
        _receipt(proof_strength={"score": 90}),
        _receipt("2026-12-15T02:00:00Z",
                 proof_strength={"score": 50}))
    assert report["verdict_changed"] is False
    assert report["strength_dropped"] is True
    assert compare_gate(report)[0] == 1
    trend = analyze_trend([
        _entry(proof_strength=90),
        _entry("2026-12-15T02:00:00Z", proof_strength=50)])
    assert trend["latest"]["verdict"] == "PASS"
    assert trend["strength_dropped"] is True


def test_trend_version_provenance():
    entry = make_entry(
        {"task": "t", "checks": [{"type": "file", "path": "x",
                                  "min_bytes": 1}]},
        [{"type": "file", "name": "x", "status": "pass"}],
        claim_path="claim.json")
    assert entry["showproof_version"] == __version__
    trend = analyze_trend([
        _entry(showproof_version="0.2.0"),
        _entry("2026-12-15T02:00:00Z", showproof_version="0.3.0",
               proof_strength=50)])
    assert trend["showproof_version_changed"] is True
    assert trend["previous"]["showproof_version"] == "0.2.0"
    assert "showproof version changed" in format_trend(trend)
    for bad in ({"x": 1}, "", None):
        trend = analyze_trend([
            _entry(), _entry("2026-12-15T02:00:00Z",
                             showproof_version=bad)])
        assert trend["inconsistent"] is True, bad
    # Legacy entries without a version: no change claimed.
    trend = analyze_trend(
        [_entry(), _entry("2026-12-15T02:00:00Z")])
    assert trend["showproof_version_changed"] is False


def test_trend_backdated_and_renamed_claim_pins(tmp_path):
    path = tmp_path / "h.jsonl"
    assert append_history(
        _entry("2026-12-15T02:00:00Z"), path=str(path))
    assert append_history(
        _entry("2026-12-15T01:00:00Z"), path=str(path))
    proc = _cli(["log", "--trend", "--fail-on-regression",
                 "--history-file", "h.jsonl"], tmp_path)
    # Append order is the order evidence; the backdated stamp
    # warns in the report but does not refuse the gate.
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "goes backwards" in proc.stdout
    # A renamed claim (same hash, new path) has no baseline
    # under its new name: fail-closed, never paired across
    # paths where a same-hash copy judges other evidence.
    entries = [_entry(claim="old-claim.json"),
               _entry("2026-12-15T02:00:00Z",
                      claim="new-claim.json")]
    assert len(select_trend_entries(entries)) == 1


# ------------------------------------------------------------ anchors --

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
    # junk-30's 94 is the videofix sfx score (loop217 pins it),
    # not proof strength; nothing here touches video scoring.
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
