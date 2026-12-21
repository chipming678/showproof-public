"""Loop cycle-45 tests: CI + GitHub Action adversarial round 2.

Found by attacking what earlier rounds left:

- The CI report emitters could destroy the proof they certify:
  `--junit note.txt` replaced verified evidence with JUnit XML and
  exited 0, `--sarif claim.json` destroyed the claim, junit==sarif
  silently kept only the second report, junit==history truncated
  the chain, and `--bundle <claim dir>` overwrote an evidence file
  named index.html. (Badge output was already protected; these
  were not.) A planted symlink at the junit/sarif path was
  followed, and a FIFO there hung the job forever.
- Log/annotation forging: a claim filename containing a newline
  printed raw in verify-dir errors, missing-claim errors and the
  evidence-bundle line, so a fork PR could forge GitHub workflow
  commands ("::error::", "::stop-commands::") at a line start;
  ESC sequences in detail text repainted the log.
- JUnit XML was not well-formed when task/name/detail carried
  control characters, and a lone surrogate in the task ("\\ud800")
  crashed the bundle/junit/summary writes with UnicodeEncodeError
  -- a PASS claim exited 2 in the action, which always bundles.
  (Contract update, loop59: a surrogate in a JSON claim file is
  now rejected loudly at load, exit 2; the emitters still sanitize
  surrogate-bearing legacy/direct-API data instead of crashing.)
- pre-commit: a dash-prefixed claim filename matched the hook but
  was forwarded as a flag (never checked); a value-less consumer
  `--bundle` ate the first claim filename as its value (silently
  skipped); CLAIM.JSON and symlinked claims never matched the
  hook at all.
- CI never validated .pre-commit-hooks.yaml with pre-commit's own
  schema, and the docs never explained continue-on-error.
"""
import json
import os
import re
import subprocess
import sys
import xml.etree.ElementTree as ET

import pytest

ROOT = os.path.join(os.path.dirname(__file__), "..")
sys.path.insert(0, os.path.join(ROOT, "src"))

from showproof.cli import main as cli_main  # noqa: E402
from showproof.precommit import _split  # noqa: E402
from showproof.precommit import main as precommit_main  # noqa: E402
from showproof.precommit import main_lint as precommit_lint  # noqa: E402
from showproof.report import (github_summary_md, junit_xml,  # noqa: E402
                              sarif_json, terminal_verdict,
                              write_bundle)


def _read(rel):
    with open(os.path.join(ROOT, rel), encoding="utf-8") as fh:
        text = fh.read()
    if rel == "skills/showproof/SKILL.md":
        # Skill split: core + per-task recipes; pins read the bundle.
        import glob as _glob
        for _f in sorted(_glob.glob(os.path.join(
                ROOT, "skills/showproof/recipes/*.md"))):
            with open(_f, encoding="utf-8") as fh:
                text += "\n" + fh.read()
    return text


def _claim(tmp_path, name="claim.json", checks=None, task="t"):
    (tmp_path / "note.txt").write_text("hello proof", encoding="utf-8")
    path = tmp_path / name
    path.write_text(json.dumps({
        "task": task,
        "checks": checks if checks is not None else [
            {"type": "file", "path": "note.txt",
             "contains": "hello proof"}],
    }), encoding="utf-8")
    return path


# ------------------------------------------- report output overwrite --

def test_junit_sarif_must_not_overwrite_claim_or_evidence(tmp_path,
                                                          monkeypatch):
    monkeypatch.chdir(tmp_path)
    claim = _claim(tmp_path)
    for flag, target in (("--junit", "note.txt"),
                         ("--sarif", "note.txt"),
                         ("--junit", "claim.json"),
                         ("--sarif", "./claim.json"),
                         ("--junit", "sub/../note.txt")):
        assert cli_main(["check", "claim.json", "--no-history",
                         flag, target]) == 2, (flag, target)
    assert (tmp_path / "note.txt").read_text() == "hello proof"
    assert json.loads(claim.read_text())["task"] == "t"


def test_report_outputs_must_not_overwrite_each_other_or_history(
        tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    _claim(tmp_path)
    hist = tmp_path / "hist.jsonl"
    hist.write_text("HISTORY\n", encoding="utf-8")
    assert cli_main(["check", "claim.json", "--no-history",
                     "--junit", "out.xml",
                     "--sarif", "out.xml"]) == 2
    assert not (tmp_path / "out.xml").exists()
    assert cli_main(["check", "claim.json",
                     "--history-file", "hist.jsonl",
                     "--junit", "hist.jsonl"]) == 2
    assert hist.read_text() == "HISTORY\n"
    # junit landing on a bundle file the bundle just wrote
    assert cli_main(["check", "claim.json", "--no-history",
                     "--bundle", "ev",
                     "--junit", "ev/index.html"]) == 2


def test_bad_report_path_fails_before_command_side_effects(
        tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    _claim(tmp_path, checks=[
        {"type": "command",
         "command": "touch side-effect.txt"}])
    assert cli_main(["check", "claim.json", "--no-history",
                     "--junit", "claim.json"]) == 2
    assert not (tmp_path / "side-effect.txt").exists()


def test_bundle_must_not_overwrite_evidence_named_like_bundle_files(
        tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "index.html").write_text("hello evidence",
                                         encoding="utf-8")
    (tmp_path / "claim.json").write_text(json.dumps({
        "task": "t",
        "checks": [{"type": "file", "path": "index.html",
                    "contains": "hello evidence"}]}),
        encoding="utf-8")
    assert cli_main(["check", "claim.json", "--no-history",
                     "--bundle", "."]) == 2
    assert (tmp_path / "index.html").read_text() == "hello evidence"
    # A normal bundle elsewhere still works.
    assert cli_main(["check", "claim.json", "--no-history",
                     "--bundle", "ev"]) == 0
    assert (tmp_path / "ev" / "index.html").is_file()


def test_verify_dir_report_must_not_overwrite_a_claim(tmp_path,
                                                      monkeypatch):
    monkeypatch.chdir(tmp_path)
    claims = tmp_path / "claims"
    claims.mkdir()
    _claim(claims, name="a.claim.json")
    assert cli_main(["verify-dir", "claims", "--no-history",
                     "--junit", "claims/a.claim.json"]) == 2
    assert json.loads((claims / "a.claim.json").read_text())["task"] == "t"


def test_planted_symlink_report_path_is_replaced_not_followed(
        tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    _claim(tmp_path)
    victim = tmp_path / "victim.txt"
    victim.write_text("VICTIM", encoding="utf-8")
    bundle = tmp_path / "ev"
    bundle.mkdir()
    for name in ("junit.xml", "showproof.sarif"):
        os.symlink(victim, bundle / name)
    assert cli_main(["check", "claim.json", "--no-history",
                     "--bundle", "ev",
                     "--junit", "ev/junit.xml",
                     "--sarif", "ev/showproof.sarif"]) == 0
    assert victim.read_text() == "VICTIM"
    for name in ("junit.xml", "showproof.sarif"):
        assert not (bundle / name).is_symlink()
        assert (bundle / name).is_file()


@pytest.mark.skipif(os.name != "posix", reason="FIFO requires POSIX (mkfifo)")
def test_fifo_report_path_errors_instead_of_hanging(tmp_path):
    _claim(tmp_path)
    os.mkfifo(tmp_path / "fifo.xml")
    env = dict(os.environ,
               PYTHONPATH=os.path.join(ROOT, "src"))
    proc = subprocess.run(
        [sys.executable, "-m", "showproof.cli", "check",
         str(tmp_path / "claim.json"), "--no-history",
         "--junit", str(tmp_path / "fifo.xml")],
        capture_output=True, text=True, timeout=30, env=env,
        cwd=tmp_path)
    assert proc.returncode == 2
    assert "not a regular file" in proc.stderr


# ------------------------------------------------- log/annotation safety --

def _assert_no_forged_command(text):
    for line in text.splitlines():
        assert not line.startswith("::"), repr(text)


def test_verify_dir_error_filename_cannot_forge_workflow_command(
        tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    claims = tmp_path / "claims"
    claims.mkdir()
    _claim(claims, name="a.claim.json")
    (claims / "bad\n::error::FORGED.claim.json").write_text(
        "{not json", encoding="utf-8")
    assert cli_main(["verify-dir", "claims", "--no-history"]) == 2
    _assert_no_forged_command(capsys.readouterr().out)


def test_missing_claim_path_cannot_forge_workflow_command(
        tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    assert cli_main(
        ["check", "nope\n::stop-commands::tok.claim.json",
         "--no-history"]) == 2
    _assert_no_forged_command(capsys.readouterr().err)


def test_terminal_verdict_escapes_controls_in_detail_and_name():
    out = terminal_verdict(
        {"task": "t", "checks": []},
        [{"type": "file", "name": "x\n::error::FORGED",
          "status": "fail",
          "detail": "bad\x1b[31mred\n::warning::FORGED",
          "duration_seconds": 0}])
    _assert_no_forged_command(out)
    assert "\x1b" not in out


def test_bundle_path_line_cannot_forge_workflow_command(
        tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    _claim(tmp_path)
    assert cli_main(["check", "claim.json", "--no-history",
                     "--bundle", "b\n::error::FORGED"]) == 0
    _assert_no_forged_command(capsys.readouterr().out)


# --------------------------------------------- junit / summary encoding --

def test_junit_xml_well_formed_with_controls_and_surrogates():
    xml = junit_xml(
        {"task": "t\x03\ud800", "checks": [{}]},
        [{"type": "file", "name": "n\x01", "status": "fail",
          "detail": "bad \x0b\x1f\udfff end",
          "evidence": {"x": "\x02"}, "duration_seconds": 0}])
    ET.fromstring(xml)  # must parse
    xml.encode("utf-8")  # and must be writable


def test_surrogate_claim_json_rejected_loudly_with_ci_outputs(
        tmp_path, monkeypatch, capsys):
    # Strict claim JSON (loop59): a lone surrogate in a JSON claim
    # file is not valid Unicode text, so the run is a loud exit 2
    # before any verdict -- never a sanitized PASS, and no CI
    # outputs are produced for a claim that never loaded.
    monkeypatch.chdir(tmp_path)
    (tmp_path / "note.txt").write_text("hello", encoding="utf-8")
    (tmp_path / "claim.json").write_text(
        '{"task":"t\\ud800x","checks":[{"type":"file",'
        '"path":"note.txt","contains":"hello"}]}', encoding="utf-8")
    summary = tmp_path / "summary.md"
    summary.write_text("", encoding="utf-8")
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    assert cli_main(["check", "claim.json", "--no-history",
                     "--bundle", "ev", "--junit", "ev/junit.xml",
                     "--sarif", "ev/showproof.sarif",
                     "--github-summary"]) == 2
    assert "error: claim.json: lone surrogate in claim JSON " \
           "string; not valid Unicode text" \
        in capsys.readouterr().err
    assert not (tmp_path / "ev").exists()
    assert summary.read_text(encoding="utf-8") == ""


def test_surrogate_results_sanitize_through_bundle_junit_summary(
        tmp_path):
    # The original crash coverage, via a legitimate path: claim
    # files reject surrogates, but legacy/direct-API results and
    # evidence strings can still carry them into the emitters.
    # Bundle/junit/sarif/summary must sanitize (U+FFFD / dropped),
    # stay parseable strict JSON/XML, and keep the PASS verdict --
    # never UnicodeEncodeError, never "\\ud800" escapes that strict
    # readers reject.
    claim = {"task": "t\ud800x",
             "checks": [{"type": "file", "name": "n\ud800",
                         "path": "note.txt"}]}
    results = [{"type": "file", "name": "n\ud800", "status": "pass",
                "detail": "ok \udfff detail",
                "evidence": {"note": "ev\ud800"},
                "duration_seconds": 0.1}]
    bundle = tmp_path / "ev"
    summary = write_bundle(claim, results, str(bundle))
    assert summary["verdict"] == "PASS"
    for name in ("index.html", "receipt.md"):
        text = (bundle / name).read_text(encoding="utf-8")
        assert "PASS" in text
        assert not re.search("[\ud800-\udfff]", text)
    receipt_raw = (bundle / "receipt.json").read_text(
        encoding="utf-8")
    assert "\\ud800" not in receipt_raw
    assert "\\udfff" not in receipt_raw
    receipt = json.loads(receipt_raw)
    assert receipt["verdict"] == "PASS"
    assert receipt["task"] == "t\ufffdx"
    assert receipt["checks"][0]["name"] == "n\ufffd"
    assert receipt["checks"][0]["evidence"] == {"note": "ev\ufffd"}

    xml = junit_xml(claim, results)
    ET.fromstring(xml)  # well-formed
    xml.encode("utf-8")  # writable
    assert not re.search("[\ud800-\udfff]", xml)

    sarif_raw = sarif_json(claim, results)
    assert "\\ud800" not in sarif_raw
    sarif = json.loads(sarif_raw)
    run = sarif["runs"][0]
    assert run["properties"]["verdict"] == "PASS"
    assert run["properties"]["task"] == "t\ufffdx"
    assert run["results"] == []

    md = github_summary_md(claim, results)
    md.encode("utf-8")
    assert "PASS" in md
    assert not re.search("[\ud800-\udfff]", md)


def test_summary_escapes_backticks_controls_and_html():
    md = github_summary_md(
        {"task": "x `unclosed <script>alert(1)</script> "
                 "[a](https://evil.example)",
         "checks": []},
        [{"type": "file", "name": "n", "status": "fail",
          "detail": "bad\x1b[31m\ud800", "duration_seconds": 0}])
    assert "\\`unclosed" in md
    assert "<script>" not in md
    assert "\\[a\\]" in md
    assert "\x1b" not in md
    md.encode("utf-8")


# ------------------------------------------------------------ pre-commit --

def test_precommit_dash_prefixed_claim_is_checked(tmp_path,
                                                  monkeypatch):
    monkeypatch.chdir(tmp_path)
    _claim(tmp_path, name="-dash.claim.json")
    assert precommit_main(["-dash.claim.json"]) == 0
    # lint mode too: warnings (1), not a usage error (2)
    assert precommit_lint(["-dash.claim.json"]) == 1


def test_precommit_value_flag_does_not_eat_claim_filename(
        tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    _claim(tmp_path, name="a.claim.json")
    flags, claims = _split(["--bundle", "a.claim.json"])
    assert claims == ["a.claim.json"]
    # The value-less flag is a loud usage error, never a silent skip.
    assert precommit_main(["--bundle", "a.claim.json"]) == 2
    # A real value still binds to the flag.
    flags, claims = _split(["--bundle", "evidence", "a.claim.json"])
    assert flags == ["--bundle", "evidence"]
    assert claims == ["a.claim.json"]


def test_precommit_manifest_matches_uppercase_and_symlink_claims():
    manifest = _read(".pre-commit-hooks.yaml")
    patterns = re.findall(r"files: '([^']+)'", manifest)
    assert len(patterns) == 2
    for pattern in patterns:
        rx = re.compile(pattern)
        for name in ("CLAIM.JSON", "x.claim.YAML", "dir/Claim.Yml",
                     "claim.json"):
            assert rx.search(name), (pattern, name)
        assert not rx.search("myclaim.json")
    assert manifest.count("types_or: [file, symlink]") == 2


# ------------------------------------------------------------- exit codes --

def test_verify_dir_exit_codes_mixed(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    claims = tmp_path / "claims"
    claims.mkdir()
    _claim(claims, name="a.claim.json")
    (claims / "b.claim.json").write_text(json.dumps({
        "task": "b",
        "checks": [{"type": "file", "path": "nope.txt"}]}),
        encoding="utf-8")
    assert cli_main(["verify-dir", "claims", "--no-history"]) == 1
    (claims / "c.claim.json").write_text("{bad", encoding="utf-8")
    assert cli_main(["verify-dir", "claims", "--no-history"]) == 2
    empty = tmp_path / "empty"
    empty.mkdir()
    assert cli_main(["verify-dir", "empty", "--no-history"]) == 2


# ------------------------------------------------------------ CI / docs --

def test_ci_validates_precommit_manifest_with_precommit_itself():
    ci = _read(os.path.join(".github", "workflows", "ci.yml"))
    assert "pre-commit validate-manifest .pre-commit-hooks.yaml" in ci


def test_docs_explain_continue_on_error_and_output_protection():
    docs = _read(os.path.join("docs", "integrations.md"))
    assert "continue-on-error: true" in docs
    assert "outputs.exit-code" in docs
    assert "must not overwrite the claim" in docs
