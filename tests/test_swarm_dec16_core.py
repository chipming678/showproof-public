"""Core correctness regressions found by the 2026-12-16 swarm.

SVG href scheme scan: browsers strip leading C0 controls + space
from URLs before scheme matching. The scan used
``value.strip(" \\x00-\\x20")``, which is a character set (space,
NUL, '-', 'x', '2', '0'), not a range, so a href padded with
most control characters (e.g. \\x01) evaded the javascript: /
data:text/html detection, and a \\x01-padded nested
data:image/svg+xml evaded the nested-document scan.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.checks import _svg_text_active


def _svg(href):
    return f'<svg><a href="{href}"><rect/></a></svg>'


def test_svg_control_padded_javascript_href_is_active():
    for pad in ("\x01", "\x02", "\x08", "\x0e", "\x1f", " \x01 "):
        assert _svg_text_active(_svg(pad + "javascript:alert(1)")), repr(pad)


def test_svg_control_padded_data_html_href_is_active():
    assert _svg_text_active(_svg("\x01data:text/html,<script>1</script>"))
    assert _svg_text_active(_svg("\x03vbscript:msgbox(1)"))


def test_svg_control_padded_nested_svg_is_scanned():
    nested = ("data:image/svg+xml,"
              "%3Csvg%3E%3Cscript%3Ealert(1)%3C/script%3E%3C/svg%3E")
    assert _svg_text_active(_svg("\x01" + nested))


def test_svg_clean_hrefs_still_pass():
    assert not _svg_text_active(_svg("https://example.com"))
    assert not _svg_text_active(_svg("#fragment"))
    assert not _svg_text_active(_svg("data:image/png;base64,iVBORw0KGgo="))


# --- bugs from the parallel core hunt (same swarm) ---

import subprocess
import zipfile

import showproof
from showproof.claim import parse_claim


def _verdict(checks, base):
    claim = parse_claim({"task": "t", "checks": checks})
    claim.base_dir = str(base)
    return showproof.run_checks(claim)


def test_text_regex_visible_match_after_whitespace_match(tmp_path):
    (tmp_path / "t.txt").write_text(" hello world\n")
    results = _verdict(
        [{"type": "text", "path": "t.txt", "regex": r"\s|hello"}],
        tmp_path)
    assert results[0].passed, results[0].failures
    results = _verdict(
        [{"type": "text", "path": "t.txt", "regex": r"\s+"}],
        tmp_path)
    assert not results[0].passed


def test_archive_contains_nfc_matches_decomposed_member(tmp_path):
    with zipfile.ZipFile(tmp_path / "nfc.zip", "w") as zf:
        zf.writestr("cafe\u0301.txt", "hi")
    results = _verdict(
        [{"type": "archive", "path": "nfc.zip",
          "contains": ["caf\u00e9.txt"]}], tmp_path)
    assert results[0].passed, results[0].failures


def test_data_twin_columns_in_types_and_no_nulls_fail(tmp_path):
    (tmp_path / "twin.csv").write_text("caf\u00e9\n42\n")
    for check in (
            {"type": "data", "path": "twin.csv",
             "column_types": {"caf\u00e9": "int",
                              "cafe\u0301": "string"}},
            {"type": "data", "path": "twin.csv",
             "no_nulls_in": ["caf\u00e9", "cafe\u0301"]}):
        results = _verdict([check], tmp_path)
        assert not results[0].passed, check
        assert "same column" in results[0].failures[0]
    results = _verdict(
        [{"type": "data", "path": "twin.csv",
          "column_types": {"caf\u00e9": "int"}}], tmp_path)
    assert results[0].passed, results[0].failures


def test_file_path_trailing_slash_on_regular_file_fails(tmp_path):
    (tmp_path / "h.txt").write_text("hello\n")
    for path in ("h.txt/", "h.txt/.", "h.txt//"):
        results = _verdict([{"type": "file", "path": path}], tmp_path)
        assert not results[0].passed, path
    results = _verdict([{"type": "file", "path": "h.txt"}], tmp_path)
    assert results[0].passed
    results = _verdict(
        [{"type": "file", "path": "missing/", "exists": False}],
        tmp_path)
    assert results[0].passed, results[0].failures


def _repo(tmp_path):
    def sh(*args):
        subprocess.run(args, cwd=tmp_path, check=True,
                       capture_output=True)
    sh("git", "init", "-q", "-b", "main")
    sh("git", "config", "user.email", "a@b.c")
    sh("git", "config", "user.name", "A")
    (tmp_path / "a.txt").write_text("hi\n")
    sh("git", "add", ".")
    sh("git", "commit", "-qm", "init")
    return tmp_path


def test_git_state_mutated_by_later_command_flips_pass(tmp_path):
    _repo(tmp_path)
    results = _verdict([
        {"type": "git", "path": ".", "clean": True,
         "branch": "main"},
        {"type": "command",
         "command": ["python3", "-c",
                     "open('dirty.txt', 'w').write('y')"]},
    ], tmp_path)
    assert not results[0].passed
    assert "git state changed" in results[0].failures[0]
    assert results[1].passed


def test_git_branch_switch_after_check_flips_pass(tmp_path):
    _repo(tmp_path)
    results = _verdict([
        {"type": "git", "path": ".", "clean": True,
         "branch": "main"},
        {"type": "command",
         "command": "git checkout -qb other"},
    ], tmp_path)
    assert not results[0].passed


def test_git_unchanged_state_still_passes(tmp_path):
    _repo(tmp_path)
    results = _verdict([
        {"type": "git", "path": ".", "clean": True,
         "branch": "main"},
        {"type": "command", "command": "true"},
    ], tmp_path)
    assert all(r.passed for r in results), results[0].failures
    assert results[0].evidence["identity_reverified"] == {
        "method": "git-state", "ok": True}


def test_masked_command_spellings_score_masked():
    from showproof.strength import command_assessment
    for cmd in ("(pytest -q || true)", "pytest -q\nexit 0",
                "pytest -q | grep -v FAIL",
                "trap 'exit 0' EXIT; pytest -q"):
        a = command_assessment(
            {"type": "command", "command": cmd,
             "min_tests_passed": 10,
             "stdout_contains": "42 passed specific"})
        assert a["masked"] is True, cmd
        assert a["points"] == 6, cmd
    honest = command_assessment(
        {"type": "command", "command": "pytest -q",
         "min_tests_passed": 10,
         "stdout_contains": "42 passed specific"})
    assert honest["masked"] is False and honest["points"] == 20


def test_self_printed_and_exit_only_commands_are_trivial():
    from showproof.strength import command_assessment
    checks = [
        {"type": "command",
         "command": "grep 'specific needle xyz' claim.json",
         "stdout_contains": "specific needle xyz"},
        {"type": "command",
         "command": "python3 -c \"import os; "
                    "print(os.environ['MSG'])\"",
         "env": {"MSG": "specific needle xyz"},
         "stdout_contains": "specific needle xyz"},
        {"type": "command", "command": 'node -e "process.exit(0)"'},
        {"type": "command", "command": 'ruby -e "exit 0"'},
        {"type": "command", "command": 'perl -e "exit 0"'},
        {"type": "command", "command": 'php -r "exit(0);"'},
        {"type": "command", "command": 'deno eval "Deno.exit(0)"'},
        {"type": "command", "command": 'bun -e "process.exit(0)"'},
    ]
    for check in checks:
        a = command_assessment(check)
        assert a["trivial"] is True, check
        assert a["points"] == 1, check


def test_include_diamond_through_wrappers(tmp_path):
    import json as _json
    from showproof.claim import load_claim
    (tmp_path / "shared.json").write_text(_json.dumps(
        {"task": "s", "checks": [
            {"type": "file", "path": "out.txt",
             "contains": "specific needle xyz"}]}))
    (tmp_path / "loose.json").write_text(_json.dumps(
        {"include": ["shared.json"], "checks": []}))
    (tmp_path / "strict.json").write_text(_json.dumps(
        {"max_age_seconds": 60, "include": ["shared.json"],
         "checks": []}))
    (tmp_path / "root.json").write_text(_json.dumps(
        {"include": ["loose.json", "strict.json"], "checks": []}))
    claim = load_claim(str(tmp_path / "root.json"))
    assert len(claim.checks) == 1
    assert claim.checks[0]["max_age_seconds"] == 60.0


def test_top_level_null_fields_rejected():
    import pytest as _pytest
    from showproof.claim import ClaimError, parse_claim
    for field in ("include", "max_age_seconds"):
        with _pytest.raises(ClaimError):
            parse_claim({"task": "t", field: None, "checks": [
                {"type": "file", "path": "a.txt"}]})


def _receipt(**kw):
    r = {"task": "t", "verdict": "PASS", "passed": 1, "total": 1,
         "score_percent": 100,
         "checked_at": "2026-12-16T10:00:00Z",
         "claim_hash": "a" * 64, "receipt_version": 1,
         "showproof_version": "1.0.0",
         "proof_strength": {"score": 90, "grade": "excellent",
                            "weak": False,
                            "components": {
                                "coverage": {"points": 25,
                                             "max": 25},
                                "specificity": {"points": 30,
                                                "max": 30},
                                "visual": {"points": 15, "max": 15},
                                "freshness": {"points": 10,
                                              "max": 10},
                                "command": {"points": 10,
                                            "max": 20}},
                            "cap": None},
         "strength_gate": {"min_strength": 75, "score": 90,
                           "grade": "excellent", "passed": True},
         "checks": [{"type": "command", "name": "tests",
                     "status": "pass", "passed": True,
                     "failures": []}]}
    r.update(kw)
    return r


def test_compare_strength_internal_tamper_inconsistent():
    import copy
    from showproof.compare import compare_gate, compare_receipts
    old = _receipt(checked_at="2026-12-15T10:00:00Z")
    assert compare_gate(compare_receipts(old, _receipt()))[0] == 0
    tampered = _receipt()
    tampered["proof_strength"] = copy.deepcopy(
        tampered["proof_strength"])
    tampered["proof_strength"]["score"] = 90
    tampered["proof_strength"]["grade"] = "weak"
    tampered["proof_strength"]["weak"] = True
    tampered["proof_strength"]["components"]["coverage"][
        "points"] = 5
    tampered["strength_gate"]["grade"] = "weak"
    rep = compare_receipts(old, tampered)
    assert rep["inconsistent"] is True
    assert compare_gate(rep)[0] == 2


def test_compare_evidence_contradiction_and_bad_claim_hash():
    from showproof.compare import compare_gate, compare_receipts
    old = _receipt(checked_at="2026-12-15T10:00:00Z")
    bad = _receipt()
    bad["checks"] = [{"type": "command", "name": "tests",
                      "status": "pass", "passed": True,
                      "failures": [],
                      "detail": "exit 1: 3 tests failed",
                      "evidence": {"exit_code": 1,
                                   "expected_exit": 0}}]
    rep = compare_receipts(old, bad)
    assert rep["inconsistent"] is True
    assert compare_gate(rep)[0] == 2
    rep = compare_receipts(old, _receipt(claim_hash="x"))
    assert rep["inconsistent"] is True
    assert compare_gate(rep)[0] == 2


def test_chain_history_line_cap_agree(tmp_path):
    import json as _json
    from showproof.chain import (MAX_CHAIN_LINE_BYTES, seal_entry,
                                 verify_history_file)
    from showproof.history import read_history
    entry = {"task": "t", "verdict": "PASS", "passed": 1,
             "total": 1, "pad": ""}
    sealed = seal_entry(entry, "0" * 64)
    line = _json.dumps(sealed, separators=(",", ":"),
                       sort_keys=True)
    pad = MAX_CHAIN_LINE_BYTES + 1 - len(line)
    sealed["pad"] = "x" * pad
    # Re-seal so only the size cap is at issue.
    sealed = seal_entry(
        {k: v for k, v in sealed.items()
         if k not in ("prev_hash", "entry_hash", "chain_v")},
        "0" * 64)
    line = _json.dumps(sealed, separators=(",", ":"),
                       sort_keys=True)
    assert len(line) == MAX_CHAIN_LINE_BYTES + 1
    path = tmp_path / "history.jsonl"
    path.write_text(line + "\n")
    assert read_history(str(path)) == []
    report = verify_history_file(str(path))
    assert report["ok"] is False
    assert report["corrupt_count"] == 1
