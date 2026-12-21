"""Loop-11 adversarial tests: documents + data round 2.

Bugs exposed and fixed here: a blank DOCX proving min_pages/
not_contains from app.xml metadata alone; not_contains passing
vacuously on a scanned PDF with no text layer; orphan PDF content
streams no page references counting as page text; XLSX number
formats hiding only some values (`;;0`, `0;;`, `[<=100];;0`);
foreign-namespace XML posing as Word/Excel markup; DOCX vanish in
docDefaults/default styles; ambiguous Office packages (duplicate
relationship/style/note/sheet/cell identities, two officeDocument
parts) resolved by whichever copy was read last; json `exists`
without a key (and exists:false + equals/contains) passing
vacuously; NUL bytes inside a CSV field.

Run: pytest tests/test_loop11_docs_data.py OR
     python3 tests/test_loop11_docs_data.py
"""
import os
import sys
import tempfile
import zipfile
import zlib

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.checks import run_check  # noqa: E402
from showproof.claim import ClaimError, parse_claim  # noqa: E402
import showproof.document as document  # noqa: E402

_W = 'xmlns:w="urn:x" xmlns:r="urn:r" xmlns:mc="urn:mc" ' \
     'xmlns:e="urn:evil"'


def _tmp():
    return tempfile.mkdtemp(prefix="showproof-loop11-")


def _write(directory, name, data):
    path = os.path.join(directory, name)
    with open(path, "wb") as fh:
        fh.write(data if isinstance(data, bytes) else data.encode())
    return path


def _zip(directory, name, parts):
    path = os.path.join(directory, name)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        for part, body in parts.items():
            zf.writestr(part, body)
    return path


def _run(directory, name, **kw):
    return run_check({"type": "document", "path": name, **kw},
                     base_dir=directory)


def _minimal(directory, name, **kw):
    original = document.safe_which
    document.safe_which = lambda _name: None
    try:
        return _run(directory, name, **kw)
    finally:
        document.safe_which = original


def _docx(directory, name, body, extra_parts=None):
    parts = {"word/document.xml":
             f"<w:document {_W}><w:body>{body}</w:body></w:document>"}
    parts.update(extra_parts or {})
    return _zip(directory, name, parts)


# ------------------------------------------------- empty / not_contains --

def test_blank_docx_metadata_pages_prove_nothing():
    d = _tmp()
    _docx(d, "blank.docx", "", {
        "docProps/app.xml":
            "<Properties><Pages>5</Pages></Properties>"})
    # Metadata page count alone used to exempt the empty gate.
    assert not _run(d, "blank.docx", min_pages=3).passed
    assert not _run(d, "blank.docx", not_contains="TODO").passed


def test_scanned_pdf_not_contains_is_unproven_not_passing():
    d = _tmp()
    _write(d, "scan.pdf",
           b"%PDF-1.4\n"
           b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n"
           b"2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n"
           b"3 0 obj << /Type /Page /Parent 2 0 R "
           b"/MediaBox [0 0 612 792] >> endobj\n"
           b"trailer << /Root 1 0 R >>\n%%EOF\n")
    # Page bounds still provable; absence from an empty text layer
    # is not absence from the scanned page image.
    assert _minimal(d, "scan.pdf", min_pages=1).passed
    result = _minimal(d, "scan.pdf", min_pages=1, not_contains="TODO")
    assert not result.passed
    assert any("not_contains" in f for f in result.failures)


def test_pdf_orphan_stream_is_not_page_text():
    d = _tmp()
    stream = b"BT (OrphanNeedle) Tj ET"
    orphan = (b"4 0 obj << /Length " + str(len(stream)).encode()
              + b" >> stream\n" + stream + b"\nendstream endobj\n")
    head = (b"%PDF-1.4\n"
            b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n"
            b"2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n")
    # Blank visible page + orphan stream: no page displays it.
    _write(d, "blank.pdf", head
           + b"3 0 obj << /Type /Page /Parent 2 0 R >> endobj\n"
           + orphan + b"trailer << /Root 1 0 R >>\n%%EOF\n")
    assert not _minimal(d, "blank.pdf",
                        contains="OrphanNeedle").passed
    # No page dictionary at all (and no object stream): same.
    _write(d, "nopage.pdf", head + orphan
           + b"trailer << /Root 1 0 R >>\n%%EOF\n")
    assert not _minimal(d, "nopage.pdf",
                        contains="OrphanNeedle").passed
    # Object-stream PDF: page dictionaries are compressed, so the
    # all-streams fallback still applies.
    objstm = zlib.compress(b"3 0 << /Type /Page /Contents 4 0 R >>")
    _write(d, "objstm.pdf", head
           + b"5 0 obj << /Type /ObjStm /N 1 /First 4 /Length "
           + str(len(objstm)).encode()
           + b" /Filter /FlateDecode >> stream\n" + objstm
           + b"\nendstream endobj\n" + orphan
           + b"trailer << /Root 1 0 R >>\n%%EOF\n")
    assert _minimal(d, "objstm.pdf", contains="OrphanNeedle").passed


# ------------------------------------------------------- XLSX formats --

def _xlsx_format(directory, name, code, value, ctype=""):
    return _zip(directory, name, {
        "xl/workbook.xml":
            '<workbook xmlns:r="urn:r"><sheets>'
            '<sheet name="S" r:id="rId1"/></sheets></workbook>',
        "xl/_rels/workbook.xml.rels":
            '<Relationships xmlns="urn:rel"><Relationship Id="rId1" '
            'Target="worksheets/sheet1.xml"/></Relationships>',
        "xl/styles.xml":
            f"<styleSheet><numFmts>"
            f'<numFmt numFmtId="164" formatCode="{code}"/>'
            f'</numFmts><cellXfs count="2"><xf numFmtId="0"/>'
            f'<xf numFmtId="164" applyNumberFormat="1"/>'
            f"</cellXfs></styleSheet>",
        "xl/worksheets/sheet1.xml":
            f'<worksheet><sheetData><row>'
            f'<c r="A1" s="1" {ctype}><v>{value}</v></c>'
            f"<c r=\"B1\"><v>Shown</v></c>"
            f"</row></sheetData></worksheet>"})


def test_xlsx_number_format_sections_hide_by_value():
    d = _tmp()
    cases = [
        # (format, value, ctype, needle, displayed?)
        (";;0", "5", "", "5", False),      # positive section empty
        (";;0", "0", "", "0", True),       # zero section shows
        ("0;;", "0", "", "0", False),      # zero section empty
        ("0;;", "5", "", "5", True),
        ("0;-0;;", "-5", "", "-5", True),
        ("[&lt;=100];0", "5", "", "5", False),   # condition matches
        ("[&lt;=100];0", "500", "", "500", True),  # else section
        ("[&lt;=100];;0", "500", "", "500", False),  # else empty
        (";;;", "5", "", "5", False),
        ("0;0;0;", "5", "", "5", True),   # text section irrelevant
    ]
    for i, (code, value, ctype, needle, shown) in enumerate(cases):
        name = f"fmt{i}.xlsx"
        _xlsx_format(d, name, code, value, ctype)
        result = _run(d, name, contains=["Shown", needle])
        assert result.passed == shown, (code, value, result.failures)
    # Text section: `;;;` hides a string cell, `;;0` (three
    # sections, no text section) does not.
    _zip(d, "textfmt.xlsx", {
        "xl/workbook.xml": "<workbook/>",
        "xl/sharedStrings.xml":
            "<sst><si><t>TextNeedle</t></si></sst>",
        "xl/styles.xml":
            '<styleSheet><numFmts>'
            '<numFmt numFmtId="164" formatCode=";;;"/>'
            '<numFmt numFmtId="165" formatCode=";;0"/>'
            '</numFmts><cellXfs count="3"><xf numFmtId="0"/>'
            '<xf numFmtId="164"/><xf numFmtId="165"/>'
            "</cellXfs></styleSheet>",
        "xl/worksheets/sheet1.xml":
            '<worksheet><sheetData><row>'
            '<c r="A1" s="1" t="s"><v>0</v></c>'
            '<c r="B1" s="2" t="s"><v>0</v></c>'
            "</row></sheetData></worksheet>"})
    # B1 shows the string, so the needle is present exactly once.
    result = _run(d, "textfmt.xlsx", contains="TextNeedle")
    assert result.passed and result.evidence["excerpt"].count(
        "TextNeedle") == 1, result.evidence


# ------------------------------------------------- namespace confusion --

def test_foreign_namespace_markup_does_not_count_or_hide():
    d = _tmp()
    _docx(d, "evil.docx",
          "<w:p><w:r><w:t>Shown</w:t><e:t>EvilNeedle</e:t></w:r>"
          "<w:r><w:rPr><e:vanish/></w:rPr>"
          "<w:t>NotHidden</w:t></w:r>"
          "<e:p><e:r><e:t>ForeignParaNeedle</e:t></e:r></e:p></w:p>")
    assert _run(d, "evil.docx",
                contains=["Shown", "NotHidden"]).passed
    assert not _run(d, "evil.docx", contains="EvilNeedle").passed
    assert not _run(d, "evil.docx",
                    contains="ForeignParaNeedle").passed
    # A foreign headerReference must not pull in an orphan header.
    _docx(d, "evilref.docx",
          "<w:p><w:r><w:t>Shown</w:t></w:r></w:p>"
          '<w:sectPr><e:headerReference r:id="rId1"/></w:sectPr>', {
              "word/_rels/document.xml.rels":
                  '<Relationships xmlns="urn:rel">'
                  '<Relationship Id="rId1" Type="x/header" '
                  'Target="header1.xml"/></Relationships>',
              "word/header1.xml":
                  f"<w:hdr {_W}><w:p><w:r>"
                  "<w:t>OrphanNeedle</w:t></w:r></w:p></w:hdr>"})
    assert not _run(d, "evilref.docx", contains="OrphanNeedle").passed
    # Same for XLSX cells and shared strings.
    _zip(d, "evil.xlsx", {
        "xl/workbook.xml": "<workbook/>",
        "xl/worksheets/sheet1.xml":
            '<worksheet xmlns:e="urn:evil"><sheetData><row>'
            "<c r=\"A1\"><v>Shown</v></c>"
            "<e:c r=\"B1\"><e:v>EvilCellNeedle</e:v></e:c>"
            "<c r=\"C1\"><e:v>EvilValueNeedle</e:v></c>"
            "</row></sheetData></worksheet>"})
    assert _run(d, "evil.xlsx", contains="Shown").passed
    assert not _run(d, "evil.xlsx", contains="EvilCellNeedle").passed
    assert not _run(d, "evil.xlsx",
                    contains="EvilValueNeedle").passed


def test_docx_docdefaults_and_default_styles_hide():
    d = _tmp()
    _docx(d, "defaults.docx",
          "<w:p><w:r><w:t>DefaultHiddenNeedle</w:t></w:r>"
          "<w:r><w:rPr><w:vanish w:val=\"false\"/></w:rPr>"
          "<w:t>OverrideShown</w:t></w:r></w:p>", {
              "word/styles.xml":
                  f"<w:styles {_W}><w:docDefaults><w:rPrDefault>"
                  "<w:rPr><w:vanish/></w:rPr></w:rPrDefault>"
                  "</w:docDefaults></w:styles>"})
    assert _run(d, "defaults.docx", contains="OverrideShown").passed
    assert not _run(d, "defaults.docx",
                    contains="DefaultHiddenNeedle").passed
    _docx(d, "defstyle.docx",
          "<w:p><w:r><w:t>ParaDefaultNeedle</w:t></w:r></w:p>"
          '<w:p><w:pPr><w:pStyle w:val="Other"/></w:pPr>'
          "<w:r><w:t>StyledShown</w:t></w:r></w:p>", {
              "word/styles.xml":
                  f"<w:styles {_W}>"
                  '<w:style w:type="paragraph" w:default="1" '
                  'w:styleId="Normal"><w:rPr><w:vanish/></w:rPr>'
                  "</w:style>"
                  '<w:style w:type="paragraph" w:styleId="Other">'
                  "<w:rPr><w:vanish w:val=\"false\"/></w:rPr>"
                  "</w:style></w:styles>"})
    assert _run(d, "defstyle.docx", contains="StyledShown").passed
    assert not _run(d, "defstyle.docx",
                    contains="ParaDefaultNeedle").passed


# ------------------------------------------------ ambiguous packages --

def test_ambiguous_office_packages_are_refused():
    d = _tmp()
    # Duplicate relationship Id: either header could be rId1.
    _docx(d, "duprel.docx",
          "<w:p><w:r><w:t>Shown</w:t></w:r></w:p>"
          '<w:sectPr><w:headerReference r:id="rId1"/></w:sectPr>', {
              "word/_rels/document.xml.rels":
                  '<Relationships xmlns="urn:rel">'
                  '<Relationship Id="rId1" Type="x/header" '
                  'Target="header1.xml"/>'
                  '<Relationship Id="rId1" Type="x/header" '
                  'Target="header2.xml"/></Relationships>',
              "word/header1.xml":
                  f"<w:hdr {_W}><w:p><w:r><w:t>First</w:t></w:r>"
                  "</w:p></w:hdr>",
              "word/header2.xml":
                  f"<w:hdr {_W}><w:p><w:r><w:t>SecondNeedle</w:t>"
                  "</w:r></w:p></w:hdr>"})
    result = _run(d, "duprel.docx", contains="SecondNeedle")
    assert not result.passed and "duplicate" in result.failures[0]
    # Two officeDocument relationships.
    _zip(d, "dupmain.docx", {
        "_rels/.rels":
            '<Relationships xmlns="urn:rel">'
            '<Relationship Id="rId1" Type="http://x/officeDocument" '
            'Target="word/real.xml"/>'
            '<Relationship Id="rId2" Type="http://x/officeDocument" '
            'Target="word/decoy.xml"/></Relationships>',
        "word/real.xml":
            f"<w:document {_W}><w:body><w:p><w:r><w:t>Real</w:t>"
            "</w:r></w:p></w:body></w:document>",
        "word/decoy.xml":
            f"<w:document {_W}><w:body><w:p><w:r>"
            "<w:t>DecoyNeedle</w:t></w:r></w:p></w:body>"
            "</w:document>"})
    result = _run(d, "dupmain.docx", contains="Real")
    assert not result.passed and "multiple" in result.failures[0]
    # Duplicate style Id (one vanish, one not).
    _docx(d, "dupstyle.docx",
          '<w:p><w:r><w:rPr><w:rStyle w:val="S"/></w:rPr>'
          "<w:t>StyleNeedle</w:t></w:r></w:p>", {
              "word/styles.xml":
                  f"<w:styles {_W}>"
                  '<w:style w:styleId="S"><w:rPr><w:vanish/></w:rPr>'
                  "</w:style>"
                  '<w:style w:styleId="S"/></w:styles>'})
    result = _run(d, "dupstyle.docx", contains="StyleNeedle")
    assert not result.passed and "duplicate" in result.failures[0]
    # Duplicate XLSX cell/row references and sheet names.
    _zip(d, "dupcell.xlsx", {
        "xl/workbook.xml": "<workbook/>",
        "xl/worksheets/sheet1.xml":
            "<worksheet><sheetData>"
            '<row r="1"><c r="A1"><v>FirstNeedle</v></c>'
            '<c r="$a$1"><v>Second</v></c></row>'
            "</sheetData></worksheet>"})
    result = _run(d, "dupcell.xlsx", contains="FirstNeedle")
    assert not result.passed and "duplicate cell" in result.failures[0]
    _zip(d, "dupsheet.xlsx", {
        "xl/workbook.xml":
            '<workbook xmlns:r="urn:r"><sheets>'
            '<sheet name="Data" r:id="rId1"/>'
            '<sheet name="data" r:id="rId2"/></sheets></workbook>',
        "xl/_rels/workbook.xml.rels":
            '<Relationships xmlns="urn:rel">'
            '<Relationship Id="rId1" '
            'Target="worksheets/sheet1.xml"/>'
            '<Relationship Id="rId2" '
            'Target="worksheets/sheet2.xml"/></Relationships>',
        "xl/worksheets/sheet1.xml":
            "<worksheet><sheetData><row><c><v>One</v></c></row>"
            "</sheetData></worksheet>",
        "xl/worksheets/sheet2.xml":
            "<worksheet><sheetData><row><c><v>TwoNeedle</v></c>"
            "</row></sheetData></worksheet>"})
    result = _run(d, "dupsheet.xlsx", contains="TwoNeedle")
    assert not result.passed and "duplicate sheet" in result.failures[0]


# ------------------------------------------------------------- json/data --

def test_json_exists_semantics_are_not_vacuous():
    d = _tmp()
    _write(d, "j.json", '{"a": 1}')
    for kw in ({"exists": False}, {"exists": True},
               {"key": "missing", "exists": False, "equals": 5},
               {"key": "missing", "exists": False, "contains": "x"}):
        result = run_check({"type": "json", "path": "j.json", **kw},
                           base_dir=d)
        assert not result.passed, kw
    # The legitimate forms still work.
    assert run_check({"type": "json", "path": "j.json",
                      "key": "missing", "exists": False},
                     base_dir=d).passed
    assert run_check({"type": "json", "path": "j.json", "key": "a",
                      "exists": True, "equals": 1},
                     base_dir=d).passed
    # Claim layer rejects the contradictory shapes outright.
    for bad in ({"type": "json", "path": "j.json", "exists": False},
                {"type": "json", "path": "j.json", "key": "a",
                 "exists": False, "equals": 1}):
        try:
            parse_claim({"task": "t", "checks": [bad]})
        except ClaimError:
            pass
        else:
            raise AssertionError(f"claim accepted {bad}")


def test_csv_nul_bytes_are_not_a_dataset():
    d = _tmp()
    _write(d, "nul.csv", b"a,b\nx\x00y,2\n")
    result = run_check({"type": "data", "path": "nul.csv",
                        "columns": ["a"], "no_nulls_in": ["a"]},
                       base_dir=d)
    assert not result.passed
    assert any("NUL" in f for f in result.failures)
    _write(d, "ok.csv", "a,b\nx,2\n")
    assert run_check({"type": "data", "path": "ok.csv",
                      "columns": ["a"]}, base_dir=d).passed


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
