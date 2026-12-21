"""Loop 140 settle: symlinked report outputs, one uniform contract.

The stale loop21 pin expected badge -o <symlink onto evidence> to
refuse (exit 2); CLI round 5 (loop132) made it replace the link
entry no-follow, evidence untouched, exit 0. Decision: loop132 is
right, and it is the only uniform reading of the existing pins --
loop56 already replaced a badge link onto an unprotected README
(exit 0), loop132 replaced badge/sarif links onto the claim and
the bundle, the MCP guard shares the same entry-identity logic,
and bundle receipts/index have always been no-follow replaced.
Refusing only when the target is protected would make the same
destroyed-symlink outcome an error or not depending on what the
link happened to point at, and would let a planted link at a
canonical CI slot (bundle junit.xml) or receipt break every run.

The invariant that matters -- evidence/claim bytes never
overwritten, verdict never lies -- holds either way; what was
missing is that destroying a user's own deliberate symlink was
silent. The shared no-follow writer now warns on stderr.

Uniform rule, by writer shape:
- replace (junit/sarif/badge/bundle index+receipts): a symlinked
  entry is replaced, target never touched, warning printed;
  naming the protected file itself (or a hardlink to it) refuses.
- append (history/GitHub summary): appends follow links, so a
  link onto the claim/evidence/another report refuses pre-check;
  a link onto an ordinary file is the user's choice and is
  followed, link preserved.
"""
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
    (tmp_path / "claim.json").write_text(json.dumps({
        "task": "t", "checks": [
            {"type": "file", "path": "ev.txt",
             "contains": "evidence-body"}]}))
    return tmp_path


def run(args, capsys):
    try:
        code = main(args)
    except SystemExit as exc:
        code = exc.code
    out, err = capsys.readouterr()
    return code, out, err


def symlink(target, link):
    try:
        os.symlink(target, link)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks unavailable")


def assert_proof_intact(work):
    assert (work / "ev.txt").read_text() == "evidence-body\n"
    assert "evidence-body" in (work / "claim.json").read_text()


# ------------------------------------------------------- replace shape

@pytest.mark.parametrize("args,link,needle", [
    (["check", "claim.json", "--junit", "r.xml"], "r.xml", "<testsuite"),
    (["check", "claim.json", "--sarif", "r.sarif"], "r.sarif", "sarif"),
    (["badge", "claim.json", "-o", "badge.svg"], "badge.svg", "<svg"),
])
def test_replace_link_onto_evidence_replaced_with_warning(
        work, capsys, args, link, needle):
    symlink(work / "ev.txt", work / link)
    code, out, err = run(args, capsys)
    assert code == 0, err
    assert "was a symlink" in err
    assert "target was not touched" in err
    assert not (work / link).is_symlink()
    assert needle in (work / link).read_text()
    assert_proof_intact(work)


def test_replace_link_onto_claim_and_bundle_receipt(work, capsys):
    symlink(work / "claim.json", work / "r.xml")
    code, out, err = run(
        ["check", "claim.json", "--junit", "r.xml"], capsys)
    assert code == 0, err
    assert "was a symlink" in err
    assert_proof_intact(work)
    # Bundle-owned files are replace-shaped too: a planted
    # receipt.json/index.html link is swapped, never followed.
    bundle = work / "B"
    bundle.mkdir()
    symlink(work / "ev.txt", bundle / "receipt.json")
    symlink(work / "claim.json", bundle / "index.html")
    code, out, err = run(
        ["check", "claim.json", "--bundle", "B"], capsys)
    assert code == 0, err
    assert err.count("was a symlink") == 2
    assert not (bundle / "receipt.json").is_symlink()
    assert not (bundle / "index.html").is_symlink()
    assert json.loads((bundle / "receipt.json").read_text())
    assert_proof_intact(work)


def test_replace_regular_file_no_warning_and_json_clean(work, capsys):
    (work / "r.xml").write_text("old\n")
    code, out, err = run(
        ["check", "claim.json", "--junit", "r.xml", "--json"], capsys)
    assert code == 0, err
    assert "was a symlink" not in err
    json.loads(out)  # warning channel never pollutes stdout


def test_replace_hardlink_onto_evidence_still_refused(work, capsys):
    try:
        os.link(work / "ev.txt", work / "badge.svg")
    except OSError:
        pytest.skip("hardlinks unavailable")
    code, out, err = run(
        ["badge", "claim.json", "-o", "badge.svg"], capsys)
    assert code == 2
    assert "must not overwrite" in err
    assert_proof_intact(work)


# -------------------------------------------------------- append shape

def test_append_link_onto_evidence_refused(work, capsys, monkeypatch):
    monkeypatch.setenv("SHOWPROOF_NO_HISTORY", "0")
    symlink(work / "ev.txt", work / "hist-link")
    code, out, err = run(
        ["check", "claim.json", "--history-file", "hist-link"], capsys)
    assert code == 2
    assert "must not overwrite" in err
    symlink(work / "ev.txt", work / "summary-link")
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", "summary-link")
    code, out, err = run(
        ["check", "claim.json", "--github-summary"], capsys)
    assert code == 2
    assert "must not overwrite" in err
    assert_proof_intact(work)


def test_append_link_onto_ordinary_file_followed(work, capsys,
                                                 monkeypatch):
    # Explicit append targets are the user's choice: the link is
    # followed and preserved (history), same for the summary file
    # the CI runner owns.
    monkeypatch.setenv("SHOWPROOF_NO_HISTORY", "0")
    (work / "real.jsonl").write_text("")
    symlink(work / "real.jsonl", work / "hist-link")
    code, out, err = run(
        ["check", "claim.json", "--history-file", "hist-link"], capsys)
    assert code == 0, err
    assert (work / "hist-link").is_symlink()
    assert "PASS" in (work / "real.jsonl").read_text()
    (work / "notes.md").write_text("before\n")
    symlink(work / "notes.md", work / "summary-link")
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", "summary-link")
    code, out, err = run(
        ["check", "claim.json", "--github-summary"], capsys)
    assert code == 0, err
    assert (work / "summary-link").is_symlink()
    assert (work / "notes.md").read_text().startswith("before\n")
    assert "PASS" in (work / "notes.md").read_text()
    assert_proof_intact(work)
