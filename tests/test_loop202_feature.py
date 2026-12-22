"""Feature round 8 (loop202): `watch --min-strength N` parity.

Watch was the only verdict command without the proof-strength
gate: check/verify-dir/lint/fix/badge all FAIL a weak PASS, but
watch printed PASS for the whole editing session. Now the gate
applies to every watch re-run's rendered verdict and its history
record; watching still continues and Ctrl-C still exits 0 (a
FAIL verdict never exits watch). The gate is operator-set only.
"""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import pytest

from showproof import cli
from showproof.strength import proof_strength

WEAK = {"task": "made the file",
        "checks": [{"type": "file", "path": "out.txt"}]}


def _setup(tmp_path, claim=None):
    (tmp_path / "out.txt").write_text(
        "# hello world, real content\nvalue = 1\n")
    path = tmp_path / "claim.json"
    path.write_text(json.dumps(claim or WEAK))
    return str(path)


def _run_watch(monkeypatch, capsys, tmp_path, claim_path, *extra,
               runs=1, between=None):
    """Drive cmd_watch with a fake loop: run_once+emit `runs` times
    (calling between(i) after each but the last), then Ctrl-C."""
    import showproof.watch as watch_mod

    def fake_watch(path, interval=None, run_once=None, emit=None):
        for i in range(runs):
            claim_dict, results, _paths, render, *_ = run_once(path)
            emit(render, claim_dict, results)
            if between is not None and i < runs - 1:
                between(i)
        raise KeyboardInterrupt

    monkeypatch.setattr(watch_mod, "watch", fake_watch)
    monkeypatch.chdir(tmp_path)
    rc = cli.main(["watch", claim_path, "--interval", "0.2",
                   "--history-file", str(tmp_path / "hist.jsonl"),
                   *extra])
    return rc, capsys.readouterr().out


def _history(tmp_path):
    text = (tmp_path / "hist.jsonl").read_text().strip()
    return [json.loads(line) for line in text.splitlines() if line]


def test_weak_claim_is_actually_weak():
    assert proof_strength(WEAK)["score"] < 75


def test_watch_gate_fails_weak_pass_and_records_history(
        tmp_path, monkeypatch, capsys):
    rc, out = _run_watch(monkeypatch, capsys, tmp_path,
                         _setup(tmp_path), "--min-strength", "75")
    # Ctrl-C exit 0 even though the verdict is FAIL: watch never
    # exits on a verdict, gate included.
    assert rc == 0
    assert "--min-strength 75 gate" in out  # banner names the bar
    assert "Verdict: FAIL (1/1 checks passed" in out
    assert "strength gate" in out.lower()
    assert "too weak for the gate" in out
    (entry,) = _history(tmp_path)
    assert entry["source"] == "watch"
    assert entry["verdict"] == "FAIL"
    assert entry["passed"] == entry["total"] == 1
    assert entry["strength_gate"]["min_strength"] == 75
    assert entry["strength_gate"]["passed"] is False


def test_watch_without_gate_unchanged(tmp_path, monkeypatch, capsys):
    rc, out = _run_watch(monkeypatch, capsys, tmp_path,
                         _setup(tmp_path))
    assert rc == 0
    assert "Verdict: PASS (1/1 checks passed" in out
    assert "strength gate" not in out.lower()
    (entry,) = _history(tmp_path)
    assert entry["verdict"] == "PASS"
    assert "strength_gate" not in entry


def test_watch_gate_boundary_equal_passes_one_more_fails(
        tmp_path, monkeypatch, capsys):
    score = proof_strength(WEAK)["score"]
    assert 0 < score < 100
    rc, out = _run_watch(monkeypatch, capsys, tmp_path,
                         _setup(tmp_path),
                         "--min-strength", str(score))
    assert rc == 0 and "Verdict: PASS" in out
    rc, out = _run_watch(monkeypatch, capsys, tmp_path,
                         _setup(tmp_path),
                         "--min-strength", str(score + 1))
    assert rc == 0 and "Verdict: FAIL" in out


def test_watch_gate_zero_never_fails(tmp_path, monkeypatch, capsys):
    rc, out = _run_watch(monkeypatch, capsys, tmp_path,
                         _setup(tmp_path), "--min-strength", "0")
    assert rc == 0 and "Verdict: PASS" in out
    (entry,) = _history(tmp_path)
    assert entry["strength_gate"]["passed"] is True


def test_watch_gate_plus_safe_mode_both_fail(tmp_path, monkeypatch,
                                            capsys):
    claim = {"task": "ran it", "checks": [
        {"type": "command", "command": "true"}]}
    rc, out = _run_watch(monkeypatch, capsys, tmp_path,
                         _setup(tmp_path, claim),
                         "--no-commands", "--min-strength", "75")
    assert rc == 0
    assert "Verdict: FAIL" in out
    assert "blocked by --no-commands" in out
    assert "strength gate" in out.lower()
    (entry,) = _history(tmp_path)
    assert entry["verdict"] == "FAIL"
    assert entry["strength_gate"]["passed"] is False


def test_watch_gate_flips_when_claim_strengthened(
        tmp_path, monkeypatch, capsys):
    # Strengthening the claim mid-watch flips FAIL(gate) -> PASS on
    # the next run; the claim edit is what reprints the verdict.
    claim_path = _setup(tmp_path)
    strong = {"task": "made the file", "max_age_seconds": 3600,
              "checks": [
                  {"type": "file", "path": "out.txt",
                   "contains": "hello world, real content",
                   "min_bytes": 10, "max_age_seconds": 3600},
                  {"type": "text", "path": "out.txt",
                   "contains": ["hello", "real content"],
                   "min_length": 10},
                  {"type": "command",
                   "command": "python3 -m py_compile out.txt",
                   "expect_exit": 0}]}
    # Gate at the strengthened claim's exact score: the weak
    # claim (score 9) FAILs it, the strengthened one PASSes.
    gate = proof_strength(strong)["score"]
    assert gate > proof_strength(WEAK)["score"]

    def strengthen(_i):
        with open(claim_path, "w") as fh:
            json.dump(strong, fh)

    rc, out = _run_watch(monkeypatch, capsys, tmp_path, claim_path,
                         "--min-strength", str(gate),
                         runs=2, between=strengthen)
    assert rc == 0
    assert out.index("Verdict: FAIL") < out.index("Verdict: PASS")
    entries = _history(tmp_path)
    assert [e["verdict"] for e in entries] == ["FAIL", "PASS"]
    assert entries[1]["strength_gate"]["passed"] is True


@pytest.mark.parametrize("bad", ["101", "-1", "75.5", " 75", "+75",
                                 "7_5", "abc", ""])
def test_watch_gate_bad_value_is_usage_error(tmp_path, bad):
    claim_path = _setup(tmp_path)
    with pytest.raises(SystemExit) as exc:
        cli.main(["watch", claim_path, "--min-strength", bad])
    assert exc.value.code == 2


def test_claim_cannot_set_its_own_watch_gate(tmp_path, monkeypatch,
                                             capsys):
    # A claim-supplied min_strength is not a field: the claim is
    # rejected, never silently honoured as a lowered bar.
    claim = dict(WEAK, min_strength=0)
    claim_path = _setup(tmp_path, claim)
    import showproof.watch as watch_mod

    def fake_watch(path, interval=None, run_once=None, emit=None):
        with pytest.raises(Exception):
            run_once(path)
        raise KeyboardInterrupt

    monkeypatch.setattr(watch_mod, "watch", fake_watch)
    monkeypatch.chdir(tmp_path)
    rc = cli.main(["watch", claim_path, "--min-strength", "75",
                   "--no-history"])
    assert rc == 0  # Ctrl-C; the run itself errored, no PASS shown
    assert "Verdict: PASS" not in capsys.readouterr().out


def test_watch_help_and_completions_carry_the_flag(capsys):
    with pytest.raises(SystemExit) as exc:
        cli.main(["watch", "--help"])
    assert exc.value.code == 0
    out = capsys.readouterr().out
    assert "--min-strength" in out
    assert "watch claim.json --min-strength 75" in out
    # Completions are generated from the parser: the flag follows.
    assert cli.main(["completions", "bash"]) == 0
    assert "--min-strength" in capsys.readouterr().out


def test_min_strength_command_set_includes_watch():
    parser = cli.build_parser()
    subs = next(a for a in parser._actions
                if getattr(a, "choices", None))
    have = {name for name, sub in subs.choices.items()
            if any("--min-strength" in act.option_strings
                   for act in sub._actions)}
    assert have == {"check", "prove", "verify-dir", "lint",
                    "fix", "badge",
                    "watch"}
