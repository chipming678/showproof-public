"""Blind weak-model eval gaps (Dec 20, Gemini flash-lite, fresh
rivers document + backup file-automation tasks): both runs
overwrote the init template wholesale, ran `check` right after an
interrogate baseline FAIL (which named no failing check, so check
was the only way to see what failed), and edited claim bounds
instead of the work after a check FAIL. Tool messages now carry
the fix at the moment of temptation."""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof import cli
from showproof.interrogate import format_interrogate, interrogate_claim


def _claim(tmp_path, checks):
    (tmp_path / "claim.json").write_text(json.dumps(
        {"task": "t", "claim": "c", "checks": checks}))
    return str(tmp_path / "claim.json")


def test_interrogate_baseline_fail_names_checks(tmp_path):
    (tmp_path / "report.md").write_text("# Overview\nshort\n")
    path = _claim(tmp_path, [
        {"type": "document", "path": "report.md", "min_words": 400},
        {"type": "file", "path": "report.md", "min_bytes": 5}])
    report = interrogate_claim(path)
    assert report["baseline"]["verdict"] == "FAIL"
    failures = report["baseline"]["failures"]
    assert [f["type"] for f in failures] == ["document"]
    assert "400" in failures[0]["failures"][0]
    text = format_interrogate(report)
    assert "[FAIL] document:" in text
    assert "Do not run check yet" in text


def test_init_tip_says_edit_in_place(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    assert cli.main(["init", "claim.json", "--template",
                     "document"]) == 0
    out = capsys.readouterr().out
    assert "in place (never rewrite it wholesale)" in out


def test_check_fail_footer_says_fix_work_first(
        tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "report.md").write_text("short\n")
    _claim(tmp_path, [{"type": "document", "path": "report.md",
                       "min_words": 400}])
    assert cli.main(["check", "claim.json"]) == 1
    out = capsys.readouterr().out
    assert "Fix the failing checks' work first" in out
    assert "(claim only if check wrong)" in out


def test_short_document_is_not_visual(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "report.md").write_text("# Overview\n" + "word " * 500)
    _claim(tmp_path, [{"type": "document", "path": "report.md",
                       "min_words": 400}])
    claim = json.loads((tmp_path / "claim.json").read_text())
    claim["task"] = "Write a short research note on rivers"
    (tmp_path / "claim.json").write_text(json.dumps(claim))
    cli.main(["lint", "claim.json"])
    assert "sounds visual" not in capsys.readouterr().out
