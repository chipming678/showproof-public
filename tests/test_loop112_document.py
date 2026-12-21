"""Document check adversarial round 5 (loop112).

Attacks proven before fixing:
- PDF Form XObjects resolved through a file-global resource-name
  map: /Fm1 naming different forms on two pages extracted both
  forms on both pages, an 8-deep nested form chain multiplied
  its text, and a recursive form repeated to the depth cap.
  Forms now resolve in the invoking page/form's own /Resources
  scope (inherited through /Parent, shadowed by a form's own
  resources), recursion extracts once, and nesting past the cap
  fails by name instead of silently dropping text.
- DOCX textbox/shape text was never extracted: w:txbxContent
  sits under foreign DrawingML/VML wrappers the walk pruned,
  and DrawingML a:t shape text was ignored, so a needle in a
  textbox escaped not_contains. The displayed branch only:
  mc:Fallback textbox text stays excluded when the Choice wins.
- XLSX cells extracted in XML storage order, not address order
  (row 3 before row 1, B1 before A1), and a sheet state of
  " visible " was treated as not visible. Cells now read
  row-then-column; state is stripped/case-folded.
- Plain text kept ANSI-erased words (ESC[2K/2J) and C1 OSC
  (U+009D) hyperlink targets as displayed text.
- DOCX app.xml with two different Pages values reported the
  first; ambiguous metadata is now unknown.

Deliberate limits pinned: .odt/.rtf/.epub and other unsupported
extensions are refused by name (as are archives renamed
.docx/.xlsx and corrupted zips); DOCX comments/field codes are
not extracted; headers extract after body text; the minimal
PDF parser extracts in content-stream order (pdftotext lays
out by position); cursor-motion ANSI overwriting is not
modelled; a sheet tab name alone is extracted text; whitespace
counts toward min_length.
"""
import io
import os
import sys
import tarfile
import tempfile
import zipfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import showproof.document as document  # noqa: E402
from showproof.checks import run_check  # noqa: E402
from showproof.document import DocumentError, extract_document  # noqa: E402


def _tmp():
    return tempfile.mkdtemp(prefix="showproof-loop112-")


def _write(directory, name, data):
    path = os.path.join(directory, name)
    with open(path, "wb" if isinstance(data, bytes) else "w") as fh:
        fh.write(data)
    return path


def _extract(path):
    # The extraction cache is keyed by file identity, so a
    # minimal-parser read would otherwise serve the pdftotext
    # read of the same file (and vice versa).
    document._EXTRACT_CACHE.clear()
    return extract_document(path)


def _minimal(path):
    document._EXTRACT_CACHE.clear()
    original = document.safe_which
    document.safe_which = lambda _name: None
    try:
        return extract_document(path)
    finally:
        document.safe_which = original


def _refused(path):
    try:
        _extract(path)
    except DocumentError:
        return
    raise AssertionError(f"{path} extracted instead of refusing")


# ------------------------------------------------------- format refusal ---

_W = ('xmlns:w="http://schemas.openxmlformats.org/'
      'wordprocessingml/2006/main" '
      'xmlns:r="http://schemas.openxmlformats.org/'
      'officeDocument/2006/relationships" '
      'xmlns:mc="http://schemas.openxmlformats.org/'
      'markup-compatibility/2006" '
      'xmlns:wps="http://schemas.microsoft.com/office/word/2010/'
      'wordprocessingShape" '
      'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
      'xmlns:v="urn:schemas-microsoft-com:vml" mc:Ignorable="wps"')
_RELS = ('<?xml version="1.0"?><Relationships '
         'xmlns="http://schemas.openxmlformats.org/package/2006/'
         'relationships">%s</Relationships>')


def _para(text):
    return f"<w:p><w:r><w:t>{text}</w:t></w:r></w:p>"


def _docx(directory, name, body, extra=None):
    path = os.path.join(directory, name)
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("word/document.xml",
                    f'<?xml version="1.0"?><w:document {_W}>'
                    f"<w:body>{body}</w:body></w:document>")
        for part, data in (extra or {}).items():
            zf.writestr(part, data)
    return path


def test_unsupported_extensions_refused_by_name():
    d = _tmp()
    for name in ("report.odt", "report.rtf", "book.epub",
                 "report.doc", "report.pptx", "report.zip",
                 "report.tar", "page.html", "data.csv", "noext"):
        _refused(_write(d, name, "VisibleNeedle"))
    # Supported extensions are case-insensitive.
    assert "VisibleNeedle" in _extract(
        _write(d, "REPORT.TXT", "VisibleNeedle"))["text"]


def test_archive_as_document_and_corrupted_zip_refused():
    d = _tmp()
    cases = {
        # A plain zip, an ODT-shaped zip, and an EPUB-shaped zip
        # are not DOCX/XLSX however they are renamed.
        "arch.docx": {"readme.txt": "VisibleNeedle"},
        "arch.xlsx": {"readme.txt": "VisibleNeedle"},
        "odt.docx": {"mimetype":
                     "application/vnd.oasis.opendocument.text",
                     "content.xml": "<x>VisibleNeedle</x>"},
        "epub.xlsx": {"mimetype": "application/epub+zip",
                      "OEBPS/ch.xhtml": "VisibleNeedle"},
        "empty.docx": {},
        "empty.xlsx": {},
    }
    for name, parts in cases.items():
        path = os.path.join(d, name)
        with zipfile.ZipFile(path, "w") as zf:
            for part, data in parts.items():
                zf.writestr(part, data)
        _refused(path)
    # A tar renamed .docx is not a zip at all.
    path = os.path.join(d, "tar.docx")
    with tarfile.open(path, "w") as tf:
        data = b"VisibleNeedle"
        info = tarfile.TarInfo("a.txt")
        info.size = len(data)
        tf.addfile(info, io.BytesIO(data))
    _refused(path)
    # Corrupted zips: truncated, bad deflate, bad CRC.
    valid = _docx(d, "valid.docx", _para("VisibleNeedle"))
    with open(valid, "rb") as fh:
        raw = fh.read()
    _refused(_write(d, "trunc.docx", raw[:len(raw) // 2]))
    _refused(_write(d, "trunc2.docx", raw[:-10]))
    stored = os.path.join(d, "stored.docx")
    with zipfile.ZipFile(stored, "w", zipfile.ZIP_STORED) as zf:
        zf.writestr("word/document.xml",
                    f'<?xml version="1.0"?><w:document {_W}><w:body>'
                    + _para("VisibleNeedle")
                    + "</w:body></w:document>")
    with open(stored, "rb") as fh:
        blob = bytearray(fh.read())
    blob[blob.find(b"VisibleNeedle")] = ord("X")
    _refused(_write(d, "badcrc.docx", bytes(blob)))
    # Junk around the zip container is what readers accept too
    # (self-extracting archives); the parts still verify.
    assert "VisibleNeedle" in _extract(
        _write(d, "prepend.docx", b"JUNKJUNK" + raw))["text"]


# ------------------------------------------------------------------ PDF ---

def _stream(data, extra=b""):
    return (b"<< /Length " + str(len(data)).encode() + b" " + extra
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
_RES = b"/Resources << /Font << /F1 3 0 R >> %s >>"


def _form(text, extra=b""):
    return _stream(
        f"BT /F1 24 Tf 72 650 Td ({text}) Tj ET".encode(),
        b"/Type /XObject /Subtype /Form /BBox [0 0 612 792] "
        + extra)


def _page(contents, resources=b""):
    return (b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            b"/Contents " + str(contents).encode() + b" 0 R "
            + (_RES % resources) + b" >>")


def test_pdf_form_name_scoped_per_page():
    d = _tmp()
    # /Fm1 is a different form on each page: each displays once,
    # on its own page only.
    path = _pdf(d, "collide.pdf", [
        (1, b"<< /Type /Catalog /Pages 2 0 R >>"),
        (2, b"<< /Type /Pages /Kids [4 0 R 6 0 R] /Count 2 >>"),
        (3, _FONT),
        (4, _page(5, b"/XObject << /Fm1 8 0 R >>")),
        (5, _stream(b"/Fm1 Do")),
        (6, _page(7, b"/XObject << /Fm1 9 0 R >>")),
        (7, _stream(b"/Fm1 Do")),
        (8, _form("PageOneForm")),
        (9, _form("PageTwoForm")),
    ])
    for doc in (_minimal(path), _extract(path)):
        assert doc["text"].count("PageOneForm") == 1, doc
        assert doc["text"].count("PageTwoForm") == 1, doc
        assert doc["text"].index("PageOneForm") \
            < doc["text"].index("PageTwoForm")
    # A Do naming nothing in the page's own resources displays
    # nothing, even when a form of that name exists elsewhere.
    path = _pdf(d, "unscoped.pdf", [
        (1, b"<< /Type /Catalog /Pages 2 0 R >>"),
        (2, b"<< /Type /Pages /Kids [4 0 R] /Count 1 >>"),
        (3, _FONT),
        (4, _page(5)),
        (5, _stream(b"BT /F1 24 Tf 72 700 Td (VisibleText) Tj ET "
                    b"/Fm1 Do")),
        (8, _form("OrphanFormNeedle")),
        (9, b"<< /Resources << /XObject << /Fm1 8 0 R >> >> >>"),
    ])
    text = _minimal(path)["text"]
    assert "VisibleText" in text
    assert "OrphanFormNeedle" not in text
    # Resources inherited through /Parent still scope the page.
    path = _pdf(d, "inherited.pdf", [
        (1, b"<< /Type /Catalog /Pages 2 0 R >>"),
        (2, b"<< /Type /Pages /Kids [4 0 R] /Count 1 "
            + (_RES % b"/XObject << /Fm1 8 0 R >>") + b" >>"),
        (3, _FONT),
        (4, b"<< /Type /Page /Parent 2 0 R "
            b"/MediaBox [0 0 612 792] /Contents 5 0 R >>"),
        (5, _stream(b"/Fm1 Do")),
        (8, _form("InheritedForm")),
    ])
    assert "InheritedForm" in _minimal(path)["text"]


def test_pdf_form_nesting_shadowing_recursion_order():
    d = _tmp()
    # A form's own /Resources shadow the page's: the outer
    # form's /Fm1 is the inner form, not the page's decoy.
    path = _pdf(d, "shadow.pdf", [
        (1, b"<< /Type /Catalog /Pages 2 0 R >>"),
        (2, b"<< /Type /Pages /Kids [4 0 R] /Count 1 >>"),
        (3, _FONT),
        (4, _page(5, b"/XObject << /Fm1 10 0 R /Fm2 12 0 R >>")),
        (5, _stream(b"/Fm1 Do")),
        (10, _stream(b"/Fm1 Do",
                     b"/Type /XObject /Subtype /Form "
                     b"/BBox [0 0 612 792] "
                     + (_RES % b"/XObject << /Fm1 11 0 R >>"))),
        (11, _form("InnerShown")),
        (12, _form("DecoyNeedle")),
    ])
    text = _minimal(path)["text"]
    assert "InnerShown" in text and "DecoyNeedle" not in text
    # Eight-deep nesting extracts the innermost text once.
    objects = [
        (1, b"<< /Type /Catalog /Pages 2 0 R >>"),
        (2, b"<< /Type /Pages /Kids [4 0 R] /Count 1 >>"),
        (3, _FONT),
        (4, _page(5, b"/XObject << /Fm1 10 0 R >>")),
        (5, _stream(b"/Fm1 Do")),
    ]
    for i in range(8):
        obj_id = 10 + i
        if i < 7:
            objects.append((obj_id, _stream(
                b"/Fm1 Do",
                b"/Type /XObject /Subtype /Form "
                b"/BBox [0 0 612 792] "
                + (_RES % (b"/XObject << /Fm1 "
                           + str(obj_id + 1).encode()
                           + b" 0 R >>")))))
        else:
            objects.append((obj_id, _form("DeepFormNeedle")))
    path = _pdf(d, "deep.pdf", objects)
    assert _minimal(path)["text"].count("DeepFormNeedle") == 1
    assert _extract(path)["text"].count("DeepFormNeedle") == 1
    # A recursive form extracts its text once, not to the cap.
    path = _pdf(d, "recursive.pdf", [
        (1, b"<< /Type /Catalog /Pages 2 0 R >>"),
        (2, b"<< /Type /Pages /Kids [4 0 R] /Count 1 >>"),
        (3, _FONT),
        (4, _page(5, b"/XObject << /Fm1 8 0 R >>")),
        (5, _stream(b"BT /F1 24 Tf 72 700 Td (VisibleText) Tj ET "
                    b"/Fm1 Do")),
        (8, _stream(b"BT /F1 24 Tf 72 650 Td (RecursiveNeedle) "
                    b"Tj ET /Fm1 Do",
                    b"/Type /XObject /Subtype /Form "
                    b"/BBox [0 0 612 792] "
                    + (_RES % b"/XObject << /Fm1 8 0 R >>"))),
    ])
    text = _minimal(path)["text"]
    assert text.count("RecursiveNeedle") == 1, text
    # Invocation order is extraction order, repeats included.
    path = _pdf(d, "order.pdf", [
        (1, b"<< /Type /Catalog /Pages 2 0 R >>"),
        (2, b"<< /Type /Pages /Kids [4 0 R] /Count 1 >>"),
        (3, _FONT),
        (4, _page(5, b"/XObject << /Fm1 8 0 R >>")),
        (5, _stream(b"BT /F1 24 Tf 72 700 Td (BeforeForm) Tj ET "
                    b"/Fm1 Do "
                    b"BT /F1 24 Tf 72 600 Td (AfterForm) Tj ET "
                    b"/Fm1 Do")),
        (8, _form("InsideForm")),
    ])
    assert _minimal(path)["text"] == \
        "BeforeForm\nInsideForm\nAfterForm\nInsideForm"
    # Minimal parser: content-stream order, not position order
    # (pdftotext -layout orders by position; a documented
    # difference between the two paths).
    path = _pdf(d, "streamorder.pdf", [
        (1, b"<< /Type /Catalog /Pages 2 0 R >>"),
        (2, b"<< /Type /Pages /Kids [4 0 R] /Count 1 >>"),
        (3, _FONT),
        (4, _page(5)),
        (5, _stream(b"BT /F1 24 Tf 72 600 Td (SecondLine) Tj ET "
                    b"BT /F1 24 Tf 72 700 Td (FirstLine) Tj ET")),
    ])
    assert _minimal(path)["text"] == "SecondLine\nFirstLine"


# ----------------------------------------------------------------- DOCX ---

def test_docx_revisions_and_comments():
    d = _tmp()
    body = (
        _para("BodyVisible")
        + "<w:p><w:ins><w:r><w:t>InsertedShown</w:t></w:r></w:ins>"
        + "<w:del><w:r><w:delText>DeletedHidden</w:delText></w:r>"
          "</w:del>"
        + "<w:moveTo><w:r><w:t>MoveToShown</w:t></w:r></w:moveTo>"
        + "<w:moveFrom><w:r><w:t>MoveFromHidden</w:t></w:r>"
          "</w:moveFrom></w:p>"
        + '<w:customXmlMoveFromRangeStart w:id="1"/>'
        + _para("CustomMoveFromHidden")
        + '<w:customXmlMoveFromRangeEnd w:id="1"/>'
        + '<w:customXmlMoveToRangeStart w:id="2"/>'
        + _para("CustomMoveToShown")
        + '<w:customXmlMoveToRangeEnd w:id="2"/>'
        + '<w:customXmlDelRangeStart w:id="3"/>'
        + _para("CustomDelHidden")
        + '<w:customXmlDelRangeEnd w:id="3"/>'
        + '<w:customXmlInsRangeStart w:id="4"/>'
        + _para("CustomInsShown")
        + '<w:customXmlInsRangeEnd w:id="4"/>'
        + '<w:p><w:commentRangeStart w:id="1"/>'
          "<w:r><w:t>CommentedShown</w:t></w:r>"
          '<w:commentRangeEnd w:id="1"/>'
          '<w:r><w:commentReference w:id="1"/></w:r></w:p>'
        + '<w:p><w:fldSimple w:instr=" HYPERLINK '
          'http://evil.example "><w:r><w:t>FieldResultShown</w:t>'
          "</w:r></w:fldSimple></w:p>")
    comments = (f'<?xml version="1.0"?><w:comments {_W}>'
                '<w:comment w:id="1">' + _para("CommentNeedle")
                + "</w:comment></w:comments>")
    text = _extract(_docx(
        d, "rev.docx", body,
        {"word/comments.xml": comments}))["text"]
    for shown in ("BodyVisible", "InsertedShown", "MoveToShown",
                  "CustomMoveToShown", "CustomInsShown",
                  "CommentedShown", "FieldResultShown"):
        assert shown in text, shown
    # Comments and field codes are a documented limit: not
    # extracted, so not_contains does not cover them.
    for hidden in ("DeletedHidden", "MoveFromHidden",
                   "CustomMoveFromHidden", "CustomDelHidden",
                   "CommentNeedle", "evil.example"):
        assert hidden not in text, hidden


def test_docx_textbox_and_shape_text_extracted():
    d = _tmp()
    body = (
        _para("BodyVisible")
        # Displayed Choice textbox; its Fallback twin is not.
        + "<w:p><w:r><mc:AlternateContent>"
          '<mc:Choice Requires="wps"><w:drawing><a:graphic>'
          "<a:graphicData><wps:wsp><wps:txbx><w:txbxContent>"
          + _para("ChoiceTextbox")
          + "</w:txbxContent></wps:txbx></wps:wsp></a:graphicData>"
            "</a:graphic></w:drawing></mc:Choice>"
            "<mc:Fallback><w:pict><v:shape><v:textbox>"
            "<w:txbxContent>" + _para("FallbackTextbox")
          + "</w:txbxContent></v:textbox></v:shape></w:pict>"
            "</mc:Fallback></mc:AlternateContent></w:r></w:p>"
        # Plain drawing textbox and DrawingML shape text.
        + "<w:p><w:r><w:drawing><a:graphic><a:graphicData>"
          "<wps:wsp><wps:txbx><w:txbxContent>"
          + _para("DrawingTextbox")
          + "</w:txbxContent></wps:txbx></wps:wsp></a:graphicData>"
            "</a:graphic></w:drawing></w:r></w:p>"
        + "<w:p><w:r><w:drawing><a:graphic><a:graphicData>"
          "<a:sp><a:txBody><a:p><a:r><a:t>ShapeTextShown</a:t>"
          "</a:r></a:p></a:txBody></a:sp></a:graphicData>"
          "</a:graphic></w:drawing></w:r></w:p>"
        # Foreign text in a run, and w:t in a drawing outside
        # txbxContent, are markup Word ignores.
        + "<w:p><w:r><a:t>ForeignRunNeedle</a:t>"
          "<w:t>RunShown</w:t></w:r></w:p>"
        + "<w:p><w:r><w:drawing><a:graphic><a:graphicData>"
          "<w:p><w:r><w:t>LooseDrawingNeedle</w:t></w:r></w:p>"
          "</a:graphicData></a:graphic></w:drawing></w:r></w:p>")
    text = _extract(_docx(d, "textbox.docx", body))["text"]
    for shown in ("BodyVisible", "ChoiceTextbox", "DrawingTextbox",
                  "ShapeTextShown", "RunShown"):
        assert shown in text, shown
    for hidden in ("FallbackTextbox", "ForeignRunNeedle",
                   "LooseDrawingNeedle"):
        assert hidden not in text, hidden
    # The needle in a textbox now fails not_contains.
    result = run_check({"type": "document", "path": "textbox.docx",
                        "not_contains": "ChoiceTextbox"}, d)
    assert not result.passed


def test_docx_header_extracts_after_body():
    # Pinned order: body, then referenced headers/footers, then
    # notes — not visual page order.
    d = _tmp()
    body = (_para("BodyText")
            + '<w:sectPr><w:headerReference w:type="default" '
              'r:id="rId1"/></w:sectPr>')
    rels = _RELS % (
        '<Relationship Id="rId1" Type="http://schemas.'
        'openxmlformats.org/officeDocument/2006/relationships/'
        'header" Target="header1.xml"/>')
    header = (f'<?xml version="1.0"?><w:hdr {_W}>'
              + _para("HeaderText") + "</w:hdr>")
    text = _extract(_docx(
        d, "hdr.docx", body,
        {"word/_rels/document.xml.rels": rels,
         "word/header1.xml": header}))["text"]
    assert text == "BodyText\nHeaderText"


# ----------------------------------------------------------------- XLSX ---

def _xlsx(directory, name, sheets, extra=None):
    """sheets: [(name, state, sheet_xml)] in workbook order."""
    path = os.path.join(directory, name)
    rels, decl = "", ""
    for i, (sheet_name, state, _xml) in enumerate(sheets, 1):
        decl += (f'<sheet name="{sheet_name}" sheetId="{i}" '
                 f'state="{state}" r:id="rId{i}"/>')
        rels += (f'<Relationship Id="rId{i}" Type="http://schemas.'
                 'openxmlformats.org/officeDocument/2006/'
                 'relationships/worksheet" '
                 f'Target="worksheets/sheet{i}.xml"/>')
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr(
            "xl/workbook.xml",
            '<?xml version="1.0"?><workbook xmlns:r="http://schemas.'
            'openxmlformats.org/officeDocument/2006/relationships">'
            "<sheets>" + decl + "</sheets></workbook>")
        zf.writestr("xl/_rels/workbook.xml.rels", _RELS % rels)
        for i, (_n, _s, xml) in enumerate(sheets, 1):
            zf.writestr(f"xl/worksheets/sheet{i}.xml", xml)
        for part, data in (extra or {}).items():
            zf.writestr(part, data)
    return path


def _sheet(rows, cols=""):
    return ('<?xml version="1.0"?><worksheet>' + cols
            + "<sheetData>" + rows + "</sheetData></worksheet>")


def _cell(ref, text):
    return (f'<c r="{ref}" t="inlineStr"><is><t>{text}</t></is></c>')


def test_xlsx_hidden_sheets_rows_columns():
    d = _tmp()
    visible = _sheet(f'<row r="1">{_cell("A1", "VisibleCell")}</row>')
    hidden = _sheet(
        f'<row r="1">{_cell("A1", "HiddenSheetNeedle")}</row>')
    for state in ("hidden", "veryHidden", "Hidden", " hidden ",
                  "VERYHIDDEN"):
        doc = _extract(_xlsx(d, "hs.xlsx", [
            ("Vis", "visible", visible), ("Hid", state, hidden)]))
        assert doc["sheets"] == 1, state
        assert "VisibleCell" in doc["text"], state
        assert "HiddenSheetNeedle" not in doc["text"], state
        assert "Hid" not in doc["text"], state
    # A whitespace-padded visible state is visible; an unknown
    # state is not (fail closed, no visible sheet = refused).
    doc = _extract(_xlsx(d, "vs.xlsx",
                         [("S", " visible ", visible)]))
    assert "VisibleCell" in doc["text"]
    _refused(_xlsx(d, "bogus.xlsx", [("S", "bogus", visible)]))
    # Hidden rows/columns in their spelling variants.
    rows = (
        f'<row r="1">{_cell("A1", "Row1Shown")}'
        f'{_cell("B1", "HiddenColNeedle")}'
        f'{_cell("C1", "ZeroColNeedle")}</row>'
        f'<row r="2" hidden="1">{_cell("A2", "HiddenRowNeedle")}</row>'
        f'<row r="3" hidden="true">'
        f'{_cell("A3", "HiddenRowTrue")}</row>'
        f'<row r="4" hidden=" true ">'
        f'{_cell("A4", "HiddenRowSpace")}</row>'
        f'<row r="5" outlineLevel="1" hidden="1">'
        f'{_cell("A5", "GroupedHidden")}</row>')
    cols = ('<cols><col min="2" max="2" hidden="1"/>'
            '<col min="3" max="3" width="0" customWidth="1"/></cols>')
    doc = _extract(_xlsx(d, "rows.xlsx",
                         [("S", "visible", _sheet(rows, cols))]))
    assert "Row1Shown" in doc["text"]
    for hidden_text in ("HiddenColNeedle", "ZeroColNeedle",
                        "HiddenRowNeedle", "HiddenRowTrue",
                        "HiddenRowSpace", "GroupedHidden"):
        assert hidden_text not in doc["text"], hidden_text


def test_xlsx_extraction_ordering():
    d = _tmp()
    # Storage order row 3, row 1, row 2 and B before A reads
    # back in address order.
    xml = _sheet(
        f'<row r="3">{_cell("B3", "ThirdB")}{_cell("A3", "ThirdA")}'
        "</row>"
        f'<row r="1">{_cell("B1", "FirstB")}{_cell("A1", "FirstA")}'
        "</row>"
        f'<row r="2">{_cell("A2", "SecondA")}</row>')
    text = _extract(_xlsx(d, "order.xlsx",
                          [("S", "visible", xml)]))["text"]
    assert text == "S\nFirstA\nFirstB\nSecondA\nThirdA\nThirdB"
    # Sheets extract in workbook order, tab name before cells.
    doc = _extract(_xlsx(d, "sheets.xlsx", [
        ("Beta", "visible",
         _sheet(f'<row r="1">{_cell("A1", "BetaCell")}</row>')),
        ("Alpha", "visible",
         _sheet(f'<row r="1">{_cell("A1", "AlphaCell")}</row>')),
    ]))
    assert doc["text"] == "Beta\nBetaCell\nAlpha\nAlphaCell"
    assert doc["sheets"] == 2


# ------------------------------------------------------------------ TXT ---

def test_plain_text_ansi_erase_and_c1_strings():
    d = _tmp()
    for name, content in (
            ("erase2k.txt", "SECRET\x1b[2KVisibleText\n"),
            ("erase1k.txt", "SECRET\x1b[1KVisibleText\n"),
            ("clear.txt", "SECRET\x1b[2JVisibleText\n"),
            ("line2.txt", "FirstLine\nSECRET\x1b[2KVisibleText\n")):
        doc = _extract(_write(d, name, content))
        assert "SECRET" not in doc["text"], name
        assert "VisibleText" in doc["text"], name
        assert doc["invisible_text_excluded"] == len("SECRET"), name
    assert "FirstLine" in _extract(
        os.path.join(d, "line2.txt"))["text"]
    # C1 OSC hyperlink target is not displayed text; the link
    # text is. DCS payloads likewise.
    doc = _extract(_write(
        d, "c1osc.txt",
        "Visible \x9d8;;http://evil.example\x07LinkText"
        "\x9d8;;\x07 end\n"))
    assert "LinkText" in doc["text"]
    assert "evil.example" not in doc["text"]
    doc = _extract(_write(
        d, "dcs.txt", "Visible \x1bPz$PayloadNeedle\x1b\\Shown\n"))
    assert "PayloadNeedle" not in doc["text"]
    assert "Shown" in doc["text"]


# ------------------------------------------------- min_length and pages ---

def test_min_length_counts_only_extracted_visible_text():
    d = _tmp()
    # Concealed, white-on-white, and hidden-row padding do not
    # count toward min_length.
    _write(d, "len.txt",
           "Visible \x1b[8m" + "H" * 100 + "\x1b[28m\n")
    assert not run_check(
        {"type": "document", "path": "len.txt",
         "min_length": 50}, d).passed
    body = (_para("Visible")
            + '<w:p><w:r><w:rPr><w:color w:val="FFFFFF"/></w:rPr>'
              "<w:t>" + "W" * 100 + "</w:t></w:r></w:p>")
    _docx(d, "white.docx", body)
    assert not run_check(
        {"type": "document", "path": "white.docx",
         "min_length": 50}, d).passed
    _xlsx(d, "hidden.xlsx", [("S", "visible", _sheet(
        f'<row r="1">{_cell("A1", "Visible")}</row>'
        f'<row r="2" hidden="1">{_cell("A2", "H" * 100)}</row>'))])
    assert not run_check(
        {"type": "document", "path": "hidden.xlsx",
         "min_length": 50}, d).passed
    # A blank document proves nothing, min_length 0 included.
    _write(d, "blank.txt", "   \n")
    assert not run_check(
        {"type": "document", "path": "blank.txt"}, d).passed
    assert not run_check(
        {"type": "document", "path": "blank.txt",
         "min_length": 0}, d).passed
    # Pinned: a sheet tab name is extracted text, so a workbook
    # with no cells still has that much content.
    _xlsx(d, "onlysheet.xlsx", [("MySheet", "visible", _sheet(""))])
    assert run_check(
        {"type": "document", "path": "onlysheet.xlsx",
         "min_length": 5}, d).passed


def test_pages_honesty():
    d = _tmp()
    _write(d, "len.txt", "VisibleText\n")
    _xlsx(d, "book.xlsx", [("S", "visible", _sheet(
        f'<row r="1">{_cell("A1", "VisibleCell")}</row>'))])
    _docx(d, "plain.docx", _para("VisibleText"))
    # Unknown page counts fail every bound, 0 included: unknown
    # is not a guess in either direction.
    for name in ("len.txt", "book.xlsx", "plain.docx"):
        for bound in ({"pages": 1}, {"min_pages": 1},
                      {"max_pages": 9}, {"pages": 0},
                      {"max_pages": 0}):
            result = run_check(
                {"type": "document", "path": name, **bound}, d)
            assert not result.passed, (name, bound)
            assert any("page count unknown" in failure
                       for failure in result.failures), \
                (name, bound, result.failures)
    # DOCX Pages metadata: one plausible value counts, two
    # different values are ambiguous and unknown, implausible
    # values are unknown.
    def pages_doc(name, pages_xml):
        return _extract(_docx(
            d, name, _para("VisibleText"),
            {"docProps/app.xml":
             '<?xml version="1.0"?><Properties xmlns="http://'
             'schemas.openxmlformats.org/officeDocument/2006/'
             f'extended-properties">{pages_xml}</Properties>'}))
    assert pages_doc("p3.docx", "<Pages>3</Pages>")["pages"] == 3
    assert pages_doc(
        "psame.docx",
        "<Pages>3</Pages><Pages>3</Pages>")["pages"] == 3
    assert pages_doc(
        "pdiff.docx",
        "<Pages>3</Pages><Pages>4</Pages>")["pages"] is None
    for label, xml in (("zero", "<Pages>0</Pages>"),
                       ("neg", "<Pages>-3</Pages>"),
                       ("float", "<Pages>2.5</Pages>"),
                       ("huge", "<Pages>9999999</Pages>")):
        assert pages_doc(f"p{label}.docx", xml)["pages"] is None
    # PDF /Count lies do not inflate the page tree, on either
    # extraction path.
    path = _pdf(d, "countlie.pdf", [
        (1, b"<< /Type /Catalog /Pages 2 0 R >>"),
        (2, b"<< /Type /Pages /Kids [4 0 R] /Count 99 >>"),
        (3, _FONT),
        (4, _page(5)),
        (5, _stream(b"BT /F1 24 Tf 72 650 Td (VisibleText) Tj ET")),
    ])
    assert _minimal(path)["pages"] == 1
    try:
        # pdftotext may refuse the inconsistent tree outright;
        # either way it never reports the lying /Count.
        assert _extract(path)["pages"] == 1
    except DocumentError:
        pass
