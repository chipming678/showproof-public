"""Loop 21 (history/badge/watch/log adversarial round 2).

Attacks: hand-edited PASS/score over failing checks, duplicate-key
and overflow-float history lines, stripped chain fields, a gate
passing on a broken chain, claim weakening with the same check
names, badge output overwriting the evidence it certifies, a
planted default-history symlink, oversize entries forking the
chain, lone surrogates crashing log, and watch losing the final
state when evidence is edited during consecutive runs.
"""
import json
import os
import sys
import time

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof import history as hist_mod  # noqa: E402
from showproof.chain import (  # noqa: E402
    legacy_anchor, seal_entry, verify_entries, verify_history_file)
from showproof.cli import main as cli_main  # noqa: E402
from showproof.history import (  # noqa: E402
    analyze_trend, append_history, format_log, format_trend,
    make_entry, read_history)
from showproof.watch import capture_paths, snapshot, watch  # noqa: E402


def _entry(ts="2026-12-14T01:00:00Z", status="pass", **extra):
    entry = {
        "checked_at": ts, "task": "ship it", "claim": "claim.json",
        "claim_hash": "a" * 64,
        "verdict": "PASS" if status == "pass" else "FAIL",
        "passed": 1 if status == "pass" else 0, "total": 1,
        "score_percent": 100 if status == "pass" else 0,
        "proof_strength": 60,
        "checks": [{"type": "file", "name": "out", "status": status}],
    }
    entry.update(extra)
    return entry


def _write_hist(tmp_path, entries, name="history.jsonl"):
    path = tmp_path / name
    path.write_text("".join(json.dumps(e) + "\n" for e in entries),
                    encoding="utf-8")
    return str(path)


def _claim_file(tmp_path, evidence="out.txt"):
    (tmp_path / evidence).write_text("hello proof evidence\n")
    claim = tmp_path / "claim.json"
    claim.write_text(json.dumps({
        "task": "t",
        "checks": [{"type": "file", "name": "out", "path": evidence,
                    "contains": "hello proof"}]}))
    return str(claim)


# ------------------------------------------------- forged summaries

def test_forged_pass_and_score_over_failing_checks_do_not_display():
    forged = _entry(status="fail", verdict="PASS", passed=1,
                    score_percent=100)
    report = analyze_trend([_entry(), forged])
    assert report["verdicts"] == ["PASS", "FAIL"]
    assert report["scores"] == [100, 0]
    assert report["pass_rate_percent"] == 50
    assert report["inconsistent"] is True
    assert report["regressed"] is True
    assert "FAIL" in format_log([forged])
    assert "PASS" not in format_log([forged])
    assert "contradicts its own check list" in format_trend(report)


def test_pass_zero_of_zero_is_fail_not_proof():
    empty = _entry(verdict="PASS", passed=0, total=0,
                   score_percent=100, checks=[])
    report = analyze_trend([empty])
    assert report["verdicts"] == ["FAIL"]
    assert report["scores"] == [0]
    assert report["inconsistent"] is True


def test_gate_refuses_inconsistent_history(tmp_path, capsys,
                                           monkeypatch):
    monkeypatch.chdir(tmp_path)
    forged = _entry("2026-12-14T02:00:00Z", verdict="FAIL")
    # Checks say pass, recorded verdict says FAIL: inconsistent
    # either direction is hand-edited/torn, gate must not pass.
    path = _write_hist(tmp_path, [_entry(), forged])
    code = cli_main(["log", "--fail-on-regression",
                     "--history-file", path])
    assert code == 2
    assert "contradicts its own check list" in capsys.readouterr().err


def test_duplicate_key_and_overflow_lines_are_corrupt(tmp_path):
    path = tmp_path / "h.jsonl"
    path.write_bytes(
        b'{"verdict":"FAIL","verdict":"PASS","passed":1,"total":1,'
        b'"checks":[{"type":"file","name":"x","status":"pass"}]}\n'
        b'{"verdict":"PASS","x":1e999}\n'
        + (json.dumps(_entry()) + "\n").encode())
    entries = read_history(str(path))
    assert len(entries) == 1  # only the honest line reads back
    json.dumps(entries)  # strict-JSON re-emittable (no Infinity)
    assert "Infinity" not in json.dumps(entries)
    report = verify_history_file(str(path))
    assert report["status"] == "broken"
    assert report["corrupt_count"] == 2


def test_lone_surrogate_task_does_not_crash_log():
    entry = _entry(task="bad\ud800task")
    text = format_log([entry])
    text.encode("utf-8")  # must not raise
    assert "\\ud800" in text
    format_trend(analyze_trend([entry])).encode("utf-8")


def test_backdated_latest_run_is_flagged():
    report = analyze_trend([
        _entry("2026-12-14T02:00:00Z"),
        _entry("2026-12-14T01:00:00Z")])
    assert report["timestamps_out_of_order"] is True
    assert "backwards" in format_trend(report)


# ------------------------------------------------------------ chain

def test_stripped_sig_or_chain_v_is_not_legacy():
    stripped = {"verdict": "PASS", "sig": "0" * 64, "chain_v": 1}
    chained = seal_entry({"verdict": "PASS"}, legacy_anchor(stripped))
    report = verify_entries([stripped, chained])
    assert report["status"] == "broken"
    assert "stripped" in report["reason"]
    only_v = verify_entries([{"verdict": "PASS", "chain_v": 1}])
    assert only_v["status"] == "broken"


def test_bool_chain_v_is_broken():
    sealed = seal_entry({"verdict": "PASS"})
    sealed["chain_v"] = True  # True == 1 must not pass as version 1
    assert verify_entries([sealed])["status"] == "broken"


def test_gate_fails_on_broken_chain(tmp_path, capsys, monkeypatch):
    """Editing the latest FAIL into PASS broke the chain but used
    to flip --fail-on-regression green."""
    monkeypatch.chdir(tmp_path)
    claim = _claim_file(tmp_path)
    assert cli_main(["check", claim]) == 0
    (tmp_path / "out.txt").write_text("gone\n")
    assert cli_main(["check", claim]) == 1
    assert cli_main(["log", "--fail-on-regression"]) == 1
    capsys.readouterr()
    hist = tmp_path / ".showproof" / "history.jsonl"
    lines = [json.loads(l) for l in hist.read_text().splitlines()]
    lines[1].update(verdict="PASS", passed=1, score_percent=100)
    lines[1]["checks"][0]["status"] = "pass"
    hist.write_text("".join(json.dumps(e) + "\n" for e in lines))
    assert cli_main(["log", "--verify-chain"]) == 1
    capsys.readouterr()
    assert cli_main(["log", "--fail-on-regression"]) == 1
    assert "chain is broken" in capsys.readouterr().err


def test_gate_with_key_rejects_unsealed_history(tmp_path, capsys,
                                                monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SHOWPROOF_CHAIN_KEY", "test-key")
    path = _write_hist(tmp_path, [_entry(),
                                  _entry("2026-12-14T02:00:00Z")])
    code = cli_main(["log", "--fail-on-regression",
                     "--history-file", path])
    assert code == 2
    assert "not sealed" in capsys.readouterr().err


# ------------------------------------------- claim weakening / gate

def test_strength_recorded_and_drop_is_weakened():
    entry = make_entry(
        {"task": "t", "checks": [
            {"type": "file", "name": "out", "path": "out.txt",
             "contains": "hello proof"}]},
        [{"type": "file", "name": "out", "status": "pass"}],
        claim_path="claim.json")
    assert isinstance(entry["proof_strength"], int)
    weaker = _entry("2026-12-14T02:00:00Z", claim_hash="b" * 64,
                    proof_strength=25)
    report = analyze_trend([_entry(), weaker])
    assert report["claim_changed"] is True
    assert report["strength_delta"] == -35
    assert report["strength_dropped"] is True
    assert "proof strength dropped" in format_trend(report)


def test_gate_fails_on_strength_drop_same_check_names(
        tmp_path, capsys, monkeypatch):
    monkeypatch.chdir(tmp_path)
    path = _write_hist(tmp_path, [
        _entry(),
        _entry("2026-12-14T02:00:00Z", claim_hash="b" * 64,
               proof_strength=25)])
    assert cli_main(["log", "--fail-on-regression",
                     "--history-file", path]) == 1
    capsys.readouterr()


def test_gate_claim_changed_without_strength_errors(
        tmp_path, capsys, monkeypatch):
    monkeypatch.chdir(tmp_path)
    before, after = _entry(), _entry(
        "2026-12-14T02:00:00Z", claim_hash="b" * 64)
    del before["proof_strength"], after["proof_strength"]
    path = _write_hist(tmp_path, [before, after])
    assert cli_main(["log", "--fail-on-regression",
                     "--history-file", path]) == 2
    assert "weakening cannot" in capsys.readouterr().err
    # Same claim hash, no strength recorded (old history): the
    # diff is like-for-like, gate still works.
    after["claim_hash"] = "a" * 64
    path = _write_hist(tmp_path, [before, after], name="h2.jsonl")
    assert cli_main(["log", "--fail-on-regression",
                     "--history-file", path]) == 0


def test_gate_missing_claim_hash_errors(tmp_path, capsys,
                                        monkeypatch):
    monkeypatch.chdir(tmp_path)
    after = _entry("2026-12-14T02:00:00Z")
    del after["claim_hash"]  # stripped hash hides a claim change
    path = _write_hist(tmp_path, [_entry(), after])
    assert cli_main(["log", "--fail-on-regression",
                     "--history-file", path]) == 2
    assert "no claim hash" in capsys.readouterr().err


def test_rename_check_still_weakened():
    before = _entry()
    after = _entry("2026-12-14T02:00:00Z")
    after["checks"] = [{"type": "file", "name": "renamed",
                        "status": "pass"}]
    report = analyze_trend([before, after])
    assert report["weakened"] is True
    assert report["removed_checks"][0]["name"] == "out"


# ------------------------------------------------------ append safety

def test_default_history_symlink_not_followed(tmp_path, capsys,
                                              monkeypatch):
    monkeypatch.chdir(tmp_path)
    target = tmp_path / "claim.json"
    target.write_text('{"task": "x"}')
    (tmp_path / ".showproof").mkdir()
    os.symlink(target, tmp_path / ".showproof" / "history.jsonl")
    assert append_history({"verdict": "PASS"}) is None
    assert target.read_text() == '{"task": "x"}'
    assert "symlink" in capsys.readouterr().err
    # Explicitly named symlink is the user's own choice: allowed.
    explicit = tmp_path / "elsewhere.jsonl"
    os.symlink(tmp_path / "real.jsonl", explicit)
    assert append_history({"verdict": "PASS"},
                          path=str(explicit)) == str(explicit)


def test_oversize_entry_refused_not_chain_forking(tmp_path, capsys,
                                                  monkeypatch):
    path = str(tmp_path / "h.jsonl")
    assert append_history({"verdict": "FAIL", "n": 1}, path=path)
    monkeypatch.setattr(hist_mod, "MAX_HISTORY_LINE_BYTES", 400)
    assert append_history({"verdict": "PASS", "blob": "x" * 1000},
                          path=path) is None
    assert "exceeds" in capsys.readouterr().err
    monkeypatch.undo()
    assert append_history({"verdict": "PASS", "n": 3}, path=path)
    assert [e["n"] for e in read_history(path)] == [1, 3]
    assert verify_history_file(path)["status"] == "valid"


# -------------------------------------------------------------- badge

def test_badge_never_overwrites_evidence(tmp_path, capsys,
                                         monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SHOWPROOF_NO_HISTORY", "1")
    claim = _claim_file(tmp_path)
    before = (tmp_path / "out.txt").read_text()
    code = cli_main(["badge", claim, "-o", "out.txt"])
    assert code == 2
    assert "must not overwrite evidence" in capsys.readouterr().err
    assert (tmp_path / "out.txt").read_text() == before
    # Settled loop140: a symlink onto the evidence is NOT the same
    # overwrite. Replace-shaped outputs (badge/junit/sarif/bundle
    # receipts) use the no-follow writer: the link entry itself is
    # replaced, the evidence bytes are never touched, exit stays
    # the verdict's -- refusing only protected-target links would
    # contradict loop56 (link onto README replaced, exit 0),
    # loop132 (link onto claim/bundle replaced) and the MCP guard.
    # The destroyed link is not silent, though: it warns.
    os.symlink(tmp_path / "out.txt", tmp_path / "badge.svg")
    assert cli_main(["badge", claim, "-o", "badge.svg"]) == 0
    assert "was a symlink" in capsys.readouterr().err
    assert (tmp_path / "out.txt").read_text() == before
    assert not os.path.islink(tmp_path / "badge.svg")
    assert "<svg" in (tmp_path / "badge.svg").read_text()
    # A fresh badge path still works.
    assert cli_main(["badge", claim, "-o", "real-badge.svg"]) == 0
    assert "<svg" in (tmp_path / "real-badge.svg").read_text()


# -------------------------------------------------------------- watch

def test_watch_external_edits_during_consecutive_runs_not_lost(
        tmp_path):
    """Edit during run 1 and again during run 2: the final state
    must be verified, not suppressed as 'self-rewriting'."""
    claim = tmp_path / "claim.json"
    claim.write_text("{}")
    evidence = tmp_path / "ev.txt"
    evidence.write_text("v0")
    state = {"runs": 0, "sleeps": 0}
    emitted = []

    def run_once(_path):
        before = snapshot([str(claim), str(evidence)])
        state["runs"] += 1
        content = evidence.read_text()
        if state["runs"] in (1, 2):
            time.sleep(0.01)
            evidence.write_text(f"v{state['runs']}-edited-longer")
        status = "pass" if content in ("v0", "v1-edited-longer") \
            else "fail"
        return ({"task": content},
                [{"type": "file", "name": "ev", "status": status}],
                [str(claim), str(evidence)],
                f"run{state['runs']} {content} {status}",
                before, [])  # no capture paths: nothing suppressible

    def sleep(_interval):
        state["sleeps"] += 1
        if state["sleeps"] > 30:
            raise KeyboardInterrupt

    watch(str(claim), interval=0.05, run_once=run_once, sleep=sleep,
          emit=lambda t, c, r: emitted.append(t), max_runs=3,
          settle_polls=0)
    assert state["runs"] == 3
    assert emitted[-1] == "run3 v2-edited-longer fail"


def test_watch_named_capture_path_still_suppressed(tmp_path):
    claim = tmp_path / "claim.json"
    claim.write_text("{}")
    shot = tmp_path / "shot.png"
    shot.write_text("frame0")
    state = {"runs": 0, "sleeps": 0}

    def run_once(_path):
        before = snapshot([str(claim), str(shot)])
        state["runs"] += 1
        shot.write_text(f"frame{state['runs']}-captured")
        return ({"task": "t"}, [{"type": "screenshot", "name": "s",
                                 "status": "pass"}],
                [str(claim), str(shot)], "PASS", before, [str(shot)])

    def sleep(_interval):
        state["sleeps"] += 1
        if state["sleeps"] > 8:
            raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        watch(str(claim), interval=0.05, run_once=run_once,
              sleep=sleep, emit=lambda *a: None, settle_polls=0)
    assert state["runs"] == 1  # capture never retriggers itself


def test_capture_paths_only_screenshot_url_plus_path(tmp_path):
    class Claim:
        base_dir = str(tmp_path)
        checks = [
            {"type": "screenshot", "url": "http://x", "path": "a.png"},
            {"type": "screenshot", "path": "b.png"},       # existing
            {"type": "screenshot", "url": "http://x"},     # bundle
            {"type": "file", "path": "c.txt"},
        ]
    assert capture_paths(Claim()) == [str(tmp_path / "a.png")]


def test_watch_settle_polls_capped():
    with pytest.raises(ValueError):
        watch("claim.json", run_once=lambda p: None,
              settle_polls=10 ** 9)
