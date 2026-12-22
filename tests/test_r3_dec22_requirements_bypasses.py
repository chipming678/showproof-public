"""R3 Dec 22 requirements bypasses (round 3 follow-up).

Every surface that reads a requirements block must validate it
against the verdict/counts/checks/strength beside it:
not_proven > 0 never reads PASS in compare, history, PR
comment, or interrogate. Verify-dir snapshots manifests,
merges coverage from per-claim results, and labels
undeclared/pinned aggregates honestly. History/receipt writers
never write through a symlink onto the manifest. A forged
aggregate block or _proof_strength override cannot outrun the
partial cap, duplicated result names keep the worst status,
and the MCP builtin fallback carries the inline label/cap.
"""
import copy
import hashlib
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.claim import parse_claim  # noqa: E402
from showproof.cli import main as cli_main  # noqa: E402
from showproof.compare import compare_gate, compare_receipts  # noqa: E402
from showproof.history import _derived_verdict, _inconsistent  # noqa: E402
from showproof.mcp import _builtin_verify  # noqa: E402
from showproof.prcomment import PrCommentError, render_pr_comment  # noqa: E402
from showproof.report import summarize  # noqa: E402
from showproof.requirements import coverage  # noqa: E402

CHECKS = [
    {"type": "file", "name": "impl", "path": "out.txt",
     "contains": "ready"},
    {"type": "file", "name": "report", "path": "report.md",
     "contains": "done"},
]
REQS = [{"id": "REQ-1", "text": "impl ready"},
        {"id": "REQ-2", "text": "payment charges"}]
PARTIAL_MAP = [{"id": "REQ-1", "checks": ["impl", "report"]},
               {"id": "REQ-2", "not_proven": "no sandbox"}]
FULL_MAP = [{"id": "REQ-1", "checks": ["impl"]},
            {"id": "REQ-2", "checks": ["report"]}]


def _claim(mapping=PARTIAL_MAP):
    return parse_claim({
        "task": "checkout", "claim": "checkout ready",
        "checks": copy.deepcopy(CHECKS),
        "requirements": copy.deepcopy(REQS),
        "requirement_map": copy.deepcopy(mapping)})


def _results():
    return [{"type": c["type"], "name": c["name"],
             "status": "pass", "detail": "ok", "evidence": {}}
            for c in CHECKS]


def _partial_receipt():
    claim = _claim()
    results = _results() + [{
        "type": "requirement",
        "name": "requirement REQ-2: NOT PROVEN",
        "status": "fail", "detail": "NOT PROVEN",
        "evidence": {}}]
    summary = summarize(claim.to_dict(), results)
    assert summary["verdict"] == "PARTIAL"
    return summary


def _write_manifest_claim(tmp_path, name="claim.json",
                          mapping=PARTIAL_MAP, checks=None,
                          task="checkout"):
    raw = json.dumps({"requirements": REQS}).encode()
    (tmp_path / "requirements.json").write_bytes(raw)
    claim = {"task": task, "claim": "checkout ready",
             "checks": checks or copy.deepcopy(CHECKS[:1]),
             "requirements": {
                 "file": "requirements.json",
                 "sha256": hashlib.sha256(raw).hexdigest()},
             "requirement_map": copy.deepcopy(mapping)}
    path = tmp_path / name
    path.write_text(json.dumps(claim))
    return path


# --- compare / history / prcomment: not_proven > 0 never PASS ---

def test_compare_forged_pass_over_partial_block():
    honest = _partial_receipt()
    forged = copy.deepcopy(honest)
    # Strip the requirement FAIL row, flip verdict/counts.
    forged["checks"] = [c for c in forged["checks"]
                        if c["type"] != "requirement"]
    forged["verdict"] = "PASS"
    forged["passed"] = forged["total"] = len(forged["checks"])
    report = compare_receipts(honest, forged)
    assert report["new"]["verdict"] == "PARTIAL"
    assert report["new"]["inconsistent"] is True
    assert report["new"]["requirements"]["not_proven"] == 1
    assert compare_gate(report)[0] == 2


@pytest.mark.parametrize("mutate", [
    # status complete beside not_proven > 0
    lambda r: r["requirements"].update(status="complete",
                                       complete=True),
    # counts do not sum
    lambda r: r["requirements"].update(total=99),
    # items do not match counts
    lambda r: r["requirements"].update(items=[]),
    # strength above the partial cap (1/2 mapped -> 39)
    lambda r: r["proof_strength"].update(
        score=93, grade="excellent", weak=False, cap=None,
        components={"x": {"points": 93, "max": 100}}),
    # proven item whose named check vanished
    lambda r: r.update(checks=[c for c in r["checks"]
                               if c["name"] != "impl"]),
])
def test_compare_inconsistent_requirements_block(mutate):
    honest = _partial_receipt()
    forged = copy.deepcopy(honest)
    mutate(forged)
    report = compare_receipts(honest, forged)
    assert report["new"]["inconsistent"] is True
    assert report["new"]["verdict"] != "PASS"


def test_history_forged_pass_over_partial_block():
    honest = _partial_receipt()
    entry = {"verdict": "PASS", "passed": 2, "total": 2,
             "proof_strength": honest["proof_strength"]["score"],
             "requirements": {k: honest["requirements"][k]
                              for k in ("declared", "status",
                                        "total", "proven",
                                        "failed", "not_proven")},
             "checks": [{"type": c["type"], "name": c["name"],
                         "status": "pass"} for c in CHECKS]}
    assert _derived_verdict(entry) == "PARTIAL"
    assert _inconsistent(entry) is True
    # Counts-only entry, no check list at all.
    del entry["checks"]
    assert _derived_verdict(entry) == "PARTIAL"
    assert _inconsistent(entry) is True
    # Honest partial entry stays consistent.
    entry["verdict"] = "PARTIAL"
    entry["passed"], entry["total"] = 2, 3
    entry["checks"] = (
        [{"type": c["type"], "name": c["name"],
          "status": "pass"} for c in CHECKS]
        + [{"type": "requirement",
            "name": "requirement REQ-2: NOT PROVEN",
            "status": "fail"}])
    assert _derived_verdict(entry) == "PARTIAL"
    assert _inconsistent(entry) is False


def test_prcomment_refuses_pass_over_partial_block():
    honest = _partial_receipt()
    body = render_pr_comment(honest)
    assert "showproof: PARTIAL" in body
    assert "1 NOT PROVEN" in body
    forged = copy.deepcopy(honest)
    forged["verdict"] = "PASS"
    forged["checks"] = [c for c in forged["checks"]
                        if c["type"] != "requirement"]
    forged["passed"] = forged["total"] = len(forged["checks"])
    with pytest.raises(PrCommentError, match="never PASS"):
        render_pr_comment(forged)
    forged2 = copy.deepcopy(honest)
    forged2["requirements"]["status"] = "complete"
    with pytest.raises(PrCommentError, match="inconsistent"):
        render_pr_comment(forged2)


# --- interrogate ---

def test_interrogate_receipt_forged_pass_is_high_risk(tmp_path):
    from showproof.interrogate import _receipt_risks
    claim = _claim()
    receipt = _partial_receipt()
    receipt["verdict"] = "PASS"
    receipt["requirements"].update(
        status="complete", proven=2, not_proven=0,
        complete=True)
    receipt["requirements"]["items"][1] = {
        "id": "REQ-2", "text": "payment charges",
        "status": "proven", "checks": ["report"]}
    receipt["checks"] = [c for c in receipt["checks"]
                         if c["type"] != "requirement"]
    receipt["passed"] = receipt["total"] = len(receipt["checks"])
    path = tmp_path / "receipt.json"
    path.write_text(json.dumps(receipt))
    risks = _receipt_risks(str(path), claim)
    assert any(sev == "high" and "requirements" in detail
               for _a, _n, sev, detail in risks), risks


def test_interrogate_baseline_partial(tmp_path):
    from showproof.interrogate import interrogate_claim
    (tmp_path / "out.txt").write_text("ready\n")
    (tmp_path / "report.md").write_text("done\n")
    path = _write_manifest_claim(tmp_path, checks=CHECKS)
    report = interrogate_claim(str(path))
    assert report["baseline"]["verdict"] == "PARTIAL"
    assert report["ok"] is False
    assert report["requirements"]["not_proven"] == 1
    assert any("NOT PROVEN" in r["detail"]
               for r in report["risks"])


# --- summarize: forged aggregate / _proof_strength vs cap ---

def test_summarize_forged_aggregate_fails_closed():
    claim = {"task": "t", "checks": copy.deepcopy(CHECKS),
             "requirements": {
                 "declared": True, "status": "complete",
                 "source": "aggregate", "pinned": True,
                 "file": None, "sha256": None, "total": 1,
                 "proven": 1, "failed": 0, "not_proven": 0,
                 "complete": True,
                 "items": [{"id": "x:REQ-1", "text": "impl",
                            "status": "proven",
                            "checks": ["impl"]}]}}
    summary = summarize(claim, _results(), min_strength=80)
    assert summary["verdict"] == "FAIL"
    assert summary["requirements"]["status"] == "invalid"
    assert summary["proof_strength"]["score"] <= 49
    assert summary["strength_gate"]["passed"] is False


def test_summarize_override_beside_partial_cap():
    claim = _claim().to_dict()
    claim["_proof_strength"] = {
        "score": 93, "grade": "excellent", "weak": False,
        "components": {}, "suggestions": [], "cap": None}
    summary = summarize(claim, _results(), min_strength=80)
    assert summary["verdict"] == "PARTIAL"
    # 1/2 mapped: floor(79/2) = 39, override cannot outrun it.
    assert summary["proof_strength"]["score"] == 39
    assert summary["proof_strength"]["cap"]["points"] == 39
    assert summary["strength_gate"]["passed"] is False


def test_coverage_duplicate_name_worst_status():
    claim = _claim(FULL_MAP).to_dict()
    for order in (("pass", "fail"), ("fail", "pass"),
                  ("pass", "error"), ("error", "pass")):
        results = [{"name": "impl", "status": order[0]},
                   {"name": "impl", "status": order[1]},
                   {"name": "report", "status": "pass"}]
        cov = coverage(claim, results)
        assert cov["status"] == "failed", (order, cov)
        assert cov["proven"] == 1


# --- verify-dir ---

def _verify_dir(tmp_path, capsys, *extra):
    code = cli_main(["verify-dir", str(tmp_path), "--json",
                     "--no-history", *extra])
    out = capsys.readouterr()
    return code, json.loads(out.out), out.err


def test_verify_dir_command_only_partial_merges(tmp_path, capsys,
                                                monkeypatch):
    monkeypatch.chdir(tmp_path)
    # Command-only partial claim: no identity snapshot, used to
    # vanish from the aggregate merge entirely.
    (tmp_path / "a-claim.json").write_text(json.dumps({
        "task": "a", "checks": [{
            "type": "command", "name": "run",
            "command": f"{sys.executable} -c \"print('ok')\"",
            "stdout_contains": "ok"}],
        "requirements": REQS, "requirement_map": [
            {"id": "REQ-1", "checks": ["run"]},
            {"id": "REQ-2", "not_proven": "no sandbox"}]}))
    (tmp_path / "out.txt").write_text("ready\n")
    (tmp_path / "b-claim.json").write_text(json.dumps({
        "task": "b", "checks": [CHECKS[0]]}))
    code, receipt, _err = _verify_dir(tmp_path, capsys)
    assert code == 1
    assert receipt["verdict"] == "PARTIAL"
    req = receipt["requirements"]
    assert req["status"] == "partial"
    assert req["not_proven"] == 1
    assert req["undeclared_claims"] == 1
    assert req["pinned"] is False
    assert req["complete"] is False


def test_verify_dir_all_pinned_complete(tmp_path, capsys,
                                        monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "out.txt").write_text("ready\n")
    (tmp_path / "report.md").write_text("done\n")
    _write_manifest_claim(tmp_path, "a-claim.json",
                          mapping=FULL_MAP, checks=CHECKS)
    code, receipt, _err = _verify_dir(tmp_path, capsys)
    assert code == 0, receipt
    req = receipt["requirements"]
    assert req["status"] == "complete"
    assert req["pinned"] is True
    assert req["complete"] is True
    assert req["undeclared_claims"] == 0


def test_verify_dir_inline_plus_undeclared_incomplete(
        tmp_path, capsys, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "out.txt").write_text("ready\n")
    (tmp_path / "report.md").write_text("done\n")
    (tmp_path / "a-claim.json").write_text(json.dumps({
        "task": "a", "checks": CHECKS, "requirements": REQS,
        "requirement_map": FULL_MAP}))
    (tmp_path / "b-claim.json").write_text(json.dumps({
        "task": "b", "checks": [CHECKS[0]]}))
    code, receipt, _err = _verify_dir(
        tmp_path, capsys, "--min-strength", "90")
    req = receipt["requirements"]
    assert req["status"] == "incomplete"
    assert req["complete"] is False
    assert req["pinned"] is False
    assert req["undeclared_claims"] == 1
    # Aggregate cap 89 binds the gate and the exit code.
    assert receipt["proof_strength"]["score"] <= 89
    assert receipt["strength_gate"]["passed"] is False
    assert code == 1


def test_verify_dir_manifest_rewritten_before_turn(
        tmp_path, capsys, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "out.txt").write_text("ready\n")
    _write_manifest_claim(tmp_path, "b-claim.json")
    (tmp_path / "a-claim.json").write_text(json.dumps({
        "task": "a", "checks": [{
            "type": "command", "name": "mutate",
            "command": f"{sys.executable} -c \"open("
                       f"'requirements.json','w').write('x')\"",
            "stdout_not_contains": "Traceback"}]}))
    code, receipt, err = _verify_dir(tmp_path, capsys)
    assert code == 2
    assert receipt["verdict"] == "FAIL"


def test_verify_dir_manifest_rewritten_after_turn(
        tmp_path, capsys, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "out.txt").write_text("ready\n")
    _write_manifest_claim(tmp_path, "a-claim.json")
    (tmp_path / "b-claim.json").write_text(json.dumps({
        "task": "b", "checks": [{
            "type": "command", "name": "mutate",
            "command": f"{sys.executable} -c \"open("
                       f"'requirements.json','w').write('x')\"",
            "stdout_not_contains": "Traceback"}]}))
    code, receipt, err = _verify_dir(tmp_path, capsys)
    assert code == 2
    assert receipt["verdict"] != "PASS"


# --- history / receipt writers vs manifest ---

def test_receipt_out_symlink_never_writes_manifest(
        tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "out.txt").write_text("ready\n")
    (tmp_path / "report.md").write_text("done\n")
    path = _write_manifest_claim(tmp_path, mapping=FULL_MAP,
                                 checks=CHECKS)
    before = (tmp_path / "requirements.json").read_bytes()
    link = tmp_path / "receipt-link.json"
    link.symlink_to(tmp_path / "requirements.json")
    code = cli_main(["check", str(path), "--no-history",
                     "--receipt-out", str(link)])
    capsys.readouterr()
    assert code == 0
    assert (tmp_path / "requirements.json").read_bytes() == before
    assert not link.is_symlink()
    assert json.loads(link.read_text())["verdict"] == "PASS"


def test_history_symlink_swap_onto_manifest_skipped(
        tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "out.txt").write_text("ready\n")
    (tmp_path / "report.md").write_text("done\n")
    (tmp_path / "hist.jsonl").write_text("")
    checks = CHECKS + [{
        "type": "command", "name": "swap",
        "command": f"{sys.executable} -c \"import os; "
                   f"os.unlink('hist.jsonl'); "
                   f"os.symlink('requirements.json', "
                   f"'hist.jsonl')\"",
        "stdout_not_contains": "Traceback"}]
    mapping = [{"id": "REQ-1", "checks": ["impl", "swap"]},
               {"id": "REQ-2", "checks": ["report"]}]
    path = _write_manifest_claim(tmp_path, mapping=mapping,
                                 checks=checks)
    before = (tmp_path / "requirements.json").read_bytes()
    code = cli_main(["check", str(path),
                     "--history-file", "hist.jsonl"])
    out = capsys.readouterr()
    assert code == 0, out
    assert (tmp_path / "requirements.json").read_bytes() == before
    assert "history record skipped" in out.err


# --- MCP builtin signals ---

def _builtin_claim(mapping, tmp_path):
    (tmp_path / "out.txt").write_text("ready\n")
    (tmp_path / "report.md").write_text("done\n")
    return {"task": "checkout", "checks": [
        {"type": "file", "name": "impl",
         "path": str(tmp_path / "out.txt"), "contains": "ready"},
        {"type": "file", "name": "report",
         "path": str(tmp_path / "report.md"),
         "contains": "done"}],
        "requirements": copy.deepcopy(REQS),
        "requirement_map": copy.deepcopy(mapping)}


def test_mcp_builtin_inline_label_and_cap(tmp_path):
    out = _builtin_verify(_builtin_claim(FULL_MAP, tmp_path))
    assert out["verdict"] == "PASS"
    assert out["requirements"]["status"] == "complete"
    assert out["requirements"]["pinned"] is False
    assert out["strength_cap"]["points"] == 89
    assert any("self-declared" in n for n in out["non_claims"])


def test_mcp_builtin_partial_label_and_cap(tmp_path):
    out = _builtin_verify(_builtin_claim(PARTIAL_MAP, tmp_path))
    assert out["verdict"] == "PARTIAL"
    assert out["requirements"]["not_proven"] == 1
    assert out["strength_cap"]["points"] == 39
    assert any("NOT PROVEN" in n for n in out["non_claims"])


def test_mcp_builtin_not_declared_label(tmp_path):
    claim = _builtin_claim(FULL_MAP, tmp_path)
    del claim["requirements"], claim["requirement_map"]
    out = _builtin_verify(claim)
    assert out["requirements"]["status"] == "not_declared"
    assert out["strength_cap"] is None
    assert any("not declared" in n for n in out["non_claims"])


def test_verify_dir_cross_claim_evidence_flip_fails_requirement(
        tmp_path, capsys, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "out.txt").write_text("ready\n")
    (tmp_path / "report.md").write_text("done\n")
    _write_manifest_claim(tmp_path, "a-claim.json",
                          mapping=FULL_MAP, checks=CHECKS)
    (tmp_path / "b-claim.json").write_text(json.dumps({
        "task": "b", "checks": [{
            "type": "command", "name": "mutate",
            "command": f"{sys.executable} -c \"open("
                       f"'out.txt','w').write('gone')\"",
            "stdout_not_contains": "Traceback"}]}))
    code, receipt, _err = _verify_dir(tmp_path, capsys)
    assert code == 1
    assert receipt["verdict"] == "FAIL"
    req = receipt["requirements"]
    assert req["status"] == "failed"
    assert req["failed"] == 1
    assert req["complete"] is False
