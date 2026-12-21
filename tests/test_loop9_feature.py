"""Loop cycle 9: tamper-evident hash chain over verdict history.

History was a plain JSONL an agent (or anyone) could quietly edit:
FAIL -> PASS, delete the bad run, reorder. Now every appended entry
is sealed (prev_hash/entry_hash, optional HMAC sig via
SHOWPROOF_CHAIN_KEY) and `showproof log --verify-chain` is the gate:
exit 0 valid, 1 broken, 2 nothing sealed to verify (no vacuous pass).

Invariants pinned here, including the honest limits:
- edit / delete-middle / insert / reorder / front-truncate break it;
- legacy (pre-chain) entries are a counted prefix, the last one is
  anchored, earlier ones are NOT protected (asserted, not hidden);
- tail truncation and whole-file re-sealing still verify without an
  external anchor -- but the head hash changes, and with a signing
  key a re-sealed forgery fails;
- signed history verified without/with the wrong key, and unsigned
  entries under a set key (downgrade), are broken, never skipped;
- corrupt/duplicate-key/NaN lines break file verification even
  though `log` reading skips them;
- concurrent appends do not fork the chain (flock around head read).

Run: pytest tests/test_loop9_feature.py
"""
import json
import os
import sys
import threading

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import showproof
from showproof.chain import (GENESIS_HASH, format_chain_report,
                             seal_entry, verify_entries,
                             verify_history_file)
from showproof.cli import main as cli_main
from showproof.history import append_history, read_history, record


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    monkeypatch.delenv("SHOWPROOF_CHAIN_KEY", raising=False)
    monkeypatch.delenv("SHOWPROOF_NO_HISTORY", raising=False)


def _entry(verdict="PASS", passed=2, task="ship it"):
    return {"checked_at": "2026-12-14T00:00:00Z", "task": task,
            "claim": "claim.json", "claim_hash": "a" * 64,
            "verdict": verdict, "passed": passed, "total": 2,
            "score_percent": 50 * passed, "source": "check",
            "checks": [{"type": "file", "name": "out", "status": "pass"}]}


def _seed(path, verdicts=("FAIL", "PASS", "PASS")):
    for i, verdict in enumerate(verdicts):
        assert append_history(_entry(verdict, passed=i),
                              path=str(path)) == str(path)
    return read_history(path=str(path))


def _rewrite(path, entries):
    path.write_text("".join(json.dumps(e) + "\n" for e in entries))


# ---------------------------------------------------------------- sealing

def test_append_seals_genesis_and_links(tmp_path):
    path = tmp_path / "history.jsonl"
    entries = _seed(path)
    assert entries[0]["prev_hash"] == GENESIS_HASH
    assert entries[0]["chain_v"] == 1
    assert entries[1]["prev_hash"] == entries[0]["entry_hash"]
    assert entries[2]["prev_hash"] == entries[1]["entry_hash"]
    assert "sig" not in entries[0]  # unsigned without a key
    report = verify_history_file(str(path))
    assert report["ok"] and report["status"] == "valid"
    assert report["chained"] == 3 and report["legacy_prefix"] == 0
    assert report["head_hash"] == entries[-1]["entry_hash"]
    assert "VALID" in format_chain_report(report)


def test_caller_chain_fields_are_resealed_not_trusted(tmp_path):
    path = tmp_path / "history.jsonl"
    forged = {**_entry(), "prev_hash": "f" * 64,
              "entry_hash": "e" * 64, "sig": "d" * 64, "chain_v": 99}
    append_history(forged, path=str(path))
    (stored,) = read_history(path=str(path))
    assert stored["prev_hash"] == GENESIS_HASH
    assert stored["entry_hash"] != "e" * 64
    assert "sig" not in stored and stored["chain_v"] == 1
    assert verify_history_file(str(path))["ok"]
    # The caller's dict is not mutated by sealing.
    assert forged["entry_hash"] == "e" * 64


def test_record_seals_real_verdicts(tmp_path):
    path = tmp_path / "history.jsonl"
    claim = {"task": "t", "checks": [{"type": "file", "path": "x"}]}
    results = [{"type": "file", "name": "x", "status": "pass"}]
    assert record(claim, results, claim_path="c.json",
                  path=str(path)) == str(path)
    assert verify_history_file(str(path))["ok"]


def test_unsealable_entries_warn_and_write_nothing(tmp_path):
    path = tmp_path / "history.jsonl"
    assert append_history({"passed": float("nan")},
                          path=str(path)) is None
    assert append_history({"passed": float("inf")},
                          path=str(path)) is None
    assert not path.exists()


# ---------------------------------------------------------------- tampering

def test_editing_fail_into_pass_breaks_chain(tmp_path):
    path = tmp_path / "history.jsonl"
    entries = _seed(path)
    entries[0]["verdict"] = "PASS"
    entries[0]["passed"] = 2
    _rewrite(path, entries)
    report = verify_history_file(str(path))
    assert not report["ok"] and report["status"] == "broken"
    assert report["first_bad_index"] == 0
    assert "edited" in report["reason"]


def test_deleting_middle_entry_breaks_chain(tmp_path):
    path = tmp_path / "history.jsonl"
    entries = _seed(path)
    _rewrite(path, [entries[0], entries[2]])
    report = verify_history_file(str(path))
    assert report["status"] == "broken"
    assert report["first_bad_index"] == 1


def test_reordering_breaks_chain(tmp_path):
    path = tmp_path / "history.jsonl"
    entries = _seed(path)
    _rewrite(path, [entries[0], entries[2], entries[1]])
    assert verify_history_file(str(path))["status"] == "broken"


def test_front_truncation_breaks_chain(tmp_path):
    path = tmp_path / "history.jsonl"
    entries = _seed(path)
    _rewrite(path, entries[1:])  # hide the FAIL at the front
    report = verify_history_file(str(path))
    assert report["status"] == "broken"
    assert report["first_bad_index"] == 0


def test_inserted_unsealed_entry_breaks_chain(tmp_path):
    path = tmp_path / "history.jsonl"
    entries = _seed(path)
    _rewrite(path, [entries[0], _entry(), entries[1], entries[2]])
    report = verify_history_file(str(path))
    assert report["status"] == "broken"
    assert "no chain fields" in report["reason"]


def test_inserted_self_sealed_entry_breaks_chain(tmp_path):
    path = tmp_path / "history.jsonl"
    entries = _seed(path)
    forged = seal_entry(_entry(), prev_hash=entries[0]["entry_hash"])
    _rewrite(path, [entries[0], forged, entries[1], entries[2]])
    # The forgery itself is well-formed; the next real entry's
    # prev_hash no longer matches, which is where it breaks.
    report = verify_history_file(str(path))
    assert report["status"] == "broken"
    assert report["first_bad_index"] == 2


def test_appending_after_tamper_does_not_heal_it(tmp_path):
    path = tmp_path / "history.jsonl"
    entries = _seed(path)
    entries[1]["verdict"] = "PASS"
    entries[1]["passed"] = 2
    _rewrite(path, entries)
    append_history(_entry(), path=str(path))
    report = verify_history_file(str(path))
    assert report["status"] == "broken"
    assert report["first_bad_index"] == 1  # original break, still first


def test_tail_truncation_verifies_but_head_changes(tmp_path):
    # Honest limit: deleting the newest entries leaves a valid
    # shorter chain. The defence is anchoring head_hash externally,
    # so pin that the head at least moves.
    path = tmp_path / "history.jsonl"
    entries = _seed(path)
    head_before = verify_history_file(str(path))["head_hash"]
    _rewrite(path, entries[:2])
    report = verify_history_file(str(path))
    assert report["ok"] and report["head_hash"] != head_before


def test_whole_file_reseal_verifies_unsigned_but_head_changes(tmp_path):
    # Honest limit without a key/anchor: rewriting every entry and
    # re-sealing produces a valid chain with a different head.
    path = tmp_path / "history.jsonl"
    entries = _seed(path)
    head_before = verify_history_file(str(path))["head_hash"]
    prev, forged = GENESIS_HASH, []
    for entry in entries:
        entry = {**entry, "verdict": "PASS", "passed": 2}
        sealed = seal_entry(entry, prev_hash=prev)
        forged.append(sealed)
        prev = sealed["entry_hash"]
    _rewrite(path, forged)
    report = verify_history_file(str(path))
    assert report["ok"] and report["head_hash"] != head_before


# ---------------------------------------------------------------- legacy

def test_legacy_prefix_is_counted_and_last_entry_anchored(tmp_path):
    path = tmp_path / "history.jsonl"
    legacy = [_entry("FAIL", passed=0), _entry("FAIL", passed=1)]
    _rewrite(path, legacy)
    append_history(_entry(), path=str(path))
    report = verify_history_file(str(path))
    assert report["ok"] and report["legacy_prefix"] == 2
    assert report["chained"] == 1
    assert "legacy" in format_chain_report(report)
    # Editing the last legacy entry breaks the anchor.
    entries = read_history(path=str(path))
    entries[1]["verdict"] = "PASS"
    _rewrite(path, entries)
    assert verify_history_file(str(path))["status"] == "broken"


def test_earlier_legacy_entries_are_unprotected_and_said_so(tmp_path):
    # Pinned limit: only the last legacy entry is anchored.
    path = tmp_path / "history.jsonl"
    _rewrite(path, [_entry("FAIL", passed=0), _entry("FAIL", passed=1)])
    append_history(_entry(), path=str(path))
    entries = read_history(path=str(path))
    entries[0]["verdict"] = "PASS"
    _rewrite(path, entries)
    report = verify_history_file(str(path))
    assert report["ok"] and report["legacy_prefix"] == 2


def test_all_legacy_and_empty_never_verify_ok(tmp_path):
    path = tmp_path / "history.jsonl"
    _rewrite(path, [_entry(), _entry()])
    report = verify_history_file(str(path))
    assert not report["ok"] and report["status"] == "unchained"
    assert verify_history_file(str(tmp_path / "missing.jsonl"))[
        "status"] == "empty"
    path.write_text("")
    assert verify_history_file(str(path))["status"] == "empty"
    assert verify_entries([])["status"] == "empty"
    assert verify_entries(None)["status"] == "empty"


# ---------------------------------------------------------------- corrupt

@pytest.mark.parametrize("bad_line", [
    "not json at all",
    '{"verdict": "PASS", "verdict": "FAIL"}',   # duplicate key
    '{"passed": NaN}',                          # non-JSON constant
    '["a", "list", "is", "not", "an", "entry"]',
    '{"passed": ' + "9" * 5000 + "}",           # huge int
])
def test_corrupt_line_breaks_file_verification(tmp_path, bad_line):
    path = tmp_path / "history.jsonl"
    _seed(path, verdicts=("PASS", "PASS"))
    lines = path.read_text().splitlines()
    path.write_text("\n".join([lines[0], bad_line, lines[1]]) + "\n")
    report = verify_history_file(str(path))
    assert report["status"] == "broken"
    assert report["corrupt_lines"] == [2]
    # ...while plain log reading stays readable (skips the line, or
    # last-wins parses the duplicate-key one -- either way no crash).
    assert len(read_history(path=str(path))) >= 2


# ---------------------------------------------------------------- signing

def test_signed_history_round_trip(tmp_path, monkeypatch):
    monkeypatch.setenv("SHOWPROOF_CHAIN_KEY", "correct horse")
    path = tmp_path / "history.jsonl"
    entries = _seed(path)
    assert all("sig" in e for e in entries)
    assert "correct horse" not in path.read_text()  # key never stored
    report = verify_history_file(str(path), key="correct horse")
    assert report["ok"] and report["signed"] == 3
    assert "3 signed" in format_chain_report(report)


def test_signed_history_without_or_wrong_key_is_broken(tmp_path,
                                                        monkeypatch):
    monkeypatch.setenv("SHOWPROOF_CHAIN_KEY", "correct horse")
    path = tmp_path / "history.jsonl"
    _seed(path)
    assert verify_history_file(str(path))["status"] == "broken"
    assert verify_history_file(str(path), key="wrong")[
        "status"] == "broken"


def test_unsigned_history_under_a_key_is_a_downgrade(tmp_path):
    path = tmp_path / "history.jsonl"
    _seed(path)  # no key set while appending
    report = verify_history_file(str(path), key="correct horse")
    assert report["status"] == "broken"
    assert "unsigned" in report["reason"]


def test_resealed_forgery_fails_under_signing_key(tmp_path, monkeypatch):
    monkeypatch.setenv("SHOWPROOF_CHAIN_KEY", "correct horse")
    path = tmp_path / "history.jsonl"
    entries = _seed(path)
    prev, forged = GENESIS_HASH, []
    for entry in entries:  # attacker rewrites FAIL -> PASS, re-seals
        sealed = seal_entry({**entry, "verdict": "PASS", "passed": 2},
                            prev_hash=prev)  # ...but has no key
        forged.append(sealed)
        prev = sealed["entry_hash"]
    _rewrite(path, forged)
    assert verify_history_file(str(path), key="correct horse")[
        "status"] == "broken"
    # Forging sig fields with a guessed key fails too.
    prev, forged = GENESIS_HASH, []
    for entry in entries:
        sealed = seal_entry({**entry, "verdict": "PASS", "passed": 2},
                            prev_hash=prev, key="guessed")
        forged.append(sealed)
        prev = sealed["entry_hash"]
    _rewrite(path, forged)
    assert verify_history_file(str(path), key="correct horse")[
        "status"] == "broken"


def test_empty_key_env_means_unsigned(tmp_path, monkeypatch):
    monkeypatch.setenv("SHOWPROOF_CHAIN_KEY", "")
    path = tmp_path / "history.jsonl"
    entries = _seed(path, verdicts=("PASS",))
    assert "sig" not in entries[0]
    assert verify_history_file(str(path))["ok"]


# ---------------------------------------------------------------- pure API

def test_verify_entries_rejects_malformed_shapes():
    good = seal_entry(_entry())
    assert verify_entries([good])["ok"]
    assert verify_entries(["nope"])["status"] == "broken"
    assert verify_entries([{**good, "chain_v": 2}])["status"] == "broken"
    assert verify_entries([{**good, "entry_hash": "xyz"}])[
        "status"] == "broken"
    assert verify_entries([{**good, "prev_hash": "f" * 64}])[
        "status"] == "broken"
    with pytest.raises(TypeError):
        seal_entry(["not", "a", "dict"])
    with pytest.raises(TypeError):
        verify_entries([good], key=12345)


def test_public_api_exports():
    assert showproof.verify_history_file is verify_history_file
    assert showproof.verify_entries is verify_entries
    assert showproof.seal_entry is seal_entry
    assert showproof.format_chain_report is format_chain_report


def test_concurrent_appends_do_not_fork_the_chain(tmp_path):
    path = tmp_path / "history.jsonl"
    errors = []

    def worker(n):
        try:
            for i in range(5):
                append_history(_entry(task=f"w{n}-{i}"), path=str(path))
        except Exception as exc:  # noqa: BLE001 - reported below
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(n,))
               for n in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors
    report = verify_history_file(str(path))
    assert report["ok"], report
    assert report["chained"] == 40


# ---------------------------------------------------------------- CLI

def _cli_claim(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "out.txt").write_text("real output, not a stub\n")
    claim = {"task": "write out.txt", "checks": [
        {"type": "file", "name": "out exists", "path": "out.txt",
         "min_bytes": 5, "contains": "real output"}]}
    (tmp_path / "claim.json").write_text(json.dumps(claim))


def test_cli_check_then_verify_chain(tmp_path, monkeypatch, capsys):
    _cli_claim(tmp_path, monkeypatch)
    assert cli_main(["check", "claim.json"]) == 0
    capsys.readouterr()
    assert cli_main(["log", "--verify-chain"]) == 0
    out = capsys.readouterr().out
    assert "VALID" in out and "1 chained entry" in out
    assert cli_main(["log", "--verify-chain", "--json"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["ok"] and report["head_hash"]


def test_cli_verify_chain_tampered_exits_1(tmp_path, monkeypatch, capsys):
    _cli_claim(tmp_path, monkeypatch)
    assert cli_main(["check", "claim.json"]) == 0
    history = tmp_path / ".showproof" / "history.jsonl"
    entry = json.loads(history.read_text())
    entry["task"] = "something grander than what was checked"
    history.write_text(json.dumps(entry) + "\n")
    capsys.readouterr()
    assert cli_main(["log", "--verify-chain"]) == 1
    assert "BROKEN" in capsys.readouterr().out


def test_cli_verify_chain_nothing_sealed_exits_2(tmp_path, monkeypatch,
                                                 capsys):
    monkeypatch.chdir(tmp_path)
    assert cli_main(["log", "--verify-chain"]) == 2  # no history yet
    assert "NOTHING TO VERIFY" in capsys.readouterr().out
    legacy = tmp_path / "legacy.jsonl"
    _rewrite(legacy, [_entry(), _entry()])
    assert cli_main(["log", "--verify-chain",
                     "--history-file", str(legacy)]) == 2
    assert "UNCHAINED" in capsys.readouterr().out
    assert cli_main(["log", "--verify-chain", "--history-file",
                     str(tmp_path / "missing.jsonl")]) == 2


def test_cli_verify_chain_rejects_filters(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    for extra in (["--trend"], ["--fail-on-regression"],
                  ["--claim", "claim.json"]):
        assert cli_main(["log", "--verify-chain", *extra]) == 2
        assert "cannot combine" in capsys.readouterr().err


def test_cli_verify_chain_signed_needs_key(tmp_path, monkeypatch, capsys):
    _cli_claim(tmp_path, monkeypatch)
    monkeypatch.setenv("SHOWPROOF_CHAIN_KEY", "correct horse")
    assert cli_main(["check", "claim.json"]) == 0
    capsys.readouterr()
    assert cli_main(["log", "--verify-chain"]) == 0
    capsys.readouterr()
    monkeypatch.delenv("SHOWPROOF_CHAIN_KEY")
    assert cli_main(["log", "--verify-chain"]) == 1
    assert "BROKEN" in capsys.readouterr().out


def test_completions_include_verify_chain(capsys):
    assert cli_main(["completions", "bash"]) == 0
    assert "--verify-chain" in capsys.readouterr().out
