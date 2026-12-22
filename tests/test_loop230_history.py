"""History/compare/badge adversarial round 8 (loop230).

Defects proven before fixing -- check-level detail was never
cross-checked against the status word, so the classic hand-edit
gated green everywhere:

- compare + trend/log: a failing check flipped to status "pass"
  while leaving passed=false and failures=["..."] behind diffed
  as a clean PASS (inconsistent False, --fail-on-regression exit
  0), because verdict/count recomputation reads only `status`.
  Same for passed=true over a fail, non-bool passed, and a
  non-list failures.
- compare: a forged score_percent (0 over 1/1, 100 over 0/1) on
  a history-shaped receipt was ignored; trend already flagged it.
- trend/log: a present-but-unreadable check list (checks null,
  non-dict items, container check names) displayed as a clean
  PASS from the counts alone, inconsistent False. An absent list
  stays legacy (diff unavailable, not inconsistent).
- compare load: a claim file with a stray "status": "pass" added
  to its checks loaded as a receipt, and an empty-checks claim
  loaded as a FAIL receipt; claim-spec check fields (path,
  command, ...) with no verdict/checked_at now refuse as a
  claim, while a metadata-stripped receipt (type/name/status
  checks only) still loads and is refused by the gate instead.

Pinned sound: occurrence-swap of same-name checks regresses;
homoglyph rename is removed+added (weakened); empty-checks new
side FAILs the gate; old-future/new-past refuses; encoded
(base64/hex/url/reversed/spaced) env secrets stay out of
compare/trend/log output; depth-99 sealed entry appends, reads
and verifies while depth-100 is refused at append; BOM/CRLF/
corrupt/duplicate-key lines read around and break verification;
badge PASS 0/0 remains the documented caller-word shape.
Anchors exact: demo 98, junk 100, filled templates
91/100/95/91/80/87, raw templates cap 49.
"""
import base64
import json
import os
import re
import sys
import urllib.parse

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
                           "status": "pass", "passed": True,
                           "failures": []}]}
    receipt.update(kw)
    return receipt


def _new(**kw):
    kw.setdefault("checked_at", "2026-01-02T00:00:00Z")
    return _receipt(**kw)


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


@pytest.fixture(autouse=True)
def _no_chain_key(monkeypatch):
    monkeypatch.delenv("SHOWPROOF_CHAIN_KEY", raising=False)
    monkeypatch.delenv("SHOWPROOF_NO_HISTORY", raising=False)


# ------------------------------------------- check detail vs status

@pytest.mark.parametrize("check", [
    {"type": "file", "name": "out", "status": "pass",
     "passed": False, "failures": ["missing"]},
    {"type": "file", "name": "out", "status": "pass",
     "passed": True, "failures": ["missing"]},
    {"type": "file", "name": "out", "status": "pass",
     "passed": "yes"},
    {"type": "file", "name": "out", "status": "pass",
     "failures": "missing"},
])
def test_compare_status_flip_leaving_detail_refused(check):
    report = compare_receipts(_receipt(), _new(checks=[check]))
    assert report["new"]["inconsistent"] is True
    assert report["inconsistent"] is True
    assert compare_gate(report)[0] == 2
    assert "contradicts" in format_compare(report)


def test_compare_passed_true_over_fail_inconsistent():
    new = _new(verdict="FAIL", passed=0, checks=[
        {"type": "file", "name": "out", "status": "fail",
         "passed": True, "failures": []}])
    report = compare_receipts(_receipt(), new)
    assert report["inconsistent"] is True
    assert compare_gate(report)[0] == 2


def test_compare_honest_detail_still_gates_green():
    report = compare_receipts(_receipt(), _new())
    assert report["inconsistent"] is False
    assert compare_gate(report) == (0, None)
    # History-shaped checks (no passed/failures) stay clean too.
    bare = _new(checks=[{"type": "file", "name": "out",
                         "status": "pass"}])
    assert compare_gate(compare_receipts(_receipt(), bare)) == (0, None)


def test_trend_status_flip_leaving_detail_refused(tmp_path, capsys):
    latest = _entry(checked_at="2026-01-02T00:00:00Z", checks=[
        {"type": "file", "name": "out", "status": "pass",
         "passed": False, "failures": ["missing"]}])
    report = analyze_trend([_entry(), latest])
    assert report["inconsistent"] is True
    assert report["latest"]["inconsistent"] is True
    assert "contradicts" in format_trend(report)
    hist = tmp_path / "hist.jsonl"
    hist.write_text(json.dumps(_entry()) + "\n"
                    + json.dumps(latest) + "\n")
    assert cli_main(["log", "--fail-on-regression",
                     "--history-file", str(hist)]) == 2
    capsys.readouterr()
    assert cli_main(["log", "--json",
                     "--history-file", str(hist)]) == 0
    entries = json.loads(capsys.readouterr().out)
    assert entries[-1]["inconsistent"] is True


# ------------------------------------------------- score_percent parity

@pytest.mark.parametrize("score,kw", [
    (0, {}),
    (100, {"verdict": "FAIL", "passed": 0, "checks": [
        {"type": "file", "name": "out", "status": "fail",
         "passed": False, "failures": ["x"]}]}),
    ("100", {}),
    (True, {}),
    (150, {}),
])
def test_compare_forged_score_percent_inconsistent(score, kw):
    report = compare_receipts(_receipt(),
                              _new(score_percent=score, **kw))
    assert report["inconsistent"] is True
    assert compare_gate(report)[0] == 2


def test_compare_honest_score_percent_clean():
    report = compare_receipts(_receipt(),
                              _new(score_percent=100))
    assert report["inconsistent"] is False
    assert compare_gate(report) == (0, None)


# ------------------------------------------- malformed check lists

@pytest.mark.parametrize("checks", [
    None, "nope", [42], [{"type": "file", "name": ["x"],
                          "status": "pass"}],
    [{"type": ["file"], "name": "out", "status": "pass"}],
])
def test_trend_unreadable_check_list_inconsistent(checks):
    latest = _entry(checked_at="2026-01-02T00:00:00Z",
                    checks=checks)
    report = analyze_trend([_entry(), latest])
    assert report["inconsistent"] is True
    assert report["check_diff_available"] is False
    assert report["regressed"] is False
    assert report["weakened"] is False


def test_trend_absent_check_list_is_legacy_not_inconsistent():
    latest = _entry(checked_at="2026-01-02T00:00:00Z")
    del latest["checks"]
    report = analyze_trend([_entry(), latest])
    assert report["inconsistent"] is False
    assert report["check_diff_available"] is False


# ------------------------------------------------- claim as receipt

@pytest.mark.parametrize("obj", [
    {"task": "t", "checks": [{"type": "file", "path": "x",
                              "status": "pass"}]},
    {"task": "t", "checks": [{"type": "command",
                              "command": "make test",
                              "name": "tests", "status": "pass"}]},
    {"task": "t", "checks": []},
])
def test_claim_with_stray_status_refused_as_receipt(tmp_path, obj):
    path = tmp_path / "claim.json"
    path.write_text(json.dumps(obj))
    with pytest.raises(CompareError, match="claim"):
        load_receipt(str(path))


def test_stripped_receipt_still_loads_but_gate_refuses(tmp_path):
    stripped = {"task": "t", "checks": [
        {"type": "file", "name": "out", "status": "pass"}]}
    path = tmp_path / "receipt.json"
    path.write_text(json.dumps(stripped))
    loaded = load_receipt(str(path))
    report = compare_receipts(_receipt(), loaded)
    assert compare_gate(report)[0] == 2  # no stamp/hash: untrusted


# ------------------------------------------------------ pinned sound

def test_occurrence_swap_and_homoglyph_rename():
    old = _receipt(verdict="FAIL", passed=1, total=2, checks=[
        {"type": "file", "name": "x", "status": "pass"},
        {"type": "file", "name": "x", "status": "fail"}])
    new = _new(verdict="FAIL", passed=1, total=2, checks=[
        {"type": "file", "name": "x", "status": "fail"},
        {"type": "file", "name": "x", "status": "pass"}])
    report = compare_receipts(old, new)
    assert report["regressed"] is True
    assert compare_gate(report)[0] == 1
    renamed = _new(checks=[{"type": "file", "name": "оut",
                            "status": "pass"}])
    report = compare_receipts(_receipt(), renamed)
    assert report["weakened"] is True
    assert compare_gate(report)[0] == 1


def test_empty_checks_and_future_old_refuse():
    empty = _new(verdict="FAIL", passed=0, total=0, checks=[])
    assert compare_gate(compare_receipts(_receipt(), empty))[0] == 1
    future_old = _receipt(checked_at="2999-01-01T00:00:00Z")
    report = compare_receipts(future_old, _new())
    assert report["timestamps_out_of_order"] is True
    assert compare_gate(report)[0] == 2


def test_encoded_secrets_out_of_outputs(monkeypatch):
    monkeypatch.setenv("MY_API_KEY", SECRET)
    forms = [SECRET,
             base64.b64encode(SECRET.encode()).decode(),
             SECRET.encode().hex(),
             urllib.parse.quote(SECRET, safe=""),
             SECRET[::-1], " ".join(SECRET)]
    for form in forms:
        old = _receipt(task=f"x {form}", checks=[
            {"type": "file", "name": form, "status": "pass"}])
        new = _new(task=f"x {form}", verdict="FAIL", passed=0,
                   checks=[{"type": "file", "name": "y",
                            "status": "fail"}])
        report = compare_receipts(old, new)
        blob = json.dumps(report) + format_compare(report)
        assert form not in blob
        trend = analyze_trend([
            _entry(task=form, checks=[
                {"type": "file", "name": form, "status": "pass"}]),
            _entry(checked_at="2026-01-02T00:00:00Z", task=form,
                   verdict="FAIL", passed=0, score_percent=0,
                   checks=[{"type": "file", "name": "y",
                            "status": "fail"}])])
        blob = (json.dumps(trend) + format_trend(trend)
                + format_log([_entry(task=form)]))
        assert form not in blob


def test_depth_boundary_append_read_verify(tmp_path):
    def nest(depth):
        value = "leaf"
        for _ in range(depth):
            value = [value]
        return value
    hist = str(tmp_path / "h99.jsonl")
    assert append_history(_entry(extra=nest(99)), path=hist)
    assert len(read_history(path=hist)) == 1
    assert verify_history_file(hist)["status"] == "valid"
    deep = str(tmp_path / "h100.jsonl")
    assert append_history(_entry(extra=nest(100)), path=deep) is None
    assert not os.path.exists(deep)


def test_mixed_corrupt_history_reads_around_and_breaks(tmp_path):
    lines = [json.dumps(_entry(task=f"t{i}")) for i in range(3)]
    raw = (b"\xef\xbb\xbf" + lines[0].encode() + b"\r\n"
           + b"garbage\n" + lines[1].encode() + b"\n\n"
           + b'{"dup":1,"dup":2}\n' + lines[2].encode())
    hist = tmp_path / "mix.jsonl"
    hist.write_bytes(raw)
    assert [e["task"] for e in read_history(path=str(hist))] == \
        ["t0", "t1", "t2"]
    assert [e["task"] for e in
            read_history(path=str(hist), limit=2)] == ["t1", "t2"]
    report = verify_history_file(str(hist))
    assert report["status"] == "broken"
    assert report["corrupt_lines"] == [2, 5]


def test_badge_zero_zero_caller_word():
    assert "PASS 0/0" in render_badge("PASS", 0, 0)
    assert "FAIL 0/0" in render_badge("FAIL", 0, 0)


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
