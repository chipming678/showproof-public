"""Loop 143 (bundle/report round 5).

Attacked: Windows-illegal evidence names surviving into the
bundle (a POSIX file named "..\\..\\evil.png" unzips on Windows
as a path escaping evidence/, "a:b.png" is an NTFS alternate
data stream, <>:"|?* cannot be created on NTFS at all -- in
both bundle evidence/ copies and checks' bundle_copy copies),
evidence that exists but cannot be read crashing the whole
bundle with a raw PermissionError instead of landing in
evidence_missing, and _xml_safe's per-char Python loop over a
multi-MB JUnit document. Pins: EXIF/metadata copied verbatim
(evidence fidelity; docs warn to strip before sharing),
duplicate-content evidence kept as two named copies, case/NFD
twins keep their own bytes, markdown pipe/newline cannot break
the receipt table, JUnit control chars stay parseable, SARIF
rule metadata completeness, PASS/FAIL/ERROR chip contrast, and
bundle hrefs for names with spaces/#/? resolving to real files.
"""
import json
import os
import re
import sys
import unicodedata
import xml.etree.ElementTree as ET
from urllib.parse import unquote

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof import checks as checks_mod  # noqa: E402
from showproof import report  # noqa: E402
from showproof.report import (  # noqa: E402
    _safe_dest_name, _xml_safe, junit_xml, markdown_receipt,
    sarif_report, write_bundle)

CLAIM = {"task": "ship it", "checks": [{"type": "file"}]}


def _result(path, name="check", **kw):
    result = {"type": "file", "name": name, "status": "pass",
              "detail": "ok", "evidence": {"path": str(path)}}
    result.update(kw)
    return result


def _write(path, data=b"x"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


# ------------------------------------------- windows-illegal names --

def test_safe_dest_name_windows_illegal_chars():
    assert _safe_dest_name(r"..\..\evil.png") == ".._.._evil.png"
    assert _safe_dest_name("a:b.png") == "a_b.png"
    for ch in '<>:"/\\|?*':
        assert _safe_dest_name(f"a{ch}b.png") == "a_b.png", ch
    # Normal names, spaces and unicode pass through unchanged.
    assert _safe_dest_name("shot 1.png") == "shot 1.png"
    assert _safe_dest_name("café.png") == "café.png"


def test_bundle_windows_illegal_names_sanitised(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    names = [r"..\..\evil.png", "a:b.png", 'q"uote.png',
             "lt<gt>.png", "pipe|x.png", "star*.png", "ques?.png"]
    results = []
    for i, name in enumerate(names):
        src = _write(tmp_path / "src" / name, b"data%d" % i)
        results.append(_result(src, name=f"c{i}"))
    summary = write_bundle(CLAIM, results, str(tmp_path / "bundle"))
    assert len(summary["evidence_files"]) == len(names)
    for rel in summary["evidence_files"]:
        assert not set(rel) & set('\\:*?"<>|'), rel
        assert (tmp_path / "bundle" / rel).is_file()
    contents = sorted(
        (tmp_path / "bundle" / rel).read_bytes()
        for rel in summary["evidence_files"])
    assert contents == sorted(b"data%d" % i for i in range(len(names)))


def test_checks_bundle_copy_name_sanitised(tmp_path):
    src = _write(tmp_path / r"..\..\evil.png", b"png")
    dest = checks_mod._copy_evidence(
        str(src), str(tmp_path / "bundle"), "image")
    assert os.path.basename(dest) == "image-.._.._evil.png"
    assert open(dest, "rb").read() == b"png"
    # A near-NAME_MAX basename plus prefix must not crash.
    long_src = _write(tmp_path / ("a" * 245 + ".png"), b"png")
    dest = checks_mod._copy_evidence(
        str(long_src), str(tmp_path / "bundle"), "screenshot")
    assert len(os.path.basename(dest).encode()) <= 255
    # Normal names keep their exact bundle_copy spelling.
    normal = _write(tmp_path / "shot 1.png", b"png")
    dest = checks_mod._copy_evidence(
        str(normal), str(tmp_path / "bundle"), "image")
    assert os.path.basename(dest) == "image-shot 1.png"


# ---------------------------------------------- unreadable evidence --

def _locked(path, data=b"locked"):
    _write(path, data)
    os.chmod(path, 0o000)
    try:
        with open(path, "rb"):
            pass
    except OSError:
        return path
    os.chmod(path, 0o644)
    pytest.skip("process can read chmod-000 files (root)")


def test_unreadable_evidence_flagged_not_crash(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    locked = _locked(tmp_path / "src" / "locked.png")
    good = _write(tmp_path / "src" / "good.png", b"good")
    try:
        summary = write_bundle(
            CLAIM, [_result(locked, "locked"), _result(good, "good")],
            str(tmp_path / "bundle"))
    finally:
        os.chmod(locked, 0o644)
    # Verdict is the checks'; the missing copy is flagged, the
    # readable sibling still copied, receipts all written.
    assert summary["verdict"] == "PASS"
    assert summary["evidence_files"] == ["evidence/good.png"]
    assert summary["evidence_missing"] == ["src/locked.png"]
    html = (tmp_path / "bundle" / "index.html").read_text()
    assert "evidence not in bundle: src/locked.png" in html
    assert "unreadable" in html
    receipt = json.loads(
        (tmp_path / "bundle" / "receipt.json").read_text())
    assert receipt["evidence_missing"] == ["src/locked.png"]
    md = (tmp_path / "bundle" / "receipt.md").read_text()
    assert "evidence not in bundle" in md and "locked.png" in md


def test_unreadable_evidence_flagged_in_standalone_markdown(
        tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    locked = _locked(tmp_path / "locked.png")
    try:
        md = markdown_receipt(CLAIM, [_result(locked)])
    finally:
        os.chmod(locked, 0o644)
    assert "evidence not in bundle" in md
    assert "unreadable" in md


def test_vanished_evidence_flagged_disk_full_raises(
        tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    src = _write(tmp_path / "gone.png", b"x")

    def vanish(s, dest):
        raise FileNotFoundError(2, "No such file", s)

    monkeypatch.setattr(report, "_stream_copy", vanish)
    summary = write_bundle(CLAIM, [_result(src)],
                           str(tmp_path / "bundle"))
    assert summary["evidence_files"] == []
    assert summary["evidence_missing"] == ["gone.png"]

    def disk_full(s, dest):
        raise OSError(28, "No space left", dest + ".tmp")

    monkeypatch.setattr(report, "_stream_copy", disk_full)
    with pytest.raises(OSError, match="No space"):
        write_bundle(CLAIM, [_result(src)], str(tmp_path / "b2"))


# ------------------------------------------------------- xml_safe --

def test_xml_safe_exact_character_set():
    # C0 except tab/newline/CR, surrogates, U+FFFE/U+FFFF and
    # bidi/format controls become U+FFFD; DEL and C1 are valid
    # XML 1.0 and stay.
    for code in range(0x20):
        ch = chr(code)
        expected = ch if ch in "\t\n\r" else "\ufffd"
        assert _xml_safe(ch) == expected, hex(code)
    assert _xml_safe("\ud800\udfff\ufffe\uffff") == "\ufffd" * 4
    assert _xml_safe("\u202e\u200b\ufeff") == "\ufffd" * 3
    assert _xml_safe("\x7f\x85\x9f") == "\x7f\x85\x9f"
    assert _xml_safe("plain <text> &") == "plain <text> &"


def test_junit_control_chars_parseable():
    xml = junit_xml(
        {"task": "t\x00\x07\x1b[31m\ud800\ufffe", "checks": []},
        [{"type": "x", "name": "n\x01\x0b\x7f\x85", "status": "fail",
          "detail": "d\x02\udfff", "evidence": {"path": "/tmp/a\x03b"}}])
    ET.fromstring(xml)
    assert not [c for c in xml if ord(c) < 0x20 and c not in "\t\n\r"]


# ------------------------------------------------------------ pins --

def test_exif_metadata_copied_verbatim(tmp_path, monkeypatch):
    # Evidence fidelity beats metadata stripping: the bundle copy
    # is the judged bytes (evidence_sha256 proves it), so EXIF
    # rides along; docs warn to strip before sharing a bundle.
    monkeypatch.chdir(tmp_path)
    jpg = _write(tmp_path / "photo.jpg",
                 b"\xff\xd8\xff\xe1\x00\x10Exif\x00\x00GPSDATA!\xff\xd9")
    summary = write_bundle(CLAIM, [_result(jpg)],
                           str(tmp_path / "bundle"))
    copied = tmp_path / "bundle" / summary["evidence_files"][0]
    assert copied.read_bytes() == jpg.read_bytes()


def test_duplicate_content_kept_as_named_copies(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    a = _write(tmp_path / "one.bin", b"Z" * 1000)
    b = _write(tmp_path / "two.bin", b"Z" * 1000)
    summary = write_bundle(
        CLAIM, [_result(a, "a"), _result(b, "b")],
        str(tmp_path / "bundle"))
    assert summary["evidence_files"] == [
        "evidence/one.bin", "evidence/two.bin"]


def test_case_and_nfd_twins_keep_own_bytes(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    nfd = _write(tmp_path / "d1" / unicodedata.normalize(
        "NFD", "café.png"), b"NFD")
    nfc = _write(tmp_path / "d2" / unicodedata.normalize(
        "NFC", "café.png"), b"NFC!")
    upper = _write(tmp_path / "d1" / "Frame.png", b"upper")
    lower = _write(tmp_path / "d2" / "frame.png", b"lower!")
    summary = write_bundle(
        CLAIM, [_result(p, str(i)) for i, p in
                enumerate([nfd, nfc, upper, lower])],
        str(tmp_path / "bundle"))
    contents = sorted(
        (tmp_path / "bundle" / rel).read_bytes()
        for rel in summary["evidence_files"])
    assert contents == sorted([b"NFD", b"NFC!", b"lower!", b"upper"])
    folded = [unicodedata.normalize("NFC", rel).casefold()
              for rel in summary["evidence_files"]]
    assert len(set(folded)) == 4


def test_bundle_hrefs_resolve_for_special_names(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    src = _write(tmp_path / "a #.png", b"A")
    write_bundle(CLAIM, [_result(src)], str(tmp_path / "bundle"))
    html = (tmp_path / "bundle" / "index.html").read_text()
    hrefs = re.findall(r'href="([^"]+)"', html)
    assert "evidence/a%20%23.png" in hrefs
    for href in hrefs:
        assert not href.startswith(("/", "http:", "https:", "file:"))
        assert (tmp_path / "bundle" / unquote(href)).is_file(), href


def test_markdown_pipe_newline_cannot_break_table(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    src = _write(tmp_path / "b.png", b"B")
    md = markdown_receipt(
        {"task": "t | x\n## forged", "checks": []},
        [_result(src, name="a|b\nc **PASS**", detail="d|e\nf")])
    rows = [line for line in md.splitlines() if line.startswith("|")]
    assert len(rows) == 3  # header, separator, one check row
    assert "\\|" in rows[2] and "**PASS**" not in rows[2]
    assert "\n## forged" not in md


def test_sarif_rule_metadata_complete():
    sarif = sarif_report(
        CLAIM, [{"type": "file-exists", "name": "n", "status": "fail",
                 "detail": "d", "evidence": {"path": "src/x.py"}}],
        "claim.json")
    driver = sarif["runs"][0]["tool"]["driver"]
    assert driver["name"] == "showproof" and driver["version"]
    (rule,) = driver["rules"]
    for key in ("id", "name", "shortDescription", "fullDescription",
                "help", "defaultConfiguration", "properties"):
        assert rule[key], key
    assert rule["defaultConfiguration"]["level"] == "error"


def _contrast(fg, bg):
    def lum(hexcolor):
        if len(hexcolor) == 4:  # #fff shorthand in the print palette
            hexcolor = "#" + "".join(c * 2 for c in hexcolor[1:])
        channels = [int(hexcolor[i:i + 2], 16) / 255
                    for i in (1, 3, 5)]
        channels = [c / 12.92 if c <= 0.03928
                    else ((c + 0.055) / 1.055) ** 2.4
                    for c in channels]
        return (0.2126 * channels[0] + 0.7152 * channels[1]
                + 0.0722 * channels[2])
    hi, lo = sorted((lum(fg), lum(bg)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def test_chip_and_text_contrast_meets_aa(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    src = _write(tmp_path / "b.png", b"B")
    write_bundle(CLAIM, [_result(src)], str(tmp_path / "bundle"))
    html = (tmp_path / "bundle" / "index.html").read_text()
    # Light, dark and print palettes are all in the one <style>.
    palettes = re.findall(
        r"--pass:(#[0-9a-f]{3,6});--pass-bg:(#[0-9a-f]{3,6});\s*"
        r"--fail:(#[0-9a-f]{3,6});--fail-bg:(#[0-9a-f]{3,6});\s*"
        r"--error:(#[0-9a-f]{3,6});--error-bg:(#[0-9a-f]{3,6})", html)
    assert len(palettes) == 3, palettes
    for palette in palettes:
        for fg, bg in zip(palette[::2], palette[1::2]):
            assert _contrast(fg, bg) >= 4.5, (fg, bg)
    # Heading order: one h1, check cards h2, nothing deeper first.
    headings = re.findall(r"<h([1-6])", html)
    assert headings[0] == "1" and set(headings) <= {"1", "2"}
    assert 'lang="en"' in html
    assert re.search(r'alt="[^"]+"', html)
