"""Loop-2 regression tests: DOCUMENTS + examples integrity.

Examples: example 02 used to point at ../../slopgone/... (a sibling
project's render), so `verify-dir examples` FAILed for every visitor
and the docs carried a caveat instead of a fix. The render + frame now
live in examples/video-task/; example 03 also dropped its fixed
localhost:8137 + curl dependency (a busy port made verify-dir flake)
for an OS-assigned port. These tests prove verify-dir passes on a
fresh-copy tree (mtimes refreshed, like a fresh clone) and that no
example claim references anything outside the repo.

Document check adversarial cases: corrupt/empty/scanned/huge files,
plus hidden-text cheats — PDF metadata posing as page text, deleted
DOCX revisions, unused XLSX shared strings, hidden sheets, corrupt
XML silently reading as empty, and zip/flate bombs.

Run: pytest tests/test_loop2_docs.py OR python3 tests/test_loop2_docs.py
"""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile
import zlib

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.checks import run_check  # noqa: E402
import showproof.document as document  # noqa: E402

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
EXAMPLES = os.path.join(ROOT, "examples")


def _tmp():
    return tempfile.mkdtemp(prefix="showproof-loop2-")


def _write(directory, name, data):
    path = os.path.join(directory, name)
    with open(path, "wb") as fh:
        fh.write(data if isinstance(data, bytes) else data.encode())
    return path


def _run(directory, name, **kw):
    return run_check({"type": "document", "path": name, **kw},
                     base_dir=directory)


def _zip(directory, name, parts):
    path = os.path.join(directory, name)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        for part, body in parts.items():
            zf.writestr(part, body)
    return path


def _no_pdftotext(fn):
    original = document.safe_which
    document.safe_which = lambda _name: None
    try:
        return fn()
    finally:
        document.safe_which = original


# ------------------------------------------------------------- examples ---

def test_example02_is_self_contained():
    claim = json.load(open(os.path.join(
        EXAMPLES, "02-video-task.claim.json")))
    for check in claim["checks"]:
        for value in (check.get("path"), check.get("command")):
            if isinstance(value, str):
                assert ".." not in value.split("/"), \
                    f"example 02 escapes the repo: {value}"
                assert "slopgone" not in value, value
        path = check.get("path")
        if path:
            assert os.path.isfile(os.path.join(EXAMPLES, path)), path
    # The pinned hash is the tracked fixture's real hash.
    pinned = [c for c in claim["checks"] if c.get("sha256")][0]
    digest = hashlib.sha256(open(
        os.path.join(EXAMPLES, pinned["path"]), "rb").read()).hexdigest()
    assert digest == pinned["sha256"]


def test_no_example_claim_escapes_repo():
    for name in sorted(os.listdir(EXAMPLES)):
        if "claim" not in name or not name.endswith(".json"):
            continue
        raw = open(os.path.join(EXAMPLES, name)).read()
        assert "../../" not in raw, f"{name} references outside repo"
        assert "slopgone" not in raw, f"{name} references sibling project"


def test_verify_dir_examples_passes_on_fresh_copy():
    if not (shutil.which("ffmpeg") and shutil.which("ffprobe")):
        return  # video/audio checks need ffmpeg; CI installs it
    d = _tmp()
    fresh = os.path.join(d, "examples")
    os.makedirs(fresh)
    # Copy like a fresh clone: only what the four claims need, with
    # fresh mtimes (the claims carry a 7-day freshness limit).
    for name in os.listdir(EXAMPLES):
        if name.endswith(".claim.json") or name == "README.md":
            shutil.copy2(os.path.join(EXAMPLES, name), fresh)
            os.utime(os.path.join(fresh, name), None)
    for sub in ("code-task", "video-task", "web-task", "shared"):
        shutil.copytree(os.path.join(EXAMPLES, sub),
                        os.path.join(fresh, sub),
                        ignore=shutil.ignore_patterns("__pycache__"))
        for base, _dirs, files in os.walk(os.path.join(fresh, sub)):
            for f in files:
                os.utime(os.path.join(base, f), None)
    env = dict(os.environ, PYTHONPATH=os.path.join(ROOT, "src"))
    proc = subprocess.run(
        [sys.executable, "-m", "showproof", "verify-dir", fresh],
        capture_output=True, text=True, env=env, timeout=300)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert proc.stdout.count("Verdict: PASS") == 4, proc.stdout


def test_manifest_ships_video_task_fixture():
    manifest = open(os.path.join(ROOT, "MANIFEST.in")).read()
    # Exact line only: pruning the generated .showproof-evidence
    # subdir is fine, pruning the fixture itself is not.
    assert "prune examples/video-task\n" not in manifest
    assert "*.mp4" in manifest and "*.png" in manifest


# -------------------------------------------------------- empty/corrupt ---

def test_empty_documents_fail_every_format():
    d = _tmp()
    for name in ("e.pdf", "e.docx", "e.xlsx", "e.md", "e.txt"):
        _write(d, name, b"")
        result = _run(d, name)
        assert not result.passed, f"empty {name} passed"
    # Structurally valid but content-free Office files too.
    _zip(d, "blank.docx", {"word/document.xml":
                           '<w:document xmlns:w="urn:x"><w:body/>'
                           "</w:document>"})
    assert not _run(d, "blank.docx").passed
    _zip(d, "blank.xlsx", {"xl/workbook.xml": "<workbook/>"})
    result = _run(d, "blank.xlsx")
    assert not result.passed and "no visible worksheets" in \
        result.failures[0], result.failures
    _write(d, "blank.md", "   \n\n")
    assert not _run(d, "blank.md").passed


def test_corrupt_xml_is_error_not_empty():
    d = _tmp()
    _zip(d, "bad.docx", {"word/document.xml": "<w:document><unclosed>"})
    result = _run(d, "bad.docx")
    assert not result.passed
    assert "corrupt" in result.failures[0], result.failures
    _zip(d, "bad.xlsx", {"xl/workbook.xml": "<workbook/>",
                         "xl/worksheets/sheet1.xml": "<worksheet><oops"})
    result = _run(d, "bad.xlsx")
    assert not result.passed and "corrupt" in result.failures[0]


def test_crc_corrupt_docx_fails_cleanly():
    d = _tmp()
    path = os.path.join(d, "crc.docx")
    with zipfile.ZipFile(path, "w", zipfile.ZIP_STORED) as zf:
        zf.writestr("word/document.xml",
                    '<w:document xmlns:w="urn:x"><w:body><w:t>'
                    + "A" * 500 + "</w:t></w:body></w:document>")
    data = bytearray(open(path, "rb").read())
    data[data.find(b"AAAA")] = 66
    open(path, "wb").write(data)
    result = _run(d, "crc.docx", contains="AAA")
    assert not result.passed
    assert "check errored" not in result.failures[0], result.failures
    assert "corrupt" in result.failures[0], result.failures


def test_doctype_entity_docx_rejected():
    d = _tmp()
    _zip(d, "ent.docx", {"word/document.xml":
                         '<?xml version="1.0"?>'
                         '<!DOCTYPE w:document '
                         '[<!ENTITY x "EntityNeedle">]>'
                         '<w:document xmlns:w="urn:x"><w:body>'
                         "<w:t>&x;</w:t></w:body></w:document>"})
    result = _run(d, "ent.docx", contains="EntityNeedle")
    assert not result.passed and "DOCTYPE" in result.failures[0]


def test_duplicate_part_rejected():
    d = _tmp()
    path = os.path.join(d, "dup.docx")
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("word/document.xml",
                    '<w:document xmlns:w="urn:x"><w:body><w:p><w:r>'
                    "<w:t>First</w:t></w:r></w:p></w:body></w:document>")
        zf.writestr("word/document.xml",
                    '<w:document xmlns:w="urn:x"><w:body><w:p><w:r>'
                    "<w:t>SecondNeedle</w:t></w:r></w:p></w:body>"
                    "</w:document>")
    result = _run(d, "dup.docx", contains="SecondNeedle")
    assert not result.passed and "duplicate" in result.failures[0]


def test_cross_format_rename_fails():
    d = _tmp()
    _zip(d, "actually.docx", {"word/document.xml":
                              '<w:document xmlns:w="urn:x"><w:body>'
                              "<w:p><w:r><w:t>Hi</w:t></w:r></w:p>"
                              "</w:body></w:document>"})
    shutil.copy(os.path.join(d, "actually.docx"),
                os.path.join(d, "renamed.xlsx"))
    shutil.copy(os.path.join(d, "actually.docx"),
                os.path.join(d, "renamed.pdf"))
    assert not _run(d, "renamed.xlsx").passed
    assert not _run(d, "renamed.pdf").passed


def test_utf16_text_and_binary_text():
    d = _tmp()
    _write(d, "notes.txt", "magic banana\n".encode("utf-16"))
    assert _run(d, "notes.txt", contains="banana").passed
    _write(d, "bin.txt", b"\x00\x01\x02banana")
    result = _run(d, "bin.txt", contains="banana")
    assert not result.passed and "binary" in result.failures[0]


# ------------------------------------------------------------------ PDF ---

_SCANNED_PDF = b"""%PDF-1.4
1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj
2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj
3 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /XObject << /Im1 4 0 R >> >> >> endobj
4 0 obj << /Type /XObject /Subtype /Image /Width 1 /Height 1 /ColorSpace /DeviceGray /BitsPerComponent 1 /Length 1 >> stream
\x00
endstream endobj
5 0 obj << /Title (ScannedNeedle) /Keywords (/Type /Page /Type /Page /Type /Page) >> endobj
trailer << /Root 1 0 R /Info 5 0 R >>
%%EOF
"""


def test_scanned_pdf_metadata_is_not_page_text():
    d = _tmp()
    _write(d, "scan.pdf", _SCANNED_PDF)
    for runner in (lambda: _run(d, "scan.pdf", contains="ScannedNeedle"),
                   lambda: _no_pdftotext(
                       lambda: _run(d, "scan.pdf",
                                    contains="ScannedNeedle"))):
        result = runner()
        assert not result.passed, "metadata needle passed as page text"
    # Page bounds are still provable; inflated page claims are not.
    result = _no_pdftotext(lambda: _run(d, "scan.pdf", min_pages=1))
    assert result.passed, result.failures
    assert result.evidence["pages"] == 1, result.evidence
    result = _no_pdftotext(lambda: _run(d, "scan.pdf", min_pages=4))
    assert not result.passed, "fake /Type /Page strings inflated count"


def test_truncated_pdf_fails_even_with_text():
    d = _tmp()
    _write(d, "trunc.pdf",
           b"%PDF-1.4\n1 0 obj <<>> stream\nBT (HelloNeedle) Tj ET\n"
           b"endstream endobj\n")
    assert not _run(d, "trunc.pdf", contains="HelloNeedle").passed
    result = _no_pdftotext(
        lambda: _run(d, "trunc.pdf", contains="HelloNeedle"))
    assert not result.passed and "truncated" in result.failures[0]


def test_pdf_metadata_stream_is_not_content():
    d = _tmp()
    content = zlib.compress(b"BT (RealPageText) Tj ET")
    xmp = zlib.compress(b"<x:xmpmeta>HiddenNeedle</x:xmpmeta>")
    pdf = (b"%PDF-1.4\n"
           b"1 0 obj << /Type /Catalog /Pages 2 0 R /Metadata 5 0 R >> endobj\n"
           b"2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n"
           b"3 0 obj << /Type /Page /Parent 2 0 R /Contents 4 0 R >> endobj\n"
           b"4 0 obj << /Length " + str(len(content)).encode()
           + b" /Filter /FlateDecode >>\nstream\n" + content
           + b"\nendstream endobj\n"
           b"5 0 obj << /Type /Metadata /Subtype /XML /Length "
           + str(len(xmp)).encode()
           + b" /Filter /FlateDecode >>\nstream\n" + xmp
           + b"\nendstream endobj\n%%EOF\n")
    _write(d, "meta.pdf", pdf)
    result = _no_pdftotext(
        lambda: _run(d, "meta.pdf", contains="RealPageText"))
    assert result.passed, result.failures
    result = _no_pdftotext(
        lambda: _run(d, "meta.pdf", contains="HiddenNeedle"))
    assert not result.passed, "XMP metadata passed as page text"


# ----------------------------------------------------------------- DOCX ---

def test_docx_deleted_and_field_text_do_not_count():
    d = _tmp()
    _zip(d, "del.docx", {"word/document.xml":
                         '<w:document xmlns:w="urn:x"><w:body>'
                         "<w:p><w:r><w:t>Visible</w:t></w:r></w:p>"
                         "<w:del><w:r><w:delText>SecretNeedle</w:delText>"
                         "</w:r></w:del>"
                         "<w:p><w:r><w:instrText>FieldNeedle</w:instrText>"
                         "</w:r></w:p></w:body></w:document>"})
    assert _run(d, "del.docx", contains="Visible").passed
    assert not _run(d, "del.docx", contains="SecretNeedle").passed
    assert not _run(d, "del.docx", contains="FieldNeedle").passed


def test_docx_split_runs_and_paragraphs():
    d = _tmp()
    _zip(d, "split.docx", {
        "word/document.xml":
            '<w:document xmlns:w="urn:x" xmlns:r="urn:r"><w:body>'
            "<w:p><w:r><w:t>Quarter</w:t></w:r>"
            "<w:r><w:t>ly Summary</w:t></w:r></w:p>"
            "<w:p><w:r><w:t>Second para</w:t></w:r></w:p>"
            '<w:sectPr><w:headerReference w:type="default" '
            'r:id="rId1"/></w:sectPr>'
            "</w:body></w:document>",
        "word/_rels/document.xml.rels":
            '<Relationships xmlns="urn:rel"><Relationship Id="rId1" '
            'Type="http://schemas.openxmlformats.org/officeDocument/'
            '2006/relationships/header" Target="header1.xml"/>'
            "</Relationships>",
        "word/header1.xml":
            '<w:hdr xmlns:w="urn:x"><w:p><w:r><w:t>HeaderNeedle</w:t>'
            "</w:r></w:p></w:hdr>"})
    result = _run(d, "split.docx",
                  contains=["Quarterly Summary", "HeaderNeedle"],
                  regex=r"Quarterly Summary\nSecond para")
    assert result.passed, result.failures


# ----------------------------------------------------------------- XLSX ---

def _xlsx(directory, name="book.xlsx", sheets=None, shared=None,
          workbook=None, rels=None):
    parts = {"xl/workbook.xml": workbook or "<workbook/>"}
    if shared is not None:
        parts["xl/sharedStrings.xml"] = shared
    if rels is not None:
        parts["xl/_rels/workbook.xml.rels"] = rels
    for part, body in (sheets or {}).items():
        parts[part] = body
    return _zip(directory, name, parts)


def test_xlsx_unused_shared_string_does_not_count():
    d = _tmp()
    _xlsx(d, shared="<sst><si><t>Used</t></si>"
                    "<si><t>UnusedNeedle</t></si></sst>",
          sheets={"xl/worksheets/sheet1.xml":
                  "<worksheet><sheetData><row>"
                  '<c t="s"><v>0</v></c><c><v>42</v></c>'
                  "</row></sheetData></worksheet>"})
    assert _run(d, "book.xlsx", contains=["Used", "42"]).passed
    assert not _run(d, "book.xlsx", contains="UnusedNeedle").passed


def test_xlsx_inline_str_and_bad_shared_index():
    d = _tmp()
    _xlsx(d, sheets={"xl/worksheets/sheet1.xml":
                     "<worksheet><sheetData><row>"
                     '<c t="inlineStr"><is><t>InlineNeedle</t></is></c>'
                     "</row></sheetData></worksheet>"})
    assert _run(d, "book.xlsx", contains="InlineNeedle").passed
    _xlsx(d, name="bad.xlsx",
          shared="<sst><si><t>Only</t></si></sst>",
          sheets={"xl/worksheets/sheet1.xml":
                  "<worksheet><sheetData><row>"
                  '<c t="s"><v>9</v></c>'
                  "</row></sheetData></worksheet>"})
    result = _run(d, "bad.xlsx")
    assert not result.passed and "corrupt" in result.failures[0]


def test_xlsx_hidden_sheet_does_not_count():
    d = _tmp()
    workbook = ('<workbook xmlns:r="urn:r"><sheets>'
                '<sheet name="Visible" sheetId="1" r:id="rId1"/>'
                '<sheet name="Hidden" sheetId="2" state="veryHidden" '
                'r:id="rId2"/></sheets></workbook>')
    rels = ('<Relationships xmlns="urn:rel">'
            '<Relationship Id="rId1" Target="worksheets/sheet1.xml"/>'
            '<Relationship Id="rId2" Target="worksheets/sheet2.xml"/>'
            "</Relationships>")
    _xlsx(d, workbook=workbook, rels=rels, sheets={
        "xl/worksheets/sheet1.xml":
            "<worksheet><sheetData><row><c><v>Shown</v></c></row>"
            "</sheetData></worksheet>",
        "xl/worksheets/sheet2.xml":
            "<worksheet><sheetData><row><c><v>HiddenNeedle</v></c></row>"
            "</sheetData></worksheet>"})
    result = _run(d, "book.xlsx", contains="Shown")
    assert result.passed, result.failures
    assert result.evidence["sheets"] == 1, result.evidence
    assert not _run(d, "book.xlsx", contains="HiddenNeedle").passed


# ----------------------------------------------------------------- huge ---

def test_huge_documents_fail_by_named_cap_not_oom():
    d = _tmp()
    big = "A" * (17 * 1024 * 1024)
    _zip(d, "big.docx", {"word/document.xml":
                         '<w:document xmlns:w="urn:x"><w:body><w:p><w:r>'
                         f"<w:t>{big}</w:t></w:r></w:p></w:body>"
                         "</w:document>"})
    result = _run(d, "big.docx", contains="AAA")
    assert not result.passed and "cap" in result.failures[0], \
        result.failures
    _write(d, "big.txt", big)
    result = _run(d, "big.txt", contains="AAA")
    assert not result.passed and "cap" in result.failures[0]
    stream = zlib.compress(b"BT (" + big.encode() + b") Tj ET")
    pdf = (b"%PDF-1.4\n"
           b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n"
           b"2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n"
           b"3 0 obj << /Type /Page /Parent 2 0 R /Contents 4 0 R >> endobj\n"
           b"4 0 obj << /Length " + str(len(stream)).encode()
           + b" /Filter /FlateDecode >>\nstream\n" + stream
           + b"\nendstream endobj\n%%EOF\n")
    _write(d, "big.pdf", pdf)
    result = _no_pdftotext(lambda: _run(d, "big.pdf", contains="AAA"))
    assert not result.passed and "cap" in result.failures[0], \
        result.failures


if __name__ == "__main__":
    tests = [(n, f) for n, f in sorted(globals().items())
             if n.startswith("test_") and callable(f)]
    failed = 0
    for name, fn in tests:
        try:
            fn()
            print(f"PASS {name}")
        except AssertionError as exc:
            failed += 1
            print(f"FAIL {name}: {exc}")
        except Exception as exc:
            failed += 1
            print(f"ERROR {name}: {type(exc).__name__}: {exc}")
    print(f"\n{len(tests) - failed}/{len(tests)} passed")
    sys.exit(1 if failed else 0)
