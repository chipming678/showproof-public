"""Robustness regressions: Unicode-normalization paths, timestamps.

macOS tooling writes filenames decomposed (NFD) while claims
authored elsewhere spell them composed (NFC). On byte-exact Linux
filesystems those are different names: a contains check
false-FAILed and, worse, an exists:false claim false-PASSed over
a file that was right there. Path resolution now substitutes a
unique NFC-equal directory entry when the spelled path is missing.

Receipt stamps: lowercase "z" is valid ISO 8601 and must parse;
a bare date must not, because reading it as midnight UTC invents
an instant the receipt never recorded.
"""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.checks import run_checks  # noqa: E402
from showproof.claim import load_claim, nfc_existing_path  # noqa: E402
from showproof.history import _parse_checked_at  # noqa: E402

NFC = "café.txt"          # composed
NFD = "café.txt"         # decomposed


def _run(tmp_path, checks, **claim_kw):
    claim_path = tmp_path / "claim.json"
    claim_path.write_text(json.dumps(
        {"task": "t", "checks": checks, **claim_kw}))
    results = run_checks(load_claim(str(claim_path)))
    return [r.passed for r in results]


def _file(path, **kw):
    return {"type": "file", "name": "f", "path": path, **kw}


def test_nfd_file_nfc_claim_contains_passes(tmp_path):
    (tmp_path / NFD).write_text("hello world")
    assert _run(tmp_path, [_file(NFC, contains="hello")]) == [True]


def test_nfc_file_nfd_claim_contains_passes(tmp_path):
    (tmp_path / NFC).write_text("hello world")
    assert _run(tmp_path, [_file(NFD, contains="hello")]) == [True]


def test_absence_claim_over_normalization_twin_fails(tmp_path):
    # The dangerous direction: the file exists, only the spelling
    # differs, so exists:false must FAIL in both directions.
    (tmp_path / NFD).write_text("hello")
    assert _run(tmp_path, [_file(NFC, exists=False)]) == [False]


def test_absence_claim_over_nfc_file_with_nfd_spelling_fails(tmp_path):
    (tmp_path / NFC).write_text("hello")
    assert _run(tmp_path, [_file(NFD, exists=False)]) == [False]


def test_nfd_directory_component_resolves(tmp_path):
    folder = tmp_path / "café"
    folder.mkdir()
    (folder / "a.txt").write_text("hello")
    assert _run(tmp_path, [_file("café/a.txt",
                                 contains="hello")]) == [True]


def test_exact_spelling_wins_when_both_twins_exist(tmp_path):
    (tmp_path / NFC).write_text("composed")
    (tmp_path / NFD).write_text("decomposed")
    assert _run(tmp_path, [_file(NFC, contains="composed")]) == [True]
    assert _run(tmp_path, [_file(NFD, contains="decomposed")]) == [True]
    assert _run(tmp_path, [_file(NFC, contains="decomposed")]) == [False]


def test_truly_missing_file_still_absent(tmp_path):
    assert _run(tmp_path, [_file(NFC, exists=False)]) == [True]
    assert _run(tmp_path, [_file("plain.txt", exists=False)]) == [True]


def test_include_entry_normalization_twin_loads(tmp_path):
    suite = tmp_path / "café.claim.json"
    (tmp_path / "a.txt").write_text("hello")
    suite.write_text(json.dumps({"task": "s", "checks": [
        _file("a.txt", contains="hello")]}))
    claim_path = tmp_path / "claim.json"
    claim_path.write_text(json.dumps({
        "task": "t", "include": ["café.claim.json"],
        "checks": [_file("a.txt", contains="hello")]}))
    results = run_checks(load_claim(str(claim_path)))
    assert [r.passed for r in results] == [True, True]


def test_claim_path_normalization_twin_loads(tmp_path):
    (tmp_path / "a.txt").write_text("hello")
    (tmp_path / ("café" + ".claim.json")).write_text(json.dumps(
        {"task": "t", "checks": [_file("a.txt", contains="hello")]}))
    claim = load_claim(str(tmp_path / ("café" + ".claim.json")))
    assert [r.passed for r in run_checks(claim)] == [True]


def test_nfc_existing_path_leaves_ascii_and_missing_alone(tmp_path):
    missing = str(tmp_path / "nope.txt")
    assert nfc_existing_path(missing) == missing
    missing_unicode = str(tmp_path / "café.txt")
    assert nfc_existing_path(missing_unicode) == missing_unicode


def test_checked_at_lowercase_z_parses():
    parsed = _parse_checked_at("2026-01-01T10:00:00z")
    assert parsed is not None
    assert parsed.utcoffset().total_seconds() == 0


def test_checked_at_bare_date_is_not_a_stamp():
    assert _parse_checked_at("2026-01-01") is None


def test_checked_at_offsets_compare_by_instant():
    jakarta = _parse_checked_at("2026-01-01T10:00:00+07:00")
    utc = _parse_checked_at("2026-01-01T03:00:00Z")
    assert jakarta == utc


def test_scaffold_from_normalization_twin(tmp_path):
    from showproof.scaffold import scaffold_from_artifact
    doc = " ".join(
        ["The quick brown fox jumps over the lazy dog."] * 20)
    (tmp_path / ("café" + "-report.txt")).write_text(doc)
    claim = scaffold_from_artifact(
        str(tmp_path / ("café" + "-report.txt")),
        claim_path=str(tmp_path / "claim.json"))
    assert claim["checks"]


def test_cli_verify_dir_normalization_twin(tmp_path, monkeypatch):
    from showproof.cli import main
    folder = tmp_path / "café-dir"
    folder.mkdir()
    (folder / "a.txt").write_text("hello")
    (folder / "claim.json").write_text(json.dumps(
        {"task": "t", "checks": [_file("a.txt", contains="hello")]}))
    monkeypatch.chdir(tmp_path)
    assert main(["verify-dir", "café-dir"]) == 0
