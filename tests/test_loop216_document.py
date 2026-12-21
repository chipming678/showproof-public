"""Document round 9 (loop216): chart cache labels, DrawingML
foreground-on-shape-fill invisibility, macro/ActiveX/subdocument
refusals, HTML details/CSS-rule/style-variant hiding, PDF
XFA/open-JavaScript refusals; plus pins probed sound (secret
masking in excerpts, XLSX first/even headers, external-link and
embedded-workbook caches, alt text, duplicate parts, deep
nesting, scanned-PDF honesty)."""
import os
import sys
import tempfile
import zipfile

sys.path.insert(
    0, os.path.join(os.path.dirname(__file__), "..", "src"))
from showproof.checks import _check_document  # noqa: E402
from showproof.document import (  # noqa: E402
    DocumentError, _extract_pdf_minimal, extract_document)

_W = ('xmlns:w="http://schemas.openxmlformats.org/'
      'wordprocessingml/2006/main" '
      'xmlns:r="http://schemas.openxmlformats.org/officeDocument/'
      '2006/relationships" '
      'xmlns:a="http://schemas.openxmlformats.org/drawingml/'
      '2006/main" '
      'xmlns:wp="http://schemas.openxmlformats.org/drawingml/'
      '2006/wordprocessingDrawing" '
      'xmlns:c="http://schemas.openxmlformats.org/drawingml/'
      '2006/chart"')
_RELS = ('<?xml version="1.0"?><Relationships '
         'xmlns="http://schemas.openxmlformats.org/package/2006/'
         'relationships">%s</Relationships>')
_RT = "http://schemas.openxmlformats.org/officeDocument/2006/" \
      "relationships/"
_S = ('xmlns="http://schemas.openxmlformats.org/spreadsheetml/'
      '2006/main" xmlns:r="http://schemas.openxmlformats.org/'
      'officeDocument/2006/relationships"')


def _tmp():
    return tempfile.mkdtemp(prefix="showproof-loop216-")


def _rel(rid, kind, target, extra=""):
    return (f'<Relationship Id="{rid}" Type="{_RT}{kind}" '
            f'Target="{target}"{extra}/>')


def _write(directory, name, parts):
    path = os.path.join(directory, name)
    with zipfile.ZipFile(path, "w") as zf:
        for part, content in parts.items():
            zf.writestr(part, content)
    return path


def _p(text):
    return f"<w:p><w:r><w:t>{text}</w:t></w:r></w:p>"


def _docx(directory, name, body, extra=None, rels=""):
    parts = {
        "_rels/.rels": _RELS % _rel("rId1", "officeDocument",
                                    "word/document.xml"),
        "word/document.xml": (
            f'<?xml version="1.0"?><w:document {_W}>'
            f"<w:body>{body}</w:body></w:document>"),
        "word/_rels/document.xml.rels": _RELS % rels,
    }
    parts.update(extra or {})
    return _write(directory, name, parts)


def _xlsx(directory, name, sheet_extra="", parts=None,
          sheet_rels="", wb_extra="", wb_rels=""):
    package = {
        "_rels/.rels": _RELS % _rel("rId1", "officeDocument",
                                    "xl/workbook.xml"),
        "xl/workbook.xml": (
            f'<?xml version="1.0"?><workbook {_S}><sheets>'
            '<sheet name="VisibleSheet" sheetId="1" r:id="rId1"/>'
            f'</sheets>{wb_extra}</workbook>'),
        "xl/_rels/workbook.xml.rels": _RELS % (
            _rel("rId1", "worksheet", "worksheets/sheet1.xml")
            + wb_rels),
        "xl/worksheets/sheet1.xml": (
            f'<?xml version="1.0"?><worksheet {_S}><sheetData>'
            '<row r="1"><c r="A1" t="inlineStr"><is><t>CellText</t>'
            f"</is></c></row></sheetData>{sheet_extra}</worksheet>"),
        "xl/worksheets/_rels/sheet1.xml.rels": _RELS % sheet_rels,
    }
    package.update(parts or {})
    return _write(directory, name, package)


def _text(path):
    return extract_document(path)["text"]


def _refused(path, needle):
    try:
        extract_document(path)
    except DocumentError as exc:
        assert needle in str(exc), str(exc)
        return
    raise AssertionError(f"{path} was not refused")


_CHART_DRAWING = (
    "<w:p><w:r><w:drawing><wp:inline><a:graphic>"
    '<a:graphicData uri="http://schemas.openxmlformats.org/'
    'drawingml/2006/chart"><c:chart r:id="rId5"/>'
    "</a:graphicData></a:graphic></wp:inline></w:drawing>"
    "</w:r></w:p>")


def _chart_doc(directory, name, chart_inner):
    chart = (f'<?xml version="1.0"?><c:chartSpace {_W}><c:chart>'
             f"{chart_inner}</c:chart></c:chartSpace>")
    return _docx(directory, name, _p("Body") + _CHART_DRAWING,
                 {"word/charts/chart1.xml": chart},
                 _rel("rId5", "chart", "charts/chart1.xml"))


_SER = (
    "<c:plotArea><c:barChart><c:ser>"
    "<c:tx><c:strRef><c:strCache><c:v>SeriesNeedle</c:v>"
    "</c:strCache></c:strRef></c:tx>"
    "<c:cat><c:strRef><c:strCache><c:v>CategoryNeedle</c:v>"
    "</c:strCache></c:strRef></c:cat>"
    "<c:val><c:numRef><c:numCache><c:v>424242</c:v>"
    "</c:numCache></c:numRef></c:val>"
    "</c:ser></c:barChart>"
    "<c:catAx><c:axId val=\"1\"/></c:catAx></c:plotArea>")


def test_chart_cache_labels_extract_when_displayed():
    d = _tmp()
    # Legend + category axis: series name and category labels
    # are rendered from the c:v caches.
    text = _text(_chart_doc(
        d, "legend.docx", _SER + "<c:legend/>"))
    assert "SeriesNeedle" in text
    assert "CategoryNeedle" in text
    assert "424242" not in text  # values are not labels
    # No legend, no data-label flags: series name displays
    # nowhere and must not prove contains.
    text = _text(_chart_doc(d, "nolegend.docx", _SER))
    assert "SeriesNeedle" not in text
    assert "CategoryNeedle" in text
    # Data labels showing series + value display both caches.
    labelled = _SER.replace(
        "</c:ser>",
        "<c:dLbls><c:showSerName val=\"1\"/>"
        "<c:showVal val=\"1\"/></c:dLbls></c:ser>")
    text = _text(_chart_doc(d, "labels.docx", labelled))
    assert "SeriesNeedle" in text and "424242" in text
    # Deleted category axis / tick labels off: categories hide.
    deleted = _SER.replace(
        "<c:catAx>", "<c:catAx><c:delete val=\"1\"/>")
    text = _text(_chart_doc(
        d, "delaxis.docx", deleted + "<c:legend/>"))
    assert "CategoryNeedle" not in text
    assert "SeriesNeedle" in text
    tickless = _SER.replace(
        "</c:catAx>",
        "<c:tickLblPos val=\"none\"/></c:catAx>")
    text = _text(_chart_doc(
        d, "tickless.docx", tickless + "<c:legend/>"))
    assert "CategoryNeedle" not in text


def test_chart_deleted_title_and_axis_text_excluded():
    d = _tmp()
    chart = (
        "<c:autoTitleDeleted val=\"1\"/><c:title><c:tx><c:rich>"
        "<a:p><a:r><a:t>DeletedTitleNeedle</a:t></a:r></a:p>"
        "</c:rich></c:tx></c:title>"
        "<c:plotArea><c:catAx><c:delete val=\"1\"/><c:title>"
        "<c:tx><c:rich><a:p><a:r><a:t>DeletedAxisNeedle</a:t>"
        "</a:r></a:p></c:rich></c:tx></c:title></c:catAx>"
        "<c:valAx><c:title><c:tx><c:rich><a:p><a:r>"
        "<a:t>ShownAxisNeedle</a:t></a:r></a:p></c:rich></c:tx>"
        "</c:title></c:valAx></c:plotArea>")
    text = _text(_chart_doc(d, "deleted.docx", chart))
    assert "DeletedTitleNeedle" not in text
    assert "DeletedAxisNeedle" not in text
    assert "ShownAxisNeedle" in text


def _shape_doc(directory, name, fill, run_fill, txbx_run=None):
    txbx = ""
    if txbx_run:
        txbx = ("<wps:txbx><w:txbxContent><w:p><w:r>"
                f'<w:rPr><w:color w:val="{txbx_run}"/></w:rPr>'
                "<w:t>TxbxNeedle</w:t></w:r></w:p>"
                "</w:txbxContent></wps:txbx>")
    shape = (
        "<w:p><w:r><w:drawing><wp:inline><a:graphic>"
        '<a:graphicData uri="http://schemas.openxmlformats.org/'
        'drawingml/2006/wordprocessingShape">'
        '<wps:wsp xmlns:wps="http://schemas.microsoft.com/'
        'office/word/2010/wordprocessingShape">'
        f'<wps:spPr><a:solidFill><a:srgbClr val="{fill}"/>'
        "</a:solidFill></wps:spPr>"
        + txbx
        + f"<a:p><a:r><a:rPr><a:solidFill>"
          f'<a:srgbClr val="{run_fill}"/></a:solidFill></a:rPr>'
          "<a:t>ShapeNeedle</a:t></a:r></a:p>"
          "</wps:wsp></a:graphicData></a:graphic></wp:inline>"
          "</w:drawing></w:r></w:p>")
    return _docx(directory, name, _p("Body") + shape)


def test_drawingml_text_coloured_like_shape_fill_excluded():
    d = _tmp()
    # White a:t on a white-filled shape, black on black.
    assert "ShapeNeedle" not in _text(
        _shape_doc(d, "ww.docx", "FFFFFF", "FFFFFF"))
    assert "ShapeNeedle" not in _text(
        _shape_doc(d, "bb.docx", "000000", "000000"))
    # White on a dark fill is legitimate and stays.
    assert "ShapeNeedle" in _text(
        _shape_doc(d, "wd.docx", "000000", "FFFFFF"))
    # The textbox w:t obeys the same fill: white run in a
    # white-filled textbox hides, in a dark one it shows.
    assert "TxbxNeedle" not in _text(_shape_doc(
        d, "txw.docx", "FFFFFF", "000000", txbx_run="FFFFFF"))
    assert "TxbxNeedle" in _text(_shape_doc(
        d, "txd.docx", "000000", "FFFFFF", txbx_run="FFFFFF"))
    # Symbol-font a:t glyphs are not the stored letters.
    symbol = _shape_doc(d, "sym.docx", "FFFFFF", "000000")
    with zipfile.ZipFile(symbol) as zf:
        xml = zf.read("word/document.xml").decode()
    xml = xml.replace("<a:rPr>", '<a:rPr><a:latin '
                      'typeface="Wingdings"/>')
    path = _write(d, "sym2.docx", {
        "_rels/.rels": _RELS % _rel("rId1", "officeDocument",
                                    "word/document.xml"),
        "word/document.xml": xml,
        "word/_rels/document.xml.rels": _RELS % ""})
    assert "ShapeNeedle" not in _text(path)


def test_xlsx_drawing_shape_fill_and_chart_cache():
    d = _tmp()

    def drawing(fill, run_fill):
        return (
            '<?xml version="1.0"?><xdr:wsDr '
            'xmlns:xdr="http://schemas.openxmlformats.org/'
            'drawingml/2006/spreadsheetDrawing" '
            'xmlns:a="http://schemas.openxmlformats.org/'
            'drawingml/2006/main"><xdr:twoCellAnchor><xdr:sp>'
            '<xdr:nvSpPr><xdr:cNvPr id="2" name="S" '
            'descr="AltTextNeedle" title="TitleAttrNeedle"/>'
            "</xdr:nvSpPr>"
            f"<xdr:spPr><a:solidFill><a:srgbClr val=\"{fill}\"/>"
            "</a:solidFill></xdr:spPr>"
            "<xdr:txBody><a:p><a:r><a:rPr><a:solidFill>"
            f'<a:srgbClr val="{run_fill}"/></a:solidFill></a:rPr>'
            "<a:t>XlsxShapeNeedle</a:t></a:r></a:p></xdr:txBody>"
            "</xdr:sp></xdr:twoCellAnchor></xdr:wsDr>")

    for name, fill, run_fill, shown in (
            ("ww.xlsx", "FFFFFF", "FFFFFF", False),
            ("wd.xlsx", "000000", "FFFFFF", True)):
        text = _text(_xlsx(
            d, name, '<drawing r:id="rId9"/>',
            sheet_rels=_rel("rId9", "drawing",
                            "../drawings/drawing1.xml"),
            parts={"xl/drawings/drawing1.xml":
                   drawing(fill, run_fill)}))
        assert ("XlsxShapeNeedle" in text) is shown, name
        assert "AltTextNeedle" not in text
        assert "TitleAttrNeedle" not in text

    chart = (
        f'<?xml version="1.0"?><c:chartSpace {_W}><c:chart>'
        + _SER + "<c:legend/></c:chart></c:chartSpace>")
    drawing_xml = (
        '<?xml version="1.0"?><xdr:wsDr '
        'xmlns:xdr="http://schemas.openxmlformats.org/'
        'drawingml/2006/spreadsheetDrawing" '
        'xmlns:a="http://schemas.openxmlformats.org/'
        'drawingml/2006/main" '
        'xmlns:c="http://schemas.openxmlformats.org/'
        'drawingml/2006/chart" '
        'xmlns:r="http://schemas.openxmlformats.org/'
        'officeDocument/2006/relationships">'
        "<xdr:twoCellAnchor><xdr:graphicFrame><a:graphic>"
        '<a:graphicData uri="http://schemas.openxmlformats.org/'
        'drawingml/2006/chart"><c:chart r:id="rId1"/>'
        "</a:graphicData></a:graphic></xdr:graphicFrame>"
        "</xdr:twoCellAnchor></xdr:wsDr>")
    text = _text(_xlsx(
        d, "chart.xlsx", '<drawing r:id="rId9"/>',
        sheet_rels=_rel("rId9", "drawing",
                        "../drawings/drawing1.xml"),
        parts={
            "xl/drawings/drawing1.xml": drawing_xml,
            "xl/drawings/charts/chart1.xml": chart,
            "xl/drawings/_rels/drawing1.xml.rels": _RELS % _rel(
                "rId1", "chart", "charts/chart1.xml"),
            # The embedded chart workbook is data, not display.
            "xl/embeddings/Microsoft_Excel_Worksheet1.xlsx":
                "EmbeddedNeedle",
        }))
    assert "SeriesNeedle" in text and "CategoryNeedle" in text
    assert "EmbeddedNeedle" not in text


def test_macro_activex_subdocument_refused():
    d = _tmp()
    _refused(_docx(d, "vba.docx", _p("Body"),
                   {"word/vbaProject.bin": "MZ"}),
             "macro/ActiveX")
    _refused(_xlsx(d, "vba.xlsx",
                   parts={"xl/vbaProject.bin": "MZ"}),
             "macro/ActiveX")
    _refused(_docx(d, "ax.docx", _p("Body"),
                   {"word/activeX/activeX1.xml": "<x/>"}),
             "macro/ActiveX")
    _refused(_docx(
        d, "sub.docx",
        _p("Body") + '<w:p><w:subDoc r:id="rId5"/></w:p>', {},
        _rel("rId5", "subDocument",
             "http://example.invalid/other.docx",
             ' TargetMode="External"')),
        "subdocument")
    _refused(_docx(
        d, "ctl.docx",
        _p("Body") + '<w:p><w:r><w:control r:id="rId5"/></w:r>'
        "</w:p>"),
        "ActiveX control")
    # A subDoc inside a tracked deletion displays nothing and
    # does not refuse the document.
    text = _text(_docx(
        d, "subdel.docx",
        _p("Body") + '<w:del><w:p><w:subDoc r:id="rId5"/></w:p>'
        "</w:del>"))
    assert "Body" in text


def test_html_details_css_and_style_variants():
    d = _tmp()

    def md(name, content):
        path = os.path.join(d, name)
        with open(path, "w") as fh:
            fh.write(content)
        return _text(path)

    text = md("details.md",
              "Body\n<details><summary>SummaryNeedle</summary>"
              "<p>CollapsedNeedle</p></details>\n"
              "<details open><summary>OpenSummary</summary>"
              "<p>OpenNeedle</p></details>\n")
    assert "SummaryNeedle" in text and "OpenNeedle" in text
    assert "CollapsedNeedle" not in text

    text = md("css.md",
              "Body\n<style>.ghost{display:none} "
              "#gone{visibility:hidden} "
              ".shown{display:none} .shown{display:block} "
              ".forced{display:none !important}</style>\n"
              '<div class="ghost">ClassNeedle</div>\n'
              '<div id="gone">IdNeedle</div>\n'
              '<div class="shown">LaterRuleNeedle</div>\n'
              '<div class="ghost" style="display:block">'
              "InlineOverrideNeedle</div>\n"
              '<div class="forced" style="display:block">'
              "ForcedNeedle</div>\n")
    assert "ClassNeedle" not in text
    assert "IdNeedle" not in text
    assert "ForcedNeedle" not in text
    assert "LaterRuleNeedle" in text
    assert "InlineOverrideNeedle" in text

    text = md("styles.md",
              "Body\n"
              '<div style="color:rgba(255,255,255,1)">A1</div>\n'
              '<div style="color:rgba(0,0,0,0)">A2</div>\n'
              '<div style="color:#fefefe">A3</div>\n'
              '<div style="color:hsl(0,0%,100%)">A4</div>\n'
              '<div style="opacity:0%">A5</div>\n'
              '<div style="transform:scale(0)">A6</div>\n'
              '<div style="position:absolute;left:-9999px">'
              "A7</div>\n"
              '<div style="clip-path:inset(100%)">A8</div>\n'
              '<div style="color:#ffffff;background:#000">'
              "DarkNeedle</div>\n"
              '<div style="color:#111111">ShownNeedle</div>\n')
    for hidden in ("A1", "A2", "A3", "A4", "A5", "A6", "A7",
                   "A8"):
        assert hidden not in text, hidden
    assert "DarkNeedle" in text and "ShownNeedle" in text

    # The same hiding applies inside an HTML altChunk.
    text = _text(_docx(
        d, "ac.docx", _p("Body") + '<w:altChunk r:id="rId5"/>',
        {"word/afchunk.html":
         "<p>Vis</p><details><summary>Sum</summary>"
         "AltCollapsedNeedle</details>"
         "<style>.g{display:none}</style>"
         '<div class="g">AltClassNeedle</div>'},
        _rel("rId5", "aFChunk", "afchunk.html")))
    assert "Vis" in text and "Sum" in text
    assert "AltCollapsedNeedle" not in text
    assert "AltClassNeedle" not in text


def _pdf(directory, name, objects, trailer_extra=b""):
    out = b"%PDF-1.7\n"
    offsets = {}
    for obj_id, body in objects:
        offsets[obj_id] = len(out)
        out += f"{obj_id} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    count = max(offsets) + 1
    out += f"xref\n0 {count}\n0000000000 65535 f \n".encode()
    for obj_id in range(1, count):
        out += f"{offsets.get(obj_id, 0):010d} 00000 n \n".encode()
    out += (b"trailer\n<< /Size %d /Root 1 0 R " % count
            + trailer_extra
            + f">>\nstartxref\n{xref}\n%%EOF\n".encode())
    path = os.path.join(directory, name)
    with open(path, "wb") as fh:
        fh.write(out)
    return path


def _stream(data, extra=b""):
    return (b"<< /Length %d " % len(data) + extra
            + b">>\nstream\n" + data + b"\nendstream")


def _pdf_base(catalog=b"<< /Type /Catalog /Pages 2 0 R >>",
              page_extra=b""):
    content = b"BT /F1 24 Tf 72 720 Td (VisibleBody) Tj ET"
    return [
        (1, catalog),
        (2, b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>"),
        (3, b"<< /Type /Page /Parent 2 0 R "
            b"/MediaBox [0 0 612 792] /Contents 4 0 R "
            b"/Resources << /Font << /F1 5 0 R >> >> "
            + page_extra + b" >>"),
        (4, _stream(content)),
        (5, b"<< /Type /Font /Subtype /Type1 "
            b"/BaseFont /Helvetica "
            b"/Encoding /WinAnsiEncoding >>"),
    ]


def test_pdf_dynamic_content_refused():
    d = _tmp()
    xfa = _pdf(d, "xfa.pdf", _pdf_base(
        b"<< /Type /Catalog /Pages 2 0 R /AcroForm "
        b"<< /Fields [] /XFA 8 0 R >> >>")
        + [(8, _stream(b"<xfa:datasets/>"))])
    _refused(xfa, "XFA")
    try:
        _extract_pdf_minimal(xfa)
        raise AssertionError("minimal parser accepted XFA")
    except DocumentError as exc:
        assert "XFA" in str(exc)
    _refused(_pdf(d, "openjs.pdf", _pdf_base(
        b"<< /Type /Catalog /Pages 2 0 R /OpenAction 8 0 R >>")
        + [(8, b"<< /S /JavaScript /JS (app.alert\\(1\\)) >>")]),
        "JavaScript open action")
    _refused(_pdf(d, "docjs.pdf", _pdf_base(
        b"<< /Type /Catalog /Pages 2 0 R /Names "
        b"<< /JavaScript << /Names [(x) 8 0 R] >> >> >>")
        + [(8, b"<< /S /JavaScript /JS (1) >>")]),
        "document-level JavaScript")
    _refused(_pdf(d, "pagejs.pdf", _pdf_base(
        page_extra=b"/AA << /O 8 0 R >>")
        + [(8, b"<< /S /JavaScript /JS (1) >>")]),
        "JavaScript open action")
    # A GoTo open action and interaction-only field JavaScript
    # do not change the initial rendering: still provable.
    text = _text(_pdf(d, "goto.pdf", _pdf_base(
        b"<< /Type /Catalog /Pages 2 0 R "
        b"/OpenAction [3 0 R /XYZ 0 792 0] >>")))
    assert "VisibleBody" in text


def test_pins_secret_excerpt_headers_external_caches():
    d = _tmp()
    # Bare secret-shaped tokens in extracted text are masked in
    # the evidence excerpt, labelled or not.
    path = os.path.join(d, "secret.md")
    with open(path, "w") as fh:
        fh.write("Report ghp_" + "A" * 36 + " sk-" + "B" * 40
                 + " password=hunter2secret end\n")
    evidence, failures = _check_document(
        {"type": "document", "path": path,
         "contains": "Report"}, d, None)
    assert not failures
    for secret in ("ghp_" + "A" * 36, "sk-" + "B" * 40,
                   "hunter2secret"):
        assert secret not in evidence["excerpt"], secret

    # XLSX first/even printed headers display only when the
    # sheet enables them (the DOCX titlePg/evenAndOdd rule).
    headers = ('<headerFooter><oddHeader><![CDATA[&COddNeedle]]>'
               '</oddHeader><evenHeader><![CDATA[&CEvenNeedle]]>'
               '</evenHeader><firstHeader>'
               '<![CDATA[&CFirstNeedle]]></firstHeader>'
               '</headerFooter>')
    text = _text(_xlsx(d, "hf.xlsx", headers))
    assert "OddNeedle" in text
    assert "EvenNeedle" not in text
    assert "FirstNeedle" not in text
    text = _text(_xlsx(
        d, "hf2.xlsx",
        headers.replace("<headerFooter>",
                        '<headerFooter differentOddEven="1" '
                        'differentFirst="1">')))
    assert "EvenNeedle" in text and "FirstNeedle" in text

    # External-link caches and defined names are not displayed
    # cell text; the external workbook is never fetched.
    text = _text(_xlsx(
        d, "ext.xlsx",
        wb_extra='<externalReferences><externalReference '
                 'r:id="rId9"/></externalReferences>',
        wb_rels=_rel("rId9", "externalLink",
                     "externalLinks/externalLink1.xml"),
        parts={"xl/externalLinks/externalLink1.xml": (
            f'<?xml version="1.0"?><externalLink {_S}>'
            "<externalBook><sheetDataSet><sheetData>"
            '<row r="1"><cell r="A1" t="str">'
            "<v>ExternalCacheNeedle</v></cell></row>"
            "</sheetData></sheetDataSet></externalBook>"
            "</externalLink>")}))
    assert "ExternalCacheNeedle" not in text
    assert "CellText" in text


def test_pins_duplicate_parts_deep_nesting_scanned():
    d = _tmp()
    path = os.path.join(d, "dup.docx")
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("_rels/.rels", _RELS % _rel(
            "rId1", "officeDocument", "word/document.xml"))
        for needle in ("FirstNeedle", "SecondNeedle"):
            zf.writestr(
                "word/document.xml",
                f'<?xml version="1.0"?><w:document {_W}><w:body>'
                f"{_p(needle)}</w:body></w:document>")
    _refused(path, "duplicate")

    deep = ("<w:sdt><w:sdtContent>" * 20000 + _p("DeepNeedle")
            + "</w:sdtContent></w:sdt>" * 20000)
    text = _text(_docx(d, "deep.docx", _p("Body") + deep))
    assert "DeepNeedle" in text

    # Scanned-image PDF: pages prove, contains fails, and
    # not_contains is unproven rather than passing on an empty
    # text layer; the metadata title is not text.
    scanned = _pdf(d, "scan.pdf", [
        (1, b"<< /Type /Catalog /Pages 2 0 R >>"),
        (2, b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>"),
        (3, b"<< /Type /Page /Parent 2 0 R "
            b"/MediaBox [0 0 612 792] /Contents 4 0 R "
            b"/Resources << /XObject << /Im1 5 0 R >> >> >>"),
        (4, _stream(b"q 612 0 0 792 0 0 cm /Im1 Do Q")),
        (5, _stream(b"\x00", b"/Type /XObject /Subtype /Image "
                    b"/Width 1 /Height 1 "
                    b"/ColorSpace /DeviceGray "
                    b"/BitsPerComponent 1 ")),
        (6, b"<< /Title (ScannedTitleNeedle) >>"),
    ], trailer_extra=b"/Info 6 0 R ")
    doc = extract_document(scanned)
    assert doc["pages"] == 1
    assert "ScannedTitleNeedle" not in doc["text"]
    _evidence, failures = _check_document(
        {"type": "document", "path": scanned, "min_pages": 1,
         "not_contains": "Anything"}, d, None)
    assert any("not_contains" in failure for failure in failures)
    _evidence, failures = _check_document(
        {"type": "document", "path": scanned,
         "contains": "ScannedTitleNeedle"}, d, None)
    assert failures
