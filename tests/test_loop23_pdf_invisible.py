"""Loop-23 tests: invisible PDF text (white-on-white, render mode 3).

Probed first (poppler 24.02): pdftotext -layout/-raw/-bbox/-cropbox
all print white-on-white, render-mode-3/7, alpha-0, zero-size,
clipped, CropBox-outside, and covered-by-a-rectangle text; only
fully off-MediaBox text is dropped, and no flag exposes colour or
render mode. So the minimal parser tracks graphics/text state and
excludes provably invisible chunks, and pdftotext output is
cross-checked against that scan (invisible strings removed only
when removal is provably safe). Unknown colour/background/clip/font
counts the text: white-on-dark, tiny-but-nonzero type, partial
cover, and pattern/shading/image backgrounds are never failed on a
guess. Excluded characters are reported as invisible_text_excluded.

Run: pytest tests/test_loop23_pdf_invisible.py OR
     python3 tests/test_loop23_pdf_invisible.py
"""
import os
import sys
import tempfile
import zlib

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.checks import run_check  # noqa: E402
import showproof.document as document  # noqa: E402


def _tmp():
    return tempfile.mkdtemp(prefix="showproof-loop23-")


def _build(directory, name, objects):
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
    path = os.path.join(directory, name)
    with open(path, "wb") as fh:
        fh.write(bytes(out))
    return path


def _stream(content, extra=b""):
    data = zlib.compress(content)
    return (b"<< /Length " + str(len(data)).encode()
            + b" /Filter /FlateDecode " + extra
            + b" >>\nstream\n" + data + b"\nendstream")


_RESOURCES = (b"/Font << /F1 5 0 R >> "
              b"/ExtGState << /GS0 6 0 R /GS1 7 0 R >> "
              b"/ColorSpace << /Cs1 /DeviceRGB >> "
              b"/XObject << /Fm1 8 0 R /Im1 9 0 R >>")


def _pdf(directory, name, content, page_extra=b"", extra_objs=(),
         contents=b"4 0 R", font=None):
    objects = [
        (1, b"<< /Type /Catalog /Pages 2 0 R >>"),
        (2, b"<< /Type /Pages /Kids [3 0 R] /Count 1 "
            b"/MediaBox [0 0 612 792] >>"),
        (3, b"<< /Type /Page /Parent 2 0 R " + page_extra
            + b" /Contents " + contents
            + b" /Resources << " + _RESOURCES + b" >> >>"),
        (4, _stream(content)),
        (5, font or b"<< /Type /Font /Subtype /Type1 "
                    b"/BaseFont /Helvetica "
                    b"/Encoding /WinAnsiEncoding >>"),
        (6, b"<< /Type /ExtGState /ca 0 /CA 0 >>"),
        (7, b"<< /Type /ExtGState /ca 1 /CA 1 >>"),
        (8, _stream(b"BT 1 1 1 rg /F1 24 Tf 72 720 Td (FormWhite) "
                    b"Tj ET BT 0 g /F1 24 Tf 72 680 Td (FormShown) "
                    b"Tj ET",
                    b"/Type /XObject /Subtype /Form "
                    b"/BBox [0 0 612 792] /Resources "
                    b"<< /Font << /F1 5 0 R >> "
                    b"/ExtGState << /GS1 7 0 R >> >>")),
        (9, b"<< /Type /XObject /Subtype /Image /Width 1 /Height 1 "
            b"/ColorSpace /DeviceGray /BitsPerComponent 1 /Length 1 >>"
            b"\nstream\n\x00\nendstream"),
    ] + list(extra_objs)
    return _build(directory, name, objects)


def _docs(path):
    """(default-path doc, minimal-parser doc)."""
    plain = document.extract_document(path)
    original = document.safe_which
    document.safe_which = lambda _name: None
    try:
        minimal = document.extract_document(path)
    finally:
        document.safe_which = original
    return plain, minimal


def _assert_hidden(path, needle, shown="Shown"):
    for doc in _docs(path):
        assert needle not in doc["text"], (needle, doc)
        if shown:
            assert shown in doc["text"], (shown, doc)


def _assert_counted(path, needle):
    for doc in _docs(path):
        assert needle in doc["text"], (needle, doc)


def _run(directory, name, minimal=False, **kw):
    if not minimal:
        return run_check({"type": "document", "path": name, **kw},
                         base_dir=directory)
    original = document.safe_which
    document.safe_which = lambda _name: None
    try:
        return run_check({"type": "document", "path": name, **kw},
                         base_dir=directory)
    finally:
        document.safe_which = original


_SHOWN = b"BT 0 g /F1 24 Tf 72 640 Td (Shown) Tj ET"


def test_white_on_white_excluded_both_paths():
    d = _tmp()
    path = _pdf(d, "w.pdf",
                b"BT /F1 24 Tf 72 720 Td (Shown) Tj ET "
                b"BT 1 1 1 rg /F1 24 Tf 72 680 Td (WhiteNeedle) Tj ET")
    _assert_hidden(path, "WhiteNeedle")
    for minimal in (False, True):
        result = _run(d, "w.pdf", minimal, contains="Shown",
                      not_contains="WhiteNeedle")
        assert result.passed, result.failures
        assert result.evidence["invisible_text_excluded"] == \
            len("WhiteNeedle"), result.evidence
        assert not _run(d, "w.pdf", minimal,
                        contains="WhiteNeedle").passed
    # Near-white within the delta is invisible; light grey is not.
    path = _pdf(d, "near.pdf",
                b"BT 0.99 0.99 0.99 rg /F1 24 Tf 72 720 Td "
                b"(NearNeedle) Tj ET "
                b"BT 0.9 0.9 0.9 rg /F1 24 Tf 72 680 Td "
                b"(GreyShown) Tj ET " + _SHOWN)
    _assert_hidden(path, "NearNeedle")
    _assert_counted(path, "GreyShown")
    # Grey and CMYK spellings of white, and a resource colour space.
    path = _pdf(d, "spell.pdf",
                b"BT 1 g /F1 24 Tf 72 720 Td (GreyWhite) Tj ET "
                b"BT 0 0 0 0 k /F1 24 Tf 72 690 Td (CmykWhite) Tj ET "
                b"/Cs1 cs 1 1 1 sc BT /F1 24 Tf 72 660 Td "
                b"(CsWhite) Tj ET " + _SHOWN)
    for needle in ("GreyWhite", "CmykWhite", "CsWhite"):
        _assert_hidden(path, needle)


def test_white_on_dark_counts_black_on_black_does_not():
    d = _tmp()
    path = _pdf(d, "band.pdf",
                b"0 0 0 rg 0 660 612 80 re f "
                b"BT 1 1 1 rg /F1 24 Tf 72 680 Td (BandShown) Tj ET")
    _assert_counted(path, "BandShown")
    path = _pdf(d, "dark.pdf",
                b"0 0 0 rg 0 0 612 792 re f "
                b"BT 0 g /F1 24 Tf 72 720 Td (BlackNeedle) Tj ET "
                b"BT 1 1 1 rg /F1 24 Tf 72 680 Td (DarkShown) Tj ET")
    _assert_hidden(path, "BlackNeedle", shown="DarkShown")
    # White over prior black glyphs: background unknown, counted.
    path = _pdf(d, "over.pdf",
                b"BT /F1 24 Tf 72 720 Td (Shown) Tj ET "
                b"BT 1 1 1 rg /F1 24 Tf 72 720 Td (OverNeedle) Tj ET")
    _assert_counted(path, "OverNeedle")


def test_render_modes():
    d = _tmp()
    path = _pdf(d, "mode.pdf",
                b"BT /F1 24 Tf 3 Tr 72 720 Td (ModeNeedle) Tj ET "
                b"BT /F1 24 Tf 7 Tr 72 690 Td (ClipMode) Tj ET "
                b"BT /F1 24 Tf 0 Tr 72 640 Td (Shown) Tj ET")
    _assert_hidden(path, "ModeNeedle")
    _assert_hidden(path, "ClipMode")
    # Stroke-only white is invisible; fill white + stroke black is not.
    path = _pdf(d, "stroke.pdf",
                b"BT /F1 24 Tf 1 Tr 1 1 1 RG 72 720 Td "
                b"(StrokeWhite) Tj ET "
                b"BT /F1 24 Tf 2 Tr 1 1 1 rg 0 0 0 RG 72 680 Td "
                b"(StrokeShown) Tj ET")
    _assert_hidden(path, "StrokeWhite", shown="StrokeShown")


def test_zero_size_and_singular_transforms_tiny_counts():
    d = _tmp()
    path = _pdf(d, "zero.pdf",
                b"BT /F1 0 Tf 72 720 Td (ZeroNeedle) Tj ET "
                b"BT /F1 24 Tf 0 Tz 72 690 Td (TzNeedle) Tj ET "
                b"BT /F1 24 Tf 100 Tz 0 0 0 0 72 660 Tm (TmNeedle) "
                b"Tj ET " + _SHOWN)
    for needle in ("ZeroNeedle", "TzNeedle", "TmNeedle"):
        _assert_hidden(path, needle)
    # Tiny but nonzero is zoomable vector text: counted.
    path = _pdf(d, "tiny.pdf",
                b"BT /F1 0.01 Tf 72 720 Td (TinyNeedle) Tj ET "
                + _SHOWN)
    _assert_counted(path, "TinyNeedle")


def test_off_page_cropbox_and_clip():
    d = _tmp()
    path = _pdf(d, "off.pdf",
                b"BT /F1 24 Tf 2000 720 Td (OffNeedle) Tj ET "
                b"BT /F1 24 Tf -500 690 Td (NegNeedle) Tj ET "
                + _SHOWN)
    _assert_hidden(path, "OffNeedle")
    _assert_hidden(path, "NegNeedle")
    # CropBox inherited from the page; MediaBox inherited from Pages.
    path = _pdf(d, "crop.pdf",
                b"BT /F1 24 Tf 400 720 Td (CropNeedle) Tj ET "
                + _SHOWN,
                page_extra=b"/CropBox [0 0 300 792]")
    _assert_hidden(path, "CropNeedle")
    path = _pdf(d, "clip.pdf",
                b"0 0 200 792 re W n "
                b"BT /F1 24 Tf 400 720 Td (ClipOut) Tj ET "
                b"BT /F1 24 Tf 150 690 Td (ClipPart) Tj ET "
                + _SHOWN)
    _assert_hidden(path, "ClipOut")
    _assert_counted(path, "ClipPart")  # partially clipped: counted
    path = _pdf(d, "clip0.pdf",
                b"0 0 0 0 re W n "
                b"BT /F1 24 Tf 72 720 Td (ClipNeedle) Tj ET")
    _assert_hidden(path, "ClipNeedle", shown=None)


def test_covered_by_later_opaque_rect():
    d = _tmp()
    path = _pdf(d, "cover.pdf",
                b"BT /F1 24 Tf 72 720 Td (CoverNeedle) Tj ET "
                b"1 1 1 rg 0 700 612 60 re f " + _SHOWN)
    _assert_hidden(path, "CoverNeedle")
    # Partial cover proves nothing.
    path = _pdf(d, "part.pdf",
                b"BT /F1 24 Tf 72 720 Td (PartCover) Tj ET "
                b"1 1 1 rg 0 700 100 60 re f")
    _assert_counted(path, "PartCover")
    # A translucent cover proves nothing either.
    path = _pdf(d, "alpha-cover.pdf",
                b"BT /F1 24 Tf 72 720 Td (AlphaCover) Tj ET "
                b"/GS0 gs 1 1 1 rg 0 700 612 60 re f")
    _assert_counted(path, "AlphaCover")


def test_alpha_zero_and_forms():
    d = _tmp()
    path = _pdf(d, "alpha.pdf",
                b"/GS0 gs BT /F1 24 Tf 72 720 Td (AlphaNeedle) "
                b"Tj ET /GS1 gs " + _SHOWN)
    _assert_hidden(path, "AlphaNeedle")
    path = _pdf(d, "form.pdf", b"/Fm1 Do")
    _assert_hidden(path, "FormWhite", shown="FormShown")
    # A form painted at alpha 0 stays invisible even if it resets
    # alpha inside; text after the form at alpha 1 counts.
    path = _pdf(d, "form-alpha.pdf",
                b"/GS0 gs /Fm1 Do /GS1 gs " + _SHOWN)
    _assert_hidden(path, "FormShown")
    _assert_hidden(path, "FormWhite")


def test_actualtext_only_as_visible_as_its_glyphs():
    d = _tmp()
    path = _pdf(d, "actual.pdf",
                b"/Span << /ActualText (ActualShown) >> BDC "
                b"BT /F1 24 Tf 72 720 Td (xyz) Tj ET EMC "
                b"/Span << /ActualText (ActualHidden) >> BDC "
                b"BT /F1 24 Tf 3 Tr 72 690 Td (xyz) Tj ET EMC "
                b"/Span << /ActualText (ActualAlone) >> BDC EMC "
                b"BT /F1 24 Tf 0 Tr 72 640 Td (Shown) Tj ET")
    _assert_counted(path, "ActualShown")
    _assert_hidden(path, "ActualHidden")
    _assert_hidden(path, "ActualAlone")


def test_visible_duplicate_still_counts():
    d = _tmp()
    _pdf(d, "dup.pdf",
         b"BT /F1 24 Tf 72 720 Td (SameNeedle) Tj ET "
         b"BT 1 1 1 rg /F1 24 Tf 72 680 Td (SameNeedle) Tj ET")
    for minimal in (False, True):
        assert _run(d, "dup.pdf", minimal,
                    contains="SameNeedle").passed
        assert not _run(d, "dup.pdf", minimal,
                        not_contains="SameNeedle").passed
    _plain, minimal_doc = _docs(os.path.join(d, "dup.pdf"))
    assert minimal_doc["text"].count("SameNeedle") == 1
    assert minimal_doc["invisible_text_excluded"] == len("SameNeedle")


def test_state_carry_and_restore():
    d = _tmp()
    # Colour set in the first /Contents stream applies in the second.
    path = _pdf(d, "array.pdf", b"1 1 1 rg",
                contents=b"[4 0 R 10 0 R]",
                extra_objs=[(10, _stream(
                    b"BT /F1 24 Tf 72 720 Td (ArrayWhite) Tj ET "
                    + _SHOWN))])
    _assert_hidden(path, "ArrayWhite")
    # q/Q restores colour and render mode; BT/ET does not reset them.
    path = _pdf(d, "qq.pdf",
                b"q 1 1 1 rg Q BT /F1 24 Tf 72 720 Td (QShown) Tj ET "
                b"BT 1 1 1 rg /F1 24 Tf 72 690 Td (PersistWhite) "
                b"Tj ET BT /F1 24 Tf 72 660 Td (PersistWhite2) Tj ET")
    _assert_counted(path, "QShown")
    _assert_hidden(path, "PersistWhite", shown="QShown")
    _assert_hidden(path, "PersistWhite2", shown="QShown")


def test_unknown_backgrounds_and_pattern_count():
    d = _tmp()
    path = _pdf(d, "pattern.pdf",
                b"/Pattern cs /P1 scn BT /F1 24 Tf 72 720 Td "
                b"(PatternText) Tj ET")
    _assert_counted(path, "PatternText")
    path = _pdf(d, "shade.pdf",
                b"/Sh1 sh BT 1 1 1 rg /F1 24 Tf 72 720 Td "
                b"(ShadeWhite) Tj ET")
    _assert_counted(path, "ShadeWhite")
    path = _pdf(d, "image.pdf",
                b"q 612 0 0 792 0 0 cm /Im1 Do Q "
                b"BT 1 1 1 rg /F1 24 Tf 72 720 Td (ImageWhite) Tj ET")
    _assert_counted(path, "ImageWhite")


def test_tj_hex_and_adjacent_chunks():
    d = _tmp()
    path = _pdf(d, "tj.pdf",
                b"BT 1 1 1 rg /F1 24 Tf 72 720 Td "
                b"[(TJWh) 20 (ite)] TJ ET "
                b"BT 1 1 1 rg /F1 24 Tf 72 690 Td "
                b"<4865785768697465> Tj ET " + _SHOWN)
    _assert_hidden(path, "TJWhite")
    _assert_hidden(path, "HexWhite")
    # pdftotext joins adjacent chunks with no space; the invisible
    # chunk against a visible one is still removed.
    path = _pdf(d, "adjacent.pdf",
                b"BT 1 1 1 rg /F1 24 Tf 72 720 Td (HiddenQ) Tj "
                b"0 g (ShownQ) Tj ET")
    _assert_hidden(path, "HiddenQ", shown="ShownQ")


def test_cid_tounicode_white_removed_from_pdftotext():
    d = _tmp()
    letters = "CidWhiteShown"
    bf = "\n".join(f"<{i + 1:04X}> <{ord(c):04X}>"
                   for i, c in enumerate(letters))
    cmap = ("/CIDInit /ProcSet findresource begin 12 dict begin "
            "begincmap 1 begincodespacerange <0000> <FFFF> "
            f"endcodespacerange {len(letters)} beginbfchar {bf} "
            "endbfchar endcmap end end").encode()

    def codes(text):
        return "".join(f"{letters.index(c) + 1:04X}" for c in text)

    content = (f"BT 1 1 1 rg /F1 24 Tf 72 720 Td "
               f"<{codes('CidWhite')}> Tj ET "
               f"BT 0 g /F1 24 Tf 72 680 Td <{codes('Shown')}> "
               f"Tj ET").encode()
    path = _pdf(
        d, "cid.pdf", content,
        font=b"<< /Type /Font /Subtype /Type0 /BaseFont /Fake "
             b"/Encoding /Identity-H /DescendantFonts [11 0 R] "
             b"/ToUnicode 12 0 R >>",
        extra_objs=[
            (11, b"<< /Type /Font /Subtype /CIDFontType2 "
                 b"/BaseFont /Fake /CIDSystemInfo "
                 b"<< /Registry (Adobe) /Ordering (Identity) "
                 b"/Supplement 0 >> /DW 500 >>"),
            (12, _stream(cmap))])
    plain, _minimal = _docs(path)
    assert "CidWhite" not in plain["text"], plain
    if plain["method"] == "pdftotext":
        assert "Shown" in plain["text"], plain
        assert plain["invisible_text_excluded"] == len("CidWhite")


def test_object_stream_pdf_minimal_excludes_pdftotext_residual():
    # Page dictionary compressed in an object stream: the minimal
    # parser still excludes white text (fallback streams), but the
    # pdftotext cross-check cannot prove which streams are page
    # content, so it leaves pdftotext output untouched (documented
    # residual, never a guessed removal).
    d = _tmp()
    page = (b"<< /Type /Page /Parent 2 0 R "
            b"/MediaBox [0 0 612 792] /Contents 4 0 R "
            b"/Resources << /Font << /F1 5 0 R >> >> >>")
    header = b"3 0 "
    objstm = header + page
    objects = [
        (1, b"<< /Type /Catalog /Pages 2 0 R >>"),
        (2, b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>"),
        (4, _stream(b"BT 1 1 1 rg /F1 24 Tf 72 720 Td (ObjWhite) "
                    b"Tj ET " + _SHOWN)),
        (5, b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"),
        (6, _stream(objstm, b"/Type /ObjStm /N 1 /First "
                    + str(len(header)).encode())),
    ]
    # A real object-stream PDF needs an xref stream: object 3 is a
    # compressed entry (type 2, in object stream 6 at index 0).
    out = bytearray(b"%PDF-1.5\n")
    offsets = {}
    for obj_id, body in objects:
        offsets[obj_id] = len(out)
        out += f"{obj_id} 0 obj\n".encode() + body + b"\nendobj\n"
    xref_at = len(out)
    entries = b""
    for obj_id in range(8):
        if obj_id == 0:
            entries += bytes([0]) + (0).to_bytes(4, "big") \
                + (65535).to_bytes(2, "big")
        elif obj_id == 3:
            entries += bytes([2]) + (6).to_bytes(4, "big") \
                + (0).to_bytes(2, "big")
        elif obj_id == 7:
            entries += bytes([1]) + xref_at.to_bytes(4, "big") \
                + (0).to_bytes(2, "big")
        else:
            entries += bytes([1]) + offsets[obj_id].to_bytes(4, "big") \
                + (0).to_bytes(2, "big")
    compressed = zlib.compress(entries)
    out += (b"7 0 obj\n<< /Type /XRef /Size 8 /Root 1 0 R "
            b"/W [1 4 2] /Length " + str(len(compressed)).encode()
            + b" /Filter /FlateDecode >>\nstream\n" + compressed
            + b"\nendstream\nendobj\nstartxref\n"
            + str(xref_at).encode() + b"\n%%EOF\n")
    path = os.path.join(d, "objstm.pdf")
    with open(path, "wb") as fh:
        fh.write(bytes(out))
    plain, minimal = _docs(path)
    assert "ObjWhite" not in minimal["text"], minimal
    assert "Shown" in minimal["text"], minimal
    if plain["method"] == "pdftotext":
        assert "ObjWhite" in plain["text"], plain  # known residual


def test_scanned_pdf_unchanged():
    d = _tmp()
    path = _pdf(d, "scan.pdf", b"q 612 0 0 792 0 0 cm /Im1 Do Q")
    plain, minimal = _docs(path)
    for doc in (plain, minimal):
        assert not doc["text"].strip(), doc
        assert doc["pages"] == 1, doc
        assert "invisible_text_excluded" not in doc
    for minimal_flag in (False, True):
        assert _run(d, "scan.pdf", minimal_flag, min_pages=1).passed
        result = _run(d, "scan.pdf", minimal_flag,
                      not_contains="Anything")
        assert not result.passed
        assert "not_contains" in " ".join(result.failures)


def test_multi_page_white_on_second_page():
    d = _tmp()
    objects = [
        (1, b"<< /Type /Catalog /Pages 2 0 R >>"),
        (2, b"<< /Type /Pages /Kids [3 0 R 10 0 R] /Count 2 >>"),
        (3, b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            b"/Contents 4 0 R /Resources << /Font << /F1 5 0 R >> "
            b">> >>"),
        (4, _stream(b"BT /F1 24 Tf 72 720 Td (Shown) Tj ET")),
        (5, b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"),
        (10, b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
             b"/Contents 11 0 R /Resources << /Font << /F1 5 0 R >> "
             b">> >>"),
        (11, _stream(b"BT 1 1 1 rg /F1 24 Tf 72 720 Td "
                     b"(PageTwoWhite) Tj ET")),
    ]
    path = _build(d, "two.pdf", objects)
    _assert_hidden(path, "PageTwoWhite")
    for doc in _docs(path):
        assert doc["pages"] == 2, doc


def test_even_odd_double_rect_and_form_bbox_clip():
    d = _tmp()
    # Two overlapping black rects under even-odd fill cancel where
    # they overlap: black text there is on white, so it counts.
    path = _pdf(d, "evenodd.pdf",
                b"0 0 0 rg 0 660 612 100 re 0 660 612 100 re f* "
                b"BT 0 g /F1 24 Tf 72 690 Td (EvenOddShown) Tj ET")
    _assert_counted(path, "EvenOddShown")
    # A form whose BBox clips its text away displays nothing.
    path = _pdf(d, "formclip.pdf", b"/Fm1 Do " + _SHOWN,
                extra_objs=[(8, _stream(
                    b"BT /F1 24 Tf 72 720 Td (FormClipped) Tj ET",
                    b"/Type /XObject /Subtype /Form "
                    b"/BBox [0 0 10 10] /Resources "
                    b"<< /Font << /F1 5 0 R >> >>"))])
    _assert_hidden(path, "FormClipped")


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
