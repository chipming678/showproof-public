"""Loop-212 settle: MCP null pins + report echo bounds.

1. Stale pins settled test-wrong: explicit null for any MCP
argument is refused by the uniform null rule ("argument(s) must
not be null: ...; omit optional arguments instead", documented
in docs/integrations.md and pinned for every tool in loop-192),
which fires before the per-field boolean check. The loop-5
no_commands parametrizations expected the boolean message for
None; they now expect the null message. Refusal stays strict:
nothing runs either way.

2. Uncapped evidence strings: claim load caps metadata/name but
deliberately not path/command/url/needle (they are judged in
full; claim_hash covers the real claim). The echo was the bug:
one 200KB string rode into the generated name, detail, and
several evidence fields (~800KB receipt, doubled over MCP).
The bound therefore lives at the report choke points --
summarize() for fresh verdicts, _scrub_untrusted_obj() for
forged/old receipts and history entries re-emitted by
compare/log/trend (which never passed claim load), plus the
fix/explain/lint returns and the MCP wire -- at 4096 chars per
string with a marker carrying the exact length and a sha256
prefix, so distinct long values stay distinct and small
output is byte-identical.
"""
import hashlib
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof import mcp, report  # noqa: E402
from showproof.claim import parse_claim  # noqa: E402
from showproof.cli import _normalize  # noqa: E402

BIG = "A" * 200_000
CAP = report.MAX_ECHO_CHARS


def _marker(text):
    digest = hashlib.sha256(text.encode()).hexdigest()[:16]
    return (f" … [truncated, {len(text)} chars total, "
            f"sha256:{digest}]")


def _big_claim():
    return {"task": "t", "checks": [
        {"type": "file", "path": "a" * 200_000,
         "contains": "n" * 200_000},
        {"type": "command", "command": "echo " + "b" * 200_000},
        {"type": "screenshot",
         "url": "https://example.com/" + "c" * 200_000},
    ]}


def _big_results():
    return [{"type": "file", "name": f"file {BIG}",
             "status": "fail",
             "detail": f"missing {BIG} needle {BIG}",
             "evidence": {"path": BIG, "command": BIG,
                          "url": f"https://x/{BIG}",
                          "needle": BIG, "contains": BIG}}]


# ------------------------------------------------------- null rule

def test_null_no_commands_names_the_null_rule(tmp_path):
    marker = tmp_path / "PWNED"
    claim_path = tmp_path / "claim.json"
    claim_path.write_text(json.dumps({"task": "x", "checks": [
        {"type": "command", "command": f"touch {marker}"}]}))
    for name, args in (
            ("showproof_check",
             {"claim": {"task": "x", "checks": [
                 {"type": "command",
                  "command": f"touch {marker}"}]},
              "no_commands": None}),
            ("showproof_fix",
             {"claim_path": str(claim_path),
              "no_commands": None})):
        with pytest.raises(ValueError) as excinfo:
            mcp._call(name, args)
        assert str(excinfo.value) == (
            "argument(s) must not be null: no_commands; "
            "omit optional arguments instead")
    assert not marker.exists()
    # Non-null mistypes still name the boolean rule.
    with pytest.raises(ValueError,
                       match="no_commands must be a boolean"):
        mcp._call("showproof_check",
                  {"claim": {"task": "x", "checks": [
                      {"type": "file", "path": "README.md"}]},
                   "no_commands": "false"})


# ------------------------------------------------------ bound unit

def test_bound_echo_marker_accounting_and_identity():
    assert CAP == 4096
    exact = "z" * CAP
    assert report._bound_echo(exact) is exact
    over = "z" * (CAP + 1)
    bounded = report._bound_echo(over)
    assert bounded == exact + _marker(over)
    assert len(bounded) == CAP + len(_marker(over))
    # Idempotent: summarize -> MCP/history -> log passes must not
    # re-truncate their own marker.
    assert report._bound_echo(bounded) == bounded
    # Distinct values sharing the whole prefix stay distinct.
    a = report._bound_echo("q" * CAP + "a" * 1000)
    b = report._bound_echo("q" * CAP + "b" * 1000)
    assert a != b and a[:CAP] == b[:CAP]
    # Small containers pass through untouched (aliasing kept).
    small = [{"name": "x", "evidence": {"stdout": "y" * 2000}}]
    assert report._bound_echo(small) is small
    # Keys bound too, and colliding keys both survive.
    keyed = report._bound_echo({BIG + "1": 1, BIG + "2": 2})
    assert sorted(keyed.values()) == [1, 2]
    assert all(len(k) <= CAP + 64 for k in keyed)


def test_small_output_byte_identical():
    results = [{"type": "file", "name": "n" * CAP,
                "status": "pass", "detail": "d" * 4000,
                "evidence": {"path": "x.txt",
                             "stdout": "y" * 2000}}]
    claim = {"task": "t" * CAP, "checks": []}
    summary = report.summarize(claim, results)
    assert summary["checks"] == results
    assert summary["task"] == "t" * CAP
    assert "y" * 2000 in report.json_report(claim, results)
    assert "truncated" not in report.json_report(claim, results)


# --------------------------------------------------- every emitter

def test_all_emitters_bound_the_echo():
    claim = {"task": "t", "checks": [
        {"type": "file", "path": BIG, "contains": BIG}]}
    results = _big_results()
    outputs = {
        "terminal": report.terminal_verdict(claim, results),
        "json": report.json_report(claim, results),
        "markdown": report.markdown_receipt(claim, results),
        "github": report.github_summary_md(claim, results),
        "junit": report.junit_xml(claim, results),
        "sarif": report.sarif_json(claim, results,
                                   claim_path=BIG),
    }
    for name, text in outputs.items():
        assert "A" * 5000 not in text, name
        assert len(text) < 40_000, (name, len(text))
    receipt = json.loads(outputs["json"])
    assert receipt["verdict"] == "FAIL"
    # The hash still covers the real, unbounded claim.
    assert receipt["claim_hash"] == report.claim_hash(claim)
    check = receipt["checks"][0]
    assert check["name"].endswith(_marker(f"file {BIG}"))
    assert check["evidence"]["path"] == "A" * CAP + _marker(BIG)
    assert check["evidence"]["url"].endswith(
        _marker(f"https://x/{BIG}"))
    assert "[truncated, 200005 chars total" in outputs["terminal"]
    sarif = json.loads(outputs["sarif"])
    uri = sarif["runs"][0]["results"][0]["locations"][0][
        "physicalLocation"]["artifactLocation"]["uri"]
    assert len(uri) < CAP + 200 and "truncated" in uri


def test_real_claim_echoes_bounded_and_mcp_not_doubled():
    from showproof.checks import run_checks
    claim = parse_claim(_big_claim())
    results = [_normalize(r) for r in
               run_checks(claim, no_commands=True)]
    text = report.json_report(claim.to_dict(), results)
    assert len(text) < 80_000
    assert "a" * 5000 not in text and "b" * 5000 not in text
    assert json.loads(text)["verdict"] == "FAIL"
    payload = mcp._call("showproof_check",
                        {"claim": _big_claim(),
                         "no_commands": True})
    assert payload["verdict"] == "FAIL"
    assert len(json.dumps(payload)) < 80_000
    wire = mcp._tool_result(payload)
    assert json.loads(wire["content"][0]["text"]) == \
        wire["structuredContent"]
    assert len(wire["content"][0]["text"]) < 80_000
    assert len(json.dumps(wire)) < 170_000


def test_bundle_restores_copied_reference_and_bounds_missing(
        tmp_path, monkeypatch):
    (tmp_path / "shot.png").write_bytes(b"\x89PNG")
    monkeypatch.chdir(tmp_path)
    evidence = "shot.png"
    # A copied source whose recorded spelling was cut by the
    # bound is restored to its bundle-relative copy, never left
    # as a truncated non-path.
    assert report._restore_copied_evidence(
        BIG, report._bound_echo(BIG),
        {BIG: "evidence/shot.png"}) == "evidence/shot.png"
    results = [
        {"type": "image", "name": f"image {BIG}",
         "status": "pass", "detail": "ok",
         "evidence": {"path": evidence}},
        {"type": "file", "name": "missing", "status": "fail",
         "detail": f"missing {BIG}",
         "evidence": {"path": BIG}},
    ]
    bundle = tmp_path / "bundle"
    summary = report.write_bundle(
        {"task": "t", "checks": []}, results, str(bundle))
    # The copied evidence keeps its in-cwd spelling and the
    # bundle copy is listed: the reference survives the bound.
    assert summary["checks"][0]["evidence"]["path"] == "shot.png"
    assert summary["evidence_files"] == ["evidence/shot.png"]
    assert (bundle / "evidence" / "shot.png").is_file()
    assert all(len(p) <= CAP + 64
               for p in summary["evidence_missing"])
    for name in ("receipt.json", "receipt.md", "index.html"):
        text = (bundle / name).read_text()
        assert "A" * 5000 not in text, name
        assert len(text) < 60_000, name


# ------------------------------------------- forged receipt / log

def test_compare_forged_receipt_bounded():
    from showproof.compare import compare_receipts, format_compare
    def receipt(status):
        return {"task": BIG, "verdict": "FAIL", "passed": 0,
                "total": 1, "checked_at": "2026-01-01T00:00:00Z",
                "claim_hash": "a" * 64,
                "checks": [{"type": "file", "name": BIG,
                            "status": status,
                            "detail": BIG,
                            "evidence": {"path": BIG}}]}
    diff = compare_receipts(receipt("fail"), receipt("pass"),
                            old_source=BIG, new_source=BIG)
    assert len(json.dumps(diff)) < 20_000
    assert "A" * 5000 not in json.dumps(diff)
    assert len(format_compare(diff)) < 20_000
    assert diff["fixes"] and diff["new"]["verdict"] == "PASS"


def test_history_record_and_forged_log_bounded(tmp_path):
    from showproof.history import (analyze_trend, format_log,
                                   format_trend, make_entry,
                                   record)
    entry = make_entry({"task": BIG, "checks": []},
                       _big_results(), claim_path=BIG,
                       source=BIG)
    assert len(json.dumps(entry)) < 20_000
    history = tmp_path / "history.jsonl"
    assert record({"task": "t", "checks": []}, _big_results(),
                  claim_path=BIG, path=str(history))
    assert len(history.read_text()) < 20_000
    forged = [dict(entry, task=BIG, claim=BIG,
                   checked_at=BIG,
                   checks=[{"type": BIG, "name": BIG,
                            "status": BIG}]),
              dict(entry, task=BIG, claim=BIG,
                   checks=[{"type": "file", "name": BIG + "x",
                            "status": "pass"}])]
    # log --json re-emits through _scrub_untrusted_obj.
    assert len(json.dumps(
        report._scrub_untrusted_obj(forged))) < 60_000
    assert len(format_log(forged)) < 5_000
    trend = analyze_trend(forged)
    assert len(json.dumps(trend)) < 40_000
    assert "A" * 5000 not in json.dumps(trend)
    assert len(format_trend(trend)) < 20_000


def test_badge_label_still_capped():
    from showproof.badge import render_badge
    with pytest.raises(ValueError, match="at most 1000"):
        render_badge("PASS", 1, 1, label=BIG)


# ---------------------------------------------- explain/lint/fix

def test_explain_lint_bounded():
    from showproof.explain import (explain_claim, explain_text,
                                   lint_claim)
    claim = parse_claim(_big_claim())
    info = explain_claim(claim)
    assert len(json.dumps(info)) < 80_000
    assert "a" * 5000 not in json.dumps(info)
    assert len(explain_text(claim)) < 80_000
    assert len(json.dumps(lint_claim(claim))) < 80_000
    wire = mcp._tool_result(mcp._call(
        "showproof_explain", {"claim": _big_claim()}))
    assert len(json.dumps(wire)) < 170_000


def test_fix_report_bounded(tmp_path):
    from showproof.fix import fix_claim, format_fix_report
    claim_path = tmp_path / "claim.json"
    claim_path.write_text(json.dumps({"task": "t", "checks": [
        {"type": "command",
         "command": "echo " + "b" * 200_000}]}))
    result = fix_claim(str(claim_path), no_commands=True)
    assert len(json.dumps(result)) < 40_000
    assert "b" * 5000 not in json.dumps(result)
    assert len(format_fix_report(result)) < 20_000


# ------------------------------------------------- secrets / paths

def test_secret_and_path_straddling_the_cut_do_not_leak():
    secret = "s" * 200_000
    results = [{"type": "command", "name": "cmd",
                "status": "fail",
                "detail": f"api_key={secret}",
                "evidence": {"command": f"run --api-key {secret}",
                             "path": "/home/alice/" + "a/" * 100_000
                             + "file.txt"}}]
    claim = {"task": "t", "checks": [
        {"type": "command", "command": "run",
         "env": {"API_KEY": "known-secret-value-123"}}]}
    results[0]["evidence"]["stdout"] = (
        "known-secret-value-123 " + "p" * 200_000)
    for text in (report.json_report(claim, results),
                 report.terminal_verdict(claim, results),
                 report.markdown_receipt(claim, results)):
        assert "s" * 100 not in text
        assert "known-secret-value-123" not in text
        assert "/home/alice" not in text
        assert "[truncated, " in text
