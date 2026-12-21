"""Loop cycle 19 (absolute-path leaks): receipts/evidence must not
carry local home paths.

Rule under test, for every emitter (bundle receipt.json/.md/
index.html, --json, JUnit, GitHub summary, markdown, terminal,
SARIF, history.jsonl, badge, MCP results, explain/lint, fix report,
CLI errors): a path inside the working directory is shown
cwd-relative (still identifies the exact artifact), a path outside
it degrades to the bare file name (directories to a placeholder),
and copied bundle evidence is named by its bundle-relative path.
"""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.report import (  # noqa: E402
    display_path, github_summary_md, json_report, junit_xml,
    markdown_receipt, redact_paths, redact_text, sarif_json,
    terminal_verdict, write_bundle)


def _layout(tmp_path, monkeypatch):
    """work/ is the cwd; outside/ is a sibling that must never be
    named. Returns (work, inside_file, outside_file)."""
    work = tmp_path / "work"
    (work / "sub").mkdir(parents=True)
    inside = work / "sub" / "in.txt"
    inside.write_text("inside proof\n", encoding="utf-8")
    outside_dir = tmp_path / "sibling-secret"
    outside_dir.mkdir()
    outside = outside_dir / "out.txt"
    outside.write_text("outside proof\n", encoding="utf-8")
    monkeypatch.chdir(work)
    return work, inside, outside


def _results(inside, outside):
    return [
        {"type": "file", "name": str(inside), "status": "pass",
         "detail": f"verified {inside} and {outside}",
         "evidence": {"path": str(inside),
                      "resolved_path": str(inside),
                      "cwd": os.path.dirname(str(inside))}},
        {"type": "file", "name": "outside", "status": "fail",
         "detail": f"file does not exist: {outside}",
         "evidence": {"path": str(outside),
                      "resolved_path": str(outside),
                      "cwd": os.path.dirname(str(outside)),
                      "path_b": "../../sibling-secret/out.txt"}},
        {"type": "command", "name": "cmd", "status": "pass",
         "detail": "ok",
         "evidence": {"command": ["python3", str(inside)],
                      "cwd": os.getcwd(),
                      "stdout_tail": f"wrote {outside}\n"}},
    ]


def _assert_clean(text, tmp_path):
    assert str(tmp_path) not in text
    assert "sibling-secret" not in text
    assert "/home/" not in text


# ------------------------------------------------------------ unit --

def test_display_path_inside_outside_and_escaping(tmp_path, monkeypatch):
    work, inside, outside = _layout(tmp_path, monkeypatch)
    assert display_path(str(inside)) == "sub/in.txt"
    assert display_path(str(work)) == "."
    assert display_path("sub/in.txt") == "sub/in.txt"
    assert display_path("./sub/../sub/in.txt") == "sub/in.txt"
    assert display_path(str(outside)) == "out.txt"
    assert display_path("../sibling-secret/out.txt") == "out.txt"
    assert display_path(str(outside.parent), directory=True) == \
        "<outside working directory>"
    assert display_path("~/sibling-secret/out.txt") == "out.txt"
    assert display_path(r"C:\Users\someone\sibling-secret\out.txt") == \
        "out.txt"
    assert display_path("file://" + str(outside)) == "out.txt"
    assert display_path("https://example.com/a/b") == \
        "https://example.com/a/b"


def test_redact_text_embedded_paths_only(tmp_path, monkeypatch):
    work, inside, outside = _layout(tmp_path, monkeypatch)
    text = redact_text(
        f"missing: {outside} (see {inside}); "
        "docs at https://example.com/docs/user/page, ratio 1/2, "
        "and/or either, ship <b>it</b>, pattern /^# /")
    _assert_clean(text, tmp_path)
    assert "missing: out.txt" in text
    assert "sub/in.txt" in text
    assert "https://example.com/docs/user/page" in text
    assert "1/2" in text and "and/or" in text
    assert "<b>it</b>" in text and "/^# /" in text


def test_redact_paths_dict_keys_and_path_fields(tmp_path, monkeypatch):
    work, inside, outside = _layout(tmp_path, monkeypatch)
    shown = redact_paths({
        "evidence_map": {str(inside): "evidence/in.txt",
                         str(outside): "evidence/out.txt"},
        "checks": [{"evidence": {"path": "../sibling-secret/out.txt",
                                 "cwd": str(outside.parent)}}],
        "claim": "prose claim text, not a path",
    })
    _assert_clean(json.dumps(shown), tmp_path)
    assert shown["evidence_map"] == {"sub/in.txt": "evidence/in.txt",
                                     "out.txt": "evidence/out.txt"}
    evidence = shown["checks"][0]["evidence"]
    assert evidence["path"] == "out.txt"
    assert evidence["cwd"] == "<outside working directory>"
    assert shown["claim"] == "prose claim text, not a path"


# ---------------------------------------------------------- bundle --

def test_bundle_receipts_do_not_leak_and_still_identify(
        tmp_path, monkeypatch):
    work, inside, outside = _layout(tmp_path, monkeypatch)
    bundle = work / "bundle"
    summary = write_bundle({"task": f"prove {inside}"},
                           _results(inside, outside), str(bundle))
    for name in ("receipt.json", "receipt.md", "index.html"):
        _assert_clean((bundle / name).read_text(encoding="utf-8"),
                      tmp_path)
    receipt = json.loads((bundle / "receipt.json").read_text())
    checks = receipt["checks"]
    # In-cwd artifact: cwd-relative original location identifies it.
    assert checks[0]["evidence"]["path"] == "sub/in.txt"
    assert checks[0]["evidence"]["resolved_path"] == "sub/in.txt"
    assert checks[0]["evidence"]["cwd"] == "sub"
    assert checks[0]["name"] == "sub/in.txt"
    # Outside artifact: bundle copy in the path field, bare name in
    # prose, placeholder for its directory.
    assert checks[1]["evidence"]["path"] == "evidence/out.txt"
    assert checks[1]["evidence"]["cwd"] == \
        "<outside working directory>"
    assert checks[1]["evidence"]["path_b"] == "out.txt"
    assert "out.txt" in checks[1]["detail"]
    assert checks[2]["evidence"]["cwd"] == "."
    assert "evidence/out.txt" in receipt["evidence_files"]
    assert (bundle / "evidence" / "out.txt").is_file()
    # Returned summary keeps the raw map for in-process callers.
    assert summary["evidence_map"][str(outside)] == "evidence/out.txt"


# ---------------------------------------------------- other emitters --

def test_json_junit_github_markdown_terminal_sarif(
        tmp_path, monkeypatch):
    work, inside, outside = _layout(tmp_path, monkeypatch)
    claim = {"task": f"prove {outside}"}
    results = _results(inside, outside)
    outputs = {
        "json": json_report(claim, results),
        "junit": junit_xml(claim, results),
        "github": github_summary_md(claim, results),
        "markdown": markdown_receipt(
            claim, results, bundle_dir=str(work / "bundle"),
            evidence_map={str(inside): "evidence/in.txt",
                          str(outside): "evidence/out.txt"}),
        "terminal": terminal_verdict(claim, results),
        "sarif": sarif_json(claim, results,
                            claim_path=str(work / "claim.json")),
    }
    for name, text in outputs.items():
        _assert_clean(text, tmp_path)
    # Relative evidence still identifies the artifact in each format
    # that carries evidence paths.
    assert '"path": "sub/in.txt"' in outputs["json"]
    assert "sub/in.txt" in outputs["junit"]
    assert "(bundle/evidence/in.txt)" in outputs["markdown"]
    assert "sub/in.txt" in outputs["terminal"]
    sarif = json.loads(outputs["sarif"])
    uris = [loc["physicalLocation"]["artifactLocation"]["uri"]
            for r in sarif["runs"][0]["results"]
            for loc in r.get("locations", [])]
    assert "out.txt" in uris  # outside artifact, bare name only


def test_sarif_escaping_relative_path_degrades(tmp_path, monkeypatch):
    _layout(tmp_path, monkeypatch)
    results = [{"type": "file", "name": "x", "status": "fail",
                "detail": "missing",
                "evidence": {"path": "../sibling-secret/out.txt"}}]
    text = sarif_json({"task": "t"}, results)
    _assert_clean(text, tmp_path)
    assert '"uri": "out.txt"' in text


def test_history_entry_and_log_do_not_leak(tmp_path, monkeypatch):
    from showproof.history import (format_log, make_entry, read_history,
                                   record)
    work, inside, outside = _layout(tmp_path, monkeypatch)
    claim = {"task": f"prove {outside}"}
    results = _results(inside, outside)
    entry = make_entry(claim, results, claim_path=str(work / "claim.json"))
    assert entry["claim"] == "claim.json"
    _assert_clean(json.dumps(entry), tmp_path)
    history = work / ".showproof" / "history.jsonl"
    assert record(claim, results, claim_path=str(work / "claim.json"))
    _assert_clean(history.read_text(encoding="utf-8"), tmp_path)
    # An absolute --claim filter still matches the relative entry,
    # and a pre-redaction absolute entry displays clean.
    assert len(read_history(path=str(history),
                            claim=str(work / "claim.json"))) == 1
    old = dict(entry, claim=str(outside.parent / "claim.json"))
    _assert_clean(format_log([old]), tmp_path)


def test_badge_and_mcp_result_do_not_leak(tmp_path, monkeypatch):
    from showproof.badge import render_badge
    from showproof.mcp import _tool_result
    work, inside, outside = _layout(tmp_path, monkeypatch)
    _assert_clean(render_badge("PASS", 1, 1), tmp_path)
    result = _tool_result({
        "verdict": "PASS",
        "evidence_map": {str(outside): "evidence/out.txt"},
        "checks": [{"name": "x", "detail": f"at {outside}",
                    "evidence": {"path": str(inside),
                                 "cwd": str(outside.parent)}}],
        "fixed_claim_file": str(outside.parent / "claim.fixed.json"),
    })
    _assert_clean(json.dumps(result), tmp_path)
    payload = result["structuredContent"]
    assert payload["evidence_map"] == {"out.txt": "evidence/out.txt"}
    assert payload["checks"][0]["evidence"]["path"] == "sub/in.txt"
    assert payload["fixed_claim_file"] == "claim.fixed.json"


def test_explain_and_lint_do_not_leak(tmp_path, monkeypatch):
    from showproof.claim import load_claim
    from showproof.explain import explain_claim, explain_text, lint_claim
    work, inside, outside = _layout(tmp_path, monkeypatch)
    claim_file = work / "claim.json"
    claim_file.write_text(json.dumps({
        "task": "prove it",
        "checks": [
            {"type": "file", "name": "inside", "path": "sub/in.txt",
             "min_bytes": 1},
            {"type": "file", "name": "outside",
             "path": "../sibling-secret/out.txt", "min_bytes": 1},
            {"type": "command", "name": "cmd",
             "command": f"python3 {outside}"},
        ]}), encoding="utf-8")
    claim = load_claim(str(claim_file))
    info = explain_claim(claim)
    _assert_clean(json.dumps(info), tmp_path)
    _assert_clean(explain_text(claim), tmp_path)
    _assert_clean(json.dumps(lint_claim(claim)), tmp_path)
    assert info["source"] == "claim.json"
    will = " ".join(item for c in info["checks"]
                    for item in c["will_verify"])
    assert "sub/in.txt" in will and "out.txt" in will


def test_fix_report_and_cli_errors_do_not_leak(
        tmp_path, monkeypatch, capsys):
    from showproof.cli import main
    from showproof.fix import format_fix_report
    work, inside, outside = _layout(tmp_path, monkeypatch)
    report = {
        "task": "", "claim_file": str(work / "claim.json"),
        "before": {"verdict": "FAIL", "passed": 0, "total": 1},
        "after": {"verdict": "PASS", "passed": 1, "total": 1},
        "fixes": [], "unfixable": [], "notes": [],
        "fixed_claim_file": str(work / "claim.fixed.json"),
    }
    text = format_fix_report(report)
    _assert_clean(text, tmp_path)
    assert "Fixed claim: claim.fixed.json" in text
    # Missing claim named by absolute path: error shows the bare name.
    assert main(["check", str(outside.parent / "nope.claim.json"),
                 "--no-history"]) == 2
    _assert_clean(capsys.readouterr().err, tmp_path)
    # Dry-run JSON: claim_file and targets are display forms.
    claim_file = work / "claim.json"
    claim_file.write_text(json.dumps({
        "task": "t", "checks": [
            {"type": "file", "path": "sub/in.txt", "min_bytes": 1},
            {"type": "file", "path": "../sibling-secret/out.txt",
             "min_bytes": 1}]}), encoding="utf-8")
    assert main(["check", str(claim_file), "--dry-run", "--json"]) == 0
    out = capsys.readouterr().out
    _assert_clean(out, tmp_path)
    payload = json.loads(out)
    assert payload["claim_file"] == "claim.json"
    assert payload["checks"][0]["target"] == "sub/in.txt"
    assert payload["checks"][1]["target"] == "out.txt"
