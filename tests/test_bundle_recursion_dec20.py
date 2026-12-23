"""other-agent solar zip: evidence/evidence box-in-box must not PASS."""
import json
import os
import sys
import zipfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.checks import run_checks  # noqa: E402
from showproof.claim import parse_claim  # noqa: E402
from showproof.report import write_bundle  # noqa: E402

ROOT = os.path.join(os.path.dirname(__file__), "..")


def _zip(path, members):
    with zipfile.ZipFile(path, "w") as archive:
        for name, data in members:
            archive.writestr(name, data)
    return path


def _archive_result(tmp_path, members):
    _zip(str(tmp_path / "dist.zip"), members)
    claim = parse_claim({"task": "ship", "claim": "release zip clean",
                         "checks": [{"type": "archive", "path": "dist.zip",
                                     "contains": ["README.md"]}]})
    claim.base_dir = str(tmp_path)
    return run_checks(claim)[0]


def test_release_zip_with_nested_evidence_fails(tmp_path):
    result = _archive_result(tmp_path, [
        ("README.md", b"hi"),
        ("evidence/evidence/trailer.mp4", b"video"),
        ("evidence/evidence/dist.zip", b"zip"),
    ])
    assert not result.passed
    assert "evidence" in " ".join(result.failures)


def test_release_zip_with_prior_bundle_fails(tmp_path):
    result = _archive_result(tmp_path, [
        ("README.md", b"hi"),
        ("evidence/index.html", b"<html>receipt</html>"),
        ("evidence/receipt.json", b"{}"),
        ("evidence/evidence/trailer.mp4", b"video"),
    ])
    assert not result.passed
    assert "bundle" in " ".join(result.failures)


def test_release_zip_with_git_fails(tmp_path):
    result = _archive_result(tmp_path, [
        ("README.md", b"hi"), (".git/config", b"[core]")])
    assert not result.passed
    assert ".git" in " ".join(result.failures)


def test_clean_release_zip_still_passes(tmp_path):
    result = _archive_result(tmp_path, [
        ("README.md", b"hi"), ("assets/trailer.mp4", b"video"),
        ("docs/evidence-notes.md", b"notes")])
    assert result.passed, " ".join(result.failures)


def test_bundle_refuses_prior_bundle_evidence_copy(tmp_path):
    prior = tmp_path / "old" / "evidence"
    prior.mkdir(parents=True)
    (tmp_path / "old" / "index.html").write_text("receipt")
    (tmp_path / "old" / "receipt.json").write_text("{}")
    (prior / "trailer.mp4").write_bytes(b"video")
    claim = {"task": "t", "claim": "c", "checks": []}
    results = [{"type": "file", "name": "trailer", "status": "pass",
                "detail": "ok",
                "evidence": {"path": str(prior / "trailer.mp4")}}]
    bundle = tmp_path / "evidence"
    summary = write_bundle(claim, results, str(bundle))
    assert not (bundle / "evidence" / "trailer.mp4").exists()
    assert summary["evidence_missing"]


def test_bundle_refuses_archive_carrying_evidence(tmp_path):
    _zip(str(tmp_path / "release.zip"), [
        ("README.md", b"hi"),
        ("evidence/index.html", b"receipt"),
        ("evidence/receipt.json", b"{}"),
    ])
    claim = {"task": "t", "claim": "c", "checks": []}
    results = [{"type": "file", "name": "release", "status": "pass",
                "detail": "ok",
                "evidence": {"path": str(tmp_path / "release.zip")}}]
    bundle = tmp_path / "evidence"
    summary = write_bundle(claim, results, str(bundle))
    assert not (bundle / "evidence" / "release.zip").exists()
    assert summary["evidence_missing"]


def test_skill_says_pack_release_before_bundle():
    core = " ".join(open(os.path.join(ROOT, "skills/showproof/SKILL.md")).read().split())
    doc = open(os.path.join(
        ROOT, "skills/showproof/recipes/document.md")).read()
    assert "evidence/.git" in doc
    assert "bundle last" in doc
    assert "delete the evidence bundle" in core
    assert "evidence-of-evidence" in doc
