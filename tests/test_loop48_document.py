"""Document check adversarial round 3 (loop48).

Attacks proven before fixing:
- PDF optional-content layers turned OFF in the default
  configuration counted as page text in the minimal parser
  (pdftotext drops them), and graphics state set inside an
  off layer (clip, white colour) leaked past EMC and hid
  later visible text in both parsers.
- PDF text covered by a later opaque image, polygon fill,
  extended shading, or a form-XObject rectangle counted;
  a long needle's proof box extending past the page edge
  also defeated every on-page cover proof.
- DOCX first-page headers without w:titlePg and even-page
  headers without w:evenAndOddHeaders counted though Word
  never displays them; a footnote referenced only from a
  deleted revision counted.
- A UTF-16 DOCX part smuggled a DOCTYPE past the ASCII byte
  check and expat expanded its entities into the text.
- XLSX [White] number-format colour, zero-width columns /
  zero-height rows (customWidth/customHeight, no hidden
  flag) counted; boolean cells extracted as 1/0 instead of
  TRUE/FALSE and an error cell could carry arbitrary text.
- A PDF wearing a .txt extension matched needles in its raw
  content-stream operators.
"""
import os
import shutil
import sys
import tempfile
import zipfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import showproof.document as document  # noqa: E402
from showproof.checks import run_check  # noqa: E402
from showproof.document import DocumentError, extract_document  # noqa: E402


def _tmp():
    return tempfile.mkdtemp(prefix="showproof-loop48-")


def _write(directory, name, data):
    path = os.path.join(directory, name)
    with open(path, "wb" if isinstance(data, bytes) else "w") as fh:
        fh.write(data)
    return path


def _minimal_text(path):
    original = document.safe_which
    document.safe_which = lambda _name: None
    try:
        return extract_document(path)["text"]
    finally:
        document.safe_which = original


# ------------------------------------------------------------------ PDF ---

def _stream(data, extra=b""):
    return (b"<< /Length " + str(len(data)).encode() + extra
            + b" >>\nstream\n" + data + b"\nendstream")


def _pdf(directory, name, content, catalog_extra=b"",
         resources=b"<< /Font << /F1 3 0 R >> >>", extra_objs=(),
         page_extra=b""):
    objects = [
        (1, b"<< /Type /Catalog /Pages 2 0 R " + catalog_extra + b" >>"),
        (2, b"<< /Type /Pages /Kids [4 0 R] /Count 1 >>"),
        (3, b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica "
            b"/Encoding /WinAnsiEncoding >>"),
        (4, b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            b"/Contents 5 0 R /Resources " + resources + b" "
            + page_extra + b" >>"),
        (5, _stream(content)),
    ] + list(extra_objs)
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


_SHOWN = b"BT /F1 24 Tf 72 650 Td (VisibleText) Tj ET"
_OCG = (6, b"<< /Type /OCG /Name (Layer1) >>")
_OC_RES = (b"<< /Font << /F1 3 0 R >> "
           b"/Properties << /oc1 6 0 R >> >>")


def _oc_pdf(directory, name, content, config):
    return _pdf(
        directory, name, content,
        catalog_extra=(b"/OCProperties << /OCGs [6 0 R] /D << "
                       + config + b" >> >>"),
        resources=_OC_RES, extra_objs=[_OCG])


def test_pdf_ocg_off_layer_not_counted():
    d = _tmp()
    content = (b"/OC /oc1 BDC BT /F1 24 Tf 72 720 Td "
               b"(OcgOffNeedle) Tj ET EMC " + _SHOWN)
    path = _oc_pdf(d, "off.pdf", content,
                   b"/BaseState /ON /OFF [6 0 R]")
    assert "OcgOffNeedle" not in _minimal_text(path)
    assert "OcgOffNeedle" not in extract_document(path)["text"]
    assert "VisibleText" in _minimal_text(path)
    # BaseState OFF with no ON list is off too.
    path = _oc_pdf(d, "baseoff.pdf", content, b"/BaseState /OFF")
    assert "OcgOffNeedle" not in _minimal_text(path)
    # The same layer ON counts.
    path = _oc_pdf(d, "on.pdf", content, b"/BaseState /ON")
    assert "OcgOffNeedle" in _minimal_text(path)
    path = _oc_pdf(d, "baseoff-on.pdf", content,
                   b"/BaseState /OFF /ON [6 0 R]")
    assert "OcgOffNeedle" in _minimal_text(path)


def test_pdf_ocmd_policies():
    d = _tmp()
    # AnyOff with the group off is visible by definition.
    content = (b"/OC << /Type /OCMD /OCGs [6 0 R] /P /AnyOff >> BDC "
               b"BT /F1 24 Tf 72 720 Td (OcmdNeedle) Tj ET EMC "
               + _SHOWN)
    path = _oc_pdf(d, "anyoff.pdf", content,
                   b"/BaseState /ON /OFF [6 0 R]")
    assert "OcmdNeedle" in _minimal_text(path)
    # AllOn with the group off is hidden; so is a VE negation of
    # an on group.
    content = (b"/OC << /Type /OCMD /OCGs [6 0 R] /P /AllOn >> BDC "
               b"BT /F1 24 Tf 72 720 Td (OcmdNeedle) Tj ET EMC "
               + _SHOWN)
    path = _oc_pdf(d, "allon.pdf", content,
                   b"/BaseState /ON /OFF [6 0 R]")
    assert "OcmdNeedle" not in _minimal_text(path)
    content = (b"/OC << /Type /OCMD /VE [/Not 6 0 R] >> BDC "
               b"BT /F1 24 Tf 72 720 Td (OcmdNeedle) Tj ET EMC "
               + _SHOWN)
    path = _oc_pdf(d, "ve.pdf", content, b"/BaseState /ON")
    assert "OcmdNeedle" not in _minimal_text(path)


def test_pdf_ocg_off_form_and_state_leak():
    d = _tmp()
    form = _stream(
        b"BT /F1 24 Tf 72 720 Td (FormOcgNeedle) Tj ET",
        b" /Type /XObject /Subtype /Form /BBox [0 0 612 792] "
        b"/Resources << /Font << /F1 3 0 R >> >> /OC 6 0 R")
    path = _pdf(
        d, "form.pdf", b"/Fm1 Do " + _SHOWN,
        catalog_extra=(b"/OCProperties << /OCGs [6 0 R] /D "
                       b"<< /BaseState /ON /OFF [6 0 R] >> >>"),
        resources=(b"<< /Font << /F1 3 0 R >> "
                   b"/XObject << /Fm1 7 0 R >> >>"),
        extra_objs=[_OCG, (7, form)])
    assert "FormOcgNeedle" not in _minimal_text(path)
    # A clip / white colour set inside an off layer must not
    # hide the visible text after EMC (it did: the scan applied
    # the state and the cross-check removed the visible text
    # from pdftotext output).
    for label, inside in (("clip", b"0 0 10 10 re W n"),
                          ("color", b"1 1 1 rg")):
        content = (b"/OC /oc1 BDC " + inside + b" EMC "
                   b"BT /F1 24 Tf 72 720 Td (AfterNeedle) Tj ET")
        path = _oc_pdf(d, label + ".pdf", content,
                       b"/BaseState /ON /OFF [6 0 R]")
        assert "AfterNeedle" in _minimal_text(path), label
        assert "AfterNeedle" in extract_document(path)["text"], label


def test_pdf_image_cover():
    d = _tmp()
    img = _stream(b"\xff\x00\x00",
                  b" /Type /XObject /Subtype /Image /Width 1 "
                  b"/Height 1 /ColorSpace /DeviceRGB "
                  b"/BitsPerComponent 8")
    res = (b"<< /Font << /F1 3 0 R >> "
           b"/XObject << /Im1 6 0 R >> >>")
    content = (b"BT /F1 24 Tf 72 720 Td (ImageCoverNeedle) Tj ET "
               b"q 612 0 0 80 0 690 cm /Im1 Do Q " + _SHOWN)
    path = _pdf(d, "img.pdf", content, resources=res,
                extra_objs=[(6, img)])
    assert "ImageCoverNeedle" not in _minimal_text(path)
    assert "ImageCoverNeedle" not in extract_document(path)["text"]
    # Partial cover proves nothing.
    content = (b"BT /F1 24 Tf 72 720 Td (ImageCoverNeedle) Tj ET "
               b"q 100 0 0 80 0 690 cm /Im1 Do Q " + _SHOWN)
    path = _pdf(d, "img-part.pdf", content, resources=res,
                extra_objs=[(6, img)])
    assert "ImageCoverNeedle" in _minimal_text(path)
    # A masked image may be mostly transparent: counts.
    masked = _stream(b"\xff\x00\x00",
                     b" /Type /XObject /Subtype /Image /Width 1 "
                     b"/Height 1 /ColorSpace /DeviceRGB "
                     b"/BitsPerComponent 8 /SMask 6 0 R")
    content = (b"BT /F1 24 Tf 72 720 Td (ImageCoverNeedle) Tj ET "
               b"q 612 0 0 80 0 690 cm /Im1 Do Q " + _SHOWN)
    path = _pdf(d, "img-mask.pdf", content, resources=res,
                extra_objs=[(6, masked)])
    assert "ImageCoverNeedle" in _minimal_text(path)


def test_pdf_polygon_and_shading_cover():
    d = _tmp()
    content = (b"BT /F1 24 Tf 72 720 Td (PolyCoverNeedle) Tj ET "
               b"1 0 0 rg 0 680 m 612 680 l 612 792 l 306 820 l "
               b"0 792 l h f " + _SHOWN)
    path = _pdf(d, "poly.pdf", content)
    assert "PolyCoverNeedle" not in _minimal_text(path)
    assert "PolyCoverNeedle" not in extract_document(path)["text"]
    # Even-odd fill of the same polygon proves nothing here.
    path = _pdf(d, "poly-eo.pdf", content.replace(b"h f", b"h f*"))
    assert "PolyCoverNeedle" in _minimal_text(path)

    res = (b"<< /Font << /F1 3 0 R >> "
           b"/Shading << /Sh1 6 0 R >> >>")
    content = (b"BT /F1 24 Tf 72 720 Td (ShadeCoverNeedle) Tj ET "
               b"q 0 680 612 112 re W n /Sh1 sh Q " + _SHOWN)
    shading = (b"<< /ShadingType 2 /ColorSpace /DeviceRGB "
               b"/Coords [0 680 612 792] /Function "
               b"<< /FunctionType 2 /Domain [0 1] /C0 [1 0 0] "
               b"/C1 [1 0 0] /N 1 >> /Extend [true true] >>")
    path = _pdf(d, "shade.pdf", content, resources=res,
                extra_objs=[(6, shading)])
    assert "ShadeCoverNeedle" not in _minimal_text(path)
    assert "ShadeCoverNeedle" not in extract_document(path)["text"]
    # Without Extend the shading band may leave text uncovered.
    path = _pdf(d, "shade-noext.pdf", content, resources=res,
                extra_objs=[(6, shading.replace(
                    b" /Extend [true true]", b""))])
    assert "ShadeCoverNeedle" in _minimal_text(path)


def test_pdf_form_rect_cover_long_needle():
    d = _tmp()
    # The needle's 2em/char proof box extends past the page;
    # the on-page part is what a cover must hide.
    form = _stream(b"1 0 0 rg 0 680 612 112 re f",
                   b" /Type /XObject /Subtype /Form "
                   b"/BBox [0 0 612 792]")
    content = (b"BT /F1 24 Tf 72 720 Td "
               b"(FormRectCoverNeedleLong) Tj ET /Fm1 Do " + _SHOWN)
    path = _pdf(d, "formcover.pdf", content,
                resources=(b"<< /Font << /F1 3 0 R >> "
                           b"/XObject << /Fm1 6 0 R >> >>"),
                extra_objs=[(6, form)])
    assert "FormRectCoverNeedleLong" not in _minimal_text(path)
    assert "FormRectCoverNeedleLong" not in \
        extract_document(path)["text"]


def test_pdf_annotation_visibility_sound():
    # pdftotext already respects annotation hidden/no-view flags
    # and only prints FreeText/widget text; sticky-note and
    # markup Contents never count. (Minimal parser undercounts
    # visible annotation text — a false FAIL, never a fake PASS
    # for contains; noted, not changed here.)
    if not shutil.which("pdftotext"):
        return
    d = _tmp()
    for label, annot, needle in (
            ("hidden", b"<< /Type /Annot /Subtype /FreeText "
             b"/Rect [72 700 400 750] /Contents (HiddenNeedle) "
             b"/F 2 /DA (/F1 24 Tf 0 g) >>", "HiddenNeedle"),
            ("sticky", b"<< /Type /Annot /Subtype /Text "
             b"/Rect [72 700 92 720] /Contents (StickyNeedle) >>",
             "StickyNeedle"),
            ("shown", b"<< /Type /Annot /Subtype /FreeText "
             b"/Rect [72 700 400 750] /Contents (ShownNeedle) "
             b"/DA (/F1 24 Tf 0 g) >>", "ShownNeedle")):
        path = _pdf(d, label + ".pdf", _SHOWN,
                    page_extra=b"/Annots [6 0 R]",
                    extra_objs=[(6, annot)])
        text = extract_document(path)["text"]
        if label == "shown":
            assert needle in text
        else:
            assert needle not in text, label


# ----------------------------------------------------------------- DOCX ---

_W = ('xmlns:w="http://schemas.openxmlformats.org/'
      'wordprocessingml/2006/main" '
      'xmlns:r="http://schemas.openxmlformats.org/'
      'officeDocument/2006/relationships"')
_RELS = ('<?xml version="1.0"?><Relationships '
         'xmlns="http://schemas.openxmlformats.org/package/2006/'
         'relationships">%s</Relationships>')


def _docx(directory, name, parts):
    path = os.path.join(directory, name)
    with zipfile.ZipFile(path, "w") as zf:
        for part, data in parts.items():
            zf.writestr(part, data)
    return path


def _hdr(text):
    return (f'<?xml version="1.0"?><w:hdr {_W}><w:p><w:r>'
            f"<w:t>{text}</w:t></w:r></w:p></w:hdr>")


def _header_docx(directory, name, sect_extra="", settings=None):
    body = (f'<?xml version="1.0"?><w:document {_W}><w:body>'
            "<w:p><w:r><w:t>BodyVisible</w:t></w:r></w:p>"
            "<w:sectPr>"
            '<w:headerReference w:type="first" r:id="rId1"/>'
            '<w:headerReference w:type="even" r:id="rId2"/>'
            '<w:headerReference w:type="default" r:id="rId3"/>'
            f"{sect_extra}</w:sectPr></w:body></w:document>")
    rels = _RELS % "".join(
        f'<Relationship Id="rId{i}" Type="http://schemas.'
        f'openxmlformats.org/officeDocument/2006/relationships/'
        f'header" Target="header{i}.xml"/>' for i in (1, 2, 3))
    parts = {"word/document.xml": body,
             "word/_rels/document.xml.rels": rels,
             "word/header1.xml": _hdr("FirstHeaderNeedle"),
             "word/header2.xml": _hdr("EvenHeaderNeedle"),
             "word/header3.xml": _hdr("DefaultHeaderNeedle")}
    if settings is not None:
        parts["word/settings.xml"] = settings
    return _docx(directory, name, parts)


def test_docx_first_even_headers_need_enabling():
    d = _tmp()
    text = extract_document(_header_docx(d, "h.docx"))["text"]
    assert "DefaultHeaderNeedle" in text
    assert "FirstHeaderNeedle" not in text
    assert "EvenHeaderNeedle" not in text
    # titlePg enables the first-page header only.
    text = extract_document(_header_docx(
        d, "h2.docx", sect_extra="<w:titlePg/>"))["text"]
    assert "FirstHeaderNeedle" in text
    assert "EvenHeaderNeedle" not in text
    # evenAndOddHeaders enables the even header only; an
    # explicit off value does not.
    settings = (f'<?xml version="1.0"?><w:settings {_W}>'
                "<w:evenAndOddHeaders/></w:settings>")
    text = extract_document(_header_docx(
        d, "h3.docx", settings=settings))["text"]
    assert "EvenHeaderNeedle" in text
    assert "FirstHeaderNeedle" not in text
    settings = (f'<?xml version="1.0"?><w:settings {_W}>'
                '<w:evenAndOddHeaders w:val="false"/></w:settings>')
    text = extract_document(_header_docx(
        d, "h4.docx", settings=settings))["text"]
    assert "EvenHeaderNeedle" not in text


def test_docx_footnote_deleted_or_hidden_ref():
    d = _tmp()
    rels = _RELS % (
        '<Relationship Id="rId9" Type="http://schemas.'
        'openxmlformats.org/officeDocument/2006/relationships/'
        'footnotes" Target="footnotes.xml"/>')
    notes = (f'<?xml version="1.0"?><w:footnotes {_W}>'
             '<w:footnote w:id="1"><w:p><w:r>'
             "<w:t>FootnoteNeedle</w:t></w:r></w:p>"
             "</w:footnote></w:footnotes>")

    def make(name, ref_markup):
        body = (f'<?xml version="1.0"?><w:document {_W}><w:body>'
                "<w:p><w:r><w:t>BodyVisible</w:t></w:r>"
                f"{ref_markup}</w:p></w:body></w:document>")
        return _docx(d, name, {
            "word/document.xml": body,
            "word/_rels/document.xml.rels": rels,
            "word/footnotes.xml": notes})

    ref = '<w:r><w:footnoteReference w:id="1"/></w:r>'
    assert "FootnoteNeedle" in extract_document(
        make("ok.docx", ref))["text"]
    deleted = f"<w:del>{ref}</w:del>"
    assert "FootnoteNeedle" not in extract_document(
        make("del.docx", deleted))["text"]
    hidden = ('<w:r><w:rPr><w:vanish/></w:rPr>'
              '<w:footnoteReference w:id="1"/></w:r>')
    assert "FootnoteNeedle" not in extract_document(
        make("hid.docx", hidden))["text"]


def test_docx_utf16_doctype_entity_rejected():
    d = _tmp()
    xml = (f'<?xml version="1.0" encoding="UTF-16"?>'
           f'<!DOCTYPE w:document [<!ENTITY e "EntityNeedle">]>'
           f"<w:document {_W}><w:body><w:p><w:r><w:t>&e;</w:t>"
           "</w:r></w:p></w:body></w:document>")
    for encoding in ("utf-16", "utf-32"):
        path = _docx(d, f"e-{encoding}.docx",
                     {"word/document.xml": xml.encode(encoding)})
        try:
            extract_document(path)
        except DocumentError as exc:
            assert "DOCTYPE" in str(exc)
        else:
            raise AssertionError(f"{encoding} DOCTYPE accepted")
    # A legitimate UTF-16 part still extracts.
    xml = (f'<?xml version="1.0" encoding="UTF-16"?>'
           f"<w:document {_W}><w:body><w:p><w:r>"
           "<w:t>Utf16Needle</w:t></w:r></w:p></w:body></w:document>")
    path = _docx(d, "ok.docx",
                 {"word/document.xml": xml.encode("utf-16")})
    assert "Utf16Needle" in extract_document(path)["text"]


# ----------------------------------------------------------------- XLSX ---

def _xlsx(directory, name, sheet, styles=None):
    parts = {
        "xl/workbook.xml":
            '<?xml version="1.0"?><workbook '
            'xmlns:r="http://schemas.openxmlformats.org/'
            'officeDocument/2006/relationships"><sheets>'
            '<sheet name="S" r:id="rId1"/></sheets></workbook>',
        "xl/_rels/workbook.xml.rels": _RELS % (
            '<Relationship Id="rId1" Type="http://schemas.'
            'openxmlformats.org/officeDocument/2006/relationships/'
            'worksheet" Target="worksheets/sheet1.xml"/>'),
        "xl/worksheets/sheet1.xml": sheet,
    }
    if styles:
        parts["xl/styles.xml"] = styles
    return _docx(directory, name, parts)


def _styles(formats, fonts=None, fills=None):
    """formats: [formatCode or None] -> cellXfs entries 0..n."""
    num_fmts = "".join(
        f'<numFmt numFmtId="{164 + i}" formatCode="{code}"/>'
        for i, code in enumerate(formats) if code)
    xfs = "".join(
        f'<xf numFmtId="{164 + i if code else 0}" fontId="0" '
        f'fillId="{fill}" xfId="0" applyNumberFormat="1" '
        f'applyFont="1" applyFill="1"/>'
        for i, (code, fill) in enumerate(formats))
    if fonts is None:
        fonts = '<font><sz val="11"/></font>'
    return ('<?xml version="1.0"?><styleSheet>'
            f'<numFmts count="{len(formats)}">{num_fmts}</numFmts>'
            f'<fonts count="1">{fonts}</fonts>'
            f'<fills count="2">{fills or ""}'
            '<fill><patternFill patternType="none"/></fill>'
            '<fill><patternFill patternType="gray125"/></fill>'
            "</fills>"
            '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" '
            'fillId="0"/></cellStyleXfs>'
            f'<cellXfs count="{len(formats)}">{xfs}</cellXfs>'
            "</styleSheet>")


def test_xlsx_format_colour_hides_and_rescues():
    d = _tmp()
    styles = _styles([("[White]General", 0), ("[Color 2]0", 0),
                      ("[White]0;[Black]-0", 0), (None, 0)])
    sheet = ('<?xml version="1.0"?><worksheet><sheetData><row>'
             '<c r="A1" s="0" t="inlineStr"><is>'
             "<t>WhiteFormatNeedle</t></is></c>"
             '<c r="B1" s="1"><v>424242</v></c>'
             '<c r="C1" s="2"><v>777</v></c>'
             '<c r="D1" s="2"><v>-888</v></c>'
             '<c r="E1" s="3"><v>999</v></c>'
             "</row></sheetData></worksheet>")
    doc = extract_document(_xlsx(d, "fmt.xlsx", sheet, styles))
    assert "WhiteFormatNeedle" not in doc["text"]
    assert "424242" not in doc["text"]
    assert "777" not in doc["text"]  # positive section is white
    assert "-888" in doc["text"]     # negative section is black
    assert "999" in doc["text"]
    assert doc["invisible_text_excluded"] >= len("WhiteFormatNeedle")

    # [White] over a dark fill is visible; [Black] rescues a
    # white font on the white grid.
    fills = ('<fill><patternFill patternType="solid">'
             '<fgColor rgb="FF000000"/></patternFill></fill>')
    # fills list order: custom fill first is index 0 in _styles'
    # concatenation, so use fillId 0 for the dark fill.
    styles = _styles([("[White]General", 0), ("[Black]General", 1)],
                     fonts=('<font><sz val="11"/>'
                            '<color rgb="FFFFFFFF"/></font>'),
                     fills=fills)
    sheet = ('<?xml version="1.0"?><worksheet><sheetData><row>'
             '<c r="A1" s="0" t="inlineStr"><is>'
             "<t>WhiteOnDark</t></is></c>"
             '<c r="B1" s="1" t="inlineStr"><is>'
             "<t>BlackRescue</t></is></c>"
             "</row></sheetData></worksheet>")
    doc = extract_document(_xlsx(d, "fmt2.xlsx", sheet, styles))
    assert "WhiteOnDark" in doc["text"]
    assert "BlackRescue" in doc["text"]


def test_xlsx_zero_width_height():
    d = _tmp()
    sheet = ('<?xml version="1.0"?><worksheet>'
             '<cols><col min="3" max="3" width="0" '
             'customWidth="1"/>'
             '<col min="4" max="4" width="0"/></cols>'
             "<sheetData><row>"
             '<c r="A1" t="inlineStr"><is><t>ShownCell</t></is></c>'
             '<c r="C1" t="inlineStr"><is>'
             "<t>ZeroWidthNeedle</t></is></c>"
             '<c r="D1" t="inlineStr"><is>'
             "<t>NoCustomWidth</t></is></c></row>"
             '<row r="2" ht="0" customHeight="1">'
             '<c r="A2" t="inlineStr"><is>'
             "<t>ZeroHeightNeedle</t></is></c></row>"
             '<row r="3" ht="0">'
             '<c r="A3" t="inlineStr"><is>'
             "<t>NoCustomHeight</t></is></c></row>"
             "</sheetData></worksheet>")
    text = extract_document(_xlsx(d, "zero.xlsx", sheet))["text"]
    assert "ShownCell" in text
    assert "ZeroWidthNeedle" not in text
    assert "ZeroHeightNeedle" not in text
    # Without the custom flag the zero is not a manual collapse.
    assert "NoCustomWidth" in text
    assert "NoCustomHeight" in text


def test_xlsx_bool_and_error_display():
    d = _tmp()
    sheet = ('<?xml version="1.0"?><worksheet><sheetData><row>'
             '<c r="A1" t="b"><v>1</v></c>'
             '<c r="B1" t="b"><v>0</v></c>'
             '<c r="C1" t="e"><v>#DIV/0!</v></c>'
             "</row></sheetData></worksheet>")
    text = extract_document(_xlsx(d, "bool.xlsx", sheet))["text"]
    assert "TRUE" in text and "FALSE" in text
    assert "#DIV/0!" in text
    for label, cell in (
            ("err", '<c r="A1" t="e"><v>SecretNeedle</v></c>'),
            ("bool", '<c r="A1" t="b"><v>SecretNeedle</v></c>')):
        sheet = ('<?xml version="1.0"?><worksheet><sheetData><row>'
                 + cell + "</row></sheetData></worksheet>")
        try:
            extract_document(_xlsx(d, label + ".xlsx", sheet))
        except DocumentError:
            pass
        else:
            raise AssertionError(f"invalid {label} cell accepted")


# ---------------------------------------------------------------- plain ---

def test_plain_text_format_lies():
    d = _tmp()
    pdf_path = _pdf(d, "real.pdf",
                    b"BT /F1 24 Tf 72 720 Td (Needle) Tj ET")
    with open(pdf_path, "rb") as fh:
        pdf_bytes = fh.read()
    for name, data in (("lie.txt", pdf_bytes),
                       ("lie.md", b"PK\x03\x04" + b"\x14\x00" * 20),
                       ("lie2.txt", b"GIF89a" + b"\x01\x00" * 20)):
        path = _write(d, name, data)
        result = run_check({"type": "document", "path": name,
                            "contains": "Needle"}, base_dir=d)
        assert not result.passed, name
        assert "binary content" in result.failures[0]
    path = _write(d, "ok.txt", "plain Needle text\n")
    assert "Needle" in extract_document(path)["text"]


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
