"""Loop 132: CLI round 5 -- output collisions.

MCP round 6 refused sarif/junit inside the outdir bundle (they
overwrote the bundle's evidence copy after the receipt hashed it,
under PASS); the CLI kept that hole and had append-shaped
siblings MCP lacks. Proven before fixing, all exit 0 PASS unless
noted: `check --bundle B --sarif B/evidence/ev.txt` (also junit,
badge -o, $GITHUB_STEP_SUMMARY) replaced/appended into the bundle
evidence copy; `--history-file ev.txt` / claim.json and
$GITHUB_STEP_SUMMARY=ev.txt appended into the verified evidence /
claim; summary == junit/history corrupted the other report;
badge/fix/watch history aimed at evidence appended into it;
verify-dir junit inside the aggregate or per-claim bundle did the
same. Directory/FIFO/blocked-parent outputs only failed in the
writer after command checks ran, and a FIFO summary target hung.
`elsewhere/../report.sarif` died ENOENT after the verdict (writers
temp beside the lexical parent). All are now refused pre-check
(exit 2, no command side effects), symlink/../case-fold aware.

One deliberate exception: junit.xml/showproof.sarif at the bundle
root are the GitHub Action's documented defaults, so those two
canonical slots stay allowed; every other name inside a bundle
(including badge/history/summary, and the default history when
--bundle is the cwd) is refused with a beside-the-bundle message.

Probed sound and pinned: canonical bundle-root reports with the
receipt hash intact, a report symlink *to* the bundle (no-follow
writer replaces the entry), --no-history/--dry-run with a
history-file naming evidence (nothing appended), bundle/junit
inside the verify-dir claims tree re-running clean, init --from
through a symlinked parent, log reading a claim as history
(read-only), unknown-flag suggestions, combined short values
(-oFILE/-n5), abbreviations, repeated flags last-wins.
"""
import hashlib
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.cli import main  # noqa: E402


@pytest.fixture()
def work(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SHOWPROOF_NO_HISTORY", "1")
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    (tmp_path / "ev.txt").write_text("evidence-body\n")
    claim = {"task": "t", "checks": [
        {"type": "file", "path": "ev.txt",
         "contains": "evidence-body"},
        {"type": "command", "command": [
            sys.executable, "-c",
            "open('RAN', 'w').write('x')"]}]}
    (tmp_path / "claim.json").write_text(json.dumps(claim))
    return tmp_path


def run(args, capsys):
    try:
        code = main(args)
    except SystemExit as exc:
        code = exc.code
    out, err = capsys.readouterr()
    return code, out, err


def assert_refused(work, capsys, args, env=None, monkeypatch=None):
    if env and monkeypatch:
        for key, value in env.items():
            monkeypatch.setenv(key, value)
    code, out, err = run(args, capsys)
    assert code == 2, (args, out, err)
    assert not (work / "RAN").exists(), args  # refused pre-check
    assert (work / "ev.txt").read_text() == "evidence-body\n"
    return err


def symlink(target, link):
    try:
        os.symlink(target, link)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks unavailable")


# ------------------------------------------- report inside bundle

@pytest.mark.parametrize("flag", ["--sarif", "--junit"])
@pytest.mark.parametrize("inside", [
    "B/evidence/ev.txt", "B/evidence/report.out", "B/report.out",
    "B/custom.xml", "B/check-0/image-ev.txt", "B/evidence", "B",
])
def test_report_at_or_inside_bundle_refused(work, capsys, flag,
                                            inside):
    err = assert_refused(work, capsys, [
        "check", "claim.json", "--bundle", "B", flag, inside])
    assert "inside it" in err
    assert not (work / "B").exists()


def test_report_inside_bundle_spellings(work, capsys):
    (work / "B").mkdir()
    symlink(work / "B", work / "link")
    for spelling in ("elsewhere/../B/evidence/ev.txt",
                     "link/evidence/ev.txt",
                     "b/EVIDENCE/EV.TXT"):
        err = assert_refused(work, capsys, [
            "check", "claim.json", "--bundle", "B",
            "--sarif", spelling])
        assert "inside it" in err
    # A report path that IS a symlink to the bundle is replaced
    # entry-wise by the no-follow writer; the bundle stays intact.
    code, out, err = run([
        "check", "claim.json", "--bundle", "B",
        "--sarif", "link"], capsys)
    assert code == 0, err
    assert not (work / "link").is_symlink()
    assert (work / "B" / "evidence" / "ev.txt").read_text() == \
        "evidence-body\n"


def test_canonical_bundle_root_reports_still_write(work, capsys):
    code, out, err = run([
        "check", "claim.json", "--bundle", "B",
        "--junit", "B/junit.xml",
        "--sarif", "B/showproof.sarif"], capsys)
    assert code == 0, err
    receipt = json.loads((work / "B" / "receipt.json").read_text())
    copied = work / "B" / "evidence" / "ev.txt"
    assert receipt["evidence_sha256"]["evidence/ev.txt"] == \
        hashlib.sha256(copied.read_bytes()).hexdigest()


def test_badge_and_history_inside_bundle_refused(work, capsys,
                                                 monkeypatch):
    for args in (["badge", "claim.json", "--bundle", "B",
                  "-o", "B/evidence/ev.txt"],
                 ["badge", "claim.json", "--bundle", "B",
                  "-o", "B/badge.svg"]):
        err = assert_refused(work, capsys, args)
        assert "inside it" in err
    monkeypatch.setenv("SHOWPROOF_NO_HISTORY", "0")
    err = assert_refused(work, capsys, [
        "check", "claim.json", "--bundle", "B",
        "--history-file", "B/history.jsonl"])
    assert "inside it" in err
    # Default history + --bundle . : the history file would sit
    # inside the bundle; the message names the way out.
    err = assert_refused(work, capsys, [
        "check", "claim.json", "--bundle", "."])
    assert "--no-history" in err


# ---------------------------------------------- append collisions

@pytest.mark.parametrize("target", ["ev.txt", "claim.json",
                                    "./ev.txt", "sub/../ev.txt"])
def test_history_onto_proof_refused(work, capsys, monkeypatch,
                                    target):
    monkeypatch.setenv("SHOWPROOF_NO_HISTORY", "0")
    err = assert_refused(work, capsys, [
        "check", "claim.json", "--history-file", target])
    assert "must not overwrite" in err


def test_history_symlink_and_hardlink_onto_evidence(work, capsys,
                                                    monkeypatch):
    monkeypatch.setenv("SHOWPROOF_NO_HISTORY", "0")
    symlink(work / "ev.txt", work / "hist-link")
    assert_refused(work, capsys, [
        "check", "claim.json", "--history-file", "hist-link"])
    try:
        os.link(work / "ev.txt", work / "hist-hard")
    except OSError:
        pytest.skip("hardlinks unavailable")
    assert_refused(work, capsys, [
        "check", "claim.json", "--history-file", "hist-hard"])


@pytest.mark.parametrize("target", [
    "ev.txt", "claim.json", "B/evidence/ev.txt"])
def test_github_summary_onto_proof_refused(work, capsys,
                                           monkeypatch, target):
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", target)
    assert_refused(work, capsys, [
        "check", "claim.json", "--bundle", "B",
        "--github-summary"])


@pytest.mark.parametrize("extra,env", [
    (["--junit", "r.xml"], {"GITHUB_STEP_SUMMARY": "r.xml"}),
    (["--sarif", "r.sarif"], {"GITHUB_STEP_SUMMARY": "r.sarif"}),
    (["--history-file", "h.jsonl"],
     {"GITHUB_STEP_SUMMARY": "h.jsonl",
      "SHOWPROOF_NO_HISTORY": "0"}),
])
def test_github_summary_onto_other_report_refused(
        work, capsys, monkeypatch, extra, env):
    assert_refused(work, capsys, [
        "check", "claim.json", "--github-summary"] + extra,
        env=env, monkeypatch=monkeypatch)


def test_badge_fix_watch_history_onto_evidence(work, capsys,
                                               monkeypatch):
    monkeypatch.setenv("SHOWPROOF_NO_HISTORY", "0")
    for args in (["badge", "claim.json", "-o", "badge.svg",
                  "--history-file", "ev.txt"],
                 ["fix", "claim.json",
                  "--history-file", "ev.txt"],
                 ["fix", "claim.json",
                  "--history-file", "claim.fixed.json"],
                 ["fix", "claim.json", "--bundle", "B",
                  "--history-file", "B/evidence/ev.txt"],
                 ["watch", "claim.json",
                  "--history-file", "ev.txt"]):
        assert_refused(work, capsys, args)


def test_no_history_and_dry_run_append_nothing(work, capsys):
    for args in (["check", "claim.json", "--no-history",
                  "--history-file", "ev.txt"],
                 ["check", "claim.json", "--dry-run",
                  "--history-file", "ev.txt"]):
        code, out, err = run(args, capsys)
        assert code == 0, err
        assert (work / "ev.txt").read_text() == "evidence-body\n"


# ------------------------------------------------------ verify-dir

@pytest.fixture()
def claims(work):
    directory = work / "claims"
    directory.mkdir()
    (directory / "ev.txt").write_text("evidence-body\n")
    (directory / "a-claim.json").write_text(json.dumps({
        "task": "t", "checks": [
            {"type": "file", "path": "ev.txt",
             "contains": "evidence"},
            {"type": "command", "command": [
                sys.executable, "-c",
                "open('RAN', 'w').write('x')"]}]}))
    return directory


@pytest.mark.parametrize("args", [
    ["verify-dir", "claims", "--bundle", "B",
     "--junit", "B/evidence/ev.txt"],
    ["verify-dir", "claims", "--bundle", "B",
     "--junit", "B/0-a-claim/evidence/ev.txt"],
    ["verify-dir", "claims", "--bundle", "B",
     "--sarif", "B/0-a-claim/report.sarif"],
    ["verify-dir", "claims", "--junit", "r.xml",
     "--github-summary"],
])
def test_verify_dir_output_collisions(work, claims, capsys,
                                      monkeypatch, args):
    if "--github-summary" in args:
        monkeypatch.setenv("GITHUB_STEP_SUMMARY", "r.xml")
    code, out, err = run(args, capsys)
    assert code == 2, (out, err)
    assert not (work / "RAN").exists()


def test_verify_dir_canonical_and_in_tree_outputs_rerun(
        work, claims, capsys):
    # Canonical aggregate slots (the Action's claims-dir mode).
    code, out, err = run([
        "verify-dir", "claims", "--bundle", "B",
        "--junit", "B/junit.xml",
        "--sarif", "B/showproof.sarif"], capsys)
    assert code == 0, err
    # Bundle/report inside the scanned tree, non-claim-shaped:
    # the next plain run must not ingest them as claims.
    code, out, err = run([
        "verify-dir", "claims", "--bundle", "claims/bundle",
        "--junit", "claims/report.xml"], capsys)
    assert code == 0, err
    code, out, err = run(["verify-dir", "claims"], capsys)
    assert code == 0, err


# ------------------------------------------- preflight shape errors

@pytest.mark.parametrize("args,setup", [
    (["check", "claim.json", "--junit", "adir"], "dir"),
    (["check", "claim.json", "--bundle", "ev.txt"], None),
    (["check", "claim.json", "--bundle", "ev.txt/sub"], None),
    (["check", "claim.json", "--junit", "ev.txt/x.xml"], None),
    (["badge", "claim.json", "-o", "adir"], "dir"),
    (["check", "claim.json", "--bundle", "B"], "evidence-file"),
])
def test_bad_output_shape_refused_before_checks(work, capsys,
                                                args, setup):
    if setup == "dir":
        (work / "adir").mkdir()
    elif setup == "evidence-file":
        (work / "B").mkdir()
        (work / "B" / "evidence").write_text("blocked")
    assert_refused(work, capsys, args)


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="mkfifo unavailable on this platform")
@pytest.mark.parametrize("args,env", [
    (["check", "claim.json", "--junit", "fifo"], None),
    (["badge", "claim.json", "-o", "fifo"], None),
    (["check", "claim.json", "--github-summary"],
     {"GITHUB_STEP_SUMMARY": "fifo"}),
])
def test_fifo_output_refused_before_checks(work, capsys,
                                           monkeypatch, args, env):
    os.mkfifo(work / "fifo")
    assert_refused(work, capsys, args, env=env,
                   monkeypatch=monkeypatch)


def test_github_summary_missing_parent_refused(work, capsys,
                                               monkeypatch):
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", "nope/summary.md")
    assert_refused(work, capsys, [
        "check", "claim.json", "--github-summary"])


def test_dotdot_report_spelling_normalised(work, capsys):
    code, out, err = run([
        "check", "claim.json", "--sarif",
        "elsewhere/../report.sarif"], capsys)
    assert code == 0, err
    assert (work / "report.sarif").is_file()
    # ./- still names the literal file.
    code, out, err = run([
        "check", "claim.json", "--junit", "./-"], capsys)
    assert code == 0, err
    assert (work / "-").is_file()


# --------------------------------------------------- parser honesty

@pytest.mark.parametrize("args,needle", [
    (["log", "--", "--json"],
     "unrecognized arguments: --json (flags must come before --"),
    (["doctor", "--", "--json"],
     "unrecognized arguments: --json (flags must come before --"),
    (["check", "claim.json", "--junit", "-x.xml"],
     "use --junit=-x.xml"),
    (["badge", "claim.json", "-o", "-x.svg"],
     "use --output=-x.svg"),
    (["check", "claim.json", "--jsoon"], "did you mean '--json'"),
    (["check", "claim.json", "--j"],
     "ambiguous option: --j could match"),
])
def test_parser_messages(work, capsys, args, needle):
    code, out, err = run(args, capsys)
    assert code == 2
    assert needle in err


def test_combined_shorts_and_last_wins(work, capsys):
    code, out, err = run(
        ["badge", "claim.json", "-obadge.svg"], capsys)
    assert code == 0, err
    assert (work / "badge.svg").is_file()
    code, out, err = run(["log", "-n5"], capsys)
    assert code == 0, err
    code, out, err = run([
        "check", "claim.json", "--junit", "a.xml",
        "--junit", "b.xml"], capsys)
    assert code == 0, err
    assert (work / "b.xml").is_file()
    assert not (work / "a.xml").exists()


# ------------------------------------------------------ probed sound

def test_init_from_through_symlinked_parent_refused(work, capsys):
    (work / "real").mkdir()
    (work / "real" / "art.txt").write_text("artifact")
    symlink(work / "real", work / "link")
    code, out, err = run([
        "init", "link/art.txt", "--force",
        "--from", "real/art.txt"], capsys)
    assert code == 2
    assert (work / "real" / "art.txt").read_text() == "artifact"


def test_log_history_file_is_read_only(work, capsys):
    before = (work / "claim.json").read_text()
    code, out, err = run(
        ["log", "--history-file", "claim.json"], capsys)
    assert code == 0, err
    assert (work / "claim.json").read_text() == before


def test_badge_symlink_to_claim_replaced_not_followed(work, capsys):
    symlink(work / "claim.json", work / "badge.svg")
    before = (work / "claim.json").read_text()
    code, out, err = run(
        ["badge", "claim.json", "-o", "badge.svg"], capsys)
    assert code == 0, err
    assert not (work / "badge.svg").is_symlink()
    assert (work / "claim.json").read_text() == before
