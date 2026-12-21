"""Document check tests: PDF/DOCX/XLSX/MD/TXT proof.

Plain-assert test_* functions; run with pytest or directly:
    python3 tests/test_document.py
Fixtures are generated in temp dirs (hand-built PDF/DOCX/XLSX), so no
binary blobs live in the repo.
"""
import json
import os
import sys
import tempfile
import zipfile
import zlib

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.claim import ClaimError, parse_claim  # noqa: E402
from showproof.checks import run_check  # noqa: E402


def _tmp():
    return tempfile.mkdtemp(prefix="showproof-doc-")


def _write(directory, name, data):
    path = os.path.join(directory, name)
    mode = "wb" if isinstance(data, bytes) else "w"
    with open(path, mode) as fh:
        fh.write(data)
    return path


def _make_pdf(directory, name="report.pdf", pages_text=("Quarterly Summary",
                                                        "Revenue grew")):
    """Minimal valid multi-page PDF with FlateDecode content streams."""
    objects = []
    page_ids = []
    content_ids = []
    next_id = 4
    for _ in pages_text:
        page_ids.append(next_id)
        content_ids.append(next_id + 1)
        next_id += 2
    font_id = next_id
    kids = " ".join(f"{i} 0 R" for i in page_ids)
    objects.append((1, b"<< /Type /Catalog /Pages 2 0 R >>"))
    objects.append((2, f"<< /Type /Pages /Kids [{kids}] "
                       f"/Count {len(pages_text)} >>".encode()))
    objects.append((3, b"<< /Type /Font /Subtype /Type1 "
                       b"/BaseFont /Helvetica >>"))
    for page_id, content_id, text in zip(page_ids, content_ids, pages_text):
        objects.append((page_id,
                        f"<< /Type /Page /Parent 2 0 R "
                        f"/MediaBox [0 0 612 792] /Contents {content_id} 0 R "
                        f"/Resources << /Font << /F1 3 0 R >> >> >>".encode()))
        stream = zlib.compress(
            f"BT /F1 24 Tf 72 720 Td ({text}) Tj ET".encode())
        objects.append((content_id,
                        b"<< /Length " + str(len(stream)).encode()
                        + b" /Filter /FlateDecode >>\nstream\n" + stream
                        + b"\nendstream"))
    out = bytearray(b"%PDF-1.4\n")
    offsets = {}
    for obj_id, body in sorted(objects):
        offsets[obj_id] = len(out)
        out += f"{obj_id} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    size = max(offsets) + 1
    out += f"xref\n0 {size}\n".encode()
    out += b"0000000000 65535 f \n"
    for obj_id in range(1, size):
        out += f"{offsets.get(obj_id, 0):010d} 00000 n \n".encode()
    out += (f"trailer\n<< /Size {size} /Root 1 0 R >>\n"
            f"startxref\n{xref}\n%%EOF\n").encode()
    return _write(directory, name, bytes(out))


def _make_docx(directory, name="report.docx", pages=3):
    path = os.path.join(directory, name)
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("word/document.xml",
                    '<?xml version="1.0"?><w:document '
                    'xmlns:w="http://schemas.openxmlformats.org/'
                    'wordprocessingml/2006/main"><w:body>'
                    "<w:p><w:r><w:t>Quarterly Summary</w:t></w:r></w:p>"
                    "<w:p><w:r><w:t>Revenue grew 12 percent</w:t></w:r></w:p>"
                    "</w:body></w:document>")
        if pages is not None:
            zf.writestr("docProps/app.xml",
                        f'<?xml version="1.0"?><Properties>'
                        f"<Pages>{pages}</Pages></Properties>")
    return path


def _make_xlsx(directory, name="budget.xlsx"):
    path = os.path.join(directory, name)
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("xl/workbook.xml",
                    '<?xml version="1.0"?><workbook><sheets>'
                    '<sheet name="Budget"/></sheets></workbook>')
        zf.writestr("xl/sharedStrings.xml",
                    '<?xml version="1.0"?><sst><si><t>Revenue</t></si>'
                    "<si><t>Total</t></si></sst>")
        zf.writestr("xl/worksheets/sheet1.xml",
                    '<?xml version="1.0"?><worksheet><sheetData>'
                    '<row><c t="s"><v>0</v></c><c><v>128400</v></c></row>'
                    "</sheetData></worksheet>")
    return path


def test_pdf_pass_pages_and_contains():
    d = _tmp()
    _make_pdf(d)
    result = run_check({"type": "document", "path": "report.pdf",
                        "min_pages": 2, "contains": "Quarterly Summary"},
                       base_dir=d)
    assert result.passed, result.failures
    assert result.evidence["format"] == "pdf"
    assert result.evidence["pages"] == 2, result.evidence
    assert "Revenue grew" in result.evidence["excerpt"]


def test_pdf_minimal_parser_without_pdftotext():
    import showproof.document as document
    d = _tmp()
    _make_pdf(d)
    original = document.safe_which
    document.safe_which = lambda _name: None
    try:
        result = run_check({"type": "document", "path": "report.pdf",
                            "pages": 2, "contains": ["Quarterly Summary",
                                                      "Revenue grew"]},
                           base_dir=d)
    finally:
        document.safe_which = original
    assert result.passed, result.failures
    assert result.evidence["method"] == "minimal-pdf-parser"


def test_pdf_wrong_content_and_pages_fail():
    d = _tmp()
    _make_pdf(d)
    result = run_check({"type": "document", "path": "report.pdf",
                        "min_pages": 5, "contains": "Nonexistent Section",
                        "not_contains": "Revenue"},
                       base_dir=d)
    assert not result.passed
    assert len(result.failures) == 3, result.failures


def test_fake_pdf_fails():
    d = _tmp()
    _write(d, "fake.pdf", "Quarterly Summary, trust me")
    result = run_check({"type": "document", "path": "fake.pdf",
                        "contains": "Quarterly Summary"}, base_dir=d)
    assert not result.passed
    assert "not a PDF" in result.failures[0]


def test_docx_pass_and_metadata_pages():
    d = _tmp()
    _make_docx(d)
    result = run_check({"type": "document", "path": "report.docx",
                        "min_pages": 2, "contains": "Revenue grew"},
                       base_dir=d)
    assert result.passed, result.failures
    assert result.evidence["pages"] == 3


def test_docx_unknown_pages_fail_not_guess():
    d = _tmp()
    _make_docx(d, pages=None)
    result = run_check({"type": "document", "path": "report.docx",
                        "min_pages": 1, "contains": "Quarterly"},
                       base_dir=d)
    assert not result.passed
    assert "page count unknown" in result.failures[0]


def test_fake_docx_fails():
    d = _tmp()
    _write(d, "fake.docx", b"PK\x03\x04 not really a zip")
    result = run_check({"type": "document", "path": "fake.docx"}, base_dir=d)
    assert not result.passed


def test_xlsx_pass_sheets_and_contains():
    d = _tmp()
    _make_xlsx(d)
    result = run_check({"type": "document", "path": "budget.xlsx",
                        "contains": ["Revenue", "128400"]}, base_dir=d)
    assert result.passed, result.failures
    assert result.evidence["sheets"] == 1
    assert result.evidence["pages"] is None


def test_markdown_and_text_pass():
    d = _tmp()
    _write(d, "report.md", "# Q4 Report\n\n## Summary\nRevenue: $128,400\n")
    _write(d, "notes.txt", "plain notes with the magic word banana\n")
    md = run_check({"type": "document", "path": "report.md",
                    "contains": "## Summary", "regex": r"Revenue: \$[0-9,]+"},
                   base_dir=d)
    txt = run_check({"type": "document", "path": "notes.txt",
                     "contains": "banana", "min_length": 10}, base_dir=d)
    assert md.passed, md.failures
    assert txt.passed, txt.failures


def test_unsupported_and_missing_fail():
    d = _tmp()
    _write(d, "deck.pptx", b"whatever")
    bad = run_check({"type": "document", "path": "deck.pptx"}, base_dir=d)
    missing = run_check({"type": "document", "path": "gone.pdf"}, base_dir=d)
    assert not bad.passed and "unsupported" in bad.failures[0]
    assert not missing.passed and "does not exist" in missing.failures[0]


def test_schema_rejects_bad_document_claims():
    for bad_check in (
            {"type": "document"},
            {"type": "document", "path": "r.pdf", "min_page": 2},
            {"type": "document", "path": "r.pdf", "min_pages": -1},
            {"type": "document", "path": "r.pdf", "min_pages": "two"},
            {"type": "document", "path": "r.pdf", "min_pages": 5,
             "max_pages": 2}):
        try:
            parse_claim({"checks": [bad_check]})
        except ClaimError:
            continue
        raise AssertionError(f"bad document claim accepted: {bad_check}")
    ok = parse_claim({"checks": [{"type": "document", "path": "r.pdf",
                                  "min_pages": 2, "contains": "Summary"}]})
    assert ok.checks[0]["type"] == "document"


def test_stale_document_fails_freshness():
    import time
    d = _tmp()
    path = _write(d, "old.md", "# Summary\nold report\n")
    old = time.time() - 7200
    os.utime(path, (old, old))
    result = run_check({"type": "document", "path": "old.md",
                        "contains": "Summary", "max_age_seconds": 3600},
                       base_dir=d)
    assert not result.passed
    assert "stale evidence" in result.failures[-1]


def test_cli_document_claim_pass_and_fail():
    import subprocess
    d = _tmp()
    _make_pdf(d)
    claim = _write(d, "claim.json", json.dumps({
        "task": "Write the quarterly report PDF",
        "checks": [{"type": "document", "path": "report.pdf",
                    "min_pages": 2, "contains": "Quarterly Summary"}]}))
    env = dict(os.environ, PYTHONPATH=os.path.join(
        os.path.dirname(__file__), "..", "src"))
    proc = subprocess.run([sys.executable, "-m", "showproof", "check", claim],
                          capture_output=True, text=True, env=env)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "Verdict: PASS" in proc.stdout
    bad = _write(d, "bad.claim.json", json.dumps({
        "checks": [{"type": "document", "path": "report.pdf",
                    "contains": "Audited Financials"}]}))
    proc = subprocess.run([sys.executable, "-m", "showproof", "check", bad],
                          capture_output=True, text=True, env=env)
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert "Verdict: FAIL" in proc.stdout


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
