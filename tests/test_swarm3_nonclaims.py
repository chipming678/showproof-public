"""Non-claims line: every receipt states what it does not prove.

Derived deterministically from claim shape (types present/absent,
fields asserted, strength band, provenance). PASS gets the full
list on CLI verdict, receipt.md, bundle HTML and receipt.json;
FAIL gets the short version.
"""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.report import (  # noqa: E402
    json_report, markdown_receipt, non_claims, summarize,
    terminal_verdict, write_bundle)


def _results(types, status="pass"):
    return [{"type": t, "name": t, "status": status,
             "detail": "ok", "evidence": {}} for t in types]


def _joined(claim, types, status="pass"):
    return "\n".join(
        summarize(claim, _results(types, status))["non_claims"])


def test_weak_file_only_pass_names_its_limits():
    claim = {"task": "x",
             "checks": [{"type": "file", "path": "a.txt"}]}
    text = _joined(claim, ["file"])
    assert "Proof strength is weak" in text
    assert "existence and size do not prove" in text
    assert "No command or live check ran" in text
    assert "only the checks listed" in text


def test_unverified_runner_bounds_named():
    claim = {"task": "y", "checks": [
        {"type": "command", "command": "./run.sh",
         "min_tests_passed": 5}]}
    text = _joined(claim, ["command"])
    assert "without a verified test runner" in text
    assert "do not prove the tests are meaningful" in text


def test_verified_runner_still_not_coverage():
    claim = {"task": "y", "checks": [
        {"type": "command",
         "command": "python3 -m pytest -q",
         "min_tests_passed": 5}]}
    text = _joined(claim, ["command"])
    assert "without a verified test runner" not in text
    assert "do not prove the tests cover the change" in text


def test_url_and_agent_provenance():
    claim = {"task": "y", "agent": "some-bot", "checks": [
        {"type": "url", "url": "https://example.com"}]}
    text = _joined(claim, ["url"])
    assert "responded as checked" in text
    assert "will stay up" in text
    assert "self-declared" in text
    # A live check ran, so the absent-run line must not appear.
    assert "No command or live check ran" not in text


def test_video_score_sfx_speech_not_judged():
    claim = {"task": "v", "checks": [
        {"type": "video-score", "path": "v.mp4",
         "min_score": 50, "profile": "sfx"}]}
    text = _joined(claim, ["video-score"])
    assert "technical quality only" in text
    assert "speech and captions were not judged" in text


def test_video_score_speech_captions_leg():
    claim = {"task": "v", "checks": [
        {"type": "video-score", "path": "v.mp4",
         "min_score": 50}]}
    results = _results(["video-score"])
    results[0]["evidence"] = {"checks": [
        {"name": "captions", "status": "pass"}]}
    text = "\n".join(summarize(claim, results)["non_claims"])
    assert "caption presence/timing" in text
    assert "word-perfect" in text
    # Without a passing captions leg, speech is unjudged.
    text2 = _joined(claim, ["video-score"])
    assert "speech intelligibility" in text2


def test_fixed_from_and_includes_provenance():
    base = [{"type": "file", "path": "a.txt",
             "contains": "hello world"}]
    text = _joined({"task": "t", "fixed_from": "old.json",
                    "checks": base}, ["file"])
    assert "showproof fix" in text
    assert "not independent review" in text
    text = _joined({"task": "t", "includes": ["suite.json"],
                    "checks": base}, ["file"])
    assert "included claim files" in text


def test_fail_gets_short_version():
    claim = {"task": "x",
             "checks": [{"type": "file", "path": "a.txt"}]}
    items = summarize(claim, _results(["file"], "fail"))[
        "non_claims"]
    assert len(items) == 1
    assert "does not prove the work is wrong everywhere" in items[0]
    # Strength gate turning a passing claim FAIL also shortens.
    gated = summarize(claim, _results(["file"]),
                      min_strength=99)["non_claims"]
    assert len(gated) == 1


def test_cap_six_and_closing_survives():
    checks = [
        {"type": "command", "command": "make test",
         "min_tests_passed": 3},
        {"type": "video-score", "path": "v.mp4",
         "min_score": 50, "profile": "sfx"},
        {"type": "audio", "path": "a.wav"},
        {"type": "image", "path": "i.png"},
        {"type": "url", "url": "https://example.com"},
        {"type": "git", "path": "."},
        {"type": "file", "path": "a.txt"},
        {"type": "json", "path": "d.json", "equals": 1},
        {"type": "data", "path": "d.db",
         "query": "select count(*) from t", "equals": 0},
        {"type": "archive", "path": "a.zip"},
    ]
    items = non_claims({"task": "big", "agent": "bot",
                        "checks": checks},
                       _results([c["type"] for c in checks]),
                       {"score": 10}, "PASS")
    assert len(items) <= 6
    assert "only the checks listed" in items[-1]
    assert len(items) == len(set(items))


def test_deterministic():
    claim = {"task": "y", "checks": [
        {"type": "command", "command": "./run.sh",
         "min_tests_passed": 5},
        {"type": "url", "url": "https://example.com"}]}
    first = summarize(claim, _results(["command", "url"]))
    second = summarize(claim, _results(["command", "url"]))
    assert first["non_claims"] == second["non_claims"]


def test_all_emitters_carry_it(tmp_path):
    claim = {"task": "ship it", "checks": [
        {"type": "file", "path": "a.txt"}]}
    results = _results(["file"])
    assert "Does not prove:" in terminal_verdict(claim, results)
    md = markdown_receipt(claim, results)
    assert "**Does not prove:**" in md
    assert "existence and size do not prove" in md
    payload = json.loads(json_report(claim, results))
    assert payload["non_claims"]
    assert any("only the checks listed" in item
               for item in payload["non_claims"])
    bundle = str(tmp_path / "bundle")
    write_bundle(claim, results, bundle)
    page = open(os.path.join(bundle, "index.html")).read()
    assert "Does not prove:" in page
    assert "existence and size do not prove" in page
    receipt_md = open(os.path.join(bundle, "receipt.md")).read()
    assert "**Does not prove:**" in receipt_md
    receipt = json.loads(
        open(os.path.join(bundle, "receipt.json")).read())
    assert receipt["non_claims"] == payload["non_claims"]


def test_fail_emitters_short(tmp_path):
    claim = {"task": "ship it", "checks": [
        {"type": "file", "path": "a.txt"}]}
    results = _results(["file"], "fail")
    term = terminal_verdict(claim, results)
    assert "does not prove the work is wrong everywhere" in term
    assert "Does not prove:" not in term
    md = markdown_receipt(claim, results)
    assert "does not prove the work is wrong everywhere" in md
