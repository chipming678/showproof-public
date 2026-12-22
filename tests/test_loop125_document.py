"""Document check adversarial round 6 (loop125).

Attacks proven before fixing:
- DOCX w:altChunk content (HTML/MHTML/nested DOCX Word displays
  inline) was never extracted; w:sym glyphs and w:noBreakHyphen
  split needles; merged-away and tracked-deleted table cells /
  rows counted as displayed text; a headerReference could pull
  in the comments part (or any part) and a sectPr inside an
  unselected mc:Fallback pulled in its header; duplicate
  same-role headers in one section both counted; the package
  content type was ignored (spreadsheet/macro main part in a
  .docx passed); DrawingML shape text at size 0 / no-fill /
  alpha 0 and VML visibility:hidden textbox text counted.
- XLSX merged-away cells counted; applyNumberFormat="0" was
  ignored in both directions (;;; hiding shown cells and
  style-inherited ;;; not hiding); number-format literals
  ("Total: "0, literal-only sections) were not extracted;
  conditional formatting anywhere on the sheet disabled
  invisible-text exclusion everywhere, while a table style
  (which may shade header cells) did not; printed
  header/footer text and drawing textbox / chart-title text
  were never extracted; a worksheet part outside worksheets/
  was refused even with a worksheet relationship.
- PDF minimal parser extracted raw glyph codes: ToUnicode and
  CID text read as gibberish, Differences text read as the
  codes, and Symbol-font codes spelled ASCII words the reader
  never sees. Annotation appearance / FreeText / field-value
  text was missing on the minimal path, and white-on-white
  annotation text survived the pdftotext cross-check.
- RTF wearing a .txt name passed on its hidden \\v text; a
  bidi-override spelling (U+202E + reversed word) read as the
  forbidden word to a reviewer but matched neither contains
  nor not_contains; a hyphenated line break ("secre-\\ntary")
  escaped not_contains.

Deliberate limits pinned: sticky-note/link /Contents and
outline titles are not page text; XLSX comments, data-
validation prompts, and defined names are not extracted;
sdt placeholder text displays and counts; emoji ZWJ/VS
normalization treats joined and unjoined sequences alike.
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
    return tempfile.mkdtemp(prefix="showproof-loop125-")


def _write(directory, name, data):
    path = os.path.join(directory, name)
    with open(path, "wb" if isinstance(data, bytes) else "w") as fh:
        fh.write(data)
    return path


def _extract(path):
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


def _refused(path, minimal=False):
    try:
        (_minimal if minimal else _extract)(path)
    except DocumentError:
        return
    raise AssertionError(f"{path} extracted instead of refusing")


_W = ('xmlns:w="http://schemas.openxmlformats.org/'
      'wordprocessingml/2006/main" '
      'xmlns:r="http://schemas.openxmlformats.org/'
      'officeDocument/2006/relationships" '
      'xmlns:mc="http://schemas.openxmlformats.org/'
      'markup-compatibility/2006" '
      'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
      'xmlns:v="urn:schemas-microsoft-com:vml" mc:Ignorable="v"')
_RELS = ('<?xml version="1.0"?><Relationships '
         'xmlns="http://schemas.openxmlformats.org/package/2006/'
         'relationships">%s</Relationships>')
_RT = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/"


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


# ----------------------------------------------------------------- DOCX ---

def test_docx_altchunk_content_extracted():
    d = _tmp()
    body = _para("BodyVisible") + '<w:altChunk r:id="rId9"/>'
    rels = _RELS % (f'<Relationship Id="rId9" Type="{_RT}aFChunk" '
                    'Target="afchunk.html"/>')
    html = ("<html><head><style>.x{}</style>"
            "<script>ScriptNeedle</script></head><body>"
            "<p>AltChunkNeedle</p><!-- CommentNeedle -->"
            '<p style="display:none">DisplayNoneNeedle</p>'
            "</body></html>")
    text = _extract(_docx(d, "alt.docx", body, {
        "word/_rels/document.xml.rels": rels,
        "word/afchunk.html": html}))["text"]
    assert "AltChunkNeedle" in text
    for hidden in ("ScriptNeedle", "CommentNeedle",
                   "DisplayNoneNeedle"):
        assert hidden not in text, hidden
    assert not run_check(
        {"type": "document", "path": "alt.docx",
         "not_contains": "AltChunkNeedle"}, d).passed
    # MHTML and plain-text chunks.
    mht = ("MIME-Version: 1.0\r\nContent-Type: multipart/related; "
           "boundary=\"B\"\r\n\r\n--B\r\nContent-Type: text/html\r\n"
           "\r\n<p>MhtmlNeedle</p>\r\n--B--\r\n")
    rels_mht = _RELS % (f'<Relationship Id="rId9" Type="{_RT}aFChunk" '
                        'Target="afchunk.mht"/>')
    assert "MhtmlNeedle" in _extract(_docx(d, "altm.docx", body, {
        "word/_rels/document.xml.rels": rels_mht,
        "word/afchunk.mht": mht}))["text"]
    # Nested DOCX chunk.
    inner = _docx(d, "inner.docx", _para("NestedChunkNeedle"))
    with open(inner, "rb") as fh:
        inner_bytes = fh.read()
    rels_docx = _RELS % (f'<Relationship Id="rId9" Type="{_RT}aFChunk" '
                         'Target="afchunk.docx"/>')
    assert "NestedChunkNeedle" in _extract(_docx(
        d, "altn.docx", body, {
            "word/_rels/document.xml.rels": rels_docx,
            "word/afchunk.docx": inner_bytes}))["text"]
    # External or missing chunk parts are refused, not dropped.
    rels_ext = _RELS % (
        f'<Relationship Id="rId9" Type="{_RT}aFChunk" '
        'Target="http://evil.example/chunk.html" '
        'TargetMode="External"/>')
    _refused(_docx(d, "alte.docx", body,
                   {"word/_rels/document.xml.rels": rels_ext}))
    _refused(_docx(d, "altmiss.docx", body,
                   {"word/_rels/document.xml.rels": rels}))


def test_docx_sym_and_hyphen_glyphs():
    d = _tmp()
    body = ('<w:p><w:r><w:t>SECR</w:t></w:r>'
            '<w:r><w:sym w:font="Calibri" w:char="0045"/></w:r>'
            '<w:r><w:t>T well</w:t></w:r>'
            '<w:r><w:noBreakHyphen/></w:r>'
            '<w:r><w:t>known</w:t></w:r></w:p>')
    text = _extract(_docx(d, "sym.docx", body))["text"]
    assert text == "SECRET well-known"
    # A symbol-font sym glyph is a dingbat, not its code point.
    body = ('<w:p><w:r><w:t>Visible</w:t></w:r>'
            '<w:r><w:sym w:font="Wingdings" w:char="0053"/></w:r></w:p>')
    assert _extract(_docx(d, "sym2.docx", body))["text"] == "Visible"
    # Needles join across runs; paragraphs are newline-separated.
    body = ('<w:p><w:r><w:t>Split</w:t></w:r>'
            '<w:r><w:t>Needle</w:t></w:r></w:p>' + _para("NextPara"))
    text = _extract(_docx(d, "runs.docx", body))["text"]
    assert text == "SplitNeedle\nNextPara"


def test_docx_merged_and_deleted_table_parts():
    d = _tmp()
    body = (
        '<w:tbl><w:tr><w:tc>' + _para("TopCell") + '</w:tc>'
        '<w:tc><w:tcPr><w:hMerge w:val="restart"/></w:tcPr>'
        + _para("MergeOrigin") + '</w:tc></w:tr>'
        '<w:tr><w:tc><w:tcPr><w:vMerge/></w:tcPr>'
        + _para("VMergeNeedle") + '</w:tc>'
        '<w:tc><w:tcPr><w:hMerge/></w:tcPr>'
        + _para("HMergeNeedle") + '</w:tc></w:tr>'
        '<w:tr><w:trPr><w:del w:id="1" w:author="a" '
        'w:date="2026-01-01T00:00:00Z"/></w:trPr>'
        '<w:tc>' + _para("DeletedRowNeedle") + '</w:tc></w:tr>'
        '<w:tr><w:tc><w:tcPr><w:cellDel w:id="2" w:author="a" '
        'w:date="2026-01-01T00:00:00Z"/></w:tcPr>'
        + _para("DeletedCellNeedle") + '</w:tc>'
        '<w:tc><w:tcPr><w:cellIns w:id="3" w:author="a" '
        'w:date="2026-01-01T00:00:00Z"/></w:tcPr>'
        + _para("InsertedCellShown") + '</w:tc></w:tr></w:tbl>')
    text = _extract(_docx(d, "tbl.docx", body))["text"]
    for shown in ("TopCell", "MergeOrigin", "InsertedCellShown"):
        assert shown in text, shown
    for hidden in ("VMergeNeedle", "HMergeNeedle",
                   "DeletedRowNeedle", "DeletedCellNeedle"):
        assert hidden not in text, hidden


def test_docx_header_reference_hardening():
    d = _tmp()
    hdr = f'<?xml version="1.0"?><w:hdr {_W}>{_para("HeaderText")}</w:hdr>'
    body = (_para("BodyVisible")
            + '<w:sectPr><w:headerReference w:type="default" '
              'r:id="rId1"/></w:sectPr>')
    # Relationship type must be header: the comments part cannot
    # be pulled in as a header.
    comments = (f'<?xml version="1.0"?><w:comments {_W}>'
                f'<w:comment w:id="1">{_para("CommentNeedle")}'
                '</w:comment></w:comments>')
    _refused(_docx(d, "hdrcom.docx", body, {
        "word/_rels/document.xml.rels": _RELS % (
            f'<Relationship Id="rId1" Type="{_RT}comments" '
            'Target="comments.xml"/>'),
        "word/comments.xml": comments}))
    # Right type, wrong root element.
    _refused(_docx(d, "hdrroot.docx", body, {
        "word/_rels/document.xml.rels": _RELS % (
            f'<Relationship Id="rId1" Type="{_RT}header" '
            'Target="comments.xml"/>'),
        "word/comments.xml": comments}))
    # Two different default headers in one section: ambiguous.
    hdr2 = (f'<?xml version="1.0"?><w:hdr {_W}'
            f'>{_para("SecondHeader")}</w:hdr>')
    body_dup = (_para("BodyVisible")
                + '<w:sectPr><w:headerReference w:type="default" '
                  'r:id="rId1"/><w:headerReference w:type="default" '
                  'r:id="rId2"/></w:sectPr>')
    _refused(_docx(d, "duphdr.docx", body_dup, {
        "word/_rels/document.xml.rels": _RELS % (
            f'<Relationship Id="rId1" Type="{_RT}header" '
            'Target="header1.xml"/>'
            f'<Relationship Id="rId2" Type="{_RT}header" '
            'Target="header2.xml"/>'),
        "word/header1.xml": hdr, "word/header2.xml": hdr2}))
    # A sectPr in an unselected mc:Fallback or a deleted
    # revision displays no header.
    rels = _RELS % (f'<Relationship Id="rId1" Type="{_RT}header" '
                    'Target="header1.xml"/>')
    body_fb = (_para("BodyVisible")
               + '<mc:AlternateContent>'
                 '<mc:Choice Requires="w">'
                 + _para("ChoiceShown") + '</mc:Choice>'
                 '<mc:Fallback><w:sectPr>'
                 '<w:headerReference w:type="default" r:id="rId1"/>'
                 '</w:sectPr></mc:Fallback></mc:AlternateContent>')
    text = _extract(_docx(d, "hdrfb.docx", body_fb, {
        "word/_rels/document.xml.rels": rels,
        "word/header1.xml": hdr}))["text"]
    assert "ChoiceShown" in text and "HeaderText" not in text
    body_del = (_para("BodyVisible")
                + '<w:p><w:pPr><w:sectPr>'
                  '<w:headerReference w:type="default" r:id="rId1"/>'
                  '</w:sectPr></w:pPr>'
                  '<w:del><w:r><w:delText>x</w:delText></w:r></w:del>'
                  '</w:p>')
    # sectPr in pPr is a real section break even beside a
    # deleted run; its header displays.
    text = _extract(_docx(d, "hdrsec.docx", body_del, {
        "word/_rels/document.xml.rels": rels,
        "word/header1.xml": hdr}))["text"]
    assert "HeaderText" in text


def test_office_content_type_must_match_claim():
    d = _tmp()
    ct = ('<?xml version="1.0"?><Types xmlns="http://schemas.'
          'openxmlformats.org/package/2006/content-types">'
          '<Default Extension="xml" ContentType="application/xml"/>'
          '<Override PartName="/word/document.xml" '
          'ContentType="%s"/></Types>')
    for label, ctype in (
            ("sheet", "application/vnd.openxmlformats-officedocument"
                      ".spreadsheetml.sheet.main+xml"),
            ("macro", "application/vnd.ms-word.document."
                      "macroEnabled.main+xml"),
            ("template", "application/vnd.openxmlformats-"
                         "officedocument.wordprocessingml."
                         "template.main+xml")):
        _refused(_docx(d, f"ct-{label}.docx", _para("BodyVisible"),
                       {"[Content_Types].xml": ct % ctype}))
    good = ("application/vnd.openxmlformats-officedocument."
            "wordprocessingml.document.main+xml")
    assert "BodyVisible" in _extract(_docx(
        d, "ct-good.docx", _para("BodyVisible"),
        {"[Content_Types].xml": ct % good}))["text"]


def test_docx_shape_invisible_text():
    d = _tmp()
    body = (_para("BodyVisible")
            + '<w:p><w:r><w:drawing><a:graphic><a:graphicData>'
              '<a:sp><a:txBody><a:p>'
              '<a:r><a:rPr sz="0"/><a:t>ZeroShapeNeedle</a:t></a:r>'
              '<a:r><a:rPr><a:noFill/></a:rPr>'
              '<a:t>NoFillNeedle</a:t></a:r>'
              '<a:r><a:rPr><a:solidFill><a:srgbClr val="000000">'
              '<a:alpha val="0"/></a:srgbClr></a:solidFill></a:rPr>'
              '<a:t>AlphaShapeNeedle</a:t></a:r>'
              '<a:r><a:rPr sz="1200"/><a:t>NormalShape</a:t></a:r>'
              '</a:p></a:txBody></a:sp></a:graphicData></a:graphic>'
              '</w:drawing></w:r></w:p>'
            + '<w:p><w:r><w:pict>'
              '<v:shape style="visibility:hidden"><v:textbox>'
              '<w:txbxContent>' + _para("HiddenVmlNeedle")
              + '</w:txbxContent></v:textbox></v:shape>'
              '</w:pict></w:r></w:p>')
    text = _extract(_docx(d, "shape.docx", body))["text"]
    assert "NormalShape" in text
    for hidden in ("ZeroShapeNeedle", "NoFillNeedle",
                   "AlphaShapeNeedle", "HiddenVmlNeedle"):
        assert hidden not in text, hidden
    # sdt placeholder text is displayed (greyed) and counts.
    body = ('<w:sdt><w:sdtPr><w:showingPlcHdr/></w:sdtPr>'
            '<w:sdtContent>' + _para("PlaceholderText")
            + '</w:sdtContent></w:sdt>' + _para("BodyVisible"))
    assert "PlaceholderText" in _extract(
        _docx(d, "sdt.docx", body))["text"]


# ----------------------------------------------------------------- XLSX ---

_NS = ('xmlns="http://schemas.openxmlformats.org/spreadsheetml/'
       '2006/main" xmlns:r="http://schemas.openxmlformats.org/'
       'officeDocument/2006/relationships"')


def _xlsx(directory, name, sheet_xml, extra=None,
          sheet_target="worksheets/sheet1.xml", wb_extra=""):
    path = os.path.join(directory, name)
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("xl/workbook.xml",
                    f'<?xml version="1.0"?><workbook {_NS}><sheets>'
                    '<sheet name="S" sheetId="1" r:id="rId1"/>'
                    f'</sheets>{wb_extra}</workbook>')
        zf.writestr("xl/_rels/workbook.xml.rels", _RELS % (
            f'<Relationship Id="rId1" Type="{_RT}worksheet" '
            f'Target="{sheet_target}"/>'))
        zf.writestr("xl/" + sheet_target, sheet_xml)
        for part, data in (extra or {}).items():
            zf.writestr(part, data)
    return path


def _sheet(rows, tail=""):
    return (f'<?xml version="1.0"?><worksheet {_NS}><sheetData>'
            f'{rows}</sheetData>{tail}</worksheet>')


def _cell(ref, text, style=None):
    sattr = f' s="{style}"' if style is not None else ""
    return (f'<c r="{ref}"{sattr} t="inlineStr"><is><t>{text}</t>'
            '</is></c>')


def _styles(num_fmts="", fonts=None, cell_xfs="", style_xfs=None):
    fonts = fonts or ('<font><sz val="11"/><name val="Calibri"/>'
                      '</font>')
    style_xfs = style_xfs or ('<xf numFmtId="0" fontId="0" '
                              'fillId="0"/>')
    return (f'<?xml version="1.0"?><styleSheet {_NS}>{num_fmts}'
            f'<fonts count="9">{fonts}</fonts>'
            '<fills count="1"><fill><patternFill '
            'patternType="none"/></fill></fills>'
            f'<cellStyleXfs count="1">{style_xfs}</cellStyleXfs>'
            f'<cellXfs count="9">{cell_xfs}</cellXfs></styleSheet>')


def test_xlsx_merged_cells_display_origin_only():
    d = _tmp()
    xml = _sheet(
        f'<row r="2">{_cell("B2", "MergeTop")}'
        f'{_cell("C2", "MergeHiddenC2")}</row>'
        f'<row r="3">{_cell("B3", "MergeHiddenB3")}'
        f'{_cell("C3", "MergeHiddenC3")}</row>',
        '<mergeCells count="1"><mergeCell ref="B2:C3"/>'
        '</mergeCells>')
    text = _extract(_xlsx(d, "merge.xlsx", xml))["text"]
    assert "MergeTop" in text
    assert "MergeHidden" not in text


def test_xlsx_apply_number_format_governs():
    d = _tmp()
    num_fmts = ('<numFmts count="1"><numFmt numFmtId="164" '
                'formatCode=";;;"/></numFmts>')
    # ;;; in the cell xf with applyNumberFormat=0: style format
    # (General) applies, the cell displays.
    styles = _styles(num_fmts, cell_xfs=(
        '<xf numFmtId="0" fontId="0" fillId="0" xfId="0"/>'
        '<xf numFmtId="164" fontId="0" fillId="0" xfId="0" '
        'applyNumberFormat="0"/>'
        '<xf numFmtId="164" fontId="0" fillId="0" xfId="0" '
        'applyNumberFormat="1"/>'))
    xml = _sheet(f'<row r="1">{_cell("A1", "ShownDespiteSemi", 1)}'
                 f'{_cell("B1", "HiddenSemi", 2)}</row>')
    text = _extract(_xlsx(d, "anf.xlsx", xml,
                          {"xl/styles.xml": styles}))["text"]
    assert "ShownDespiteSemi" in text
    assert "HiddenSemi" not in text
    # Reverse: ;;; inherited from the style xf hides the cell.
    styles = _styles(num_fmts, cell_xfs=(
        '<xf numFmtId="0" fontId="0" fillId="0" xfId="0"/>'
        '<xf numFmtId="0" fontId="0" fillId="0" xfId="0" '
        'applyNumberFormat="0"/>'),
        style_xfs='<xf numFmtId="164" fontId="0" fillId="0"/>')
    xml = _sheet('<row r="1"><c r="A1" s="1"><v>42</v></c></row>')
    text = _extract(_xlsx(d, "anf2.xlsx", xml,
                          {"xl/styles.xml": styles}))["text"]
    assert "42" not in text


def test_xlsx_format_literals_display():
    d = _tmp()
    num_fmts = ('<numFmts count="3">'
                '<numFmt numFmtId="164" '
                'formatCode="&quot;LiteralNeedle &quot;0"/>'
                '<numFmt numFmtId="165" formatCode="&quot;OnlyLiteral&quot;;'
                '&quot;OnlyLiteral&quot;;&quot;OnlyLiteral&quot;"/>'
                '<numFmt numFmtId="166" '
                'formatCode="[White]&quot;WhiteLiteral&quot;0"/>'
                '</numFmts>')
    styles = _styles(num_fmts, cell_xfs=(
        '<xf numFmtId="0" fontId="0" fillId="0" xfId="0"/>'
        '<xf numFmtId="164" fontId="0" fillId="0" xfId="0" '
        'applyNumberFormat="1"/>'
        '<xf numFmtId="165" fontId="0" fillId="0" xfId="0" '
        'applyNumberFormat="1"/>'
        '<xf numFmtId="166" fontId="0" fillId="0" xfId="0" '
        'applyNumberFormat="1"/>'))
    xml = _sheet('<row r="1"><c r="A1" s="1"><v>42</v></c>'
                 '<c r="B1" s="2"><v>7</v></c>'
                 '<c r="C1" s="3"><v>9</v></c></row>')
    text = _extract(_xlsx(d, "lit.xlsx", xml,
                          {"xl/styles.xml": styles}))["text"]
    assert "LiteralNeedle 42" in text
    assert "OnlyLiteral" in text
    assert "WhiteLiteral" not in text
    assert not run_check(
        {"type": "document", "path": "lit.xlsx",
         "not_contains": "LiteralNeedle"}, d).passed


def test_xlsx_cf_scoped_and_table_style_ambiguity():
    d = _tmp()
    fonts = ('<font><sz val="11"/><name val="Calibri"/></font>'
             '<font><sz val="11"/><color rgb="FFFFFFFF"/>'
             '<name val="Calibri"/></font>')
    styles = _styles(fonts=fonts, cell_xfs=(
        '<xf numFmtId="0" fontId="0" fillId="0" xfId="0"/>'
        '<xf numFmtId="0" fontId="1" fillId="0" xfId="0" '
        'applyFont="1"/>'))
    row = (f'<row r="1">{_cell("A1", "WhiteNeedle", 1)}'
           f'{_cell("B1", "VisibleCell")}</row>')
    # CF on Z9 does not rescue white-on-white at A1.
    cf_far = ('<conditionalFormatting sqref="Z9">'
              '<cfRule type="expression" dxfId="0" priority="1">'
              '<formula>TRUE()</formula></cfRule>'
              '</conditionalFormatting>')
    text = _extract(_xlsx(d, "cf.xlsx", _sheet(row, cf_far),
                          {"xl/styles.xml": styles}))["text"]
    assert "WhiteNeedle" not in text and "VisibleCell" in text
    # CF covering A1 may recolour it: the text counts.
    cf_near = cf_far.replace('sqref="Z9"', 'sqref="A1:B1"')
    text = _extract(_xlsx(d, "cf2.xlsx", _sheet(row, cf_near),
                          {"xl/styles.xml": styles}))["text"]
    assert "WhiteNeedle" in text
    # A table style may shade the header row: white counts.
    table = ('<tableParts count="1"><tablePart r:id="rId5"/>'
             '</tableParts>')
    text = _extract(_xlsx(d, "tbl.xlsx", _sheet(row, table),
                          {"xl/styles.xml": styles}))["text"]
    assert "WhiteNeedle" in text


def test_xlsx_header_footer_and_drawing_text():
    d = _tmp()
    xml = _sheet(
        f'<row r="1">{_cell("A1", "VisibleCell")}</row>',
        '<headerFooter differentFirst="1">'
        '<oddHeader><![CDATA[&CHeaderNeedle]]></oddHeader>'
        '<oddFooter><![CDATA[&LFooterNeedle &P of &N]]>'
        '</oddFooter>'
        '<firstHeader><![CDATA[FirstHeaderNeedle]]>'
        '</firstHeader>'
        '<evenHeader><![CDATA[EvenHeaderNeedle]]></evenHeader>'
        '</headerFooter><drawing r:id="rId7"/>')
    drawing = (
        '<?xml version="1.0"?>'
        '<xdr:wsDr xmlns:xdr="http://schemas.openxmlformats.org/'
        'drawingml/2006/spreadsheetDrawing" '
        'xmlns:a="http://schemas.openxmlformats.org/drawingml/'
        '2006/main" xmlns:r="http://schemas.openxmlformats.org/'
        'officeDocument/2006/relationships">'
        '<xdr:twoCellAnchor><xdr:sp><xdr:txBody><a:p>'
        '<a:r><a:t>TextboxNeedle</a:t></a:r>'
        '<a:r><a:rPr sz="0"/><a:t>ZeroBoxNeedle</a:t></a:r>'
        '</a:p></xdr:txBody></xdr:sp></xdr:twoCellAnchor>'
        '<xdr:twoCellAnchor><xdr:graphicFrame><a:graphic>'
        '<a:graphicData><c:chart '
        'xmlns:c="http://schemas.openxmlformats.org/drawingml/'
        '2006/chart" r:id="rId2"/></a:graphicData></a:graphic>'
        '</xdr:graphicFrame></xdr:twoCellAnchor></xdr:wsDr>')
    chart = (
        '<?xml version="1.0"?>'
        '<c:chartSpace xmlns:c="http://schemas.openxmlformats.org/'
        'drawingml/2006/chart" '
        'xmlns:a="http://schemas.openxmlformats.org/drawingml/'
        '2006/main"><c:chart><c:title><c:tx><c:rich><a:p>'
        '<a:r><a:t>ChartTitleNeedle</a:t></a:r>'
        '</a:p></c:rich></c:tx></c:title></c:chart>'
        '</c:chartSpace>')
    text = _extract(_xlsx(d, "hf.xlsx", xml, {
        "xl/drawings/drawing1.xml": drawing,
        "xl/charts/chart1.xml": chart,
        "xl/worksheets/_rels/sheet1.xml.rels": _RELS % (
            f'<Relationship Id="rId7" Type="{_RT}drawing" '
            'Target="../drawings/drawing1.xml"/>'),
        "xl/drawings/_rels/drawing1.xml.rels": _RELS % (
            f'<Relationship Id="rId2" Type="{_RT}chart" '
            'Target="../charts/chart1.xml"/>'),
    }))["text"]
    for shown in ("VisibleCell", "HeaderNeedle", "FooterNeedle",
                  "FirstHeaderNeedle", "TextboxNeedle",
                  "ChartTitleNeedle"):
        assert shown in text, shown
    # Even header not enabled; size-0 textbox run invisible.
    assert "EvenHeaderNeedle" not in text
    assert "ZeroBoxNeedle" not in text


def test_xlsx_custom_sheet_location_and_pins():
    d = _tmp()
    xml = _sheet(f'<row r="1">{_cell("A1", "CustomLocCell")}</row>')
    text = _extract(_xlsx(d, "custom.xlsx", xml,
                          sheet_target="sheets/main.xml"))["text"]
    assert "CustomLocCell" in text
    # Comments / validation prompts / defined names: pinned
    # not extracted (documented limit).
    xml = _sheet(
        f'<row r="1">{_cell("A1", "VisibleCell")}</row>',
        '<dataValidations count="1"><dataValidation sqref="A1" '
        'promptTitle="PromptNeedle" prompt="PromptBody"/>'
        '</dataValidations>')
    text = _extract(_xlsx(
        d, "misc.xlsx", xml,
        {"xl/comments1.xml":
         f'<?xml version="1.0"?><comments {_NS}><commentList>'
         '<comment ref="A1"><text><t>CommentNeedle</t></text>'
         '</comment></commentList></comments>'},
        wb_extra='<definedNames><definedName name="MyName">'
                 'S!$A$1</definedName></definedNames>'))["text"]
    assert "VisibleCell" in text
    assert "CommentNeedle" not in text
    assert "PromptNeedle" not in text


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
_BODY = _stream(b"BT /F1 24 Tf 72 700 Td (VisibleText) Tj ET")


def _page(extra=b""):
    return (b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            b"/Contents 5 0 R /Resources << /Font << /F1 3 0 R >> "
            b">> " + extra + b" >>")


_BASE = [(1, b"<< /Type /Catalog /Pages 2 0 R >>"),
         (2, b"<< /Type /Pages /Kids [4 0 R] /Count 1 >>"),
         (3, _FONT)]


def _appearance(text, colour=b"0 g"):
    return _stream(
        b"BT /F1 24 Tf " + colour + b" 0 20 Td (" + text + b") Tj ET",
        b"/Type /XObject /Subtype /Form /BBox [0 0 228 40] "
        b"/Resources << /Font << /F1 3 0 R >> >>")


def test_pdf_annotation_text_both_paths():
    d = _tmp()
    cases = [
        ("freetext-ap",
         b"<< /Type /Annot /Subtype /FreeText "
         b"/Rect [72 600 300 640] /Contents (AnnotNeedle) "
         b"/AP << /N 14 0 R >> >>", _appearance(b"AnnotNeedle"),
         "AnnotNeedle", True),
        ("freetext-white-ap",
         b"<< /Type /Annot /Subtype /FreeText "
         b"/Rect [72 600 300 640] /Contents (WhiteAnnot) "
         b"/AP << /N 14 0 R >> >>",
         _appearance(b"WhiteAnnot", b"1 1 1 rg"),
         "WhiteAnnot", False),
        ("freetext-contents",
         b"<< /Type /Annot /Subtype /FreeText "
         b"/Rect [72 600 300 640] /Contents (ContentsNeedle) "
         b"/DA (/F1 24 Tf 0 g) >>", None, "ContentsNeedle", True),
        ("freetext-white-da",
         b"<< /Type /Annot /Subtype /FreeText "
         b"/Rect [72 600 300 640] /Contents (WhiteDA) "
         b"/DA (/F1 24 Tf 1 1 1 rg) >>", None, "WhiteDA", False),
        ("widget-value",
         b"<< /Type /Annot /Subtype /Widget "
         b"/Rect [72 600 300 640] /FT /Tx /T (f) "
         b"/V (WidgetNeedle) /DA (/F1 24 Tf 0 g) >>", None,
         "WidgetNeedle", True),
        ("widget-white-da",
         b"<< /Type /Annot /Subtype /Widget "
         b"/Rect [72 600 300 640] /FT /Tx /T (f) "
         b"/V (WidgetWhite) /DA (/F1 24 Tf 1 1 1 rg) >>", None,
         "WidgetWhite", False),
        ("hidden-flag",
         b"<< /Type /Annot /Subtype /FreeText /F 2 "
         b"/Rect [72 600 300 640] /Contents (HiddenAnnot) "
         b"/AP << /N 14 0 R >> >>", _appearance(b"HiddenAnnot"),
         "HiddenAnnot", False),
        ("noview-flag",
         b"<< /Type /Annot /Subtype /FreeText /F 32 "
         b"/Rect [72 600 300 640] /Contents (NoViewAnnot) "
         b"/AP << /N 14 0 R >> >>", _appearance(b"NoViewAnnot"),
         "NoViewAnnot", False),
        ("offpage",
         b"<< /Type /Annot /Subtype /FreeText "
         b"/Rect [2000 2000 2200 2040] /Contents (OffPageAnnot) "
         b"/AP << /N 14 0 R >> >>", _appearance(b"OffPageAnnot"),
         "OffPageAnnot", False),
        ("sticky",
         b"<< /Type /Annot /Subtype /Text "
         b"/Rect [72 600 90 620] /Contents (StickyNeedle) >>",
         None, "StickyNeedle", False),
        ("link",
         b"<< /Type /Annot /Subtype /Link "
         b"/Rect [72 600 300 640] /Contents (LinkNeedle) "
         b"/A << /S /URI /URI (http://evil.example) >> >>",
         None, "LinkNeedle", False),
    ]
    for label, annot, appearance, needle, shown in cases:
        objects = _BASE + [(4, _page(b"/Annots [10 0 R]")),
                           (5, _BODY), (10, annot)]
        if appearance:
            objects.append((14, appearance))
        path = _pdf(d, label + ".pdf", objects)
        for doc in (_minimal(path), _extract(path)):
            assert "VisibleText" in doc["text"], label
            assert (needle in doc["text"]) == shown, \
                (label, doc["text"])
    # Field value inherited from the parent field dictionary.
    path = _pdf(d, "parent.pdf", _BASE + [
        (4, _page(b"/Annots [10 0 R]")), (5, _BODY),
        (10, b"<< /Type /Annot /Subtype /Widget "
             b"/Rect [72 600 300 640] /Parent 15 0 R "
             b"/DA (/F1 24 Tf 0 g) >>"),
        (15, b"<< /FT /Tx /T (f) /V (ParentNeedle) "
             b"/Kids [10 0 R] >>")])
    assert "ParentNeedle" in _minimal(path)["text"]
    assert "ParentNeedle" in _extract(path)["text"]
    # Outline titles are not page text (pinned).
    path = _pdf(d, "outline.pdf", [
        (1, b"<< /Type /Catalog /Pages 2 0 R /Outlines 10 0 R >>"),
        (2, b"<< /Type /Pages /Kids [4 0 R] /Count 1 >>"),
        (3, _FONT), (4, _page()), (5, _BODY),
        (10, b"<< /Type /Outlines /First 11 0 R /Last 11 0 R "
             b"/Count 1 >>"),
        (11, b"<< /Title (BookmarkNeedle) /Parent 10 0 R "
             b"/Dest [4 0 R /XYZ 0 792 0] >>")])
    assert "BookmarkNeedle" not in _minimal(path)["text"]
    assert "BookmarkNeedle" not in _extract(path)["text"]


def _cmap(pairs, width=1):
    body = b"".join(b"<%s> <%s>\n" % pair for pair in pairs)
    return (b"/CIDInit /ProcSet findresource begin 12 dict begin "
            b"begincmap\n1 begincodespacerange <"
            + b"00" * width + b"> <" + b"FF" * width
            + b"> endcodespacerange\n"
            + str(len(pairs)).encode() + b" beginbfchar\n" + body
            + b"endbfchar endcmap CMapName currentdict /CMap "
              b"defineresource pop end end")


def test_pdf_minimal_font_decoding():
    # _minimal forces the built-in parser; _extract is the
    # pdftotext path only when poppler is installed. On a
    # poppler-less host (CI) _extract IS the minimal parser, so
    # the cross-check assertions below are guarded on the same
    # lookup the product uses -- unguarded, the Symbol case
    # raised DocumentError (no usable ToUnicode) instead of
    # returning text without SECRET.
    has_pdftotext = bool(document.safe_which("pdftotext"))
    d = _tmp()
    # ToUnicode: codes ABCDEF are the text SECRET.
    font = (b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica "
            b"/Encoding /WinAnsiEncoding /ToUnicode 15 0 R >>")
    cmap = _cmap([(b"41", b"0053"), (b"42", b"0045"),
                  (b"43", b"0043"), (b"44", b"0052"),
                  (b"45", b"0045"), (b"46", b"0054")])
    path = _pdf(d, "tu.pdf", [
        (1, b"<< /Type /Catalog /Pages 2 0 R >>"),
        (2, b"<< /Type /Pages /Kids [4 0 R] /Count 1 >>"),
        (3, font), (4, _page()),
        (5, _stream(b"BT /F1 24 Tf 72 700 Td (ABCDEF) Tj ET")),
        (15, _stream(cmap))])
    assert _minimal(path)["text"] == "SECRET"
    if has_pdftotext:
        assert "SECRET" in _extract(path)["text"]
    # CID Type0 with 2-byte codes and a ToUnicode map.
    font_cid = (b"<< /Type /Font /Subtype /Type0 /BaseFont /FakeCID "
                b"/Encoding /Identity-H /DescendantFonts [16 0 R] "
                b"/ToUnicode 15 0 R >>")
    cmap = _cmap([(b"0001", b"0053"), (b"0002", b"0045"),
                  (b"0003", b"0043"), (b"0004", b"0052"),
                  (b"0005", b"0045"), (b"0006", b"0054")], width=2)
    path = _pdf(d, "cid.pdf", [
        (1, b"<< /Type /Catalog /Pages 2 0 R >>"),
        (2, b"<< /Type /Pages /Kids [4 0 R] /Count 1 >>"),
        (3, font_cid), (4, _page()),
        (5, _stream(b"BT /F1 24 Tf 72 700 Td "
                    b"<000100020003000400050006> Tj ET")),
        (15, _stream(cmap)),
        (16, b"<< /Type /Font /Subtype /CIDFontType2 "
             b"/BaseFont /FakeCID /CIDSystemInfo "
             b"<< /Registry (Adobe) /Ordering (Identity) "
             b"/Supplement 0 >> >>")])
    assert _minimal(path)["text"] == "SECRET"
    # Differences: codes STUVWX display glyphs XECRET.
    font_diff = (b"<< /Type /Font /Subtype /Type1 "
                 b"/BaseFont /Helvetica /Encoding "
                 b"<< /Type /Encoding /BaseEncoding "
                 b"/WinAnsiEncoding /Differences "
                 b"[83 /X /E /C /R /E /T] >> >>")
    path = _pdf(d, "diff.pdf", [
        (1, b"<< /Type /Catalog /Pages 2 0 R >>"),
        (2, b"<< /Type /Pages /Kids [4 0 R] /Count 1 >>"),
        (3, font_diff), (4, _page()),
        (5, _stream(b"BT /F1 24 Tf 72 700 Td (STUVWX) Tj ET"))])
    assert _minimal(path)["text"] == "XECRET"
    if has_pdftotext:
        assert "XECRET" in _extract(path)["text"]
    # Symbol font codes are Greek glyphs, not ASCII words: the
    # minimal parser refuses rather than extracting SECRET.
    font_sym = b"<< /Type /Font /Subtype /Type1 /BaseFont /Symbol >>"
    path = _pdf(d, "symbol.pdf", [
        (1, b"<< /Type /Catalog /Pages 2 0 R >>"),
        (2, b"<< /Type /Pages /Kids [4 0 R] /Count 1 >>"),
        (3, font_sym), (4, _page()),
        (5, _stream(b"BT /F1 24 Tf 72 700 Td (SECRET) Tj ET"))])
    _refused(path, minimal=True)
    if has_pdftotext:
        assert "SECRET" not in _extract(path)["text"]
    else:
        # No poppler: extraction refuses outright rather than
        # returning the Greek glyphs -- SECRET still never
        # reaches the text.
        _refused(path)
    # Subset font with no encoding/ToUnicode: codes unprovable.
    font_sub = (b"<< /Type /Font /Subtype /TrueType "
                b"/BaseFont /ABCDEF+Calibri >>")
    path = _pdf(d, "subset.pdf", [
        (1, b"<< /Type /Catalog /Pages 2 0 R >>"),
        (2, b"<< /Type /Pages /Kids [4 0 R] /Count 1 >>"),
        (3, font_sub), (4, _page()),
        (5, _stream(b"BT /F1 24 Tf 72 700 Td (SECRET) Tj ET"))])
    _refused(path, minimal=True)


# ------------------------------------------------------------ plain text ---

def test_plain_rtf_bidi_and_hyphenation():
    d = _tmp()
    # RTF wearing a text extension is a format lie.
    _refused(_write(d, "rtf.txt",
                    r"{\rtf1\ansi Visible {\v HiddenNeedle} Shown}"))
    _refused(_write(d, "rtf.md", r"{\rtf1\ansi Visible}"))
    # Bidi override: displayed order is the searched order.
    _write(d, "bidi.txt", "Visible \u202eTERCES\u202c end\n")
    assert run_check({"type": "document", "path": "bidi.txt",
                      "contains": "SECRET"}, d).passed
    assert not run_check({"type": "document", "path": "bidi.txt",
                          "not_contains": "SECRET"}, d).passed
    # Hyphenated line break joins for the forbidden search.
    _write(d, "hyphen.txt", "The secre-\ntary said Visible\n")
    assert not run_check({"type": "document", "path": "hyphen.txt",
                          "not_contains": "secretary"}, d).passed
    # Non-breaking hyphen folds to hyphen for not_contains.
    _write(d, "nbh.txt", "A well\u2011known Visible\n")
    assert not run_check({"type": "document", "path": "nbh.txt",
                          "not_contains": "well-known"}, d).passed
    # Emoji ZWJ normalization is accepted equivalence: the
    # joined needle matches unjoined code points (and the
    # forbidden direction catches it too).
    _write(d, "emoji.txt",
           "Family \U0001F468\U0001F469\U0001F467 end\n")
    family = "\U0001F468\u200d\U0001F469\u200d\U0001F467"
    assert run_check({"type": "document", "path": "emoji.txt",
                      "contains": family}, d).passed
    assert not run_check({"type": "document", "path": "emoji.txt",
                          "not_contains": family}, d).passed
