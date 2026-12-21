"""Loop-20 tests: invisible DOCX/XLSX text (white-on-white, size 0).

Rule under test: text is excluded only when invisibility is
provable — foreground near-identical to the effective background
(highlight/shading/page, cell fill), font size 0, or a fully
transparent XLSX font colour. Unknown/auto/theme-unresolvable
colours and unknown backgrounds count the text, so legitimate
white-on-dark never fails on a guess. Excluded characters are
reported in evidence as invisible_text_excluded.

Run: pytest tests/test_loop20_invisible.py OR
     python3 tests/test_loop20_invisible.py
"""
import os
import sys
import tempfile
import zipfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.checks import run_check  # noqa: E402

_W = 'xmlns:w="urn:x" xmlns:r="urn:r" xmlns:e="urn:evil"'
_THEME = ('<a:theme xmlns:a="urn:a"><a:themeElements><a:clrScheme>'
          '<a:dk1><a:sysClr val="windowText" lastClr="000000"/></a:dk1>'
          '<a:lt1><a:sysClr val="window" lastClr="FFFFFF"/></a:lt1>'
          '<a:dk2><a:srgbClr val="44546A"/></a:dk2>'
          '<a:lt2><a:srgbClr val="E7E6E6"/></a:lt2>'
          '<a:accent1><a:srgbClr val="4472C4"/></a:accent1>'
          '</a:clrScheme></a:themeElements></a:theme>')


def _tmp():
    return tempfile.mkdtemp(prefix="showproof-loop20-")


def _zip(directory, name, parts):
    path = os.path.join(directory, name)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        for part, body in parts.items():
            zf.writestr(part, body)
    return path


def _run(directory, name, **kw):
    return run_check({"type": "document", "path": name, **kw},
                     base_dir=directory)


def _docx(directory, name, body, extra_parts=None, background=""):
    parts = {"word/document.xml":
             f"<w:document {_W}>{background}<w:body>{body}"
             f"</w:body></w:document>"}
    parts.update(extra_parts or {})
    return _zip(directory, name, parts)


def _para(rpr, text, ppr=""):
    return (f"<w:p>{ppr}<w:r><w:rPr>{rpr}</w:rPr>"
            f"<w:t>{text}</w:t></w:r></w:p>")


_SHOWN = _para('<w:color w:val="000000"/>', "Shown")


# ---------------------------------------------------------------- DOCX --

def test_docx_white_on_white_excluded_not_contains_honest():
    d = _tmp()
    _docx(d, "w.docx", _SHOWN + _para('<w:color w:val="FFFFFF"/>',
                                      "WhiteNeedle"))
    assert _run(d, "w.docx", contains="Shown").passed
    assert not _run(d, "w.docx", contains="WhiteNeedle").passed
    result = _run(d, "w.docx", contains="Shown",
                  not_contains="WhiteNeedle")
    assert result.passed, result.failures
    assert result.evidence["invisible_text_excluded"] == \
        len("WhiteNeedle"), result.evidence
    # Near-white within the delta is invisible; light grey is not.
    _docx(d, "near.docx", _SHOWN
          + _para('<w:color w:val="FEFEFE"/>', "NearNeedle")
          + _para('<w:color w:val="F0F0F0"/>', "GreyShown"))
    assert not _run(d, "near.docx", contains="NearNeedle").passed
    assert _run(d, "near.docx", contains="GreyShown").passed


def test_docx_white_on_dark_and_black_on_white_counted():
    d = _tmp()
    dark_ppr = ('<w:pPr><w:shd w:val="clear" w:color="auto" '
                'w:fill="000000"/></w:pPr>')
    _docx(d, "dark.docx",
          _para('<w:color w:val="FFFFFF"/>', "WhiteOnDark", dark_ppr)
          + _SHOWN
          + _para('<w:color w:val="000000"/>', "BlackOnBlack", dark_ppr)
          + _para('<w:color w:val="FFFFFF"/>'
                  '<w:highlight w:val="black"/>', "WhiteHighlight")
          + _para('<w:color w:val="FFFFFF"/>'
                  '<w:highlight w:val="white"/>', "WhiteOnWhiteHl")
          + _para('<w:color w:val="FFFFFF"/>'
                  '<w:shd w:val="clear" w:fill="203040"/>',
                  "WhiteRunShading")
          + _para('<w:color w:val="FFFFFF"/>'
                  '<w:shd w:val="pct50" w:color="000000" '
                  'w:fill="FFFFFF"/>', "WhiteOnPattern"))
    for needle in ("WhiteOnDark", "Shown", "WhiteHighlight",
                   "WhiteRunShading", "WhiteOnPattern"):
        assert _run(d, "dark.docx", contains=needle).passed, needle
    for needle in ("BlackOnBlack", "WhiteOnWhiteHl"):
        assert not _run(d, "dark.docx", contains=needle).passed, needle
    # Dark page background: white counts, black does not.
    _docx(d, "page.docx",
          _para('<w:color w:val="FFFFFF"/>', "WhiteOnDarkPage")
          + _para('<w:color w:val="000000"/>', "BlackOnDarkPage"),
          background='<w:background w:color="000000"/>')
    assert _run(d, "page.docx", contains="WhiteOnDarkPage").passed
    assert not _run(d, "page.docx",
                    contains="BlackOnDarkPage").passed


def test_docx_size_zero_and_style_layers():
    d = _tmp()
    _docx(d, "sz.docx", _SHOWN
          + _para('<w:sz w:val="0"/>', "ZeroNeedle")
          + _para('<w:szCs w:val="0"/>', "ZeroCsNeedle")
          + _para('<w:sz w:val="2"/>', "TinyShown"))
    assert not _run(d, "sz.docx", contains="ZeroNeedle").passed
    # w:szCs sizes complex scripts only: Latin text at szCs 0
    # is full-size and counts (round 4).
    assert _run(d, "sz.docx", contains="ZeroCsNeedle").passed
    assert _run(d, "sz.docx", contains="TinyShown").passed
    # Colour/size via character style and docDefaults; direct
    # properties override them back to visible.
    _docx(d, "styles.docx",
          '<w:p><w:r><w:rPr><w:rStyle w:val="Ghost"/></w:rPr>'
          "<w:t>StyleWhiteNeedle</w:t></w:r>"
          '<w:r><w:rPr><w:rStyle w:val="Ghost"/>'
          '<w:color w:val="000000"/></w:rPr>'
          "<w:t>OverrideShown</w:t></w:r>"
          "<w:r><w:t>DefaultWhiteNeedle</w:t></w:r></w:p>",
          {"word/styles.xml":
           f"<w:styles {_W}><w:docDefaults><w:rPrDefault><w:rPr>"
           '<w:color w:val="FFFFFF"/></w:rPr></w:rPrDefault>'
           "</w:docDefaults>"
           '<w:style w:type="character" w:styleId="Ghost"><w:rPr>'
           '<w:color w:val="FFFFFF"/></w:rPr></w:style>'
           "</w:styles>"})
    assert _run(d, "styles.docx", contains="OverrideShown").passed
    assert not _run(d, "styles.docx",
                    contains="StyleWhiteNeedle").passed
    assert not _run(d, "styles.docx",
                    contains="DefaultWhiteNeedle").passed


def test_docx_theme_colours_resolvable_or_counted():
    d = _tmp()
    body = (_SHOWN
            + _para('<w:color w:val="FFFFFF" '
                    'w:themeColor="background1"/>', "ThemeWhite")
            + _para('<w:color w:themeColor="accent1"/>',
                    "AccentShown"))
    # No theme part: theme colour is unresolvable, text counts
    # even though the cached w:val says white.
    _docx(d, "notheme.docx", body)
    assert _run(d, "notheme.docx", contains="ThemeWhite").passed
    # With a theme part background1 resolves to white: excluded.
    _docx(d, "theme.docx", body,
          {"word/theme/theme1.xml": _THEME})
    assert not _run(d, "theme.docx", contains="ThemeWhite").passed
    assert _run(d, "theme.docx", contains="AccentShown").passed
    # Identical unresolvable specs on both sides are provably the
    # same colour even without a theme part.
    _docx(d, "samespec.docx", _SHOWN + _para(
        '<w:color w:themeColor="background1"/>'
        '<w:shd w:val="clear" w:themeFill="background1"/>',
        "SameSpecNeedle"))
    assert not _run(d, "samespec.docx",
                    contains="SameSpecNeedle").passed
    # A theme relationship pointing elsewhere makes the
    # conventional theme part a decoy: colours stay unresolvable.
    _docx(d, "decoytheme.docx", body,
          {"word/theme/theme1.xml": _THEME,
           "word/_rels/document.xml.rels":
           '<Relationships xmlns="urn:rel">'
           '<Relationship Id="rId9" Type="x/theme" '
           'Target="theme/other.xml"/></Relationships>'})
    assert _run(d, "decoytheme.docx", contains="ThemeWhite").passed
    # Automatic colour adapts to the background: always counted.
    _docx(d, "auto.docx", _para('<w:color w:val="auto"/>',
                                "AutoShown"))
    assert _run(d, "auto.docx", contains="AutoShown").passed


def test_docx_unknown_background_counts():
    d = _tmp()
    # Table style may shade the cell: white header text counts.
    _docx(d, "tbl.docx",
          "<w:tbl><w:tblPr><w:tblStyle w:val=\"Grid\"/></w:tblPr>"
          "<w:tr><w:tc>"
          + _para('<w:color w:val="FFFFFF"/>', "HeaderWhite")
          + "</w:tc></w:tr></w:tbl>")
    assert _run(d, "tbl.docx", contains="HeaderWhite").passed
    # No table style and no cell shading: white-on-white excluded.
    _docx(d, "tbl2.docx",
          "<w:tbl><w:tr><w:tc>" + _SHOWN
          + _para('<w:color w:val="FFFFFF"/>', "CellWhiteNeedle")
          + "</w:tc></w:tr></w:tbl>")
    assert not _run(d, "tbl2.docx",
                    contains="CellWhiteNeedle").passed
    # Explicit dark cell shading wins over the table-style doubt.
    _docx(d, "tbl3.docx",
          "<w:tbl><w:tblPr><w:tblStyle w:val=\"Grid\"/></w:tblPr>"
          '<w:tr><w:tc><w:tcPr><w:shd w:val="clear" '
          'w:fill="000000"/></w:tcPr>'
          + _para('<w:color w:val="FFFFFF"/>', "CellDarkShown")
          + "</w:tc></w:tr></w:tbl>")
    assert _run(d, "tbl3.docx", contains="CellDarkShown").passed
    # A drawing in the paragraph may be the dark backdrop.
    _docx(d, "img.docx",
          "<w:p><w:r><w:drawing/></w:r>"
          '<w:r><w:rPr><w:color w:val="FFFFFF"/></w:rPr>'
          "<w:t>CaptionWhite</w:t></w:r></w:p>")
    assert _run(d, "img.docx", contains="CaptionWhite").passed
    # Foreign-namespace colour hides nothing.
    _docx(d, "evil.docx",
          _para('<e:color w:val="FFFFFF"/>', "ForeignShown"))
    assert _run(d, "evil.docx", contains="ForeignShown").passed


# ---------------------------------------------------------------- XLSX --

def _xlsx(directory, name, cells, fonts, fills, xfs, shared=None,
          extra_parts=None, sheet_extra=""):
    parts = {
        "xl/workbook.xml": "<workbook/>",
        "xl/styles.xml":
            "<styleSheet><fonts>" + "".join(
                f"<font>{f}</font>" for f in fonts) + "</fonts>"
            "<fills>" + "".join(
                f"<fill>{f}</fill>" for f in fills) + "</fills>"
            '<cellXfs count="%d">' % len(xfs) + "".join(xfs)
            + "</cellXfs></styleSheet>",
        "xl/worksheets/sheet1.xml":
            f"<worksheet>{sheet_extra}<sheetData><row>{cells}"
            "</row></sheetData></worksheet>",
    }
    if shared is not None:
        parts["xl/sharedStrings.xml"] = \
            "<sst>" + "".join(f"<si>{s}</si>" for s in shared) + "</sst>"
    parts.update(extra_parts or {})
    return _zip(directory, name, parts)


# fonts: 0 black, 1 white, 2 size-0 black, 3 theme lt1, 4 indexed
# white, 5 auto, 6 transparent white
_FONTS = ['<color rgb="FF000000"/><sz val="11"/>',
          '<color rgb="FFFFFFFF"/><sz val="11"/>',
          '<color rgb="FF000000"/><sz val="0"/>',
          '<color theme="0"/><sz val="11"/>',
          '<color indexed="1"/><sz val="11"/>',
          '<color auto="1"/><sz val="11"/>',
          '<color rgb="00FFFFFF"/><sz val="11"/>']
# fills: 0 none, 1 solid black, 2 solid white, 3 gray125 black/white
_FILLS = ['<patternFill patternType="none"/>',
          '<patternFill patternType="solid">'
          '<fgColor rgb="FF000000"/></patternFill>',
          '<patternFill patternType="solid">'
          '<fgColor rgb="FFFFFFFF"/></patternFill>',
          '<patternFill patternType="gray125">'
          '<fgColor rgb="FF000000"/><bgColor rgb="FFFFFFFF"/>'
          '</patternFill>']


def _xf(font, fill):
    return (f'<xf fontId="{font}" fillId="{fill}" '
            f'applyFont="1" applyFill="1"/>')


def test_xlsx_white_font_excluded_white_on_dark_counted():
    d = _tmp()
    # xfs: 0 black/none, 1 white/none, 2 white/black fill,
    # 3 black/white fill, 4 black/black fill, 5 white/white fill,
    # 6 size-0, 7 white/gray125
    xfs = [_xf(0, 0), _xf(1, 0), _xf(1, 1), _xf(0, 2), _xf(0, 1),
           _xf(1, 2), _xf(2, 0), _xf(1, 3)]
    shared = ["<t>Shown</t>", "<t>WhiteNeedle</t>",
              "<t>WhiteOnDark</t>", "<t>BlackOnWhite</t>",
              "<t>BlackOnBlack</t>", "<t>WhiteOnWhiteFill</t>",
              "<t>ZeroNeedle</t>", "<t>WhiteOnPattern</t>"]
    cells = "".join(
        f'<c r="{chr(65 + i)}1" s="{i}" t="s"><v>{i}</v></c>'
        for i in range(8))
    _xlsx(d, "w.xlsx", cells, _FONTS, _FILLS, xfs, shared)
    for needle in ("Shown", "WhiteOnDark", "BlackOnWhite",
                   "WhiteOnPattern"):
        assert _run(d, "w.xlsx", contains=needle).passed, needle
    for needle in ("WhiteNeedle", "BlackOnBlack",
                   "WhiteOnWhiteFill", "ZeroNeedle"):
        assert not _run(d, "w.xlsx", contains=needle).passed, needle
    result = _run(d, "w.xlsx", contains="Shown",
                  not_contains="WhiteNeedle")
    assert result.passed, result.failures
    assert result.evidence["invisible_text_excluded"] == \
        len("WhiteNeedle") + len("BlackOnBlack") \
        + len("WhiteOnWhiteFill") + len("ZeroNeedle"), \
        result.evidence


def test_xlsx_theme_indexed_auto_transparent():
    d = _tmp()
    xfs = [_xf(0, 0), _xf(3, 0), _xf(4, 0), _xf(5, 1), _xf(6, 1)]
    shared = ["<t>Shown</t>", "<t>ThemeWhite</t>",
              "<t>IndexedWhite</t>", "<t>AutoOnDark</t>",
              "<t>TransparentNeedle</t>"]
    cells = "".join(
        f'<c r="{chr(65 + i)}1" s="{i}" t="s"><v>{i}</v></c>'
        for i in range(5))
    # No theme part: theme colour unresolvable, counts. Indexed
    # white and fully transparent white are provable.
    _xlsx(d, "notheme.xlsx", cells, _FONTS, _FILLS, xfs, shared)
    assert _run(d, "notheme.xlsx", contains="ThemeWhite").passed
    assert _run(d, "notheme.xlsx", contains="AutoOnDark").passed
    assert not _run(d, "notheme.xlsx",
                    contains="IndexedWhite").passed
    assert not _run(d, "notheme.xlsx",
                    contains="TransparentNeedle").passed
    # With a theme part, theme 0 (lt1) resolves to white.
    _xlsx(d, "theme.xlsx", cells, _FONTS, _FILLS, xfs, shared,
          {"xl/theme/theme1.xml": _THEME})
    assert not _run(d, "theme.xlsx", contains="ThemeWhite").passed


def test_xlsx_rich_text_runs_judged_per_run():
    d = _tmp()
    shared = ["<r><rPr><color rgb=\"FF000000\"/></rPr>"
              "<t>ShownRun</t></r>"
              "<r><rPr><color rgb=\"FFFFFFFF\"/></rPr>"
              "<t>WhiteRunNeedle</t></r>"]
    _xlsx(d, "rich.xlsx", '<c r="A1" s="0" t="s"><v>0</v></c>',
          _FONTS, _FILLS, [_xf(0, 0)], shared)
    assert _run(d, "rich.xlsx", contains="ShownRun").passed
    assert not _run(d, "rich.xlsx",
                    contains="WhiteRunNeedle").passed
    # Same string on a dark fill: the white run counts.
    _xlsx(d, "richdark.xlsx", '<c r="A1" s="0" t="s"><v>0</v></c>',
          _FONTS, _FILLS, [_xf(0, 1)], shared)
    assert _run(d, "richdark.xlsx",
                contains="WhiteRunNeedle").passed


def test_xlsx_inline_str_rich_runs():
    d = _tmp()
    _xlsx(d, "inline.xlsx",
          '<c r="A1" s="0" t="inlineStr"><is>'
          '<r><rPr><color rgb="FF000000"/></rPr>'
          "<t>InlineShown</t></r>"
          '<r><rPr><color rgb="FFFFFFFF"/></rPr>'
          "<t>InlineWhiteNeedle</t></r></is></c>",
          _FONTS, _FILLS, [_xf(0, 0)])
    assert _run(d, "inline.xlsx", contains="InlineShown").passed
    assert not _run(d, "inline.xlsx",
                    contains="InlineWhiteNeedle").passed


def test_xlsx_conditional_formatting_counts_text():
    d = _tmp()
    _xlsx(d, "cf.xlsx",
          '<c r="A1" s="0" t="s"><v>0</v></c>'
          '<c r="B1" s="1" t="s"><v>1</v></c>',
          _FONTS, _FILLS, [_xf(0, 0), _xf(1, 0)],
          ["<t>Shown</t>", "<t>MaybeRecoloured</t>"],
          sheet_extra='<conditionalFormatting sqref="B1"/>')
    # A CF rule may recolour the white font: count it.
    assert _run(d, "cf.xlsx", contains="MaybeRecoloured").passed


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
