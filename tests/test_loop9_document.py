"""Loop-9 regression tests: document round 2 (PDF/DOCX/XLSX).

Round 1 closed metadata/deleted-text/unused-string/hidden-sheet
cheats. Round 2 goes after the next layer: superseded incremental
PDF revisions, fake objects planted inside embedded-file streams,
stream-filter lies, orphan DOCX header/footnote parts, vanish runs
(direct and via style), decoy main parts, hidden XLSX rows/columns,
phonetic-guide text, `;;;` number formats, and crash bugs (huge
page counts, deep XML nesting, DOCTYPE smuggled past a head check).

Run: pytest tests/test_loop9_document.py OR
     python3 tests/test_loop9_document.py
"""
import base64
import os
import sys
import tempfile
import zipfile
import zlib

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.checks import run_check  # noqa: E402
import showproof.document as document  # noqa: E402


def _tmp():
    return tempfile.mkdtemp(prefix="showproof-loop9-doc-")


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


def _minimal(directory, name, **kw):
    return _no_pdftotext(lambda: _run(directory, name, **kw))


def _stream_obj(obj_id, data, filt=b""):
    return (str(obj_id).encode() + b" 0 obj << /Length "
            + str(len(data)).encode() + filt + b" >>\nstream\n" + data
            + b"\nendstream endobj\n")


def _pdf(directory, name="doc.pdf", content=b"BT /F1 24 Tf 72 720 Td "
         b"(VisibleText) Tj ET", filt=b" /Filter /FlateDecode",
         extra=b"", trailer=b"<< /Root 1 0 R >>", prefix=b"",
         page_extra=b""):
    """One-page PDF; content is compressed unless filt says otherwise."""
    stream = zlib.compress(content) if b"FlateDecode" in filt else content
    data = (prefix + b"%PDF-1.4\n"
            b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n"
            b"2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n"
            b"3 0 obj << /Type /Page /Parent 2 0 R "
            b"/MediaBox [0 0 612 792] /Contents 4 0 R "
            b"/Resources << /Font << /F1 5 0 R >> " + page_extra
            + b" >> >> endobj\n"
            + _stream_obj(4, stream, filt)
            + b"5 0 obj << /Type /Font /Subtype /Type1 "
              b"/BaseFont /Helvetica >> endobj\n"
            + extra + b"trailer " + trailer + b"\n%%EOF\n")
    return _write(directory, name, data)


# ------------------------------------------------------------------ PDF --

def test_pdf_incremental_update_superseded_text_does_not_count():
    d = _tmp()
    old = b"BT (OldDeletedNeedle) Tj ET"
    new = zlib.compress(b"BT (NewVisible) Tj ET")
    data = (b"%PDF-1.4\n"
            b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n"
            b"2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n"
            b"3 0 obj << /Type /Page /Parent 2 0 R /Contents 4 0 R >> "
            b"endobj\n"
            + _stream_obj(4, old)
            + b"trailer << /Root 1 0 R >>\n%%EOF\n"
            + _stream_obj(4, new, b" /Filter /FlateDecode")
            + b"trailer << /Root 1 0 R >>\n%%EOF\n")
    _write(d, "incr.pdf", data)
    assert _minimal(d, "incr.pdf", contains="NewVisible").passed
    assert not _minimal(d, "incr.pdf",
                        contains="OldDeletedNeedle").passed


def test_pdf_fake_objects_inside_embedded_file_do_not_count():
    d = _tmp()
    fake = (b"20 0 obj << /Type /Page /Contents 21 0 R >> endobj "
            b"21 0 obj << /Length 40 >> stream\n"
            b"BT (EmbeddedNeedle) Tj ET\nendstream endobj")
    _pdf(d, extra=b"6 0 obj << /Type /EmbeddedFile /Length "
         + str(len(fake)).encode() + b" >>\nstream\n" + fake
         + b"\nendstream endobj\n")
    result = _minimal(d, "doc.pdf", contains="VisibleText", pages=1)
    assert result.passed, result.failures
    assert not _minimal(d, "doc.pdf", contains="EmbeddedNeedle").passed
    assert not _minimal(d, "doc.pdf", min_pages=2).passed


def test_pdf_comment_and_lookalike_names_do_not_inflate_pages():
    d = _tmp()
    _pdf(d, extra=b"9 0 obj << /Type /Outlines /Count 99 >> endobj\n"
                  b"10 0 obj << /Type /Page2 >> endobj\n"
                  b"11 0 obj << /Type /Catalog "
                  b"% /Type /Page /Type /Page\n>> endobj\n")
    result = _minimal(d, "doc.pdf", pages=1)
    assert result.passed, result.failures
    assert not _minimal(d, "doc.pdf", min_pages=2).passed


def test_pdf_stream_filter_lies_do_not_count():
    d = _tmp()
    # Plain text mislabelled FlateDecode: real readers reject it.
    _pdf(d, "fakeflate.pdf",
         content=b"BT (FakeFlateNeedle) Tj ET", filt=b" /Filter /FlateDecode")
    # _pdf() compressed it because filt names FlateDecode; rewrite raw.
    _pdf(d, "fakeflate.pdf", content=b"BT (FakeFlateNeedle) Tj ET",
         filt=b"")
    data = open(os.path.join(d, "fakeflate.pdf"), "rb").read()
    _write(d, "fakeflate.pdf",
           data.replace(b"<< /Length", b"<< /Filter /FlateDecode /Length"))
    result = _minimal(d, "fakeflate.pdf", contains="FakeFlateNeedle")
    assert not result.passed and "corrupt" in result.failures[0]
    # Zlib bytes in an unfiltered stream are not page text either.
    _write(d, "hiddenzlib.pdf", b"")  # replaced below
    stream = zlib.compress(b"BT (HiddenZlibNeedle) Tj ET")
    _pdf(d, "hiddenzlib.pdf", content=stream, filt=b"")
    assert not _minimal(d, "hiddenzlib.pdf",
                        contains="HiddenZlibNeedle").passed


def test_pdf_ascii85_and_hex_and_tj_gap_and_order():
    d = _tmp()
    a85 = base64.a85encode(
        b"BT /F1 24 Tf 72 720 Td (Ascii85Needle) Tj ET") + b"~>"
    _pdf(d, "a85.pdf", content=a85, filt=b" /Filter /ASCII85Decode")
    assert _minimal(d, "a85.pdf", contains="Ascii85Needle").passed
    _pdf(d, "hex.pdf",
         content=b"BT /F1 24 Tf 72 720 Td <4865784E6565646C65> Tj "
                 b"[(Quarterly) -300 (Summary)] TJ (Third) Tj ET")
    result = _minimal(d, "hex.pdf",
                      contains=["HexNeedle", "Quarterly Summary"],
                      regex=r"HexNeedle\nQuarterly Summary\nThird")
    assert result.passed, result.failures


def test_pdf_nested_parens_and_line_continuation():
    d = _tmp()
    _pdf(d, content=b"BT (a(b)NestedNeedle) Tj (split\\\nline) Tj ET",
         filt=b"")
    result = _minimal(d, "doc.pdf",
                      contains=["a(b)NestedNeedle", "splitline"])
    assert result.passed, result.failures


def test_pdf_actual_text_counts_alt_does_not():
    d = _tmp()
    _pdf(d, content=b"BT /Span << /ActualText (ActualNeedle) >> BDC "
                    b"(X) Tj EMC /Span << /Alt (AltNeedle) >> BDC "
                    b"(Y) Tj EMC ET", filt=b"")
    assert _minimal(d, "doc.pdf", contains="ActualNeedle").passed
    assert not _minimal(d, "doc.pdf", contains="AltNeedle").passed
    # The glyph text replaced by ActualText does not also count.
    assert not _minimal(d, "doc.pdf", contains="X").passed


def test_pdf_form_xobject_only_when_invoked():
    d = _tmp()
    form = zlib.compress(b"BT /F1 24 Tf 72 720 Td (FormNeedle) Tj ET")
    extra = (b"6 0 obj << /Type /XObject /Subtype /Form "
             b"/BBox [0 0 612 792] /Length " + str(len(form)).encode()
             + b" /Filter /FlateDecode /Resources << /Font "
               b"<< /F1 5 0 R >> >> >>\nstream\n" + form
             + b"\nendstream endobj\n")
    _pdf(d, "used.pdf", content=b"q /Fm1 Do Q", filt=b"", extra=extra,
         page_extra=b"/XObject << /Fm1 6 0 R >>")
    assert _minimal(d, "used.pdf", contains="FormNeedle").passed
    _pdf(d, "unused.pdf", content=b"BT (VisibleText) Tj ET", filt=b"",
         extra=extra, page_extra=b"/XObject << /Fm1 6 0 R >>")
    assert not _minimal(d, "unused.pdf", contains="FormNeedle").passed


def test_pdf_encrypted_missing_contents_and_huge_count():
    d = _tmp()
    _pdf(d, "enc.pdf", trailer=b"<< /Root 1 0 R /Encrypt 9 0 R >>")
    result = _minimal(d, "enc.pdf", contains="VisibleText")
    assert not result.passed and "encrypted" in result.failures[0]
    _write(d, "missing.pdf",
           b"%PDF-1.4\n1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n"
           b"2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n"
           b"3 0 obj << /Type /Page /Parent 2 0 R /Contents 44 0 R >> "
           b"endobj\ntrailer << /Root 1 0 R >>\n%%EOF\n")
    result = _minimal(d, "missing.pdf", min_pages=1)
    assert not result.passed and "corrupt" in result.failures[0]
    _write(d, "huge.pdf",
           b"%PDF-1.4\n1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n"
           b"2 0 obj << /Type /Pages /Kids [] /Count "
           + b"9" * 5000
           + b" >> endobj\ntrailer << /Root 1 0 R >>\n%%EOF\n")
    result = _minimal(d, "huge.pdf", min_pages=1)
    assert not result.passed  # clean failure, not an int-conversion crash
    assert "check errored" not in result.failures[0]


def test_pdf_junk_prefix_header_accepted():
    d = _tmp()
    _pdf(d, prefix=b"junk junk\n")
    assert _minimal(d, "doc.pdf", contains="VisibleText").passed
    assert _run(d, "doc.pdf", contains="VisibleText").passed


def test_pdf_non_page_contents_decoy_ignored():
    d = _tmp()
    hidden = zlib.compress(b"BT (DecoyContentsNeedle) Tj ET")
    _pdf(d, extra=b"7 0 obj << /Type /Catalog /Contents 8 0 R >> endobj\n"
         + _stream_obj(8, hidden, b" /Filter /FlateDecode"))
    assert _minimal(d, "doc.pdf", contains="VisibleText").passed
    assert not _minimal(d, "doc.pdf",
                        contains="DecoyContentsNeedle").passed


# ----------------------------------------------------------------- DOCX --

_W = 'xmlns:w="urn:x" xmlns:r="urn:r" xmlns:mc="urn:mc"'


def _docx(directory, name, body, extra_parts=None):
    parts = {"word/document.xml":
             f'<w:document {_W}><w:body>{body}</w:body></w:document>'}
    parts.update(extra_parts or {})
    return _zip(directory, name, parts)


def test_docx_vanish_runs_direct_and_via_style():
    d = _tmp()
    _docx(d, "vanish.docx",
          "<w:p><w:r><w:t>Visible</w:t></w:r>"
          "<w:r><w:rPr><w:vanish/></w:rPr><w:t>VanishNeedle</w:t></w:r>"
          '<w:r><w:rPr><w:vanish w:val="false"/></w:rPr>'
          "<w:t>ShownAnyway</w:t></w:r>"
          "<w:r><w:rPr><w:rStyle w:val=\"Secret\"/></w:rPr>"
          "<w:t>StyleNeedle</w:t></w:r></w:p>"
          '<w:p><w:pPr><w:pStyle w:val="SecretPara"/></w:pPr>'
          "<w:r><w:t>ParaStyleNeedle</w:t></w:r></w:p>",
          {"word/styles.xml":
           f'<w:styles {_W}>'
           '<w:style w:styleId="Secret"><w:rPr><w:vanish/></w:rPr>'
           "</w:style>"
           '<w:style w:styleId="SecretPara">'
           '<w:basedOn w:val="Secret"/></w:style></w:styles>'})
    result = _run(d, "vanish.docx", contains=["Visible", "ShownAnyway"])
    assert result.passed, result.failures
    for needle in ("VanishNeedle", "StyleNeedle", "ParaStyleNeedle"):
        assert not _run(d, "vanish.docx", contains=needle).passed, needle


def test_docx_fallback_movefrom_range_and_ruby_do_not_count():
    d = _tmp()
    _docx(d, "hidden.docx",
          "<w:p><w:r><w:t>Visible</w:t></w:r></w:p>"
          "<mc:AlternateContent><mc:Choice><w:drawing/></mc:Choice>"
          "<mc:Fallback><w:p><w:r><w:t>FallbackNeedle</w:t></w:r></w:p>"
          "</mc:Fallback></mc:AlternateContent>"
          "<w:p><w:moveFrom><w:r><w:t>MoveFromNeedle</w:t></w:r>"
          "</w:moveFrom></w:p>"
          "<w:p><w:moveFromRangeStart/><w:r><w:t>RangeNeedle</w:t></w:r>"
          "<w:moveFromRangeEnd/></w:p>"
          "<w:p><w:r><w:ruby><w:rt><w:r><w:t>RubyNeedle</w:t></w:r>"
          "</w:rt><w:rubyBase><w:r><w:t>BaseText</w:t></w:r>"
          "</w:rubyBase></w:ruby></w:r></w:p>")
    assert _run(d, "hidden.docx", contains=["Visible", "BaseText"]).passed
    for needle in ("FallbackNeedle", "MoveFromNeedle", "RangeNeedle",
                   "RubyNeedle"):
        assert not _run(d, "hidden.docx", contains=needle).passed, needle


def test_docx_orphan_header_and_footnote_do_not_count():
    d = _tmp()
    _docx(d, "orphan.docx",
          "<w:p><w:r><w:t>Visible</w:t></w:r></w:p>", {
              "word/header1.xml":
                  f'<w:hdr {_W}><w:p><w:r><w:t>OrphanHeaderNeedle</w:t>'
                  "</w:r></w:p></w:hdr>",
              "word/footnotes.xml":
                  f'<w:footnotes {_W}><w:footnote w:id="1"><w:p><w:r>'
                  "<w:t>OrphanFootnoteNeedle</w:t></w:r></w:p>"
                  "</w:footnote></w:footnotes>"})
    assert _run(d, "orphan.docx", contains="Visible").passed
    assert not _run(d, "orphan.docx",
                    contains="OrphanHeaderNeedle").passed
    assert not _run(d, "orphan.docx",
                    contains="OrphanFootnoteNeedle").passed


def test_docx_referenced_footnote_counts_unreferenced_does_not():
    d = _tmp()
    _docx(d, "notes.docx",
          '<w:p><w:r><w:t>Visible</w:t></w:r><w:r>'
          '<w:footnoteReference w:id="2"/></w:r></w:p>', {
              "word/_rels/document.xml.rels":
                  '<Relationships xmlns="urn:rel"><Relationship '
                  'Id="rId1" Type="http://schemas.openxmlformats.org/'
                  'officeDocument/2006/relationships/footnotes" '
                  'Target="footnotes.xml"/></Relationships>',
              "word/footnotes.xml":
                  f'<w:footnotes {_W}>'
                  '<w:footnote w:type="separator" w:id="0"><w:p><w:r>'
                  "<w:t>SeparatorNeedle</w:t></w:r></w:p></w:footnote>"
                  '<w:footnote w:id="2"><w:p><w:r>'
                  "<w:t>RealFootnote</w:t></w:r></w:p></w:footnote>"
                  '<w:footnote w:id="3"><w:p><w:r>'
                  "<w:t>UnreferencedNeedle</w:t></w:r></w:p></w:footnote>"
                  "</w:footnotes>"})
    assert _run(d, "notes.docx", contains="RealFootnote").passed
    assert not _run(d, "notes.docx", contains="SeparatorNeedle").passed
    assert not _run(d, "notes.docx",
                    contains="UnreferencedNeedle").passed


def test_docx_decoy_main_part_and_wrong_root_rejected():
    d = _tmp()
    _zip(d, "decoy.docx", {
        "_rels/.rels":
            '<Relationships xmlns="urn:rel"><Relationship Id="rId1" '
            'Type="http://schemas.openxmlformats.org/officeDocument/'
            '2006/relationships/officeDocument" '
            'Target="word/real.xml"/></Relationships>',
        "word/document.xml":
            f'<w:document {_W}><w:body><w:p><w:r>'
            "<w:t>DecoyNeedle</w:t></w:r></w:p></w:body></w:document>",
        "word/real.xml":
            f'<w:document {_W}><w:body><w:p><w:r>'
            "<w:t>RealText</w:t></w:r></w:p></w:body></w:document>"})
    assert _run(d, "decoy.docx", contains="RealText").passed
    assert not _run(d, "decoy.docx", contains="DecoyNeedle").passed
    # A presentation renamed .docx: main part is not a document.
    _zip(d, "slides.docx", {
        "_rels/.rels":
            '<Relationships xmlns="urn:rel"><Relationship Id="rId1" '
            'Type="http://schemas.openxmlformats.org/officeDocument/'
            '2006/relationships/officeDocument" '
            'Target="ppt/presentation.xml"/></Relationships>',
        "ppt/presentation.xml":
            '<p:presentation xmlns:p="urn:p"><p:sld><p:p><p:r>'
            "<p:t>SlideNeedle</p:t></p:r></p:p></p:sld>"
            "</p:presentation>"})
    assert not _run(d, "slides.docx", contains="SlideNeedle").passed


def test_docx_pages_metadata_cannot_crash_or_be_absurd():
    d = _tmp()
    for name, pages in (("huge.docx", "9" * 5000), ("zero.docx", "0")):
        _docx(d, name, "<w:p><w:r><w:t>Hi</w:t></w:r></w:p>",
              {"docProps/app.xml":
               f"<Properties><Pages>{pages}</Pages></Properties>"})
        result = _run(d, name, contains="Hi", min_pages=1)
        assert not result.passed
        assert "page count unknown" in result.failures[0], result.failures


def test_docx_deep_nesting_extracts_without_recursion_crash():
    d = _tmp()
    deep = ("<w:sdt>" * 3000
            + "<w:p><w:r><w:t>DeepNeedle</w:t></w:r></w:p>"
            + "</w:sdt>" * 3000)
    _docx(d, "deep.docx", deep)
    result = _run(d, "deep.docx", contains="DeepNeedle")
    assert result.passed, result.failures


def test_docx_doctype_after_long_comment_rejected():
    d = _tmp()
    pad = "<!--" + "x" * 70000 + "-->"
    _zip(d, "ent.docx", {"word/document.xml":
                         '<?xml version="1.0"?>' + pad
                         + '<!DOCTYPE w:document '
                           '[<!ENTITY x "EntityNeedle">]>'
                           '<w:document xmlns:w="urn:x"><w:body><w:p>'
                           "<w:r><w:t>&x;</w:t></w:r></w:p></w:body>"
                           "</w:document>"})
    result = _run(d, "ent.docx", contains="EntityNeedle")
    assert not result.passed and "DOCTYPE" in result.failures[0]


def test_office_normalised_duplicate_part_rejected():
    d = _tmp()
    body = (f'<w:document {_W}><w:body><w:p><w:r><w:t>Visible</w:t>'
            "</w:r></w:p></w:body></w:document>")
    _zip(d, "dup.docx", {"word/document.xml": body,
                         "./word/document.xml": body})
    result = _run(d, "dup.docx", contains="Visible")
    assert not result.passed and "duplicate" in result.failures[0]


# ----------------------------------------------------------------- XLSX --

def _xlsx(directory, name, parts):
    base = {"xl/workbook.xml": "<workbook/>"}
    base.update(parts)
    return _zip(directory, name, base)


def test_xlsx_hidden_row_and_column_do_not_count():
    d = _tmp()
    _xlsx(d, "hidden.xlsx", {
        "xl/workbook.xml":
            '<workbook xmlns:r="urn:r"><sheets>'
            '<sheet name="S" r:id="rId1"/></sheets></workbook>',
        "xl/_rels/workbook.xml.rels":
            '<Relationships xmlns="urn:rel"><Relationship Id="rId1" '
            'Target="worksheets/sheet1.xml"/></Relationships>',
        "xl/worksheets/sheet1.xml":
            '<worksheet><cols><col min="2" max="2" hidden="1"/></cols>'
            "<sheetData>"
            '<row r="1"><c r="A1"><v>Shown</v></c>'
            '<c r="B1"><v>HiddenColNeedle</v></c></row>'
            '<row r="2" hidden="1"><c r="A2"><v>HiddenRowNeedle</v></c>'
            "</row></sheetData></worksheet>"})
    assert _run(d, "hidden.xlsx", contains="Shown").passed
    assert not _run(d, "hidden.xlsx", contains="HiddenColNeedle").passed
    assert not _run(d, "hidden.xlsx", contains="HiddenRowNeedle").passed


def test_xlsx_phonetic_guide_text_does_not_count():
    d = _tmp()
    _xlsx(d, "phonetic.xlsx", {
        "xl/sharedStrings.xml":
            "<sst><si><r><t>RealCell</t></r>"
            "<rPh><t>PhoneticNeedle</t></rPh></si></sst>",
        "xl/worksheets/sheet1.xml":
            "<worksheet><sheetData><row>"
            '<c t="s"><v>0</v></c>'
            '<c t="inlineStr"><is><r><t>InlineReal</t></r>'
            "<rPh><t>InlinePhoneticNeedle</t></rPh></is></c>"
            "</row></sheetData></worksheet>"})
    assert _run(d, "phonetic.xlsx",
                contains=["RealCell", "InlineReal"]).passed
    assert not _run(d, "phonetic.xlsx",
                    contains="PhoneticNeedle").passed
    assert not _run(d, "phonetic.xlsx",
                    contains="InlinePhoneticNeedle").passed


def test_xlsx_hidden_sheet_unmapped_refused_and_rel_targets_normalised():
    d = _tmp()
    workbook = ('<workbook xmlns:r="urn:r"><sheets>'
                '<sheet name="V" r:id="rId1"/>'
                '<sheet name="H" state="veryHidden" r:id="rId2"/>'
                "</sheets></workbook>")
    sheets = {
        "xl/worksheets/sheet1.xml":
            "<worksheet><sheetData><row><c><v>Shown</v></c></row>"
            "</sheetData></worksheet>",
        "xl/worksheets/sheet2.xml":
            "<worksheet><sheetData><row><c><v>HiddenSheetNeedle</v></c>"
            "</row></sheetData></worksheet>"}
    # No rels at all: which part is hidden is unknowable — refuse
    # rather than resurrect every sheet.
    _xlsx(d, "unmapped.xlsx", {"xl/workbook.xml": workbook, **sheets})
    result = _run(d, "unmapped.xlsx", contains="Shown")
    assert not result.passed and "hidden sheet" in result.failures[0]
    # Rel targets spelled ./ and ../ must still map (and hide).
    _xlsx(d, "mapped.xlsx", {
        "xl/workbook.xml": workbook,
        "xl/_rels/workbook.xml.rels":
            '<Relationships xmlns="urn:rel">'
            '<Relationship Id="rId1" Target="./worksheets/sheet1.xml"/>'
            '<Relationship Id="rId2" '
            'Target="../xl/worksheets/sheet2.xml"/></Relationships>',
        **sheets})
    result = _run(d, "mapped.xlsx", contains="Shown")
    assert result.passed and result.evidence["sheets"] == 1
    assert not _run(d, "mapped.xlsx",
                    contains="HiddenSheetNeedle").passed


def test_xlsx_semicolon_number_format_hides_cell():
    d = _tmp()
    _xlsx(d, "fmt.xlsx", {
        "xl/styles.xml":
            "<styleSheet><numFmts>"
            '<numFmt numFmtId="164" formatCode="[Red];;;"/>'
            '<numFmt numFmtId="165" formatCode="0.00"/>'
            "</numFmts><cellXfs>"
            '<xf numFmtId="0"/><xf numFmtId="164"/><xf numFmtId="165"/>'
            "</cellXfs></styleSheet>",
        "xl/worksheets/sheet1.xml":
            "<worksheet><sheetData><row>"
            '<c s="1"><v>FormatHiddenNeedle</v></c>'
            '<c s="2"><v>FormatShown</v></c>'
            "</row></sheetData></worksheet>"})
    assert _run(d, "fmt.xlsx", contains="FormatShown").passed
    assert not _run(d, "fmt.xlsx",
                    contains="FormatHiddenNeedle").passed


def test_xlsx_decoy_workbook_and_duplicate_sheet_mapping():
    d = _tmp()
    _zip(d, "decoy.xlsx", {
        "_rels/.rels":
            '<Relationships xmlns="urn:rel"><Relationship Id="rId1" '
            'Type="http://schemas.openxmlformats.org/officeDocument/'
            '2006/relationships/officeDocument" '
            'Target="xl/real-workbook.xml"/></Relationships>',
        "xl/workbook.xml":
            '<workbook xmlns:r="urn:r"><sheets>'
            '<sheet name="Decoy" r:id="rId1"/></sheets></workbook>',
        "xl/_rels/workbook.xml.rels":
            '<Relationships xmlns="urn:rel"><Relationship Id="rId1" '
            'Target="worksheets/decoy.xml"/></Relationships>',
        "xl/worksheets/decoy.xml":
            "<worksheet><sheetData><row><c><v>DecoyNeedle</v></c></row>"
            "</sheetData></worksheet>",
        "xl/real-workbook.xml":
            '<workbook xmlns:r="urn:r"><sheets>'
            '<sheet name="Real" r:id="rId1"/></sheets></workbook>',
        "xl/_rels/real-workbook.xml.rels":
            '<Relationships xmlns="urn:rel"><Relationship Id="rId1" '
            'Target="worksheets/real.xml"/></Relationships>',
        "xl/worksheets/real.xml":
            "<worksheet><sheetData><row><c><v>RealCell</v></c></row>"
            "</sheetData></worksheet>"})
    assert _run(d, "decoy.xlsx", contains="RealCell").passed
    assert not _run(d, "decoy.xlsx", contains="DecoyNeedle").passed
    _xlsx(d, "dup.xlsx", {
        "xl/workbook.xml":
            '<workbook xmlns:r="urn:r"><sheets>'
            '<sheet name="A" r:id="rId1"/><sheet name="B" r:id="rId2"/>'
            "</sheets></workbook>",
        "xl/_rels/workbook.xml.rels":
            '<Relationships xmlns="urn:rel">'
            '<Relationship Id="rId1" Target="worksheets/sheet1.xml"/>'
            '<Relationship Id="rId2" Target="worksheets/sheet1.xml"/>'
            "</Relationships>",
        "xl/worksheets/sheet1.xml":
            "<worksheet><sheetData><row><c><v>Shown</v></c></row>"
            "</sheetData></worksheet>"})
    result = _run(d, "dup.xlsx", contains="Shown")
    assert not result.passed and "same worksheet" in result.failures[0]


def test_xlsx_shared_string_index_must_be_plain_number():
    d = _tmp()
    for name, index in (("plus.xlsx", "+0"), ("space.xlsx", " 0")):
        _xlsx(d, name, {
            "xl/sharedStrings.xml": "<sst><si><t>Only</t></si></sst>",
            "xl/worksheets/sheet1.xml":
                "<worksheet><sheetData><row>"
                f'<c t="s"><v>{index}</v></c>'
                "</row></sheetData></worksheet>"})
        result = _run(d, name, contains="Only")
        assert not result.passed and "corrupt" in result.failures[0]


# ---------------------------------------------------------------- plain --

def test_plain_text_binary_tail_rejected():
    d = _tmp()
    _write(d, "bin.txt", b"clean text " * 1000 + b"\x00\x01BinaryNeedle")
    result = _run(d, "bin.txt", contains="BinaryNeedle")
    assert not result.passed and "binary" in result.failures[0]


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
