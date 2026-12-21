"""Document check adversarial round 11 (loop288).

Bugs exposed and fixed here:
- Generated list labels were not extracted at all: a DOCX
  numbering label (``SECRET-%1.`` in numbering.xml, direct/style/
  numStyleLink numPr) and a DrawingML shape bullet (a:buChar /
  a:buAutoNum, incl. lstStyle inheritance) display before the
  paragraph, so the forbidden label escaped not_contains.
- A linked chart title (c:strRef cache, the usual Excel form)
  likewise escaped; only rich-text a:t titles extracted. Under
  fullCalcOnLoad its stale cache also proved contains.
- Header/footer credit for text Word does not show: an invalid
  or empty headerReference role, a reference outside a sectPr,
  and one inside a tracked property change (pPrChange/
  sectPrChange, the previous revision's section) all pulled the
  part in; a footnote separator spelled "Separator" counted.
- A PDF annotation with F bit 1 (invisible) credited its
  FreeText contents; only hidden/no-view bits were honoured.
- XLSX legacy comment shapes evaded the Note check with
  single-quoted/cased/padded ObjectType, so comment text proved
  contains; a v:rect form-control caption was never extracted.
- DOCX field caches: a dirty field or updateFields settings
  regenerate the result on open (the fullCalcOnLoad twin), and
  INCLUDETEXT/LINK display another file's content; both proved
  contains from the stale cache.
- A shared string referenced by many cells expanded past the
  text cap into a MemoryError instead of the named proof cap.

Probed sound and pinned: threaded/legacy comments, alt text and
core metadata do not count; hidden-sheet state spellings all
hide; shared/array formula caches count; excerpt masking of
adjacent/glued labels (secrets r7 parity); needle ligature/NBSP
parity (not_contains folds, contains exact); ToUnicode/
ActualText are trusted as the text layer (a lying map is a
documented residual, like pdftotext); a scanned PDF with an
invisible OCR layer proves pages only; .pptx slide notes are
unsupported, not silently read.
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
    return tempfile.mkdtemp(prefix="showproof-loop288-")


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


def _cell(ref, text):
    return (f'<c r="{ref}" t="inlineStr"><is><t>{text}</t></is></c>')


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


def _run(directory, name, **check):
    return run_check({"type": "document", "path": name, **check},
                     base_dir=directory)


# --------------------------------------------------------- numbering --

_NUMBERING = (
    f'<w:numbering {_W}><w:abstractNum w:abstractNumId="0">'
    '<w:lvl w:ilvl="0"><w:start w:val="3"/>'
    '<w:numFmt w:val="upperRoman"/><w:lvlText w:val="SECRET-%1)"/>'
    '</w:lvl>'
    '<w:lvl w:ilvl="1"><w:numFmt w:val="lowerLetter"/>'
    '<w:lvlText w:val="%1.%2"/></w:lvl>'
    '<w:lvl w:ilvl="2"><w:numFmt w:val="none"/>'
    '<w:lvlText w:val="NoneNeedle"/></w:lvl>'
    '<w:lvl w:ilvl="3"><w:numFmt w:val="bullet"/>'
    '<w:lvlText w:val="BulletNeedle"/></w:lvl>'
    '</w:abstractNum>'
    '<w:num w:numId="1"><w:abstractNumId w:val="0"/>'
    '<w:lvlOverride w:ilvl="0"><w:startOverride w:val="5"/>'
    '</w:lvlOverride></w:num>'
    '<w:num w:numId="2"><w:abstractNumId w:val="0"/></w:num>'
    '</w:numbering>')


def _item(text, ilvl=0, num=1):
    return (f'<w:p><w:pPr><w:numPr><w:ilvl w:val="{ilvl}"/>'
            f'<w:numId w:val="{num}"/></w:numPr></w:pPr>'
            f"<w:r><w:t>{text}</w:t></w:r></w:p>")


def test_docx_numbering_labels_extract():
    d = _tmp()
    body = (_item("Alpha") + _item("Beta", 1) + _item("Gamma", 1)
            + _item("Delta") + _item("Epsilon", 1)
            + _item("Zeta", 2) + _item("Eta", 3)
            + _item("Theta", 0, 0) + _item("Iota", 0, 2))
    path = _docx(d, "num.docx", body, {
        "word/numbering.xml": _NUMBERING,
        "word/_rels/document.xml.rels": _RELS % _rel(
            "rId1", "numbering", "numbering.xml")})
    text = extract_document(path)["text"]
    # startOverride 5, roman; sublevels restart under a new parent;
    # numFmt none and numId 0 show no label; numId 2 restarts at 3.
    for shown in ("SECRET-V)\tAlpha", "V.a\tBeta", "V.b\tGamma",
                  "SECRET-VI)\tDelta", "VI.a\tEpsilon",
                  "BulletNeedle\tEta", "SECRET-III)\tIota"):
        assert shown in text, text
    assert "NoneNeedle" not in text
    assert "\nZeta" in text and "\nTheta" in text
    assert not _run(d, "num.docx", not_contains="SECRET").passed
    # An undefined numId is unprovable, not silently label-free.
    path = _docx(d, "undef.docx", _para("Body") + _item("X", 0, 99), {
        "word/numbering.xml": _NUMBERING,
        "word/_rels/document.xml.rels": _RELS % _rel(
            "rId1", "numbering", "numbering.xml")})
    try:
        extract_document(path)
        raise AssertionError("undefined numId accepted")
    except DocumentError as exc:
        assert "undefined numbering" in str(exc)


def test_docx_numbering_style_and_link_and_hidden_level():
    d = _tmp()
    numbering = (
        f'<w:numbering {_W}>'
        '<w:abstractNum w:abstractNumId="0">'
        '<w:lvl w:ilvl="0"><w:numFmt w:val="bullet"/>'
        '<w:lvlText w:val="StyleBullet"/></w:lvl></w:abstractNum>'
        '<w:abstractNum w:abstractNumId="1">'
        '<w:numStyleLink w:val="LinkedList"/>'
        '<w:lvl w:ilvl="0"><w:numFmt w:val="bullet"/>'
        '<w:lvlText w:val="LinkBullet"/></w:lvl></w:abstractNum>'
        '<w:abstractNum w:abstractNumId="2">'
        '<w:lvl w:ilvl="0"><w:numFmt w:val="bullet"/>'
        '<w:lvlText w:val="HiddenBullet"/>'
        '<w:rPr><w:vanish/></w:rPr></w:lvl></w:abstractNum>'
        '<w:num w:numId="1"><w:abstractNumId w:val="0"/></w:num>'
        '<w:num w:numId="2"><w:abstractNumId w:val="1"/></w:num>'
        '<w:num w:numId="3"><w:abstractNumId w:val="2"/></w:num>'
        '</w:numbering>')
    styles = (
        f'<w:styles {_W}>'
        '<w:style w:type="paragraph" w:styleId="ListPara"><w:pPr>'
        '<w:numPr><w:ilvl w:val="0"/><w:numId w:val="1"/></w:numPr>'
        '</w:pPr></w:style>'
        '<w:style w:type="paragraph" w:styleId="LinkedList"/>'
        '</w:styles>')
    body = ('<w:p><w:pPr><w:pStyle w:val="ListPara"/></w:pPr>'
            "<w:r><w:t>StyledItem</w:t></w:r></w:p>"
            '<w:p><w:pPr><w:pStyle w:val="LinkedList"/></w:pPr>'
            "<w:r><w:t>LinkedItem</w:t></w:r></w:p>"
            + _item("HiddenItem", 0, 3))
    path = _docx(d, "styled.docx", body, {
        "word/numbering.xml": numbering,
        "word/styles.xml": styles,
        "word/_rels/document.xml.rels": _RELS % (
            _rel("rId1", "numbering", "numbering.xml")
            + _rel("rId2", "styles", "styles.xml"))})
    text = extract_document(path)["text"]
    assert "StyleBullet\tStyledItem" in text, text
    assert "LinkBullet\tLinkedItem" in text, text
    assert "HiddenBullet" not in text and "HiddenItem" in text


def test_drawingml_bullets_extract():
    d = _tmp()
    body = _para("Body") + (
        '<w:p><w:r><w:drawing><a:graphic><a:graphicData><a:sp>'
        "<a:txBody>"
        '<a:lstStyle><a:lvl1pPr><a:buChar char="LstNeedle"/>'
        "</a:lvl1pPr></a:lstStyle>"
        '<a:p><a:pPr><a:buChar char="SECRET"/></a:pPr>'
        "<a:r><a:t>CharItem</a:t></a:r></a:p>"
        '<a:p><a:pPr><a:buAutoNum type="arabicPeriod" '
        'startAt="4"/></a:pPr><a:r><a:t>AutoOne</a:t></a:r></a:p>'
        '<a:p><a:pPr><a:buAutoNum type="arabicPeriod"/></a:pPr>'
        "<a:r><a:t>AutoTwo</a:t></a:r></a:p>"
        "<a:p><a:r><a:t>LstItem</a:t></a:r></a:p>"
        '<a:p><a:pPr><a:buNone/></a:pPr>'
        "<a:r><a:t>PlainItem</a:t></a:r></a:p>"
        "</a:txBody></a:sp></a:graphicData></a:graphic>"
        "</w:drawing></w:r></w:p>")
    text = extract_document(_docx(d, "bu.docx", body))["text"]
    for shown in ("SECRET CharItem", "4. AutoOne", "5. AutoTwo",
                  "LstNeedle LstItem", "PlainItem"):
        assert shown in text, text
    assert not _run(d, "bu.docx", not_contains="SECRET").passed
    # XLSX drawing shape bullet likewise.
    drawing = (
        '<xdr:wsDr xmlns:xdr="http://schemas.openxmlformats.org/'
        'drawingml/2006/spreadsheetDrawing" xmlns:a="http://'
        'schemas.openxmlformats.org/drawingml/2006/main">'
        "<xdr:sp><xdr:txBody><a:p>"
        '<a:pPr><a:buChar char="SheetBullet"/></a:pPr>'
        "<a:r><a:t>SheetItem</a:t></a:r></a:p>"
        "</xdr:txBody></xdr:sp></xdr:wsDr>")
    sheet = ("<sheetData><row r=\"1\">" + _cell("A1", "Cell")
             + '</row></sheetData><drawing r:id="rId5"/>')
    path = _xlsx(d, "bu.xlsx", sheet, extra={
        "xl/drawings/drawing1.xml": drawing,
        "xl/worksheets/_rels/sheet1.xml.rels": _RELS % _rel(
            "rId5", "drawing", "../drawings/drawing1.xml")})
    text = extract_document(path)["text"]
    assert "SheetBullet" in text and "SheetItem" in text


# --------------------------------------------------- header credit --

def _header_docx(d, name, body):
    return _docx(d, name, body, {
        "word/header1.xml": f'<w:hdr {_W}>'
                            + _para("HeaderNeedle") + "</w:hdr>",
        "word/_rels/document.xml.rels": _RELS % _rel(
            "rId1", "header", "header1.xml")})


def test_header_reference_credit_rules():
    d = _tmp()
    ref = '<w:headerReference w:type="%s" r:id="rId1"/>'
    # Uppercase first role without titlePg: never displayed.
    path = _header_docx(d, "first.docx", _para("Body")
                        + "<w:sectPr>" + ref % "FIRST" + "</w:sectPr>")
    assert "HeaderNeedle" not in extract_document(path)["text"]
    path = _header_docx(
        d, "first2.docx", _para("Body") + "<w:sectPr><w:titlePg/>"
        + ref % "FIRST" + "</w:sectPr>")
    assert "HeaderNeedle" in extract_document(path)["text"]
    # Invalid/empty roles are corrupt, not displayed headers.
    for role in ("odd", "banana", ""):
        path = _header_docx(d, f"role{role or 'empty'}.docx",
                            _para("Body") + "<w:sectPr>"
                            + ref % role + "</w:sectPr>")
        try:
            extract_document(path)
            raise AssertionError(f"role {role!r} accepted")
        except DocumentError as exc:
            assert "not default/first/even" in str(exc)
    # A reference outside a sectPr pulls in nothing.
    path = _header_docx(
        d, "sdt.docx", _para("Body") + "<w:sdt><w:sdtContent>"
        + ref % "default" + "</w:sdtContent></w:sdt>")
    assert "HeaderNeedle" not in extract_document(path)["text"]
    # A sectPr in a tracked property change is the old revision.
    for name, body in (
            ("chg1.docx",
             '<w:p><w:pPr><w:pPrChange><w:pPr><w:sectPr>'
             + ref % "default"
             + "</w:sectPr></w:pPr></w:pPrChange></w:pPr>"
               "<w:r><w:t>Body</w:t></w:r></w:p>"),
            ("chg2.docx",
             _para("Body") + "<w:sectPr><w:sectPrChange><w:sectPr>"
             + ref % "default"
             + "</w:sectPr></w:sectPrChange></w:sectPr>")):
        path = _header_docx(d, name, body)
        assert "HeaderNeedle" not in extract_document(path)["text"]
    # Footnote separator, any case, is not note text.
    body = ('<w:p><w:r><w:t>Body</w:t></w:r><w:r>'
            '<w:footnoteReference w:id="1"/></w:r></w:p>')
    path = _docx(d, "fn.docx", body, {
        "word/footnotes.xml":
            f'<w:footnotes {_W}>'
            '<w:footnote w:type="Separator" w:id="1">'
            + _para("SepNeedle") + "</w:footnote></w:footnotes>",
        "word/_rels/document.xml.rels": _RELS % _rel(
            "rId1", "footnotes", "footnotes.xml")})
    assert "SepNeedle" not in extract_document(path)["text"]


# ------------------------------------------------------------ fields --

def test_docx_field_cache_honesty():
    d = _tmp()
    fld = ('<w:p><w:fldSimple w:instr=" REF Target ">'
           "<w:r><w:t>CachedNeedle</w:t></w:r></w:fldSimple></w:p>")
    # A clean field result counts (it is what Word displays).
    path = _docx(d, "clean.docx", _para("Body") + fld)
    assert "CachedNeedle" in extract_document(path)["text"]
    # updateFields regenerates it on open: refuse by name.
    path = _docx(d, "upd.docx", _para("Body") + fld, {
        "word/settings.xml":
            f'<w:settings {_W}><w:updateFields w:val="true"/>'
            "</w:settings>",
        "word/_rels/document.xml.rels": _RELS % _rel(
            "rId1", "settings", "settings.xml")})
    try:
        extract_document(path)
        raise AssertionError("updateFields cache accepted")
    except DocumentError as exc:
        assert "updateFields" in str(exc)
    # A dirty complex field likewise; dirty PAGE stays provable.
    dirty = ('<w:p><w:r><w:fldChar w:fldCharType="begin" '
             'w:dirty="true"/></w:r><w:r><w:instrText> REF Target '
             '</w:instrText></w:r><w:r><w:fldChar '
             'w:fldCharType="separate"/></w:r><w:r>'
             "<w:t>DirtyNeedle</w:t></w:r><w:r><w:fldChar "
             'w:fldCharType="end"/></w:r></w:p>')
    path = _docx(d, "dirty.docx", _para("Body") + dirty)
    try:
        extract_document(path)
        raise AssertionError("dirty field accepted")
    except DocumentError as exc:
        assert "dirty" in str(exc)
    page = dirty.replace("REF Target", "PAGE").replace(
        "DirtyNeedle", "7")
    text = extract_document(
        _docx(d, "page.docx", _para("Body") + page))["text"]
    assert "7" in text
    # INCLUDETEXT displays another file: refused like subDoc.
    inc = ('<w:p><w:fldSimple w:instr=" INCLUDETEXT '
           '&quot;other.docx&quot; "><w:r><w:t>IncludedNeedle</w:t>'
           "</w:r></w:fldSimple></w:p>")
    path = _docx(d, "inc.docx", _para("Body") + inc)
    try:
        extract_document(path)
        raise AssertionError("INCLUDETEXT accepted")
    except DocumentError as exc:
        assert "INCLUDETEXT" in str(exc)


# ------------------------------------------------- xlsx chart / vml --

_CHART = (
    '<c:chartSpace xmlns:c="http://schemas.openxmlformats.org/'
    'drawingml/2006/chart" xmlns:a="http://schemas.openxmlformats'
    '.org/drawingml/2006/main"><c:chart>'
    "<c:title><c:tx><c:strRef><c:f>Visible!$A$1</c:f>"
    "<c:strCache><c:v>ChartTitleNeedle</c:v></c:strCache>"
    "</c:strRef></c:tx></c:title>"
    "<c:catAx><c:delete val=\"1\"/><c:title><c:tx><c:strRef>"
    "<c:f>Visible!$A$2</c:f><c:strCache>"
    "<c:v>DeletedAxisNeedle</c:v></c:strCache></c:strRef></c:tx>"
    "</c:title></c:catAx>"
    "</c:chart></c:chartSpace>")


def _chart_xlsx(d, name, wb_extra=""):
    drawing = (
        '<xdr:wsDr xmlns:xdr="http://schemas.openxmlformats.org/'
        'drawingml/2006/spreadsheetDrawing" xmlns:a="http://'
        'schemas.openxmlformats.org/drawingml/2006/main" '
        'xmlns:c="http://schemas.openxmlformats.org/drawingml/'
        '2006/chart" xmlns:r="http://schemas.openxmlformats.org/'
        'officeDocument/2006/relationships">'
        "<xdr:graphicFrame><xdr:graphic><a:graphicData>"
        '<c:chart r:id="rId6"/></a:graphicData></xdr:graphic>'
        "</xdr:graphicFrame></xdr:wsDr>")
    sheet = ("<sheetData><row r=\"1\">" + _cell("A1", "Cell")
             + '</row></sheetData><drawing r:id="rId5"/>')
    return _xlsx(d, name, sheet, wb_extra=wb_extra, extra={
        "xl/drawings/drawing1.xml": drawing,
        "xl/charts/chart1.xml": _CHART,
        "xl/worksheets/_rels/sheet1.xml.rels": _RELS % _rel(
            "rId5", "drawing", "../drawings/drawing1.xml"),
        "xl/drawings/_rels/drawing1.xml.rels": _RELS % _rel(
            "rId6", "chart", "../charts/chart1.xml")})


def test_xlsx_linked_chart_title_and_full_calc():
    d = _tmp()
    text = extract_document(_chart_xlsx(d, "chart.xlsx"))["text"]
    assert "ChartTitleNeedle" in text, text
    assert "DeletedAxisNeedle" not in text
    assert not _run(d, "chart.xlsx",
                    not_contains="ChartTitleNeedle").passed
    # fullCalcOnLoad recomputes the linked title: stale cache.
    path = _chart_xlsx(d, "chartcalc.xlsx",
                       '<calcPr fullCalcOnLoad="1"/>')
    try:
        extract_document(path)
        raise AssertionError("fullCalc chart cache accepted")
    except DocumentError as exc:
        assert "fullCalcOnLoad" in str(exc)


def test_xlsx_vml_comment_variants_and_rect_caption():
    d = _tmp()
    base = ('<sheetData><row r="1">' + _cell("A1", "Cell")
            + '</row></sheetData><legacyDrawing r:id="rId5"/>')

    def vml_doc(name, shape):
        vml = ('<xml xmlns:v="urn:schemas-microsoft-com:vml">'
               + shape + "</xml>")
        return _xlsx(d, name, base, extra={
            "xl/drawings/vmlDrawing1.vml": vml,
            "xl/worksheets/_rels/sheet1.xml.rels": _RELS % _rel(
                "rId5", "vmlDrawing",
                "../drawings/vmlDrawing1.vml")})

    for index, client in enumerate((
            'ObjectType="Note"', "ObjectType='Note'",
            'ObjectType="note"', 'ObjectType="Note "')):
        shape = ('<v:shape id="s1" style="position:absolute">'
                 "<v:textbox><div>CommentNeedle</div></v:textbox>"
                 '<x:ClientData xmlns:x="urn:schemas-microsoft-com:'
                 f'office:excel" {client}/></v:shape>')
        text = extract_document(
            vml_doc(f"note{index}.xlsx", shape))["text"]
        assert "CommentNeedle" not in text, (client, text)
    shape = ('<v:rect id="s1" style="position:absolute">'
             "<v:textbox><div>RectCaption</div></v:textbox></v:rect>")
    assert "RectCaption" in extract_document(
        vml_doc("rect.xlsx", shape))["text"]
    shape = ('<v:shape id="s1" style="display:none">'
             "<v:textbox><div>NoneCaption</div></v:textbox></v:shape>")
    assert "NoneCaption" not in extract_document(
        vml_doc("none.xlsx", shape))["text"]


# --------------------------------------------------------------- pdf --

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


_FONT = (b"/Resources << /Font << /F1 << /Type /Font "
         b"/Subtype /Type1 /BaseFont /Helvetica >> >> >>")


def _minimal(path):
    original = document.safe_which
    document.safe_which = lambda _name: None
    try:
        return extract_document(path)
    finally:
        document.safe_which = original


def test_pdf_invisible_annotation_bit():
    d = _tmp()
    content = b"BT /F1 24 Tf 72 720 Td (BodyText) Tj ET"
    for flags, shown in ((1, False), (1 | 4, False), (4, True),
                         (256, True)):
        path = _pdf(d, f"ann{flags}.pdf", [
            (1, b"<< /Type /Catalog /Pages 2 0 R >>"),
            (2, b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>"),
            (3, b"<< /Type /Page /Parent 2 0 R /MediaBox "
                b"[0 0 612 792] /Contents 4 0 R /Annots [5 0 R] "
                + _FONT + b" >>"),
            (4, _stream(content)),
            (5, b"<< /Type /Annot /Subtype /FreeText "
                b"/Rect [72 600 300 650] /Contents (AnnotNeedle) "
                b"/F %d /DA (/Helv 12 Tf 0 g) >>" % flags)])
        assert ("AnnotNeedle" in _minimal(path)["text"]) is shown
        # The poppler path (when present) agrees.
        assert ("AnnotNeedle" in extract_document(path)["text"]) \
            is shown


def test_pdf_text_layer_honesty_pins():
    d = _tmp()
    # ActualText / ToUnicode define the text layer extraction
    # trusts (as pdftotext does); a lying map is a documented
    # residual, pinned here so it is a choice, not an accident.
    content = (b"/Span << /ActualText (ActualShown) >> BDC "
               b"BT /F1 24 Tf 72 720 Td (GlyphText) Tj ET EMC")
    path = _pdf(d, "actual.pdf", [
        (1, b"<< /Type /Catalog /Pages 2 0 R >>"),
        (2, b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>"),
        (3, b"<< /Type /Page /Parent 2 0 R /MediaBox "
            b"[0 0 612 792] /Contents 4 0 R " + _FONT + b" >>"),
        (4, _stream(content))])
    assert _minimal(path)["text"] == "ActualShown"
    # Scanned page + invisible OCR layer: pages only.
    content = (b"q 612 0 0 792 0 0 cm /Im1 Do Q "
               b"BT /F1 24 Tf 3 Tr 72 720 Td (OcrNeedle) Tj ET")
    path = _pdf(d, "scan.pdf", [
        (1, b"<< /Type /Catalog /Pages 2 0 R >>"),
        (2, b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>"),
        (3, b"<< /Type /Page /Parent 2 0 R /MediaBox "
            b"[0 0 612 792] /Contents 4 0 R /Resources "
            b"<< /Font << /F1 << /Type /Font /Subtype /Type1 "
            b"/BaseFont /Helvetica >> >> /XObject "
            b"<< /Im1 5 0 R >> >> >>"),
        (4, _stream(content)),
        (5, _stream(b"\xff\xd8\xff\xe0fake",
                    "/Type /XObject /Subtype /Image /Width 10 "
                    "/Height 10 /ColorSpace /DeviceRGB "
                    "/BitsPerComponent 8"))])
    assert _minimal(path)["text"] == ""
    assert _run(d, "scan.pdf", min_pages=1).passed
    assert not _run(d, "scan.pdf", contains="OcrNeedle").passed
    assert not _run(d, "scan.pdf", not_contains="OcrNeedle").passed


# -------------------------------------------------------------- pins --

def test_non_displayed_parts_and_formula_caches_pin():
    d = _tmp()
    base = ('<sheetData><row r="1">' + _cell("A1", "Cell")
            + "</row></sheetData>")
    # Threaded/legacy comments and core metadata never count.
    path = _xlsx(d, "meta.xlsx", base, extra={
        "xl/threadedComments/threadedComment1.xml":
            "<ThreadedComments><threadedComment><text>"
            "<t>ThreadedNeedle</t></text></threadedComment>"
            "</ThreadedComments>",
        "xl/comments1.xml":
            "<comments><commentList><comment><text>"
            "<t>CommentNeedle</t></text></comment></commentList>"
            "</comments>",
        "docProps/core.xml":
            '<cp:coreProperties xmlns:cp="urn:x" '
            'xmlns:dc="http://purl.org/dc/elements/1.1/">'
            "<dc:title>MetaNeedle</dc:title></cp:coreProperties>"})
    text = extract_document(path)["text"]
    for hidden in ("ThreadedNeedle", "CommentNeedle", "MetaNeedle"):
        assert hidden not in text
    # Every hidden-sheet state spelling hides (fail closed).
    sheet2 = ('<worksheet xmlns="http://schemas.openxmlformats.org/'
              'spreadsheetml/2006/main"><sheetData><row r="1">'
              + _cell("A1", "HiddenSheetNeedle")
              + "</row></sheetData></worksheet>")
    for index, state in enumerate(
            ("hidden", "veryHidden", "Hidden", "banana")):
        path = _xlsx(
            d, f"state{index}.xlsx", base,
            sheets_extra=f'<sheet name="S2" sheetId="2" '
                         f'state="{state}" r:id="rId2"/>',
            extra={"xl/worksheets/sheet2.xml": sheet2})
        assert "HiddenSheetNeedle" not in \
            extract_document(path)["text"]
    # Shared/array formula caches are displayed values.
    sheet = ('<sheetData><row r="1"><c r="A1" t="str">'
             '<f t="shared" ref="A1:A2" si="0">CONCAT("X")</f>'
             "<v>SharedOne</v></c></row>"
             '<row r="2"><c r="A2" t="str"><f t="shared" si="0"/>'
             "<v>SharedTwo</v></c></row>"
             '<row r="3"><c r="A3" t="str">'
             '<f t="array" ref="A3">CONCAT("Y")</f>'
             "<v>ArrayCache</v></c></row></sheetData>")
    text = extract_document(_xlsx(d, "formula.xlsx", sheet))["text"]
    for shown in ("SharedOne", "SharedTwo", "ArrayCache"):
        assert shown in text
    # Slide notes are not silently read: pptx is unsupported.
    try:
        extract_document(_write(d, "deck.pptx", b"PK\x03\x04junk"))
        raise AssertionError("pptx accepted")
    except DocumentError as exc:
        assert "unsupported document format" in str(exc)


def test_shared_string_expansion_names_cap():
    d = _tmp()
    big = "A" * 100_000
    cells = "".join(
        f'<row r="{i}"><c r="A{i}" t="s"><v>0</v></c></row>'
        for i in range(1, 201))
    path = os.path.join(d, "expand.xlsx")
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(
            "xl/workbook.xml",
            '<workbook xmlns="http://schemas.openxmlformats.org/'
            'spreadsheetml/2006/main" xmlns:r="http://schemas.'
            'openxmlformats.org/officeDocument/2006/relationships">'
            '<sheets><sheet name="S" sheetId="1" r:id="rId1"/>'
            "</sheets></workbook>")
        zf.writestr("xl/_rels/workbook.xml.rels", _RELS % (
            _rel("rId1", "worksheet", "worksheets/sheet1.xml")
            + _rel("rId2", "sharedStrings", "sharedStrings.xml")))
        zf.writestr(
            "xl/sharedStrings.xml",
            '<sst xmlns="http://schemas.openxmlformats.org/'
            'spreadsheetml/2006/main"><si><t>' + big
            + "</t></si></sst>")
        zf.writestr(
            "xl/worksheets/sheet1.xml",
            '<worksheet xmlns="http://schemas.openxmlformats.org/'
            'spreadsheetml/2006/main"><sheetData>' + cells
            + "</sheetData></worksheet>")
    try:
        extract_document(path)
        raise AssertionError("expansion accepted")
    except DocumentError as exc:
        assert "proof cap" in str(exc)


def test_excerpt_masking_and_needle_parity_pins():
    d = _tmp()
    secret = "sk-" + "A" * 30
    _write(d, "sec.txt",
           f"start api_key -> {secret} ApiKey{'B' * 24} "
           f"password-{'C' * 24}.txt end")
    result = _run(d, "sec.txt", contains="start")
    assert result.passed, result.failures
    excerpt = result.evidence["excerpt"]
    assert secret not in excerpt
    assert "B" * 24 not in excerpt and "C" * 24 not in excerpt
    # Ligature/NBSP: not_contains folds lookalikes, contains is
    # exact-spelling (parity with the text check).
    _write(d, "lig.txt", "The ﬁle is SECRET here")
    assert not _run(d, "lig.txt", not_contains="file").passed
    assert not _run(d, "lig.txt",
                    not_contains="SECRET here").passed
    assert _run(d, "lig.txt", contains="ﬁle").passed
    assert not _run(d, "lig.txt", contains="file").passed
