"""Perf round 3 guards: lazy startup imports, identical output.

Profile (swarm load, mins of repeated runs): --version ~95ms,
lint/explain ~145-155ms, small check ~206ms, dominated by import
weight paid before any work -- cli eagerly loaded badge/chain/
history/report (shutil/lzma, html, urllib.parse, strength's
ast/shlex), claim loaded urllib.request (http.client/email) for
one pathname2url call, and report loaded html/shutil/quote/
strength for bundle-only code paths. Those imports now happen
inside the handlers/functions that use them.

Subprocess tests, because this process may already have the heavy
modules loaded by another test module. They pin *which* modules
are absent, not wall-clock times (noisy under load).
"""
import os
import subprocess
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

ROOT = os.path.join(os.path.dirname(__file__), "..")


def _py(code):
    env = dict(os.environ)
    env["PYTHONPATH"] = os.path.join(ROOT, "src")
    return subprocess.run([sys.executable, "-c", code],
                          capture_output=True, text=True, env=env,
                          timeout=60)


def test_import_cli_and_build_parser_stay_lazy():
    proc = _py(
        "import sys\n"
        "import showproof.cli as cli\n"
        "heavy = [m for m in ('showproof.badge', 'showproof.chain',"
        " 'showproof.history', 'showproof.report', 'showproof.checks',"
        " 'showproof.claim', 'shutil', 'html', 'urllib.request')"
        " if m in sys.modules]\n"
        "assert not heavy, heavy\n"
        # build_parser may pull shutil via argparse's help formatter"
        # (unavoidable), but never showproof's own heavy modules.
        "cli.build_parser()\n"
        "heavy = [m for m in ('showproof.badge', 'showproof.chain',"
        " 'showproof.history', 'showproof.report', 'showproof.checks',"
        " 'showproof.claim', 'html', 'urllib.request')"
        " if m in sys.modules]\n"
        "assert not heavy, heavy\n"
        # The spelled-out default must never drift from history's.
        "from showproof.history import DEFAULT_HISTORY\n"
        "assert cli.DEFAULT_HISTORY == DEFAULT_HISTORY\n")
    assert proc.returncode == 0, proc.stdout + proc.stderr


def test_import_claim_skips_urllib_request():
    proc = _py(
        "import sys\n"
        "from showproof.claim import _rebase_file_url\n"
        "assert 'urllib.request' not in sys.modules\n"
        # The deferred pathname2url still does its one job.
        "out = _rebase_file_url('file:my page.html', '/tmp/suite dir')\n"
        "assert out == 'file:///tmp/suite%20dir/my%20page.html', out\n"
        "assert _rebase_file_url('file:///abs.html', '/x') == "
        "'file:///abs.html'\n")
    assert proc.returncode == 0, proc.stdout + proc.stderr


def test_import_report_and_history_stay_lazy():
    proc = _py(
        "import sys\n"
        "import showproof.history\n"  # imports report.summarize
        "heavy = [m for m in ('shutil', 'html', 'urllib.parse',"
        " 'showproof.strength', 'lzma') if m in sys.modules]\n"
        "assert not heavy, heavy\n")
    assert proc.returncode == 0, proc.stdout + proc.stderr


def test_report_renderers_unchanged_after_deferred_imports(tmp_path):
    from showproof.report import (github_summary_md, json_report,
                                  markdown_receipt, sarif_report,
                                  terminal_verdict, write_bundle)
    claim = {"task": "t <b>", "claim": "c", "checks": [
        {"type": "file", "name": "f", "path": "out.txt"}]}
    results = [{"type": "file", "name": "f", "status": "pass",
                "detail": "ok", "evidence": {"path": __file__},
                "duration_seconds": 0.01}]
    assert "Verdict: PASS (1/1" in terminal_verdict(claim, results)
    assert '"verdict": "PASS"' in json_report(claim, results)
    assert "showproof receipt: PASS" in markdown_receipt(claim, results)
    assert "showproof: PASS" in github_summary_md(claim, results)
    assert sarif_report(claim, results)["runs"][0]["results"] == []
    bundle = write_bundle(claim, results, str(tmp_path / "bundle"))
    assert bundle["verdict"] == "PASS"
    assert (tmp_path / "bundle" / "index.html").is_file()
    assert bundle["evidence_files"]  # shutil copy path exercised
