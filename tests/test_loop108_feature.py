"""Loop 108 feature: `archive` check type (zip/tar package proof).

A file check proves the package exists; archive proves what is
inside: claimed members present, forbidden members absent, every
member's contents verified, nothing extracted, unsafe members
(traversal/link/device/duplicate/encrypted) always FAIL.
"""
import io
import json
import os
import sys
import tarfile
import tempfile
import warnings
import zipfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.checks import run_check, run_checks  # noqa: E402
from showproof.claim import ClaimError, parse_claim  # noqa: E402
from showproof.explain import explain_claim, lint_claim  # noqa: E402
from showproof.mcp import _builtin_verify  # noqa: E402
from showproof.strength import proof_strength  # noqa: E402

ROOT = os.path.join(os.path.dirname(__file__), "..")


def _zip(path, members):
    with zipfile.ZipFile(path, "w") as archive:
        for name, data in members:
            archive.writestr(name, data)
    return path


def _tar(path, members, mode="w:gz"):
    with tarfile.open(path, mode) as archive:
        for name, data in members:
            info = tarfile.TarInfo(name)
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
    return path


def _run(check, base):
    claim = parse_claim({"task": "package it", "checks": [check]})
    return run_check(claim.checks[0], base_dir=base)


def test_zip_pass_with_member_globs_and_evidence():
    with tempfile.TemporaryDirectory() as d:
        wheel = io.BytesIO()
        with zipfile.ZipFile(wheel, "w") as inner:
            inner.writestr("app/__init__.py", b"x=1\n")
        _zip(os.path.join(d, "release.zip"),
             [("dist/app-1.0.whl", wheel.getvalue()),
              ("README.md", b"hi"), ("dist/", b"")])
        result = _run({"type": "archive", "path": "release.zip",
                       "format": " ZIP ",
                       "contains": ["dist/*.whl", "README.md", "dist"],
                       "not_contains": ["*.env", "*.pem"],
                       "min_members": 2, "max_members": 5,
                       "max_total_bytes": 100000}, d)
        assert result.passed, result.failures
        ev = result.evidence
        assert ev["format"] == "zip" and ev["member_count"] == 2
        assert ev["directory_count"] == 1 and ev["total_bytes"] == \
            len(wheel.getvalue()) + 2
        assert ev["contents_verified"] is True
        assert len(ev["sha256"]) == 64
        assert {m["name"] for m in ev["members"]} >= {
            "dist/app-1.0.whl", "README.md"}


def test_tar_gz_pass_and_dot_slash_normalized():
    with tempfile.TemporaryDirectory() as d:
        _tar(os.path.join(d, "release.tar.gz"),
             [("./pkg/__init__.py", b"x=1\n"), ("./README.md", b"hi")])
        result = _run({"type": "archive", "path": "release.tar.gz",
                       "contains": ["pkg/__init__.py"]}, d)
        assert result.passed, result.failures
        assert result.evidence["format"] == "tar"


def test_missing_and_forbidden_members_fail():
    with tempfile.TemporaryDirectory() as d:
        _zip(os.path.join(d, "r.zip"),
             [("app.py", b"x"), ("config/.env", b"SECRET=1")])
        result = _run({"type": "archive", "path": "r.zip",
                       "contains": ["dist/*.whl"],
                       "not_contains": ["*.env"]}, d)
        assert not result.passed
        joined = " ".join(result.failures)
        assert "no member matching" in joined
        assert "forbidden member" in joined and "config/.env" in joined


def test_empty_archive_and_bounds_fail():
    with tempfile.TemporaryDirectory() as d:
        _zip(os.path.join(d, "empty.zip"), [])
        result = _run({"type": "archive", "path": "empty.zip"}, d)
        assert not result.passed
        assert "min_members 1" in " ".join(result.failures)
        _zip(os.path.join(d, "big.zip"), [("a.bin", b"x" * 500)])
        result = _run({"type": "archive", "path": "big.zip",
                       "max_total_bytes": 100,
                       "min_members": 2}, d)
        assert not result.passed
        joined = " ".join(result.failures)
        assert "max_total_bytes 100" in joined
        assert "min_members 2" in joined


def test_unsafe_members_always_fail():
    with tempfile.TemporaryDirectory() as d:
        _zip(os.path.join(d, "evil.zip"),
             [("../escape.txt", b"x"), ("ok.txt", b"y")])
        result = _run({"type": "archive", "path": "evil.zip",
                       "contains": ["ok.txt"]}, d)
        assert not result.passed
        assert "unsafe archive member" in " ".join(result.failures)
        assert result.evidence["unsafe_members"]
        # duplicate member paths: extraction order would decide
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            with zipfile.ZipFile(os.path.join(d, "dup.zip"), "w") as a:
                a.writestr("a.txt", b"one")
                a.writestr("a.txt", b"two")
        result = _run({"type": "archive", "path": "dup.zip"}, d)
        assert not result.passed
        assert "duplicate" in " ".join(result.failures)
        # tar symlink member
        with tarfile.open(os.path.join(d, "link.tar"), "w") as a:
            info = tarfile.TarInfo("link")
            info.type = tarfile.SYMTYPE
            info.linkname = "/etc/passwd"
            a.addfile(info)
            info = tarfile.TarInfo("real.txt")
            info.size = 1
            a.addfile(info, io.BytesIO(b"x"))
        result = _run({"type": "archive", "path": "link.tar"}, d)
        assert not result.passed
        assert "link member" in " ".join(result.failures)


def test_corrupt_member_and_mislabeled_format_fail():
    with tempfile.TemporaryDirectory() as d:
        path = _zip(os.path.join(d, "r.zip"),
                    [("a.txt", b"hello world hello")])
        raw = bytearray(open(path, "rb").read())
        at = raw.find(b"hello world")
        assert at > 0
        raw[at] ^= 0xFF  # stored member: CRC no longer matches
        open(path, "wb").write(raw)
        result = _run({"type": "archive", "path": "r.zip"}, d)
        assert not result.passed
        assert "corrupt" in " ".join(result.failures)
        # tar bytes under a .zip name
        _tar(os.path.join(d, "fake.zip"), [("a.txt", b"x")], mode="w")
        result = _run({"type": "archive", "path": "fake.zip"}, d)
        assert not result.passed
        assert "named like a zip" in " ".join(result.failures)
        # not an archive at all, and a claimed-format mismatch
        open(os.path.join(d, "notes.zip"), "wb").write(b"just text")
        result = _run({"type": "archive", "path": "notes.zip"}, d)
        assert not result.passed
        assert "not a zip or tar" in " ".join(result.failures)
        _zip(os.path.join(d, "real.zip"), [("a.txt", b"x")])
        result = _run({"type": "archive", "path": "real.zip",
                       "format": "tar"}, d)
        assert not result.passed
        assert "format is zip, want tar" in " ".join(result.failures)


def test_missing_file_and_sha_pin():
    with tempfile.TemporaryDirectory() as d:
        result = _run({"type": "archive", "path": "nope.zip"}, d)
        assert not result.passed
        assert "does not exist" in result.failures[0]
        _zip(os.path.join(d, "r.zip"), [("a.txt", b"x")])
        result = _run({"type": "archive", "path": "r.zip",
                       "sha256": "0" * 64}, d)
        assert not result.passed
        assert "sha256 is" in " ".join(result.failures)


def test_claim_validation_rejects_trivial_and_unsafe_patterns():
    bad = [
        {"type": "archive", "path": "r.zip", "contains": ["*"]},
        {"type": "archive", "path": "r.zip", "contains": ["../x"]},
        {"type": "archive", "path": "r.zip", "contains": ["/etc/passwd"]},
        {"type": "archive", "path": "r.zip", "contains": ["a\\b.txt"]},
        {"type": "archive", "path": "r.zip", "min_members": 0},
        {"type": "archive", "path": "r.zip", "min_members": 3,
         "max_members": 2},
        {"type": "archive", "path": "r.zip", "format": "rar"},
        {"type": "archive", "path": "r.zip", "sha256": "xyz"},
        {"type": "archive", "path": "r.zip",
         "contains": ["a.txt", "a.txt"]},
        {"type": "archive", "path": "r.zip", "contains": ["a.txt"],
         "not_contains": ["a.txt"]},
        {"type": "archive", "path": "r.zip", "bogus_field": 1},
        {"type": "archive"},
    ]
    for check in bad:
        try:
            parse_claim({"task": "t", "checks": [check]})
        except ClaimError:
            continue
        raise AssertionError(f"accepted bad archive check: {check}")


def test_safe_mode_runs_archive_and_freshness_applies():
    with tempfile.TemporaryDirectory() as d:
        _zip(os.path.join(d, "r.zip"), [("a.txt", b"x")])
        claim = parse_claim({"task": "t", "checks": [
            {"type": "archive", "path": "r.zip",
             "contains": ["a.txt"], "max_age_seconds": 3600}]})
        claim.base_dir = d
        results = run_checks(claim, no_commands=True)
        assert results[0].passed, results[0].failures
        old = os.path.join(d, "r.zip")
        os.utime(old, (1_000_000, 1_000_000))
        results = run_checks(claim, no_commands=True)
        assert not results[0].passed
        assert "stale evidence" in " ".join(results[0].failures)


def test_explain_lint_strength_and_schema():
    claim = parse_claim({"task": "package", "checks": [
        {"type": "archive", "path": "dist/release.zip",
         "contains": ["dist/*.whl"], "not_contains": ["*.env"],
         "min_members": 2, "max_age_seconds": 3600}]})
    text = json.dumps(explain_claim(claim))
    assert "dist/*.whl" in text and "unsafe" in text
    bare = parse_claim({"task": "package", "checks": [
        {"type": "archive", "path": "dist/release.zip"}]})
    warnings = lint_claim(bare)
    assert any("asserts no members" in w["message"]
               for w in warnings), warnings
    strong = proof_strength(claim)["components"]["specificity"]["points"]
    weak = proof_strength(bare)["components"]["specificity"]["points"]
    assert strong > weak + 2, (strong, weak)
    schema = json.load(open(os.path.join(ROOT, "claim.schema.json")))
    types = [o["properties"]["type"]["const"]
             for o in schema["properties"]["checks"]["items"]["oneOf"]]
    assert len(types) == 15 and types[-1] == "archive"
    archive = schema["properties"]["checks"]["items"]["oneOf"][-1]
    assert set(archive["properties"]) == {
        "type", "name", "path", "format", "contains", "not_contains",
        "min_members", "max_members", "max_total_bytes", "sha256",
        "max_age_seconds"}


def test_mcp_builtin_fails_closed():
    verdict = _builtin_verify({"task": "t", "checks": [
        {"type": "archive", "path": "r.zip",
         "contains": ["a.txt"]}]})
    assert verdict["verdict"] == "FAIL"
    assert "cannot verify" in verdict["checks"][0]["detail"]
    assert "archive" in verdict["checks"][0]["detail"]


def test_docs_and_skill_name_the_type():
    for rel in ("README.md", "docs/claim-format.md", "docs/faq.md",
                "CHANGELOG.md"):
        text = open(os.path.join(ROOT, rel)).read()
        assert "archive" in text, rel
    # Skill core routes extra check types to recipes/checks.md,
    # which names archive; core+recipes is the skill surface.
    import glob as _g
    skill = open(os.path.join(
        ROOT, "skills/showproof/SKILL.md")).read()
    for _f in sorted(_g.glob(os.path.join(
            ROOT, "skills/showproof/recipes/*.md"))):
        skill += open(_f).read()
    assert "archive" in skill
    assert "15 check types" in open(
        os.path.join(ROOT, "README.md")).read()
