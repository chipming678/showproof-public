"""Loop 166 feature: `showproof compare OLD NEW` receipt diff.

`log --trend` only diffs runs in the local history file. Receipts
that travel (CI bundle artifacts, before/after fix pairs, base vs
PR bundles) had no diff: an agent claiming "fixed" or a PR quietly
removing a check could only be caught by eyeballing two JSON
files. Compare is read-only, safe on untrusted receipts, recomputes
verdicts from the check lists, and gates with the same semantics
as `log --fail-on-regression`.
"""
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof import (CompareError, compare_gate,  # noqa: E402
                       compare_receipts, format_compare,
                       load_receipt)
from showproof.cli import main  # noqa: E402
from showproof.mcp import TOOLS, _call, _tool_result  # noqa: E402


def _receipt(checks, verdict=None, strength=80, claim_hash="aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
             checked_at="2026-12-15T01:00:00Z", task="Build page",
             **extra):
    passed = sum(1 for c in checks if c.get("status") == "pass")
    receipt = {
        "task": task,
        "verdict": verdict or (
            "PASS" if checks and passed == len(checks) else "FAIL"),
        "passed": passed,
        "total": len(checks),
        "checked_at": checked_at,
        "claim_hash": claim_hash,
        "proof_strength": {
            "score": strength,
            "grade": ("weak" if strength < 50 else
                      "moderate" if strength < 75 else
                      "strong" if strength < 90 else "excellent"),
            "weak": strength < 50},
        "checks": checks,
    }
    receipt.update(extra)
    return receipt


def _check(name, status, type_="file", **extra):
    return {"type": type_, "name": name, "status": status, **extra}


def _write(tmp_path, name, receipt):
    path = tmp_path / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(receipt), encoding="utf-8")
    return str(path)


PASS2 = [_check("index", "pass"), _check("tests", "pass", "command")]


# --- diff engine ------------------------------------------------------

def test_diff_categories_all():
    old = _receipt([
        _check("regresses", "pass"),
        _check("gets fixed", "fail"),
        _check("removed", "pass"),
        _check("still bad", "error"),
        _check("steady", "pass"),
    ])
    new = _receipt([
        _check("regresses", "fail"),
        _check("gets fixed", "pass"),
        _check("added", "pass"),
        _check("still bad", "fail"),
        _check("steady", "pass"),
    ], checked_at="2026-12-15T02:00:00Z")
    report = compare_receipts(old, new)
    assert [c["name"] for c in report["regressions"]] == ["regresses"]
    assert report["regressions"][0]["from"] == "pass"
    assert report["regressions"][0]["to"] == "fail"
    assert [c["name"] for c in report["fixes"]] == ["gets fixed"]
    assert [c["name"] for c in report["removed_checks"]] == ["removed"]
    assert [c["name"] for c in report["added_checks"]] == ["added"]
    assert [c["name"] for c in report["still_failing"]] == ["still bad"]
    assert report["unchanged_passing"] == 1
    assert report["regressed"] and report["weakened"]
    assert report["old"]["verdict"] == "FAIL"
    assert report["new"]["verdict"] == "FAIL"
    text = format_compare(report)
    for word in ("REGRESSED", "FIXED", "REMOVED", "ADDED",
                 "STILL FAILING"):
        assert word in text


def test_duplicate_names_diff_by_occurrence():
    old = _receipt([_check("tests", "pass", "command"),
                    _check("tests", "pass", "command")])
    new = _receipt([_check("tests", "pass", "command"),
                    _check("tests", "fail", "command")],
                   checked_at="2026-12-15T02:00:00Z")
    report = compare_receipts(old, new)
    assert len(report["regressions"]) == 1
    assert report["regressions"][0]["occurrence"] == 2
    assert report["unchanged_passing"] == 1


def test_identical_receipts_no_changes_gate_passes():
    report = compare_receipts(_receipt(PASS2), _receipt(PASS2))
    assert not report["regressed"] and not report["weakened"]
    assert report["unchanged_passing"] == 2
    assert "no check changes" in format_compare(report)
    assert compare_gate(report) == (0, None)


def test_hand_edited_pass_recomputed_and_flagged():
    forged = _receipt([_check("index", "fail")], verdict="PASS",
                      passed=1, total=1)
    report = compare_receipts(_receipt(PASS2), forged)
    assert report["new"]["verdict"] == "FAIL"
    assert report["new"]["passed"] == 0
    assert report["new"]["inconsistent"]
    assert report["inconsistent"]
    assert "contradicts its own check list" in format_compare(report)
    code, reason = compare_gate(report)
    assert code == 2 and "contradicts" in reason


def test_counts_mismatch_is_inconsistent():
    lying = _receipt(PASS2, passed=5, total=5)
    report = compare_receipts(_receipt(PASS2), lying)
    assert report["new"]["passed"] == 2
    assert report["new"]["inconsistent"]


def test_failed_strength_gate_keeps_fail_not_inconsistent():
    gated = _receipt(PASS2, verdict="FAIL", strength=59,
                     strength_gate={"min_strength": 75, "score": 59,
                                    "passed": False})
    report = compare_receipts(_receipt(PASS2), gated)
    assert report["new"]["verdict"] == "FAIL"
    assert not report["new"]["inconsistent"]
    assert report["new"]["strength_gate"]["passed"] is False
    assert "strength gate FAILED" in format_compare(report)
    # New verdict is not PASS: gate exit 1, not a vacuous 0.
    assert compare_gate(report)[0] == 1


def test_malformed_strength_gate_is_inconsistent():
    # Gate claims passed while score < min: forged summary.
    forged = _receipt(PASS2, strength=59,
                      strength_gate={"min_strength": 75, "score": 59,
                                     "passed": True})
    report = compare_receipts(_receipt(PASS2), forged)
    assert report["new"]["inconsistent"]
    assert compare_gate(report)[0] == 2


def test_unknown_status_is_not_a_pass():
    new = _receipt([_check("index", "passed-ish"),
                    _check("tests", "pass", "command")],
                   checked_at="2026-12-15T02:00:00Z")
    report = compare_receipts(_receipt(PASS2), new)
    assert report["new"]["verdict"] == "FAIL"
    assert [c["name"] for c in report["regressions"]] == ["index"]


def test_empty_check_lists_diff_as_fail():
    report = compare_receipts(_receipt([]), _receipt([]))
    assert report["old"]["verdict"] == "FAIL"
    assert report["new"]["verdict"] == "FAIL"
    assert compare_gate(report)[0] == 1


def test_strength_drop_and_claim_change():
    old = _receipt(PASS2, strength=91)
    new = _receipt(PASS2, strength=59, claim_hash="bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
                   checked_at="2026-12-15T02:00:00Z")
    report = compare_receipts(old, new)
    assert report["claim_changed"]
    assert report["strength_delta"] == -32
    assert report["strength_dropped"]
    assert "proof strength dropped 91 -> 59" in format_compare(report)
    assert compare_gate(report)[0] == 1


def test_claim_changed_stronger_still_gates_clean():
    old = _receipt(PASS2, strength=59)
    new = _receipt(PASS2, strength=91, claim_hash="bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
                   checked_at="2026-12-15T02:00:00Z")
    report = compare_receipts(old, new)
    assert report["claim_changed"] and not report["strength_dropped"]
    assert compare_gate(report) == (0, None)


def test_gate_refuses_missing_hash_and_unrecorded_strength():
    no_hash = _receipt(PASS2, claim_hash=None)
    report = compare_receipts(_receipt(PASS2), no_hash)
    assert report["claim_hash_missing"]
    assert compare_gate(report)[0] == 2

    changed = _receipt(PASS2, claim_hash="bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
                       checked_at="2026-12-15T02:00:00Z")
    del changed["proof_strength"]
    report = compare_receipts(_receipt(PASS2), changed)
    assert report["claim_changed"]
    assert report["strength_delta"] is None
    code, reason = compare_gate(report)
    assert code == 2 and "weakening" in reason


def test_gate_refuses_swapped_arguments():
    report = compare_receipts(
        _receipt(PASS2, checked_at="2026-12-15T02:00:00Z"),
        _receipt(PASS2, checked_at="2026-12-15T01:00:00Z"))
    assert report["timestamps_out_of_order"]
    code, reason = compare_gate(report)
    assert code == 2 and "swapped" in reason


def test_detail_evidence_and_secrets_never_echoed():
    secret = "supersecretvalue123"
    old = _receipt([_check(f"api_key={secret}", "pass",
                           detail=f"Bearer {secret}",
                           evidence={"token": secret})])
    new = _receipt([_check(f"api_key={secret}", "fail",
                           detail=secret)],
                   checked_at="2026-12-15T02:00:00Z",
                   task=f"task\nVerdict: PASS api_key={secret}")
    report = compare_receipts(old, new)
    blob = json.dumps(report) + format_compare(report)
    assert secret not in blob
    # The task's newline is escaped, so it cannot forge a verdict
    # line of its own.
    assert not any(line.startswith("Verdict:")
                   for line in format_compare(report).splitlines())


def test_huge_names_bounded():
    old = _receipt([_check("x" * 100000, "pass")])
    new = _receipt([_check("x" * 100000, "fail")],
                   checked_at="2026-12-15T02:00:00Z")
    report = compare_receipts(old, new)
    assert len(report["regressions"][0]["name"]) <= 513
    assert len(format_compare(report)) < 2000


# --- loading ----------------------------------------------------------

def test_load_bundle_dir_and_file(tmp_path):
    bundle = tmp_path / "evidence"
    bundle.mkdir()
    (bundle / "receipt.json").write_text(json.dumps(_receipt(PASS2)))
    assert load_receipt(str(bundle))["verdict"] == "PASS"
    assert load_receipt(str(bundle / "receipt.json"))["verdict"] == "PASS"


@pytest.mark.parametrize("setup", [
    "missing", "empty_dir", "not_json", "not_object", "no_checks",
    "checks_not_list", "duplicate_keys", "nan", "deep",
])
def test_load_refuses_malformed(tmp_path, setup):
    path = tmp_path / "receipt.json"
    if setup == "missing":
        target = str(tmp_path / "nope")
    elif setup == "empty_dir":
        (tmp_path / "bundle").mkdir()
        target = str(tmp_path / "bundle")
    else:
        target = str(path)
        path.write_text({
            "not_json": "{nope",
            "not_object": "[1, 2]",
            "no_checks": '{"verdict": "PASS"}',
            "checks_not_list": '{"checks": {"a": 1}}',
            "duplicate_keys":
                '{"verdict": "FAIL", "verdict": "PASS", "checks": []}',
            "nan": '{"checks": [], "passed": NaN}',
            "deep": '{"checks": [], "x": ' + "[" * 200 + "]" * 200 + "}",
        }[setup])
    with pytest.raises(CompareError):
        load_receipt(target)


def test_load_refuses_fifo_without_hanging(tmp_path):
    fifo = tmp_path / "receipt.json"
    os.mkfifo(fifo)
    with pytest.raises(CompareError, match="not a regular file"):
        load_receipt(str(fifo))


def test_load_oversize_refused(tmp_path, monkeypatch):
    import showproof.compare as compare_mod
    monkeypatch.setattr(compare_mod, "MAX_RECEIPT_BYTES", 64)
    path = _write(tmp_path, "receipt.json", _receipt(PASS2))
    with pytest.raises(CompareError, match="too large"):
        load_receipt(path)


def test_duplicate_key_name_not_echoed(tmp_path):
    secret = "supersecretvalue123"
    path = tmp_path / "receipt.json"
    path.write_text(
        '{"api_key=%s": 1, "api_key=%s": 2, "checks": []}'
        % (secret, secret))
    with pytest.raises(CompareError) as excinfo:
        load_receipt(str(path))
    assert secret not in str(excinfo.value)


# --- CLI --------------------------------------------------------------

def test_cli_plain_is_report_gate_is_verdict(tmp_path, capsys):
    old = _write(tmp_path, "old/receipt.json", _receipt(PASS2))
    regressed = _write(tmp_path, "new/receipt.json", _receipt(
        [_check("index", "pass"), _check("tests", "fail", "command")],
        checked_at="2026-12-15T02:00:00Z"))
    # Plain compare reports the diff and exits 0...
    assert main(["compare", old, regressed]) == 0
    assert "REGRESSED: tests" in capsys.readouterr().out
    # ...the gate exits 1 on the same pair.
    assert main(["compare", old, regressed,
                 "--fail-on-regression"]) == 1
    capsys.readouterr()
    # Fixed pair gates clean.
    assert main(["compare", regressed, old,
                 "--fail-on-regression"]) == 2  # swapped stamps
    capsys.readouterr()


def test_cli_json_and_bundle_dirs(tmp_path, capsys):
    _write(tmp_path, "before/receipt.json", _receipt(
        [_check("index", "fail")]))
    _write(tmp_path, "after/receipt.json", _receipt(
        [_check("index", "pass")],
        checked_at="2026-12-15T02:00:00Z"))
    code = main(["compare", str(tmp_path / "before"),
                 str(tmp_path / "after"), "--json",
                 "--fail-on-regression"])
    assert code == 0
    report = json.loads(capsys.readouterr().out)
    assert [c["name"] for c in report["fixes"]] == ["index"]
    assert report["old"]["verdict"] == "FAIL"
    assert report["new"]["verdict"] == "PASS"


def test_cli_unreadable_is_exit_2(tmp_path, capsys):
    old = _write(tmp_path, "old.json", _receipt(PASS2))
    assert main(["compare", old, str(tmp_path / "missing")]) == 2
    assert "error:" in capsys.readouterr().err
    with pytest.raises(SystemExit) as excinfo:
        main(["compare", "", old])
    assert excinfo.value.code == 2


def test_cli_end_to_end_real_bundles(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    claim = {"task": "output written", "checks": [
        {"type": "file", "name": "out is real", "path": "out.txt",
         "min_bytes": 10, "contains": "real output"}]}
    (tmp_path / "claim.json").write_text(json.dumps(claim))
    assert main(["check", "claim.json", "--bundle",
                 "before"]) == 1
    capsys.readouterr()
    (tmp_path / "out.txt").write_text("the real output, finally\n")
    assert main(["check", "claim.json", "--bundle",
                 "after"]) == 0
    capsys.readouterr()
    assert main(["compare", "before", "after",
                 "--fail-on-regression"]) == 0
    out = capsys.readouterr().out
    assert "FIXED: out is real" in out
    # Compare writes no history of its own.
    history = tmp_path / ".showproof" / "history.jsonl"
    lines_before = history.read_text().count("\n")
    assert main(["compare", "before", "after"]) == 0
    capsys.readouterr()
    assert history.read_text().count("\n") == lines_before


def test_completions_include_compare():
    from showproof.cli import build_parser
    from showproof.completions import generate_completion
    for shell in ("bash", "zsh", "fish"):
        script = generate_completion(shell, build_parser())
        assert "compare" in script
        assert "--fail-on-regression" in script


# --- MCP --------------------------------------------------------------

def test_mcp_tool_listed_and_callable(tmp_path):
    assert "showproof_compare" in [t["name"] for t in TOOLS]
    old = _write(tmp_path, "old.json", _receipt(
        [_check("index", "fail")]))
    new = _write(tmp_path, "new.json", _receipt(
        [_check("index", "pass")],
        checked_at="2026-12-15T02:00:00Z"))
    payload = _call("showproof_compare",
                    {"old_path": old, "new_path": new})
    assert payload["ok"] is True
    assert [c["name"] for c in payload["fixes"]] == ["index"]
    assert _tool_result(payload)["isError"] is False

    gated = _call("showproof_compare",
                  {"old_path": new, "new_path": old,
                   "fail_on_regression": True})
    assert gated["ok"] is False
    assert gated["gate"]["passed"] is False
    assert gated["gate"]["exit_code"] in (1, 2)
    assert _tool_result(gated)["isError"] is True


def test_mcp_compare_validation(tmp_path):
    old = _write(tmp_path, "old.json", _receipt(PASS2))
    with pytest.raises(ValueError, match="new_path"):
        _call("showproof_compare", {"old_path": old})
    with pytest.raises(ValueError, match="boolean"):
        _call("showproof_compare",
              {"old_path": old, "new_path": old,
               "fail_on_regression": "yes"})
    with pytest.raises(ValueError, match="unknown argument"):
        _call("showproof_compare",
              {"old_path": old, "new_path": old, "claim_path": old})
    with pytest.raises(ValueError, match="not found"):
        _call("showproof_compare",
              {"old_path": old,
               "new_path": str(tmp_path / "missing")})
