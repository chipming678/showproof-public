"""Document check adversarial round 10 (loop251).

Bugs exposed and fixed here:
- DOCX w:caps/w:smallCaps (direct, character/paragraph style,
  docDefaults) and DrawingML cap="all"/"small" shape text
  extracted the stored lowercase spelling: the displayed
  uppercase word escaped not_contains and the unseen lowercase
  earned contains.
- Markdown character references were not decoded outside code:
  "&#83;ECRET" renders SECRET but PASSed not_contains and
  failed a legit contains. Prose/raw-HTML references now decode
  (after the hidden-HTML strip, so &lt;div&gt; stays literal);
  inline code and fences stay verbatim, .txt stays literal.
- DOCX Pages metadata was trusted up to 1,000,000: a one-line
  DOCX declaring Pages=999999 proved min_pages=500000. Counts
  beyond a generous plausibility bound from the package's
  text/paragraphs/breaks/drawings are now unknown.
- XLSX fullCalcOnLoad: the reader recomputes formulas on open,
  so a stale cached value proved contains and the recomputed
  forbidden value escaped not_contains. Refused by name when a
  visible sheet carries formulas; the flag alone is harmless.

Probed sound and pinned: tracked ins/moveTo count, del/moveFrom
do not; comments, alt text, core metadata, glossary, embedded
objects, customXml parts, hyperlink display/tooltip/target,
veryHidden sheet and its tab name, PDF outline/embedded-file/
metadata/sticky-note/link-Contents/hidden-annotation text do
not count; displayed FreeText, XLSX printed header/footer, and
cells outside the print area do; outline-collapsed rows/cols
without the hidden flag still display; formula cached values
count, uncached do not; a scanned PDF proves pages only;
optional-content off layers, duplicate zip parts, zip-bomb
caps, unsupported .pptx/.odt/.html, BOM encodings, CR/backspace
literals, excerpt masking of adjacent tokens (settle246
parity), and needle bidi/invisible parity with the text check
(loop228) all hold.
"""
import os
import sys
import tempfile
import zipfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import showproof.document as document  # noqa: E402
from showproof.checks import run_check  # noqa: E402
from showproof.document import DocumentError, extract_document  # noqa: E402

_W = ('xmlns:w="http://schemas.openxmlformats.org/'
      'wordprocessingml/2006/main" '
      'xmlns:r="http://schemas.openxmlformats.org/'
      'officeDocument/2006/relationships" '
      'xmlns:a="http://schemas.openxmlformats.org/'
      'drawingml/2006/main"')
_RT = ("http://schemas.openxmlformats.org/officeDocument/2006/"
       "relationships/")
_RELS = ('<?xml version="1.0"?><Relationships '
         'xmlns="http://schemas.openxmlformats.org/package/2006/'
         'relationships">%s</Relationships>')


def _tmp():
    return tempfile.mkdtemp(prefix="showproof-loop251-")


def _write(directory, name, data):
    path = os.path.join(directory, name)
    with open(path, "wb" if isinstance(data, bytes) else "w") as fh:
        fh.write(data)
    return path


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


def _rel(rid, kind, target, extra=""):
    return (f'<Relationship Id="{rid}" Type="{_RT}{kind}" '
            f'Target="{target}"{extra}/>')


def _xlsx(directory, name, sheet, wb_extra="", extra=None,
          sheets_extra=""):
    path = os.path.join(directory, name)
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr(
            "xl/workbook.xml",
            '<workbook xmlns="http://schemas.openxmlformats.org/'
            'spreadsheetml/2006/main" xmlns:r="http://schemas.'
            'openxmlformats.org/officeDocument/2006/relationships">'
            f'<sheets><sheet name="Visible" sheetId="1" '
            f'r:id="rId1"/>{sheets_extra}</sheets>{wb_extra}'
            '</workbook>')
        zf.writestr("xl/_rels/workbook.xml.rels", _RELS % (
            _rel("rId1", "worksheet", "worksheets/sheet1.xml")
            + _rel("rId2", "worksheet", "worksheets/sheet2.xml")))
        zf.writestr(
            "xl/worksheets/sheet1.xml",
            '<worksheet xmlns="http://schemas.openxmlformats.org/'
            'spreadsheetml/2006/main" xmlns:r="http://schemas.'
            'openxmlformats.org/officeDocument/2006/'
            f'relationships">{sheet}</worksheet>')
        for part, data in (extra or {}).items():
            zf.writestr(part, data)
    return path


def _cell(ref, text):
    return (f'<c r="{ref}" t="inlineStr"><is><t>{text}</t></is></c>')


def _run(directory, name, **check):
    return run_check({"type": "document", "path": name, **check},
                     base_dir=directory)


# ------------------------------------------------------------ caps --

def test_docx_caps_extract_as_displayed():
    d = _tmp()
    body = (
        _para("Body")
        + '<w:p><w:r><w:rPr><w:caps/></w:rPr>'
          "<w:t>directneedle</w:t></w:r></w:p>"
        + '<w:p><w:r><w:rPr><w:smallCaps/></w:rPr>'
          "<w:t>smallneedle</w:t></w:r></w:p>"
        + '<w:p><w:r><w:rPr><w:caps w:val="false"/></w:rPr>'
          "<w:t>capsOffNeedle</w:t></w:r></w:p>"
        + '<w:p><w:pPr><w:pStyle w:val="CapsStyle"/></w:pPr>'
          "<w:r><w:t>styledneedle</w:t></w:r></w:p>"
        + '<w:p><w:r><w:rPr><w:rStyle w:val="CharCaps"/></w:rPr>'
          "<w:t>charneedle</w:t></w:r></w:p>"
        # Direct off overrides a styled on.
        + '<w:p><w:r><w:rPr><w:rStyle w:val="CharCaps"/>'
          '<w:caps w:val="0"/></w:rPr>'
          "<w:t>overrideNeedle</w:t></w:r></w:p>")
    styles = (
        f'<w:styles {_W}>'
        '<w:style w:type="paragraph" w:styleId="CapsStyle">'
        "<w:rPr><w:caps/></w:rPr></w:style>"
        '<w:style w:type="character" w:styleId="CharCaps">'
        "<w:rPr><w:smallCaps/></w:rPr></w:style></w:styles>")
    path = _docx(d, "caps.docx", body, {
        "word/styles.xml": styles,
        "word/_rels/document.xml.rels": _RELS % _rel(
            "rId1", "styles", "styles.xml")})
    text = extract_document(path)["text"]
    for shown in ("DIRECTNEEDLE", "SMALLNEEDLE", "STYLEDNEEDLE",
                  "CHARNEEDLE", "capsOffNeedle", "overrideNeedle"):
        assert shown in text, text
    assert not _run(d, "caps.docx",
                    not_contains="DIRECTNEEDLE").passed
    assert not _run(d, "caps.docx",
                    contains="directneedle").passed


def test_docx_docdefaults_caps_and_drawing_cap():
    d = _tmp()
    styles = (f'<w:styles {_W}><w:docDefaults><w:rPrDefault>'
              "<w:rPr><w:caps/></w:rPr></w:rPrDefault>"
              "</w:docDefaults></w:styles>")
    path = _docx(d, "dd.docx", _para("defaultneedle"), {
        "word/styles.xml": styles,
        "word/_rels/document.xml.rels": _RELS % _rel(
            "rId1", "styles", "styles.xml")})
    assert extract_document(path)["text"] == "DEFAULTNEEDLE"
    body = _para("Body") + (
        '<w:p><w:r><w:drawing><a:graphic><a:graphicData>'
        "<a:sp><a:txBody>"
        '<a:p><a:pPr><a:defRPr cap="all"/></a:pPr>'
        "<a:r><a:t>defneedle</a:t></a:r>"
        '<a:r><a:rPr cap="none"/><a:t>plainNeedle</a:t></a:r>'
        "</a:p>"
        '<a:p><a:r><a:rPr cap="small"/><a:t>smallshape</a:t>'
        "</a:r></a:p>"
        "</a:txBody></a:sp></a:graphicData></a:graphic>"
        "</w:drawing></w:r></w:p>")
    text = extract_document(_docx(d, "shape.docx", body))["text"]
    assert "DEFNEEDLE" in text and "plainNeedle" in text, text
    assert "SMALLSHAPE" in text, text


def test_xlsx_drawing_cap():
    d = _tmp()
    drawing = (
        '<xdr:wsDr xmlns:xdr="http://schemas.openxmlformats.org/'
        'drawingml/2006/spreadsheetDrawing" xmlns:a="http://'
        'schemas.openxmlformats.org/drawingml/2006/main">'
        "<xdr:sp><xdr:txBody><a:p>"
        '<a:r><a:rPr cap="all"/><a:t>sheetshape</a:t></a:r>'
        "</a:p></xdr:txBody></xdr:sp></xdr:wsDr>")
    sheet = ("<sheetData><row r=\"1\">" + _cell("A1", "Cell")
             + '</row></sheetData><drawing r:id="rId5"/>')
    path = _xlsx(d, "draw.xlsx", sheet, extra={
        "xl/drawings/drawing1.xml": drawing,
        "xl/worksheets/_rels/sheet1.xml.rels": _RELS % _rel(
            "rId5", "drawing", "../drawings/drawing1.xml")})
    assert "SHEETSHAPE" in extract_document(path)["text"]


# -------------------------------------------------------- entities --

def test_markdown_entities_decode_outside_code():
    d = _tmp()
    path = _write(
        d, "ent.md",
        "Body &#83;ECRET &amp; &Tab;Tabbed &copy; "
        "`&#83;CodeNeedle` &lt;div&gt;LiteralNeedle&lt;/div&gt;\n"
        "\n```\n&#83;FenceNeedle\n```\n")
    text = extract_document(path)["text"]
    assert "SECRET" in text and "©" in text, text
    assert "&#83;CodeNeedle" in text, text
    assert "&#83;FenceNeedle" in text, text
    assert "<div>LiteralNeedle</div>" in text, text
    assert not _run(d, "ent.md", not_contains="SECRET").passed
    # Plain text is literal: no entity decoding in .txt.
    path = _write(d, "ent.txt", "Body &#83;ECRET\n")
    assert "&#83;ECRET" in extract_document(path)["text"]


# ----------------------------------------------------------- pages --

def test_docx_pages_metadata_plausibility():
    d = _tmp()
    app = "<Properties><Pages>%d</Pages></Properties>"
    lie = _docx(d, "lie.docx", _para("Hi"),
                {"docProps/app.xml": app % 999999})
    assert extract_document(lie)["pages"] is None
    assert not _run(d, "lie.docx", contains="Hi",
                    min_pages=500000).passed
    # Plausible metadata still proves (sparse short document).
    ok = _docx(d, "ok.docx",
               _para("Quarterly Summary")
               + _para("Revenue grew 12 percent"),
               {"docProps/app.xml": app % 3})
    assert extract_document(ok)["pages"] == 3
    assert _run(d, "ok.docx", contains="Revenue",
                min_pages=2).passed
    # A picture book: drawings carry the page count.
    pics = _para("Captions") + "".join(
        '<w:p><w:r><w:drawing/></w:r></w:p>' for _ in range(40))
    book = _docx(d, "pics.docx", pics,
                 {"docProps/app.xml": app % 40})
    assert extract_document(book)["pages"] == 40
    # Explicit page breaks carry it too.
    breaks = "".join(
        '<w:p><w:r><w:br w:type="page"/></w:r></w:p>'
        for _ in range(30)) + _para("End")
    doc = _docx(d, "breaks.docx", breaks,
                {"docProps/app.xml": app % 31})
    assert extract_document(doc)["pages"] == 31


# --------------------------------------------------- fullCalcOnLoad --

def test_xlsx_full_calc_on_load_refused_with_formulas():
    d = _tmp()
    sheet = ('<sheetData><row r="1"><c r="A1" t="str">'
             '<f>CONCAT("SEC","RET")</f><v>CachedNeedle</v></c>'
             "</row></sheetData>")
    path = _xlsx(d, "calc.xlsx", sheet,
                 wb_extra='<calcPr fullCalcOnLoad="1"/>')
    try:
        extract_document(path)
        raise AssertionError("fullCalcOnLoad cache accepted")
    except DocumentError as exc:
        assert "fullCalcOnLoad" in str(exc)
    assert not _run(d, "calc.xlsx",
                    contains="CachedNeedle").passed
    # Flag without formulas changes nothing a reader sees.
    plain = ('<sheetData><row r="1">' + _cell("A1", "PlainCell")
             + "</row></sheetData>")
    path = _xlsx(d, "plain.xlsx", plain,
                 wb_extra='<calcPr fullCalcOnLoad="true"/>')
    assert "PlainCell" in extract_document(path)["text"]
    # Formulas without the flag count their cached value;
    # an uncached formula counts nothing.
    path = _xlsx(d, "cached.xlsx", sheet)
    assert "CachedNeedle" in extract_document(path)["text"]
    uncached = ('<sheetData><row r="1"><c r="A1"><f>1+1</f></c>'
                + _cell("B1", "Shown") + "</row></sheetData>")
    text = extract_document(_xlsx(d, "uncached.xlsx",
                                  uncached))["text"]
    assert "Shown" in text and "1+1" not in text


# ------------------------------------------------------------ pins --

def test_docx_revisions_and_non_body_parts():
    d = _tmp()
    body = (
        _para("Body")
        + "<w:p><w:ins><w:r><w:t>InsNeedle</w:t></w:r></w:ins>"
          "<w:moveTo><w:r><w:t>MoveToNeedle</w:t></w:r></w:moveTo>"
          "<w:del><w:r><w:delText>DelNeedle</w:delText></w:r>"
          "</w:del>"
          "<w:moveFrom><w:r><w:t>MoveFromNeedle</w:t></w:r>"
          "</w:moveFrom></w:p>"
        + '<w:p><w:commentRangeStart w:id="0"/><w:r>'
          "<w:t>Anchored</w:t></w:r>"
          '<w:commentRangeEnd w:id="0"/></w:p>'
        + '<w:p><w:r><w:drawing><wp:inline xmlns:wp="urn:wp">'
          '<wp:docPr id="1" name="AltNeedle" descr="DescrNeedle"/>'
          "</wp:inline></w:drawing></w:r></w:p>")
    path = _docx(d, "rev.docx", body, {
        "word/comments.xml":
            f'<w:comments {_W}><w:comment w:id="0">'
            + _para("CommentNeedle") + "</w:comment></w:comments>",
        "docProps/core.xml":
            '<cp:coreProperties xmlns:cp="urn:x" '
            'xmlns:dc="http://purl.org/dc/elements/1.1/">'
            "<dc:title>MetaNeedle</dc:title></cp:coreProperties>",
        "word/glossary/document.xml":
            f'<w:document {_W}><w:body>'
            + _para("GlossaryNeedle") + "</w:body></w:document>",
        "word/embeddings/oleObject1.bin": b"EmbedNeedle",
        "customXml/item1.xml": "<x>CustomPartNeedle</x>"})
    text = extract_document(path)["text"]
    assert "InsNeedle" in text and "MoveToNeedle" in text
    for hidden in ("DelNeedle", "MoveFromNeedle", "CommentNeedle",
                   "AltNeedle", "DescrNeedle", "MetaNeedle",
                   "GlossaryNeedle", "EmbedNeedle",
                   "CustomPartNeedle"):
        assert hidden not in text, (hidden, text)


def test_xlsx_hidden_and_non_cell_text():
    d = _tmp()
    sheet = (
        '<cols><col min="2" max="2" outlineLevel="1" '
        'collapsed="1"/></cols>'
        '<sheetData><row r="1">' + _cell("A1", "CellText")
        + _cell("B1", "CollapsedColNeedle") + "</row>"
        '<row r="2" outlineLevel="1" collapsed="1">'
        + _cell("A2", "CollapsedRowNeedle") + "</row></sheetData>"
        '<hyperlinks><hyperlink ref="A1" r:id="rId9" '
        'display="DisplayNeedle" tooltip="TooltipNeedle"/>'
        "</hyperlinks>"
        "<headerFooter><oddHeader>&amp;CHeaderNeedle</oddHeader>"
        "<oddFooter>&amp;CFooterNeedle</oddFooter>"
        "</headerFooter>")
    hidden_sheet = (
        '<worksheet xmlns="http://schemas.openxmlformats.org/'
        'spreadsheetml/2006/main"><sheetData><row r="1">'
        + _cell("A1", "VeryHiddenNeedle")
        + "</row></sheetData></worksheet>")
    path = _xlsx(
        d, "misc.xlsx", sheet,
        sheets_extra='<sheet name="SecretSheet" sheetId="2" '
                     'state="veryHidden" r:id="rId2"/>',
        extra={
            "xl/worksheets/sheet2.xml": hidden_sheet,
            "xl/worksheets/_rels/sheet1.xml.rels": _RELS % _rel(
                "rId9", "hyperlink", "http://example.com/UriNeedle",
                ' TargetMode="External"')})
    text = extract_document(path)["text"]
    for shown in ("CellText", "CollapsedColNeedle",
                  "CollapsedRowNeedle", "HeaderNeedle",
                  "FooterNeedle"):
        assert shown in text, text
    for hidden in ("DisplayNeedle", "TooltipNeedle", "UriNeedle",
                   "VeryHiddenNeedle", "SecretSheet"):
        assert hidden not in text, (hidden, text)


def _pdf(directory, name, objs):
    out = b"%PDF-1.4\n"
    offsets = {}
    for num, body in objs:
        offsets[num] = len(out)
        out += f"{num} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    count = max(offsets) + 1
    out += f"xref\n0 {count}\n0000000000 65535 f \n".encode()
    for i in range(1, count):
        out += f"{offsets.get(i, 0):010d} 00000 n \n".encode()
    out += (f"trailer << /Size {count} /Root 1 0 R >>\n"
            f"startxref\n{xref}\n%%EOF\n").encode()
    return _write(directory, name, out)


def _stream(data, extra=""):
    return (b"<< /Length %d %s >>\nstream\n"
            % (len(data), extra.encode())) + data + b"\nendstream"


def _minimal(path):
    original = document.safe_which
    document.safe_which = lambda _name: None
    try:
        return extract_document(path)
    finally:
        document.safe_which = original


_FONT = (b"/Resources << /Font << /F1 << /Type /Font "
         b"/Subtype /Type1 /BaseFont /Helvetica >> >> >>")


def test_pdf_annotations_layers_outline_scanned():
    d = _tmp()
    content = b"BT /F1 24 Tf 72 720 Td (BodyText) Tj ET"
    path = _pdf(d, "annot.pdf", [
        (1, b"<< /Type /Catalog /Pages 2 0 R /Outlines 9 0 R >>"),
        (2, b"<< /Type /Pages /Kids [3 0 R] /Count 999 >>"),
        (3, b"<< /Type /Page /Parent 2 0 R /MediaBox "
            b"[0 0 612 792] /Contents 4 0 R /Annots "
            b"[5 0 R 6 0 R 7 0 R 8 0 R] " + _FONT + b" >>"),
        (4, _stream(content)),
        (5, b"<< /Type /Annot /Subtype /Link /Rect [0 0 100 20] "
            b"/Contents (LinkContentsNeedle) /A << /S /URI "
            b"/URI (http://x/UriNeedle) >> >>"),
        (6, b"<< /Type /Annot /Subtype /Text /Rect [0 0 20 20] "
            b"/Contents (StickyNeedle) >>"),
        (7, b"<< /Type /Annot /Subtype /FreeText "
            b"/Rect [72 600 300 650] /Contents (FreeTextNeedle) "
            b"/DA (/Helv 12 Tf 0 g) >>"),
        (8, b"<< /Type /Annot /Subtype /FreeText "
            b"/Rect [72 500 300 550] "
            b"/Contents (HiddenAnnotNeedle) /F 2 "
            b"/DA (/Helv 12 Tf 0 g) >>"),
        (9, b"<< /Type /Outlines /First 10 0 R /Last 10 0 R "
            b"/Count 1 >>"),
        (10, b"<< /Title (OutlineNeedle) /Parent 9 0 R "
             b"/Dest [3 0 R /XYZ 0 792 0] >>")])
    doc = _minimal(path)
    assert doc["pages"] == 1  # /Count 999 is a lie; tree wins
    assert "FreeTextNeedle" in doc["text"]
    for hidden in ("LinkContentsNeedle", "UriNeedle",
                   "StickyNeedle", "HiddenAnnotNeedle",
                   "OutlineNeedle"):
        assert hidden not in doc["text"], doc["text"]
    # Off optional-content layer does not count.
    layered = (b"BT /F1 24 Tf 72 720 Td (BodyText) Tj ET "
               b"/OC /oc1 BDC BT /F1 24 Tf 72 680 Td "
               b"(LayerOffNeedle) Tj ET EMC")
    path = _pdf(d, "layer.pdf", [
        (1, b"<< /Type /Catalog /Pages 2 0 R /OCProperties "
            b"<< /OCGs [5 0 R] /D << /OFF [5 0 R] >> >> >>"),
        (2, b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>"),
        (3, b"<< /Type /Page /Parent 2 0 R /MediaBox "
            b"[0 0 612 792] /Contents 4 0 R /Resources "
            b"<< /Font << /F1 << /Type /Font /Subtype /Type1 "
            b"/BaseFont /Helvetica >> >> /Properties "
            b"<< /oc1 5 0 R >> >> >>"),
        (4, _stream(layered)),
        (5, b"<< /Type /OCG /Name (Layer1) >>")])
    assert "LayerOffNeedle" not in _minimal(path)["text"]
    # Scanned image + metadata: pages only, no text proof.
    path = _pdf(d, "scan.pdf", [
        (1, b"<< /Type /Catalog /Pages 2 0 R /Metadata 6 0 R >>"),
        (2, b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>"),
        (3, b"<< /Type /Page /Parent 2 0 R /MediaBox "
            b"[0 0 612 792] /Contents 4 0 R /Resources "
            b"<< /XObject << /Im1 5 0 R >> >> >>"),
        (4, _stream(b"q 612 0 0 792 0 0 cm /Im1 Do Q")),
        (5, _stream(b"\xff\xd8\xff\xe0fake",
                    "/Type /XObject /Subtype /Image /Width 10 "
                    "/Height 10 /ColorSpace /DeviceRGB "
                    "/BitsPerComponent 8")),
        (6, _stream(b"<x:xmpmeta>MetaNeedle</x:xmpmeta>",
                    "/Type /Metadata /Subtype /XML"))])
    assert _minimal(path)["text"] == ""
    assert _run(d, "scan.pdf", min_pages=1).passed
    assert not _run(d, "scan.pdf", contains="MetaNeedle").passed
    assert not _run(d, "scan.pdf",
                    not_contains="MetaNeedle").passed


def test_plain_encodings_and_unsupported():
    d = _tmp()
    for name, data in (
            ("bom.txt", b"\xef\xbb\xbfHelloNeedle"),
            ("u16.txt", "HelloNeedle".encode("utf-16")),
            ("u32.txt", "HelloNeedle".encode("utf-32"))):
        assert extract_document(
            _write(d, name, data))["text"] == "HelloNeedle"
    # CR/backspace overwriting is not modelled: the stored word
    # still counts (an editor shows it; only ANSI erase hides).
    text = extract_document(
        _write(d, "cr.txt", b"SECRET\rXXXXXX"))["text"]
    assert "SECRET" in text
    for name in ("deck.pptx", "doc.odt", "page.html"):
        try:
            extract_document(_write(d, name, b"PK\x03\x04junk"))
            raise AssertionError(name + " accepted")
        except DocumentError as exc:
            assert "unsupported document format" in str(exc)


def test_zip_bomb_and_duplicate_parts_refused():
    d = _tmp()
    path = os.path.join(d, "bomb.docx")
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("word/document.xml",
                    f'<w:document {_W}><w:body>' + _para("Body")
                    + "<!--" + "A" * 20_000_000
                    + "--></w:body></w:document>")
    try:
        extract_document(path)
        raise AssertionError("bomb accepted")
    except DocumentError as exc:
        assert "proof cap" in str(exc)
    path = os.path.join(d, "dup.docx")
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("word/document.xml",
                    f'<w:document {_W}><w:body>'
                    + _para("FirstNeedle") + "</w:body></w:document>")
        zf.writestr("word/document.xml",
                    f'<w:document {_W}><w:body>'
                    + _para("SecondNeedle")
                    + "</w:body></w:document>")
    try:
        extract_document(path)
        raise AssertionError("duplicate part accepted")
    except DocumentError as exc:
        assert "duplicate" in str(exc)


def test_excerpt_masking_and_needle_parity():
    d = _tmp()
    secret = "sk-" + "A" * 30
    jwt = "eyJ" + "a" * 20 + "." + "b" * 20 + "." + "c" * 20
    _write(d, "sec.txt",
           f"start {secret} {jwt} SSN 123-45-6789 "
           "mail jane.doe@example.com end")
    result = _run(d, "sec.txt", contains="start")
    assert result.passed, result.failures
    excerpt = result.evidence["excerpt"]
    assert secret not in excerpt and jwt not in excerpt
    assert "123-45-6789" not in excerpt
    assert "jane.doe@example.com" not in excerpt
    # Needle-side bidi/invisible parity with the text check.
    _write(d, "bidi.txt", "xx SECRET yy")
    assert not _run(d, "bidi.txt",
                    not_contains="SE\u202eCRET").passed
    assert not _run(d, "bidi.txt",
                    not_contains="SEC\u200bRET").passed
    assert _run(d, "bidi.txt", contains="SE\u202eCRET").passed
