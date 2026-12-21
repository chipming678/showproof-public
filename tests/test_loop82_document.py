"""Document check adversarial round 4 (loop82).

Attacks proven before fixing:
- DOCX mc:AlternateContent counted every mc:Choice and always
  dropped mc:Fallback: a Choice requiring an unknown extension
  (or a known prefix rebound to a foreign URI, or a second
  Choice) proved contains while Word displayed the Fallback,
  and the Fallback text escaped not_contains.
- DOCX w:szCs=0 excluded Latin text (szCs sizes complex
  scripts only) and w:sz=0 with w:szCs=24 excluded Arabic, so
  visible text escaped not_contains; 0% character scaling
  (w:w) and Wingdings/Symbol-font runs counted as readable
  letters.
- Plain text kept raw ANSI escapes: a colour code splitting a
  forbidden word passed not_contains, SGR-concealed text proved
  contains, and an OSC hyperlink target failed not_contains
  though it is never displayed.
- Minimal PDF parser counted every /Type /Page dictionary:
  orphan pages outside the catalog page tree inflated
  min_pages and contributed text; a page listed twice in
  /Kids counted once. XLSX Wingdings cells counted as letters.
- extract_document on a FIFO would block forever opening it.

Deliberate limits pinned: comments/field codes/alt text,
XLSX defined names/comments, uncached formula results, and
PDF annotations in the minimal parser are not extracted;
sheet tab names are visible text; layout-positioned DOCX text
(huge indent/position) still counts.
"""
import os
import sys
import tempfile
import zipfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import showproof.document as document  # noqa: E402
from showproof.checks import run_check  # noqa: E402
from showproof.document import DocumentError, extract_document  # noqa: E402


def _tmp():
    return tempfile.mkdtemp(prefix="showproof-loop82-")


def _write(directory, name, data):
    path = os.path.join(directory, name)
    with open(path, "wb" if isinstance(data, bytes) else "w") as fh:
        fh.write(data)
    return path


def _minimal(path):
    original = document.safe_which
    document.safe_which = lambda _name: None
    try:
        return extract_document(path)
    finally:
        document.safe_which = original


# ----------------------------------------------------------------- DOCX ---

_W = ('xmlns:w="http://schemas.openxmlformats.org/'
      'wordprocessingml/2006/main" '
      'xmlns:r="http://schemas.openxmlformats.org/'
      'officeDocument/2006/relationships" '
      'xmlns:mc="http://schemas.openxmlformats.org/'
      'markup-compatibility/2006" '
      'xmlns:wps="http://schemas.microsoft.com/office/word/2010/'
      'wordprocessingShape" xmlns:zzz="urn:evil" mc:Ignorable="zzz"')
_RELS = ('<?xml version="1.0"?><Relationships '
         'xmlns="http://schemas.openxmlformats.org/package/2006/'
         'relationships">%s</Relationships>')


def _docx(directory, name, body, extra=None, decls=_W):
    path = os.path.join(directory, name)
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("word/document.xml",
                    f'<?xml version="1.0"?><w:document {decls}>'
                    f"<w:body>{body}</w:body></w:document>")
        for part, data in (extra or {}).items():
            zf.writestr(part, data)
    return path


def _para(text):
    return f"<w:p><w:r><w:t>{text}</w:t></w:r></w:p>"


def _alt(choices, fallback="FallbackNeedle"):
    body = _para("BodyVisible") + "<mc:AlternateContent>"
    for requires, text in choices:
        body += (f'<mc:Choice Requires="{requires}">'
                 + _para(text) + "</mc:Choice>")
    if fallback is not None:
        body += "<mc:Fallback>" + _para(fallback) + "</mc:Fallback>"
    return body + "</mc:AlternateContent>"


def test_docx_alternate_content_displayed_branch_only():
    d = _tmp()
    # Unknown extension: Word shows the Fallback.
    text = extract_document(
        _docx(d, "unknown.docx", _alt([("zzz", "ChoiceNeedle")]))
    )["text"]
    assert "FallbackNeedle" in text and "ChoiceNeedle" not in text
    # Known namespace: the Choice is displayed.
    text = extract_document(
        _docx(d, "known.docx", _alt([("wps", "ChoiceNeedle")]))
    )["text"]
    assert "ChoiceNeedle" in text and "FallbackNeedle" not in text
    # A known prefix rebound to a foreign URI is not understood.
    rebound = _W.replace(
        "http://schemas.microsoft.com/office/word/2010/"
        "wordprocessingShape", "urn:evil2")
    text = extract_document(_docx(
        d, "rebound.docx", _alt([("wps", "ChoiceNeedle")]),
        decls=rebound))["text"]
    assert "FallbackNeedle" in text and "ChoiceNeedle" not in text
    # First supported Choice wins; later Choices are not shown.
    text = extract_document(_docx(
        d, "two.docx",
        _alt([("zzz", "FirstNeedle"), ("wps", "SecondNeedle"),
              ("wps", "ThirdNeedle")])))["text"]
    assert "SecondNeedle" in text
    assert "FirstNeedle" not in text and "ThirdNeedle" not in text
    assert "FallbackNeedle" not in text
    # No supported Choice and no Fallback: nothing displays.
    text = extract_document(_docx(
        d, "none.docx",
        _alt([("zzz", "ChoiceNeedle")], fallback=None)))["text"]
    assert "BodyVisible" in text and "ChoiceNeedle" not in text


def test_docx_szcs_scaling_and_symbol_font():
    d = _tmp()
    body = (
        "<w:p><w:r><w:t>BodyVisible</w:t></w:r>"
        # szCs sizes complex scripts only: Latin stays full-size.
        '<w:r><w:rPr><w:szCs w:val="0"/></w:rPr>'
        "<w:t>LatinShown</w:t></w:r>"
        # Arabic at szCs 24 is visible even with sz 0.
        '<w:r><w:rPr><w:sz w:val="0"/><w:szCs w:val="24"/></w:rPr>'
        "<w:t>\u0645\u0631\u062d\u0628\u0627</w:t></w:r>"
        # Arabic at szCs 0 and Latin at sz 0 are invisible.
        '<w:r><w:rPr><w:szCs w:val="0"/></w:rPr>'
        "<w:t>\u0633\u0631\u064a</w:t></w:r>"
        '<w:r><w:rPr><w:sz w:val="0"/></w:rPr>'
        "<w:t>LatinHidden</w:t></w:r>"
        # 0% character scaling is zero-width.
        '<w:r><w:rPr><w:w w:val="0"/></w:rPr>'
        "<w:t>ScaledHidden</w:t></w:r>"
        '<w:r><w:rPr><w:w w:val="50"/></w:rPr>'
        "<w:t>ScaledShown</w:t></w:r>"
        # Wingdings glyphs are not the stored letters.
        '<w:r><w:rPr><w:rFonts w:ascii="Wingdings" '
        'w:hAnsi="Wingdings"/></w:rPr>'
        "<w:t>WingdingsHidden</w:t></w:r></w:p>")
    doc = extract_document(_docx(d, "sizes.docx", body))
    for shown in ("BodyVisible", "LatinShown", "ScaledShown",
                  "\u0645\u0631\u062d\u0628\u0627"):
        assert shown in doc["text"], shown
    for hidden in ("LatinHidden", "ScaledHidden", "WingdingsHidden",
                   "\u0633\u0631\u064a"):
        assert hidden not in doc["text"], hidden
    assert doc["invisible_text_excluded"] == len(
        "LatinHiddenScaledHiddenWingdingsHidden\u0633\u0631\u064a")


def test_docx_comments_field_codes_alt_text_not_extracted():
    # Deliberate limit: not body text. not_contains does not
    # cover comments/field codes/alt text (documented).
    d = _tmp()
    body = ('<w:p><w:r><w:t>BodyVisible</w:t></w:r>'
            '<w:r><w:instrText> HYPERLINK "http://evil.example" '
            "</w:instrText></w:r>"
            "<w:r><w:t>LinkDisplay</w:t></w:r></w:p>")
    comments = (f'<?xml version="1.0"?><w:comments {_W}>'
                '<w:comment w:id="1">' + _para("CommentNeedle")
                + "</w:comment></w:comments>")
    text = extract_document(_docx(
        d, "c.docx", body,
        {"word/comments.xml": comments}))["text"]
    assert "BodyVisible" in text and "LinkDisplay" in text
    assert "CommentNeedle" not in text
    assert "evil.example" not in text


# ------------------------------------------------------------------ TXT ---

def test_plain_text_ansi_rendering():
    d = _tmp()
    _write(d, "split.txt", "BodyVisible SEC\x1b[31mRET end\n")
    result = run_check({"type": "document", "path": "split.txt",
                        "not_contains": "SECRET"}, d)
    assert not result.passed  # colour code does not split the word

    path = _write(d, "conceal.txt",
                  "BodyVisible \x1b[8mConcealedNeedle\x1b[28m end\n")
    doc = extract_document(path)
    assert "ConcealedNeedle" not in doc["text"]
    assert doc["invisible_text_excluded"] == len("ConcealedNeedle")
    # Reset also ends concealment; a palette colour (38;5;8)
    # is not SGR 8 and conceals nothing.
    path = _write(d, "reset.txt",
                  "\x1b[8mHidden\x1b[0m Shown \x1b[38;5;8mPalette\x1b[0m\n")
    text = extract_document(path)["text"]
    assert "Hidden" not in text
    assert "Shown" in text and "Palette" in text

    _write(d, "osc.txt",
           "BodyVisible \x1b]8;;http://evil.example\x07LinkText"
           "\x1b]8;;\x07 end\n")
    result = run_check({"type": "document", "path": "osc.txt",
                        "contains": "LinkText",
                        "not_contains": "evil.example"}, d)
    assert result.passed, result.failures


def test_extract_document_refuses_non_regular_files():
    d = _tmp()
    for name in ("missing.txt",):
        try:
            extract_document(os.path.join(d, name))
        except DocumentError:
            pass
        else:
            raise AssertionError("missing file extracted")
    if hasattr(os, "mkfifo"):
        fifo = os.path.join(d, "fifo.txt")
        os.mkfifo(fifo)
        try:
            extract_document(fifo)  # must not block opening it
        except DocumentError:
            pass
        else:
            raise AssertionError("FIFO extracted")


# ------------------------------------------------------------------ PDF ---

def _stream(data):
    return (b"<< /Length " + str(len(data)).encode()
            + b" >>\nstream\n" + data + b"\nendstream")


def _pdf(directory, name, objects):
    out = bytearray(b"%PDF-1.4\n")
    offsets = {}
    for obj_id, body in objects:
        offsets[obj_id] = len(out)
        out += f"{obj_id} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    size = max(offsets) + 1
    out += f"xref\n0 {size}\n0000000000 65535 f \n".encode()
    for obj_id in range(1, size):
        out += f"{offsets.get(obj_id, 0):010d} 00000 n \n".encode()
    out += (f"trailer\n<< /Size {size} /Root 1 0 R >>\n"
            f"startxref\n{xref}\n%%EOF\n").encode()
    return _write(directory, name, bytes(out))


_FONT = (b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica "
         b"/Encoding /WinAnsiEncoding >>")
_PAGE = (b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
         b"/Contents %d 0 R /Resources << /Font << /F1 3 0 R >> >> >>")


def test_pdf_orphan_pages_and_duplicate_kids():
    d = _tmp()
    # Orphan /Type /Page objects outside the page tree are not
    # pages and their content is not page text.
    path = _pdf(d, "orphan.pdf", [
        (1, b"<< /Type /Catalog /Pages 2 0 R >>"),
        (2, b"<< /Type /Pages /Kids [4 0 R] /Count 1 >>"),
        (3, _FONT),
        (4, _PAGE % 5),
        (5, _stream(b"BT /F1 24 Tf 72 650 Td (VisibleText) Tj ET")),
        (6, _PAGE % 7),
        (7, _stream(b"BT /F1 24 Tf 72 650 Td (OrphanNeedle) Tj ET")),
        (8, b"<< /Type /Page /MediaBox [0 0 612 792] >>"),
    ])
    for doc in (_minimal(path), extract_document(path)):
        assert doc["pages"] == 1, doc
        assert "VisibleText" in doc["text"]
        assert "OrphanNeedle" not in doc["text"]
    # A leaf listed twice in /Kids displays twice.
    path = _pdf(d, "dup.pdf", [
        (1, b"<< /Type /Catalog /Pages 2 0 R >>"),
        (2, b"<< /Type /Pages /Kids [4 0 R 4 0 R] /Count 2 >>"),
        (3, _FONT),
        (4, _PAGE % 5),
        (5, _stream(b"BT /F1 24 Tf 72 650 Td (VisibleText) Tj ET")),
    ])
    doc = _minimal(path)
    assert doc["pages"] == 2
    assert doc["text"].count("VisibleText") == 2
    # Nested page-tree nodes still resolve.
    path = _pdf(d, "nested.pdf", [
        (1, b"<< /Type /Catalog /Pages 2 0 R >>"),
        (2, b"<< /Type /Pages /Kids [10 0 R] /Count 1 >>"),
        (3, _FONT),
        (4, _PAGE % 5),
        (5, _stream(b"BT /F1 24 Tf 72 650 Td (NestedText) Tj ET")),
        (10, b"<< /Type /Pages /Parent 2 0 R /Kids [4 0 R] "
             b"/Count 1 >>"),
    ])
    doc = _minimal(path)
    assert doc["pages"] == 1 and "NestedText" in doc["text"]


def test_pdf_minimal_parser_annotations_not_extracted():
    # Deliberate limit (documented): the minimal parser reads
    # page content only; pdftotext may print field values.
    d = _tmp()
    path = _pdf(d, "annot.pdf", [
        (1, b"<< /Type /Catalog /Pages 2 0 R "
            b"/AcroForm << /Fields [6 0 R] >> >>"),
        (2, b"<< /Type /Pages /Kids [4 0 R] /Count 1 >>"),
        (3, _FONT),
        (4, _PAGE % 5),
        (5, _stream(b"BT /F1 24 Tf 72 650 Td (VisibleText) Tj ET")),
        (6, b"<< /Type /Annot /Subtype /Widget /FT /Tx /T (f) "
            b"/V (FieldNeedle) /Rect [72 400 300 430] >>"),
    ])
    assert "FieldNeedle" not in _minimal(path)["text"]


# ----------------------------------------------------------------- XLSX ---

def _xlsx(directory, name, sheet, styles=None, workbook_extra="",
          extra=None):
    parts = {
        "xl/workbook.xml":
            '<?xml version="1.0"?><workbook '
            'xmlns:r="http://schemas.openxmlformats.org/'
            'officeDocument/2006/relationships">'
            + workbook_extra
            + '<sheets><sheet name="S" r:id="rId1"/></sheets>'
            "</workbook>",
        "xl/_rels/workbook.xml.rels": _RELS % (
            '<Relationship Id="rId1" Type="http://schemas.'
            'openxmlformats.org/officeDocument/2006/relationships/'
            'worksheet" Target="worksheets/sheet1.xml"/>'),
        "xl/worksheets/sheet1.xml": sheet,
    }
    if styles:
        parts["xl/styles.xml"] = styles
    parts.update(extra or {})
    path = os.path.join(directory, name)
    with zipfile.ZipFile(path, "w") as zf:
        for part, data in parts.items():
            zf.writestr(part, data)
    return path


def _sheet(cells):
    return ('<?xml version="1.0"?><worksheet><sheetData><row>'
            + cells + "</row></sheetData></worksheet>")


def test_xlsx_symbol_font_cells_and_rich_runs():
    d = _tmp()
    styles = ('<?xml version="1.0"?><styleSheet>'
              '<fonts count="2">'
              '<font><sz val="11"/><name val="Calibri"/></font>'
              '<font><sz val="11"/><name val="Wingdings"/></font>'
              "</fonts>"
              '<fills count="1"><fill><patternFill '
              'patternType="none"/></fill></fills>'
              '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" '
              'fillId="0"/></cellStyleXfs>'
              '<cellXfs count="2">'
              '<xf numFmtId="0" fontId="0" fillId="0" xfId="0" '
              'applyFont="1"/>'
              '<xf numFmtId="0" fontId="1" fillId="0" xfId="0" '
              'applyFont="1"/></cellXfs></styleSheet>')
    sheet = _sheet(
        '<c r="A1" t="inlineStr"><is><t>BodyVisible</t></is></c>'
        '<c r="B1" s="1" t="inlineStr"><is>'
        "<t>CellWingdings</t></is></c>"
        '<c r="C1" t="inlineStr"><is><r><rPr>'
        '<rFont val="Wingdings"/></rPr><t>RichWingdings</t></r>'
        "<r><t>RichShown</t></r></is></c>")
    doc = extract_document(_xlsx(d, "wing.xlsx", sheet, styles))
    assert "BodyVisible" in doc["text"]
    assert "RichShown" in doc["text"]
    assert "CellWingdings" not in doc["text"]
    assert "RichWingdings" not in doc["text"]
    assert doc["invisible_text_excluded"] == len(
        "CellWingdingsRichWingdings")


def test_xlsx_formula_cache_and_non_cell_text_limits():
    # Deliberate limits: cached formula values only; defined
    # names and cell comments are not extracted. Sheet tab
    # names are visible text.
    d = _tmp()
    sheet = _sheet(
        '<c r="A1" t="inlineStr"><is><t>BodyVisible</t></is></c>'
        '<c r="B1"><f>1+1</f></c>'
        '<c r="C1" t="str"><f>"UncachedNeedle"</f></c>'
        '<c r="D1"><f>SUM(A1:A2)</f><v>42</v></c>')
    path = _xlsx(
        d, "f.xlsx", sheet,
        workbook_extra=("<definedNames><definedName name=\"E\">"
                        "DefinedNeedle</definedName></definedNames>"),
        extra={"xl/comments1.xml":
               '<?xml version="1.0"?><comments><commentList>'
               '<comment ref="A1"><text><t>CommentNeedle</t>'
               "</text></comment></commentList></comments>"})
    text = extract_document(path)["text"]
    assert "BodyVisible" in text and "42" in text
    for hidden in ("UncachedNeedle", "DefinedNeedle",
                   "CommentNeedle"):
        assert hidden not in text, hidden
