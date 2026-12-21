"""Document check adversarial round 7 (loop159).

Attacks proven before fixing:
- DOCX footnotes/endnotes referenced only from a displayed
  header/footer (or from another displayed note) were never
  extracted, so not_contains PASSed over them; a tracked-deleted
  paragraph mark merges its paragraph with the next in the
  final revision view, but extraction kept the newline, so a
  word split across the merged paragraphs escaped not_contains.
- PDF AcroForm generated field text was the raw /V: with
  NeedAppearances the minimal parser painted the stale
  appearance stream pdftotext regenerates away; a choice field
  extracted its export /V instead of the /Opt display strings
  (combo: selected only, list box: every option, multi-select
  /V arrays extracted nothing); a password field extracted the
  plain value the reader masks with asterisks; a pushbutton
  caption (/MK /CA) with no appearance was missing; the
  AcroForm-level /DA (white) was not inherited, so generated
  white-on-white field text counted on both paths; indirect
  /V and /Opt objects extracted nothing.
- Hyphenation breaks spelled U+2010/U+2011/U+2212, a soft
  hyphen at the break, NBSP/indent or a blank line after the
  hyphen, and a compound broken at its own hyphen
  ("well-\\nknown" vs the needle "well-known") all escaped the
  dehyphenated not_contains view.

Deliberate limits pinned: DOCX field instructions, bookmark
names, hyperlink targets/tooltips, and comments (resolved or
open) are not displayed text — field results are; XLSX formula
text and external-link caches are not extracted (cached cell
values are, print titles add nothing beyond the repeated row,
cells outside the print area still display on screen); PDF
embedded files and FileAttachment descriptions do not count,
optional-content /Usage and OpenAction SetOCGState follow
pdftotext (the default configuration decides), and a scanned
PDF proves page bounds only — contains/regex/min_length fail
and not_contains cannot be proven. A bare soft line break or
tab splitting a word is not the word.
"""
import os
import sys
import tempfile
import zipfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import showproof.document as document  # noqa: E402
from showproof.checks import run_check  # noqa: E402
from showproof.document import extract_document  # noqa: E402


def _tmp():
    return tempfile.mkdtemp(prefix="showproof-loop159-")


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


_W = ('xmlns:w="http://schemas.openxmlformats.org/'
      'wordprocessingml/2006/main" '
      'xmlns:r="http://schemas.openxmlformats.org/'
      'officeDocument/2006/relationships"')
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

def test_docx_notes_referenced_from_headers_and_notes():
    d = _tmp()
    hdr = (f'<?xml version="1.0"?><w:hdr {_W}><w:p>'
           '<w:r><w:t>HeaderShown</w:t></w:r>'
           '<w:r><w:footnoteReference w:id="2"/></w:r></w:p></w:hdr>')
    notes = (f'<?xml version="1.0"?><w:footnotes {_W}>'
             '<w:footnote w:id="2"><w:p>'
             '<w:r><w:t>HeaderFootnoteNeedle</w:t></w:r>'
             '<w:r><w:footnoteReference w:id="3"/></w:r></w:p>'
             '</w:footnote>'
             f'<w:footnote w:id="3">{_para("NestedNoteNeedle")}'
             '</w:footnote>'
             f'<w:footnote w:id="4">{_para("OrphanNoteNeedle")}'
             '</w:footnote></w:footnotes>')
    body = (_para("BodyShown")
            + '<w:sectPr><w:headerReference w:type="default" '
              'r:id="rId1"/></w:sectPr>')
    rels = _RELS % (
        f'<Relationship Id="rId1" Type="{_RT}header" '
        'Target="header1.xml"/>'
        f'<Relationship Id="rId2" Type="{_RT}footnotes" '
        'Target="footnotes.xml"/>')
    text = _extract(_docx(d, "fnh.docx", body, {
        "word/_rels/document.xml.rels": rels,
        "word/header1.xml": hdr,
        "word/footnotes.xml": notes}))["text"]
    assert "HeaderFootnoteNeedle" in text
    assert "NestedNoteNeedle" in text
    assert "OrphanNoteNeedle" not in text
    assert not run_check(
        {"type": "document", "path": "fnh.docx",
         "not_contains": "HeaderFootnoteNeedle"}, d).passed
    # Endnote referenced only from a footer.
    ftr = (f'<?xml version="1.0"?><w:ftr {_W}><w:p>'
           '<w:r><w:t>FooterShown</w:t></w:r>'
           '<w:r><w:endnoteReference w:id="2"/></w:r></w:p></w:ftr>')
    enotes = (f'<?xml version="1.0"?><w:endnotes {_W}>'
              f'<w:endnote w:id="2">{_para("FooterEndnoteNeedle")}'
              '</w:endnote></w:endnotes>')
    body = (_para("BodyShown")
            + '<w:sectPr><w:footerReference w:type="default" '
              'r:id="rId1"/></w:sectPr>')
    rels = _RELS % (
        f'<Relationship Id="rId1" Type="{_RT}footer" '
        'Target="footer1.xml"/>'
        f'<Relationship Id="rId2" Type="{_RT}endnotes" '
        'Target="endnotes.xml"/>')
    text = _extract(_docx(d, "enf.docx", body, {
        "word/_rels/document.xml.rels": rels,
        "word/footer1.xml": ftr,
        "word/endnotes.xml": enotes}))["text"]
    assert "FooterEndnoteNeedle" in text


def test_docx_deleted_paragraph_mark_merges():
    d = _tmp()
    body = ('<w:p><w:pPr><w:rPr>'
            '<w:del w:id="1" w:author="a" '
            'w:date="2026-01-01T00:00:00Z"/></w:rPr></w:pPr>'
            '<w:r><w:t>secre</w:t></w:r></w:p>'
            + _para("tary Shown"))
    path = _docx(d, "pmdel.docx", body)
    assert _extract(path)["text"] == "secretary Shown"
    assert not run_check(
        {"type": "document", "path": "pmdel.docx",
         "not_contains": "secretary"}, d).passed
    # An inserted paragraph mark splits in the final view.
    body = body.replace("<w:del ", "<w:ins ")
    assert _extract(_docx(d, "pmins.docx", body))["text"] == \
        "secre\ntary Shown"
    # A deleted mark at a table-cell boundary does not join
    # across cells.
    body = ('<w:tbl><w:tr><w:tc><w:p><w:pPr><w:rPr>'
            '<w:del w:id="1" w:author="a" '
            'w:date="2026-01-01T00:00:00Z"/></w:rPr></w:pPr>'
            '<w:r><w:t>secre</w:t></w:r></w:p></w:tc>'
            f'<w:tc>{_para("tary Shown")}</w:tc></w:tr></w:tbl>')
    text = _extract(_docx(d, "pmcell.docx", body))["text"]
    assert "secretary" not in text


def test_docx_fields_bookmarks_comments_pins():
    d = _tmp()
    body = (
        _para("BodyShown")
        # HYPERLINK field: instruction URL is not displayed,
        # the result is.
        + '<w:p><w:r><w:fldChar w:fldCharType="begin"/></w:r>'
          '<w:r><w:instrText xml:space="preserve"> HYPERLINK '
          '"http://x/SecretUrlNeedle" </w:instrText></w:r>'
          '<w:r><w:fldChar w:fldCharType="separate"/></w:r>'
          '<w:r><w:t>ClickShown</w:t></w:r>'
          '<w:r><w:fldChar w:fldCharType="end"/></w:r></w:p>'
        # PAGE field with no cached result displays no text yet.
        + '<w:p><w:r><w:fldChar w:fldCharType="begin"/></w:r>'
          '<w:r><w:instrText> PAGE </w:instrText></w:r>'
          '<w:r><w:fldChar w:fldCharType="end"/></w:r></w:p>'
        # Simple TOC field result counts.
        + '<w:p><w:fldSimple w:instr=" TOC \\o 1-3 ">'
          '<w:r><w:t>TocEntryShown</w:t></w:r></w:fldSimple></w:p>'
        # Bookmark name is not displayed; anchored text is.
        + '<w:p><w:bookmarkStart w:id="1" w:name="SecretBookmark"/>'
          '<w:r><w:t>AnchoredShown</w:t></w:r>'
          '<w:bookmarkEnd w:id="1"/></w:p>'
        # Hyperlink tooltip/anchor are not displayed text.
        + '<w:p><w:hyperlink w:anchor="SecretAnchor" '
          'w:tooltip="TooltipNeedle">'
          '<w:r><w:t>LinkShown</w:t></w:r></w:hyperlink></w:p>'
        # Comment range text is body text; the comment is not.
        + '<w:p><w:commentRangeStart w:id="1"/>'
          '<w:r><w:t>CommentedShown</w:t></w:r>'
          '<w:commentRangeEnd w:id="1"/>'
          '<w:r><w:commentReference w:id="1"/></w:r></w:p>'
        # Inserted/moved-to revisions display in the final view.
        + '<w:p><w:ins w:id="2" w:author="a" '
          'w:date="2026-01-01T00:00:00Z">'
          '<w:r><w:t>InsertedShown</w:t></w:r></w:ins></w:p>')
    comments = (f'<?xml version="1.0"?><w:comments {_W}>'
                f'<w:comment w:id="1">{_para("CommentNeedle")}'
                '</w:comment></w:comments>')
    rels = _RELS % (f'<Relationship Id="rId3" Type="{_RT}comments" '
                    'Target="comments.xml"/>')
    text = _extract(_docx(d, "fields.docx", body, {
        "word/_rels/document.xml.rels": rels,
        "word/comments.xml": comments}))["text"]
    for shown in ("ClickShown", "TocEntryShown", "AnchoredShown",
                  "LinkShown", "CommentedShown", "InsertedShown"):
        assert shown in text, shown
    for hidden in ("SecretUrlNeedle", "SecretBookmark",
                   "SecretAnchor", "TooltipNeedle", "CommentNeedle"):
        assert hidden not in text, hidden


# ----------------------------------------------------------------- XLSX ---

_NS = ('xmlns="http://schemas.openxmlformats.org/spreadsheetml/'
       '2006/main" xmlns:r="http://schemas.openxmlformats.org/'
       'officeDocument/2006/relationships"')


def _xlsx(directory, name, rows, extra=None, wb_extra="",
          wb_rels_extra=""):
    path = os.path.join(directory, name)
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("xl/workbook.xml",
                    f'<?xml version="1.0"?><workbook {_NS}><sheets>'
                    '<sheet name="S" sheetId="1" r:id="rId1"/>'
                    f'</sheets>{wb_extra}</workbook>')
        zf.writestr("xl/_rels/workbook.xml.rels", _RELS % (
            f'<Relationship Id="rId1" Type="{_RT}worksheet" '
            'Target="worksheets/sheet1.xml"/>' + wb_rels_extra))
        zf.writestr("xl/worksheets/sheet1.xml",
                    f'<?xml version="1.0"?><worksheet {_NS}>'
                    f'<sheetData>{rows}</sheetData></worksheet>')
        for part, data in (extra or {}).items():
            zf.writestr(part, data)
    return path


def _cell(ref, text):
    return (f'<c r="{ref}" t="inlineStr"><is><t>{text}</t>'
            '</is></c>')


def test_xlsx_formula_external_and_print_pins():
    d = _tmp()
    # Cached formula value counts; formula text does not.
    rows = (f'<row r="1">{_cell("A1", "Visible")}'
            '<c r="B1" t="str"><f>CONCAT("SecretFormula",A1)</f>'
            '<v>CachedShown</v></c></row>')
    text = _extract(_xlsx(d, "f.xlsx", rows))["text"]
    assert "CachedShown" in text
    assert "SecretFormula" not in text
    # External-link cache is not cell text; the referencing
    # cell's cached value is.
    ext = (f'<?xml version="1.0"?><externalLink {_NS}>'
           '<externalBook r:id="rId9"><sheetNames>'
           '<sheetName val="ExtSheet"/></sheetNames>'
           '<sheetDataSet><sheetData sheetId="0"><row r="1">'
           '<cell r="A1" t="str"><v>ExternalNeedle</v></cell>'
           '</row></sheetData></sheetDataSet>'
           '</externalBook></externalLink>')
    rows = (f'<row r="1">{_cell("A1", "Visible")}'
            '<c r="B1" t="str"><f>[1]ExtSheet!A1</f>'
            '<v>ExternalCached</v></c></row>')
    text = _extract(_xlsx(
        d, "ext.xlsx", rows,
        {"xl/externalLinks/externalLink1.xml": ext},
        wb_extra='<externalReferences>'
                 '<externalReference r:id="rId5"/>'
                 '</externalReferences>',
        wb_rels_extra=f'<Relationship Id="rId5" '
                      f'Type="{_RT}externalLink" '
                      'Target="externalLinks/externalLink1.xml"/>')
        )["text"]
    assert "ExternalCached" in text
    assert "ExternalNeedle" not in text
    # Print titles repeat the row (already extracted once); a
    # hidden title row does not print; cells outside the print
    # area still display on screen.
    titles = ('<definedNames><definedName '
              'name="_xlnm.Print_Titles" localSheetId="0">'
              'S!$1:$1</definedName></definedNames>')
    rows = (f'<row r="1">{_cell("A1", "PrintTitleShown")}</row>'
            f'<row r="2">{_cell("A2", "Visible")}</row>')
    text = _extract(_xlsx(d, "pt.xlsx", rows,
                          wb_extra=titles))["text"]
    assert text.count("PrintTitleShown") == 1
    rows = (f'<row r="1" hidden="1">'
            f'{_cell("A1", "PrintTitleNeedle")}</row>'
            f'<row r="2">{_cell("A2", "Visible")}</row>')
    text = _extract(_xlsx(d, "pt2.xlsx", rows,
                          wb_extra=titles))["text"]
    assert "PrintTitleNeedle" not in text
    rows = (f'<row r="1">{_cell("A1", "Visible")}'
            f'{_cell("Z9", "OutsidePrintArea")}</row>')
    text = _extract(_xlsx(
        d, "pa.xlsx", rows,
        wb_extra='<definedNames><definedName '
                 'name="_xlnm.Print_Area" localSheetId="0">'
                 'S!$A$1</definedName></definedNames>'))["text"]
    assert "OutsidePrintArea" in text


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
            b"/Properties << /oc1 20 0 R /oc2 21 0 R >> >> "
            + extra + b" >>")


def _appearance(text):
    return _stream(
        b"BT /F1 24 Tf 0 g 0 20 Td (" + text + b") Tj ET",
        b"/Type /XObject /Subtype /Form /BBox [0 0 228 40] "
        b"/Resources << /Font << /F1 3 0 R >> >>")


def _field_pdf(directory, label, catalog_extra, annot, extra=()):
    return _pdf(directory, label + ".pdf", [
        (1, b"<< /Type /Catalog /Pages 2 0 R "
            + catalog_extra + b" >>"),
        (2, b"<< /Type /Pages /Kids [4 0 R] /Count 1 >>"),
        (3, _FONT), (4, _page(b"/Annots [10 0 R]")), (5, _BODY),
        (10, annot), (14, _appearance(b"AppearanceShown"))]
        + list(extra))


def _both_texts(path):
    return _minimal(path)["text"], _extract(path)["text"]


def test_pdf_acroform_generated_field_text():
    d = _tmp()
    widget = (b"<< /Type /Annot /Subtype /Widget "
              b"/Rect [72 600 300 640] /FT /Tx /T (f) "
              b"/V (ValueNeedle) /DA (/F1 24 Tf 0 g) "
              b"/AP << /N 14 0 R >> >>")
    # NeedAppearances: the reader regenerates from /V; the
    # stale appearance stream is not displayed (either path).
    for catalog in (
            b"/AcroForm << /Fields [10 0 R] "
            b"/NeedAppearances true >>",
            b"/AcroForm 30 0 R"):
        extra = [(30, b"<< /Fields [10 0 R] "
                      b"/NeedAppearances true >>")] \
            if b"30 0 R" in catalog else []
        path = _field_pdf(d, "needapp", catalog, widget, extra)
        for text in _both_texts(path):
            assert "ValueNeedle" in text
            assert "AppearanceShown" not in text
    # Without it, the appearance stream is what displays.
    path = _field_pdf(
        d, "needapp-off",
        b"/AcroForm << /Fields [10 0 R] "
        b"/NeedAppearances false >>", widget)
    for text in _both_texts(path):
        assert "AppearanceShown" in text
        assert "ValueNeedle" not in text
    # Choice fields paint /Opt display strings, not export /V:
    # combo box the selected one, list box every option.
    combo = (b"<< /Type /Annot /Subtype /Widget "
             b"/Rect [72 600 300 640] /FT /Ch /Ff 131072 /T (f) "
             b"/V (E1) /Opt [[(E1) (DispOne)] [(E2) (DispTwo)]] "
             b"/DA (/F1 24 Tf 0 g) >>")
    path = _field_pdf(d, "combo",
                      b"/AcroForm << /Fields [10 0 R] >>", combo)
    for text in _both_texts(path):
        assert "DispOne" in text
        assert "DispTwo" not in text and "E1" not in text
    listbox = combo.replace(b"/Ff 131072", b"/Ff 2097152") \
        .replace(b"/V (E1)", b"/V [(E1) (E2)]")
    path = _field_pdf(d, "listbox",
                      b"/AcroForm << /Fields [10 0 R] >>", listbox)
    for text in _both_texts(path):
        assert "DispOne" in text and "DispTwo" in text
    # Password fields paint asterisks, never the value (also
    # inherited from the parent field, and under
    # NeedAppearances with a stale appearance).
    password = (b"<< /Type /Annot /Subtype /Widget "
                b"/Rect [72 600 300 640] /FT /Tx /Ff 8192 /T (f) "
                b"/V (PasswordNeedle) /DA (/F1 24 Tf 0 g) >>")
    path = _field_pdf(d, "password",
                      b"/AcroForm << /Fields [10 0 R] >>", password)
    for text in _both_texts(path):
        assert "PasswordNeedle" not in text
        assert "*" * len("PasswordNeedle") in text
    path = _field_pdf(
        d, "password-parent", b"/AcroForm << /Fields [15 0 R] >>",
        b"<< /Type /Annot /Subtype /Widget "
        b"/Rect [72 600 300 640] /Parent 15 0 R >>",
        [(15, b"<< /FT /Tx /Ff 8192 /T (f) /V (PasswordNeedle) "
              b"/DA (/F1 24 Tf 0 g) /Kids [10 0 R] >>")])
    for text in _both_texts(path):
        assert "PasswordNeedle" not in text
    # Pushbutton caption with no appearance, and regenerated
    # under NeedAppearances instead of the stale stream.
    button = (b"<< /Type /Annot /Subtype /Widget "
              b"/Rect [72 600 300 640] /FT /Btn /Ff 65536 /T (f) "
              b"/MK << /CA (CaptionNeedle) >> "
              b"/DA (/F1 24 Tf 0 g) >>")
    path = _field_pdf(d, "button",
                      b"/AcroForm << /Fields [10 0 R] >>", button)
    for text in _both_texts(path):
        assert "CaptionNeedle" in text
    path = _field_pdf(
        d, "button-needapp",
        b"/AcroForm << /Fields [10 0 R] /NeedAppearances true >>",
        button.replace(b"/DA (/F1 24 Tf 0 g)",
                       b"/DA (/F1 24 Tf 0 g) /AP << /N 14 0 R >>"))
    for text in _both_texts(path):
        assert "CaptionNeedle" in text
        assert "AppearanceShown" not in text
    # AcroForm-level /DA is inherited: white generated text is
    # invisible on both paths.
    white = (b"<< /Type /Annot /Subtype /Widget "
             b"/Rect [72 600 300 640] /FT /Tx /T (f) "
             b"/V (WhiteNeedle) >>")
    path = _field_pdf(
        d, "acro-da",
        b"/AcroForm << /Fields [10 0 R] "
        b"/DA (/F1 24 Tf 1 1 1 rg) >>", white)
    for text in _both_texts(path):
        assert "WhiteNeedle" not in text
        assert "VisibleText" in text
    # Indirect /V and /Opt objects resolve.
    indirect = (b"<< /Type /Annot /Subtype /Widget "
                b"/Rect [72 600 300 640] /FT /Tx /T (f) "
                b"/V 30 0 R /DA (/F1 24 Tf 0 g) >>")
    path = _field_pdf(d, "v-indirect",
                      b"/AcroForm << /Fields [10 0 R] >>",
                      indirect, [(30, b"(IndirectNeedle)")])
    for text in _both_texts(path):
        assert "IndirectNeedle" in text
    opt_indirect = combo.replace(
        b"/Opt [[(E1) (DispOne)] [(E2) (DispTwo)]]",
        b"/Opt 30 0 R")
    path = _field_pdf(d, "opt-indirect",
                      b"/AcroForm << /Fields [10 0 R] >>",
                      opt_indirect,
                      [(30, b"[[(E1) (DispOne)] [(E2) (DispTwo)]]")])
    for text in _both_texts(path):
        assert "DispOne" in text


def test_pdf_layers_embedded_and_scanned_pins():
    d = _tmp()
    content = (b"BT /F1 24 Tf 72 700 Td (VisibleText) Tj ET "
               b"/OC /oc1 BDC BT /F1 24 Tf 72 650 Td "
               b"(LayerOneText) Tj ET EMC "
               b"/OC /oc2 BDC BT /F1 24 Tf 72 600 Td "
               b"(LayerTwoText) Tj ET EMC")
    ocgs = [(20, b"<< /Type /OCG /Name (Layer1) /Usage "
                 b"<< /View << /ViewState /OFF >> "
                 b"/Print << /PrintState /ON >> >> >>"),
            (21, b"<< /Type /OCG /Name (Layer2) /Usage "
                 b"<< /View << /ViewState /ON >> "
                 b"/Print << /PrintState /OFF >> >> >>")]

    def layered(label, catalog_extra):
        return _pdf(d, label + ".pdf", [
            (1, b"<< /Type /Catalog /Pages 2 0 R "
                + catalog_extra + b" >>"),
            (2, b"<< /Type /Pages /Kids [4 0 R] /Count 1 >>"),
            (3, _FONT), (4, _page()), (5, _stream(content))]
            + ocgs)

    # /Usage + /AS follow pdftotext: the default configuration
    # decides, so BaseState /ON shows both layers on both paths.
    path = layered(
        "oc-usage",
        b"/OCProperties << /OCGs [20 0 R 21 0 R] /D "
        b"<< /BaseState /ON /AS [<< /Event /View "
        b"/Category [/View] /OCGs [20 0 R 21 0 R] >>] >> >>")
    for text in _both_texts(path):
        assert "LayerOneText" in text and "LayerTwoText" in text
    # OpenAction SetOCGState is not applied by pdftotext either;
    # BaseState /OFF keeps both layers off on both paths.
    path = layered(
        "oc-openaction",
        b"/OCProperties << /OCGs [20 0 R 21 0 R] /D "
        b"<< /BaseState /OFF >> >> /OpenAction "
        b"<< /S /SetOCGState /State [/ON 20 0 R] >>")
    for text in _both_texts(path):
        assert "LayerOneText" not in text
        assert "VisibleText" in text
    # Embedded files and attachment descriptions are not page
    # text; the attachment icon appearance is.
    path = _pdf(d, "embedded.pdf", [
        (1, b"<< /Type /Catalog /Pages 2 0 R /Names "
            b"<< /EmbeddedFiles << /Names [(secret.txt) 15 0 R] "
            b">> >> >>"),
        (2, b"<< /Type /Pages /Kids [4 0 R] /Count 1 >>"),
        (3, _FONT), (4, _page(b"/Annots [10 0 R]")), (5, _BODY),
        (10, b"<< /Type /Annot /Subtype /FileAttachment "
             b"/Rect [72 600 90 620] "
             b"/Contents (AttachDescNeedle) /FS 15 0 R "
             b"/AP << /N 14 0 R >> >>"),
        (14, _appearance(b"IconShown")),
        (15, b"<< /Type /Filespec /F (secret.txt) "
             b"/Desc (EmbeddedDescNeedle) "
             b"/EF << /F 16 0 R >> >>"),
        (16, _stream(b"EmbeddedContentNeedle",
                     b"/Type /EmbeddedFile"))])
    assert "IconShown" in _minimal(path)["text"]
    for text in _both_texts(path):
        for hidden in ("AttachDescNeedle", "EmbeddedDescNeedle",
                       "EmbeddedContentNeedle"):
            assert hidden not in text, hidden
    # Scanned-image PDF: page bounds only, honestly.
    image = _stream(
        b"\xff\x00\x00\x00\xff\x00\x00\x00\xff",
        b"/Type /XObject /Subtype /Image /Width 3 /Height 1 "
        b"/ColorSpace /DeviceRGB /BitsPerComponent 8")
    _pdf(d, "scanned.pdf", [
        (1, b"<< /Type /Catalog /Pages 2 0 R >>"),
        (2, b"<< /Type /Pages /Kids [4 0 R] /Count 1 >>"),
        (3, _FONT),
        (4, b"<< /Type /Page /Parent 2 0 R "
            b"/MediaBox [0 0 612 792] /Contents 5 0 R "
            b"/Resources << /XObject << /Im1 6 0 R >> >> >>"),
        (5, _stream(b"q 612 0 0 792 0 0 cm /Im1 Do Q")),
        (6, image)])
    assert run_check({"type": "document", "path": "scanned.pdf",
                      "min_pages": 1, "max_pages": 1}, d).passed
    for check in ({"contains": "Secret"},
                  {"not_contains": "Secret"},
                  {"regex": "Secret"}, {"min_length": 1},
                  {"min_pages": 2}):
        assert not run_check(
            {"type": "document", "path": "scanned.pdf", **check},
            d).passed, check


# ------------------------------------------------------------ plain text ---

def test_hyphenation_break_variants():
    d = _tmp()
    variants = [
        "secre\u2010\ntary",   # U+2010 hyphen
        "secre\u2011\ntary",   # non-breaking hyphen
        "secre\u2212\ntary",   # minus sign
        "secre\u00ad\ntary",   # soft hyphen at the break
        "secre-\n\ntary",      # blank line (page break)
        "secre-\u00a0\ntary",  # NBSP before the break
        "secre-\n\u00a0 tary",  # NBSP indent after it
    ]
    for index, broken in enumerate(variants):
        name = f"hyph{index}.txt"
        _write(d, name, f"The {broken} said Visible\n")
        assert not run_check(
            {"type": "document", "path": name,
             "not_contains": "secretary"}, d).passed, broken
    # Soft hyphen at the break is one word for contains too.
    _write(d, "soft.txt", "The secre\u00ad\ntary said Visible\n")
    assert run_check({"type": "document", "path": "soft.txt",
                      "contains": "secretary"}, d).passed
    # A compound broken at its own hyphen matches both the
    # hyphenated and the joined needle.
    _write(d, "compound.txt", "A well-\nknown Visible\n")
    for needle in ("well-known", "wellknown"):
        assert not run_check(
            {"type": "document", "path": "compound.txt",
             "not_contains": needle}, d).passed, needle
    # A bare soft line break or tab splitting a word is not
    # the word (pinned): fragments on separate lines.
    body = ('<w:p><w:r><w:t>secre</w:t><w:br/>'
            '<w:t>tary Shown</w:t></w:r></w:p>')
    _docx(d, "softbreak.docx", body)
    assert run_check(
        {"type": "document", "path": "softbreak.docx",
         "not_contains": "secretary"}, d).passed
    assert not run_check(
        {"type": "document", "path": "softbreak.docx",
         "contains": "secretary"}, d).passed
