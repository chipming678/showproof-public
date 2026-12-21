"""Loop283 settle: CLI claim-dir history guard parity with MCP r11.

Defect proven before fixing: the CLI output guard protected only
the cwd history (or the explicit --history-file). With cwd !=
claim dir, `check sub/claim.json --sarif
sub/.showproof/history.jsonl` replaced the committed recorded
verdicts with SARIF and exited 0 under PASS; an explicit
--history-file elsewhere (or --no-history naming one) left even
the cwd history replaceable. MCP closed its side in loop279.

Fix: _assert_outputs_safe protects every history file wherever
recorded verdicts live -- cwd, explicit --history-file, each
claim directory's .showproof/history.jsonl (verify-dir passes
every claim), and included suites' directories -- against every
replace writer (junit/sarif/badge/bundle receipts), the bundle
directory itself, and the GitHub-summary append, preflighted
before any check runs, refusing with the fix named. The history
append itself stays exempt: appending verdicts to a named
history file is its job.

Audit pinned sound: a symlinked output entry pointing at the
history is replaced by the no-follow writer, never followed, so
it stays allowed with the history intact; bundle=.showproof/
(receipts beside the history) and badge -o .showproof/badge.svg
touch no verdicts and stay allowed; watch's only output is the
history append. Anchors unchanged: demo 98, junk 100, templates
91/100/95/91/80/87, raw cap 49 (asserted by the anchor suites).
"""
import json
import os
import sys
from types import SimpleNamespace

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.cli import _assert_outputs_safe  # noqa: E402
from showproof.cli import main as cli_main  # noqa: E402

HISTORY = '{"verdict": "PASS"}\n'


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    monkeypatch.delenv("SHOWPROOF_NO_HISTORY", raising=False)
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)


def _layout(tmp_path, monkeypatch, marker=False):
    """cwd/ beside sub/claim.json with committed claim history."""
    cwd = tmp_path / "cwd"
    sub = tmp_path / "sub"
    (sub / ".showproof").mkdir(parents=True)
    cwd.mkdir()
    (sub / ".showproof" / "history.jsonl").write_text(HISTORY)
    (sub / "ev.txt").write_text("hi\n")
    checks = [{"type": "file", "path": "ev.txt",
               "contains": "hi"}]
    if marker:
        checks.append({
            "type": "command",
            "command": f"touch {tmp_path / 'marker'}; echo hi",
            "stdout_contains": "hi"})
    (sub / "claim.json").write_text(json.dumps(
        {"task": "t", "checks": checks}))
    monkeypatch.chdir(cwd)
    return cwd, sub, sub / ".showproof" / "history.jsonl"


def test_check_reports_cannot_replace_claim_dir_history(
        tmp_path, monkeypatch, capsys):
    _cwd, _sub, history = _layout(tmp_path, monkeypatch,
                                  marker=True)
    for flag in ("--sarif", "--junit"):
        assert cli_main(["check", "../sub/claim.json",
                         flag, str(history)]) == 2
        err = capsys.readouterr().err
        assert "claim directory's history file" in err
        assert f"choose a different {flag} path" in err
    # Preflighted: no check ran, verdicts intact.
    assert not (tmp_path / "marker").exists()
    assert history.read_text() == HISTORY


def test_cwd_and_claim_history_protected_when_append_elsewhere(
        tmp_path, monkeypatch, capsys):
    cwd, _sub, history = _layout(tmp_path, monkeypatch)
    (cwd / ".showproof").mkdir()
    cwd_history = cwd / ".showproof" / "history.jsonl"
    cwd_history.write_text(HISTORY)
    for extra in (["--history-file", "elsewhere.jsonl"],
                  ["--no-history",
                   "--history-file", "elsewhere.jsonl"],
                  ["--no-history"]):
        for target in (cwd_history, history):
            assert cli_main(["check", "../sub/claim.json",
                             *extra, "--junit",
                             str(target)]) == 2, (extra, target)
            assert "must not overwrite" in \
                capsys.readouterr().err
    assert cwd_history.read_text() == HISTORY
    assert history.read_text() == HISTORY


def test_badge_and_bundle_cannot_replace_claim_dir_history(
        tmp_path, monkeypatch, capsys):
    _cwd, sub, history = _layout(tmp_path, monkeypatch,
                                 marker=True)
    assert cli_main(["badge", "../sub/claim.json",
                     "-o", str(history)]) == 2
    assert "claim directory's history file" in \
        capsys.readouterr().err
    for argv in (["check", "../sub/claim.json",
                  "--bundle", str(history)],
                 ["badge", "../sub/claim.json",
                  "--bundle", str(history)],
                 ["fix", "../sub/claim.json",
                  "--bundle", str(history)]):
        assert cli_main(argv) == 2, argv
        err = capsys.readouterr().err
        assert "history file" in err and "--bundle" in err
    assert not (tmp_path / "marker").exists()
    assert history.read_text() == HISTORY
    # No history yet: the bundle writer must not create a
    # directory named history.jsonl where verdicts belong.
    fresh = tmp_path / "fresh"
    fresh.mkdir()
    (fresh / "ev.txt").write_text("hi\n")
    (fresh / "claim.json").write_text(json.dumps(
        {"task": "t", "checks": [
            {"type": "file", "path": "ev.txt",
             "contains": "hi"}]}))
    target = fresh / ".showproof" / "history.jsonl"
    assert cli_main(["check", "../fresh/claim.json",
                     "--bundle", str(target)]) == 2
    assert "not the history file" in capsys.readouterr().err
    assert not target.exists()


def test_verify_dir_outputs_cannot_replace_claims_history(
        tmp_path, monkeypatch, capsys):
    cwd = tmp_path / "cwd"
    claims = tmp_path / "claims"
    (claims / ".showproof").mkdir(parents=True)
    cwd.mkdir()
    history = claims / ".showproof" / "history.jsonl"
    history.write_text(HISTORY)
    (claims / "ev.txt").write_text("hi\n")
    (claims / "a.claim.json").write_text(json.dumps(
        {"task": "t", "checks": [
            {"type": "command",
             "command": f"touch {tmp_path / 'marker'}; echo hi",
             "stdout_contains": "hi"}]}))
    monkeypatch.chdir(cwd)
    for argv in (["verify-dir", "../claims",
                  "--junit", str(history)],
                 ["verify-dir", "../claims",
                  "--sarif", str(history)],
                 ["verify-dir", "../claims",
                  "--bundle", str(history)]):
        assert cli_main(argv) == 2, argv
        assert "history file" in capsys.readouterr().err
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(history))
    assert cli_main(["verify-dir", "../claims",
                     "--github-summary"]) == 2
    assert "history file" in capsys.readouterr().err
    assert not (tmp_path / "marker").exists()
    assert history.read_text() == HISTORY


def test_summary_append_cannot_land_in_claim_dir_history(
        tmp_path, monkeypatch, capsys):
    _cwd, _sub, history = _layout(tmp_path, monkeypatch,
                                  marker=True)
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(history))
    assert cli_main(["check", "../sub/claim.json",
                     "--github-summary"]) == 2
    err = capsys.readouterr().err
    assert "claim directory's history file" in err
    assert "drop --github-summary" in err
    # Via a symlink spelling too: appends follow links.
    link = tmp_path / "summary-link"
    os.symlink(history, link)
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(link))
    assert cli_main(["check", "../sub/claim.json",
                     "--github-summary"]) == 2
    capsys.readouterr()
    assert not (tmp_path / "marker").exists()
    assert history.read_text() == HISTORY


def test_symlink_and_hardlink_spellings(
        tmp_path, monkeypatch, capsys):
    cwd, sub, history = _layout(tmp_path, monkeypatch)
    # Symlinked parent into the claim dir.
    os.symlink(sub, tmp_path / "link")
    assert cli_main(
        ["check", "../sub/claim.json", "--sarif",
         str(tmp_path / "link" / ".showproof"
             / "history.jsonl")]) == 2
    capsys.readouterr()
    # Hardlink alias of the history file.
    alias = tmp_path / "alias.jsonl"
    os.link(history, alias)
    assert cli_main(["check", "../sub/claim.json",
                     "--junit", str(alias)]) == 2
    capsys.readouterr()
    # History entry is itself a symlink: neither the entry nor
    # its target may be replaced.
    target = tmp_path / "real-history.jsonl"
    target.write_text(HISTORY)
    history.unlink()
    os.symlink(target, history)
    for victim in (history, target):
        assert cli_main(["check", "../sub/claim.json",
                         "--sarif", str(victim)]) == 2
        capsys.readouterr()
    assert target.read_text() == HISTORY
    # Pinned sound: a symlinked output entry pointing at the
    # history is replaced by the no-follow writer, not
    # followed -- allowed, history intact.
    out = cwd / "out.xml"
    os.symlink(history, out)
    assert cli_main(["check", "../sub/claim.json",
                     "--junit", str(out)]) == 0
    capsys.readouterr()
    assert not out.is_symlink()
    assert target.read_text() == HISTORY


def test_included_suite_dir_history_protected(
        tmp_path, monkeypatch, capsys):
    _cwd, sub, _history = _layout(tmp_path, monkeypatch)
    shared = tmp_path / "shared"
    (shared / ".showproof").mkdir(parents=True)
    shared_history = shared / ".showproof" / "history.jsonl"
    shared_history.write_text(HISTORY)
    (shared / "suite.json").write_text(json.dumps({"checks": [
        {"type": "file", "path": "ev.txt", "contains": "hi"}]}))
    (shared / "ev.txt").write_text("hi\n")
    (sub / "claim.json").write_text(json.dumps(
        {"task": "t", "include": ["../shared/suite.json"],
         "checks": [{"type": "file", "path": "ev.txt",
                     "contains": "hi"}]}))
    assert cli_main(["check", "../sub/claim.json",
                     "--sarif", str(shared_history)]) == 2
    assert "history file" in capsys.readouterr().err
    assert shared_history.read_text() == HISTORY


def test_history_append_to_claim_dir_history_still_works(
        tmp_path, monkeypatch, capsys):
    _cwd, _sub, history = _layout(tmp_path, monkeypatch)
    # Explicitly naming the claim history as the history file
    # appends verdicts there -- its job, on check and fix.
    assert cli_main(["check", "../sub/claim.json",
                     "--history-file", str(history)]) == 0
    capsys.readouterr()
    lines = history.read_text().splitlines()
    assert lines[0] == HISTORY.strip() and len(lines) == 2
    assert cli_main(["fix", "../sub/claim.json",
                     "--history-file", str(history)]) == 0
    capsys.readouterr()
    assert len(history.read_text().splitlines()) == 3
    # Watch's only output is that same append: the guard
    # passes it (watch itself would loop, so judge the guard).
    args = SimpleNamespace(history_file=str(history),
                           no_history=False)
    _assert_outputs_safe(args, ["../sub/claim.json"])


def test_outputs_beside_history_still_work(
        tmp_path, monkeypatch, capsys):
    _cwd, sub, history = _layout(tmp_path, monkeypatch)
    # Documented badge slot beside the history.
    assert cli_main(
        ["badge", "../sub/claim.json", "-o",
         str(sub / ".showproof" / "badge.svg")]) == 0
    capsys.readouterr()
    # Bundle receipts beside the history touch no verdicts.
    assert cli_main(["check", "../sub/claim.json",
                     "--bundle", str(sub / ".showproof")]) == 0
    capsys.readouterr()
    assert (sub / ".showproof" / "index.html").is_file()
    assert history.read_text() == HISTORY
    # Ordinary report elsewhere, default cwd history append.
    assert cli_main(["check", "../sub/claim.json",
                     "--junit", "out.xml"]) == 0
    capsys.readouterr()
    assert history.read_text() == HISTORY
