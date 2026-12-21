"""Document round 8 (loop182): SmartArt/chart part text, hidden
shapes, markdown front matter / hidden HTML, HTML-as-text refusal,
altChunk hidden elements, legacy VML captions; plus pins for
comments/custom-XML/metadata/field-code/defined-name/DV/veryHidden/
redaction/scanned/unsupported-format honesty probed sound."""
import os
import sys
import tempfile
import zipfile

sys.path.insert(
    0, os.path.join(os.path.dirname(__file__), "..", "src"))
from showproof.document import DocumentError, extract_document  # noqa: E402

_W = ('xmlns:w="http://schemas.openxmlformats.org/'
      'wordprocessingml/2006/main" '
      'xmlns:r="http://schemas.openxmlformats.org/officeDocument/'
      '2006/relationships" '
      'xmlns:a="http://schemas.openxmlformats.org/drawingml/'
      '2006/main" '
      'xmlns:wp="http://schemas.openxmlformats.org/drawingml/'
      '2006/wordprocessingDrawing" '
      'xmlns:dgm="http://schemas.openxmlformats.org/drawingml/'
      '2006/diagram" '
      'xmlns:c="http://schemas.openxmlformats.org/drawingml/'
      '2006/chart"')
_RELS = ('<?xml version="1.0"?><Relationships '
         'xmlns="http://schemas.openxmlformats.org/package/2006/'
         'relationships">%s</Relationships>')
_RT = "http://schemas.openxmlformats.org/officeDocument/2006/" \
      "relationships/"


def _tmp():
    return tempfile.mkdtemp(prefix="showproof-loop182-")


def _rel(rid, kind, target):
    return (f'<Relationship Id="{rid}" Type="{_RT}{kind}" '
            f'Target="{target}"/>')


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


_DIAGRAM = (
    f'<?xml version="1.0"?><dgm:dataModel {_W}><dgm:ptLst>'
    "<dgm:pt><dgm:t><a:p><a:r><a:t>SmartArtNeedle</a:t></a:r>"
    "</a:p></dgm:t></dgm:pt></dgm:ptLst></dgm:dataModel>")
_SMARTART = (
    "<w:p><w:r><w:drawing><wp:inline><a:graphic>"
    '<a:graphicData uri="http://schemas.openxmlformats.org/'
    'drawingml/2006/diagram"><dgm:relIds r:dm="rId5"/>'
    "</a:graphicData></a:graphic></wp:inline></w:drawing>"
    "</w:r></w:p>")
_CHART = (
    f'<?xml version="1.0"?><c:chartSpace {_W}><c:chart><c:title>'
    "<c:tx><c:rich><a:p><a:r><a:t>ChartTitleNeedle</a:t></a:r>"
    "</a:p></c:rich></c:tx></c:title></c:chart></c:chartSpace>")
_CHART_DRAWING = (
    "<w:p><w:r><w:drawing><wp:inline><a:graphic>"
    '<a:graphicData uri="http://schemas.openxmlformats.org/'
    'drawingml/2006/chart"><c:chart r:id="rId5"/>'
    "</a:graphicData></a:graphic></wp:inline></w:drawing>"
    "</w:r></w:p>")


def _text(path):
    return extract_document(path)["text"]


def _refused(path, needle):
    try:
        extract_document(path)
    except DocumentError as exc:
        assert needle in str(exc), str(exc)
        return
    raise AssertionError(f"{path} was not refused")


def test_docx_smartart_and_chart_text_extract():
    d = _tmp()
    text = _text(_docx(
        d, "sa.docx", _p("BodyText") + _SMARTART,
        {"word/diagrams/data1.xml": _DIAGRAM},
        _rel("rId5", "diagramData", "diagrams/data1.xml")))
    assert "BodyText" in text and "SmartArtNeedle" in text
    text = _text(_docx(
        d, "ch.docx", _p("BodyText") + _CHART_DRAWING,
        {"word/charts/chart1.xml": _CHART},
        _rel("rId5", "chart", "charts/chart1.xml")))
    assert "ChartTitleNeedle" in text


def test_docx_orphan_and_undisplayed_diagram_do_not_extract():
    d = _tmp()
    extra = {"word/diagrams/data1.xml": _DIAGRAM}
    rels = _rel("rId5", "diagramData", "diagrams/data1.xml")
    # Relationship alone, no drawing in the body: orphan part.
    assert "SmartArtNeedle" not in _text(
        _docx(d, "orphan.docx", _p("BodyText"), extra, rels))
    # Inside a tracked deletion: not displayed.
    assert "SmartArtNeedle" not in _text(_docx(
        d, "del.docx", _p("BodyText") + f"<w:del>{_SMARTART}</w:del>",
        extra, rels))
    # Inside a vanish run: not displayed.
    vanish = _SMARTART.replace(
        "<w:r>", "<w:r><w:rPr><w:vanish/></w:rPr>")
    assert "SmartArtNeedle" not in _text(
        _docx(d, "vanish.docx", _p("BodyText") + vanish, extra, rels))


def test_docx_displayed_diagram_missing_or_wrong_type_refused():
    d = _tmp()
    _refused(_docx(d, "missing.docx", _p("Body") + _SMARTART),
             "missing or external")
    _refused(_docx(
        d, "wrong.docx", _p("Body") + _SMARTART,
        {"word/diagrams/data1.xml": _DIAGRAM},
        _rel("rId5", "image", "diagrams/data1.xml")),
        "not diagramData")


def test_docx_hidden_shape_text_excluded():
    d = _tmp()
    shape = (
        "<w:p><w:r><w:drawing><wp:inline><a:graphic>"
        '<a:graphicData uri="http://schemas.openxmlformats.org/'
        'drawingml/2006/wordprocessingShape">'
        '<wps:wsp xmlns:wps="http://schemas.microsoft.com/'
        'office/word/2010/wordprocessingShape">'
        '<wps:cNvPr id="1" name="S" hidden="1"/>'
        "<wps:txbx><w:txbxContent>"
        + _p("HiddenShapeNeedle")
        + "</w:txbxContent></wps:txbx></wps:wsp>"
        "</a:graphicData></a:graphic></wp:inline></w:drawing>"
        "</w:r></w:p>")
    doc = extract_document(_docx(d, "hs.docx", _p("Body") + shape))
    assert "HiddenShapeNeedle" not in doc["text"]
    assert doc.get("invisible_text_excluded", 0) >= \
        len("HiddenShapeNeedle")


def test_docx_comments_customxml_metadata_fields_pins():
    d = _tmp()
    body = (
        _p("BodyText")
        + "<w:p><w:commentRangeStart w:id=\"0\"/>"
          "<w:r><w:t>Anchored</w:t></w:r>"
          "<w:commentRangeEnd w:id=\"0\"/>"
          "<w:r><w:commentReference w:id=\"0\"/></w:r></w:p>"
        + '<w:p><w:fldSimple w:instr=" HYPERLINK '
          '&quot;http://FieldTargetNeedle&quot; ">'
          "<w:r><w:t>LinkDisplay</w:t></w:r></w:fldSimple></w:p>"
        + "<w:p><w:r><w:fldChar w:fldCharType=\"begin\"/></w:r>"
          "<w:r><w:instrText> TOC InstrNeedle </w:instrText></w:r>"
          "<w:r><w:fldChar w:fldCharType=\"separate\"/></w:r>"
          "<w:r><w:t>TocResult</w:t></w:r>"
          "<w:r><w:fldChar w:fldCharType=\"end\"/></w:r></w:p>"
        + "<w:p><w:ins><w:r><w:t>InsertedNeedle</w:t></w:r></w:ins>"
          "<w:del><w:r><w:delText>DeletedNeedle</w:delText></w:r>"
          "</w:del></w:p>")
    extra = {
        "word/comments.xml": (
            f'<?xml version="1.0"?><w:comments {_W}>'
            f'<w:comment w:id="0">{_p("CommentNeedle")}</w:comment>'
            "</w:comments>"),
        "customXml/item1.xml": "<root><x>CustomXmlNeedle</x></root>",
        "docProps/core.xml": (
            '<?xml version="1.0"?><cp:coreProperties '
            'xmlns:cp="http://schemas.openxmlformats.org/package/'
            '2006/metadata/core-properties" '
            'xmlns:dc="http://purl.org/dc/elements/1.1/">'
            "<dc:title>TitleNeedle</dc:title>"
            "<dc:creator>AuthorNeedle</dc:creator>"
            "</cp:coreProperties>"),
        "word/embeddings/oleObject1.bin": "EmbeddedNeedle",
    }
    text = _text(_docx(d, "pins.docx", body, extra,
                       _rel("rId5", "comments", "comments.xml")))
    for shown in ("BodyText", "Anchored", "LinkDisplay",
                  "TocResult", "InsertedNeedle"):
        assert shown in text, shown
    for hidden in ("CommentNeedle", "CustomXmlNeedle",
                   "TitleNeedle", "AuthorNeedle", "EmbeddedNeedle",
                   "FieldTargetNeedle", "InstrNeedle",
                   "DeletedNeedle"):
        assert hidden not in text, hidden


def test_altchunk_hidden_html_elements_excluded():
    d = _tmp()
    cases = [
        ("hidden-attr", "<p>Vis</p><div hidden>NeedleA</div>"),
        ("template", "<p>Vis</p><template><p>NeedleA</p></template>"),
        ("head", "<html><head><title>NeedleA</title></head>"
                 "<body><p>Vis</p></body></html>"),
        ("opacity", '<p>Vis</p><p style="opacity:0">NeedleA</p>'),
        ("font0", '<p>Vis</p><p style="font-size:0">NeedleA</p>'),
        ("white", '<p>Vis</p><p style="color:#ffffff">NeedleA</p>'),
        ("aria", '<p>Vis</p><p aria-hidden="true">NeedleA</p>'),
        ("noscript", "<p>Vis</p><noscript><p>NeedleA</p></noscript>"),
        ("nested", "<div><p hidden>NeedleA</p><p>Vis</p></div>"),
    ]
    for label, html in cases:
        text = _text(_docx(
            d, f"ac-{label}.docx",
            _p("Body") + '<w:altChunk r:id="rId5"/>',
            {"word/afchunk.html": html},
            _rel("rId5", "aFChunk", "afchunk.html")))
        assert "Vis" in text, label
        assert "NeedleA" not in text, label
    # White on a declared dark background is legitimate.
    text = _text(_docx(
        d, "ac-dark.docx", _p("Body") + '<w:altChunk r:id="rId5"/>',
        {"word/afchunk.html":
         '<p style="color:#ffffff;background:#000000">'
         "DarkNeedle</p>"},
        _rel("rId5", "aFChunk", "afchunk.html")))
    assert "DarkNeedle" in text


_S = ('xmlns="http://schemas.openxmlformats.org/spreadsheetml/'
      '2006/main" xmlns:r="http://schemas.openxmlformats.org/'
      'officeDocument/2006/relationships"')


def _xlsx(directory, name, sheet_extra="", wb_extra="", parts=None,
          sheet_rels=""):
    package = {
        "_rels/.rels": _RELS % _rel("rId1", "officeDocument",
                                    "xl/workbook.xml"),
        "xl/workbook.xml": (
            f'<?xml version="1.0"?><workbook {_S}><sheets>'
            '<sheet name="VisibleSheet" sheetId="1" r:id="rId1"/>'
            '<sheet name="HiddenSheetNeedle" sheetId="2" '
            'state="veryHidden" r:id="rId2"/></sheets>'
            f"{wb_extra}</workbook>"),
        "xl/_rels/workbook.xml.rels": _RELS % (
            _rel("rId1", "worksheet", "worksheets/sheet1.xml")
            + _rel("rId2", "worksheet", "worksheets/sheet2.xml")),
        "xl/worksheets/sheet1.xml": (
            f'<?xml version="1.0"?><worksheet {_S}><sheetData>'
            '<row r="1"><c r="A1" t="inlineStr"><is><t>CellText</t>'
            f"</is></c></row></sheetData>{sheet_extra}</worksheet>"),
        "xl/worksheets/sheet2.xml": (
            f'<?xml version="1.0"?><worksheet {_S}><sheetData>'
            '<row r="1"><c r="A1" t="inlineStr"><is>'
            "<t>VeryHiddenNeedle</t></is></c></row></sheetData>"
            "</worksheet>"),
        "xl/worksheets/_rels/sheet1.xml.rels": _RELS % sheet_rels,
    }
    package.update(parts or {})
    return _write(directory, name, package)


def test_xlsx_smartart_vml_and_pins():
    d = _tmp()
    drawing = (
        '<?xml version="1.0"?><xdr:wsDr '
        'xmlns:xdr="http://schemas.openxmlformats.org/drawingml/'
        '2006/spreadsheetDrawing" '
        'xmlns:a="http://schemas.openxmlformats.org/drawingml/'
        '2006/main" '
        'xmlns:dgm="http://schemas.openxmlformats.org/drawingml/'
        '2006/diagram" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/'
        '2006/relationships"><xdr:twoCellAnchor>'
        "<xdr:graphicFrame><a:graphic>"
        '<a:graphicData uri="http://schemas.openxmlformats.org/'
        'drawingml/2006/diagram"><dgm:relIds r:dm="rId1"/>'
        "</a:graphicData></a:graphic></xdr:graphicFrame>"
        "</xdr:twoCellAnchor></xdr:wsDr>")
    data = (
        '<?xml version="1.0"?><dgm:dataModel '
        'xmlns:dgm="http://schemas.openxmlformats.org/drawingml/'
        '2006/diagram" '
        'xmlns:a="http://schemas.openxmlformats.org/drawingml/'
        '2006/main"><dgm:ptLst><dgm:pt><dgm:t><a:p><a:r>'
        "<a:t>XlsxSmartArtNeedle</a:t></a:r></a:p></dgm:t>"
        "</dgm:pt></dgm:ptLst></dgm:dataModel>")
    doc = extract_document(_xlsx(
        d, "sa.xlsx", '<drawing r:id="rId9"/>',
        sheet_rels=_rel("rId9", "drawing",
                        "../drawings/drawing1.xml"),
        parts={
            "xl/drawings/drawing1.xml": drawing,
            "xl/drawings/diagrams/data1.xml": data,
            "xl/drawings/_rels/drawing1.xml.rels": _RELS % _rel(
                "rId1", "diagramData", "diagrams/data1.xml"),
        }))
    assert "XlsxSmartArtNeedle" in doc["text"]
    assert "VeryHiddenNeedle" not in doc["text"]
    assert "HiddenSheetNeedle" not in doc["text"]
    assert doc["sheets"] == 1 and doc["pages"] is None

    # Orphan drawing relationship (no <drawing> element): nothing.
    text = _text(_xlsx(
        d, "orphan.xlsx",
        sheet_rels=_rel("rId9", "drawing",
                        "../drawings/drawing1.xml"),
        parts={"xl/drawings/drawing1.xml": drawing,
               "xl/drawings/diagrams/data1.xml": data,
               "xl/drawings/_rels/drawing1.xml.rels": _RELS % _rel(
                   "rId1", "diagramData", "diagrams/data1.xml")}))
    assert "XlsxSmartArtNeedle" not in text

    vml = (
        '<xml xmlns:v="urn:schemas-microsoft-com:vml" '
        'xmlns:o="urn:schemas-microsoft-com:office:office" '
        'xmlns:x="urn:schemas-microsoft-com:office:excel">'
        '<v:shape id="s1" style="position:absolute">'
        "<v:textbox><div><font>VmlButtonNeedle</font></div>"
        '</v:textbox><x:ClientData ObjectType="Button"/>'
        "</v:shape>"
        '<v:shape id="s2" style="position:absolute;'
        'visibility:hidden"><v:textbox><div>VmlHiddenNeedle</div>'
        '</v:textbox><x:ClientData ObjectType="Button"/></v:shape>'
        '<v:shape id="s3" style="position:absolute">'
        "<v:textbox><div>VmlNoteNeedle</div></v:textbox>"
        '<x:ClientData ObjectType="Note"/></v:shape></xml>')
    text = _text(_xlsx(
        d, "vml.xlsx", '<legacyDrawing r:id="rId9"/>',
        sheet_rels=_rel("rId9", "vmlDrawing",
                        "../drawings/vmlDrawing1.vml"),
        parts={"xl/drawings/vmlDrawing1.vml": vml}))
    assert "VmlButtonNeedle" in text
    assert "VmlHiddenNeedle" not in text
    assert "VmlNoteNeedle" not in text

    # Defined names / data-validation / comments: pinned absent.
    text = _text(_xlsx(
        d, "pins.xlsx",
        '<dataValidations count="1"><dataValidation type="list" '
        'promptTitle="DvTitleNeedle" prompt="DvPromptNeedle" '
        'sqref="A2"><formula1>"DvListNeedle,Other"</formula1>'
        "</dataValidation></dataValidations>",
        wb_extra='<definedNames><definedName '
                 'name="DefNameNeedle">VisibleSheet!$A$1'
                 "</definedName></definedNames>",
        sheet_rels=_rel("rId9", "comments", "../comments1.xml"),
        parts={"xl/comments1.xml": (
            f'<?xml version="1.0"?><comments {_S}><commentList>'
            '<comment ref="A1"><text><t>XlsxCommentNeedle</t>'
            "</text></comment></commentList></comments>")}))
    for hidden in ("DvTitleNeedle", "DvPromptNeedle",
                   "DvListNeedle", "DefNameNeedle",
                   "XlsxCommentNeedle"):
        assert hidden not in text, hidden


def test_markdown_front_matter_and_hidden_html():
    d = _tmp()

    def md(name, content):
        path = os.path.join(d, name)
        with open(path, "w") as fh:
            fh.write(content)
        return extract_document(path)

    doc = md("fm.md", "---\ntitle: FrontNeedle\nauthor: Someone\n"
                      "tags:\n  - one\n---\n# Heading\nBody\n")
    assert "FrontNeedle" not in doc["text"]
    assert "Heading" in doc["text"] and "Body" in doc["text"]
    assert doc.get("invisible_text_excluded", 0) > 0
    doc = md("toml.md", '+++\ntitle = "TomlNeedle"\n+++\nBody\n')
    assert "TomlNeedle" not in doc["text"] and "Body" in doc["text"]
    # Setext heading between rules is displayed prose, kept.
    doc = md("setext.md", "---\nSetextNeedle\n---\nBody\n")
    assert "SetextNeedle" in doc["text"]
    # No closing fence: not front matter.
    doc = md("open.md", "---\ntitle: OpenNeedle\nBody\n")
    assert "OpenNeedle" in doc["text"]
    doc = md("hidden.md",
             "# H\nBody\n<!-- CommentNeedle -->\n"
             '<div style="display:none">HiddenNeedle</div>\n'
             "<script>ScriptNeedle</script>\n"
             '<input type="hidden" value="InputNeedle">\n'
             '<meta name="x" content="MetaNeedle">\nMore\n')
    for hidden in ("CommentNeedle", "HiddenNeedle", "ScriptNeedle",
                   "InputNeedle", "MetaNeedle"):
        assert hidden not in doc["text"], hidden
    assert "More" in doc["text"]
    # Code displays verbatim, comment syntax included.
    doc = md("code.md", "# H\n```\n<!-- CodeNeedle -->\n```\n"
                        "`<!-- InlineNeedle -->`\nBody\n")
    assert "CodeNeedle" in doc["text"]
    assert "InlineNeedle" in doc["text"]
    # Link target stays: the markdown source is the document.
    doc = md("link.md", "Body [Click](http://TargetNeedle.example)"
                        " end\n")
    assert "TargetNeedle" in doc["text"]


def test_html_document_wearing_text_extension_refused():
    d = _tmp()
    for name in ("page.txt", "page.md"):
        path = os.path.join(d, name)
        with open(path, "w") as fh:
            fh.write("<!DOCTYPE html><html><head>"
                     "<title>TitleNeedle</title></head><body>"
                     "<p>BodyNeedle</p></body></html>")
        _refused(path, "HTML content")


def test_unsupported_formats_refused_by_name():
    d = _tmp()
    for ext in ("pptx", "odt", "ods", "odp", "epub", "html", "rtf"):
        path = os.path.join(d, f"x.{ext}")
        with open(path, "wb") as fh:
            fh.write(b"PK\x03\x04junk")
        _refused(path, "unsupported document format")
    # PPTX/ODT/EPUB renamed to a supported Office extension.
    _refused(_write(d, "fake.docx", {
        "_rels/.rels": _RELS % _rel("rId1", "officeDocument",
                                    "ppt/presentation.xml"),
        "ppt/presentation.xml": (
            '<?xml version="1.0"?><p:presentation '
            'xmlns:p="http://schemas.openxmlformats.org/'
            'presentationml/2006/main"><p:sldIdLst/>'
            "</p:presentation>"),
        "[Content_Types].xml": (
            '<?xml version="1.0"?><Types '
            'xmlns="http://schemas.openxmlformats.org/package/'
            '2006/content-types"><Override '
            'PartName="/ppt/presentation.xml" ContentType='
            '"application/vnd.openxmlformats-officedocument.'
            'presentationml.presentation.main+xml"/></Types>'),
    }), "not a valid DOCX")
    _refused(_write(d, "fake2.docx", {
        "mimetype": "application/vnd.oasis.opendocument.text",
        "content.xml": "<office:document-content/>",
    }), "not a DOCX")
    _refused(_write(d, "fake.xlsx", {
        "mimetype": "application/epub+zip",
        "OEBPS/content.opf": "<package/>",
    }), "not a XLSX")


def _pdf(directory, name, objects):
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
    out += (f"trailer\n<< /Size {count} /Root 1 0 R "
            f"/Info 6 0 R >>\nstartxref\n{xref}\n%%EOF\n").encode()
    path = os.path.join(directory, name)
    with open(path, "wb") as fh:
        fh.write(out)
    return path


def test_pdf_redaction_metadata_outline_scanned_pins():
    d = _tmp()
    content = b"BT /F1 24 Tf 72 720 Td (VisibleBody) Tj ET"
    doc = extract_document(_pdf(d, "r.pdf", [
        (1, b"<< /Type /Catalog /Pages 2 0 R /Outlines 7 0 R >>"),
        (2, b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>"),
        (3, b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            b"/Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> "
            b"/Annots [8 0 R 9 0 R] >>"),
        (4, b"<< /Length %d >>\nstream\n" % len(content)
            + content + b"\nendstream"),
        (5, b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica "
            b"/Encoding /WinAnsiEncoding >>"),
        (6, b"<< /Title (TitleNeedle) /Author (AuthorNeedle) >>"),
        (7, b"<< /Type /Outlines /First 10 0 R /Last 10 0 R "
            b"/Count 1 >>"),
        (10, b"<< /Title (OutlineNeedle) /Parent 7 0 R "
             b"/Dest [3 0 R /XYZ 0 792 0] >>"),
        # Unapplied redaction: underlying text is still displayed;
        # the overlay text only appears once it is applied.
        (8, b"<< /Type /Annot /Subtype /Redact "
            b"/Rect [70 710 300 740] /IC [0 0 0] "
            b"/OverlayText (OverlayNeedle) "
            b"/Contents (RedactContentsNeedle) >>"),
        (9, b"<< /Type /Annot /Subtype /Text "
            b"/Rect [400 700 420 720] /Contents (StickyNeedle) >>"),
    ]))
    assert "VisibleBody" in doc["text"] and doc["pages"] == 1
    for hidden in ("TitleNeedle", "AuthorNeedle", "OutlineNeedle",
                   "OverlayNeedle", "RedactContentsNeedle",
                   "StickyNeedle"):
        assert hidden not in doc["text"], hidden

    # Scanned-image PDF: real page, no text layer, metadata title
    # does not become text.
    doc = extract_document(_pdf(d, "s.pdf", [
        (1, b"<< /Type /Catalog /Pages 2 0 R >>"),
        (2, b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>"),
        (3, b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            b"/Contents 4 0 R /Resources << /XObject "
            b"<< /Im1 5 0 R >> >> >>"),
        (4, b"<< /Length 29 >>\nstream\n"
            b"q 612 0 0 792 0 0 cm /Im1 Do Q\nendstream"),
        (5, b"<< /Type /XObject /Subtype /Image /Width 1 /Height 1 "
            b"/ColorSpace /DeviceGray /BitsPerComponent 1 "
            b"/Length 1 >>\nstream\n\x00\nendstream"),
        (6, b"<< /Title (ScannedTitleNeedle) >>"),
    ]))
    assert doc["pages"] == 1
    assert "ScannedTitleNeedle" not in doc["text"]
    assert not doc["text"].strip("\x0c \t\r\n")
