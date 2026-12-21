"""Document text/page extraction for the `document` check.

Stdlib only. PDF uses pdftotext/pdfinfo when present, else a minimal
parser (FlateDecode content-stream decompression + Tj/TJ string
extraction + page-tree counting) that handles ordinary generated PDFs
and fails loudly on ones it cannot read. DOCX/XLSX are zip+XML. MD/TXT
are read directly. Page counts are only reported when actually known:
DOCX metadata (docProps/app.xml) when present, PDF page tree otherwise;
plain text and spreadsheets report pages=None rather than guessing.

Integrity rules (a document check must not pass on hidden text):
- PDF text comes from page content streams plus displayed
  annotation text (appearance streams, generated FreeText
  contents and widget field text as the reader paints it —
  NeedAppearances regenerates widget appearances from the
  field value, a choice field paints its /Opt display strings
  rather than the export /V, a password field paints
  asterisks, a button its /MK /CA caption, and the AcroForm
  /DA is the inherited default appearance; invisible/hidden/no-view, off-page,
  and off-layer annotations and sticky-note/link Contents do
  not count) on both extraction paths, so white-on-white
  annotation text is excluded like any other invisible text.
  The minimal parser decodes glyph codes through each font's
  ToUnicode map / Differences encoding / simple encoding in
  the invoking page/form's font scope, and refuses visible
  text it cannot decode provably (Symbol/CID/subset fonts
  with no usable map) instead of extracting raw codes. Metadata (/Title, XMP) and embedded files
  never count, so a scanned-image PDF cannot pass `contains` via
  its metadata. Optional-content layers the default configuration
  turns off do not count either (marked content, OCMD policies,
  visibility expressions, form/image /OC), and graphics state set
  inside an off layer does not leak past it.
  When pdftotext is present and rejects the file, that verdict stands;
  the weaker minimal parser is only for machines without poppler. The
  minimal parser honours the declared stream filter (a plain-text
  stream labelled FlateDecode, or zlib data with no filter, is not
  page text a reader sees), only the latest definition of each object
  (incremental-update revisions superseded by a newer object do not
  count), and stream bodies are skipped by length so fake objects
  planted inside an embedded file cannot pose as pages or content.
  An orphan stream no page references is not page text either (the
  all-streams fallback is only for object-stream PDFs whose page
  dictionaries are compressed). When the catalog's page tree is
  readable, only its leaves are pages: an orphan /Type /Page
  dictionary outside the tree neither counts toward min_pages nor
  contributes text, and a leaf listed twice in /Kids is two pages.
  Form XObjects resolve in the invoking page/form's own
  /Resources scope (a same-named form on another page is not
  displayed here; a form's own resources shadow the page's),
  recursive forms extract once, and nesting/invocation past the
  proof caps fails by name instead of silently dropping text.
  Encrypted PDFs are refused by the minimal parser.
- DOCX text is visible run text (w:t) from the package's real main
  part (per _rels/.rels, not a decoy word/document.xml): deleted or
  moved-from revisions, field codes, vanish/hidden runs (direct, via
  character/paragraph/default style, or via docDefaults), ruby
  annotation text, and the mc:AlternateContent branch Word would
  not display do not count: the first mc:Choice whose Requires
  namespaces are ones Word understands (resolved through the
  part's own prefix bindings, so a rebound prefix does not pass),
  else the mc:Fallback. Comments, field codes (instrText),
  hyperlink targets, and image alt text are not body text and
  are not extracted. Textbox/shape text Word displays
  (w:txbxContent under DrawingML/VML wrappers, DrawingML a:t
  inside a drawing) is extracted; other foreign-namespace text
  is not, nor is size-0/no-fill/alpha-0 shape text, a
  cNvPr-hidden shape, or a visibility:hidden VML textbox.
  Displayed SmartArt (diagram-data part) and chart text
  (titles plus legend/category/data-label cache values)
  extract from the part the drawing references; a deleted
  axis, auto-deleted chart title, or legend-less series name
  displays nothing. An orphan
  diagram/chart part, or one referenced only from a deleted/
  vanish/undisplayed branch, proves nothing, and a displayed
  reference to a missing/wrong-type part is refused.
  w:altChunk content Word
  displays inline (HTML/MHTML/text/nested DOCX) is extracted
  (HTML head/script/style/template/noscript, comments, and
  provably hidden elements excluded);
  external or unprovable chunks are refused. w:sym glyphs and
  non-breaking hyphens are the characters they display.
  Merged-away and tracked-deleted table cells/rows do not
  count. A run scaled to 0% width (w:w) or set in a
  symbol font (Wingdings/Symbol/...) whose glyphs are not the
  extracted letters does not count; w:szCs size 0 hides only
  complex-script characters, w:sz size 0 only the rest.
  Generated list labels are displayed text and extract as
  rendered: DOCX numbering.xml w:lvlText labels (direct/style/
  docDefaults numPr or a numStyleLink style, counters, restarts,
  lvlOverride; numFmt none/picture/hidden levels show no label,
  an undefined numId is refused) and DrawingML a:buChar/
  a:buAutoNum shape bullets (lstStyle inheritance, buNone
  override). A dirty field or w:updateFields regenerates field
  results on open, so a non-page-number field is refused like
  fullCalcOnLoad; INCLUDETEXT/LINK fields display another file
  and are refused like subdocuments.
  Headers/footers count only when a displayed section references
  them in a role Word displays (first-page needs w:titlePg in
  that section, even-page needs w:evenAndOddHeaders in
  settings; the relationship type and part root must really be
  header/footer, one section declaring two same-role
  headers is refused, an invalid role is refused, and a
  reference outside a sectPr or inside a tracked property
  change pulls in nothing);
  footnotes/endnotes only when displayed text references that
  note — body, header/footer, or another displayed note (a
  reference inside a deleted revision or vanish run displays
  no note). A tracked-deleted paragraph mark merges its
  paragraph with the next, as the final revision view shows. Orphan parts prove nothing. A DOCTYPE in an
  XML part is refused in every encoding a parser auto-detects
  (UTF-16/32 included), so entities never expand into the text.
- XLSX text is cell values from the package's real workbook part:
  shared strings count only when a cell actually references them
  (phonetic-guide text inside a string does not count), and hidden
  sheets, hidden rows/columns (including manually collapsed
  zero-height rows / zero-width columns), and cells hidden by
  their number-format section (`;;;`, `;;0` for a positive value,
  `[<=100];;0`, ...) do not count. A number-format colour
  (`[White]General`, `[Color 2]0`) is the cell's foreground.
  Boolean cells read as TRUE/FALSE and an error cell must carry a
  real error code. A workbook that declares a hidden sheet but
  cannot be mapped to parts is refused rather than falling back
  to reading every sheet. Cells extract in address order
  (row, then column), not XML storage order. Merged-away cells
  display nothing; number-format literals display around (or
  instead of) the value; applyNumberFormat governs whether
  the cell or style format applies. Printed header/footer
  text and drawing textbox / chart-title (rich-text and linked
  strRef cache) / SmartArt node text
  and legacy VML form-control captions are extracted, only
  from parts the sheet/drawing actually references (an orphan
  drawing/chart/diagram relationship displays nothing; a VML
  comment shape in any ObjectType spelling displays no caption).
  The declared main-part content type must match the claimed
  DOCX/XLSX format when the package declares one.
- Invisible text does not count either, but only when invisibility
  is provable: a DOCX run / XLSX cell (or rich-text run) whose
  foreground colour is near-identical to its effective background
  (highlight, run/paragraph/cell shading, page background, or the
  default white page; XLSX cell fill or the default white grid),
  whose font size is 0, or whose XLSX font colour is fully
  transparent. Theme/indexed colours resolve through the theme
  part / palette when present; an unresolvable or automatic colour,
  an unknown background (pattern shading, a drawing in the
  paragraph, a table style that may shade the cell, conditional
  formatting in its sqref range, a table style), or any
  ambiguity counts the text — legitimate
  white-on-dark is never failed on a guess. Excluded characters
  are reported as `invisible_text_excluded` when nonzero.
- PDF invisible text does not count either, on the same
  provable-only rule: render mode 3/7, a fill/stroke colour
  near-identical to the background painted under the text (or the
  default white page), alpha 0 (including a form painted at alpha
  0), font size 0 or another singular text transform, a text box
  fully outside the clip/CropBox, /ActualText wrapping only
  invisible glyphs, and text fully covered by a later opaque
  rectangle, polygon fill, unmasked image, extended shading, or
  form-XObject paint are excluded (the proof box is intersected
  with the clip, so a long needle extending past the page edge
  can still be proven covered on-page), with
  `invisible_text_excluded` recorded when nonzero. pdftotext prints all of those (it has no colour or
  render-mode option), so its output is cross-checked against a
  content-stream scan and invisible strings are removed only when
  removal is provably safe (page /Contents references visible,
  simple ASCII font encodings, no visible chunk containing the
  string; simple ASCII encodings and parseable /ToUnicode maps
  decode); object-stream and encrypted PDFs and fonts without a
  provable encoding keep the pdftotext text as-is.
  Tiny-but-nonzero type counts (a vector PDF zooms), as do
  pattern/shading/image backgrounds and partial cover.
- Foreign-namespace XML elements never pose as Word/Excel markup,
  and ambiguous packages (duplicate relationship/style/note/sheet/
  cell identities, two officeDocument parts) are refused rather
  than resolved by whichever copy a reader happens to pick.
- Plain text is read as a terminal renders it: ANSI escape
  sequences are removed (a colour code splitting a forbidden word
  does not hide it, an OSC hyperlink target — C1 U+009D spelling
  included — is not displayed text), text under SGR conceal
  (ESC[8m) is excluded, and erase-in-line/display removes what
  it erases; excluded characters are counted in
  `invisible_text_excluded`. Cursor-motion overwriting is not
  modelled. Markdown YAML/TOML front matter is metadata, not
  body text, and hidden raw HTML in markdown (comments,
  script/style/template, hidden/display:none elements, hidden
  inputs, meta tags) is not rendered text; character references
  in prose/raw HTML decode as a renderer displays them
  (`&#83;ECRET` is SECRET), while fenced/inline code keeps
  everything verbatim and link targets stay (the source is the
  document). A whole HTML document wearing a .md/.txt
  extension is refused like RTF-in-.txt. XLSX formula cells count
  their cached value only — unless the workbook sets
  fullCalcOnLoad, when the reader recomputes on open and the
  cache is not the displayed text, so a visible formula cell
  (or a formula-linked chart cache) is refused by name; a
  formula with no cached value, cell
  comments/notes, defined names, and data-validation messages
  are not extracted. Sheet tab names are visible text.
  Display transforms extract as displayed: DOCX w:caps/
  w:smallCaps runs (direct, styled, or docDefaults) and
  DrawingML cap="all"/"small" shape text read uppercase.
  DOCX Pages metadata is trusted only within a generous
  plausibility bound from the package's text/paragraphs/
  breaks/drawings; a count no rendering could reach is
  unknown, not proof.
- Corrupt XML in a part we read is an error, never silently empty.
  A binary format wearing a text extension (PDF/zip/PNG/JPEG/GIF
  magic in a .md/.txt) is refused even when its bytes contain no
  NUL for the needle to hide behind.
- Everything is size-capped: a zip/flate bomb or a multi-hundred-MB
  text file fails with a named limit instead of OOM-ing the verifier
  (repeat expansion — one shared string or list label referenced
  by thousands of cells/paragraphs — is capped before joining).
  Caps reject rather than truncate, so `not_contains` can never pass
  on text that was cut off before the needle. ToUnicode maps and
  /ActualText define the PDF text layer extraction trusts, as
  pdftotext does: a deliberately lying map is a residual no
  static text proof can see past without rendering the glyphs.
"""
from __future__ import annotations

import base64
import bisect
import codecs
import copy
import io
import os
import posixpath
import re
import subprocess
import threading
import zipfile
import zlib
import xml.etree.ElementTree as ET

try:
    from .toolpath import safe_env, safe_which
except ImportError:  # standalone file load, no package context
    import importlib.util as _ilu
    _spec = _ilu.spec_from_file_location(
        "showproof_toolpath",
        os.path.join(os.path.dirname(os.path.abspath(__file__)),
                     "toolpath.py"))
    _toolpath = _ilu.module_from_spec(_spec)
    _spec.loader.exec_module(_toolpath)
    safe_env, safe_which = _toolpath.safe_env, _toolpath.safe_which
    del _ilu, _spec, _toolpath

SUPPORTED = (".pdf", ".docx", ".xlsx", ".md", ".markdown", ".txt", ".text")

# Extracted-text cap, matching the 16MiB read cap used for text/data
# checks elsewhere. ~16M characters is thousands of pages of prose;
# beyond it the honest answer is "too large to prove", not a truncate.
MAX_TEXT_CHARS = 16 * 1024 * 1024
# One XML part (document.xml, a sheet, sharedStrings) uncompressed.
MAX_PART_BYTES = 16 * 1024 * 1024
# All XML parts read from one Office file, uncompressed.
MAX_PARTS_TOTAL_BYTES = 32 * 1024 * 1024
# Zip entries in an Office file (real ones have dozens).
MAX_ZIP_ENTRIES = 10000
# Input cap for the minimal PDF parser, which loads the file. With
# pdftotext present larger PDFs are fine: only its output is capped.
MAX_MINIMAL_PDF_BYTES = 64 * 1024 * 1024
# One decompressed PDF content stream.
MAX_STREAM_BYTES = 16 * 1024 * 1024


class DocumentError(RuntimeError):
    """Document exists but cannot be read as its claimed format."""


def _join_capped(parts, path: str, sep: str = "\n") -> str:
    """Join extracted pieces under the text proof cap, checked
    before joining: a shared string / list label referenced by
    twenty thousand cells/paragraphs expands far past the part
    caps, and joining first OOM-ed instead of naming the cap."""
    total = 0
    for part in parts:
        total += len(part) + len(sep)
        if total > MAX_TEXT_CHARS:
            raise DocumentError(
                f"{path}: extracted text is over the "
                f"{MAX_TEXT_CHARS // (1024 * 1024)}MiB proof cap; "
                f"split the document or prove it with "
                f"file/command checks instead")
    return sep.join(parts)


# Extractions per file identity: several document checks on one
# PDF/DOCX (pages, contains, regex as separate checks) each paid
# the full pdftotext/zip-XML extraction. Successes only, bounded
# by total extracted characters; callers get a deep copy (the
# document check pops "text" out of its dict).
_EXTRACT_CACHE: dict = {}
_EXTRACT_CACHE_CHARS = 0
_EXTRACT_CACHE_BUDGET = 32 * 1024 * 1024
_EXTRACT_LOCK = threading.Lock()


def _extract_cache_key(path: str, ext: str):
    try:
        st = os.stat(path)
    except OSError:
        return None
    if st.st_size == 0:
        return None  # procfs-style: identity may not track content
    # A PDF extraction depends on which poppler tools are
    # available (pdftotext vs the minimal parser, pdfinfo page
    # counts): a cached minimal-parser result must not serve a
    # later pdftotext read of the same file, or vice versa.
    tools = (bool(safe_which("pdftotext")),
             bool(safe_which("pdfinfo"))) if ext == ".pdf" else None
    return (os.path.realpath(path), ext, st.st_ino, st.st_size,
            st.st_mtime_ns, st.st_ctime_ns, tools)


def extract_document(path: str) -> dict:
    """Return {format, pages, text, method, ...} or raise DocumentError."""
    if not os.path.isfile(path):
        # Missing, a directory, or a FIFO/device: opening a FIFO
        # would block the verifier forever waiting for a writer.
        # A symlink to a regular file is fine (isfile follows it).
        raise DocumentError(
            f"{path} is not a regular file; a document proof needs "
            f"a real file on disk")
    ext = os.path.splitext(path)[1].lower()
    cache_key = _extract_cache_key(path, ext) \
        if ext in SUPPORTED else None
    if cache_key is not None:
        with _EXTRACT_LOCK:
            hit = _EXTRACT_CACHE.get(cache_key)
        if hit is not None:
            return copy.deepcopy(hit)
    if ext == ".pdf":
        doc = _extract_pdf(path)
    elif ext == ".docx":
        doc = _extract_docx(path)
    elif ext == ".xlsx":
        doc = _extract_xlsx(path)
    elif ext in (".md", ".markdown", ".txt", ".text"):
        doc = _extract_plain(path, ext)
    else:
        raise DocumentError(
            f"unsupported document format {ext or '(none)'!r}; supported: "
            f"{', '.join(SUPPORTED)}")
    if len(doc["text"]) > MAX_TEXT_CHARS:
        raise DocumentError(
            f"{path}: extracted text is over the "
            f"{MAX_TEXT_CHARS // (1024 * 1024)}MiB proof cap; split the "
            f"document or prove it with file/command checks instead")
    if cache_key is not None:
        global _EXTRACT_CACHE_CHARS
        with _EXTRACT_LOCK:
            existing = _EXTRACT_CACHE.get(cache_key)
            if existing is not None:
                _EXTRACT_CACHE_CHARS -= len(existing["text"])
            if _EXTRACT_CACHE_CHARS + len(doc["text"]) \
                    > _EXTRACT_CACHE_BUDGET:
                _EXTRACT_CACHE.clear()
                _EXTRACT_CACHE_CHARS = 0
            _EXTRACT_CACHE[cache_key] = copy.deepcopy(doc)
            _EXTRACT_CACHE_CHARS += len(doc["text"])
    return doc


def _render_ansi(text: str):
    """(rendered text, concealed characters excluded).

    A .txt/.md deliverable is read as a terminal renders it:
    escape sequences themselves display nothing, so a colour code
    splitting a word (SEC ESC[31m RET) must not hide the word
    from not_contains, an OSC 8 hyperlink target is not displayed
    text, and text under SGR conceal (ESC[8m ... ESC[28m) is
    invisible and does not prove contains. Colour arguments
    (38;5;8 / 38;2;r;g;b) are not SGR 8. Erase-in-line/display
    (ESC[1K/2K, ESC[2J/3J) removes what it erases, and the C1
    string introducers (OSC U+009D, DCS/APC/PM/SOS) carry
    payloads that are not displayed text either — counting an
    OSC target or an erased word would let it prove contains.
    Cursor-motion overwriting is not modelled."""
    if "\x1b" not in text and not any(
            c in text for c in "\x90\x98\x9b\x9d\x9e\x9f"):
        return text, 0
    out, concealed, hidden = [], 0, False
    i, n = 0, len(text)
    while i < n:
        char = text[i]
        if char in ("\x90", "\x98", "\x9d", "\x9e", "\x9f"):
            # C1 DCS/SOS/OSC/PM/APC: payload to ST (U+009C or
            # ESC \); OSC also ends at BEL.
            ends = [e for e in (text.find("\x9c", i + 1),
                                text.find("\x1b\\", i + 1),
                                text.find("\x07", i + 1)
                                if char == "\x9d" else -1)
                    if e != -1]
            if not ends:
                break
            end = min(ends)
            i = end + (2 if text[end] == "\x1b" else 1)
            continue
        if char not in ("\x1b", "\x9b"):
            if hidden:
                concealed += 1
            else:
                out.append(char)
            i += 1
            continue
        # C1 CSI (\x9b) has the same grammar as ESC [.
        nxt = "[" if char == "\x9b" else text[i + 1:i + 2]
        if nxt == "[":  # CSI: params/intermediates, final @-~
            j = i + 1 if char == "\x9b" else i + 2
            while j < n and not ("@" <= text[j] <= "~"):
                j += 1
            if j >= n:
                break  # unterminated sequence displays nothing
            if text[j] == "m":
                start = i + 1 if char == "\x9b" else i + 2
                params = text[start:j].split(";") if j > start else [""]
                k = 0
                while k < len(params):
                    param = params[k].split(":")[0]
                    code = int(param) if param.isdigit() else 0
                    if code in (38, 48, 58) and ":" not in params[k]:
                        # Colour: 38;5;n or 38;2;r;g;b — skip args
                        # so a palette index 8 is not conceal.
                        step = 2 if k + 1 < len(params) \
                            and params[k + 1] == "5" else 4
                        k += 1 + step
                        continue
                    if code == 0:
                        hidden = False
                    elif code == 8:
                        hidden = True
                    elif code == 28:
                        hidden = False
                    k += 1
            elif text[j] in ("K", "J"):
                # Erase in line/display. The cursor sits at the
                # end of what has been written, so 1K/2K erase
                # the current line's prefix and 2J/3J erase
                # everything written so far; 0K/0J/1J erase
                # after the cursor, where nothing is yet.
                start = i + 1 if char == "\x9b" else i + 2
                param = text[start:j].split(";")[0]
                code = int(param) if param.isdigit() else 0
                if text[j] == "K" and code in (1, 2):
                    line_start = len(out)
                    while line_start and out[line_start - 1] != "\n":
                        line_start -= 1
                    concealed += len(out) - line_start
                    del out[line_start:]
                elif text[j] == "J" and code in (2, 3):
                    concealed += len(out)
                    del out[:]
            i = j + 1
        elif nxt in ("]", "P", "X", "^", "_"):
            # OSC/DCS/SOS/PM/APC string: to BEL (OSC only), ST
            # (ESC \ or U+009C). The payload is not displayed.
            ends = [e for e in (text.find("\x07", i + 2)
                                if nxt == "]" else -1,
                                text.find("\x1b\\", i + 2),
                                text.find("\x9c", i + 2))
                    if e != -1]
            if not ends:
                break
            end = min(ends)
            i = end + (2 if text[end] == "\x1b" else 1)
        elif nxt in "()#%":  # charset/designate: ESC ( B etc.
            i += 3
        else:  # two-character escape (ESC c, ESC 7, ...)
            i += 2 if nxt else 1
    return "".join(out), concealed


def _css_decls(style: str):
    """{prop: (value, important)} from a style attribute / rule
    body; last declaration of a property wins, as in CSS."""
    decls = {}
    for part in style.split(";"):
        prop, sep, value = part.partition(":")
        if not sep:
            continue
        prop = prop.strip().lower()
        value = value.strip().lower()
        important = value.endswith("!important")
        if important:
            value = value[:-len("!important")].strip()
        if prop:
            decls[prop] = (value, important)
    return decls


def _css_colour_invisible(value: str) -> bool:
    """A foreground colour provably invisible on the default
    white page: transparent, alpha 0 in any spelling, or
    near-white (within the same 8/255 band the Office colour
    check uses) in hex/rgb/hsl/named form."""
    value = value.strip()
    if value in ("transparent", "white"):
        return True
    match = re.fullmatch(r"#([0-9a-f]{3,8})", value)
    if match:
        digits = match.group(1)
        if len(digits) in (3, 4):
            channels = [int(c * 2, 16) for c in digits]
        elif len(digits) in (6, 8):
            channels = [int(digits[i:i + 2], 16)
                        for i in range(0, len(digits), 2)]
        else:
            return False
        if len(channels) == 4 and channels[3] == 0:
            return True
        return all(c >= 247 for c in channels[:3])
    match = re.fullmatch(r"(rgba?|hsla?)\(([^)]*)\)", value)
    if not match:
        return False
    parts = [p.strip() for p in
             match.group(2).replace("/", ",").split(",")]
    if len(parts) == 4 and parts[3] in ("0", "0.0", "0%"):
        return True
    try:
        if match.group(1).startswith("rgb"):
            channels = []
            for part in parts[:3]:
                channels.append(
                    round(float(part[:-1]) * 2.55)
                    if part.endswith("%") else float(part))
            return len(channels) == 3 and all(
                c >= 247 for c in channels)
        hue = float(parts[0].removesuffix("deg")) % 360
        sat = float(parts[1].rstrip("%")) / 100
        light = float(parts[2].rstrip("%")) / 100
    except (ValueError, IndexError):
        return False
    import colorsys
    red, green, blue = colorsys.hls_to_rgb(
        hue / 360, light, sat)
    return all(c * 255 >= 247 for c in (red, green, blue))


def _style_hiding_props(style: str):
    """(hiding property set, any !important) an inline style /
    CSS rule provably hides its element with. A near-white or
    transparent colour hides only with no background declared
    beside it: white on a declared dark surface is legitimate."""
    decls = _css_decls(style)
    hiding = set()
    important = False

    def _hit(prop):
        nonlocal important
        hiding.add(prop)
        important = important or decls[prop][1]

    if decls.get("display", ("",))[0] == "none":
        _hit("display")
    if decls.get("visibility", ("",))[0] in ("hidden", "collapse"):
        _hit("visibility")
    if decls.get("opacity", ("",))[0] in (
            "0", "0.0", "0.00", "0%", ".0"):
        _hit("opacity")
    if re.fullmatch(r"0(?:\.0+)?(?:px|pt|pc|em|rem|%|vh|vw|"
                    r"vmin|vmax|cm|mm|in|ch|ex)?",
                    decls.get("font-size", ("",))[0]):
        _hit("font-size")
    transform = decls.get("transform", ("",))[0].replace(" ", "")
    if re.search(r"scale[xy]?\(0(?:\.0+)?(?:,0(?:\.0+)?)?\)",
                 transform):
        _hit("transform")
    # Off-screen positioning / clipping: the classic
    # screen-reader-only pattern displays nothing to a sighted
    # reader. Only the provable magnitudes count.
    if decls.get("position", ("",))[0] in ("absolute", "fixed"):
        for prop in ("left", "top"):
            match = re.fullmatch(
                r"-(\d+(?:\.\d+)?)(?:px|em|rem|%)",
                decls.get(prop, ("",))[0])
            if match and float(match.group(1)) >= 999:
                _hit("position")
    match = re.fullmatch(r"-(\d+(?:\.\d+)?)(?:px|em|rem|%)",
                         decls.get("text-indent", ("",))[0])
    if match and float(match.group(1)) >= 999:
        _hit("text-indent")
    if decls.get("clip", ("",))[0].replace(" ", "") in (
            "rect(0,0,0,0)", "rect(0px,0px,0px,0px)"):
        _hit("clip")
    if decls.get("clip-path", ("",))[0].replace(" ", "") in (
            "inset(100%)", "circle(0)", "circle(0%)"):
        _hit("clip-path")
    if decls.get("width", ("",))[0] in ("0", "0px") \
            and decls.get("height", ("",))[0] in ("0", "0px") \
            and decls.get("overflow", ("",))[0] == "hidden":
        _hit("width")
    if "color" in decls and _css_colour_invisible(
            decls["color"][0]) and not any(
                prop.startswith("background") for prop in decls):
        _hit("color")
    return hiding, important


def _css_hidden_selectors(text: str) -> dict:
    """{simple selector: (hiding props, important)} from <style>
    blocks: `.ghost{display:none}` hides as surely as the inline
    style, and the style block itself is already dropped, so a
    needle in the classed element escaped not_contains. Only
    single tag/.class/#id selectors are provable; anything with
    combinators, pseudo-classes, or @-rules is left counting
    text. A later rule for the same selector replaces an
    earlier one."""
    rules = {}
    for block in re.finditer(
            r"<style\b[^>]*>(.*?)</style\s*>", text, re.S | re.I):
        css = re.sub(r"/\*.*?\*/", " ", block.group(1), flags=re.S)
        for match in re.finditer(r"([^{}]+)\{([^{}]*)\}", css):
            selector = match.group(1).strip()
            if not re.fullmatch(r"(?:[a-z][\w-]*|[.#][\w-]+)",
                                selector, re.I):
                continue
            hiding, important = _style_hiding_props(match.group(2))
            rules[selector.lower()] = (hiding, important)
    return {sel: rule for sel, rule in rules.items() if rule[0]}


def _strip_hidden_html(text: str, *, document: bool = False):
    """(text, chars removed) minus HTML a reader never displays:
    comments, script/style/template/title content, elements with
    the `hidden` attribute or aria-hidden="true", elements an
    inline style or a simple <style>-block class/id/tag rule
    provably hides (display:none, visibility:hidden, opacity/
    font-size 0, scale(0), white/transparent colour with no
    background declared beside it), and the collapsed content
    of a closed <details> (only its <summary> shows). `document`
    (an HTML altChunk Word imports as a document) also drops
    head/noscript. Paired-tag matching counts same-tag nesting;
    an unclosed element is left, counting extra text only."""
    removed = 0

    def _drop(match):
        nonlocal removed
        removed += len(match.group(0))
        return " "

    text = re.sub(r"<!--.*?(?:-->|\Z)", _drop, text, flags=re.S)
    css_rules = _css_hidden_selectors(text)
    blocks = "script|style|template|title" + \
        ("|head|noscript" if document else "")
    text = re.sub(r"<(%s)\b[^>]*>.*?</\1\s*>" % blocks, _drop,
                  text, flags=re.S | re.I)
    # Void metadata / hidden-input tags carry their payload in
    # attributes no reader displays.
    text = re.sub(r"<(?:meta|link|base)\b[^>]*>", _drop, text,
                  flags=re.I)
    text = re.sub(
        r"<input\b[^>]*\btype\s*=\s*(?:\"hidden\"|'hidden'|hidden\b)"
        r"[^>]*>", _drop, text, flags=re.I)
    # Closed <details>: only the summary is displayed until the
    # reader opens it; the rest is hidden text.
    for _ in range(64):
        match = re.search(r"<details\b([^>]*)>", text, re.I)
        if match is None:
            break
        if re.search(r"(?:^|\s)open(?:\s|=|$)", match.group(1),
                     re.I):
            # Open details displays everything; mark it processed
            # by blanking the tag name for this scan only.
            text = text[:match.start()] + "<\ue001details" \
                + text[match.start() + len("<details"):]
            continue
        depth, end = 1, None
        for token in re.finditer(
                r"</?details\b[^>]*>", text[match.end():], re.I):
            if token.group(0).startswith("</"):
                depth -= 1
                if depth == 0:
                    end = match.end() + token.end()
                    inner_end = match.end() + token.start()
                    break
            elif not token.group(0).rstrip().endswith("/>"):
                depth += 1
        if end is None:
            break
        inner = text[match.end():inner_end]
        summary = re.search(
            r"<summary\b[^>]*>.*?</summary\s*>", inner,
            re.S | re.I)
        kept = summary.group(0) if summary else ""
        removed += (end - match.start()) - len(kept)
        text = text[:match.start()] + " " + kept + " " + text[end:]
    text = text.replace("<\ue001details", "<details")
    # Hidden elements: find a provably hidden opening tag, then
    # its matching close (counting same-tag nesting, so a hidden
    # element nested inside a visible one is still removed and a
    # visible sibling after it is not).
    for _ in range(64):
        found = None
        for match in re.finditer(r"<(\w+)\b([^>]*)>", text, re.I):
            attrs = match.group(2)
            if attrs.rstrip().endswith("/"):
                continue
            style_m = re.search(
                r"\bstyle\s*=\s*(?:\"([^\"]*)\"|'([^']*)')",
                attrs, re.I)
            style = ""
            if style_m:
                style = style_m.group(1) or style_m.group(2) or ""
            hiding, _imp = _style_hiding_props(style) \
                if style else (set(), False)
            if not hiding and css_rules:
                selectors = [match.group(1).lower()]
                class_m = re.search(
                    r"\bclass\s*=\s*(?:\"([^\"]*)\"|'([^']*)')",
                    attrs, re.I)
                if class_m:
                    selectors += ["." + name.lower() for name in
                                  (class_m.group(1)
                                   or class_m.group(2)
                                   or "").split()]
                id_m = re.search(
                    r"\bid\s*=\s*(?:\"([^\"]*)\"|'([^']*)')",
                    attrs, re.I)
                if id_m:
                    selectors.append("#" + (id_m.group(1)
                                            or id_m.group(2)
                                            or "").lower())
                inline = _css_decls(style)
                for selector in selectors:
                    rule = css_rules.get(selector)
                    if rule is None:
                        continue
                    props, important = rule
                    # An inline declaration of the same property
                    # overrides the rule (unless the rule is
                    # !important and the inline one is not).
                    if all(prop in inline and not (
                            important and not inline[prop][1])
                           for prop in props):
                        continue
                    hiding = props
                    break
            if hiding or re.search(
                    r"(?:^|\s)hidden(?:\s|=|$)", attrs, re.I) \
                    or re.search(
                        r"\baria-hidden\s*=\s*(?:\"true\"|'true'|"
                        r"true\b)", attrs, re.I):
                found = match
                break
        if found is None:
            break
        tag = re.escape(found.group(1))
        depth, end = 1, None
        for token in re.finditer(
                r"</?%s\b[^>]*>" % tag, text[found.end():], re.I):
            if token.group(0).startswith("</"):
                depth -= 1
                if depth == 0:
                    end = found.end() + token.end()
                    break
            elif not token.group(0).rstrip().endswith("/>"):
                depth += 1
        if end is None:
            break  # unclosed: leave it, counting extra text only
        removed += end - found.start()
        text = text[:found.start()] + " " + text[end:]
    return text, removed


def _strip_front_matter(text: str):
    """(body, chars removed): YAML (---) / TOML (+++) front matter
    is document metadata a renderer does not show as body text, so
    a needle only in the title/author fields proves nothing about
    the document. Only a block whose lines really look like
    metadata counts — `---\\nTitle\\n---` is a setext heading a
    reader does see, and stays."""
    stripped = text.lstrip("\ufeff")
    lines = stripped.splitlines(keepends=True)
    if not lines:
        return text, 0
    marker = lines[0].strip()
    if marker not in ("---", "+++"):
        return text, 0
    closers = ("---", "...") if marker == "---" else ("+++",)
    for index in range(1, min(len(lines), 1001)):
        if lines[index].strip() in closers:
            block = lines[1:index]
            if not any(line.strip() for line in block):
                return text, 0
            for line in block:
                content = line.rstrip("\r\n")
                if not content.strip() \
                        or content.lstrip().startswith("#") \
                        or content[0] in " \t" \
                        or content.lstrip().startswith(("- ", "-")) \
                        or content.lstrip()[:1] in "[{]},":
                    continue
                if marker == "---" and re.match(
                        r"[^:\s][^:]*:(\s|$)", content):
                    continue
                if marker == "+++" and (
                        re.match(r"[\w\"'. -]+\s*=", content)
                        or re.match(r"\[\[?[\w.\"' -]+\]\]?$",
                                    content.strip())):
                    continue
                return text, 0  # prose between rules: not metadata
            body = "".join(lines[index + 1:])
            return body, len(text) - len(body)
    return text, 0


def _protect_code_spans(line: str) -> str:
    """Inline code spans with ``<``/``&`` placeholder-swapped, so
    the hidden-HTML stripper and entity decoder leave them
    verbatim. Exactly the spans ``re.sub(r"(`+)(.+?)\\1", ...)``
    matched, found without its backtracking: a line carrying a
    long backtick run and a shorter closing run (or none) made
    the regex retry every opening-run length at every start
    position, each rescanning the line -- cubic in the run
    length, minutes on a 16k-tick line inside the text cap.

    The regex semantics, restated: at the leftmost start, the
    opening run length k is tried largest-first; content is at
    least one character, then k ticks close (the closing ticks
    may be the prefix of a longer run, or the tail of the
    opening run itself when k shrinks). Feasibility is monotone
    in k (a closing run for k also closes k-1), so the largest
    feasible k is a binary search over suffix-max tick-run
    lengths, and the earliest closing position is the first run
    that can hold it. Runs a successful match scans past are
    never rescanned, so the whole line is linearithmic."""
    if "`" not in line or ("<" not in line and "&" not in line):
        # The swap only touches < and & inside a span; a line
        # with neither (or no ticks) is already protected.
        return line
    runs = [(m.start(), m.end())
            for m in re.finditer(r"`+", line)]
    starts = [start for start, _end in runs]
    ends = [end for _start, end in runs]
    suffix_max = [0] * (len(runs) + 1)
    for index in range(len(runs) - 1, -1, -1):
        suffix_max[index] = max(
            runs[index][1] - runs[index][0], suffix_max[index + 1])

    def feasible(bound, k):
        """k consecutive ticks exist at or after bound."""
        index = bisect.bisect_right(starts, bound) - 1
        best = suffix_max[index + 1]
        if index >= 0 and ends[index] > bound:
            best = max(best, ends[index] - bound)
        return best >= k

    parts, pos, i = [], 0, 0
    run_index = 0
    while i < len(line):
        while run_index < len(runs) and ends[run_index] <= i:
            run_index += 1
        if run_index >= len(runs):
            break
        if i < starts[run_index]:
            i = starts[run_index]
        opening = ends[run_index] - i
        if not feasible(i + 2, 1):
            i += 1
            continue
        lo, hi = 1, opening
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if feasible(i + mid + 1, mid):
                lo = mid
            else:
                hi = mid - 1
        k = lo
        bound = i + k + 1
        index = bisect.bisect_right(ends, bound)
        while True:
            start, end = runs[index]
            close = max(start, bound)
            if end - close >= k:
                break
            index += 1
        match_end = close + k
        parts.append(line[pos:i])
        parts.append(line[i:match_end].replace("<", "\ue000")
                     .replace("&", "\ue002"))
        pos = i = match_end
    parts.append(line[pos:])
    return "".join(parts)


def _markdown_visible(text: str):
    """(text, chars removed) for a .md document: front matter and
    hidden raw HTML are not rendered body text. Fenced code and
    inline code spans are displayed verbatim and keep everything,
    comments included. Link targets / image alt stay: the source
    is the document a reviewer reads, and contains may legitimately
    prove a URL is in it."""
    text, removed = _strip_front_matter(text)
    out, segment = [], []

    def _flush():
        nonlocal removed
        if segment:
            chunk, dropped = _strip_hidden_html("".join(segment))
            removed += dropped
            # A renderer decodes character references in prose and
            # raw HTML: "&#83;ECRET" displays SECRET, so the
            # undecoded source let it escape not_contains (and a
            # legit contains of the displayed word failed). Decode
            # after the hidden-HTML strip, so "&lt;div&gt;" stays
            # the literal text a reader sees; inline code spans
            # are placeholder-protected and stay verbatim.
            import html as _html
            chunk = _html.unescape(chunk)
            out.append(chunk.replace("\ue000", "<")
                       .replace("\ue002", "&"))
            segment.clear()

    fence = None
    for line in text.splitlines(keepends=True):
        match = re.match(r"\s{0,3}(```+|~~~+)", line)
        if fence is None and match:
            _flush()
            fence = match.group(1)
            out.append(line)
        elif fence is not None:
            out.append(line)
            if match and match.group(1)[0] == fence[0] \
                    and len(match.group(1)) >= len(fence):
                fence = None
        else:
            # Protect inline code spans from the HTML stripper
            # and the entity decoder: code displays verbatim.
            segment.append(_protect_code_spans(line))
    _flush()
    return "".join(out), removed


def _plain_doc(path: str, ext: str, text: str) -> dict:
    # A whole HTML document wearing a text/markdown extension is a
    # format lie like RTF-in-.txt: its head/script/hidden elements
    # are not plain text, and HTML is not a supported format.
    head = text.lstrip("\ufeff \t\r\n")[:64].lower()
    if head.startswith("<!doctype html") or re.match(
            r"<html[\s>]", head):
        raise DocumentError(
            f"{path} has a text extension but HTML content; "
            f"HTML is not a supported document format "
            f"(supported: {', '.join(SUPPORTED)})")
    removed = 0
    if ext in (".md", ".markdown"):
        text, removed = _markdown_visible(text)
    rendered, concealed = _render_ansi(text)
    doc = {"format": ext.lstrip("."), "pages": None,
           "text": rendered, "method": "plain-text"}
    if concealed + removed:
        doc["invisible_text_excluded"] = concealed + removed
    return doc


def _extract_plain(path: str, ext: str) -> dict:
    with open(path, "rb") as fh:
        raw = fh.read(MAX_TEXT_CHARS + 1)
    if len(raw) > MAX_TEXT_CHARS:
        raise DocumentError(
            f"{path}: text document is over the "
            f"{MAX_TEXT_CHARS // (1024 * 1024)}MiB proof cap")
    # UTF-16/32 exports (Windows Notepad, Excel) carry a BOM and NUL
    # bytes; honour the BOM instead of calling them binary. BOM-less
    # NULs in the head still mean binary content in a text costume.
    for bom, encoding in ((codecs.BOM_UTF32_LE, "utf-32"),
                          (codecs.BOM_UTF32_BE, "utf-32"),
                          (codecs.BOM_UTF16_LE, "utf-16"),
                          (codecs.BOM_UTF16_BE, "utf-16"),
                          (codecs.BOM_UTF8, "utf-8-sig")):
        if raw.startswith(bom):
            return _plain_doc(path, ext,
                              raw.decode(encoding, errors="replace"))
    # A known binary format wearing a text extension is a format
    # lie even when its bytes happen to contain no NUL (an
    # uncompressed PDF's content stream is plain ASCII operators
    # and strings — matching a needle there proves no text file).
    for magic, kind in ((b"%PDF-", "PDF"), (b"PK\x03\x04", "zip"),
                        (b"\x89PNG\r\n\x1a\n", "PNG"),
                        (b"\xff\xd8\xff", "JPEG"),
                        (b"GIF87a", "GIF"), (b"GIF89a", "GIF"),
                        # RTF is a formatted-document format, not
                        # plain text: its \v hidden runs and
                        # ignorable destinations are not displayed
                        # text, and RTF is not a supported format.
                        (b"{\\rtf", "RTF")):
        if raw.startswith(magic):
            raise DocumentError(
                f"{path} has a text extension but binary content "
                f"({kind} magic); rename it to its real format")
    if b"\x00" in raw:
        # Whole file, not just the head: clean text up front with a
        # binary tail carrying the needle is still binary content.
        raise DocumentError(
            f"{path} has a text extension but binary content")
    return _plain_doc(path, ext,
                      raw.decode("utf-8", errors="replace"))


# ------------------------------------------------------------------ PDF ---

def _extract_pdf(path: str) -> dict:
    with open(path, "rb") as fh:
        head = fh.read(1024)
    if b"%PDF-" not in head:
        # Readers (pdftotext included) accept a junk prefix before the
        # header within the first kilobyte; match them, but a file
        # with no header in that window is not a PDF at all.
        raise DocumentError(f"{path} is not a PDF (missing %PDF- header)")
    pdftotext = safe_which("pdftotext")
    if pdftotext:
        # Dynamic content (XFA / open-time JavaScript) renders
        # text static extraction never sees; refuse it on this
        # path too when the objects are readable within the
        # minimal-parser cap (object-stream catalogs stay a
        # documented limitation, like the invisible crosscheck).
        try:
            if os.path.getsize(path) <= MAX_MINIMAL_PDF_BYTES:
                with open(path, "rb") as fh:
                    data = fh.read()
                if b"%%EOF" in data[-4096:]:
                    objects, trailer = _pdf_objects(data)
                    dynamic = _pdf_dynamic_content(objects, trailer)
                    if dynamic:
                        raise DocumentError(
                            f"{path} carries {dynamic}; its "
                            f"displayed text is generated at open "
                            f"time and cannot be proven statically "
                            f"— flatten the form or remove the "
                            f"script first")
        except DocumentError:
            raise
        except Exception:
            pass  # unreadable objects: pdftotext's verdict stands
        text = _pdftotext(path, pdftotext)
        text, excluded = _pdf_pdftotext_crosscheck(path, text)
        pages = _pdfinfo_pages(path)
        doc = {"format": "pdf", "pages": pages,
               "text": text, "method": "pdftotext"}
        if pages is None:
            # pdfinfo missing/broken: count with the built-in
            # parser, the same count trusted when pdftotext is
            # missing too. Without this, having pdftotext made a
            # page bound FAIL where having neither poppler tool
            # PASSed (loop304). The receipt names the source so
            # the fallback count is not read as pdfinfo's.
            fallback = _minimal_pages_fallback(path)
            if fallback is not None:
                doc["pages"] = fallback
                doc["pages_source"] = (
                    "minimal-pdf-parser (pdfinfo unavailable)")
        if excluded:
            doc["invisible_text_excluded"] = excluded
        return doc
    return _extract_pdf_minimal(path)


def _pdftotext(path: str, exe: str) -> str:
    """pdftotext output, capped. A rejection is final: falling back to
    the minimal parser would let truncated/encrypted PDFs pass on a
    weaker reading than the real tool's."""
    try:
        proc = subprocess.Popen([exe, "-layout", path, "-"],
                                stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE,
                                env=safe_env())
    except OSError as exc:
        raise DocumentError(f"could not run pdftotext: {exc}") from exc
    # Drain stderr on a thread (a corrupt PDF can spew warnings; a
    # full stderr pipe would deadlock the stdout read) and kill on
    # timeout (a hung pdftotext would block the read forever).
    err_chunks = []

    def _drain_err():
        while True:
            chunk = proc.stderr.read(4096)
            if not chunk:
                return
            if sum(map(len, err_chunks)) < 4096:
                err_chunks.append(chunk)

    drainer = threading.Thread(target=_drain_err, daemon=True)
    drainer.start()
    killer = threading.Timer(120, proc.kill)
    killer.start()
    try:
        out = proc.stdout.read(MAX_TEXT_CHARS + 1)
        if len(out) > MAX_TEXT_CHARS:
            proc.kill()
            proc.wait()
            raise DocumentError(
                f"{path}: extracted text is over the "
                f"{MAX_TEXT_CHARS // (1024 * 1024)}MiB proof cap")
        proc.wait()
    finally:
        killer.cancel()
    drainer.join(timeout=5)
    err = b"".join(err_chunks)
    if proc.returncode == -9:  # killed by the timer above
        raise DocumentError(f"pdftotext timed out reading {path}")
    if proc.returncode != 0:
        detail = err.decode("utf-8", errors="replace").strip()
        detail = detail.splitlines()[-1] if detail else ""
        raise DocumentError(
            f"pdftotext could not read {path} (exit "
            f"{proc.returncode}){': ' + detail if detail else ''}; "
            f"the PDF may be corrupt or encrypted")
    return out.decode("utf-8", errors="replace")


def _pdfinfo_pages(path: str):
    pdfinfo = safe_which("pdfinfo")
    if not pdfinfo:
        return None
    try:
        proc = subprocess.run([pdfinfo, path], capture_output=True,
                              text=True, timeout=60, env=safe_env())
    except (OSError, subprocess.TimeoutExpired):
        return None
    if proc.returncode != 0:
        return None
    m = re.search(r"^Pages:\s*(\d+)", proc.stdout, re.M)
    return int(m.group(1)) if m else None


def _minimal_pages_fallback(path: str):
    """Built-in-parser page count, or None when it cannot tell.

    Same cap and object scan as _extract_pdf_minimal; any failure
    is None (unknown), never a guessed count."""
    try:
        if os.path.getsize(path) > MAX_MINIMAL_PDF_BYTES:
            return None
        with open(path, "rb") as fh:
            data = fh.read()
        if b"%%EOF" not in data[-4096:]:
            return None
        objects, _trailer = _pdf_objects(data)
        return _minimal_page_count(objects)
    except Exception:
        return None


# One indirect object header: `12 0 obj`. Objects are scanned
# sequentially and stream bodies are skipped by their declared
# /Length (or to endstream), so bytes inside a stream — an embedded
# file carrying fake `obj`/`/Type /Page`/`/Contents` text — can
# never pose as document structure. Only the latest definition of
# each object id counts: an incremental update supersedes the old
# revision, and text deleted by that update is not page text.
_OBJ_START_RE = re.compile(rb"(?<![0-9])(\d+)\s+\d+\s+obj\b")
_BODY_TOKEN_RE = re.compile(rb"\(|%|\bstream(?=\r\n|\n)|\bendobj\b")
_NON_CONTENT_RE = re.compile(
    rb"/Type\s*/(Metadata|ObjStm|XRef|EmbeddedFile|Annot|Pattern)\b"
    rb"|/Subtype\s*/(Image|Form|Type1C|CIDFontType0C|OpenType)\b"
    rb"|/FontFile\d?\b")
_NAME_END = rb"(?![^\s/<>\[\]{}()%])"


_LITERAL_SPECIAL_RE = re.compile(rb"[\\()]")
_PDF_NOISE_SPECIAL_RE = re.compile(rb"[<%>(]")


def _literal_string_end(data: bytes, start: int) -> int:
    """Index just past the balanced literal string opening at start.

    Only \\(, \\) and \\\\ are interesting; a regex search
    skips ordinary runs in C instead of a per-byte Python walk
    over what may be a megabyte metadata string."""
    depth = 0
    i = start
    while True:
        match = _LITERAL_SPECIAL_RE.search(data, i)
        if match is None:
            return len(data)
        i = match.start()
        byte = data[i]
        if byte == 0x5C:  # backslash escape: next byte is literal
            i += 2
            continue
        if byte == 0x28:
            depth += 1
        else:  # 0x29
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1


def _strip_pdf_noise(dict_bytes: bytes) -> bytes:
    """Dictionary bytes with literal/hex strings and comments removed,
    so a /Title, /Keywords, or `% /Type /Page` comment cannot pose
    as structure. Ordinary runs copy as slices; only the special
    bytes are visited (the per-byte walk ran on every object
    dictionary of a big PDF, several times per extraction)."""
    out = bytearray()
    i = 0
    while True:
        match = _PDF_NOISE_SPECIAL_RE.search(dict_bytes, i)
        if match is None:
            out += dict_bytes[i:]
            return bytes(out)
        at = match.start()
        out += dict_bytes[i:at]
        byte = dict_bytes[at]
        if byte == 0x28:  # literal string
            i = _literal_string_end(dict_bytes, at)
            out += b"()"
        elif byte == 0x25:  # comment to end of line
            end = dict_bytes.find(b"\n", at)
            i = len(dict_bytes) if end == -1 else end
            out += b" "
        elif dict_bytes[at:at + 2] in (b"<<", b">>"):
            out += dict_bytes[at:at + 2]
            i = at + 2
        elif byte == 0x3C:  # hex string
            end = dict_bytes.find(b">", at)
            i = len(dict_bytes) if end == -1 else end + 1
            out += b"<>"
        else:  # a lone ">"
            out += b">"
            i = at + 1


def _pdf_objects(data: bytes):
    """({obj_id: (dict_bytes, stream_or_None)}, trailer_gap_bytes).

    Latest definition wins per object id. Stream bodies are jumped
    over, never scanned for objects."""
    objects = {}
    gaps = []
    pos = 0
    while True:
        m = _OBJ_START_RE.search(data, pos)
        if not m:
            gaps.append(data[pos:])
            return objects, b"\n".join(gaps)
        gaps.append(data[pos:m.start()])
        obj_id = int(m.group(1)) if len(m.group(1)) <= 10 else -1
        # Find stream/endobj outside literal strings and comments.
        scan = m.end()
        kind = at = None
        while True:
            tok = _BODY_TOKEN_RE.search(data, scan)
            if not tok:
                return objects, b"\n".join(gaps)
            if tok.group(0) == b"(":
                scan = _literal_string_end(data, tok.start())
            elif tok.group(0) == b"%":
                end = data.find(b"\n", tok.start())
                scan = len(data) if end == -1 else end
            else:
                kind, at = tok.group(0), tok.start()
                break
        if kind == b"endobj":
            dict_bytes, stream, pos = data[m.end():at], None, at + 6
        else:
            dict_bytes = data[m.end():at]
            start = at + len(b"stream") + (
                2 if data[at + 6:at + 8] == b"\r\n" else 1)
            stream, pos = _stream_body(data, dict_bytes, start)
            if stream is None:
                return objects, b"\n".join(gaps)
        if obj_id >= 0:
            objects.pop(obj_id, None)  # reinsert: latest position wins
            objects[obj_id] = (dict_bytes, stream)


def _stream_body(data: bytes, dict_bytes: bytes, start: int):
    """(stream_bytes, resume_pos) using /Length when it checks out."""
    stripped = _strip_pdf_noise(dict_bytes)
    m = re.search(rb"/Length\s+(\d+)(?!\s+\d+\s+R)", stripped)
    if m and len(m.group(1)) <= 10:
        length = int(m.group(1))
        end = start + length
        if end <= len(data) and re.match(rb"\r?\n?endstream\b",
                                         data[end:end + 16]):
            resume = data.find(b"endobj", end)
            return data[start:end], (resume + 6 if resume != -1
                                      and resume - end < 64 else end)
    end = data.find(b"endstream", start)
    if end == -1:
        return None, len(data)
    body = data[start:end]
    if body.endswith(b"\r\n"):
        body = body[:-2]
    elif body.endswith((b"\n", b"\r")):
        body = body[:-1]
    resume = data.find(b"endobj", end)
    return body, (resume + 6 if resume != -1 and resume - end < 64
                  else end + len(b"endstream"))


def _extract_pdf_minimal(path: str) -> dict:
    size = os.path.getsize(path)
    if size > MAX_MINIMAL_PDF_BYTES:
        raise DocumentError(
            f"{path} is {size} bytes; the built-in PDF parser caps at "
            f"{MAX_MINIMAL_PDF_BYTES // (1024 * 1024)}MiB — install "
            f"poppler-utils (pdftotext) to prove larger PDFs")
    with open(path, "rb") as fh:
        data = fh.read()
    if b"%%EOF" not in data[-4096:]:
        raise DocumentError(
            f"{path} is a truncated PDF (no %%EOF marker); refusing "
            f"to prove text from a partial file")
    objects, trailer = _pdf_objects(data)
    if re.search(rb"/Encrypt" + _NAME_END, _strip_pdf_noise(trailer)) or \
            any(re.search(rb"/Type\s*/XRef" + _NAME_END, stripped)
                and re.search(rb"/Encrypt" + _NAME_END, stripped)
                for stripped in (_strip_pdf_noise(d)
                                 for d, _s in objects.values())):
        raise DocumentError(
            f"{path} is an encrypted PDF; the built-in parser cannot "
            f"prove its text — install poppler-utils (pdftotext) or "
            f"decrypt the document first")
    dynamic = _pdf_dynamic_content(objects, trailer)
    if dynamic:
        raise DocumentError(
            f"{path} carries {dynamic}; its displayed text is "
            f"generated at open time and cannot be proven "
            f"statically — flatten the form or remove the script "
            f"first")
    pages = _minimal_page_count(objects)
    forms = _form_xobjects(objects)
    groups, _via_refs = _page_groups(objects, path)
    scan = _scan_pdf_groups(objects, groups, forms, path)
    annot_chunks, _unknown = _pdf_annotation_chunks(
        objects, path, forms)
    scan.chunks.extend(annot_chunks)
    scan.total_chars += sum(len(c["text"]) for c in annot_chunks)
    if scan.total_chars > MAX_TEXT_CHARS:
        raise DocumentError(
            f"{path}: extracted text is over the "
            f"{MAX_TEXT_CHARS // (1024 * 1024)}MiB proof cap")
    # Glyph codes are not text until decoded through the font's
    # ToUnicode map / Differences encoding / simple encoding:
    # raw codes in a Symbol or CID font spell words the reader
    # never sees. Visible text that cannot be decoded provably
    # is refused by name instead of extracted as gibberish that
    # could satisfy contains (or hide a forbidden word).
    font_map = _resource_map(objects, b"Font")
    cache = {}
    for chunk in scan.chunks:
        decoder = _chunk_decoder(objects, chunk, font_map, path,
                                 cache)
        decoded = _decode_chunk_text(chunk, decoder) \
            if decoder is not False else None
        if decoded is None:
            if chunk["invisible"]:
                continue
            raise DocumentError(
                f"{path}: PDF text uses a font encoding the "
                f"built-in parser cannot decode provably "
                f"(no usable ToUnicode map); install "
                f"poppler-utils (pdftotext) to prove this PDF")
        chunk["text"] = decoded
    text = scan.visible_text
    if not text.strip() and not pages:
        raise DocumentError(
            "could not extract text or a page count from PDF "
            "(pdftotext not available and minimal parser found no "
            "page-content text; the PDF may be scanned images or use "
            "unsupported encoding)")
    # No text but real pages = scanned-image PDF: return empty text
    # so page bounds can pass while `contains` fails honestly, same
    # as the pdftotext path.
    doc = {"format": "pdf", "pages": pages, "text": text,
           "method": "minimal-pdf-parser"}
    if scan.excluded_chars:
        doc["invisible_text_excluded"] = scan.excluded_chars
    return doc


def _page_tree_leaves(objects: dict):
    """[page dict bytes] in catalog page-tree order, duplicates
    kept, or None when the tree is not provably readable.

    A reader displays the catalog /Pages tree and nothing else:
    counting every /Type /Page dictionary in the file let orphan
    page objects (never in /Kids) inflate min_pages and smuggle
    their content streams in as page text, and a page listed
    twice in /Kids displayed twice but counted once. None (no
    single catalog, root/kid object missing — e.g. compressed in
    an object stream — a /Kids cycle, or an absurd tree) falls
    back to the older dictionary-counting behaviour rather than
    guessing."""
    catalogs = [d for d, _s in objects.values()
                if re.search(rb"/Type\s*/Catalog" + _NAME_END,
                             _strip_pdf_noise(d))]
    if len(catalogs) != 1:
        return None
    root_ref = _entry_ref(_dict_entries(catalogs[0]).get(b"Pages"))
    if root_ref is None or root_ref not in objects:
        return None
    leaves = []
    # (obj_id, ancestor ids) — a node reused in two branches is
    # displayed twice; only a cycle on the current path is bogus.
    stack = [(root_ref, ())]
    while stack:
        obj_id, ancestors = stack.pop()
        if obj_id in ancestors or len(ancestors) > 64:
            return None
        entry = objects.get(obj_id)
        if entry is None:
            return None
        entries = _dict_entries(entry[0])
        if b"Kids" not in entries:
            if obj_id == root_ref:
                return None  # /Pages naming a leaf is not a tree
            leaves.append(entry[0])
            if len(leaves) > 100000:
                return None
            continue
        kids = _entry_refs(entries.get(b"Kids"))
        if entries.get(b"Kids") is None or \
                (not kids and b"R" in (entries.get(b"Kids") or b"")):
            return None
        stack.extend((kid, ancestors + (obj_id,))
                     for kid in reversed(kids))
    return leaves


def _minimal_page_count(objects: dict):
    """Page count from the catalog page tree when readable (orphan
    /Type /Page dictionaries outside it are not pages). Otherwise
    count /Type /Page dictionaries (latest objects only, strings
    and comments stripped, /Page2 is not /Page). Object-stream PDFs
    hide page dictionaries compressed; then the /Count of a page
    tree node (/Type /Pages or /Kids) is the only raw signal — an
    outline's /Count is not a page count. Failing that, None."""
    leaves = _page_tree_leaves(objects)
    if leaves is not None:
        return len(leaves)
    pages = 0
    counts = []
    for dict_bytes, _stream in objects.values():
        stripped = _strip_pdf_noise(dict_bytes)
        pages += len(re.findall(rb"/Type\s*/Page" + _NAME_END, stripped))
        if re.search(rb"/Type\s*/Pages" + _NAME_END, stripped) or \
                re.search(rb"/Kids" + _NAME_END, stripped):
            counts += [int(c) for c in
                       re.findall(rb"/Count\s+(\d{1,10})" + _NAME_END,
                                  stripped)]
    if pages:
        return pages
    return max(counts) if counts else None


def _form_xobjects(objects: dict) -> dict:
    """{resource name: [(dict, stream)]} for Form XObjects named in
    some /XObject resource dictionary. Only forms actually invoked
    with Do contribute text; an unused form proves nothing."""
    forms = {}
    for dict_bytes, _stream in objects.values():
        stripped = _strip_pdf_noise(dict_bytes)
        for m in re.finditer(rb"/XObject\s*<<(.*?)>>", stripped, re.S):
            for name, ref in re.findall(
                    rb"/([^\s/<>\[\]{}()%]+)\s+(\d+)\s+\d+\s+R",
                    m.group(1)):
                entry = objects.get(int(ref))
                if entry is None or entry[1] is None:
                    continue
                if re.search(rb"/Subtype\s*/Form" + _NAME_END,
                             _strip_pdf_noise(entry[0])):
                    forms.setdefault(name.decode("latin-1"), [])
                    if entry not in forms[name.decode("latin-1")]:
                        forms[name.decode("latin-1")].append(entry)
    return forms


def _decode_stream(dict_bytes: bytes, stream: bytes, path: str) -> bytes:
    """Decode a content stream by its declared /Filter chain only.

    Trying zlib on every stream would extract text a reader never
    sees (compressed bytes in an unfiltered stream, or plain text
    mislabelled FlateDecode that real readers reject)."""
    stripped = _strip_pdf_noise(dict_bytes)
    m = re.search(rb"/Filter\s*(\[[^\]]*\]|/[^\s/<>\[\]{}()%]+)",
                  stripped)
    filters = re.findall(rb"/([^\s/<>\[\]{}()%]+)",
                         m.group(1)) if m else []
    predictor = re.search(rb"/Predictor\s+(\d+)", stripped)
    if predictor and int(predictor.group(1)) > 1:
        raise DocumentError(
            f"{path}: PDF content stream uses a predictor the "
            f"built-in parser cannot undo; install poppler-utils "
            f"(pdftotext) to prove this PDF")
    data = stream
    for name in filters:
        name = name.decode("latin-1")
        if name in ("FlateDecode", "Fl"):
            data = _inflate_capped(data, path)
        elif name in ("ASCII85Decode", "A85"):
            data = _ascii85_capped(data, path)
        elif name in ("ASCIIHexDecode", "AHx"):
            data = _asciihex_capped(data, path)
        elif name in ("RunLengthDecode", "RL"):
            data = _runlength_capped(data, path)
        else:
            raise DocumentError(
                f"{path}: PDF content stream filter /{name} is not "
                f"supported by the built-in parser; install "
                f"poppler-utils (pdftotext) to prove this PDF")
        if len(data) > MAX_STREAM_BYTES:
            raise DocumentError(
                f"{path}: a PDF content stream expands past the "
                f"{MAX_STREAM_BYTES // (1024 * 1024)}MiB proof cap")
    return data


def _inflate_capped(stream: bytes, path: str) -> bytes:
    """zlib-decompress with an output cap. A stream declared
    FlateDecode that is not zlib data is corrupt, not plain text;
    a flate bomb fails by name, not by OOM."""
    try:
        obj = zlib.decompressobj()
        out = obj.decompress(stream, MAX_STREAM_BYTES + 1)
    except zlib.error as exc:
        raise DocumentError(
            f"{path} is a corrupt PDF (FlateDecode stream does not "
            f"decompress: {exc})") from exc
    if len(out) > MAX_STREAM_BYTES or obj.unconsumed_tail:
        raise DocumentError(
            f"{path}: a PDF content stream expands past the "
            f"{MAX_STREAM_BYTES // (1024 * 1024)}MiB proof cap")
    if not obj.eof:
        raise DocumentError(
            f"{path} is a corrupt PDF (truncated FlateDecode stream)")
    return out


def _ascii85_capped(stream: bytes, path: str) -> bytes:
    data = re.sub(rb"\s+", b"", stream)
    if data.startswith(b"<~"):
        data = data[2:]
    if data.endswith(b"~>"):
        data = data[:-2]
    try:
        return base64.a85decode(data)
    except ValueError as exc:
        raise DocumentError(
            f"{path} is a corrupt PDF (ASCII85Decode stream: {exc})"
        ) from exc


def _asciihex_capped(stream: bytes, path: str) -> bytes:
    data = re.sub(rb"\s+", b"", stream).split(b">")[0]
    if len(data) % 2:
        data += b"0"
    try:
        return bytes.fromhex(data.decode("ascii"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise DocumentError(
            f"{path} is a corrupt PDF (ASCIIHexDecode stream: {exc})"
        ) from exc


def _runlength_capped(stream: bytes, path: str) -> bytes:
    out = bytearray()
    i = 0
    while i < len(stream):
        length = stream[i]
        i += 1
        if length == 128:
            break
        if length < 128:
            out += stream[i:i + length + 1]
            i += length + 1
        else:
            if i >= len(stream):
                break
            out += stream[i:i + 1] * (257 - length)
            i += 1
        if len(out) > MAX_STREAM_BYTES:
            raise DocumentError(
                f"{path}: a PDF content stream expands past the "
                f"{MAX_STREAM_BYTES // (1024 * 1024)}MiB proof cap")
    return bytes(out)


def _pdf_bytes_to_str(raw: bytes) -> str:
    if raw.startswith(b"\xfe\xff"):  # UTF-16BE text string
        return raw[2:].decode("utf-16-be", errors="replace")
    return raw.decode("latin-1", errors="replace")


def _pdf_unescape_inner(inner: bytes) -> str:
    out = bytearray()
    i = 0
    while i < len(inner):
        byte = inner[i]
        if byte == 0x5C and i + 1 < len(inner):  # backslash escape
            nxt = inner[i + 1:i + 2]
            escapes = {b"n": b"\n", b"r": b"\r", b"t": b"\t",
                       b"b": b"\b", b"f": b"\f",
                       b"(": b"(", b")": b")", b"\\": b"\\"}
            if nxt in escapes:
                out += escapes[nxt]
                i += 2
            elif nxt in (b"\n", b"\r"):  # line continuation: vanishes
                i += 2
                if nxt == b"\r" and inner[i:i + 1] == b"\n":
                    i += 1
            elif nxt.isdigit():  # octal \ddd
                j = i + 1
                while j < len(inner) and j < i + 4 \
                        and inner[j:j + 1].isdigit():
                    j += 1
                out.append(int(inner[i + 1:j], 8) & 0xFF)
                i = j
            else:
                out += nxt
                i += 2
        else:
            out.append(byte)
            i += 1
    return _pdf_bytes_to_str(bytes(out))


def _pdf_tokens(content: bytes):
    """Yield (kind, value): str/num/name/array/dict/op.

    A real tokenizer, in stream order: literal strings with balanced
    nested parentheses, hex strings, TJ arrays, and marked-content
    dictionaries (value = /ActualText string or None). Strings that
    are not operands of a text-showing operator never become text."""
    i, n = 0, len(content)
    while i < n:
        byte = content[i]
        if byte in b" \t\r\n\x0c\x00":
            i += 1
        elif byte == 0x25:  # comment
            end = content.find(b"\n", i)
            i = n if end == -1 else end
        elif byte == 0x28:  # literal string
            end = _literal_string_end(content, i)
            yield "str", _pdf_unescape_inner(content[i + 1:end - 1])
            i = end
        elif byte == 0x3C and content[i + 1:i + 2] == b"<":  # dict
            depth, j = 0, i
            actual = None
            while j < n:
                if content[j:j + 2] == b"<<":
                    depth += 1
                    j += 2
                elif content[j:j + 2] == b">>":
                    depth -= 1
                    j += 2
                    if depth == 0:
                        break
                elif content[j] == 0x28:
                    j = _literal_string_end(content, j)
                else:
                    j += 1
            m = re.search(rb"/ActualText\s*(?=\(|<(?![<]))",
                          content[i:j])
            if m:
                inner = list(_pdf_tokens(content[i + m.end():j]))
                if inner and inner[0][0] == "str":
                    actual = inner[0][1]
            # (ActualText or None, raw dict bytes) — the raw bytes
            # carry an inline optional-content property list
            # (/OC << /Type /OCMD ... >> BDC) the scan must judge.
            yield "dict", (actual, content[i:j])
            i = j
        elif byte == 0x3C:  # hex string
            end = content.find(b">", i)
            if end == -1:
                return
            digits = re.sub(rb"\s+", b"", content[i + 1:end])
            if len(digits) % 2:
                digits += b"0"
            try:
                raw = bytes.fromhex(digits.decode("ascii"))
            except (ValueError, UnicodeDecodeError):
                raw = b""
            yield "str", _pdf_bytes_to_str(raw)
            i = end + 1
        elif byte == 0x5B:  # array: collect flat operands to ']'
            depth, j = 0, i
            while j < n:
                if content[j] == 0x28:
                    j = _literal_string_end(content, j)
                    continue
                if content[j] == 0x5B:
                    depth += 1
                elif content[j] == 0x5D:
                    depth -= 1
                    if depth == 0:
                        break
                j += 1
            yield "array", [tok for tok in
                            _pdf_tokens(content[i + 1:j])
                            if tok[0] in ("str", "num")]
            i = j + 1
        elif byte == 0x2F:  # name, with #xx escapes
            m = re.match(rb"/([^\s/<>\[\]{}()%]+)", content[i:])
            if not m:
                i += 1
                continue
            raw = re.sub(rb"#([0-9A-Fa-f]{2})",
                         lambda mm: bytes([int(mm.group(1), 16)]),
                         m.group(1))
            yield "name", raw.decode("latin-1")
            i += m.end()
        else:
            m = re.match(rb"[+-]?(?:\d+\.?\d*|\.\d+)(?![0-9.])",
                         content[i:])
            if m:
                text = m.group(0).decode("ascii")
                yield "num", float(text) if len(text) <= 20 else (
                    float("-inf") if text.startswith("-")
                    else float("inf"))
                i += m.end()
                continue
            m = re.match(rb"[^\s/<>\[\]{}()%]+", content[i:])
            if not m:  # stray delimiter such as ']' or '>'
                i += 1
                continue
            yield "op", m.group(0).decode("latin-1")
            i += m.end()


# ------------------------------------------------- PDF invisible text ---
#
# The content-stream scan below tracks the graphics/text state a
# reader paints with (colour, render mode, alpha, font size, CTM,
# clip, page box, painted rectangles) and classifies every text
# chunk visible or provably invisible. Invisible only when provable:
# render mode 3/7, a fill/stroke colour near-identical to the
# background actually painted under the text (or the default white
# page when nothing overlaps it), alpha 0, a singular text transform
# (font size 0, Tz 0, zero-scale Tm/cm) for fill-only modes, a text
# box fully outside the clip/page box, or a later opaque rectangle
# fully covering the text box. Unknown colour/background/clip/font
# counts the text: white-on-dark, tiny-but-nonzero type (a vector
# PDF zooms), partial cover, and pattern/shading/image backgrounds
# are never failed on a guess.
#
# Text boxes are over-estimates (2em per character plus spacing), so
# cover/background/clip proofs must hold for the whole estimate;
# near-edge cases count the text instead of guessing glyph widths
# without font metrics.

_PDF_IDENTITY = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
_PDF_PAINT_CAP = 2048


def _mat_mul(m, n):
    """Apply matrix m, then n (PDF row-vector convention)."""
    a, b, c, d, e, f = m
    A, B, C, D, E, F = n
    return (a * A + b * C, a * B + b * D,
            c * A + d * C, c * B + d * D,
            e * A + f * C + E, e * B + f * D + F)


def _mat_point(m, x, y):
    a, b, c, d, e, f = m
    return (a * x + c * y + e, b * x + d * y + f)


def _bbox_of(points):
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    return (min(xs), min(ys), max(xs), max(ys))


def _bbox_overlap(a, b):
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def _bbox_contains(outer, inner):
    return (outer[0] <= inner[0] and outer[1] <= inner[1]
            and outer[2] >= inner[2] and outer[3] >= inner[3])


def _poly_covers_bbox(poly, bbox):
    """Convex polygon (a transformed rectangle) covering a bbox:
    covering the four corners covers their convex hull."""
    signs = set()
    for x, y in ((bbox[0], bbox[1]), (bbox[0], bbox[3]),
                 (bbox[2], bbox[1]), (bbox[2], bbox[3])):
        for i in range(len(poly)):
            x1, y1 = poly[i]
            x2, y2 = poly[(i + 1) % len(poly)]
            cross = (x2 - x1) * (y - y1) - (y2 - y1) * (x - x1)
            if cross:
                signs.add(cross > 0)
        if len(signs) > 1:
            return False
    return True


def _dict_entries(dict_bytes):
    """Top-level {key_bytes: raw_value_bytes} of a PDF dictionary.

    Strings/comments are stripped first, so a /Title cannot pose as
    a key. A duplicated key with a different value maps to None:
    ambiguous, never resolved by whichever copy comes last."""
    if not dict_bytes:
        return {}
    data = _strip_pdf_noise(dict_bytes)
    start = data.find(b"<<")
    if start == -1:
        return {}
    entries = {}
    pos = start + 2
    while pos < len(data):
        while pos < len(data) and data[pos] in b" \t\r\n\x0c\x00":
            pos += 1
        if data[pos:pos + 2] == b">>":
            break
        m = re.match(rb"/([^\s/<>\[\]{}()%]+)", data[pos:])
        if not m:
            pos += 1
            continue
        key, pos = m.group(1), pos + m.end()
        while pos < len(data) and data[pos] in b" \t\r\n\x0c\x00":
            pos += 1
        raw, pos = _value_span(data, pos)
        if key in entries and entries[key] != raw:
            entries[key] = None
        else:
            entries.setdefault(key, raw)
    return entries


def _value_span(data: bytes, pos: int):
    """(raw bytes, end pos) of one PDF value at pos (noise stripped)."""
    if data[pos:pos + 2] == b"<<":
        depth, i = 0, pos
        while i < len(data):
            if data[i:i + 2] == b"<<":
                depth += 1
                i += 2
            elif data[i:i + 2] == b">>":
                depth -= 1
                i += 2
                if depth == 0:
                    break
            else:
                i += 1
        return data[pos:i], i
    if data[pos:pos + 1] == b"[":
        depth, i = 0, pos
        while i < len(data):
            if data[i:i + 2] in (b"<<", b">>"):
                i += 2
                continue
            if data[i] == 0x5B:
                depth += 1
            elif data[i] == 0x5D:
                depth -= 1
                if depth == 0:
                    i += 1
                    break
            i += 1
        return data[pos:i], i
    m = re.match(rb"/[^\s/<>\[\]{}()%]+"
                 rb"|[+-]?(?:\d+\.?\d*|\.\d+)(?:\s+\d+\s+R)?"
                 rb"|[^\s/<>\[\]{}()%]+", data[pos:])
    if not m:
        return b"", min(pos + 1, len(data))
    return m.group(0), pos + m.end()


def _entry_name(raw):
    if raw and raw.startswith(b"/"):
        name = re.sub(rb"#([0-9A-Fa-f]{2})",
                      lambda mm: bytes([int(mm.group(1), 16)]),
                      raw[1:].strip())
        return name.decode("latin-1")
    return None


def _entry_ref(raw):
    m = re.fullmatch(rb"(\d+)\s+\d+\s+R", (raw or b"").strip())
    return int(m.group(1)) if m and len(m.group(1)) <= 10 else None


def _entry_refs(raw):
    """Object ids referenced anywhere in a raw entry (array etc.)."""
    return [int(r) for r in
            re.findall(rb"(\d{1,10})\s+\d+\s+R", raw or b"")]


def _entry_nums(raw):
    """[floats] from an array/number entry, or None (refs inside an
    array, names, junk: not a plain numeric box/matrix)."""
    if not raw:
        return None
    text = raw.strip()
    if text.startswith(b"[") and text.endswith(b"]"):
        text = text[1:-1]
    if not text:
        return []
    nums = []
    for tok in text.split():
        if not re.fullmatch(rb"[+-]?(?:\d+\.?\d*|\.\d+)", tok):
            return None
        nums.append(float(tok))
    return nums


def _resolve_entry(objects, raw):
    """Entry bytes with one level of indirect reference resolved."""
    ref = _entry_ref(raw)
    if ref is not None:
        entry = objects.get(ref)
        return entry[0] if entry else None
    return raw


def _resource_map(objects, kind: bytes) -> dict:
    """{resource name: [distinct raw values]} for /Font, /ExtGState,
    /ColorSpace, /XObject entries in any /Resources dictionary
    (inline or referenced) or resource-dictionary object. Name
    collisions across pages keep every candidate: callers treat a
    disagreement as unknown rather than picking one."""
    result = {}
    for dict_bytes, _stream in objects.values():
        entries = _dict_entries(dict_bytes)
        containers = [entries]
        if entries.get(b"Resources"):
            containers.append(_dict_entries(
                _resolve_entry(objects, entries[b"Resources"])))
        for container in containers:
            raw = container.get(kind)
            if not raw:
                continue
            sub = _dict_entries(_resolve_entry(objects, raw))
            for name, value in sub.items():
                resolved = _resolve_entry(objects, value) \
                    if value is not None else None
                bucket = result.setdefault(name.decode("latin-1"), [])
                if resolved not in bucket:
                    bucket.append(resolved)
    return result


def _page_box(objects, page_dict):
    """Visible page box: CropBox (default MediaBox) intersected
    with MediaBox, inherited through /Parent. None when unknown."""
    boxes = {"media": None, "crop": None}
    seen = set()
    current = page_dict
    for _ in range(32):
        if current is None or id(current) in seen:
            break
        seen.add(id(current))
        entries = _dict_entries(current)
        for key, attr in ((b"MediaBox", "media"), (b"CropBox", "crop")):
            if boxes[attr] is None and entries.get(key):
                nums = _entry_nums(_resolve_entry(objects,
                                                  entries[key]))
                if nums and len(nums) == 4 and all(
                        abs(v) != float("inf") for v in nums):
                    box = (min(nums[0], nums[2]), min(nums[1], nums[3]),
                           max(nums[0], nums[2]), max(nums[1], nums[3]))
                    boxes[attr] = box
        parent = _entry_ref(entries.get(b"Parent"))
        current = objects[parent][0] if parent in objects else None
    media, crop = boxes["media"], boxes["crop"]
    if media is None:
        return crop
    if crop is None:
        return media
    box = (max(media[0], crop[0]), max(media[1], crop[1]),
           min(media[2], crop[2]), min(media[3], crop[3]))
    return box if box[0] < box[2] and box[1] < box[3] else (0, 0, 0, 0)


def _xobject_scope(objects, dict_bytes, inherit_parent=False):
    """{resource name: (obj_id, dict, stream) or None} for the
    /XObject entries of one page/form dictionary's /Resources
    (inherited through /Parent for pages), or None when the
    dictionary declares no /Resources at all.

    Resource names are scoped: /Fm1 on page 1 and /Fm1 on page 2
    are usually different forms, and a form's own /Resources
    shadow the page's for its nested Do operators. Resolving Do
    against a file-global name map extracted every same-named
    form on every page (and multiplied nested forms), so text
    a reader never displays on that page proved contains.
    A declared name whose target is missing/not a stream maps
    to None: unresolved, never a global-map guess."""
    current = dict_bytes
    seen = set()
    for _ in range(32):
        if current is None or id(current) in seen:
            break
        seen.add(id(current))
        entries = _dict_entries(current)
        if entries.get(b"Resources"):
            resources = _dict_entries(_resolve_entry(
                objects, entries[b"Resources"]))
            raw = resources.get(b"XObject")
            if not raw:
                return {}
            scope = {}
            for name, value in _dict_entries(
                    _resolve_entry(objects, raw)).items():
                decoded = re.sub(
                    rb"#([0-9A-Fa-f]{2})",
                    lambda mm: bytes([int(mm.group(1), 16)]),
                    name).decode("latin-1")
                ref = _entry_ref(value) if value else None
                entry = objects.get(ref) if ref is not None else None
                scope[decoded] = (ref, entry[0], entry[1]) \
                    if entry is not None and entry[1] is not None \
                    else None
            return scope
        if not inherit_parent:
            break
        parent = _entry_ref(entries.get(b"Parent"))
        current = objects[parent][0] if parent in objects else None
    return None


def _font_scope(objects, dict_bytes, inherit_parent=False):
    """{resource name: font dict bytes or None} for the /Font
    entries of one page/form/appearance dictionary's
    /Resources, or None when it declares no /Resources at all.
    Font names are scoped exactly like XObject names: /F1 with
    a ToUnicode map on one page and a Symbol encoding on
    another must decode each page's text by its own font."""
    current = dict_bytes
    seen = set()
    for _ in range(32):
        if current is None or id(current) in seen:
            break
        seen.add(id(current))
        entries = _dict_entries(current)
        if entries.get(b"Resources"):
            resources = _dict_entries(_resolve_entry(
                objects, entries[b"Resources"]))
            raw = resources.get(b"Font")
            if not raw:
                return {}
            scope = {}
            for name, value in _dict_entries(
                    _resolve_entry(objects, raw)).items():
                decoded = re.sub(
                    rb"#([0-9A-Fa-f]{2})",
                    lambda mm: bytes([int(mm.group(1), 16)]),
                    name).decode("latin-1")
                scope[decoded] = _resolve_entry(objects, value) \
                    if value is not None else None
            return scope
        if not inherit_parent:
            break
        parent = _entry_ref(entries.get(b"Parent"))
        current = objects[parent][0] if parent in objects else None
    return None


def _page_groups(objects, path):
    """([(content streams, page box, page dict or None)],
    via_page_refs).

    Streams of one page stay grouped: graphics state carries across
    a /Contents array. The object-stream fallback (no visible page
    dictionaries) groups each stream alone with an unknown box and
    via_page_refs=False, so the pdftotext cross-check — which must
    know exactly which streams a reader displays — skips it."""
    # The catalog page tree, when readable, is exactly the pages
    # a reader displays (orphan page dictionaries excluded, a
    # twice-listed leaf grouped twice). Otherwise every visible
    # /Type /Page dictionary is the fallback.
    page_dicts = _page_tree_leaves(objects)
    tree_readable = page_dicts is not None
    if page_dicts is None:
        page_dicts = [d for d, _s in objects.values()
                      if re.search(rb"/Type\s*/Page" + _NAME_END,
                                   _strip_pdf_noise(d))]
    if page_dicts or tree_readable:
        groups = []
        for dict_bytes in page_dicts:
            entries = _dict_entries(dict_bytes)
            raw = entries.get(b"Contents") or b""
            refs = [int(r) for r in
                    re.findall(rb"(\d+)\s+\d+\s+R", raw)]
            streams = []
            for ref in refs:
                entry = objects.get(ref)
                if entry is None or entry[1] is None:
                    raise DocumentError(
                        f"{path} is a corrupt PDF (page /Contents "
                        f"references missing stream object {ref})")
                streams.append(entry)
            if streams:
                groups.append((streams,
                               _page_box(objects, dict_bytes),
                               dict_bytes))
        return groups, True
    dicts = [_strip_pdf_noise(d) for d, _s in objects.values()]
    refs = []
    for stripped in dicts:
        for m in re.finditer(rb"/Contents\s*(\[[^\]]*\]|(\d+)\s+\d+\s+R)",
                             stripped):
            if m.group(2):
                refs.append(int(m.group(2)))
            else:
                refs += [int(r) for r in
                         re.findall(rb"(\d+)\s+\d+\s+R", m.group(1))]
    if refs:
        streams = []
        for ref in refs:
            entry = objects.get(ref)
            if entry is None or entry[1] is None:
                raise DocumentError(
                    f"{path} is a corrupt PDF (page /Contents "
                    f"references missing stream object {ref})")
            streams.append(entry)
        return [([entry], None, None) for entry in streams], False
    if not any(re.search(rb"/Type\s*/ObjStm" + _NAME_END, d)
               for d in dicts):
        return [], False
    return [([entry], None, None) for entry in objects.values()
            if entry[1] is not None
            and not _NON_CONTENT_RE.search(_strip_pdf_noise(entry[0]))
            ], False


def _pdf_color(space, nums):
    """(r, g, b, approx) 0..1 for a device colour, else None."""
    def clamp(v):
        return min(1.0, max(0.0, v))
    if space == "DeviceGray" and len(nums) >= 1:
        v = clamp(nums[-1])
        return (v, v, v, False)
    if space == "DeviceRGB" and len(nums) >= 3:
        return tuple(clamp(v) for v in nums[-3:]) + (False,)
    if space == "DeviceCMYK" and len(nums) >= 4:
        c, m, y, k = (clamp(v) for v in nums[-4:])
        return (1 - min(1, c + k), 1 - min(1, m + k),
                1 - min(1, y + k), True)
    return None


def _pdf_colors_near(fg, bg) -> bool:
    """Near-identical colours, same deltas as DOCX/XLSX (<=8/255,
    <=4 when a CMYK conversion approximation is involved)."""
    if fg is None or bg is None:
        return False
    limit = 4 if fg[3] or bg[3] else 8
    return all(abs(f - b) * 255 <= limit
               for f, b in zip(fg[:3], bg[:3]))


def _gs_parsed(raw):
    """Relevant ExtGState fields, or None when unparseable."""
    if raw is None:
        return None
    entries = _dict_entries(raw)
    item = {}
    for key, field in ((b"ca", "alpha_fill"), (b"CA", "alpha_stroke")):
        if entries.get(key):
            nums = _entry_nums(entries[key])
            item[field] = nums[0] if nums else None
    if b"BM" in entries:
        names = re.findall(rb"/([^\s/<>\[\]{}()%]+)",
                           entries[b"BM"] or b"")
        item["blend_normal"] = bool(names) and all(
            n in (b"Normal", b"Compatible") for n in names)
    if b"SMask" in entries:
        item["smask"] = _entry_name(entries[b"SMask"]) != "None"
    for key in (b"OP", b"op"):
        if entries.get(key):
            item["overprint"] = entries[key].strip() == b"true"
    if entries.get(b"Font"):
        m = re.search(rb"\[\s*(?:/([^\s/<>\[\]{}()%]+)|\d+\s+\d+\s+R)"
                      rb"\s+([+-]?(?:\d+\.?\d*|\.\d+))\s*\]",
                      entries[b"Font"])
        item["font"] = (m.group(1).decode("latin-1")
                        if m and m.group(1) else None,
                        float(m.group(2)) if m else None) \
            if m else (None, None)
    return item


class _PdfScan:
    """Chunks/paints collected over every page of one PDF."""

    def __init__(self, objects, forms, path):
        self.objects = objects
        self.forms = forms
        self.path = path
        self._maps = {}
        self.chunks = []       # {text, invisible, bbox, page, seq}
        self.paints = []       # grid-indexed paint events
        self.big_paints = []
        self.grid = {}
        self.seq = 0
        self.total_chars = 0
        self.fonts_used = set()
        self.font_unknown = False
        self.unsafe_cross = False
        self.form_invocations = 0
        self.paint_overflow = set()
        self.bg_unknown_from = {}
        self._oc_states = None
        self._properties = None

    def resource_map(self, kind):
        if kind not in self._maps:
            self._maps[kind] = _resource_map(self.objects, kind)
        return self._maps[kind]

    # -- optional content (layers): text in a group the default
    # configuration turns OFF is not rendered by a reader (and
    # pdftotext drops it), so the minimal parser must not count
    # it either. Only a provable OFF excludes; anything ambiguous
    # (no catalog config, Unchanged base state, name collisions
    # disagreeing) counts the text.
    def oc_states(self):
        """{OCG object id: visible bool} from /OCProperties /D."""
        if self._oc_states is not None:
            return self._oc_states
        self._oc_states = {}
        catalogs = [d for d, _s in self.objects.values()
                    if re.search(rb"/Type\s*/Catalog" + _NAME_END,
                                 _strip_pdf_noise(d))]
        if len(catalogs) != 1:
            return self._oc_states
        entries = _dict_entries(catalogs[0])
        ocprops = _dict_entries(_resolve_entry(
            self.objects, entries.get(b"OCProperties")))
        config = _dict_entries(_resolve_entry(
            self.objects, ocprops.get(b"D")))
        if not config:
            return self._oc_states
        base = _entry_name(config.get(b"BaseState")) or "ON"
        if base not in ("ON", "OFF"):
            return self._oc_states
        on = set(_entry_refs(config.get(b"ON")))
        off = set(_entry_refs(config.get(b"OFF")))
        refs = set(_entry_refs(ocprops.get(b"OCGs"))) | on | off
        for ref in refs:
            self._oc_states[ref] = ref in on if base == "OFF" \
                else ref not in off
        return self._oc_states

    def properties_map(self):
        """{name: [candidates]} for /Properties resources; a
        candidate is ("ref", obj_id), ("dict", raw bytes), or
        None (ambiguous/duplicate). Identity matters here: an
        OCG's state is keyed by its object id."""
        if self._properties is not None:
            return self._properties
        result = {}
        for dict_bytes, _stream in self.objects.values():
            entries = _dict_entries(dict_bytes)
            containers = [entries]
            if entries.get(b"Resources"):
                containers.append(_dict_entries(_resolve_entry(
                    self.objects, entries[b"Resources"])))
            for container in containers:
                raw = container.get(b"Properties")
                if not raw:
                    continue
                sub = _dict_entries(_resolve_entry(self.objects, raw))
                for name, value in sub.items():
                    if value is None:
                        candidate = None
                    else:
                        ref = _entry_ref(value)
                        if ref is not None:
                            candidate = ("ref", ref)
                        elif value.strip().startswith(b"<<"):
                            candidate = ("dict", value)
                        else:
                            candidate = None
                    bucket = result.setdefault(
                        name.decode("latin-1"), [])
                    if candidate not in bucket:
                        bucket.append(candidate)
        self._properties = result
        return result

    def _ocmd_visible(self, entries):
        """True/False/None for an OCMD dictionary's entries."""
        if entries.get(b"VE"):
            return self._ve_visible(entries[b"VE"])
        refs = _entry_refs(entries.get(b"OCGs"))
        if not refs:
            return None
        states = [self.oc_states().get(ref) for ref in refs]
        policy = _entry_name(entries.get(b"P")) or "AnyOn"
        if policy == "AnyOn":
            return True if any(s is True for s in states) else \
                False if all(s is False for s in states) else None
        if policy == "AnyOff":
            return True if any(s is False for s in states) else \
                False if all(s is True for s in states) else None
        if policy == "AllOn":
            return False if any(s is False for s in states) else \
                True if all(s is True for s in states) else None
        if policy == "AllOff":
            return False if any(s is True for s in states) else \
                True if all(s is False for s in states) else None
        return None

    def _ve_visible(self, raw):
        """Visibility expression [/And|/Or|/Not operand...] with
        OCG references and nested arrays, Kleene logic."""
        tokens = re.findall(
            rb"\[|\]|/[^\s/<>\[\]{}()%]+|\d{1,10}\s+\d+\s+R", raw or b"")
        pos = 0

        def parse():
            nonlocal pos
            if pos >= len(tokens):
                return None
            tok = tokens[pos]
            pos += 1
            if tok == b"[":
                if pos >= len(tokens) or not tokens[pos].startswith(b"/"):
                    return None
                op = tokens[pos][1:].decode("latin-1")
                pos += 1
                values = []
                while pos < len(tokens) and tokens[pos] != b"]":
                    values.append(parse())
                pos += 1  # consume ']' (or run off the end)
                if op == "Not" and len(values) == 1:
                    return None if values[0] is None \
                        else not values[0]
                if op == "And" and values:
                    return False if any(v is False for v in values) \
                        else True if all(v is True for v in values) \
                        else None
                if op == "Or" and values:
                    return True if any(v is True for v in values) \
                        else False if all(v is False for v in values) \
                        else None
                return None
            ref = _entry_ref(tok)
            if ref is not None:
                return self.oc_states().get(ref)
            return None

        try:
            return parse()
        except RecursionError:
            return None

    def oc_visible(self, candidate):
        """True/False/None visibility of one OC candidate."""
        if candidate is None:
            return None
        kind, value = candidate
        if kind == "dict":
            entries = _dict_entries(value)
            if b"OCGs" in entries or b"VE" in entries:
                return self._ocmd_visible(entries)
            return None  # inline OCG: no identity, no known state
        entry = self.objects.get(value)
        if entry is None:
            return None
        entries = _dict_entries(entry[0])
        if _entry_name(entries.get(b"Type")) == "OCMD" \
                or b"OCGs" in entries or b"VE" in entries:
            return self._ocmd_visible(entries)
        return self.oc_states().get(value)

    def bdc_oc_off(self, operands) -> bool:
        """Provably-off optional content for a BDC operator."""
        names = names_of(operands)
        if not names or names[0] != "OC":
            return False
        dicts = [v for k, v in operands if k == "dict"]
        if dicts:
            return self.oc_visible(("dict", dicts[-1][1])) is False
        if len(names) < 2:
            return False
        candidates = self.properties_map().get(names[1], [])
        return bool(candidates) and all(
            self.oc_visible(c) is False for c in candidates)

    def entry_oc_off(self, entries) -> bool:
        """Provably-off /OC entry on an XObject dictionary."""
        raw = entries.get(b"OC")
        if not raw:
            return False
        ref = _entry_ref(raw)
        if ref is not None:
            return self.oc_visible(("ref", ref)) is False
        if raw.strip().startswith(b"<<"):
            return self.oc_visible(("dict", raw)) is False
        return False

    def next_seq(self):
        self.seq += 1
        return self.seq

    def add_paint(self, paint):
        if paint["page"] in self.paint_overflow:
            return
        if len(self.paints) + len(self.big_paints) >= _PDF_PAINT_CAP:
            self.paint_overflow.add(paint["page"])
            return
        bbox = paint["bbox"]
        if not all(abs(v) != float("inf") and v == v for v in bbox):
            self.bg_unknown_from.setdefault(paint["page"],
                                            paint["seq"])
            return
        x_cells = int(bbox[2] // 128) - int(bbox[0] // 128) + 1
        y_cells = int(bbox[3] // 128) - int(bbox[1] // 128) + 1
        if x_cells * y_cells > 64:
            self.big_paints.append(paint)
            return
        cells = [(paint["page"], x, y)
                 for x in range(int(bbox[0] // 128),
                                int(bbox[2] // 128) + 1)
                 for y in range(int(bbox[1] // 128),
                                int(bbox[3] // 128) + 1)]
        self.paints.append(paint)
        for cell in cells:
            self.grid.setdefault(cell, []).append(paint)

    def paints_overlapping(self, page, bbox):
        found = {p["seq"]: p for p in self.big_paints
                 if p["page"] == page and _bbox_overlap(p["bbox"], bbox)
                 and not (p.get("inner")
                          and _bbox_contains(p["inner"], bbox))}
        if (int(bbox[2] // 128) - int(bbox[0] // 128) + 1) * \
                (int(bbox[3] // 128) - int(bbox[1] // 128) + 1) > 4096:
            for paint in self.paints:
                if paint["page"] == page \
                        and _bbox_overlap(paint["bbox"], bbox) \
                        and not (paint.get("inner")
                                 and _bbox_contains(paint["inner"],
                                                    bbox)):
                    found[paint["seq"]] = paint
            return [found[seq] for seq in sorted(found)]
        for x in range(int(bbox[0] // 128), int(bbox[2] // 128) + 1):
            for y in range(int(bbox[1] // 128),
                           int(bbox[3] // 128) + 1):
                for paint in self.grid.get((page, x, y), []):
                    if _bbox_overlap(paint["bbox"], bbox) and not (
                            paint.get("inner")
                            and _bbox_contains(paint["inner"], bbox)):
                        found[paint["seq"]] = paint
        return [found[seq] for seq in sorted(found)]

    def background(self, page, bbox, tight, seq):
        """Colour painted under bbox, white when nothing overlaps,
        None when unknown. A paint must cover the whole proof box
        to be the background; a paint overlapping only the proof
        box's margin (outside the tight glyph box) is ignored, a
        paint overlapping the tight box without covering the proof
        box makes the background unknown."""
        if bbox is None or page in self.paint_overflow:
            return None
        if not self.paints and not self.big_paints \
                and page not in self.bg_unknown_from:
            return (1.0, 1.0, 1.0, False)
        unknown_from = self.bg_unknown_from.get(page)
        bg = (1.0, 1.0, 1.0, False)
        unknown = False
        cover_seq = 0
        for paint in self.paints_overlapping(page, bbox):
            if paint["seq"] >= seq:
                continue
            if paint["opaque"] and paint["poly"] and \
                    _poly_covers_bbox(paint["poly"], bbox) and \
                    paint["clip_exact"] and paint["clip"] and \
                    _bbox_contains(paint["clip"], bbox):
                bg, unknown = paint["color"], paint["color"] is None
                cover_seq = paint["seq"]
            elif tight is None or _bbox_overlap(paint["bbox"], tight):
                unknown = True
        if unknown_from is not None and cover_seq < unknown_from < seq:
            unknown = True
        return None if unknown else bg

    def finish(self):
        """Later opaque rectangles covering a chunk hide it."""
        for chunk in self.chunks:
            if chunk["invisible"] or not chunk["bbox"]:
                continue
            for paint in self.paints_overlapping(chunk["page"],
                                                  chunk["bbox"]):
                if paint["seq"] > chunk["seq"] and paint["opaque"] \
                        and paint["poly"] \
                        and _poly_covers_bbox(paint["poly"],
                                              chunk["bbox"]) \
                        and paint["clip_exact"] and paint["clip"] \
                        and _bbox_contains(paint["clip"],
                                           chunk["bbox"]):
                    chunk["invisible"] = True
                    break
        return self

    @property
    def visible_text(self):
        return "\n".join(c["text"] for c in self.chunks
                         if not c["invisible"] and c["text"])

    @property
    def excluded_chars(self):
        return sum(len(c["text"]) for c in self.chunks
                   if c["invisible"])


def _pdf_initial_state(box):
    return {
        "ctm": _PDF_IDENTITY,
        "clip": box, "clip_exact": box is not None,
        "fill_color": (0.0, 0.0, 0.0, False),
        "stroke_color": (0.0, 0.0, 0.0, False),
        "fill_space": "DeviceGray", "stroke_space": "DeviceGray",
        "alpha_fill": 1.0, "alpha_stroke": 1.0,
        "blend_normal": True, "overprint": False,
        "line_width": 1.0,
        "font_name": None, "font_size": None,
        "render_mode": 0, "tz": 100.0, "tc": 0.0, "tw": 0.0,
        "tl": 0.0, "ts": 0.0,
        "forced_invisible": False,
        "oc_off": False,
        "xobject_scope": None,
        "font_scope": None,
        "form_stack": (),
    }


def _scan_pdf_groups(objects, groups, forms, path):
    scan = _PdfScan(objects, forms, path)
    for page, (streams, box, page_dict) in enumerate(groups):
        state = _pdf_initial_state(box)
        if page_dict is not None:
            # The page's own (or inherited) /Resources scope its
            # Do operators; the global form map is only for the
            # object-stream fallback, whose page dictionaries
            # are compressed and whose scope is unknowable.
            state["xobject_scope"] = _xobject_scope(
                objects, page_dict, inherit_parent=True) or {}
            state["font_scope"] = _font_scope(
                objects, page_dict, inherit_parent=True)
        marked = []
        for dict_bytes, stream in streams:
            _scan_pdf_stream(scan, _decode_stream(dict_bytes, stream,
                                                  path),
                             state, marked, page, 0)
    return scan.finish()


def _scan_pdf_stream(scan, content, state, marked, page, depth):
    """One content stream; `state`/`marked` carry across a page's
    stream array and into Form XObjects (copied there)."""
    stack = []
    saved = []
    text_matrix = line_matrix = _PDF_IDENTITY
    pos_uncertain = 0.0  # advance over-estimate of the last chunk
    path_points, path_rects, clip_pending = [], [], False
    path_subpaths, path_curve = 0, False

    def move_line(tx, ty):
        nonlocal text_matrix, line_matrix, pos_uncertain
        line_matrix = _mat_mul((1, 0, 0, 1, tx, ty), line_matrix)
        text_matrix = line_matrix
        pos_uncertain = 0.0

    def show(text, tj_adjust=0.0):
        nonlocal pos_uncertain
        if not text:
            return
        scan.total_chars += len(text)
        if scan.total_chars > MAX_TEXT_CHARS \
                or len(scan.chunks) > 1000000:
            raise DocumentError(
                f"{scan.path}: extracted text is over the "
                f"{MAX_TEXT_CHARS // (1024 * 1024)}MiB proof cap")
        if not state["font_name"]:
            scan.font_unknown = True
        chunk = _classify_pdf_text(scan, state, text, text_matrix,
                                   pos_uncertain, tj_adjust, page)
        pos_uncertain = chunk.pop("advance_upper")
        if state["render_mode"] in (4, 5, 6, 7):
            # Glyphs join the clip path; later clip proofs are void.
            state["clip"], state["clip_exact"] = None, False
        actual = next((entry for entry in reversed(marked)
                       if entry["actual"] is not None), None)
        if actual is not None:
            actual["has_text"] = True
            if chunk["invisible"]:
                actual["invisible_chars"] += len(text)
            else:
                actual["visible_inner"] = True
            if chunk["bbox"]:
                actual["bbox"] = chunk["bbox"] if not actual["bbox"] \
                    else _bbox_of([actual["bbox"][:2],
                                   actual["bbox"][2:],
                                   chunk["bbox"][:2],
                                   chunk["bbox"][2:]])
        else:
            scan.chunks.append(chunk)
        if not chunk["invisible"] and chunk["bbox"]:
            # Painted glyphs are an unknown-shaped background for
            # later text (white over black glyphs is not provably
            # white-on-white). The tight box, not the proof box:
            # the 2em/char proof width would make every following
            # line overlap the line above.
            scan.add_paint({
                "seq": scan.next_seq(), "page": page,
                "bbox": chunk.get("tight") or chunk["bbox"],
                "poly": None, "color": None,
                "opaque": False, "clip": state["clip"],
                "clip_exact": state["clip_exact"], "inner": None})

    for kind, value in _pdf_tokens(content):
        if kind != "op":
            stack.append((kind, value))
            continue
        op, operands = value, stack
        stack = []
        ns = [v for k, v in operands if k == "num"]
        if state.get("oc_off") and op not in ("BDC", "BMC", "EMC"):
            # Provably-off optional content is not rendered at
            # all: its text, paints, and graphics-state changes
            # (a clip or white colour set inside the layer) must
            # not leak into the visible page. Only marked-content
            # nesting is tracked so EMC restores correctly.
            continue
        if op == "q":
            saved.append(dict(state))
        elif op == "Q":
            if saved:
                state.clear()
                state.update(saved.pop())
        elif op == "cm" and len(ns) >= 6:
            state["ctm"] = _mat_mul(tuple(ns[-6:]), state["ctm"])
        elif op == "w" and ns:
            state["line_width"] = ns[-1]
        elif op == "gs" and names_of(operands):
            _apply_ext_gstate(scan, state, names_of(operands)[-1])
        elif op == "BT":
            text_matrix = line_matrix = _PDF_IDENTITY
            pos_uncertain = 0.0
        elif op == "Tf" and ns:
            state["font_size"] = ns[-1]
            font_names = names_of(operands)
            state["font_name"] = font_names[-1] if font_names else None
            if state["font_name"]:
                scan.fonts_used.add(state["font_name"])
            else:
                scan.font_unknown = True
        elif op in ("Tc", "Tw", "Tz", "TL", "Ts") and ns:
            state[{"Tc": "tc", "Tw": "tw", "Tz": "tz",
                   "TL": "tl", "Ts": "ts"}[op]] = ns[-1]
        elif op == "Tr" and ns:
            state["render_mode"] = int(ns[-1]) \
                if float(ns[-1]).is_integer() else -1
        elif op in ("Td", "TD") and len(ns) >= 2:
            if op == "TD":
                state["tl"] = -ns[-1]
            move_line(ns[-2], ns[-1])
        elif op == "Tm" and len(ns) >= 6:
            text_matrix = line_matrix = tuple(ns[-6:])
            pos_uncertain = 0.0
        elif op == "T*":
            move_line(0, -state["tl"])
        elif op in ("Tj", "'", '"'):
            text = next((v for k, v in reversed(operands)
                         if k == "str"), None)
            if op == '"':
                if len(ns) >= 2:
                    state["tw"], state["tc"] = ns[-2], ns[-1]
                move_line(0, -state["tl"])
            elif op == "'":
                move_line(0, -state["tl"])
            if text:
                show(text)
        elif op == "TJ":
            array = next((v for k, v in reversed(operands)
                          if k == "array"), None)
            if array:
                buf, adjust = "", 0.0
                for item_kind, item in array:
                    if item_kind == "str":
                        buf += item
                    else:
                        adjust += abs(item)
                        if item <= -250 and buf \
                                and not buf.endswith((" ", "\n")):
                            buf += " "
                if buf.strip():
                    show(buf, adjust)
        elif op in ("rg", "RG", "g", "G", "k", "K"):
            space = {"rg": "DeviceRGB", "RG": "DeviceRGB",
                     "g": "DeviceGray", "G": "DeviceGray",
                     "k": "DeviceCMYK", "K": "DeviceCMYK"}[op]
            color = _pdf_color(space, ns)
            if op.islower():
                state["fill_space"], state["fill_color"] = space, color
            else:
                state["stroke_space"] = space
                state["stroke_color"] = color
        elif op in ("cs", "CS") and names_of(operands):
            space = _pdf_color_space(scan, names_of(operands)[-1])
            initial = {"DeviceGray": (0.0, 0.0, 0.0, False),
                       "DeviceRGB": (0.0, 0.0, 0.0, False),
                       "DeviceCMYK": (0.0, 0.0, 0.0, False)}.get(space)
            if op == "cs":
                state["fill_space"], state["fill_color"] = space, initial
            else:
                state["stroke_space"] = space
                state["stroke_color"] = initial
        elif op in ("sc", "scn", "SC", "SCN"):
            if op.islower():
                state["fill_color"] = _pdf_color(state["fill_space"], ns)
            else:
                state["stroke_color"] = _pdf_color(
                    state["stroke_space"], ns)
        elif op in ("m", "l") and len(ns) >= 2:
            if op == "m":
                path_subpaths += 1
            path_points.append(_mat_point(state["ctm"], ns[-2], ns[-1]))
        elif op in ("c", "v", "y") and len(ns) >= 2:
            path_curve = True
            for i in range(0, len(ns) - 1, 2):
                path_points.append(_mat_point(state["ctm"],
                                              ns[i], ns[i + 1]))
        elif op == "re" and len(ns) >= 4:
            x, y, w, h = ns[-4:]
            corners = [_mat_point(state["ctm"], x + dx, y + dy)
                       for dx, dy in ((0, 0), (w, 0), (w, h), (0, h))]
            path_rects.append(corners)
            path_points.extend(corners)
        elif op in ("W", "W*"):
            clip_pending = True
        elif op in ("S", "s", "f", "F", "f*", "B", "B*", "b", "b*",
                    "n"):
            polygon = path_points if path_subpaths == 1 \
                and not path_curve and not path_rects \
                and len(path_points) >= 3 else None
            _paint_pdf_path(scan, state, page, op, path_points,
                            path_rects, clip_pending, polygon)
            path_points, path_rects, clip_pending = [], [], False
            path_subpaths, path_curve = 0, False
        elif op == "sh":
            _paint_pdf_shading(scan, state, page,
                               names_of(operands)[-1]
                               if names_of(operands) else None)
        elif op == "BI":
            scan.unsafe_cross = True
            scan.bg_unknown_from.setdefault(page, scan.next_seq())
        elif op == "Do" and names_of(operands):
            _do_xobject(scan, state, marked, page, depth,
                        names_of(operands)[-1])
        elif op in ("BDC", "BMC"):
            actual = next((v[0] for k, v in reversed(operands)
                           if k == "dict" and v[0] is not None), None)
            marked.append({"actual": actual, "visible_inner": False,
                           "has_text": False, "invisible_chars": 0,
                           "bbox": None, "seq": scan.next_seq(),
                           "prev_oc_off": state.get("oc_off", False)})
            if op == "BDC" and scan.bdc_oc_off(operands):
                state["oc_off"] = True
        elif op == "EMC":
            if marked:
                entry = marked.pop()
                state["oc_off"] = entry.get("prev_oc_off", False)
                if entry["actual"] is not None:
                    scan.total_chars += len(entry["actual"])
                    scan.chunks.append({
                        "text": entry["actual"],
                        "invisible": not entry["visible_inner"],
                        "bbox": entry["bbox"], "page": page,
                        "font": None, "actual": True,
                        "seq": entry["seq"]})
    return state


def names_of(operands):
    return [v for k, v in operands if k == "name"]


def _pdf_color_space(scan, name):
    if name in ("DeviceGray", "DeviceRGB", "DeviceCMYK", "Pattern"):
        return name
    spaces = set()
    for raw in scan.resource_map(b"ColorSpace").get(name, []):
        if raw is None:
            spaces.add(None)
            continue
        space = _entry_name(raw)
        if space is None:
            m = re.match(rb"\[\s*/([^\s/<>\[\]{}()%]+)", raw.strip())
            space = m.group(1).decode("latin-1") if m else None
        spaces.add(space if space in ("DeviceGray", "DeviceRGB",
                                      "DeviceCMYK", "Pattern")
                   else None)
    return spaces.pop() if len(spaces) == 1 else None


def _apply_ext_gstate(scan, state, name):
    parsed = [_gs_parsed(raw) for raw in scan.resource_map(b"ExtGState").get(name, [])]
    if not parsed or any(p is None for p in parsed) \
            or any(p != parsed[0] for p in parsed):
        state["alpha_fill"] = state["alpha_stroke"] = None
        state["blend_normal"] = False
        state["overprint"] = True
        return
    item = parsed[0]
    if item.get("smask"):
        state["alpha_fill"] = state["alpha_stroke"] = None
    if "alpha_fill" in item:
        state["alpha_fill"] = item["alpha_fill"]
    if "alpha_stroke" in item:
        state["alpha_stroke"] = item["alpha_stroke"]
    if "blend_normal" in item:
        state["blend_normal"] = item["blend_normal"]
    if "overprint" in item:
        state["overprint"] = item["overprint"]
    if "font" in item:
        font_name, font_size = item["font"]
        state["font_name"], state["font_size"] = font_name, font_size
        if font_name:
            scan.fonts_used.add(font_name)
        else:
            scan.font_unknown = True


def _paint_pdf_shading(scan, state, page, name):
    """`sh` fills the clip with a shading. Only an axial/radial
    shading extended both ways provably paints every point of an
    exact rectangular clip (an unextended shading leaves the area
    outside its band transparent); that is an opaque cover of
    unknown colour. Anything else makes the background unknown."""
    provable = False
    if name and state["clip"] is not None and state["clip_exact"] \
            and state["alpha_fill"] == 1.0 and state["blend_normal"] \
            and not state["overprint"]:
        raws = scan.resource_map(b"Shading").get(name, [])
        provable = bool(raws)
        for raw in raws:
            entries = _dict_entries(raw)
            extend = _resolve_entry(scan.objects,
                                    entries.get(b"Extend")) or b""
            if _entry_nums(entries.get(b"ShadingType")) not in (
                    [2.0], [3.0]) or extend.count(b"true") < 2 \
                    or b"false" in extend:
                provable = False
    if provable:
        clip = state["clip"]
        corners = [(clip[0], clip[1]), (clip[2], clip[1]),
                   (clip[2], clip[3]), (clip[0], clip[3])]
        scan.add_paint({
            "seq": scan.next_seq(), "page": page, "bbox": clip,
            "poly": corners, "color": None, "opaque": True,
            "clip": clip, "clip_exact": True, "inner": None})
    else:
        scan.bg_unknown_from.setdefault(page, scan.next_seq())


def _paint_pdf_path(scan, state, page, op, points, rects,
                    clip_pending, polygon=None):
    if clip_pending:
        if len(rects) == 1 and len(points) == 4:
            clip_box = _bbox_of(rects[0])
            axis = all(rects[0][i][0] == rects[0][(i + 1) % 4][0]
                       or rects[0][i][1] == rects[0][(i + 1) % 4][1]
                       for i in range(4))
            if clip_box[0] >= clip_box[2] or clip_box[1] >= clip_box[3]:
                state["clip"], state["clip_exact"] = (0, 0, 0, 0), True
            elif state["clip"] is None:
                state["clip"], state["clip_exact"] = clip_box, False
            else:
                old = state["clip"]
                state["clip"] = (max(old[0], clip_box[0]),
                                 max(old[1], clip_box[1]),
                                 min(old[2], clip_box[2]),
                                 min(old[3], clip_box[3]))
                state["clip_exact"] = state["clip_exact"] and axis
                if state["clip"][0] >= state["clip"][2] \
                        or state["clip"][1] >= state["clip"][3]:
                    state["clip"] = (0, 0, 0, 0)
                    state["clip_exact"] = True
        else:
            state["clip"], state["clip_exact"] = None, False
    if op == "n" or not points:
        return
    fill = op in ("f", "F", "f*", "B", "B*", "b", "b*")
    stroke = op in ("S", "s", "B", "B*", "b", "b*")
    opaque = state["alpha_fill"] == 1.0 and state["blend_normal"] \
        and not state["overprint"] and state["fill_space"] != "Pattern"
    if fill and len(rects) == 1 and len(points) == 4:
        for corners in rects:
            scan.add_paint({
                "seq": scan.next_seq(), "page": page,
                "bbox": _bbox_of(corners), "poly": corners,
                "color": state["fill_color"], "opaque": opaque,
                "clip": state["clip"],
                "clip_exact": state["clip_exact"], "inner": None})
    elif fill and polygon and op in ("f", "F", "B", "b"):
        # Single-subpath straight-line polygon, nonzero fill: a
        # text box whose corners satisfy every edge half-plane
        # lies in the polygon's kernel, so the cover/background
        # proofs that work for rectangles work here too. (Even-odd
        # fills and curves stay unknown-shaped.)
        scan.add_paint({
            "seq": scan.next_seq(), "page": page,
            "bbox": _bbox_of(polygon), "poly": list(polygon),
            "color": state["fill_color"], "opaque": opaque,
            "clip": state["clip"],
            "clip_exact": state["clip_exact"], "inner": None})
    elif fill:
        scan.add_paint({
            "seq": scan.next_seq(), "page": page,
            "bbox": _bbox_of(points), "poly": None, "color": None,
            "opaque": False, "clip": state["clip"],
            "clip_exact": state["clip_exact"], "inner": None})
    if stroke:
        scale = max(abs(state["ctm"][0]) + abs(state["ctm"][1]),
                    abs(state["ctm"][2]) + abs(state["ctm"][3]), 1e-9)
        grow = abs(state["line_width"]) * scale / 2
        bbox = _bbox_of(points)
        inner = None
        if rects and len(points) == 4 * len(rects) and len(rects) == 1:
            rb = _bbox_of(rects[0])
            inner = (rb[0] + grow, rb[1] + grow,
                     rb[2] - grow, rb[3] - grow)
            if inner[0] >= inner[2] or inner[1] >= inner[3]:
                inner = None
        scan.add_paint({
            "seq": scan.next_seq(), "page": page,
            "bbox": (bbox[0] - grow, bbox[1] - grow,
                     bbox[2] + grow, bbox[3] + grow),
            "poly": None, "color": None, "opaque": False,
            "clip": state["clip"], "clip_exact": state["clip_exact"],
            "inner": inner})


def _do_xobject(scan, state, marked, page, depth, name):
    scan.form_invocations += 1
    if scan.form_invocations > 100000:
        raise DocumentError(
            f"{scan.path}: PDF invokes XObjects over the 100000 "
            f"proof cap; refusing to prove text from it")
    scope = state.get("xobject_scope")
    if scope is not None:
        # Scoped resolution: only the form this page/form's own
        # /Resources name. A same-named form on another page is
        # not displayed here.
        target = scope.get(name)
        if target is None:
            scan.unsafe_cross = True
            scan.bg_unknown_from.setdefault(page, scan.next_seq())
            return
        obj_id, dict_bytes, stream = target
        if _entry_name(_dict_entries(dict_bytes).get(
                b"Subtype")) != "Form":
            candidates, raws = [], [dict_bytes]
        else:
            candidates, raws = [(obj_id, dict_bytes, stream)], None
    else:
        candidates = [(None, d, s)
                      for d, s in scan.forms.get(name, [])]
        raws = None
    if not candidates:
        if raws is None:
            raws = scan.resource_map(b"XObject").get(name, [])
        subtypes = set()
        for raw in raws:
            subtypes.add(_entry_name(_dict_entries(raw).get(b"Subtype"))
                         if raw else None)
        if subtypes != {"Image"}:
            # Unresolved XObject: it might carry text pdftotext
            # reads and this scan never sees.
            scan.unsafe_cross = True
            scan.bg_unknown_from.setdefault(page, scan.next_seq())
            return
        # An image paints the unit square under the CTM. With no
        # soft/colour-key mask and no image-mask stencil it is an
        # opaque rectangle of unknown colour: it covers earlier
        # text and is an unknown background for later text. A
        # masked image, or one in a layer that may be off, only
        # makes the background unknown.
        entries_list = [_dict_entries(raw) for raw in raws]
        if all(scan.entry_oc_off(entries) for entries in entries_list):
            return  # layer off: the image is not painted at all
        opaque_image = all(
            b"SMask" not in entries and b"Mask" not in entries
            and (entries.get(b"ImageMask") or b"").strip() != b"true"
            and b"OC" not in entries
            for entries in entries_list)
        if opaque_image:
            corners = [_mat_point(state["ctm"], x, y)
                       for x, y in ((0, 0), (1, 0), (1, 1), (0, 1))]
            scan.add_paint({
                "seq": scan.next_seq(), "page": page,
                "bbox": _bbox_of(corners), "poly": corners,
                "color": None,
                "opaque": state["alpha_fill"] == 1.0
                and state["blend_normal"] and not state["overprint"],
                "clip": state["clip"],
                "clip_exact": state["clip_exact"], "inner": None})
        else:
            scan.bg_unknown_from.setdefault(page, scan.next_seq())
        return
    if len(candidates) > 1:
        scan.unsafe_cross = True
    if depth >= 32:
        # Silently dropping a deeply nested form would let
        # not_contains pass on text the scan never read; fail
        # by name instead (the pdftotext cross-check catches
        # this and keeps pdftotext's text untouched).
        raise DocumentError(
            f"{scan.path}: PDF form XObjects nest over the "
            f"32-level proof cap; install poppler-utils "
            f"(pdftotext) to prove this PDF")
    for obj_id, dict_bytes, stream in candidates:
        if obj_id is not None and obj_id in state["form_stack"]:
            # Recursive form: its text was already extracted on
            # the way in; re-entering would only repeat it.
            scan.unsafe_cross = True
            continue
        entries = _dict_entries(dict_bytes)
        if scan.entry_oc_off(entries):
            continue  # layer off: this form is not painted
        matrix = _entry_nums(_resolve_entry(scan.objects,
                                            entries.get(b"Matrix")))
        form_box = _entry_nums(_resolve_entry(scan.objects,
                                              entries.get(b"BBox")))
        sub = dict(state)
        if matrix and len(matrix) == 6:
            sub["ctm"] = _mat_mul(tuple(matrix), state["ctm"])
        if form_box and len(form_box) == 4:
            corners = [_mat_point(sub["ctm"], x, y) for x, y in
                       ((form_box[0], form_box[1]),
                        (form_box[2], form_box[1]),
                        (form_box[2], form_box[3]),
                        (form_box[0], form_box[3]))]
            clip_box = _bbox_of(corners)
            # The BBox clip is an exact rectangle only when the
            # transform keeps it axis-aligned; a rotated form's
            # bbox over-approximates the real clip.
            axis = all(corners[i][0] == corners[(i + 1) % 4][0]
                       or corners[i][1] == corners[(i + 1) % 4][1]
                       for i in range(4))
            if sub["clip"] is None:
                sub["clip"] = clip_box
                sub["clip_exact"] = axis
            else:
                old = sub["clip"]
                sub["clip"] = (max(old[0], clip_box[0]),
                               max(old[1], clip_box[1]),
                               min(old[2], clip_box[2]),
                               min(old[3], clip_box[3]))
                sub["clip_exact"] = sub["clip_exact"] and axis
        if state["alpha_fill"] == 0 and state["alpha_stroke"] == 0:
            # The whole form is painted at alpha 0; an inner gs
            # cannot undo the group alpha.
            sub["forced_invisible"] = True
        form_scope = _xobject_scope(scan.objects, dict_bytes)
        if form_scope is not None:
            # The form's own /Resources shadow the caller's for
            # nested Do operators; without one it inherits them.
            sub["xobject_scope"] = form_scope
        font_scope = _font_scope(scan.objects, dict_bytes)
        if font_scope is not None:
            sub["font_scope"] = font_scope
        if obj_id is not None:
            sub["form_stack"] = state["form_stack"] + (obj_id,)
        _scan_pdf_stream(scan,
                         _decode_stream(dict_bytes, stream, scan.path),
                         sub, marked, page, depth + 1)


def _classify_pdf_text(scan, state, text, text_matrix, pos_uncertain,
                       tj_adjust, page):
    seq = scan.next_seq()
    size = state["font_size"]
    bbox = tight = None
    advance_upper = 0.0
    if size is not None and abs(size) != float("inf"):
        fs = abs(size)
        advance_upper = (len(text) * 2 * fs * abs(state["tz"]) / 100
                         + len(text) * abs(state["tc"])
                         + text.count(" ") * abs(state["tw"])
                         + tj_adjust / 1000 * fs)
        x_lo, x_hi = -pos_uncertain, advance_upper + pos_uncertain
        if size < 0 or state["tz"] < 0:
            x_lo, x_hi = -advance_upper - pos_uncertain, pos_uncertain
        if state["tc"] < 0 or state["tw"] < 0:
            x_lo -= advance_upper
        y_lo = -0.4 * fs + state["ts"]
        y_hi = 1.05 * fs + state["ts"]
        combined = _mat_mul(text_matrix, state["ctm"])
        bbox = _bbox_of([_mat_point(combined, x, y)
                         for x in (x_lo, x_hi) for y in (y_lo, y_hi)])
        tight_advance = (len(text) * 1.1 * fs * abs(state["tz"]) / 100
                         + len(text) * abs(state["tc"])
                         + text.count(" ") * abs(state["tw"])
                         + tj_adjust / 1000 * fs)
        tx_lo, tx_hi = -pos_uncertain, tight_advance + pos_uncertain
        if size < 0 or state["tz"] < 0:
            tx_lo, tx_hi = -tight_advance - pos_uncertain, pos_uncertain
        tight = _bbox_of([_mat_point(combined, x, y)
                          for x in (tx_lo, tx_hi)
                          for y in (-0.3 * fs + state["ts"],
                                    0.9 * fs + state["ts"])])
    if bbox is not None and not all(
            abs(v) != float("inf") and v == v for v in bbox + tight):
        bbox = tight = None
    font_scope = state.get("font_scope")
    chunk = {"text": text, "invisible": False, "bbox": bbox,
             "tight": tight, "font": state["font_name"],
             "font_raw": font_scope.get(state["font_name"])
             if font_scope is not None else None,
             "font_scoped": font_scope is not None,
             "page": page, "seq": seq, "advance_upper": advance_upper}
    mode = state["render_mode"]
    if state["forced_invisible"] or mode in (3, 7):
        chunk["invisible"] = True
        return chunk
    if bbox is not None and state["clip"] is not None:
        clip = state["clip"]
        if clip[0] >= clip[2] or clip[1] >= clip[3] \
                or not _bbox_overlap(bbox, clip):
            chunk["invisible"] = True
            return chunk
        # Glyphs outside the clip are not painted, so the proof
        # box is its intersection with the clip. Without this a
        # long needle's 2em/char over-estimate extends past the
        # page edge and no on-page cover/background could ever
        # prove anything about it. (An over-approximate clip
        # still yields an over-approximate box: sound.)
        bbox = (max(bbox[0], clip[0]), max(bbox[1], clip[1]),
                min(bbox[2], clip[2]), min(bbox[3], clip[3]))
        tight = (max(tight[0], clip[0]), max(tight[1], clip[1]),
                 min(tight[2], clip[2]), min(tight[3], clip[3])) \
            if tight is not None else None
        if tight is not None and (tight[0] > tight[2]
                                  or tight[1] > tight[3]):
            tight = bbox  # tight box fell outside the clip
        chunk["bbox"], chunk["tight"] = bbox, tight
    singular = size == 0 or state["tz"] == 0 \
        or text_matrix[0] * text_matrix[3] \
        - text_matrix[1] * text_matrix[2] == 0 \
        or state["ctm"][0] * state["ctm"][3] \
        - state["ctm"][1] * state["ctm"][2] == 0
    channels = []
    if mode in (0, 2, 4, 6):
        channels.append(("fill", state["fill_color"],
                         state["alpha_fill"]))
    if mode in (1, 2, 5, 6):
        channels.append(("stroke", state["stroke_color"],
                         state["alpha_stroke"]))
    if not channels:
        return chunk  # unknown render mode: counted
    if singular and all(kind == "fill" for kind, _c, _a in channels):
        chunk["invisible"] = True
        return chunk
    bg = None
    bg_known = False
    for _kind, color, alpha in channels:
        if alpha == 0:
            continue
        if singular and _kind == "fill":
            continue
        if not bg_known:
            bg = scan.background(page, bbox, tight, seq) \
                if state["blend_normal"] and not state["overprint"] \
                else None
            bg_known = True
        if not _pdf_colors_near(color, bg):
            return chunk  # one visible channel is enough
    chunk["invisible"] = True
    return chunk


def _font_encoding_safe(objects, raw) -> bool:
    """Simple-font encoding whose ASCII codes are the ASCII glyphs
    pdftotext prints. CID/Type0/Type3 fonts, ToUnicode maps,
    Differences encodings, and symbol fonts can print something
    else for the same codes, so string removal is unsafe there."""
    if raw is None:
        return False
    entries = _dict_entries(raw)
    if _entry_name(entries.get(b"Subtype")) in (
            "Type0", "CIDFontType0", "CIDFontType2", "Type3"):
        return False
    if b"ToUnicode" in entries:
        return False
    base = _entry_name(entries.get(b"BaseFont")) or ""
    if any(name in base for name in (
            "Symbol", "ZapfDingbats", "Wingdings", "Webdings")):
        return False
    encoding = entries.get(b"Encoding")
    if encoding is None:
        # A subset font (ABCDEF+Name) with no declared encoding
        # may number its glyphs arbitrarily; identity is only
        # provable for a full font's built-in encoding.
        return not re.match(r"[A-Z]{6}\+", base)
    return _entry_name(encoding) in (
        "WinAnsiEncoding", "StandardEncoding", "MacRomanEncoding",
        "PDFDocEncoding")


def _tounicode_map(objects, raw, path):
    """{code bytes: unicode str} from a font's /ToUnicode CMap,
    or None when absent/unparseable. bfchar/bfrange only; a code
    the map does not cover makes decoding fail, never guess."""
    entries = _dict_entries(raw)
    ref = _entry_ref(entries.get(b"ToUnicode"))
    if ref is None or ref not in objects or objects[ref][1] is None:
        return None
    try:
        cmap = _decode_stream(objects[ref][0], objects[ref][1], path)
    except DocumentError:
        return None
    mapping = {}

    def dst(hex_bytes):
        raw_dst = bytes.fromhex(hex_bytes.decode("ascii"))
        if len(raw_dst) % 2:
            raw_dst = b"\x00" + raw_dst
        return raw_dst.decode("utf-16-be", errors="strict")

    try:
        for section in re.findall(
                rb"beginbfchar(.*?)endbfchar", cmap, re.S):
            for src, target in re.findall(
                    rb"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>", section):
                mapping[bytes.fromhex(src.decode("ascii"))] = dst(target)
        for section in re.findall(
                rb"beginbfrange(.*?)endbfrange", cmap, re.S):
            for lo, hi, target in re.findall(
                    rb"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>\s*"
                    rb"<([0-9A-Fa-f]+)>", section):
                lo_b = bytes.fromhex(lo.decode("ascii"))
                hi_b = bytes.fromhex(hi.decode("ascii"))
                if len(lo_b) != len(hi_b) or len(lo_b) > 4:
                    return None
                start, end = int.from_bytes(lo_b, "big"), \
                    int.from_bytes(hi_b, "big")
                if end - start > 65536:
                    return None
                base = dst(target)
                if len(base) != 1:
                    return None
                for code in range(start, end + 1):
                    mapping[code.to_bytes(len(lo_b), "big")] = \
                        chr(ord(base) + code - start)
            for lo, hi, targets in re.findall(
                    rb"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>\s*"
                    rb"\[(.*?)\]", section, re.S):
                lo_b = bytes.fromhex(lo.decode("ascii"))
                start = int.from_bytes(lo_b, "big")
                for i, target in enumerate(re.findall(
                        rb"<([0-9A-Fa-f]+)>", targets)):
                    mapping[(start + i).to_bytes(len(lo_b), "big")] = \
                        dst(target)
    except (ValueError, UnicodeDecodeError):
        return None
    return mapping or None


# Glyph names a Differences encoding commonly uses, beyond
# single-character names and uniXXXX/uXXXXX forms.
_GLYPH_NAMES = {
    "space": " ", "hyphen": "-", "minus": "\u2212",
    "period": ".", "comma": ",", "colon": ":", "semicolon": ";",
    "exclam": "!", "question": "?", "quotesingle": "'",
    "quotedbl": '"', "quoteleft": "\u2018", "quoteright": "\u2019",
    "quotedblleft": "\u201c", "quotedblright": "\u201d",
    "parenleft": "(", "parenright": ")", "bracketleft": "[",
    "bracketright": "]", "braceleft": "{", "braceright": "}",
    "slash": "/", "backslash": "\\", "at": "@", "numbersign": "#",
    "dollar": "$", "percent": "%", "ampersand": "&",
    "asterisk": "*", "plus": "+", "equal": "=", "less": "<",
    "greater": ">", "underscore": "_", "bar": "|",
    "endash": "\u2013", "emdash": "\u2014", "bullet": "\u2022",
    "ellipsis": "\u2026", "fi": "\ufb01", "fl": "\ufb02",
    "ff": "\ufb00", "ffi": "\ufb03", "ffl": "\ufb04",
    "Euro": "\u20ac", "sterling": "\u00a3", "yen": "\u00a5",
    "cent": "\u00a2", "copyright": "\u00a9",
    "registered": "\u00ae", "trademark": "\u2122",
    "degree": "\u00b0", "plusminus": "\u00b1",
    "multiply": "\u00d7", "divide": "\u00f7",
}


def _glyph_name_text(name: str):
    if len(name) == 1:
        return name
    if name in _GLYPH_NAMES:
        return _GLYPH_NAMES[name]
    match = re.fullmatch(r"uni([0-9A-Fa-f]{4})", name)
    if match:
        return chr(int(match.group(1), 16))
    match = re.fullmatch(r"u([0-9A-Fa-f]{4,6})", name)
    if match and int(match.group(1), 16) <= 0x10FFFF:
        return chr(int(match.group(1), 16))
    return None


def _differences_decoder(objects, raw):
    """("diff", {code byte: text}) for a Differences encoding
    over a simple base encoding, or False. Codes the array
    does not remap keep their base-encoding identity for
    printable ASCII; anything else is unprovable."""
    entries = _dict_entries(raw)
    encoding = _resolve_entry(objects, entries.get(b"Encoding"))
    if not encoding or not encoding.strip().startswith(b"<<"):
        return False
    enc_entries = _dict_entries(encoding)
    base = _entry_name(enc_entries.get(b"BaseEncoding"))
    if base not in (None, "WinAnsiEncoding", "StandardEncoding",
                    "MacRomanEncoding", "PDFDocEncoding"):
        return False
    diffs = enc_entries.get(b"Differences")
    if not diffs:
        return False
    mapping = {}
    code = None
    for token in re.findall(rb"/[^\s/<>\[\]{}()%]+|\d+", diffs):
        if token.startswith(b"/"):
            if code is None or code > 255:
                return False
            text = _glyph_name_text(token[1:].decode("latin-1"))
            if text is None:
                return False
            mapping[bytes([code])] = text
            code += 1
        else:
            code = int(token)
    return ("diff", mapping) if mapping else False


def _font_decoder(objects, raw, path):
    """None = identity (simple ASCII encoding), dict = ToUnicode
    map, ("diff", map) = Differences encoding, False = cannot
    decode provably."""
    if raw is None:
        return False
    entries = _dict_entries(raw)
    if _entry_name(entries.get(b"Subtype")) == "Type3":
        return False
    if b"ToUnicode" in entries:
        return _tounicode_map(objects, raw, path) or False
    if _font_encoding_safe(objects, raw):
        return None
    return _differences_decoder(objects, raw)


def _chunk_decoder(objects, chunk, font_map, path, cache):
    """Decoder for one chunk, by its scoped font when known."""
    if chunk.get("actual") or chunk.get("predecoded"):
        return "predecoded"
    if chunk.get("font_raw") is not None:
        key = ("raw", chunk["font_raw"])
        if key not in cache:
            cache[key] = _font_decoder(objects, chunk["font_raw"],
                                       path)
        return cache[key]
    if chunk.get("font_scoped"):
        # Named font not in the page's resources: a reader
        # substitutes a default font and shows the codes.
        return None
    name = chunk.get("font")
    if not name:
        return None  # no Tf: identity, as before
    if name not in cache:
        candidates = font_map.get(name, [])
        decoded = [_font_decoder(objects, raw, path)
                   for raw in candidates]
        cache[name] = decoded[0] if decoded and all(
            d == decoded[0] for d in decoded) else \
            None if not decoded else False
    return cache[name]


def _decode_chunk_text(chunk, decoder):
    """Chunk text as pdftotext prints it, or None when unprovable."""
    if chunk.get("actual") or chunk.get("predecoded"):
        return chunk["text"]
    if decoder is False:
        return None
    if decoder is None:
        return chunk["text"]
    if isinstance(decoder, tuple):  # Differences encoding
        mapping = decoder[1]
        out = []
        for char in chunk["text"]:
            code = ord(char)
            if code <= 255 and bytes([code]) in mapping:
                out.append(mapping[bytes([code])])
            elif 32 <= code < 127 or char in "\n\t":
                out.append(char)
            else:
                return None
        return "".join(out)
    try:
        raw = chunk["text"].encode("latin-1")
    except UnicodeEncodeError:
        return None
    out, i = [], 0
    max_len = max(len(code) for code in decoder)
    while i < len(raw):
        for length in range(min(max_len, len(raw) - i), 0, -1):
            code = raw[i:i + length]
            if code in decoder:
                out.append(decoder[code])
                i += length
                break
        else:
            return None
    return "".join(out)


def _segmentable(needle, visible) -> bool:
    """Needle is a concatenation of visible chunks: the occurrence
    in pdftotext output might be those visible chunks joined, not
    the invisible chunk, so removal could mangle visible text."""
    pieces = {shown.strip() for shown in visible if shown.strip()}
    reachable = {0}
    for pos in range(len(needle)):
        if pos not in reachable:
            continue
        for piece in pieces:
            if needle.startswith(piece, pos):
                reachable.add(pos + len(piece))
    return len(needle) in reachable


def _raw_dict_entries(dict_bytes):
    """Top-level {key_bytes: (kind, value)} of a PDF dictionary,
    keeping string values (which _dict_entries strips): kind is
    str/name/num/ref/array/dict/bool, value decoded for str and
    name, raw bytes for array/dict, int for ref."""
    entries = {}
    if not dict_bytes:
        return entries
    data = dict_bytes
    start = data.find(b"<<")
    if start == -1:
        return entries
    pos, depth = start + 2, 1
    while pos < len(data) and depth == 1:
        while pos < len(data) and data[pos] in b" \t\r\n\x0c\x00":
            pos += 1
        if data[pos:pos + 2] == b">>":
            break
        match = re.match(rb"/([^\s/<>\[\]{}()%]+)", data[pos:])
        if not match:
            pos += 1
            continue
        key, pos = match.group(1), pos + match.end()
        while pos < len(data) and data[pos] in b" \t\r\n\x0c\x00":
            pos += 1
        value, pos = _raw_value(data, pos)
        if key not in entries:
            entries[key] = value
    return entries


def _raw_value(data: bytes, pos: int):
    """((kind, value), end_pos) for one PDF value at pos."""
    if pos >= len(data):
        return ("none", None), pos
    if data[pos:pos + 2] == b"<<":
        depth, i = 0, pos
        while i < len(data):
            if data[i:i + 2] == b"<<":
                depth += 1
                i += 2
            elif data[i:i + 2] == b">>":
                depth -= 1
                i += 2
                if depth == 0:
                    break
            elif data[i] == 0x28:
                i = _literal_string_end(data, i)
            elif data[i] == 0x25:
                end = data.find(b"\n", i)
                i = len(data) if end == -1 else end
            else:
                i += 1
        return ("dict", data[pos:i]), i
    if data[pos:pos + 1] == b"[":
        depth, i = 0, pos
        while i < len(data):
            if data[i] == 0x28:
                i = _literal_string_end(data, i)
                continue
            if data[i:i + 2] in (b"<<", b">>"):
                i += 2
                continue
            if data[i] == 0x5B:
                depth += 1
            elif data[i] == 0x5D:
                depth -= 1
                if depth == 0:
                    i += 1
                    break
            i += 1
        return ("array", data[pos:i]), i
    if data[pos] == 0x28:
        end = _literal_string_end(data, pos)
        return ("str", _pdf_unescape_inner(data[pos + 1:end - 1])), end
    if data[pos] == 0x3C:
        end = data.find(b">", pos)
        if end == -1:
            return ("str", ""), len(data)
        digits = re.sub(rb"\s+", b"", data[pos + 1:end])
        if len(digits) % 2:
            digits += b"0"
        try:
            raw = bytes.fromhex(digits.decode("ascii"))
        except (ValueError, UnicodeDecodeError):
            raw = b""
        return ("str", _pdf_bytes_to_str(raw)), end + 1
    match = re.match(
        rb"/([^\s/<>\[\]{}()%]+)"
        rb"|(\d+)\s+\d+\s+R"
        rb"|([+-]?(?:\d+\.?\d*|\.\d+))"
        rb"|(true|false|null)"
        rb"|[^\s/<>\[\]{}()%]+", data[pos:])
    if not match:
        return ("none", None), pos + 1
    end = pos + match.end()
    if match.group(1) is not None:
        name = re.sub(rb"#([0-9A-Fa-f]{2})",
                      lambda mm: bytes([int(mm.group(1), 16)]),
                      match.group(1))
        return ("name", name.decode("latin-1")), end
    if match.group(2) is not None:
        return ("ref", int(match.group(2))), end
    if match.group(3) is not None:
        return ("num", float(match.group(3))), end
    if match.group(4) is not None:
        return ("bool", match.group(4) == b"true"), end
    return ("other", match.group(0).decode("latin-1")), end


def _resolve_raw(objects, entry):
    """Raw dict entry with an indirect reference resolved to the
    referenced object's value (/V 30 0 R, /Opt 31 0 R)."""
    kind, value = entry
    if kind == "ref":
        target = objects.get(value)
        if target is not None:
            resolved, _pos = _raw_value(target[0].strip(), 0)
            return resolved
    return entry


def _raw_str(objects, entry):
    """String value of a raw dict entry, resolving an indirect
    string object (/DA 30 0 R), else None."""
    kind, value = entry
    if kind == "str":
        return value
    if kind == "ref":
        target = objects.get(value)
        if target is not None:
            (kind, value), _pos = _raw_value(target[0].strip(), 0)
            if kind == "str":
                return value
    return None


def _acroform_info(objects):
    """(NeedAppearances, default DA) from the catalog /AcroForm.

    NeedAppearances true tells the reader to regenerate every
    widget appearance from the field value, so a stale
    appearance stream is not what displays; the AcroForm /DA is
    the default appearance string fields inherit when neither
    the widget nor its parent field declares one."""
    catalogs = [d for d, _s in objects.values()
                if re.search(rb"/Type\s*/Catalog" + _NAME_END,
                             _strip_pdf_noise(d))]
    if len(catalogs) != 1:
        return False, None
    # Raw entries, not _dict_entries: the noise stripper would
    # empty the /DA string inside an inline /AcroForm dict.
    kind, value = _raw_dict_entries(catalogs[0]).get(
        b"AcroForm", (None, None))
    if kind == "ref":
        entry = objects.get(value)
        acro = _raw_dict_entries(entry[0]) if entry else {}
    elif kind == "dict":
        acro = _raw_dict_entries(value)
    else:
        acro = {}
    need = acro.get(b"NeedAppearances", (None, None))[1] is True
    return need, _raw_str(objects, acro.get(b"DA", (None, None)))


def _pdf_annotation_chunks(objects, path, forms):
    """(chunks, font_unknown) for annotation text a reader
    displays: appearance-stream text of every annotation on a
    displayed page (pdftotext prints it for any subtype), plus
    generated FreeText /Contents and widget field text when
    there is no appearance stream — or when the AcroForm sets
    NeedAppearances, which makes the reader regenerate widget
    appearances from the field value instead of painting the
    stale stream. Generated field text is what the reader
    paints: a choice field's /Opt display strings (the export
    /V is not shown), asterisks for a password field, a button
    caption (/MK /CA). Hidden (F bit 2) and
    no-view (bit 32) annotations, zero-area or fully off-page
    rectangles, and annotations in an off optional-content
    layer display nothing. Sticky-note/markup /Contents, link
    targets, and outline/metadata text are not page text."""
    need_appearances, acro_da = _acroform_info(objects)
    page_dicts = _page_tree_leaves(objects)
    if page_dicts is None:
        page_dicts = [d for d, _s in objects.values()
                      if re.search(rb"/Type\s*/Page" + _NAME_END,
                                   _strip_pdf_noise(d))]
    scan = _PdfScan(objects, forms, path)
    chunks = []
    annot_index = 0
    for page_dict in page_dicts or []:
        entries = _dict_entries(page_dict)
        annots_raw = _resolve_entry(objects, entries.get(b"Annots"))
        if not annots_raw:
            continue
        page_box = _page_box(objects, page_dict)
        for ref in _entry_refs(annots_raw):
            entry = objects.get(ref)
            if entry is None:
                continue
            annot_index += 1
            page_id = 1000000 + annot_index
            raw = _raw_dict_entries(entry[0])
            flags = raw.get(b"F", ("num", 0))[1]
            # F bit 1 invisible, bit 2 hidden, bit 32 no-view: the
            # reader paints none of them (bit 4 print-only and
            # bit 256 toggle-no-view still display on screen).
            # Undisplayed annotations still yield invisible chunks:
            # pdftotext prints them, and the cross-check can only
            # remove a string it knows is invisible-only.
            undisplayed = bool(
                isinstance(flags, float)
                and int(flags) & (1 | 2 | 32))
            if scan.entry_oc_off(_dict_entries(entry[0])):
                undisplayed = True
            rect = None
            if raw.get(b"Rect", (None, None))[0] == "array":
                nums = _entry_nums(raw[b"Rect"][1])
                if nums and len(nums) == 4:
                    rect = (min(nums[0], nums[2]),
                            min(nums[1], nums[3]),
                            max(nums[0], nums[2]),
                            max(nums[1], nums[3]))
            if rect is not None and (
                    rect[0] >= rect[2] or rect[1] >= rect[3]
                    or (page_box is not None
                        and not _bbox_overlap(rect, page_box))):
                undisplayed = True
            subtype = raw.get(b"Subtype", (None, None))[1]
            appearance = None if (need_appearances
                                  and subtype == "Widget") else \
                _annotation_appearance(objects, raw)
            if appearance is not None:
                dict_bytes, stream = appearance
                ap_entries = _dict_entries(dict_bytes)
                box_nums = _entry_nums(_resolve_entry(
                    objects, ap_entries.get(b"BBox")))
                box = tuple(box_nums) if box_nums \
                    and len(box_nums) == 4 else None
                if box is None and rect is not None:
                    box = (0, 0, rect[2] - rect[0],
                           rect[3] - rect[1])
                state = _pdf_initial_state(box)
                state["xobject_scope"] = _xobject_scope(
                    objects, dict_bytes) or {}
                state["font_scope"] = _font_scope(objects, dict_bytes)
                before = len(scan.chunks)
                _scan_pdf_stream(
                    scan, _decode_stream(dict_bytes, stream, path),
                    state, [], page_id, 0)
                scan.finish()  # cover paints inside the appearance
                if undisplayed:
                    for chunk in scan.chunks[before:]:
                        chunk["invisible"] = True
                chunks.extend(scan.chunks[before:])
                del scan.chunks[before:]
                continue
            # No appearance stream: the reader generates one
            # from FreeText contents or the field value.
            texts, da, interior = [], None, None
            if subtype == "FreeText":
                if raw.get(b"Contents", (None, None))[0] == "str":
                    texts = [raw[b"Contents"][1]]
                da = raw.get(b"DA", (None, None))[1]
                interior = raw.get(b"IC", (None, None))[1]
            elif subtype == "Widget":
                value, da = _field_value(objects, raw)
                texts = value
                if da is None:
                    da = acro_da
            if not texts:
                continue
            invisible = undisplayed or _da_invisible(da, interior)
            font_match = re.search(r"/([^\s/]+)\s+[\d.]+\s+Tf",
                                   da or "")
            for text in texts:
                if text and text.strip():
                    chunks.append({
                        "text": text, "invisible": invisible,
                        "bbox": rect, "page": page_id,
                        "font": font_match.group(1)
                        if font_match else None,
                        "predecoded": True,
                        "seq": scan.next_seq()})
    return chunks, scan.font_unknown


def _annotation_appearance(objects, raw):
    """(dict, stream) of an annotation's normal appearance."""
    kind, value = raw.get(b"AP", (None, None))
    if kind == "ref":
        entry = objects.get(value)
        if entry is None:
            return None
        ap_raw = _raw_dict_entries(entry[0])
    elif kind == "dict":
        ap_raw = _raw_dict_entries(value)
    else:
        return None
    kind, value = ap_raw.get(b"N", (None, None))
    if kind == "dict":
        # Button appearance states: /AS names the shown state.
        state_name = raw.get(b"AS", (None, None))[1]
        states = _raw_dict_entries(value)
        chosen = states.get(
            state_name.encode("latin-1") if state_name else b"")
        if chosen is None and len(states) == 1:
            chosen = next(iter(states.values()))
        if chosen is None:
            return None
        kind, value = chosen
    if kind != "ref":
        return None
    entry = objects.get(value)
    if entry is None or entry[1] is None:
        return None
    return entry


def _pdf_array_items(raw: bytes) -> list:
    """[(kind, value)] of a PDF array's top-level items, nested
    arrays as ("array", [items]) — the structure /V and /Opt
    carry, which the flat content tokenizer loses."""
    items = []
    pos, end = 1, len(raw) - 1
    while pos < end:
        while pos < end and raw[pos] in b" \t\r\n\x0c\x00":
            pos += 1
        if pos >= end:
            break
        (kind, value), pos = _raw_value(raw, pos)
        if kind == "array":
            value = _pdf_array_items(value)
        items.append((kind, value))
    return items


def _field_value(objects, raw):
    """([displayed strings], DA string) for a widget, following
    the /Parent field chain for inherited /V, /DA, /FT, /Ff and
    /Opt. The displayed text is not always /V: a choice field
    paints the /Opt display string paired with its export /V
    (a list box paints every option), a password text field
    paints asterisks, and a pushbutton paints its /MK /CA
    caption."""
    value, da, ftype, flags, options, caption = \
        None, None, None, None, None, None
    current, seen = raw, set()
    for _ in range(16):
        if value is None and b"V" in current:
            kind, val = _resolve_raw(objects, current[b"V"])
            if kind == "str":
                value = [val]
            elif kind == "array":
                value = [item for k, item in _pdf_array_items(val)
                         if k == "str"]
            else:
                value = []  # button state name / signature dict
        if da is None:
            da = _raw_str(objects, current.get(b"DA", (None, None)))
        if ftype is None:
            kind, val = _resolve_raw(
                objects, current.get(b"FT", (None, None)))
            if kind == "name":
                ftype = val
        if flags is None:
            kind, val = _resolve_raw(
                objects, current.get(b"Ff", (None, None)))
            if kind == "num":
                flags = int(val)
        if options is None:
            kind, val = _resolve_raw(
                objects, current.get(b"Opt", (None, None)))
            if kind == "array":
                options = []
                for kind, item in _pdf_array_items(val):
                    if kind == "str":
                        options.append((item, item))
                    elif kind == "array":
                        pair = [text for k, text in item
                                if k == "str"]
                        if len(pair) >= 2:
                            options.append((pair[0], pair[1]))
                        elif pair:
                            options.append((pair[0], pair[0]))
        if caption is None:
            kind, val = _resolve_raw(
                objects, current.get(b"MK", (None, None)))
            if kind == "dict":
                mk = _raw_dict_entries(val)
                caption = _raw_str(
                    objects, mk.get(b"CA", (None, None)))
        parent = current.get(b"Parent", (None, None))
        if parent[0] != "ref" or parent[1] in seen:
            break
        seen.add(parent[1])
        entry = objects.get(parent[1])
        if entry is None:
            break
        current = _raw_dict_entries(entry[0])
    value = value or []
    flags = flags or 0
    if ftype == "Tx" and flags & 8192:  # password: asterisks
        return ["*" * len(text) for text in value if text], da
    if ftype == "Ch" and options:
        if flags & 131072:  # combo box: the selected display
            display = dict(options)
            return [display.get(text, text) for text in value], da
        return [shown for _export, shown in options], da
    if ftype == "Btn" and caption:
        return [caption], da
    return value, da


def _da_invisible(da, interior_raw) -> bool:
    """Default-appearance colour near-identical to the
    annotation interior (or the default white) is invisible
    generated text; anything unparseable counts."""
    if not da:
        return False
    colour = None
    for match in re.finditer(
            r"([\d.]+)\s+([\d.]+)\s+([\d.]+)\s+rg\b"
            r"|([\d.]+)\s+g\b"
            r"|([\d.]+)\s+([\d.]+)\s+([\d.]+)\s+([\d.]+)\s+k\b",
            da):
        groups = [g for g in match.groups() if g is not None]
        nums = [float(g) for g in groups]
        space = "DeviceRGB" if len(nums) == 3 else \
            "DeviceGray" if len(nums) == 1 else "DeviceCMYK"
        colour = _pdf_color(space, nums)
    if colour is None:
        return False
    background = (1.0, 1.0, 1.0, False)
    if interior_raw:
        nums = _entry_nums(interior_raw)
        if nums and len(nums) in (1, 3, 4):
            space = {1: "DeviceGray", 3: "DeviceRGB",
                     4: "DeviceCMYK"}[len(nums)]
            background = _pdf_color(space, nums) or background
    return _pdf_colors_near(colour, background)


def _pdf_dynamic_content(objects, trailer):
    """Reason string when the PDF's displayed text is generated
    at open time rather than stored in page content: an XFA
    form (the reader renders the XFA template/datasets, not the
    AcroForm fallback pdftotext reads), document-level
    JavaScript (runs on open), or a JavaScript OpenAction /
    additional-action-on-open (catalog or page), which can set
    field values or toggle layers before anything is shown.
    Static extraction cannot prove that text, so the document
    is refused by name instead of passing not_contains over
    text nobody extracted. Interaction-only JavaScript (field/
    annotation actions) does not change the initial rendering
    and is not refused."""
    def _entries(raw):
        return _dict_entries(_resolve_entry(objects, raw))

    def _action_is_js(raw, depth=0):
        if raw is None or depth > 8:
            return False
        entries = _entries(raw)
        if _entry_name(entries.get(b"S")) == "JavaScript":
            return True
        nxt = entries.get(b"Next")
        if nxt:
            return any(_action_is_js(
                f"{ref} 0 R".encode(), depth + 1)
                for ref in _entry_refs(nxt)) or _action_is_js(
                    nxt, depth + 1)
        return False

    def _open_action_is_js(entries):
        if _action_is_js(entries.get(b"OpenAction")):
            return True
        aa = _entries(entries.get(b"AA"))
        return _action_is_js(aa.get(b"O"))

    catalogs = []
    root_ref = _entry_ref(
        _dict_entries(trailer).get(b"Root"))
    if root_ref is not None and root_ref in objects:
        catalogs.append(objects[root_ref][0])
    else:
        catalogs = [d for d, _stream in objects.values()
                    if _entry_name(_dict_entries(d).get(b"Type"))
                    == "Catalog"]
    for catalog in catalogs:
        entries = _dict_entries(catalog)
        acro = _entries(entries.get(b"AcroForm"))
        if acro.get(b"XFA") is not None:
            return "an XFA form"
        names = _entries(entries.get(b"Names"))
        if names.get(b"JavaScript") is not None:
            return "document-level JavaScript"
        if _open_action_is_js(entries):
            return "a JavaScript open action"
    page_dicts = _page_tree_leaves(objects)
    if page_dicts is None:
        page_dicts = [d for d, _stream in objects.values()
                      if _entry_name(_dict_entries(d).get(b"Type"))
                      == "Page"]
    for page in page_dicts or []:
        if _open_action_is_js(_dict_entries(page)):
            return "a JavaScript open action"
    return None


def _pdf_pdftotext_crosscheck(path: str, text: str):
    """Remove provably invisible strings from pdftotext output.

    pdftotext has no colour/render-mode option (probed: -layout,
    -raw, -bbox, -cropbox all print white-on-white, mode-3, alpha-0,
    covered, and zero-size text; only fully off-MediaBox text is
    dropped), so the content streams are scanned here and each
    invisible string is removed from the pdftotext text — but only
    when removal is provably safe: page content identified by
    /Contents references (not the object-stream fallback), every
    font used has a simple ASCII encoding, no unresolved XObject or
    inline image hid text from the scan, the string is plain ASCII,
    no visible chunk contains it or is contained in it, and the
    occurrence stands alone (not inside a larger word). Anything
    else keeps the pdftotext text untouched. Returns
    (text, characters_removed); never raises."""
    try:
        if os.path.getsize(path) > MAX_MINIMAL_PDF_BYTES:
            return text, 0
        with open(path, "rb") as fh:
            data = fh.read()
        if b"%%EOF" not in data[-4096:]:
            return text, 0
        objects, trailer = _pdf_objects(data)
        if re.search(rb"/Encrypt" + _NAME_END,
                     _strip_pdf_noise(trailer)) or any(
                re.search(rb"/Type\s*/XRef" + _NAME_END, stripped)
                and re.search(rb"/Encrypt" + _NAME_END, stripped)
                for stripped in (_strip_pdf_noise(d)
                                 for d, _s in objects.values())):
            return text, 0
        groups, via_refs = _page_groups(objects, path)
        if not via_refs:
            return text, 0
        forms = _form_xobjects(objects)
        scan = _scan_pdf_groups(objects, groups, forms, path)
        # pdftotext also prints visible annotation appearance /
        # FreeText / field text, white-on-white included; those
        # chunks join the scan so invisible ones can be removed
        # and visible ones protect identical strings.
        annot_chunks, annot_unknown = _pdf_annotation_chunks(
            objects, path, forms)
        scan.chunks.extend(annot_chunks)
        if scan.unsafe_cross or scan.font_unknown or annot_unknown \
                or scan.total_chars > MAX_TEXT_CHARS:
            return text, 0
        font_map = _resource_map(objects, b"Font")
        cache = {}
        decoded_chunks = []
        for chunk in scan.chunks:
            decoder = _chunk_decoder(objects, chunk, font_map,
                                     path, cache)
            if decoder is False:
                return text, 0
            decoded = _decode_chunk_text(chunk, decoder)
            if decoded is None:
                return text, 0
            decoded_chunks.append((decoded, chunk["invisible"]))
        visible = [shown for shown, invisible_flag in decoded_chunks
                   if not invisible_flag and shown.strip()]
        invisible = {}
        for shown, invisible_flag in decoded_chunks:
            if invisible_flag:
                invisible[shown] = invisible.get(shown, 0) + 1
        if len(invisible) * max(len(text), 1) > 200_000_000:
            return text, 0
        removed = 0
        for needle in sorted(invisible, key=len, reverse=True):
            if not needle or needle != needle.strip() \
                    or not re.fullmatch(r"[A-Za-z0-9 .,_:;!?()'/-]+",
                                        needle):
                continue
            if any(needle in shown for shown in visible) \
                    or _segmentable(needle, visible):
                continue
            pattern = re.compile(r"(?<![A-Za-z0-9])"
                                 + re.escape(needle)
                                 + r"(?![A-Za-z0-9])")
            text, count = pattern.subn("\n", text,
                                       count=invisible[needle])
            removed += count * len(needle)
            # pdftotext joins adjacent chunks with no space
            # (HiddenQShownQ): an occurrence directly against a
            # visible chunk is that invisible chunk, not part of a
            # larger visible word.
            remaining = invisible[needle] - count
            while remaining > 0:
                hit = None
                for match in re.finditer(re.escape(needle), text):
                    before = text[:match.start()]
                    after = text[match.end():]
                    if any(before.endswith(shown.strip())
                           or after.startswith(shown.strip())
                           for shown in visible if shown.strip()):
                        hit = match
                        break
                if hit is None:
                    break
                text = text[:hit.start()] + "\n" + text[hit.end():]
                removed += len(needle)
                remaining -= 1
        return text, removed
    except Exception:
        return text, 0


# ----------------------------------------------------------- DOCX/XLSX ---

def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def _ns(tag: str) -> str:
    """Namespace URI of an ElementTree tag ('' when unnamespaced).

    Local-name matching alone lets a foreign-namespace element
    (<evil:t>needle</evil:t> inside a real run, <evil:vanish/> in
    rPr, <evil:headerReference/> pulling in an orphan part) pose
    as Word/Excel markup a reader ignores. Elements only count in
    the namespace of their part's root element — which keeps the
    unnamespaced minimal-generator files working while mixed-
    namespace injections do not."""
    if isinstance(tag, str) and tag.startswith("{"):
        return tag[1:].split("}", 1)[0]
    return ""


def _attr(elem, name: str):
    # Prefer unnamespaced, then same-namespace attributes: a
    # foreign-namespace attribute spelled like the real one
    # (evil:val="false" next to w:vanish) must not win by order.
    # Other-namespace attributes are still honoured last (r:id on
    # a w:headerReference is legitimate), except w:val-style
    # toggles, where a foreign val is never the real setting.
    elem_ns = _ns(elem.tag)
    fallback = None
    for key, value in elem.attrib.items():
        if _local(key) != name:
            continue
        if _ns(key) in ("", elem_ns):
            return value
        if name != "val" and fallback is None:
            fallback = value
    return fallback


def _toggle_on(elem) -> bool:
    """OOXML on/off property: presence means on unless w:val says off."""
    val = _attr(elem, "val")
    return val is None or val.strip().lower() not in (
        "0", "false", "off", "none", "no")


def _truthy(val) -> bool:
    return val is not None and val.strip().lower() in ("1", "true", "on")


class _OfficeZip:
    """Zip reader for DOCX/XLSX with corrupt-archive errors named as
    DocumentError and uncompressed-size caps on every part read."""

    def __init__(self, path, fmt: str):
        # path is a filesystem path, or raw bytes for a nested
        # DOCX altChunk part already read under the size caps.
        self.path = path if isinstance(path, str) \
            else "<embedded document>"
        self.fmt = fmt
        source = io.BytesIO(bytes(path)) \
            if isinstance(path, (bytes, bytearray)) else path
        if not zipfile.is_zipfile(source):
            raise DocumentError(
                f"{self.path} is not a valid {fmt.upper()} "
                f"(not a zip archive)")
        try:
            self.zf = zipfile.ZipFile(source)
        except (zipfile.BadZipFile, OSError) as exc:
            raise DocumentError(
                f"{path} is not a valid {fmt.upper()}: {exc}") from exc
        self.names = self.zf.namelist()
        if len(self.names) > MAX_ZIP_ENTRIES:
            self.zf.close()
            raise DocumentError(
                f"{path} has {len(self.names)} zip entries, over the "
                f"{MAX_ZIP_ENTRIES} proof cap")
        # Duplicate parts are ambiguous even when spelled differently
        # (./word/document.xml, word//document.xml, backslashes):
        # readers that normalise paths may open either copy.
        seen = {}
        for name in self.names:
            if name.endswith("/"):
                continue
            norm = posixpath.normpath(name.replace("\\", "/")).lstrip("/")
            if norm in seen:
                self.zf.close()
                raise DocumentError(
                    f"{path} has duplicate {norm} parts; ambiguous "
                    f"document, refusing to guess which one is real")
            seen[norm] = name
        # A .docx/.xlsx cannot carry macros or ActiveX: a
        # vbaProject/activeX part means the file is really a
        # macro-enabled document wearing a macro-free extension,
        # and code in it can rewrite the displayed text on open.
        # Refuse by name rather than prove the static text.
        for name in self.names:
            base = posixpath.basename(name.replace("\\", "/")) \
                .lower()
            if base in ("vbaproject.bin", "vbadata.xml") \
                    or "/activex/" in ("/" + name.replace(
                        "\\", "/").lower()):
                self.zf.close()
                raise DocumentError(
                    f"{path} is not a valid {fmt.upper()} (it "
                    f"carries a macro/ActiveX part {name}; a "
                    f"macro-enabled document cannot prove its "
                    f"displayed text statically)")
        self._total = 0
        # {part: {prefix: uri or None}} namespace bindings seen in
        # parsed parts; None = prefix rebound to a second URI
        # somewhere in the part (scope is lost, so it is ambiguous).
        # mc:Choice Requires names prefixes, and whether Word
        # understands one depends on the URI it is bound to.
        self.ns_decls = {}

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.zf.close()
        return False

    def read(self, name: str) -> bytes:
        infos = [i for i in self.zf.infolist() if i.filename == name]
        if not infos:
            raise DocumentError(
                f"{self.path} is a corrupt {self.fmt.upper()} "
                f"(missing part {name})")
        info = infos[0]
        if info.file_size > MAX_PART_BYTES:
            raise DocumentError(
                f"{self.path}: part {name} expands to "
                f"{info.file_size} bytes, over the "
                f"{MAX_PART_BYTES // (1024 * 1024)}MiB proof cap")
        try:
            with self.zf.open(info) as fh:
                raw = fh.read(MAX_PART_BYTES + 1)
        except (zipfile.BadZipFile, RuntimeError, NotImplementedError,
                zlib.error, EOFError, OSError) as exc:
            # Bad CRC, encrypted part, unsupported compression, ...
            raise DocumentError(
                f"{self.path} is a corrupt {self.fmt.upper()} "
                f"(part {name}: {exc})") from exc
        if len(raw) > MAX_PART_BYTES:
            raise DocumentError(
                f"{self.path}: part {name} expands past the "
                f"{MAX_PART_BYTES // (1024 * 1024)}MiB proof cap")
        self._total += len(raw)
        if self._total > MAX_PARTS_TOTAL_BYTES:
            raise DocumentError(
                f"{self.path}: document parts expand past the "
                f"{MAX_PARTS_TOTAL_BYTES // (1024 * 1024)}MiB proof cap")
        return raw

    def xml(self, name: str):
        raw = self.read(name)
        # Real Office parts never carry a DOCTYPE; one here is an
        # entity-expansion attempt, not a document. Search the
        # whole part (padding a long comment before it must not
        # smuggle entities past a head-only check) and every
        # encoding an XML parser auto-detects: a UTF-16 part's
        # DOCTYPE is not the ASCII byte string, and expat happily
        # expands its internal entities into the text.
        if any(marker in raw for marker in (
                b"<!DOCTYPE",
                "<!DOCTYPE".encode("utf-16-le"),
                "<!DOCTYPE".encode("utf-16-be"),
                "<!DOCTYPE".encode("utf-32-le"),
                "<!DOCTYPE".encode("utf-32-be"),
                "<!DOCTYPE".encode("cp037"))):
            raise DocumentError(
                f"{self.path}: part {name} carries a DOCTYPE; "
                f"refusing to parse entities in a document proof")
        try:
            decls = {}
            root = None
            for event, item in ET.iterparse(
                    io.BytesIO(raw), events=("start-ns", "start")):
                if event == "start-ns":
                    prefix, uri = item
                    if prefix in decls and decls[prefix] != uri:
                        decls[prefix] = None
                    else:
                        decls.setdefault(prefix, uri)
                elif root is None:
                    root = item
            self.ns_decls[name] = decls
            return root
        except ET.ParseError as exc:
            raise DocumentError(
                f"{self.path} is a corrupt {self.fmt.upper()} "
                f"(part {name} is not valid XML: {exc})") from exc


def _resolve_target(base_dir: str, target: str):
    """OPC relationship target -> package part name, or None if it
    escapes the package."""
    from urllib.parse import unquote
    target = unquote(target).replace("\\", "/")
    if target.startswith("/"):
        resolved = posixpath.normpath(target.lstrip("/"))
    else:
        resolved = posixpath.normpath(posixpath.join(base_dir, target))
    if resolved in ("", ".", "..") or resolved.startswith("../"):
        return None
    return resolved


def _rels(oz: _OfficeZip, rels_name: str, base_dir: str) -> dict:
    """{Id: (Type, resolved_target_or_None, is_external)}.

    Duplicate Ids are ambiguous (a headerReference rId1 could mean
    either target; readers may pick the other copy), so they are
    refused rather than resolved last-wins."""
    if rels_name not in oz.names:
        return {}
    root = oz.xml(rels_name)
    rels = {}
    for rel in root:
        if _local(rel.tag) != "Relationship" \
                or _ns(rel.tag) != _ns(root.tag):
            continue
        rid = rel.get("Id")
        if rid is not None and rid in rels:
            raise DocumentError(
                f"{oz.path} is a corrupt {oz.fmt.upper()} "
                f"(duplicate relationship Id {rid!r} in "
                f"{rels_name}); refusing to guess which target "
                f"a reader opens")
        target = rel.get("Target") or ""
        external = (rel.get("TargetMode") or "").lower() == "external"
        rels[rid] = (
            rel.get("Type") or "",
            None if external else _resolve_target(base_dir, target),
            external)
    return rels


def _part_rels_name(part: str) -> str:
    directory, base = posixpath.split(part)
    return posixpath.join(directory, "_rels", base + ".rels")


def _main_part(oz: _OfficeZip, default: str, fmt: str) -> str:
    """The package's real main part per _rels/.rels.

    A decoy word/document.xml next to a relationship pointing at
    word/real.xml proves nothing: Word opens the relationship
    target. Minimal generators without package rels fall back to
    the conventional part name. Two officeDocument relationships
    are ambiguous in the same way duplicate Ids are."""
    mains = [(target, external)
             for _rid, (rtype, target, external)
             in _rels(oz, "_rels/.rels", "").items()
             if rtype.endswith("/officeDocument")]
    if len(mains) > 1:
        raise DocumentError(
            f"{oz.path} is a corrupt {fmt.upper()} (multiple "
            f"officeDocument relationships); refusing to guess "
            f"which part a reader opens")
    for target, external in mains:
        if external or target is None or target not in oz.names:
            raise DocumentError(
                f"{oz.path} is a corrupt {fmt.upper()} (main "
                f"document part {target!r} is missing)")
        return target
    if default not in oz.names:
        raise DocumentError(
            f"{oz.path} is a zip but not a {fmt.upper()} "
            f"(no {default})")
    return default


def _t_text(elem) -> str:
    """Joined t text under elem, skipping phonetic/ruby annotation
    (rPh/rt) and mc:Fallback subtrees — guides a reader sees as
    annotation, not as the cell/run value."""
    ns = _ns(elem.tag)
    parts = []
    stack = [(elem, False)]
    while stack:
        node, exiting = stack.pop()
        if exiting:
            continue
        if _local(node.tag) in ("rPh", "rt", "Fallback"):
            continue
        if _ns(node.tag) != ns:
            continue  # foreign-namespace text a reader ignores
        if _local(node.tag) == "t":
            parts.append(node.text or "")
            continue
        if _local(node.tag) == "sym":
            # A symbol character displays its glyph: w:char in a
            # normal font is that character ("SECR" + sym E + "T"
            # reads SECRET); in a symbol font it is a dingbat,
            # not the stored code point.
            char = (_attr(node, "char") or "").strip()
            if char and not _is_symbol_font(_attr(node, "font")):
                try:
                    parts.append(chr(int(char, 16)))
                except (ValueError, OverflowError):
                    pass
            continue
        if _local(node.tag) == "noBreakHyphen":
            parts.append("-")
            continue
        if _local(node.tag) == "softHyphen":
            parts.append("\u00ad")
            continue
        stack.extend((child, False) for child in reversed(list(node)))
    return "".join(parts)


# ------------------------------------------------------- invisible text ---
#
# A colour spec is one of:
#   ("rgb", r, g, b, approx)  resolved; approx=True when a tint/shade
#                             or pattern blend produced it
#   ("rgba", r, g, b, alpha)  XLSX colour with 0 < alpha < 255
#   ("alpha0",)               fully transparent foreground
#   ("spec", canonical)       unresolvable (theme/indexed with no
#                             theme part/palette entry) but still
#                             comparable: identical specs are the
#                             same colour whatever it renders as
#   ("auto",)                 automatic colour: adapts to the
#                             background, so it is visible by design
#   ("unknown",)              declared but not understood
#   ("transparent",)          no paint (highlight none, nil shading,
#                             patternType none): fall through
# None means "not declared at this layer".
#
# Text is excluded only when foreground and effective background are
# provably near-identical: max per-channel delta <= 8 (<= 4 when a
# tint/shade/blend approximation is involved, to leave room for
# rounding), identical unresolvable specs, or a fully transparent
# foreground. Everything else counts.

_TRANSPARENT = ("transparent",)
_UNKNOWN = ("unknown",)
_AUTO = ("auto",)
_WHITE = ("rgb", 255, 255, 255, False)

# DOCX w:themeColor name -> DrawingML clrScheme slot.
_THEME_SLOTS = {
    "background1": "lt1", "text1": "dk1",
    "background2": "lt2", "text2": "dk2",
    "accent1": "accent1", "accent2": "accent2",
    "accent3": "accent3", "accent4": "accent4",
    "accent5": "accent5", "accent6": "accent6",
    "hyperlink": "hlink", "followedhyperlink": "folHlink",
    "lt1": "lt1", "dk1": "dk1", "lt2": "lt2", "dk2": "dk2",
    "hlink": "hlink", "folhlink": "folHlink",
}
# XLSX theme colour index -> clrScheme slot (note lt/dk swap).
_XLSX_THEME_SLOTS = ("lt1", "dk1", "lt2", "dk2", "accent1", "accent2",
                     "accent3", "accent4", "accent5", "accent6",
                     "hlink", "folHlink")


def _hex_rgb(value):
    if value and re.fullmatch(r"[0-9A-Fa-f]{6}", value.strip()):
        value = value.strip()
        return tuple(int(value[i:i + 2], 16) for i in (0, 2, 4))
    return None


def _rel_part(oz: _OfficeZip, rels: dict, suffix: str, fallback: str):
    """Part for a relationship type, else the conventional name.

    When a relationship of the type exists it is authoritative: a
    missing/external/ambiguous target means no part, never the
    conventional decoy a reader would not open."""
    targets = [target for rtype, target, _ext in (rels or {}).values()
               if rtype.endswith(suffix)]
    if targets:
        present = [t for t in targets if t in oz.names]
        return present[0] if len(set(present)) == 1 else None
    return fallback if fallback in oz.names else None


def _theme_colors(oz: _OfficeZip, rels: dict, base_dir: str) -> dict:
    """{clrScheme slot: (r, g, b)} from the package theme part.

    Located by relationship, else the conventional theme/theme1.xml
    under the main part's directory. No theme part = {} (theme
    colours stay unresolvable specs and their text counts)."""
    part = _rel_part(oz, rels, "/theme",
                     posixpath.join(base_dir, "theme", "theme1.xml"))
    if part is None:
        return {}
    root = oz.xml(part)
    scheme = next((elem for elem in root.iter()
                   if _local(elem.tag) == "clrScheme"), None)
    if scheme is None:
        return {}
    ns = _ns(scheme.tag)
    colors = {}
    for slot in scheme:
        if _ns(slot.tag) != ns:
            continue
        rgb = None
        for child in slot:
            if _ns(child.tag) != ns:
                continue
            if _local(child.tag) == "srgbClr":
                rgb = _hex_rgb(child.get("val") or "")
            elif _local(child.tag) == "sysClr":
                rgb = _hex_rgb(child.get("lastClr") or "")
        if rgb is None:
            continue
        name = _local(slot.tag)
        if name in colors and colors[name] != rgb:
            del colors[name]  # ambiguous slot: leave unresolvable
            colors[name] = None
        elif colors.get(name, rgb) is not None:
            colors[name] = rgb
    return {k: v for k, v in colors.items() if v is not None}


def _docx_theme_color(name, tint, shade, theme):
    """w:themeColor (+ themeTint/themeShade hex bytes) -> spec.

    Tint byte is the retained fraction (FF = unchanged, 33 = a
    colour lightened 80% toward white, matching the cached w:fill
    values Word writes); shade byte scales toward black."""
    slot = _THEME_SLOTS.get((name or "").strip().lower())
    base = theme.get(slot) if slot else None
    if base is None:
        return ("spec", ("wtheme", (name or "").strip().lower(),
                         (tint or "").strip().upper(),
                         (shade or "").strip().upper()))

    def _byte(value):
        if value is None or not value.strip():
            return 255
        value = value.strip()
        return int(value, 16) if re.fullmatch(
            r"[0-9A-Fa-f]{1,2}", value) else None

    tint_b, shade_b = _byte(tint), _byte(shade)
    if tint_b is None or shade_b is None:
        return ("spec", ("wtheme", (name or "").strip().lower(),
                         (tint or "").strip().upper(),
                         (shade or "").strip().upper()))
    r, g, b = base
    approx = tint_b != 255 or shade_b != 255
    if shade_b != 255:
        r, g, b = (round(c * shade_b / 255) for c in (r, g, b))
    if tint_b != 255:
        r, g, b = (round(255 - (255 - c) * tint_b / 255)
                   for c in (r, g, b))
    return ("rgb", r, g, b, approx)


def _docx_color(elem, theme, val_attr="val", theme_attr="themeColor",
                tint_attr="themeTint", shade_attr="themeShade"):
    """Colour declared on a w:color / w:shd-style element, or None
    when the element declares no colour at all. A theme colour wins
    over the cached w:val beside it: the cache is what the colour
    rendered as under some earlier theme."""
    theme_name = _attr(elem, theme_attr)
    if theme_name:
        return _docx_theme_color(theme_name, _attr(elem, tint_attr),
                                 _attr(elem, shade_attr), theme)
    val = _attr(elem, val_attr)
    if val is None:
        return None
    if val.strip().lower() == "auto":
        return _AUTO
    rgb = _hex_rgb(val)
    return ("rgb",) + rgb + (False,) if rgb else _UNKNOWN


def _blend(fg, bg, weight):
    """fg over bg at `weight` (0..1), both resolved rgb specs."""
    return ("rgb",) + tuple(
        round(f * weight + b * (1 - weight))
        for f, b in zip(fg[1:4], bg[1:4])) + (True,)


def _colors_invisible(fg, bg) -> bool:
    """Provably near-identical foreground/background (see header)."""
    if fg == ("alpha0",):
        return True
    if fg is None or fg in (_AUTO, _UNKNOWN, _TRANSPARENT):
        return False
    if bg is None or bg == _TRANSPARENT:
        bg = _WHITE
    if bg in (_AUTO, _UNKNOWN):
        return False
    if fg == bg:
        return True  # identical spec or identical resolved colour
    if bg[0] == "rgba":  # translucent fill over the white page
        bg = _blend(("rgb",) + bg[1:4] + (True,), _WHITE, bg[4] / 255)
    if fg[0] == "rgba":
        if bg[0] != "rgb":
            return False
        fg = _blend(("rgb",) + fg[1:4] + (True,), bg, fg[4] / 255)
    if fg[0] != "rgb" or bg[0] != "rgb":
        return False  # unresolvable spec vs something else: count it
    limit = 4 if (fg[4] or bg[4]) else 8
    return max(abs(f - b) for f, b in zip(fg[1:4], bg[1:4])) <= limit


# ---------------------------------------------------------------- DOCX ---

_HIDDEN_RUN_PROPS = ("vanish", "hidden", "webHidden", "specVanish")


def _rpr_hidden(rpr):
    """True/False if an rPr declares vanish-style hiding, else None.
    Only same-namespace properties count: <evil:vanish/> in a real
    rPr hides nothing in Word, so it must not hide text here."""
    if rpr is None:
        return None
    seen = False
    for child in rpr:
        if _ns(child.tag) == _ns(rpr.tag) \
                and _local(child.tag) in _HIDDEN_RUN_PROPS:
            if _toggle_on(child):
                return True
            seen = True
    return False if seen else None


_HIGHLIGHT_COLORS = {
    "black": (0, 0, 0), "blue": (0, 0, 255), "cyan": (0, 255, 255),
    "green": (0, 255, 0), "magenta": (255, 0, 255),
    "red": (255, 0, 0), "yellow": (255, 255, 0),
    "white": (255, 255, 255), "darkblue": (0, 0, 128),
    "darkcyan": (0, 128, 128), "darkgray": (128, 128, 128),
    "darkgreen": (0, 128, 0), "darkmagenta": (128, 0, 128),
    "darkred": (128, 0, 0), "darkyellow": (128, 128, 0),
    "lightgray": (192, 192, 192),
}


def _shd_bg(elem, theme):
    """Effective background of a w:shd element: a colour spec,
    _TRANSPARENT (nil / clear with automatic fill), or _UNKNOWN
    (a pattern whose rendering we cannot prove)."""
    val = (_attr(elem, "val") or "clear").strip().lower()
    if val == "nil":
        return _TRANSPARENT
    fill = _docx_color(elem, theme, "fill", "themeFill",
                       "themeFillTint", "themeFillShade")
    color = _docx_color(elem, theme, "color", "themeColor",
                        "themeTint", "themeShade")
    if val == "clear":
        return fill if fill not in (None, _AUTO) else _TRANSPARENT
    if val == "solid":
        return color if color is not None else _UNKNOWN
    match = re.fullmatch(r"pct(\d{1,3})", val)
    if match:
        pct = int(match.group(1))
        if pct == 0:
            return fill if fill not in (None, _AUTO) else _TRANSPARENT
        if pct >= 100:
            return color if color is not None else _UNKNOWN
        if color is not None and color == fill \
                and color not in (_AUTO, _UNKNOWN):
            return color
        if color is not None and fill is not None \
                and color[0] == fill[0] == "rgb":
            return _blend(color, fill, pct / 100)
        return _UNKNOWN
    # Stripes/diagonals/crosses: only provable when both pattern
    # colours are the same colour, making it a solid fill.
    if color is not None and color == fill \
            and color not in (_AUTO, _UNKNOWN):
        return color
    return _UNKNOWN


# Fonts whose glyphs are symbols, not the letters stored in the
# run/cell: "SECRET" in Wingdings displays dingbats, so the
# extracted letters are not text a reader sees. Normalised
# (lowercase, spaces removed).
_SYMBOL_FONTS = frozenset((
    "wingdings", "wingdings2", "wingdings3", "webdings", "symbol",
    "zapfdingbats", "marlett", "mtextra", "bookshelfsymbol7",
    "msreferencespecialty", "msoutlook", "wpmatha", "wpmathb"))


def _is_symbol_font(name) -> bool:
    return bool(name) and re.sub(r"[\s_-]+", "", name.lower()) \
        in _SYMBOL_FONTS


# Scripts Word sizes with w:szCs instead of w:sz (complex scripts:
# Hebrew/Arabic/Indic/SE-Asian/...). A size-0 in one property
# hides only its own script's characters.
_COMPLEX_SCRIPT_RANGES = (
    (0x0590, 0x08FF), (0x0900, 0x0DFF), (0x0E00, 0x0FFF),
    (0x1000, 0x109F), (0x1780, 0x18AF), (0x1A00, 0x1B7F),
    (0xA800, 0xA82F), (0xFB1D, 0xFDFF), (0xFE70, 0xFEFF),
    (0x10D00, 0x10FFF), (0x1E800, 0x1EFFF))


def _is_complex_script(char: str) -> bool:
    code = ord(char)
    return any(lo <= code <= hi
               for lo, hi in _COMPLEX_SCRIPT_RANGES)


def _rpr_props(rpr, theme) -> dict:
    """Visibility-relevant run properties declared in one rPr:
    color / sz / sz_cs / scale / fonts / highlight / shd specs.
    Only same-namespace properties count, as with vanish."""
    props = {}
    if rpr is None:
        return props
    ns = _ns(rpr.tag)
    for child in rpr:
        if _ns(child.tag) != ns:
            continue
        name = _local(child.tag)
        if name == "color":
            props["color"] = _docx_color(child, theme) or _UNKNOWN
        elif name in ("sz", "szCs"):
            val = (_attr(child, "val") or "").strip()
            # Half-points; only an exact 0 is provably invisible,
            # anything unparseable is simply not a size we judge.
            # sz and szCs stay separate: each sizes only its own
            # script (see _run_invisible).
            size = int(val) if re.fullmatch(r"\d{1,6}", val) else None
            props["sz" if name == "sz" else "sz_cs"] = size
        elif name == "w":
            # Character scaling, percent: 0% is zero-width text.
            val = (_attr(child, "val") or "").strip()
            props["scale"] = int(val) if re.fullmatch(
                r"[+-]?\d{1,6}", val) else None
        elif name == "rFonts":
            props["fonts"] = {
                attr: _attr(child, attr)
                for attr in ("ascii", "hAnsi", "eastAsia", "cs")}
        elif name == "highlight":
            val = (_attr(child, "val") or "").strip().lower()
            if val == "none":
                props["highlight"] = _TRANSPARENT
            elif val in _HIGHLIGHT_COLORS:
                props["highlight"] = ("rgb",) + \
                    _HIGHLIGHT_COLORS[val] + (False,)
            else:
                props["highlight"] = _UNKNOWN
        elif name == "shd":
            props["shd"] = _shd_bg(child, theme)
        elif name in ("caps", "smallCaps"):
            # Display transform, not decoration: w:caps renders
            # the stored lowercase as uppercase (smallCaps as
            # small uppercase glyphs), so extracting the stored
            # spelling let the displayed word escape not_contains
            # and earned a contains for text nobody sees.
            if _toggle_on(child):
                props["caps"] = True
            elif "caps" not in props:
                props["caps"] = False
    return props


def _ppr_shd(ppr, theme):
    """Shading spec declared in a pPr/tcPr/tblPr, or None."""
    if ppr is None:
        return None
    ns = _ns(ppr.tag)
    for child in ppr:
        if _ns(child.tag) == ns and _local(child.tag) == "shd":
            return _shd_bg(child, theme)
    return None


def _numpr_of(ppr):
    """(ilvl, numId) declared by a pPr's direct w:numPr, fields
    None when undeclared. Only direct children count: a numPr
    inside w:pPrChange is the previous revision's numbering."""
    if ppr is None:
        return None
    ns = _ns(ppr.tag)
    numpr = next((c for c in ppr if _local(c.tag) == "numPr"
                  and _ns(c.tag) == ns), None)
    if numpr is None:
        return None
    fields = []
    for name in ("ilvl", "numId"):
        child = next((c for c in numpr if _local(c.tag) == name
                      and _ns(c.tag) == ns), None)
        val = (_attr(child, "val") or "").strip() \
            if child is not None else ""
        fields.append(int(val) if re.fullmatch(r"[+-]?\d{1,9}", val)
                      else (val or None))
    return tuple(fields)


def _format_counter(value: int, fmt: str) -> str:
    """A numbering counter as Word renders it for common formats;
    an exotic format falls back to decimal (the literal parts of
    the label, where a needle hides, still extract exactly)."""
    fmt = (fmt or "decimal").strip()
    if fmt == "decimalZero":
        return f"{value:02d}" if 0 <= value < 100 else str(value)
    if fmt in ("lowerLetter", "upperLetter"):
        if value <= 0:
            return str(value)
        letters = ""
        while value > 0:
            value, rem = divmod(value - 1, 26)
            letters = chr(ord("a") + rem) + letters
        return letters.upper() if fmt == "upperLetter" else letters
    if fmt in ("lowerRoman", "upperRoman"):
        if not 0 < value < 4000:
            return str(value)
        roman = ""
        for amount, glyph in ((1000, "m"), (900, "cm"), (500, "d"),
                              (400, "cd"), (100, "c"), (90, "xc"),
                              (50, "l"), (40, "xl"), (10, "x"),
                              (9, "ix"), (5, "v"), (4, "iv"),
                              (1, "i")):
            while value >= amount:
                roman += glyph
                value -= amount
        return roman.upper() if fmt == "upperRoman" else roman
    if fmt == "ordinal":
        if 10 <= value % 100 <= 20:
            suffix = "th"
        else:
            suffix = {1: "st", 2: "nd", 3: "rd"}.get(value % 10, "th")
        return f"{value}{suffix}"
    if fmt == "hex":
        return format(value, "X")
    if fmt == "chicago":
        marks = ("*", "†", "‡", "§")
        return marks[(value - 1) % 4] * ((value - 1) // 4 + 1) \
            if value > 0 else str(value)
    return str(value)


def _docx_numbering(oz: _OfficeZip, main_dir: str, doc_rels: dict,
                    theme=None, page_bg=None) -> dict:
    """{numId: {ilvl: level}, "style_link": {styleId: numId}} from
    the numbering part. A list label is displayed text Word
    generates from w:lvlText (``SECRET-%1.`` renders before the
    paragraph): extracting only run text let a forbidden label
    escape not_contains entirely. Duplicate abstract/num/level
    identities are ambiguous and refused, like duplicate styles."""
    part = _rel_part(oz, doc_rels, "/numbering",
                     posixpath.join(main_dir, "numbering.xml"))
    if part is None:
        return {}
    root = oz.xml(part)
    ns = _ns(root.tag)

    def _int_attr(elem, name):
        val = (_attr(elem, name) or "").strip()
        return int(val) if re.fullmatch(r"[+-]?\d{1,9}", val) else None

    def _level(elem):
        level = {"fmt": "decimal", "text": None, "start": 1,
                 "restart": None, "suff": "tab", "legal": False,
                 "hidden": False, "caps": False, "picture": False}
        for child in elem:
            if _ns(child.tag) != ns:
                continue
            name = _local(child.tag)
            if name == "start":
                level["start"] = _int_attr(child, "val") or 1
            elif name == "numFmt":
                level["fmt"] = (_attr(child, "val") or "decimal").strip()
            elif name == "lvlRestart":
                level["restart"] = _int_attr(child, "val")
            elif name == "lvlText":
                level["text"] = _attr(child, "val")
            elif name == "lvlPicBulletId":
                level["picture"] = True
            elif name == "suff":
                level["suff"] = (_attr(child, "val") or "tab").strip()
            elif name == "isLgl":
                level["legal"] = _toggle_on(child)
            elif name == "rPr":
                props = _rpr_props(child, theme or {})
                colour = props.get("color")
                level["hidden"] = bool(
                    _rpr_hidden(child)
                    or props.get("sz") == 0
                    or props.get("scale") == 0
                    or (colour is not None
                        and page_bg is not None
                        and _colors_invisible(colour, page_bg)))
                level["caps"] = bool(props.get("caps"))
        return level

    abstracts, style_link = {}, {}
    pending_nums = []
    for elem in root:
        if _ns(elem.tag) != ns:
            continue
        if _local(elem.tag) == "abstractNum":
            abstract_id = _int_attr(elem, "abstractNumId")
            if abstract_id is None:
                continue
            if abstract_id in abstracts:
                raise DocumentError(
                    f"{oz.path} is a corrupt DOCX (duplicate "
                    f"abstractNumId {abstract_id}); refusing to "
                    f"guess which numbering a reader applies")
            levels, link = {}, None
            for child in elem:
                if _ns(child.tag) != ns:
                    continue
                if _local(child.tag) == "lvl":
                    ilvl = _int_attr(child, "ilvl")
                    if ilvl is None:
                        continue
                    if ilvl in levels:
                        raise DocumentError(
                            f"{oz.path} is a corrupt DOCX "
                            f"(duplicate numbering level {ilvl}); "
                            f"refusing to guess which label a "
                            f"reader shows")
                    levels[ilvl] = _level(child)
                elif _local(child.tag) == "numStyleLink":
                    link = (_attr(child, "val") or "").strip() or None
            abstracts[abstract_id] = (levels, link)
        elif _local(elem.tag) == "num":
            pending_nums.append(elem)
    numbering = {}
    for elem in pending_nums:
        num_id = _int_attr(elem, "numId")
        if num_id is None:
            continue
        if num_id in numbering:
            raise DocumentError(
                f"{oz.path} is a corrupt DOCX (duplicate numId "
                f"{num_id}); refusing to guess which numbering a "
                f"reader applies")
        abstract_id, overrides = None, {}
        for child in elem:
            if _ns(child.tag) != ns:
                continue
            if _local(child.tag) == "abstractNumId":
                abstract_id = _int_attr(child, "val")
            elif _local(child.tag) == "lvlOverride":
                ilvl = _int_attr(child, "ilvl")
                if ilvl is None:
                    continue
                for sub in child:
                    if _ns(sub.tag) != ns:
                        continue
                    if _local(sub.tag) == "startOverride":
                        overrides.setdefault(ilvl, {})["start"] = \
                            _int_attr(sub, "val")
                    elif _local(sub.tag) == "lvl":
                        overrides.setdefault(ilvl, {})["level"] = \
                            _level(sub)
        levels, link = abstracts.get(abstract_id, ({}, None))
        resolved = {ilvl: dict(level) for ilvl, level in levels.items()}
        for ilvl, override in overrides.items():
            if "level" in override:
                resolved[ilvl] = override["level"]
            if override.get("start") is not None \
                    and ilvl in resolved:
                resolved[ilvl]["start"] = override["start"]
        numbering[num_id] = resolved
        if link:
            if style_link.get(link, num_id) != num_id:
                raise DocumentError(
                    f"{oz.path} is a corrupt DOCX (style {link!r} "
                    f"links two numbering definitions); refusing "
                    f"to guess which one a reader applies")
            style_link[link] = num_id
    if style_link:
        numbering["style_link"] = style_link
    return numbering


def _numbering_label(numbering: dict, counters: dict, num_id,
                     ilvl, path: str):
    """The label Word displays before one numbered paragraph, or
    None. Counters advance even for a hidden/none/picture label:
    the next item's number still moves."""
    if num_id == 0:
        return None  # explicit "remove numbering"
    levels = numbering.get(num_id) if numbering else None
    if levels is None:
        raise DocumentError(
            f"{path} is a corrupt DOCX (paragraph references "
            f"undefined numbering numId {num_id!r}); the label a "
            f"reader shows cannot be proven")
    level = levels.get(ilvl)
    if level is None:
        return None  # no level defined: no literal label to hide in
    state = counters.setdefault(num_id, {})
    state[ilvl] = state.get(ilvl, level["start"] - 1) + 1
    for deeper, deeper_level in levels.items():
        if deeper <= ilvl:
            continue
        restart = deeper_level["restart"]
        if restart is None or (restart > 0 and ilvl < restart):
            state.pop(deeper, None)
    if level["fmt"] == "none" or level["picture"] \
            or level["hidden"]:
        return None
    text = level["text"]
    if text is None:
        text = "•" if level["fmt"] == "bullet" else f"%{ilvl + 1}."
    if level["fmt"] == "bullet":
        label = text
    else:
        def _placeholder(match):
            ref = int(match.group(1)) - 1
            ref_level = levels.get(ref) or level
            value = state.get(ref, ref_level["start"])
            fmt = "decimal" if level["legal"] \
                else ref_level["fmt"]
            return _format_counter(value, fmt)
        label = re.sub(r"%([1-9])", _placeholder, text)
    if level["caps"]:
        label = label.upper()
    suffix = {"tab": "\t", "space": " ", "nothing": ""}.get(
        level["suff"], "\t")
    return label + suffix if label else None


# DrawingML bullet formats: (prefix, suffix) around the counter.
_BU_AUTO_NUM = {
    "arabicPeriod": ("", "."), "arabicParenR": ("", ")"),
    "arabicParenBoth": ("(", ")"), "arabicPlain": ("", ""),
    "alphaLcPeriod": ("", "."), "alphaUcPeriod": ("", "."),
    "alphaLcParenR": ("", ")"), "alphaUcParenR": ("", ")"),
    "alphaLcParenBoth": ("(", ")"), "alphaUcParenBoth": ("(", ")"),
    "romanLcPeriod": ("", "."), "romanUcPeriod": ("", "."),
    "romanLcParenR": ("", ")"), "romanUcParenR": ("", ")"),
    "romanLcParenBoth": ("(", ")"), "romanUcParenBoth": ("(", ")"),
}


def _bullet_label(ppr, lst_ppr, counters: dict, scope, lvl: int):
    """The DrawingML bullet/auto-number label a shape paragraph
    displays (a:buChar literal or a:buAutoNum counter), inheriting
    the textbox lstStyle level when the paragraph declares no
    bullet element. buNone/buBlip display no text label."""
    def _bullet_of(props):
        if props is None:
            return None
        ns = _ns(props.tag)
        found = None
        for child in props:
            if _ns(child.tag) != ns:
                continue
            if _local(child.tag) in ("buChar", "buAutoNum",
                                     "buNone", "buBlip"):
                found = child
        return found

    def _size_zero(props):
        if props is None:
            return False
        ns = _ns(props.tag)
        for child in props:
            if _ns(child.tag) != ns:
                continue
            if _local(child.tag) in ("buSzPct", "buSzPts") and \
                    (child.get("val") or "").strip() in ("0", "00"):
                return True
        return False

    bullet = _bullet_of(ppr)
    source = ppr
    if bullet is None:
        bullet, source = _bullet_of(lst_ppr), lst_ppr
    if bullet is None or _local(bullet.tag) in ("buNone", "buBlip"):
        return None
    if _local(bullet.tag) == "buChar":
        label = bullet.get("char") or ""
        return None if _size_zero(source) or not label \
            else label + " "
    kind = (bullet.get("type") or "arabicPeriod").strip()
    key = (scope, lvl, kind)
    start = bullet.get("startAt")
    if start is not None and re.fullmatch(r"\d{1,9}", start.strip()):
        counters[key] = int(start)
    else:
        counters[key] = counters.get(key, 0) + 1
    if _size_zero(source):
        return None
    fmt = {"alphaLc": "lowerLetter", "alphaUc": "upperLetter",
           "romanLc": "lowerRoman", "romanUc": "upperRoman"}
    counter_fmt = next((v for k, v in fmt.items()
                        if kind.startswith(k)), "decimal")
    prefix, suffix = _BU_AUTO_NUM.get(kind, ("", "."))
    return prefix + _format_counter(counters[key], counter_fmt) \
        + suffix + " "


def _lst_style_bullets(tx_body) -> dict:
    """{level: lvlNpPr element} from a textbox's a:lstStyle (the
    txBody wrapper itself is a:/xdr:/wps: depending on the part)."""
    lst = next((c for c in tx_body
                if _local(c.tag) == "lstStyle"), None)
    bullets = {}
    if lst is not None:
        for child in lst:
            match = re.fullmatch(r"lvl([1-9])pPr", _local(child.tag))
            if match and _ns(child.tag) == _ns(lst.tag):
                bullets[int(match.group(1)) - 1] = child
    return bullets


def _docx_styles(oz: _OfficeZip, main_dir: str, doc_rels: dict,
                 theme: dict = None) -> dict:
    """{styleId: {based_on, hidden, rpr, ppr_shd}} from the styles
    part, plus a None key for docDefaults and the default
    paragraph/character style ids. A vanish (or a white colour, or
    size 0) in docDefaults or a default style applies to every run
    that does not override it, so it is part of the visibility
    rules, not decoration. Duplicate styleIds are ambiguous and
    refused."""
    theme = theme or {}
    part = _rel_part(oz, doc_rels, "/styles",
                     posixpath.join(main_dir, "styles.xml"))
    if part is None:
        return {}
    root = oz.xml(part)
    ns = _ns(root.tag)
    styles = {}
    defaults = {"doc_hidden": None, "doc_rpr": {}, "doc_ppr_shd": None,
                "doc_numpr": None,
                "default_para": None, "default_char": None}
    for style in root:
        if _ns(style.tag) != ns:
            continue
        if _local(style.tag) == "docDefaults":
            for node in style:
                if _ns(node.tag) != ns:
                    continue
                if _local(node.tag) == "rPrDefault":
                    rpr = next((c for c in node
                                if _local(c.tag) == "rPr"
                                and _ns(c.tag) == ns), None)
                    defaults["doc_hidden"] = _rpr_hidden(rpr)
                    defaults["doc_rpr"] = _rpr_props(rpr, theme)
                elif _local(node.tag) == "rPr" \
                        and not defaults["doc_rpr"]:
                    defaults["doc_hidden"] = _rpr_hidden(node)
                    defaults["doc_rpr"] = _rpr_props(node, theme)
                elif _local(node.tag) == "pPrDefault":
                    ppr = next((c for c in node
                                if _local(c.tag) == "pPr"
                                and _ns(c.tag) == ns), None)
                    defaults["doc_ppr_shd"] = _ppr_shd(ppr, theme)
                    defaults["doc_numpr"] = _numpr_of(ppr)
            continue
        if _local(style.tag) != "style":
            continue
        entry = {"based_on": None, "hidden": None, "rpr": {},
                 "ppr_shd": None, "numpr": None}
        for child in style:
            if _ns(child.tag) != ns:
                continue
            if _local(child.tag) == "basedOn":
                entry["based_on"] = _attr(child, "val")
            elif _local(child.tag) == "rPr":
                entry["hidden"] = _rpr_hidden(child)
                entry["rpr"] = _rpr_props(child, theme)
            elif _local(child.tag) == "pPr":
                entry["ppr_shd"] = _ppr_shd(child, theme)
                entry["numpr"] = _numpr_of(child)
        style_id = _attr(style, "styleId")
        if style_id:
            if style_id in styles:
                raise DocumentError(
                    f"{oz.path} is a corrupt DOCX (duplicate style "
                    f"Id {style_id!r}); refusing to guess which "
                    f"definition a reader applies")
            styles[style_id] = entry
            if (_attr(style, "default") or "").strip().lower() in (
                    "1", "true", "on"):
                # w:default="1" marks the style applied when a
                # paragraph/run names no style of that type.
                if _attr(style, "type") == "paragraph":
                    defaults["default_para"] = style_id
                elif _attr(style, "type") == "character":
                    defaults["default_char"] = style_id
    styles[None] = defaults
    return styles


def _style_chain(styles: dict, style_id) -> list:
    """Style entries nearest-first along basedOn, cycle-safe."""
    chain, seen = [], set()
    while style_id and style_id in styles and style_id not in seen:
        seen.add(style_id)
        chain.append(styles[style_id])
        style_id = styles[style_id]["based_on"]
    return chain


def _style_cache(styles: dict, name: str) -> dict:
    """Per-document memo for resolved style values, kept in the
    docDefaults entry (fresh per styles part). Without it every
    run re-walked its character/paragraph basedOn chains --
    hidden, caps and invisible each -- so a document with a
    deep style chain and many runs paid runs x depth. A styles
    dict with no defaults entry (never the parsed shape) gets a
    throwaway memo: same answers, no retention."""
    defaults = styles.get(None)
    if isinstance(defaults, dict):
        return defaults.setdefault(
            "_resolved_cache", {}).setdefault(name, {})
    return {}


def _style_scalar(styles: dict, style_id, field: str):
    """First non-None ``entry[field]`` along the basedOn chain,
    memoized with path compression (every style walked learns
    its answer, so a chain is resolved once per document, not
    once per run/paragraph). Cycle-safe with _style_chain's
    semantics: the chain truncates at the first repeat, so a
    cycle member's answer is the first declaration scanning
    the cycle from itself."""
    if not style_id or style_id not in styles:
        return None
    cache = _style_cache(styles, field)
    if style_id in cache:
        return cache[style_id]
    path, seen_at = [], {}
    current = style_id
    successor = None
    cycle = None
    while current and current in styles:
        if current in cache:
            successor = cache[current]
            break
        if current in seen_at:
            cycle = path[seen_at[current]:]
            path = path[:seen_at[current]]
            break
        seen_at[current] = len(path)
        path.append(current)
        current = styles[current]["based_on"]
    if cycle is not None:
        declared = [index for index, sid in enumerate(cycle)
                    if styles[sid][field] is not None]
        for index, sid in enumerate(cycle):
            if not declared:
                cache[sid] = None
            else:
                at = bisect.bisect_left(declared, index)
                cache[sid] = styles[cycle[
                    declared[at] if at < len(declared)
                    else declared[0]]][field]
        successor = cache[cycle[0]]
    for sid in reversed(path):
        value = styles[sid][field]
        if value is not None:
            successor = value
        cache[sid] = successor
    return cache[style_id]


def _style_hidden(styles: dict, style_id):
    return _style_scalar(styles, style_id, "hidden")


def _merge_rpr(own: dict, successor: dict) -> dict:
    """Run properties with ``own`` (nearer) over ``successor``:
    nearest declaration wins per key, fonts per attribute with
    only truthy values counting -- exactly what _first_prop
    plus the fonts loop read off the unmerged layer list."""
    merged = dict(successor)
    if "fonts" in successor:
        merged["fonts"] = dict(successor["fonts"])
    for key, value in own.items():
        if key == "fonts":
            fonts = merged.setdefault("fonts", {})
            for attr, font in (value or {}).items():
                if font:
                    fonts[attr] = font
        else:
            merged[key] = value
    return merged


def _resolved_rpr(styles: dict, style_id) -> dict:
    """A style chain's run properties as one merged layer,
    memoized like _style_scalar. Caps/invisible judging used
    to rebuild the whole layer list per run; the merged layer
    answers every _first_prop/fonts query identically."""
    if not style_id or style_id not in styles:
        return {}
    cache = _style_cache(styles, "rpr")
    if style_id in cache:
        return cache[style_id]
    path, seen_at = [], {}
    current = style_id
    successor = {}
    cycle = None
    while current and current in styles:
        if current in cache:
            successor = cache[current]
            break
        if current in seen_at:
            cycle = path[seen_at[current]:]
            path = path[:seen_at[current]]
            break
        seen_at[current] = len(path)
        path.append(current)
        current = styles[current]["based_on"]
    if cycle is not None:
        # Flattened declarations per cycle entry (fonts per
        # attribute, truthy only); each member's winner per key
        # is the first declaration scanning the cycle from
        # itself, found by bisect over declaring positions.
        flat = []
        for sid in cycle:
            declarations = {}
            for key, value in styles[sid]["rpr"].items():
                if key == "fonts":
                    for attr, font in (value or {}).items():
                        if font:
                            declarations[("fonts", attr)] = font
                else:
                    declarations[key] = value
            flat.append(declarations)
        positions = {}
        for index, declarations in enumerate(flat):
            for key in declarations:
                positions.setdefault(key, []).append(index)
        for index, sid in enumerate(cycle):
            resolved, fonts = {}, {}
            for key, declaring in positions.items():
                at = bisect.bisect_left(declaring, index)
                winner = flat[declaring[
                    at if at < len(declaring) else 0]][key]
                if isinstance(key, tuple):
                    fonts[key[1]] = winner
                else:
                    resolved[key] = winner
            if fonts:
                resolved["fonts"] = fonts
            cache[sid] = resolved
        successor = cache[cycle[0]]
    for sid in reversed(path):
        successor = _merge_rpr(styles[sid]["rpr"], successor)
        cache[sid] = successor
    return cache[style_id]


def _para_rpr(ctx: dict) -> dict:
    """The paragraph style chain's merged run properties."""
    if "para_rpr" in ctx:
        return ctx["para_rpr"] or {}
    merged = {}
    for entry in reversed(ctx.get("para_chain") or []):
        merged = _merge_rpr(entry["rpr"], merged)
    return merged


def _run_rpr(run):
    ns = _ns(run.tag)
    return next((c for c in run if _local(c.tag) == "rPr"
                 and _ns(c.tag) == ns), None)


def _run_hidden(run, styles: dict, para_hidden) -> bool:
    rpr = _run_rpr(run)
    direct = _rpr_hidden(rpr)
    if direct is not None:
        return direct
    defaults = styles.get(None) or {}
    rstyle = None
    if rpr is not None:
        ns = _ns(run.tag)
        rstyle = next((_attr(c, "val") for c in rpr
                       if _local(c.tag) == "rStyle"
                       and _ns(c.tag) == ns), None)
    styled = _style_hidden(
        styles, rstyle or defaults.get("default_char"))
    if styled is not None:
        return styled
    if para_hidden is not None:
        return bool(para_hidden)
    return bool(defaults.get("doc_hidden"))


def _first_prop(layers, key):
    for layer in layers:
        if key in layer:
            return layer[key]
    return None


def _run_caps(run, styles: dict, ctx: dict, theme) -> bool:
    """True when the run displays uppercase (w:caps/smallCaps at
    the nearest declaring layer: direct rPr, character style,
    paragraph style, docDefaults)."""
    rpr = _run_rpr(run)
    defaults = styles.get(None) or {}
    rstyle = None
    if rpr is not None:
        ns = _ns(run.tag)
        rstyle = next((_attr(c, "val") for c in rpr
                       if _local(c.tag) == "rStyle"
                       and _ns(c.tag) == ns), None)
    layers = [_rpr_props(rpr, theme),
              _resolved_rpr(
                  styles, rstyle or defaults.get("default_char")),
              _para_rpr(ctx),
              defaults.get("doc_rpr") or {}]
    return bool(_first_prop(layers, "caps"))


def _drawingml_cap(elem, props_name: str):
    """True/False/None: a DrawingML rPr/defRPr cap="all"/"small"
    displays its a:t uppercase; cap="none" declares the stored
    spelling; absent declares nothing."""
    if elem is None:
        return None
    ns = _ns(elem.tag)
    props = next((c for c in elem if _local(c.tag) == props_name
                  and _ns(c.tag) == ns), None)
    if props is None:
        return None
    cap = (props.get("cap") or "").strip().lower()
    if cap in ("all", "small"):
        return True
    if cap == "none":
        return False
    return None


def _run_invisible(run, styles: dict, ctx: dict, theme: dict,
                   page_bg, text: str = "") -> bool:
    """Size-0, zero-scaled, symbol-font, or foreground-near-
    background run (vanish is handled separately). Property
    layers, nearest first: direct rPr, character style chain,
    paragraph style chain, docDefaults. Background, topmost
    first: highlight, run shading, paragraph shading, cell
    shading, then the page (w:background or default white) —
    unless a drawing in the paragraph or a table style that may
    shade the cell makes the fallback background unknown, in
    which case the text counts. Size/symbol judgements are per
    character script: w:szCs=0 hides complex-script characters
    only (Latin text under it is full-size), w:sz=0 the rest,
    and a run counts whole when any character survives."""
    rpr = _run_rpr(run)
    defaults = styles.get(None) or {}
    rstyle = None
    if rpr is not None:
        ns = _ns(run.tag)
        rstyle = next((_attr(c, "val") for c in rpr
                       if _local(c.tag) == "rStyle"
                       and _ns(c.tag) == ns), None)
    layers = [_rpr_props(rpr, theme),
              _resolved_rpr(
                  styles, rstyle or defaults.get("default_char")),
              _para_rpr(ctx),
              defaults.get("doc_rpr") or {}]
    if _first_prop(layers, "scale") == 0:
        return True  # 0% character scaling: zero-width glyphs
    chars = [c for c in text if not c.isspace()]
    if chars:
        sz = _first_prop(layers, "sz")
        sz_cs = _first_prop(layers, "sz_cs")
        if all((sz_cs if _is_complex_script(c) else sz) == 0
               for c in chars):
            return True
        # rFonts attributes inherit individually across layers.
        fonts = {}
        for layer in layers:
            for attr, value in (layer.get("fonts") or {}).items():
                if value and attr not in fonts:
                    fonts[attr] = value

        def _font_for(char):
            if _is_complex_script(char):
                return fonts.get("cs") or fonts.get("hAnsi")
            if ord(char) < 128:
                return fonts.get("ascii") or fonts.get("hAnsi")
            if 0x2E80 <= ord(char) <= 0x9FFF \
                    or 0xAC00 <= ord(char) <= 0xD7AF \
                    or 0xF900 <= ord(char) <= 0xFAFF:
                return fonts.get("eastAsia") or fonts.get("hAnsi")
            return fonts.get("hAnsi") or fonts.get("ascii")

        if all(_is_symbol_font(_font_for(c)) for c in chars):
            return True
    elif _first_prop(layers, "sz") == 0 \
            and _first_prop(layers, "sz_cs") in (None, 0):
        return True
    fg = _first_prop(layers, "color")
    if fg is None:
        return False  # automatic/default colour adapts: visible
    highlight = _first_prop(layers, "highlight")
    if highlight not in (None, _TRANSPARENT):
        bg = highlight
    else:
        shd = _first_prop(layers, "shd")
        if shd not in (None, _TRANSPARENT):
            bg = shd
        elif ctx["para_shd"] is not None:
            bg = ctx["para_shd"]
        elif ctx["cell_shd"] is not None:
            bg = ctx["cell_shd"]
        elif ctx["bg_unknown"]:
            bg = _UNKNOWN
        else:
            bg = page_bg
    return _colors_invisible(fg, bg)


# Namespace URIs Word understands in mc:Choice Requires. A Choice
# requiring anything else (an unknown extension, a prefix rebound
# to a foreign URI, an undeclared prefix) is not displayed: Word
# renders the mc:Fallback instead.
_MC_KNOWN_URIS = frozenset((
    "http://schemas.openxmlformats.org/wordprocessingml/2006/main",
    "http://schemas.openxmlformats.org/officeDocument/2006/"
    "relationships",
    "http://schemas.openxmlformats.org/markup-compatibility/2006",
    "http://schemas.openxmlformats.org/drawingml/2006/main",
    "http://schemas.openxmlformats.org/drawingml/2006/picture",
    "http://schemas.openxmlformats.org/drawingml/2006/"
    "wordprocessingDrawing",
    "http://schemas.openxmlformats.org/drawingml/2006/chart",
    "http://schemas.openxmlformats.org/drawingml/2006/diagram",
    "http://schemas.microsoft.com/office/word/2010/"
    "wordprocessingShape",
    "http://schemas.microsoft.com/office/word/2010/"
    "wordprocessingGroup",
    "http://schemas.microsoft.com/office/word/2010/"
    "wordprocessingCanvas",
    "http://schemas.microsoft.com/office/drawing/2010/main",
    "urn:schemas-microsoft-com:vml",
    "urn:schemas-microsoft-com:office:office",
    "urn:schemas-microsoft-com:office:word",
    "urn:schemas-microsoft-com:office:excel",
    "urn:schemas-microsoft-com:office:powerpoint",
    "http://schemas.openxmlformats.org/officeDocument/2006/math",
    "http://schemas.microsoft.com/office/word/2010/wordml",
    "http://schemas.microsoft.com/office/word/2012/wordml",
    "http://schemas.microsoft.com/office/word/2015/wordml",
    "http://schemas.microsoft.com/office/word/2015/wordml/symex",
    "http://schemas.microsoft.com/office/word/2016/wordml/cid",
    "http://schemas.microsoft.com/office/word/2018/wordml/cex",
    "http://schemas.microsoft.com/office/word/2020/wordml/sdtdatahash",
    "http://schemas.microsoft.com/office/word/2023/wordml/sdtformatlock",
    "http://schemas.microsoft.com/office/word/2010/wordprocessingDrawing",
    "http://schemas.microsoft.com/office/drawing/2012/main",
    "http://schemas.microsoft.com/office/drawing/2014/main",
    "http://schemas.microsoft.com/office/drawing/2016/main",
    "http://schemas.openxmlformats.org/officeDocument/2006/"
    "bibliography",
    "http://schemas.openxmlformats.org/officeDocument/2006/"
    "customXml",
    "http://schemas.microsoft.com/office/2006/metadata/core-properties",
))


def _mc_branch_skips(root, ns_decls):
    """(skip_ids, chosen_fallback_ids) for mc:AlternateContent.

    Word displays the first mc:Choice whose Requires prefixes all
    resolve (through the part's own bindings) to namespaces it
    understands, else the mc:Fallback; every other branch is not
    displayed text. Counting every Choice let a second Choice —
    or a Choice requiring an unknown extension — prove contains
    while Word showed the Fallback. A Choice with no Requires
    (minimal generators) counts as supported, as before."""
    skip, chosen_fallback = set(), set()
    for elem in root.iter():
        if _local(elem.tag) != "AlternateContent":
            continue
        branches = [c for c in elem
                    if _local(c.tag) in ("Choice", "Fallback")]
        if not branches:
            continue
        chosen = None
        for branch in branches:
            if _local(branch.tag) != "Choice":
                continue
            requires = (branch.get("Requires") or "").split()
            if all((ns_decls or {}).get(prefix) in _MC_KNOWN_URIS
                   for prefix in requires):
                chosen = branch
                break
        if chosen is None:
            chosen = next((b for b in branches
                           if _local(b.tag) == "Fallback"), None)
        for branch in branches:
            if branch is not chosen:
                skip.add(id(branch))
            elif _local(branch.tag) == "Fallback":
                chosen_fallback.add(id(branch))
    return skip, chosen_fallback


_SCHEME_SLOTS = {
    "bg1": "lt1", "tx1": "dk1", "bg2": "lt2", "tx2": "dk2",
    "lt1": "lt1", "dk1": "dk1", "lt2": "lt2", "dk2": "dk2",
    "accent1": "accent1", "accent2": "accent2",
    "accent3": "accent3", "accent4": "accent4",
    "accent5": "accent5", "accent6": "accent6",
    "hlink": "hlink", "folHlink": "folHlink",
}
_PRST_COLOURS = {
    "white": (255, 255, 255), "black": (0, 0, 0),
    "red": (255, 0, 0), "green": (0, 128, 0),
    "blue": (0, 0, 255), "yellow": (255, 255, 0),
    "gray": (128, 128, 128), "grey": (128, 128, 128),
}


def _drawingml_colour(fill_elem, theme=None):
    """Colour spec of a DrawingML solidFill element, or None.
    srgbClr/sysClr resolve directly, schemeClr through the
    theme part when present; tint/shade approximate (flagged,
    so the near-identical band tightens); alpha 0 is fully
    transparent; any other colour transform is unresolvable
    and its text counts."""
    ns = _ns(fill_elem.tag)
    for node in fill_elem:
        if _ns(node.tag) != ns:
            continue
        name = _local(node.tag)
        if name == "srgbClr":
            rgb = _hex_rgb(node.get("val") or "")
        elif name == "sysClr":
            rgb = _hex_rgb(node.get("lastClr") or "")
        elif name == "schemeClr":
            slot = _SCHEME_SLOTS.get(node.get("val") or "")
            rgb = (theme or {}).get(slot) if slot else None
            if rgb is None:
                return ("spec", "scheme:" + (node.get("val") or ""))
        elif name == "prstClr":
            rgb = _PRST_COLOURS.get(
                (node.get("val") or "").strip().lower())
            if rgb is None:
                return _UNKNOWN
        else:
            continue
        if rgb is None:
            return _UNKNOWN
        approx = False
        for mod in node:
            if _ns(mod.tag) != ns:
                continue
            mod_name = _local(mod.tag)
            try:
                amount = int(mod.get("val") or "") / 100000
            except ValueError:
                return _UNKNOWN
            if mod_name == "alpha":
                if amount == 0:
                    return ("alpha0",)
                if amount < 1:
                    approx = True
                    rgb = tuple(round(c * amount + 255
                                      * (1 - amount)) for c in rgb)
            elif mod_name == "tint":
                approx = True
                rgb = tuple(round(c * (1 - amount) + 255 * amount)
                            for c in rgb)
            elif mod_name == "shade":
                approx = True
                rgb = tuple(round(c * amount) for c in rgb)
            else:
                return _UNKNOWN
        return ("rgb",) + tuple(rgb) + (approx,)
    return None


def _drawingml_shape_bg(elem, theme=None):
    """Explicit fill colour of a shape/chart element (its spPr
    solidFill), _TRANSPARENT for noFill, _UNKNOWN for a
    gradient/picture/pattern fill, None when undeclared (the
    surface behind is then not provable and text counts)."""
    for child in elem:
        if _local(child.tag) != "spPr":
            continue
        for fill in child:
            name = _local(fill.tag)
            if name == "solidFill":
                return _drawingml_colour(fill, theme)
            if name == "noFill":
                return _TRANSPARENT
            if name in ("gradFill", "blipFill", "pattFill",
                        "grpFill"):
                return _UNKNOWN
    return None


def _drawingml_text_hidden(elem, props_name: str, theme=None,
                           bg=None):
    """True/False/None: DrawingML run/paragraph properties prove
    the shape text invisible (size 0, no fill, alpha-0 fill, a
    symbol font whose glyphs are not the stored letters, or a
    fill colour near-identical to the shape/chart background
    it sits on), or declare properties that do not. None = not
    declared here. An undeclared background counts the text:
    white shape text over a dark image is legitimate."""
    ns = _ns(elem.tag)
    props = next((c for c in elem if _local(c.tag) == props_name
                  and _ns(c.tag) == ns), None)
    if props is None:
        return None
    if (props.get("sz") or "").strip() in ("0", "00"):
        return True
    for child in props:
        if _ns(child.tag) != ns:
            continue
        if _local(child.tag) in ("latin", "ea", "cs", "sym") \
                and _is_symbol_font(child.get("typeface")):
            return True
        if _local(child.tag) == "noFill":
            return True
        if _local(child.tag) == "solidFill":
            colour = _drawingml_colour(child, theme)
            if colour == ("alpha0",):
                return True
            if colour is not None and bg is not None \
                    and _colors_invisible(colour, bg):
                return True
    return False


def _style_visibility_hidden(elem) -> bool:
    """VML style="visibility:hidden"/"display:none" on a shape or
    textbox wrapper: Word does not display the shape or its text."""
    style = re.sub(r"\s+", "", (elem.get("style") or "").lower())
    return "visibility:hidden" in style or "display:none" in style


_SHAPE_LOCALS = frozenset((
    "sp", "wsp", "pic", "graphicFrame", "grpSp", "cxnSp",
    "contentPart", "twoCellAnchor", "oneCellAnchor",
    "absoluteAnchor", "inline", "anchor"))


def _hidden_shape_skips(root) -> set:
    """ids of shape elements a cNvPr hidden="1" marks undisplayed.

    The flag sits on the shape's non-visual properties, a sibling
    subtree of its textbox, so a top-down walk cannot see it
    before the text: precompute the nearest shape ancestor of
    each hidden cNvPr and skip that whole shape (a SmartArt/chart
    graphicFrame included — its referenced part displays
    nothing either)."""
    parents = {id(child): elem for elem in root.iter()
               for child in elem}
    skips = set()
    for elem in root.iter():
        if _local(elem.tag) != "cNvPr":
            continue
        if (elem.get("hidden") or "").strip().lower() not in (
                "1", "true", "on"):
            continue
        node = parents.get(id(elem))
        while node is not None and _local(node.tag) \
                not in _SHAPE_LOCALS:
            node = parents.get(id(node))
        if node is not None:
            skips.add(id(node))
    return skips


def _docx_part_text(root, styles: dict = None, theme: dict = None,
                    page_bg=None, note_refs: dict = None,
                    ns_decls: dict = None, numbering: dict = None,
                    update_fields: bool = False, path: str = ""):
    """(visible text, invisible excluded, altChunk ids,
    graphic refs).

    Visible run text: w:t nodes joined run-to-run, paragraphs and
    breaks as newlines, plus textbox/shape text (w:txbxContent
    under its DrawingML/VML wrappers, DrawingML a:t inside a
    drawing) — Word displays it, so a needle there must not
    escape not_contains. SmartArt (dgm:relIds) and chart
    (c:chart) drawings display text from a referenced part; the
    (kind, rel id) pairs are returned for the caller to resolve,
    only from branches/runs Word displays. Deleted/moved-from
    revisions, vanish/hidden runs, cNvPr-hidden shapes, size-0
    and foreground-on-same-background runs, ruby annotation, and
    the mc:AlternateContent branch Word would not display are
    not visible text.
    Iterative: deeply nested sdt/smartTag wrappers in a real
    document must not blow the recursion limit."""
    styles = styles or {}
    theme = theme or {}
    if page_bg is None:
        page_bg = _WHITE
    ns = _ns(root.tag)
    mc_skip, mc_fallback = _mc_branch_skips(root, ns_decls)
    shape_skip = _hidden_shape_skips(root)
    defaults = styles.get(None) or {}
    paragraphs = []  # (text, paragraph mark deleted, story)
    paragraph_chars = 0
    buffers = []
    buffer_marks = []  # paragraph-mark-deleted per open buffer
    buffer_join = []   # next nested paragraph joins this buffer
    excluded = 0
    alt_chunks = []
    graphic_refs = []
    range_skip = 0  # inside a moveFrom/del range marker pair
    numbering_counters = {}
    base_ctx = {"para_rpr": {}, "para_shd": None,
                "para_hidden": None, "cell_shd": None,
                "bg_unknown": False, "in_shape": False,
                "in_txbx": False, "shape_hidden": False,
                "shape_bg": None, "caps": False,
                "shape_caps": False,
                "bullet_counters": {}, "bullet_scope": None,
                "lst_bullets": {}, "field_dirty": [False],
                "story": None}
    # (elem, exiting, skip, ctx)
    stack = [(root, False, False, base_ctx)]
    while stack:
        elem, exiting, skip, ctx = stack.pop()
        name = _local(elem.tag)
        if exiting:
            text = "".join(buffers.pop())
            mark_deleted = buffer_marks.pop()
            buffer_join.pop()
            if buffers:
                # A tracked-deleted paragraph mark merges this
                # paragraph with the next in the final view:
                # no separator between them.
                leading = "" if buffer_join[-1] else "\n"
                buffers[-1].append(
                    leading + text
                    + ("" if mark_deleted else "\n"))
                buffer_join[-1] = mark_deleted
            else:
                # A huge list label repeated per paragraph expands
                # past the part caps: name the cap, do not OOM.
                paragraph_chars += len(text) + 1
                if paragraph_chars > MAX_TEXT_CHARS:
                    raise DocumentError(
                        f"{path}: extracted text is over the "
                        f"{MAX_TEXT_CHARS // (1024 * 1024)}MiB "
                        f"proof cap; split the document or prove "
                        f"it with file/command checks instead")
                paragraphs.append(
                    (text, mark_deleted, ctx.get("story")))
            continue
        if id(elem) in mc_skip:
            continue  # AlternateContent branch Word does not show
        if id(elem) in shape_skip:
            # cNvPr hidden="1": Word does not display the shape.
            excluded += sum(len(node.text or "")
                            for node in elem.iter()
                            if _local(node.tag) == "t")
            continue
        if _ns(elem.tag) != ns and name not in (
                "AlternateContent", "Choice", "Fallback"):
            # Foreign-namespace markup inside a real document is
            # ignored by Word; its text is not visible text. The
            # mc:AlternateContent trio is the one legitimate
            # cross-namespace wrapper (the displayed branch was
            # picked by _mc_branch_skips). Inside a drawing/pict
            # the wrappers are legitimately foreign (DrawingML
            # graphicData, wps:txbx, VML v:textbox): descend
            # through them to the w:txbxContent Word displays,
            # and take DrawingML a:t shape text — but no other
            # foreign text, and a w:t inside a shape counts only
            # inside txbxContent (see the buffer gate below).
            if ctx.get("in_shape") and not skip and not range_skip:
                if _style_visibility_hidden(elem):
                    continue  # hidden VML shape: no textbox text
                # An explicit shape fill is the background its
                # text sits on: white a:t (or a white w:t in the
                # textbox) on a white-filled shape is invisible,
                # while the same text on a dark fill is shown.
                # No declared fill leaves the background unknown.
                shape_bg = _drawingml_shape_bg(elem, theme)
                if shape_bg is None and elem.get("fillcolor"):
                    rgb = _hex_rgb(
                        (elem.get("fillcolor") or "")
                        .lstrip("#"))
                    shape_bg = ("rgb",) + rgb + (False,) \
                        if rgb else None
                if shape_bg is not None:
                    ctx = dict(ctx, shape_bg=shape_bg,
                               bg_unknown=shape_bg == _UNKNOWN)
                if name == "relIds" and _ns(elem.tag) == (
                        "http://schemas.openxmlformats.org/"
                        "drawingml/2006/diagram"):
                    # SmartArt node text lives in the diagram
                    # data part (r:dm), not inline.
                    graphic_refs.append(
                        ("diagramData", _attr(elem, "dm")))
                    continue
                if name == "chart" and _ns(elem.tag) == (
                        "http://schemas.openxmlformats.org/"
                        "drawingml/2006/chart"):
                    graphic_refs.append(
                        ("chart", _attr(elem, "id")))
                    continue
                if _ns(elem.tag) == ("http://schemas.openxmlformats"
                                     ".org/drawingml/2006/main"):
                    if name == "t" and buffers:
                        if ctx.get("shape_hidden"):
                            excluded += len(elem.text or "")
                        else:
                            shape_text = elem.text or ""
                            buffers[-1].append(
                                shape_text.upper()
                                if ctx.get("shape_caps")
                                else shape_text)
                        continue
                    if name == "br" and buffers:
                        buffers[-1].append("\n")
                        continue
                    if name == "txBody":
                        ctx = dict(
                            ctx, bullet_scope=id(elem),
                            lst_bullets=_lst_style_bullets(elem))
                    elif name == "p":
                        # a:pPr/a:defRPr sizes the paragraph's
                        # runs; a:r/a:rPr overrides per run.
                        hidden = None
                        ppr = next(
                            (c for c in elem
                             if _local(c.tag) == "pPr"
                             and _ns(c.tag) == _ns(elem.tag)), None)
                        if ppr is not None:
                            hidden = _drawingml_text_hidden(
                                ppr, "defRPr", theme,
                                ctx.get("shape_bg"))
                        ctx = dict(
                            ctx, shape_hidden=bool(hidden),
                            shape_caps=bool(_drawingml_cap(
                                ppr, "defRPr")))
                        if buffers and buffers[-1] \
                                and not buffers[-1][-1].endswith("\n"):
                            buffers[-1].append("\n")
                        # The bullet/auto-number label is displayed
                        # text generated from a:buChar/a:buAutoNum
                        # (or the lstStyle level): a needle there
                        # escaped not_contains when only a:t counted.
                        lvl = ppr.get("lvl") if ppr is not None \
                            else None
                        lvl = int(lvl) if lvl is not None and \
                            re.fullmatch(r"[0-8]", lvl.strip()) else 0
                        label = _bullet_label(
                            ppr, ctx.get("lst_bullets", {}).get(lvl),
                            ctx["bullet_counters"],
                            ctx.get("bullet_scope"), lvl)
                        if label and buffers and not hidden:
                            buffers[-1].append(label)
                    elif name in ("r", "fld"):
                        hidden = _drawingml_text_hidden(
                            elem, "rPr", theme,
                            ctx.get("shape_bg"))
                        if hidden is not None:
                            ctx = dict(ctx, shape_hidden=hidden)
                        cap = _drawingml_cap(elem, "rPr")
                        if cap is not None:
                            ctx = dict(ctx, shape_caps=cap)
                stack.extend((c, False, False, ctx)
                             for c in reversed(list(elem)))
            continue
        if name.endswith("RangeStart") and (
                "movefrom" in name.lower() or "delrange" in name.lower()):
            range_skip += 1
            continue
        if name.endswith("RangeEnd") and (
                "movefrom" in name.lower() or "delrange" in name.lower()):
            range_skip = max(0, range_skip - 1)
            continue
        if skip or range_skip or name in (
                "del", "moveFrom", "rt", "rPh") or (
                name == "Fallback" and id(elem) not in mc_fallback):
            continue
        if name.endswith("PrChange") or name == "sectPrChange":
            continue  # previous revision's properties display nothing
        if name in ("fldSimple", "instrText", "fldChar"):
            # A field result is cached text. When the field is
            # dirty, or settings say updateFields, Word regenerates
            # it on open — the cache is not the displayed text, the
            # DOCX twin of XLSX fullCalcOnLoad. Page-number fields
            # (digits only) and hyperlink display text survive an
            # update unchanged, so they stay provable. An
            # INCLUDETEXT/LINK field displays another file's
            # content, like a subdocument reference.
            instr = _attr(elem, "instr") if name == "fldSimple" \
                else (elem.text if name == "instrText" else None)
            field = ""
            if instr:
                match = re.match(r"\s*([A-Za-z]+)", instr)
                field = match.group(1).upper() if match else ""
            if name == "fldChar":
                if (_attr(elem, "fldCharType") or "").strip() \
                        == "begin":
                    ctx["field_dirty"][0] = _truthy(
                        _attr(elem, "dirty"))
                elif (_attr(elem, "fldCharType") or "").strip() \
                        == "end":
                    ctx["field_dirty"][0] = False
            dirty = _truthy(_attr(elem, "dirty")) \
                if name == "fldSimple" else ctx["field_dirty"][0]
            if field in ("INCLUDETEXT", "LINK"):
                raise DocumentError(
                    "document displays an INCLUDETEXT/LINK field "
                    "whose text comes from another file and cannot "
                    "be proven from the package")
            if field and field not in (
                    "PAGE", "NUMPAGES", "SECTIONPAGES", "SECTION",
                    "HYPERLINK") and (dirty or update_fields):
                raise DocumentError(
                    f"document field {field} is "
                    + ("marked dirty" if dirty else
                       "covered by updateFields")
                    + "; the reader regenerates its result on "
                      "open, so the cached result is not the "
                      "displayed text and cannot be proven "
                      "statically — update fields and save "
                      "without the flag")
        if name in ("subDoc", "control"):
            # A subdocument reference displays content from
            # another file (never fetched here) and an ActiveX
            # control displays its own caption/state: neither is
            # text this package proves, so not_contains must not
            # pass over it silently.
            raise DocumentError(
                "document displays a "
                + ("subdocument reference" if name == "subDoc"
                   else "ActiveX control")
                + " whose text cannot be proven from the package")
        if name == "altChunk":
            # Imported content (HTML/MHTML/text/nested DOCX) Word
            # displays inline at this point; the caller resolves
            # and extracts the referenced part.
            alt_chunks.append(_attr(elem, "id"))
            continue
        if note_refs is not None and name in (
                "footnoteReference", "endnoteReference"):
            # Only references that survive to the displayed body
            # pull a note in: one inside a deleted revision or a
            # vanish run (both skipped before descending) displays
            # no note, so its text proves nothing.
            ref_id = _attr(elem, "id")
            if ref_id is not None:
                note_refs[name[:-len("Reference")]].add(ref_id)
            continue
        if name == "p":
            ppr = next((c for c in elem if _local(c.tag) == "pPr"
                        and _ns(c.tag) == ns), None)
            pstyle = None
            if ppr is not None:
                pstyle = next((_attr(c, "val") for c in ppr
                               if _local(c.tag) == "pStyle"
                               and _ns(c.tag) == ns), None)
            if pstyle is None:
                pstyle = defaults.get("default_para")
            para_hidden = ctx["para_hidden"]
            styled = _style_hidden(styles, pstyle)
            if styled is not None:
                para_hidden = styled
            # Paragraph shading: direct pPr, then paragraph style
            # chain, then docDefaults pPr. Transparent at the
            # nearest declaring layer means no paragraph shading.
            para_shd = _ppr_shd(ppr, theme)
            if para_shd is None:
                para_shd = _style_scalar(styles, pstyle, "ppr_shd")
            if para_shd is None:
                para_shd = defaults.get("doc_ppr_shd")
            if para_shd == _TRANSPARENT:
                para_shd = None
            # A drawing/picture in the paragraph may sit behind
            # the text (white caption over a dark image is
            # legitimate), so the fallback background is unknown
            # unless explicit shading/highlight covers it.
            drawing = any(_local(node.tag) in
                          ("drawing", "pict", "object")
                          for node in elem.iter())
            ctx = dict(ctx, para_rpr=_resolved_rpr(styles, pstyle),
                       para_shd=para_shd, para_hidden=para_hidden,
                       bg_unknown=ctx["bg_unknown"] or drawing)
            # w:pPr/w:rPr/w:del (or moveFrom) deletes the
            # paragraph mark itself: in the final view this
            # paragraph merges with the next one.
            mark_deleted = False
            if ppr is not None:
                rpr = next((c for c in ppr
                            if _local(c.tag) == "rPr"
                            and _ns(c.tag) == ns), None)
                if rpr is not None:
                    mark_deleted = any(
                        _local(c.tag) in ("del", "moveFrom")
                        and _ns(c.tag) == ns for c in rpr)
            # The list label Word generates before the paragraph
            # (numbering.xml w:lvlText) is displayed text: direct
            # numPr fields override the paragraph style chain's,
            # then docDefaults; a style linked from the numbering
            # definition (numStyleLink) numbers its paragraphs
            # with no numPr at all.
            num_layers = [_numpr_of(ppr)] + [
                entry.get("numpr")
                for entry in _style_chain(styles, pstyle)] + [
                defaults.get("doc_numpr")]
            ilvl = next((layer[0] for layer in num_layers
                         if layer and layer[0] is not None), None)
            num_id = next((layer[1] for layer in num_layers
                           if layer and layer[1] is not None), None)
            if num_id is None and numbering:
                link = numbering.get("style_link") or {}
                style_id, seen_styles = pstyle, set()
                while style_id and style_id not in seen_styles:
                    seen_styles.add(style_id)
                    if style_id in link:
                        num_id = link[style_id]
                        break
                    style_id = (styles.get(style_id) or {}).get(
                        "based_on")
            label = None
            if num_id is not None:
                if not isinstance(ilvl if ilvl is not None else 0,
                                  int):
                    raise DocumentError(
                        f"{path} is a corrupt DOCX (numbering "
                        f"ilvl {ilvl!r} is not a level); the label "
                        f"a reader shows cannot be proven")
                label = _numbering_label(
                    numbering or {}, numbering_counters, num_id,
                    ilvl if ilvl is not None else 0, path)
            buffers.append([label] if label and not para_hidden
                           else [])
            buffer_marks.append(mark_deleted)
            buffer_join.append(False)
            stack.append((elem, True, False, ctx))
            stack.extend((c, False, False, ctx)
                         for c in reversed(list(elem)))
            continue
        if name == "tbl":
            tblpr = next((c for c in elem if _local(c.tag) == "tblPr"
                          and _ns(c.tag) == ns), None)
            cell_shd = ctx["cell_shd"]
            bg_unknown = ctx["bg_unknown"]
            if tblpr is not None:
                shd = _ppr_shd(tblpr, theme)
                if shd not in (None, _TRANSPARENT):
                    cell_shd = shd
                if any(_local(c.tag) == "tblStyle"
                       and _ns(c.tag) == ns for c in tblpr):
                    # A table style may shade cells (white header
                    # text on a dark band is legitimate); without
                    # explicit cell/paragraph shading the
                    # background is not provably the page colour.
                    bg_unknown = True
            ctx = dict(ctx, cell_shd=cell_shd, bg_unknown=bg_unknown)
        elif name == "tr":
            trpr = next((c for c in elem if _local(c.tag) == "trPr"
                         and _ns(c.tag) == ns), None)
            if trpr is not None and any(
                    _local(c.tag) == "del" and _ns(c.tag) == ns
                    for c in trpr):
                continue  # tracked-deleted row: not displayed
        elif name == "tc":
            tcpr = next((c for c in elem if _local(c.tag) == "tcPr"
                         and _ns(c.tag) == ns), None)
            if tcpr is not None and any(
                    _ns(c.tag) == ns and (
                        _local(c.tag) == "cellDel"
                        or (_local(c.tag) in ("vMerge", "hMerge")
                            and (_attr(c, "val") or "continue")
                            .strip().lower() != "restart"))
                    for c in tcpr):
                # Tracked-deleted cell, or a merged-away
                # continuation cell: Word displays the merge
                # origin only, never this cell's content.
                continue
            shd = _ppr_shd(tcpr, theme)
            ctx = dict(ctx, story=("tc", id(elem)))
            if shd not in (None, _TRANSPARENT):
                ctx = dict(ctx, cell_shd=shd)
        elif name in ("drawing", "pict", "object"):
            if _style_visibility_hidden(elem):
                continue
            # Textbox text inside a shape: the shape fill is the
            # background and we do not parse it.
            ctx = dict(ctx, bg_unknown=True, in_shape=True)
        elif name == "txbxContent":
            # The shape fill, when declared, is the textbox
            # background; only an undeclared fill is unknown.
            ctx = dict(ctx,
                       bg_unknown=ctx.get("shape_bg") is None
                       or ctx.get("shape_bg") == _UNKNOWN,
                       in_shape=True, in_txbx=True,
                       story=("txbx", id(elem)))
        if name == "r":
            if _run_hidden(elem, styles, ctx["para_hidden"]):
                continue
            ctx = dict(ctx, caps=_run_caps(
                elem, styles, ctx, theme))
            # A run carrying a drawing/textbox is never excluded
            # wholesale: the shape content is not sized/coloured
            # by the run properties.
            if not any(_local(node.tag) in
                       ("drawing", "pict", "object", "txbxContent")
                       for node in elem.iter()):
                run_text = _t_text(elem)
                run_bg = ctx.get("shape_bg") \
                    if ctx.get("in_txbx") else None
                if _run_invisible(
                        elem, styles, ctx, theme,
                        run_bg if run_bg not in (
                            None, _TRANSPARENT) else page_bg,
                        run_text):
                    excluded += len(run_text)
                    continue
        if buffers and not (ctx.get("in_shape")
                            and not ctx.get("in_txbx")):
            # Inside a shape, w:t counts only in txbxContent;
            # DrawingML a:t is taken in the foreign branch above.
            if name == "t":
                run_text = elem.text or ""
                buffers[-1].append(
                    run_text.upper() if ctx.get("caps")
                    else run_text)
                continue
            if name == "tab":
                buffers[-1].append("\t")
                continue
            if name in ("br", "cr"):
                buffers[-1].append("\n")
                continue
            if name in ("sym", "noBreakHyphen", "softHyphen"):
                glyph = _t_text(elem)
                buffers[-1].append(
                    glyph.upper() if ctx.get("caps") else glyph)
                continue
        stack.extend((c, False, False, ctx)
                     for c in reversed(list(elem)))
    # Paragraphs join with a newline, except across a deleted
    # paragraph mark within the same story (body, one table
    # cell, one textbox), where the final view merges them.
    parts = []
    for index, (text, mark_deleted, story) in enumerate(paragraphs):
        parts.append(text)
        if index + 1 < len(paragraphs):
            joined = mark_deleted \
                and paragraphs[index + 1][2] == story
            parts.append("" if joined else "\n")
    return "".join(parts), excluded, alt_chunks, graphic_refs


_MAIN_CONTENT_TYPES = {
    "docx": "application/vnd.openxmlformats-officedocument."
            "wordprocessingml.document.main+xml",
    "xlsx": "application/vnd.openxmlformats-officedocument."
            "spreadsheetml.sheet.main+xml",
}


def _check_content_type(oz: _OfficeZip, main: str, fmt: str) -> None:
    """The package's declared content type for the main part must
    match the claimed format. A spreadsheet (or macro-enabled /
    template) main part wearing a .docx name is a format lie Word
    rejects or warns on; minimal generators that declare no
    override for the main part are left alone."""
    if "[Content_Types].xml" not in oz.names:
        return
    root = oz.xml("[Content_Types].xml")
    declared = set()
    for elem in root:
        if _local(elem.tag) != "Override" \
                or _ns(elem.tag) != _ns(root.tag):
            continue
        part_name = (elem.get("PartName") or "").lstrip("/")
        if part_name == main:
            declared.add((elem.get("ContentType") or "")
                         .strip().lower())
    if declared and declared != {_MAIN_CONTENT_TYPES[fmt]}:
        raise DocumentError(
            f"{oz.path} is not a valid {fmt.upper()} (main part "
            f"{main} declares content type "
            f"{sorted(declared)[0]!r}, not "
            f"{_MAIN_CONTENT_TYPES[fmt]!r})")


def _html_text(raw: bytes) -> str:
    """Displayed text of an HTML altChunk part: head/script/style/
    template/noscript, comments, and provably hidden elements
    (hidden attribute, aria-hidden, display:none and friends)
    are not displayed text."""
    import html as _html
    text = raw.decode("utf-8", errors="replace")
    text, _removed = _strip_hidden_html(text, document=True)
    text = re.sub(r"<\s*(?:br|/p|/div|/tr|/li|/h[1-6])\b[^>]*>",
                  "\n", text, flags=re.I)
    text = re.sub(r"<[^>]+>", " ", text)
    return _html.unescape(text)


def _alt_chunk_text(oz: _OfficeZip, rels: dict, rel_id, depth: int):
    """Text of a w:altChunk part Word displays inline. HTML,
    MHTML, plain text, and nested DOCX are extracted; anything
    else (or an external target) is refused by name rather than
    silently dropped, so not_contains cannot pass over it."""
    rel = rels.get(rel_id)
    if rel is None or rel[2] or rel[1] is None \
            or rel[1] not in oz.names:
        raise DocumentError(
            f"{oz.path} is a corrupt DOCX (altChunk references a "
            f"missing or external part)")
    if rel[0] and not rel[0].endswith("/aFChunk"):
        raise DocumentError(
            f"{oz.path} is a corrupt DOCX (altChunk relationship "
            f"has type {rel[0]!r}, not aFChunk)")
    raw = oz.read(rel[1])
    if raw.startswith(b"PK\x03\x04"):
        if depth >= 3:
            raise DocumentError(
                f"{oz.path}: altChunk documents nest over the "
                f"3-level proof cap")
        return _extract_docx(raw, depth + 1)["text"]
    lowered = raw[:4096].lower()
    if rel[1].lower().endswith((".mht", ".mhtml")) \
            or b"content-type: multipart" in lowered \
            or lowered.startswith(b"mime-version:"):
        import email
        import email.policy
        message = email.message_from_bytes(
            raw, policy=email.policy.default)
        chunks = []
        for part in message.walk():
            if part.get_content_maintype() != "text":
                continue
            payload = part.get_payload(decode=True) or b""
            if part.get_content_subtype() == "html":
                chunks.append(_html_text(payload))
            elif part.get_content_subtype() == "plain":
                chunks.append(payload.decode("utf-8",
                                             errors="replace"))
        return _join_capped(chunks, oz.path)
    if rel[1].lower().endswith((".html", ".htm", ".xhtml")) \
            or b"<html" in lowered or b"<!doctype html" in lowered:
        return _html_text(raw)
    if rel[1].lower().endswith((".txt", ".text")) \
            or b"\x00" not in raw:
        return raw.decode("utf-8", errors="replace")
    raise DocumentError(
        f"{oz.path}: altChunk part {rel[1]} is a format the "
        f"document check cannot prove (not HTML/MHTML/text/DOCX)")


def _extract_docx(path, _alt_depth: int = 0) -> dict:
    with _OfficeZip(path, "docx") as oz:
        main = _main_part(oz, "word/document.xml", "docx")
        _check_content_type(oz, main, "docx")
        main_dir = posixpath.dirname(main)
        root = oz.xml(main)
        if _local(root.tag) != "document":
            raise DocumentError(
                f"{oz.path} is a zip but not a DOCX (main part {main} "
                f"is not a wordprocessing document)")
        doc_rels = _rels(oz, _part_rels_name(main), main_dir)
        theme = _theme_colors(oz, doc_rels, main_dir)
        styles = _docx_styles(oz, main_dir, doc_rels, theme)
        # Page background: w:background declares the page colour
        # (white text on a dark page is legitimate); absent, the
        # page is the default white. An unresolvable background
        # colour makes the fallback background unknown.
        page_bg = _WHITE
        for child in root:
            if _local(child.tag) == "background" \
                    and _ns(child.tag) == _ns(root.tag):
                page_bg = _docx_color(child, theme, "color") \
                    or _UNKNOWN
                break
        numbering = _docx_numbering(oz, main_dir, doc_rels, theme,
                                    page_bg)
        settings_part = _rel_part(
            oz, doc_rels, "/settings",
            posixpath.join(main_dir, "settings.xml"))
        settings_root = oz.xml(settings_part) \
            if settings_part is not None else None
        update_fields = settings_root is not None and any(
            _local(child.tag) == "updateFields"
            and _ns(child.tag) == _ns(settings_root.tag)
            and _toggle_on(child) for child in settings_root)
        texts, excluded = [], 0
        note_refs = {"footnote": set(), "endnote": set()}

        def _collect(part_root, refs=None, part=None):
            nonlocal excluded
            part_text, part_excluded, alt_ids, graphic_refs = \
                _docx_part_text(
                    part_root, styles, theme, page_bg, refs,
                    oz.ns_decls.get(part or main), numbering,
                    update_fields, oz.path)
            texts.append(part_text)
            excluded += part_excluded
            if alt_ids or graphic_refs:
                part = part or main
                rels = doc_rels if part == main else _rels(
                    oz, _part_rels_name(part),
                    posixpath.dirname(part))
                for rel_id in alt_ids:
                    texts.append(_alt_chunk_text(
                        oz, rels, rel_id, _alt_depth))
                for kind, rel_id in graphic_refs:
                    # Displayed SmartArt/chart text lives in the
                    # referenced part; a missing/external/wrong-
                    # type target is corrupt, not silently
                    # text-free (not_contains must not pass over
                    # a diagram nobody read). An unreferenced
                    # diagram/chart part is an orphan: no text.
                    rel = rels.get(rel_id)
                    if rel is None or rel[2] or rel[1] is None \
                            or rel[1] not in oz.names:
                        raise DocumentError(
                            f"{oz.path} is a corrupt DOCX "
                            f"(displayed {kind} references a "
                            f"missing or external part)")
                    if rel[0] and not rel[0].endswith("/" + kind):
                        raise DocumentError(
                            f"{oz.path} is a corrupt DOCX "
                            f"({kind} relationship has type "
                            f"{rel[0]!r}, not {kind})")
                    texts.extend(_drawingml_part_text(
                        oz.xml(rel[1]), theme))

        _collect(root, note_refs, main)
        # Headers/footers count only when a section references them
        # in a role Word actually displays: an orphan
        # word/header9.xml is never displayed, a first-page header
        # only displays when its section sets w:titlePg, and an
        # even-page header only when settings enable
        # w:evenAndOddHeaders. A referenced-but-never-displayed
        # header proves nothing.
        even_odd = []

        def _even_odd_headers():
            if not even_odd:
                values = set()
                if settings_root is not None:
                    for child in settings_root:
                        if _local(child.tag) == "evenAndOddHeaders" \
                                and _ns(child.tag) == \
                                _ns(settings_root.tag):
                            values.add(_toggle_on(child))
                if len(values) > 1:
                    raise DocumentError(
                        f"{oz.path} is a corrupt DOCX (settings "
                        f"declare evenAndOddHeaders both on and "
                        f"off); refusing to guess whether a reader "
                        f"shows even-page headers")
                even_odd.append(bool(values and values.pop()))
            return even_odd[0]

        seen_parts = set()
        seen_roles = {}
        mc_skip, _mc_fb = _mc_branch_skips(
            root, oz.ns_decls.get(main))
        # Walk with the enclosing sectPr's titlePg in scope. A
        # sectPr inside a deleted/moved-from revision, an
        # unselected mc:AlternateContent branch, a textbox, or a
        # moveFrom/del range is not a section Word displays, so
        # its header references pull in nothing.
        walk = [(root, False, None, False)]
        range_skip = 0
        while walk:
            elem, title_pg, sect_id, in_sect = walk.pop()
            name = _local(elem.tag)
            if id(elem) in mc_skip or name in (
                    "del", "moveFrom", "rt", "rPh", "drawing",
                    "pict", "object", "txbxContent") or (
                    name.endswith("PrChange")
                    or name == "sectPrChange"):
                # A sectPr inside a tracked property change is the
                # previous revision's section: its headers are not
                # displayed, and a headerReference outside a sectPr
                # is not a section header at all.
                continue
            if name.endswith("RangeStart") and (
                    "movefrom" in name.lower()
                    or "delrange" in name.lower()):
                range_skip += 1
                continue
            if name.endswith("RangeEnd") and (
                    "movefrom" in name.lower()
                    or "delrange" in name.lower()):
                range_skip = max(0, range_skip - 1)
                continue
            if name == "sectPr" and _ns(elem.tag) == _ns(root.tag):
                sect_id = id(elem)
                title_pg = any(
                    _local(child.tag) == "titlePg"
                    and _ns(child.tag) == _ns(root.tag)
                    and _toggle_on(child) for child in elem)
            if name in ("headerReference", "footerReference") \
                    and _ns(elem.tag) == _ns(root.tag) \
                    and in_sect and not range_skip:
                kind = name[:-len("Reference")]
                raw_role = _attr(elem, "type")
                role = "default" if raw_role is None \
                    else raw_role.strip().lower()
                if role not in ("default", "first", "even"):
                    raise DocumentError(
                        f"{oz.path} is a corrupt DOCX ({kind} "
                        f"reference role {raw_role!r} is not "
                        f"default/first/even); refusing to guess "
                        f"whether a reader shows it")
                if role == "first" and not title_pg:
                    pass  # never displayed: no first-page header
                elif role == "even" and not _even_odd_headers():
                    pass  # never displayed: even/odd headers off
                else:
                    rel = doc_rels.get(_attr(elem, "id"))
                    if rel is None or rel[1] is None \
                            or rel[1] not in oz.names:
                        raise DocumentError(
                            f"{oz.path} is a corrupt DOCX (section "
                            f"references a missing header/footer part)")
                    if rel[0] and not rel[0].endswith("/" + kind):
                        raise DocumentError(
                            f"{oz.path} is a corrupt DOCX "
                            f"({kind}Reference relationship has "
                            f"type {rel[0]!r}, not {kind})")
                    role_key = (sect_id, kind, role)
                    if seen_roles.get(role_key, rel[1]) != rel[1]:
                        raise DocumentError(
                            f"{oz.path} is a corrupt DOCX (one "
                            f"section declares two {role} {kind}s); "
                            f"refusing to guess which one a reader "
                            f"shows")
                    seen_roles[role_key] = rel[1]
                    if rel[1] not in seen_parts:
                        seen_parts.add(rel[1])
                        part_root = oz.xml(rel[1])
                        if _local(part_root.tag) != (
                                "hdr" if kind == "header" else "ftr"):
                            raise DocumentError(
                                f"{oz.path} is a corrupt DOCX "
                                f"({kind} part {rel[1]} is not a "
                                f"{kind} part)")
                        # A note reference in a displayed header/
                        # footer displays its note too.
                        _collect(part_root, note_refs, rel[1])
            walk.extend(
                (child, title_pg, sect_id,
                 name == "sectPr" and _ns(elem.tag) == _ns(root.tag))
                for child in reversed(list(elem)))
        # Footnotes/endnotes count only for notes displayed text
        # references (note_refs, collected during the body and
        # header/footer walks so deleted/hidden references do
        # not count, and closed over notes referencing further
        # notes); separator entries and orphan notes are not
        # displayed text.
        collected_notes = {"footnote": set(), "endnote": set()}
        while any(note_refs[kind] - collected_notes[kind]
                  for kind in collected_notes):
            for kind in ("footnote", "endnote"):
                ref_ids = note_refs[kind] - collected_notes[kind]
                if not ref_ids:
                    continue
                collected_notes[kind] |= ref_ids
                part = next((target for rtype, target, _ext
                             in doc_rels.values()
                             if rtype.endswith("/" + kind + "s")), None)
                if part is None or part not in oz.names:
                    raise DocumentError(
                        f"{oz.path} is a corrupt DOCX (displayed "
                        f"text references {kind}s but the {kind}s "
                        f"part is missing)")
                notes_root = oz.xml(part)
                seen_note_ids = set()
                for entry in notes_root:
                    if _local(entry.tag) != kind \
                            or _ns(entry.tag) != _ns(notes_root.tag):
                        continue
                    note_id = _attr(entry, "id")
                    if note_id is not None:
                        if note_id in seen_note_ids:
                            raise DocumentError(
                                f"{oz.path} is a corrupt DOCX "
                                f"(duplicate {kind} Id {note_id!r}); "
                                f"refusing to guess which note a "
                                f"reader shows")
                        seen_note_ids.add(note_id)
                    if note_id not in ref_ids:
                        continue
                    if (_attr(entry, "type") or "").strip().lower() \
                            in ("separator",
                                "continuationseparator",
                                "continuationnotice"):
                        continue
                    _collect(entry, note_refs, part)
        text = _join_capped(texts, oz.path)
        pages = None
        app_part = next(
            (target for rtype, target, _ext
             in _rels(oz, "_rels/.rels", "").values()
             if rtype.endswith("/extended-properties")
             and target in oz.names), None)
        if app_part is None and "docProps/app.xml" in oz.names:
            app_part = "docProps/app.xml"
        if app_part is not None:  # Word's own page metadata
            try:
                app_root = oz.xml(app_part)
            except DocumentError:
                app_root = None  # optional metadata: corrupt = unknown
            if app_root is not None:
                values = set()
                for elem in app_root.iter():
                    if _local(elem.tag) == "Pages" and elem.text \
                            and _ns(elem.tag) == _ns(app_root.tag):
                        digits = elem.text.strip()
                        # A 5000-digit Pages value must not crash
                        # int conversion; implausible counts are
                        # unknown, not proof.
                        if digits.isdigit() and len(digits) <= 7:
                            value = int(digits)
                            if 1 <= value <= 1000000:
                                values.add(value)
                # Two different Pages values are ambiguous
                # metadata, like every other duplicate identity:
                # unknown, never whichever copy comes first.
                if len(values) == 1:
                    pages = values.pop()
        if pages is not None:
            # Metadata is a claim, not a render: a one-line DOCX
            # declaring Pages=999999 proved min_pages=500000.
            # Trust it only within a generous plausibility bound
            # from what the package actually contains — extracted
            # text, paragraph count, explicit page/section
            # breaks, and drawings (a picture book's pages) —
            # beyond it the count is unknown, not proof. The
            # bound is loose (a sparse form or title pages stay
            # trusted); it only refuses counts no rendering of
            # this content could reach.
            breaks = drawings = paragraphs = 0
            for elem in root.iter():
                if _ns(elem.tag) != _ns(root.tag):
                    continue
                name = _local(elem.tag)
                if name == "p":
                    paragraphs += 1
                elif name in ("drawing", "pict", "object",
                              "lastRenderedPageBreak",
                              "pageBreakBefore"):
                    drawings += 1
                elif name == "br" and (
                        _attr(elem, "type") or "").strip() \
                        .lower() == "page":
                    breaks += 1
                elif name == "sectPr":
                    breaks += 1
            allowance = 5 + len(text) // 10 + paragraphs // 5 \
                + breaks + drawings
            if pages > allowance:
                pages = None
    doc = {"format": "docx", "pages": pages, "text": text,
           "method": "zip-xml"}
    if excluded:
        doc["invisible_text_excluded"] = excluded
    return doc


# ---------------------------------------------------------------- XLSX ---

def _rich_runs(elem, theme: dict, palette) -> list:
    """[(text, colour_spec_or_None, size_or_None, font_or_None)]
    for a shared string / inline string: plain <t> plus rich-text
    <r> runs with their own rPr colour/size/font. Phonetic guides
    and foreign-namespace markup are not cell text."""
    ns = _ns(elem.tag)
    runs = []
    for child in elem:
        if _ns(child.tag) != ns:
            continue
        if _local(child.tag) == "t":
            runs.append((child.text or "", None, None, None))
        elif _local(child.tag) == "r":
            color = size = font_name = None
            for node in child:
                if _ns(node.tag) == ns and _local(node.tag) == "rPr":
                    color, size, font_name = _font_props(
                        node, theme, palette)
            runs.append((_t_text(child), color, size, font_name))
    return runs


def _shared_strings(oz: _OfficeZip, workbook_dir: str,
                    theme: dict = None, palette=None,
                    rels: dict = None) -> list:
    """Shared-string table: one entry per <si>, as rich-text runs
    (phonetic guides excluded)."""
    part = _rel_part(oz, rels, "/sharedStrings",
                     posixpath.join(workbook_dir,
                                    "sharedStrings.xml"))
    if part is None:
        return []
    root = oz.xml(part)
    return [_rich_runs(si, theme or {}, palette)
            for si in root if _local(si.tag) == "si"
            and _ns(si.tag) == _ns(root.tag)]


def _visible_sheets(oz: _OfficeZip, workbook_part: str):
    """(part, sheet-name) for visible sheets, in workbook order.

    The workbook maps sheet names + visibility to parts through its
    rels. Hidden/veryHidden sheets are not evidence a reader can
    see, so their cells do not count. A workbook declaring a hidden
    sheet whose parts cannot be mapped is refused: falling back to
    every worksheet part would resurrect the hidden cells. Only a
    workbook with no hidden sheets and no usable mapping (minimal
    generators) falls back to worksheet parts in name order."""
    workbook_dir = posixpath.dirname(workbook_part)
    sheet_dir = posixpath.join(workbook_dir, "worksheets")
    parts = sorted(n for n in oz.names
                   if re.match(re.escape(sheet_dir) + r"/[^/]+\.xml$", n))
    workbook = oz.xml(workbook_part)
    if _local(workbook.tag) != "workbook":
        raise DocumentError(
            f"{oz.path} is a zip but not an XLSX (main part "
            f"{workbook_part} is not a workbook)")
    rels = _rels(oz, _part_rels_name(workbook_part), workbook_dir)
    declared = []
    for elem in workbook.iter():
        if _local(elem.tag) == "sheet" \
                and _ns(elem.tag) == _ns(workbook.tag):
            rel = rels.get(_attr(elem, "id"))
            declared.append((elem.get("name"),
                             (elem.get("state") or "visible")
                             .strip().lower() or "visible",
                             rel[1] if rel else None,
                             rel[0] if rel else ""))
    if not declared:
        return [(part, None) for part in parts]
    sheet_names = [name.casefold()
                   for name, _state, _part, _type in declared if name]
    if len(set(sheet_names)) != len(sheet_names):
        raise DocumentError(
            f"{oz.path} is a corrupt XLSX (duplicate sheet name); "
            f"Excel sheet names are unique case-insensitively")
    hidden_declared = any(state in ("hidden", "veryhidden")
                          for _name, state, _part, _t in declared)
    # A worksheet part may live outside worksheets/ when the
    # relationship says it is a worksheet; a sheet element whose
    # relationship points at some other part type (styles,
    # sharedStrings) maps to nothing a reader displays as cells.
    mapped = [(name, state, part)
              for name, state, part, rtype in declared
              if part in parts or (part in oz.names
                                   and rtype.endswith("/worksheet"))]
    if len(mapped) < len(declared):
        if hidden_declared:
            raise DocumentError(
                f"{oz.path} is an XLSX with a hidden sheet that "
                f"cannot be mapped to a worksheet part; refusing "
                f"to guess which sheets are hidden")
        if not mapped:
            return [(part, None) for part in parts]
    visible = [(part, name) for name, state, part in mapped
               if state == "visible"]
    if len({part for part, _name in visible}) != len(visible):
        raise DocumentError(
            f"{oz.path} is a corrupt XLSX (two visible sheets map "
            f"to the same worksheet part)")
    return visible


# Standard indexed-colour palette (indexes 0-63; 64/65 are the
# system foreground/background and stay unresolvable specs).
_INDEXED_PALETTE = tuple(_hex_rgb(h) for h in (
    "000000", "FFFFFF", "FF0000", "00FF00", "0000FF", "FFFF00",
    "FF00FF", "00FFFF", "000000", "FFFFFF", "FF0000", "00FF00",
    "0000FF", "FFFF00", "FF00FF", "00FFFF", "800000", "008000",
    "000080", "808000", "800080", "008080", "C0C0C0", "808080",
    "9999FF", "993366", "FFFFCC", "CCFFFF", "660066", "FF8080",
    "0066CC", "CCCCFF", "000080", "FF00FF", "FFFF00", "00FFFF",
    "800080", "800000", "008080", "0000FF", "00CCFF", "CCFFFF",
    "CCFFCC", "FFFF99", "99CCFF", "FF99CC", "CC99FF", "FFCC99",
    "3366FF", "33CCFF", "99CCFF", "FFCC00", "FF9900", "FF6600",
    "666699", "969696", "003366", "339966", "003300", "333300",
    "993300", "993366", "333399", "333333"))


def _xlsx_color(elem, theme: dict, palette):
    """Colour spec from an XLSX <color>/<fgColor>/<bgColor>."""
    if _truthy(elem.get("auto")):
        return _AUTO
    rgb = (elem.get("rgb") or "").strip()
    if rgb:
        if re.fullmatch(r"[0-9A-Fa-f]{8}", rgb):
            alpha = int(rgb[:2], 16)
            base = _hex_rgb(rgb[2:])
            if alpha == 0:
                return ("alpha0",)
            if alpha < 255:
                return ("rgba",) + base + (alpha,)
            return ("rgb",) + base + (False,)
        base = _hex_rgb(rgb)
        return ("rgb",) + base + (False,) if base else _UNKNOWN
    theme_idx = (elem.get("theme") or "").strip()
    if theme_idx:
        tint_raw = (elem.get("tint") or "").strip()
        if not re.fullmatch(r"\d{1,3}", theme_idx) \
                or int(theme_idx) >= len(_XLSX_THEME_SLOTS):
            return ("spec", ("xtheme", theme_idx, tint_raw))
        slot = _XLSX_THEME_SLOTS[int(theme_idx)]
        base = theme.get(slot)
        try:
            tint = float(tint_raw) if tint_raw else 0.0
        except ValueError:
            tint = None
        if base is None or tint is None or not -1.0 <= tint <= 1.0:
            return ("spec", ("xtheme", theme_idx, tint_raw))
        if tint == 0:
            return ("rgb",) + base + (False,)
        if tint > 0:  # lighten toward white
            return ("rgb",) + tuple(
                round(c + (255 - c) * tint) for c in base) + (True,)
        return ("rgb",) + tuple(  # darken toward black
            round(c * (1 + tint)) for c in base) + (True,)
    indexed = (elem.get("indexed") or "").strip()
    if indexed:
        if not re.fullmatch(r"\d{1,3}", indexed):
            return ("spec", ("xindexed", indexed))
        index = int(indexed)
        if palette is not None:  # workbook-defined palette wins
            if index < len(palette) and palette[index] is not None:
                return ("rgb",) + palette[index] + (False,)
            return ("spec", ("xindexed", indexed))
        if index < len(_INDEXED_PALETTE):
            return ("rgb",) + _INDEXED_PALETTE[index] + (False,)
        return ("spec", ("xindexed", indexed))
    return _UNKNOWN


def _font_props(font, theme: dict, palette):
    """(colour_spec_or_None, size_or_None, font_name_or_None) from
    a <font> or a rich-text <rPr> (<name> in styles, <rFont> in
    rich text). Only same-namespace children count."""
    ns = _ns(font.tag)
    color = size = font_name = None
    for child in font:
        if _ns(child.tag) != ns:
            continue
        if _local(child.tag) == "color":
            color = _xlsx_color(child, theme, palette)
        elif _local(child.tag) == "sz":
            val = (child.get("val") or "").strip()
            try:
                size = float(val) if val else None
            except ValueError:
                size = None
        elif _local(child.tag) in ("name", "rFont"):
            font_name = child.get("val")
    return color, size, font_name


_PATTERN_DENSITY = {"darkgray": 0.75, "mediumgray": 0.5,
                    "lightgray": 0.25, "gray125": 0.125,
                    "gray0625": 0.0625}


def _fill_bg(fill, theme: dict, palette):
    """Effective background spec of one <fill>: a colour,
    _TRANSPARENT (no fill), or _UNKNOWN (pattern/gradient whose
    rendering we cannot prove)."""
    ns = _ns(fill.tag)
    for child in fill:
        if _ns(child.tag) != ns:
            continue
        if _local(child.tag) == "gradientFill":
            stops = []
            for stop in child:
                if _ns(stop.tag) != ns or _local(stop.tag) != "stop":
                    continue
                for node in stop:
                    if _ns(node.tag) == ns \
                            and _local(node.tag) == "color":
                        stops.append(
                            _xlsx_color(node, theme, palette))
            if stops and len(set(stops)) == 1 \
                    and stops[0] not in (_AUTO, _UNKNOWN):
                return _TRANSPARENT if stops[0] == ("alpha0",) \
                    else stops[0]
            return _UNKNOWN
        if _local(child.tag) != "patternFill":
            continue
        pattern = (child.get("patternType") or "none").strip().lower()
        if pattern == "none":
            return _TRANSPARENT
        specs = {}
        for node in child:
            if _ns(node.tag) == ns and _local(node.tag) in (
                    "fgColor", "bgColor"):
                specs[_local(node.tag)] = _xlsx_color(
                    node, theme, palette)
        fg, bg = specs.get("fgColor"), specs.get("bgColor")
        if fg == ("alpha0",):
            fg = _TRANSPARENT
        if bg == ("alpha0",):
            bg = _TRANSPARENT
        if pattern == "solid":
            return fg if fg is not None else _UNKNOWN
        if fg is not None and fg == bg \
                and fg not in (_AUTO, _UNKNOWN):
            return fg  # pattern in one colour is a solid fill
        density = _PATTERN_DENSITY.get(pattern)
        if density is not None and fg is not None \
                and fg[0] == "rgb":
            base = bg if bg is not None and bg[0] == "rgb" else \
                _WHITE if bg in (None, _TRANSPARENT) else None
            if base is not None:
                return _blend(fg, base, density)
        return _UNKNOWN
    return _TRANSPARENT


def _xlsx_styles(oz: _OfficeZip, workbook_dir: str,
                 theme: dict = None, rels: dict = None) -> dict:
    """Number-format codes, fonts, fills, and cell/style xfs from
    styles.xml. Sections are read as direct children only: dxfs
    (conditional-formatting styles) also contain font/fill
    elements and must not pose as the cell font/fill tables."""
    theme = theme or {}
    empty = {"format_codes": {}, "fonts": [], "fills": [],
             "cell_xfs": [], "style_xfs": [], "palette": None}
    part = _rel_part(oz, rels, "/styles",
                     posixpath.join(workbook_dir, "styles.xml"))
    if part is None:
        return empty
    root = oz.xml(part)
    ns = _ns(root.tag)
    sections = {}
    for child in root:
        if _ns(child.tag) == ns:
            sections.setdefault(_local(child.tag), child)
    palette = None
    colors = sections.get("colors")
    if colors is not None:
        for node in colors:
            if _ns(node.tag) == ns \
                    and _local(node.tag) == "indexedColors":
                palette = []
                for entry in node:
                    if _ns(entry.tag) != ns:
                        continue
                    rgb = (entry.get("rgb") or "").strip()
                    palette.append(_hex_rgb(rgb[2:])
                                   if len(rgb) == 8
                                   else _hex_rgb(rgb))
    custom = {}
    num_fmts = sections.get("numFmts")
    if num_fmts is not None:
        for elem in num_fmts:
            if _local(elem.tag) != "numFmt" or _ns(elem.tag) != ns:
                continue
            fmt_id = elem.get("numFmtId")
            if fmt_id in custom:
                raise DocumentError(
                    f"{oz.path} is a corrupt XLSX (duplicate "
                    f"numFmtId {fmt_id!r}); refusing to guess "
                    f"which format a reader applies")
            custom[fmt_id] = elem.get("formatCode") or ""

    def _xfs(section_name):
        section = sections.get(section_name)
        if section is None:
            return []

        def _int(elem, attr):
            val = (elem.get(attr) or "").strip()
            return int(val) if re.fullmatch(r"\d{1,6}", val) else None

        return [{"num_fmt": elem.get("numFmtId"),
                 "font": _int(elem, "fontId"),
                 "fill": _int(elem, "fillId"),
                 "xf_id": _int(elem, "xfId"),
                 "apply_font": _truthy(elem.get("applyFont")),
                 "apply_fill": _truthy(elem.get("applyFill")),
                 "apply_number_format": _truthy(
                     elem.get("applyNumberFormat"))}
                for elem in section
                if _local(elem.tag) == "xf" and _ns(elem.tag) == ns]

    cell_xfs = _xfs("cellXfs")
    style_xfs = _xfs("cellStyleXfs")
    codes = {}
    for index, xf in enumerate(cell_xfs):
        # applyNumberFormat="0" means the style xf's number
        # format applies, exactly as applyFont/applyFill govern
        # font/fill: a ;;; in the cell xf alone hides nothing,
        # and a ;;; inherited from the style xf hides the cell.
        style_xf = style_xfs[xf["xf_id"]] \
            if xf["xf_id"] is not None \
            and 0 <= xf["xf_id"] < len(style_xfs) else None
        if xf["num_fmt"] is not None and (
                xf["apply_number_format"] or style_xf is None
                or style_xf["num_fmt"] in (None, xf["num_fmt"])):
            num_fmt = xf["num_fmt"]
        elif style_xf is not None:
            num_fmt = style_xf["num_fmt"]
        else:
            num_fmt = xf["num_fmt"]
        code = custom.get(num_fmt, "")
        if code.strip():
            codes[index] = code
    fonts_section = sections.get("fonts")
    fills_section = sections.get("fills")
    return {
        "format_codes": codes,
        "fonts": [_font_props(font, theme, palette)
                  for font in fonts_section
                  if _local(font.tag) == "font"
                  and _ns(font.tag) == ns] if fonts_section is not None
                 else [],
        "fills": [_fill_bg(fill, theme, palette)
                  for fill in fills_section
                  if _local(fill.tag) == "fill"
                  and _ns(fill.tag) == ns] if fills_section is not None
                 else [],
        "cell_xfs": cell_xfs,
        "style_xfs": style_xfs,
        "palette": palette,
    }


def _xlsx_effective(styles: dict, index):
    """(foreground, size, background, font_name) for a cellXfs index.

    A cell xf's font/fill only provably applies when applyFont/
    applyFill is set, when there is no style xf to inherit from,
    or when both name the same font/fill; otherwise the style xf
    (cellStyleXfs[xfId]) is what Excel applies."""
    if index is None or not 0 <= index < len(styles["cell_xfs"]):
        return None, None, _WHITE, None
    xf = styles["cell_xfs"][index]
    style_xf = None
    if xf["xf_id"] is not None \
            and 0 <= xf["xf_id"] < len(styles["style_xfs"]):
        style_xf = styles["style_xfs"][xf["xf_id"]]

    def _pick(key, apply_key):
        if xf[key] is not None and (xf[apply_key]
                                    or style_xf is None
                                    or style_xf[key] in (None,
                                                         xf[key])):
            return xf[key]
        return style_xf[key] if style_xf is not None else xf[key]

    font_id = _pick("font", "apply_font")
    fill_id = _pick("fill", "apply_fill")
    if font_id is None:
        fg, size, font_name = None, None, None
    elif 0 <= font_id < len(styles["fonts"]):
        fg, size, font_name = styles["fonts"][font_id]
    else:
        fg, size, font_name = _UNKNOWN, None, None
    if fill_id is None:
        bg = _WHITE
    elif 0 <= fill_id < len(styles["fills"]):
        bg = styles["fills"][fill_id]
        if bg == _TRANSPARENT:
            bg = _WHITE
    else:
        bg = _UNKNOWN
    return fg, size, bg, font_name


def _format_sections(code: str) -> list:
    """Split a number format on section ';', respecting quoted
    literals, backslash escapes, and [bracket] groups."""
    sections, buf, i = [], [], 0
    while i < len(code):
        char = code[i]
        if char == '"':
            end = code.find('"', i + 1)
            end = len(code) if end == -1 else end + 1
            buf.append(code[i:end])
            i = end
        elif char == "\\" and i + 1 < len(code):
            buf.append(code[i:i + 2])
            i += 2
        elif char == "[":
            end = code.find("]", i + 1)
            end = len(code) if end == -1 else end + 1
            buf.append(code[i:end])
            i = end
        elif char == ";":
            sections.append("".join(buf))
            buf = []
            i += 1
        else:
            buf.append(char)
            i += 1
    sections.append("".join(buf))
    return sections


_CONDITION_RE = re.compile(
    r"^\s*(<=|>=|<>|<|>|=)\s*([+-]?(?:[0-9]+\.?[0-9]*|\.[0-9]+)"
    r"(?:[eE][+-]?[0-9]+)?)\s*$")


def _section_hides(section: str) -> bool:
    """A section with nothing left once literals/escapes/brackets
    are removed displays no value (a quoted literal alone shows
    the literal, not the cell value, so the value is hidden)."""
    cleaned = re.sub(r'"[^"]*"|\\.|\[[^\]]*\]', "", section)
    return not cleaned.strip()


def _format_section(code: str, numeric, is_text: bool):
    """The format section applying to this value, or None when
    General applies (no section governs the value).

    Sections are value-dependent: `;;0` hides positives/negatives
    but shows zero, `0;;` hides zero, `[<=100];;0` hides values
    up to 100 — checking only the all-empty `;;;` let those cells
    count as displayed text. One section applies to all numbers,
    two to positive-or-zero/negative, three-plus to
    positive/negative/zero, and a fourth section to text."""
    sections = _format_sections(code)
    conditions = []
    for section in sections:
        condition = None
        for bracket in re.findall(r"\[([^\]]*)\]", section):
            match = _CONDITION_RE.match(bracket)
            if match:
                condition = (match.group(1), float(match.group(2)))
                break
        conditions.append(condition)
    if any(conditions):
        if is_text or numeric is None:
            # Text uses the last (text) section when the format
            # has one beyond the conditional/else sections;
            # otherwise General shows it.
            if len(sections) >= 3 and conditions[-1] is None:
                return sections[-1]
            return None
        for section, condition in zip(sections, conditions):
            if condition is None:
                return section
            op, bound = condition
            if {"<": numeric < bound, "<=": numeric <= bound,
                    ">": numeric > bound, ">=": numeric >= bound,
                    "=": numeric == bound,
                    "<>": numeric != bound}[op]:
                return section
        return None
    if is_text or numeric is None:
        return sections[3] if len(sections) >= 4 else None
    if len(sections) == 1:
        return sections[0]
    if len(sections) == 2:
        return sections[1] if numeric < 0 else sections[0]
    if numeric > 0:
        return sections[0]
    if numeric < 0:
        return sections[1]
    return sections[2]


def _format_hides(code: str, numeric, is_text: bool) -> bool:
    """Does this number format hide this cell's value?"""
    section = _format_section(code, numeric, is_text)
    return section is not None and _section_hides(section)


_FORMAT_COLORS = {
    "black": (0, 0, 0), "blue": (0, 0, 255), "cyan": (0, 255, 255),
    "green": (0, 255, 0), "magenta": (255, 0, 255),
    "red": (255, 0, 0), "white": (255, 255, 255),
    "yellow": (255, 255, 0),
}


def _format_color(code: str, numeric, is_text: bool, palette=None):
    """Foreground colour a format section declares ([White]0,
    [Color 2]General, ...), or None. The format colour overrides
    the font colour in Excel, so [White] on the default white
    grid is invisible text and [Black] rescues a white font."""
    section = _format_section(code, numeric, is_text)
    if section is None and is_text:
        # A single-section format's colour applies to text too
        # ([White]General whites out a text cell, not just
        # numbers); with several sections text has its own.
        sections = _format_sections(code)
        if len(sections) == 1:
            section = sections[0]
    if section is None:
        return None
    for bracket in re.findall(r"\[([^\]]*)\]", section):
        name = bracket.strip().lower()
        if name in _FORMAT_COLORS:
            return ("rgb",) + _FORMAT_COLORS[name] + (False,)
        match = re.fullmatch(r"color\s*(\d{1,3})", name)
        if match:
            # [Color n] is the standard palette entry n (1=black,
            # 2=white, ...), i.e. indexed colour n+7.
            index = int(match.group(1)) + 7
            if palette is not None:
                if index < len(palette) and palette[index] is not None:
                    return ("rgb",) + palette[index] + (False,)
                return _UNKNOWN
            if index < len(_INDEXED_PALETTE):
                return ("rgb",) + _INDEXED_PALETTE[index] + (False,)
            return _UNKNOWN
    return None


def _format_literals(code: str, numeric, is_text: bool):
    """(prefix, suffix) literal text a format section displays
    around the value: `"Total: "0" dollars"` shows its literals
    as surely as the number, and a literal-only section shows
    the literal while hiding the value. Date/time tokens and
    digit placeholders mark where generated text goes; their
    own rendering is not reconstructed."""
    section = _format_section(code, numeric, is_text)
    if section is None and is_text:
        sections = _format_sections(code)
        if len(sections) == 1:
            section = sections[0]
    if section is None:
        return "", ""
    prefix, suffix, seen_value = [], [], False
    i = 0
    while i < len(section):
        char = section[i]
        if char == '"':
            end = section.find('"', i + 1)
            end = len(section) if end == -1 else end
            (suffix if seen_value else prefix).append(
                section[i + 1:end])
            i = end + 1
        elif char == "\\" and i + 1 < len(section):
            (suffix if seen_value else prefix).append(section[i + 1])
            i += 2
        elif char == "[":
            end = section.find("]", i + 1)
            i = len(section) if end == -1 else end + 1
        elif char == "_" and i + 1 < len(section):
            (suffix if seen_value else prefix).append(" ")
            i += 2
        elif char == "*" and i + 1 < len(section):
            i += 2  # fill-repeat: width-dependent, not text proof
        elif char in "0#?@.,%/:" or char.isalpha():
            seen_value = True
            i += 1
        else:
            (suffix if seen_value else prefix).append(char)
            i += 1
    return "".join(prefix), "".join(suffix)


def _parse_range(ref: str):
    """(row_lo, col_lo, row_hi, col_hi) for A1:B2 / A:A / 1:1 /
    A1, with None for an unbounded side, or None if unparseable."""
    ref = (ref or "").strip().replace("$", "")
    parts = ref.split(":")
    if len(parts) > 2:
        return None

    def _endpoint(text):
        match = re.fullmatch(r"([A-Za-z]*)(\d*)", text)
        if not match or not (match.group(1) or match.group(2)):
            return None
        col = _column_index(match.group(1)) if match.group(1) \
            else None
        row = int(match.group(2)) if match.group(2) else None
        return row, col

    first = _endpoint(parts[0])
    second = _endpoint(parts[1]) if len(parts) == 2 else first
    if first is None or second is None:
        return None
    rows = [r for r in (first[0], second[0]) if r is not None]
    cols = [c for c in (first[1], second[1]) if c is not None]
    return (min(rows) if rows else None,
            min(cols) if cols else None,
            max(rows) if rows else None,
            max(cols) if cols else None)


def _in_range(rng, row, column) -> bool:
    row_lo, col_lo, row_hi, col_hi = rng
    return (row_lo is None or row >= row_lo) \
        and (row_hi is None or row <= row_hi) \
        and (col_lo is None or column >= col_lo) \
        and (col_hi is None or column <= col_hi)


def _column_index(cell_ref: str):
    m = re.match(r"([A-Za-z]+)", cell_ref or "")
    if not m:
        return None
    index = 0
    for char in m.group(1).upper():
        index = index * 26 + (ord(char) - ord("A") + 1)
    return index


# Error codes an error cell can display (ST_CellErrorType plus
# the dynamic-array era additions).
_XLSX_ERROR_VALUES = frozenset((
    "#NULL!", "#DIV/0!", "#VALUE!", "#REF!", "#NAME?", "#NUM!",
    "#N/A", "#GETTING_DATA", "#SPILL!", "#CALC!", "#FIELD!",
    "#BLOCKED!", "#UNKNOWN!", "#CONNECT!", "#BUSY!"))


def _xlsx_sheet_text(root, shared: list, path: str,
                     styles: dict = None, theme: dict = None):
    """(visible cell text, invisible characters excluded).

    A shared string counts when a cell references it — leftover
    strings from deleted cells prove nothing. Cells in hidden
    rows/columns, hidden by their number-format section, set in
    size 0, or coloured near-identically to their fill are not
    displayed values; rich-text runs are judged run by run.
    Conditional formatting can recolour the cells in its sqref
    ranges, and a drawing/picture/table style on the sheet can
    recolour or cover cells in ways we do not model, so those
    cells' text counts rather than risk failing legitimate
    content. Merged-away cells (every cell of a merge range but
    its top-left) display nothing. Printed header/footer text
    is extracted after the cells. Duplicate row/cell references
    are corrupt: Excel shows one value per address, so text
    from an overwritten copy proves nothing."""
    styles = styles or {"format_codes": {}, "fonts": [], "fills": [],
                        "cell_xfs": [], "style_xfs": [],
                        "palette": None}
    format_codes = styles["format_codes"]
    ns = _ns(root.tag)
    hidden_cols = []
    col_styles = []
    seen_rows, seen_cells = set(), set()
    poisoned = False
    cf_ranges = []
    merge_ranges = []
    for elem in root.iter():
        if _ns(elem.tag) != ns:
            continue
        if _local(elem.tag) == "conditionalFormatting":
            ranges = [_parse_range(ref) for ref in
                      (elem.get("sqref") or "").split()]
            if ranges and all(ranges):
                cf_ranges.extend(ranges)
            else:
                poisoned = True  # unscoped CF: judge nothing
        elif _local(elem.tag) in ("drawing", "legacyDrawing",
                                  "picture", "tableParts"):
            poisoned = True
        elif _local(elem.tag) == "mergeCell":
            rng = _parse_range(elem.get("ref") or "")
            if rng is not None and None not in rng:
                merge_ranges.append(rng)
        elif _local(elem.tag) == "col":
            try:
                lo = int(elem.get("min") or 0)
                hi = int(elem.get("max") or 0)
            except ValueError:
                continue
            if _truthy(elem.get("hidden")):
                hidden_cols.append((lo, hi))
            elif _truthy(elem.get("customWidth")):
                # A manually set width of 0 collapses the column
                # even when the hidden flag was not written.
                try:
                    if float(elem.get("width") or "") == 0:
                        hidden_cols.append((lo, hi))
                except ValueError:
                    pass
            style = (elem.get("style") or "").strip()
            if re.fullmatch(r"\d{1,10}", style):
                col_styles.append((lo, hi, int(style)))
        elif _local(elem.tag) == "row" and elem.get("r"):
            ref = elem.get("r").strip()
            if re.fullmatch(r"[0-9]{1,10}", ref):
                if int(ref) in seen_rows:
                    raise DocumentError(
                        f"{path} is a corrupt XLSX (duplicate "
                        f"row {ref} in one worksheet)")
                seen_rows.add(int(ref))
        elif _local(elem.tag) == "c" and elem.get("r"):
            match = re.fullmatch(
                r"\$?([A-Za-z]+)\$?([0-9]{1,10})",
                elem.get("r").strip())
            if match:
                ref = (match.group(1).upper(), int(match.group(2)))
                if ref in seen_cells:
                    raise DocumentError(
                        f"{path} is a corrupt XLSX (duplicate "
                        f"cell {ref[0]}{ref[1]} in one worksheet)")
                seen_cells.add(ref)

    def cell_value(cell):
        """(text, rich runs or None) for one cell."""
        ctype = cell.get("t")
        value = inline = None
        for child in cell:
            if _ns(child.tag) != ns:
                continue
            if _local(child.tag) == "v":
                value = child.text
            elif _local(child.tag) == "is":
                inline = _rich_runs(child, theme or {},
                                    styles["palette"])
        if ctype == "inlineStr":
            runs = inline or []
            return "".join(text for text, _c, _s, _f in runs) or None, runs
        if value is None:
            return None, None
        if ctype == "s":
            if not re.fullmatch(r"\d{1,10}", value):
                raise DocumentError(
                    f"{path} is a corrupt XLSX (shared-string index "
                    f"{value!r} is not a number)")
            index = int(value)
            if not 0 <= index < len(shared):
                raise DocumentError(
                    f"{path} is a corrupt XLSX (cell references "
                    f"shared string {index}, table has {len(shared)})")
            runs = shared[index]
            return "".join(text for text, _c, _s, _f in runs), runs
        if ctype == "b":
            # The stored 1/0 displays as TRUE/FALSE; the digit
            # itself is not cell text a reader sees.
            stored = value.strip().lower()
            if stored in ("1", "true"):
                return "TRUE", None
            if stored in ("0", "false"):
                return "FALSE", None
            raise DocumentError(
                f"{path} is a corrupt XLSX (boolean cell value "
                f"{value!r} is not 0/1)")
        if ctype == "e":
            # An error cell displays its error code; a stored
            # string that is no error code is not displayed text.
            if value.strip() not in _XLSX_ERROR_VALUES:
                raise DocumentError(
                    f"{path} is a corrupt XLSX (error cell value "
                    f"{value!r} is not an error code)")
            return value.strip(), None
        return value, None

    def style_index(cell, row, column):
        style = (cell.get("s") or "").strip()
        if re.fullmatch(r"\d{1,10}", style):
            return int(style)
        if _local(row.tag) == "row" and _truthy(row.get("customFormat")):
            style = (row.get("s") or "").strip()
            if re.fullmatch(r"\d{1,10}", style):
                return int(style)
        for lo, hi, index in col_styles:
            if lo <= column <= hi:
                return index
        return None

    def format_info(cell, index):
        """(format hides value, format colour or None, literals)."""
        if index is None:
            return False, None, ("", "")
        code = format_codes.get(index)
        if not code:
            return False, None, ("", "")
        ctype = cell.get("t")
        if ctype in ("b", "e"):
            # Logical/error display ignores the number format.
            return False, None, ("", "")
        raw = next((child.text for child in cell
                    if _local(child.tag) == "v"
                    and _ns(child.tag) == ns), None)
        if ctype in ("s", "inlineStr", "str"):
            numeric, is_text = None, True
        else:
            try:
                numeric = float(raw) if raw is not None else None
            except ValueError:
                numeric = None
            is_text = numeric is None
        return (_format_hides(code, numeric, is_text),
                _format_color(code, numeric, is_text,
                              styles["palette"]),
                _format_literals(code, numeric, is_text))

    values = []
    excluded = 0
    rows = [elem for elem in root.iter()
            if _local(elem.tag) == "row" and _ns(elem.tag) == ns]
    # Excel displays cells by address, not XML storage order: a
    # sheet storing row 3 before row 1 (or B1 before A1) reads
    # top-to-bottom, left-to-right, and extraction follows.
    # Rows/cells without a usable reference keep storage order
    # (stable sort, after the referenced ones).
    def _row_number(row):
        ref = (row.get("r") or "").strip()
        return int(ref) if re.fullmatch(r"[0-9]{1,10}", ref) \
            else None
    # A row without r takes the next row number in storage
    # order; merge/CF range checks need the real address.
    row_numbers = {}
    next_row = 1
    for row in rows:
        number = _row_number(row) or next_row
        row_numbers[id(row)] = number
        next_row = number + 1
    rows.sort(key=lambda row: (_row_number(row) is None,
                               _row_number(row) or 0))
    if not rows:  # malformed sheet: cells outside rows
        rows = [root]
    for row in rows:
        if _local(row.tag) == "row" and _truthy(row.get("hidden")):
            continue
        if _local(row.tag) == "row" \
                and _truthy(row.get("customHeight")):
            # A manually set height of 0 collapses the row even
            # when the hidden flag was not written.
            try:
                if float(row.get("ht") or "") == 0:
                    continue
            except ValueError:
                pass
        next_col = 1
        cells = [c for c in row if _local(c.tag) == "c"
                 and _ns(c.tag) == ns] \
            if _local(row.tag) == "row" else \
            [c for c in root.iter() if _local(c.tag) == "c"
             and _ns(c.tag) == ns]
        # Assign columns in storage order (a cell without r
        # takes the next column), then read left-to-right.
        placed = []
        for cell in cells:
            column = _column_index(cell.get("r") or "") or next_col
            next_col = column + 1
            placed.append((column, cell))
        placed.sort(key=lambda item: item[0])
        row_number = row_numbers.get(id(row), 1)
        for column, cell in placed:
            if any(lo <= column <= hi for lo, hi in hidden_cols):
                continue
            # Cell address from its own reference when present
            # (a cell stored in the wrong row element still
            # displays at its referenced address).
            ref_match = re.fullmatch(
                r"\$?([A-Za-z]+)\$?([0-9]{1,10})",
                (cell.get("r") or "").strip())
            cell_row = int(ref_match.group(2)) if ref_match \
                else row_number
            if any(_in_range(rng, cell_row, column)
                   and (cell_row, column) != (rng[0], rng[1])
                   for rng in merge_ranges):
                continue  # merged away: only the origin shows
            index = style_index(cell, row, column)
            hides, format_color, literals = format_info(cell, index)
            value, runs = cell_value(cell)
            if not value:
                continue  # an empty cell displays no literal either
            cell_poisoned = poisoned or any(
                _in_range(rng, cell_row, column)
                for rng in cf_ranges)
            if cell_poisoned:
                shown = "".join(literals) if hides else \
                    literals[0] + (value or "") + literals[1]
                if shown.strip():
                    values.append(shown)
                continue
            fg, size, bg, font_name = _xlsx_effective(styles, index)
            # Format literals display in the format colour (or
            # the cell font colour), at the cell font size.
            literal_fg = format_color if format_color is not None \
                else fg
            literal_visible = not (
                size == 0 or _is_symbol_font(font_name)
                or _colors_invisible(literal_fg, bg))
            if hides:
                # The value is hidden; the section's literal
                # text is what the cell displays.
                literal = "".join(literals)
                if literal.strip():
                    if literal_visible:
                        values.append(literal)
                    else:
                        excluded += len(literal)
                continue
            prefix = literals[0] if literal_visible else ""
            suffix = literals[1] if literal_visible else ""
            if runs is None:
                # A format colour ([White]0) overrides the font
                # colour; rich-text runs keep their own colours.
                if format_color is not None:
                    fg = format_color
                if size == 0 or _is_symbol_font(font_name) \
                        or _colors_invisible(fg, bg):
                    excluded += len(value)
                    if (prefix + suffix).strip():
                        values.append(prefix + suffix)
                else:
                    values.append(prefix + value + suffix)
                continue
            kept = []
            for text, run_color, run_size, run_font in runs:
                # Explicit run colour wins; otherwise the format
                # colour, then the cell font colour.
                run_fg = run_color if run_color is not None else \
                    format_color if format_color is not None else fg
                run_sz = run_size if run_size is not None else size
                if run_sz == 0 or _is_symbol_font(
                        run_font if run_font is not None
                        else font_name) \
                        or _colors_invisible(run_fg, bg):
                    excluded += len(text)
                else:
                    kept.append(text)
            shown = prefix + "".join(kept) + suffix
            if shown.strip():
                values.append(shown)
    values.extend(_xlsx_header_footer_text(root, ns))
    return _join_capped(values, path), excluded


def _xlsx_header_footer_text(root, ns) -> list:
    """Printed header/footer text of a sheet, Excel &-codes
    stripped (&C centre, &P page number, &"font" , &K colour,
    && a literal ampersand). First/even variants count only
    when the sheet enables them."""
    texts = []
    for elem in root:
        if _local(elem.tag) != "headerFooter" \
                or _ns(elem.tag) != ns:
            continue
        for child in elem:
            if _ns(child.tag) != ns:
                continue
            name = _local(child.tag)
            if name.startswith("first") and not _truthy(
                    elem.get("differentFirst")):
                continue
            if name.startswith("even") and not _truthy(
                    elem.get("differentOddEven")):
                continue
            if name not in ("oddHeader", "oddFooter", "evenHeader",
                            "evenFooter", "firstHeader",
                            "firstFooter"):
                continue
            raw = child.text or ""
            raw = raw.replace("&&", "\x00")
            raw = re.sub(r'&"[^"]*"', "", raw)
            raw = re.sub(r"&K[0-9A-Fa-f]{6}", "", raw)
            raw = re.sub(r"&\[[^\]]*\]", "", raw)
            raw = re.sub(r"&[0-9]+", "", raw)
            raw = re.sub(r"&[A-Za-z]", "", raw)
            raw = raw.replace("\x00", "&").strip()
            if raw:
                texts.append(raw)
    return texts


def _chart_display(root):
    """(skip_ids, cache_texts) for a chart part.

    A chart displays more than its a:t titles: the legend shows
    each series name and the category axis its category labels,
    both stored as c:v caches (c:strCache/c:numCache), and data
    labels can show series/category/value. A needle there
    escaped not_contains while the chart plainly displayed it.
    Conversely a deleted axis, an auto-deleted chart title, and
    a series name with no legend and no data-label flag display
    nothing, so their text must not prove contains."""
    chart_ns = ("http://schemas.openxmlformats.org/"
                "drawingml/2006/chart")
    if _ns(root.tag) != chart_ns:
        return set(), []
    parents = {id(child): elem for elem in root.iter()
               for child in elem}

    def _flag(elem, name):
        for child in elem:
            if _local(child.tag) == name \
                    and _ns(child.tag) == chart_ns:
                return _truthy(child.get("val")) \
                    if child.get("val") is not None else True
        return False

    def _child(elem, name):
        return next((c for c in elem if _local(c.tag) == name
                     and _ns(c.tag) == chart_ns), None)

    skip = set()
    legend_shown = False
    cat_axis_shown = False
    show = {"showSerName": False, "showCatName": False,
            "showVal": False}
    for elem in root.iter():
        if _ns(elem.tag) != chart_ns:
            continue
        name = _local(elem.tag)
        if name == "dLbls":
            for key in show:
                show[key] = show[key] or _flag(elem, key)
        elif name == "legend":
            legend_shown = not _flag(elem, "delete")
        elif name in ("catAx", "dateAx"):
            if _flag(elem, "delete"):
                skip.add(id(elem))
            else:
                tick = _child(elem, "tickLblPos")
                if tick is None or (tick.get("val") or "") != "none":
                    cat_axis_shown = True
        elif name in ("valAx", "serAx"):
            if _flag(elem, "delete"):
                skip.add(id(elem))
        elif name == "autoTitleDeleted" and _truthy(
                elem.get("val")):
            chart = parents.get(id(elem))
            title = _child(chart, "title") if chart is not None \
                else None
            if title is not None:
                skip.add(id(title))
    series_shown = legend_shown or show["showSerName"]
    cats_shown = cat_axis_shown or show["showCatName"]
    caches = []

    def _cache_values(container):
        values = []
        for node in container.iter():
            if _local(node.tag) == "v" \
                    and _ns(node.tag) == chart_ns \
                    and (node.text or "").strip():
                values.append(node.text.strip())
        return values

    for elem in root.iter():
        if _local(elem.tag) != "ser" or _ns(elem.tag) != chart_ns:
            continue
        tx = _child(elem, "tx")
        if tx is not None:
            if series_shown:
                caches.extend(_cache_values(tx))
            else:
                skip.add(id(tx))
        if cats_shown:
            cat = _child(elem, "cat")
            if cat is not None:
                caches.extend(_cache_values(cat))
            xval = _child(elem, "xVal")
            if xval is not None and show["showCatName"]:
                caches.extend(_cache_values(xval))
        if show["showVal"]:
            for name in ("val", "yVal"):
                values = _child(elem, name)
                if values is not None:
                    caches.extend(_cache_values(values))
    # A linked chart/axis title (c:tx/c:strRef cache, the usual
    # Excel form) and an individual data label display their
    # cached strings just like a series name; only a:t rich-text
    # titles extracted before, so a linked-title needle escaped.
    # Titles inside a deleted axis / auto-deleted chart title are
    # in the skip set (themselves or an ancestor) and stay out.
    for elem in root.iter():
        if _ns(elem.tag) != chart_ns or _local(elem.tag) not in (
                "title", "dLbl"):
            continue
        node, skipped = elem, False
        while node is not None:
            if id(node) in skip:
                skipped = True
                break
            node = parents.get(id(node))
        if not skipped and not _flag(elem, "delete"):
            caches.extend(_cache_values(elem))
    seen, unique = set(), []
    for value in caches:
        if value not in seen:
            seen.add(value)
            unique.append(value)
    return skip, unique


def _drawingml_part_text(root, theme=None) -> list:
    """Visible DrawingML a:t strings of a drawing/chart/diagram
    part (textbox, title, and SmartArt node text a reader sees),
    with size-0/no-fill/alpha-0/symbol-font runs, runs coloured
    like the explicit shape/chart fill behind them, cNvPr-hidden
    shapes, and undisplayed chart titles/axes/series names
    excluded; displayed chart series/category/data-label cache
    values are included."""
    texts = []
    shape_skip = _hidden_shape_skips(root)
    chart_skip, chart_caches = _chart_display(root)
    bullet_counters = {}
    # (elem, text_hidden, background, caps, bullet scope, lstStyle)
    stack = [(root, False, None, False, None, {})]
    while stack:
        elem, hidden, bg, caps, scope, lst_bullets = stack.pop()
        name = _local(elem.tag)
        if id(elem) in shape_skip or id(elem) in chart_skip \
                or _style_visibility_hidden(elem):
            continue
        shape_bg = _drawingml_shape_bg(elem, theme)
        if shape_bg is not None:
            bg = shape_bg
        if name == "txBody":
            scope, lst_bullets = id(elem), _lst_style_bullets(elem)
        elif name == "p" and _ns(elem.tag).endswith(
                "drawingml/2006/main"):
            ppr = next((c for c in elem if _local(c.tag) == "pPr"
                        and _ns(c.tag) == _ns(elem.tag)), None)
            declared = _drawingml_text_hidden(
                ppr, "defRPr", theme, bg) \
                if ppr is not None else None
            hidden = bool(declared)
            caps = bool(_drawingml_cap(ppr, "defRPr"))
            lvl = ppr.get("lvl") if ppr is not None else None
            lvl = int(lvl) if lvl is not None and \
                re.fullmatch(r"[0-8]", lvl.strip()) else 0
            label = _bullet_label(ppr, lst_bullets.get(lvl),
                                  bullet_counters, scope, lvl)
            if label and not hidden and label.strip():
                texts.append(label.strip())
        elif name in ("r", "fld"):
            declared = _drawingml_text_hidden(
                elem, "rPr", theme, bg)
            if declared is not None:
                hidden = declared
            cap = _drawingml_cap(elem, "rPr")
            if cap is not None:
                caps = cap
        elif name == "t" and _ns(elem.tag).endswith(
                "drawingml/2006/main"):
            if not hidden and (elem.text or "").strip():
                texts.append(elem.text.upper() if caps
                             else elem.text)
            continue
        stack.extend((child, hidden, bg, caps, scope, lst_bullets)
                     for child in reversed(list(elem)))
    texts.extend(chart_caches)
    return texts


def _vml_textbox_texts(raw: bytes) -> list:
    """Caption text of legacy VML shapes (form-control buttons,
    checkboxes, text boxes) a sheet displays. Comment indicator
    shapes (ClientData ObjectType="Note") carry no displayed
    caption — comment text itself is not extracted — and a
    visibility:hidden shape displays nothing. VML parts are
    HTML-flavoured fragments, so this is a bounded tag scan,
    not an XML parse that could refuse a real workbook."""
    text = raw.decode("utf-8", errors="replace")
    texts = []
    # Captions live in any VML shape element (a form button is a
    # v:rect as often as a v:shape), not only v:shape.
    containers = (r"shape|rect|roundrect|oval|arc|line|polyline|"
                  r"curve|image")
    for shape in re.split(
            r"(?=<v:(?:" + containers + r")[\s>])", text,
            flags=re.I):
        if not re.match(r"<v:(?:" + containers + r")[\s>]",
                        shape, re.I):
            continue
        # ObjectType spellings a writer may emit: single quotes,
        # case, padding — each still marks a comment shape whose
        # textbox is the comment, not a displayed caption.
        if re.search(r"ObjectType\s*=\s*[\"']\s*Note\s*[\"']",
                     shape, re.I) \
                or _style_visibility_hidden_text(shape):
            continue
        for box in re.finditer(
                r"(<v:textbox\b[^>]*>)(.*?)</v:textbox\s*>",
                shape, re.S | re.I):
            if _style_visibility_hidden_text(box.group(1)):
                continue
            plain = re.sub(r"<[^>]+>", " ", box.group(2))
            import html as _html
            plain = _html.unescape(plain).strip()
            if plain:
                texts.append(plain)
    return texts


def _style_visibility_hidden_text(fragment: str) -> bool:
    head = fragment[:fragment.find(">") + 1]
    style = re.sub(r"\s+", "", head.lower())
    return "visibility:hidden" in style or "display:none" in style


def _xlsx_drawing_texts(oz: _OfficeZip, sheet_part: str,
                        sheet_root=None, theme=None,
                        full_calc: bool = False) -> list:
    """Textbox/shape, chart-title, and SmartArt text displayed
    on a sheet. Only parts the sheet actually references
    (<drawing>/<legacyDrawing> elements, then c:chart /
    dgm:relIds inside the drawing) display anything: an orphan
    drawing/chart/diagram relationship proves nothing. A
    referenced part that is missing is corrupt, not silently
    text-free."""
    rels = _rels(oz, _part_rels_name(sheet_part),
                 posixpath.dirname(sheet_part))
    if sheet_root is None:
        sheet_root = oz.xml(sheet_part)
    sheet_ns = _ns(sheet_root.tag)
    texts = []
    for elem in sheet_root.iter():
        if _ns(elem.tag) != sheet_ns or _local(elem.tag) not in (
                "drawing", "legacyDrawing"):
            continue
        kind = "drawing" if _local(elem.tag) == "drawing" \
            else "vmlDrawing"
        rel = rels.get(_attr(elem, "id"))
        if rel is None or rel[2] or rel[1] is None \
                or rel[1] not in oz.names:
            raise DocumentError(
                f"{oz.path} is a corrupt XLSX (sheet references "
                f"a missing {kind} part)")
        if rel[0] and not rel[0].endswith("/" + kind):
            raise DocumentError(
                f"{oz.path} is a corrupt XLSX ({kind} "
                f"relationship has type {rel[0]!r}, not {kind})")
        if kind == "vmlDrawing":
            texts.extend(_vml_textbox_texts(oz.read(rel[1])))
            continue
        drawing_root = oz.xml(rel[1])
        texts.extend(_drawingml_part_text(drawing_root, theme))
        drawing_rels = _rels(oz, _part_rels_name(rel[1]),
                             posixpath.dirname(rel[1]))
        shape_skip = _hidden_shape_skips(drawing_root)
        parents = {id(child): node for node in drawing_root.iter()
                   for child in node}
        for node in drawing_root.iter():
            name = _local(node.tag)
            if name == "relIds" and _ns(node.tag) == (
                    "http://schemas.openxmlformats.org/"
                    "drawingml/2006/diagram"):
                ref_kind, rel_id = "diagramData", _attr(node, "dm")
            elif name == "chart" and _ns(node.tag) == (
                    "http://schemas.openxmlformats.org/"
                    "drawingml/2006/chart"):
                ref_kind, rel_id = "chart", _attr(node, "id")
            else:
                continue
            # A cNvPr-hidden graphicFrame displays no diagram/
            # chart either.
            ancestor, hidden = node, False
            while ancestor is not None:
                if id(ancestor) in shape_skip:
                    hidden = True
                    break
                ancestor = parents.get(id(ancestor))
            if hidden:
                continue
            target_rel = drawing_rels.get(rel_id)
            if target_rel is None or target_rel[2] \
                    or target_rel[1] is None \
                    or target_rel[1] not in oz.names:
                raise DocumentError(
                    f"{oz.path} is a corrupt XLSX (drawing "
                    f"references a missing {ref_kind} part)")
            if target_rel[0] and not target_rel[0].endswith(
                    "/" + ref_kind):
                raise DocumentError(
                    f"{oz.path} is a corrupt XLSX ({ref_kind} "
                    f"relationship has type {target_rel[0]!r}, "
                    f"not {ref_kind})")
            part_root = oz.xml(target_rel[1])
            if full_calc and any(
                    _local(node.tag) == "f" and _ns(node.tag) == (
                        "http://schemas.openxmlformats.org/"
                        "drawingml/2006/chart")
                    for node in part_root.iter()):
                # fullCalcOnLoad recomputes the cells a chart
                # title/series cache was taken from: the cache is
                # not the displayed text, same as a formula cell.
                raise DocumentError(
                    f"{oz.path} sets fullCalcOnLoad with a "
                    f"formula-linked chart; the reader recomputes "
                    f"it on open, so cached chart text is not the "
                    f"displayed text and cannot be proven "
                    f"statically — save it after recalculation "
                    f"without the flag")
            texts.extend(_drawingml_part_text(part_root, theme))
    return texts


def _extract_xlsx(path: str) -> dict:
    with _OfficeZip(path, "xlsx") as oz:
        workbook_part = _main_part(oz, "xl/workbook.xml", "xlsx")
        _check_content_type(oz, workbook_part, "xlsx")
        workbook_dir = posixpath.dirname(workbook_part)
        sheets = _visible_sheets(oz, workbook_part)
        if not sheets:
            raise DocumentError(
                f"{path} is an XLSX with no visible worksheets; "
                f"there is no sheet content to prove")
        workbook_rels = _rels(oz, _part_rels_name(workbook_part),
                              workbook_dir)
        theme = _theme_colors(oz, workbook_rels, workbook_dir)
        styles = _xlsx_styles(oz, workbook_dir, theme,
                              workbook_rels)
        shared = _shared_strings(oz, workbook_dir, theme,
                                 styles["palette"], workbook_rels)
        # fullCalcOnLoad: the reader recomputes every formula
        # on open, so cached values are not the displayed text
        # — a stale cached needle proved contains and the
        # recomputed forbidden value escaped not_contains.
        # Like XFA/JS dynamic content, that cannot be proven
        # statically; refuse when a visible sheet actually
        # carries formulas (the flag alone, with no formulas,
        # changes nothing a reader sees).
        workbook_root = oz.xml(workbook_part)
        full_calc = any(
            _local(elem.tag) == "calcPr"
            and _ns(elem.tag) == _ns(workbook_root.tag)
            and _truthy(elem.get("fullCalcOnLoad"))
            for elem in workbook_root.iter())
        chunks = []
        excluded = 0
        for part, name in sheets:
            if name:
                chunks.append(name)
            sheet_root = oz.xml(part)
            if full_calc and any(
                    _local(elem.tag) == "f"
                    and _ns(elem.tag) == _ns(sheet_root.tag)
                    for elem in sheet_root.iter()):
                raise DocumentError(
                    f"{path} sets fullCalcOnLoad with formula "
                    f"cells; the reader recomputes them on open, "
                    f"so cached values are not the displayed "
                    f"text and cannot be proven statically — "
                    f"save it after recalculation without the "
                    f"flag")
            sheet_text, sheet_excluded = _xlsx_sheet_text(
                sheet_root, shared, path, styles, theme)
            chunks.append(sheet_text)
            chunks.extend(_xlsx_drawing_texts(
                oz, part, sheet_root, theme, full_calc))
            excluded += sheet_excluded
        text = _join_capped([c for c in chunks if c], path)
    doc = {"format": "xlsx", "pages": None, "sheets": len(sheets),
           "text": text, "method": "zip-xml"}
    if excluded:
        doc["invisible_text_excluded"] = excluded
    return doc
