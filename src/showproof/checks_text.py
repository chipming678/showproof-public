"""Text normalization and needle-search helpers for checks.

Extracted mechanically from checks.py: BOM-honouring text reads,
NFC/line-ending/invisible/bidi/lookalike normalization, the search
and forbidden-needle folds, streaming ANSI stripping, visible-content
counting, contains/not_contains judging (in-memory and streamed over
a file), and the child-process regex search. Also holds the two
dependencies that chunk had on earlier parts of checks.py: _as_list
(the contains-list coercion) and _CACHE_LOCK (the shared per-process
cache lock; the sha256/frame/score/text-format/taste caches in
checks.py and the regex cache here keep sharing the one lock object
via the re-export).

checks.py re-exports every name defined here, so existing imports
(`from .checks import _read_text`, `checks._contains_failures`, ...)
keep working and keep naming the same objects. This module imports
only the standard library plus .checks_network (_CONFUSABLES) and
.toolpath (safe_env) at top level, so there is no import cycle. New
code should import from here directly.
"""
from __future__ import annotations

import codecs
import hashlib
import re
import subprocess
import sys
import threading
import unicodedata

from .checks_network import _CONFUSABLES
from .toolpath import safe_env


def _as_list(value) -> list:
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


# Shared per-process cache lock (see the module docstring): the
# caches in checks.py and _REGEX_CACHE below guard with this one
# lock, exactly as when everything lived in checks.py.
_CACHE_LOCK = threading.Lock()


_READ_CAP = 16 * 1024 * 1024  # huge-file guard: never load unbounded text


def _read_text(path: str, strict: bool = False) -> str:
    """Read up to _READ_CAP bytes as text, honouring a BOM.

    Excel/Windows exports carry a UTF-8 BOM (and sometimes UTF-16):
    decoding as plain utf-8 left \\ufeff glued to the first CSV
    column / made JSON unparseable. strict=True (json/data checks)
    raises UnicodeDecodeError instead of silently replacing bytes
    with U+FFFD, which let mojibake datasets pass as proof."""
    with open(path, "rb") as fh:
        raw = fh.read(_READ_CAP)
    errors = "strict" if strict else "replace"
    return raw.decode(_bom_encoding(raw), errors=errors)


# UTF-32 BOMs share a prefix with UTF-16LE; test longest first.
_BOM_ENCODINGS = ((codecs.BOM_UTF32_LE, "utf-32"),
                  (codecs.BOM_UTF32_BE, "utf-32"),
                  (codecs.BOM_UTF16_LE, "utf-16"),
                  (codecs.BOM_UTF16_BE, "utf-16"),
                  (codecs.BOM_UTF8, "utf-8-sig"))


def _bom_encoding(raw: bytes) -> str:
    for bom, encoding in _BOM_ENCODINGS:
        if raw.startswith(bom):
            return encoding
    return "utf-8"


def _nfc(text: str) -> str:
    """NFC-normalize for substring search: 'cafe\\u0301' (decomposed,
    as macOS filesystems and some editors emit) must match a claim
    needle 'caf\\u00e9' (composed) — and a forbidden needle must not
    slip past not_contains by arriving decomposed. Exact-value
    comparisons (json equals, dict keys) stay codepoint-exact."""
    if text.isascii() or unicodedata.is_normalized("NFC", text):
        return text
    return unicodedata.normalize("NFC", text)


def _lf(text: str) -> str:
    """Line-ending-normalize for substring/regex search.

    A claim authored with LF needles must verify a CRLF checkout
    (and vice versa): without this, contains "bad\\nline" missed a
    CRLF file AND — the dangerous direction — not_contains
    "bad\\nline" passed a CRLF file carrying exactly that forbidden
    text, because the bytes held "bad\\r\\nline". Lone CR (classic
    Mac) is a line ending too. Exact-value comparisons (json
    equals, hashes) stay byte-exact; this is only for text search,
    where the line ending is checkout noise, not content."""
    if "\r" not in text:
        return text
    return text.replace("\r\n", "\n").replace("\r", "\n")


# Invisible format characters: zero-width space/joiners, bidi
# controls, word joiner, soft hyphen, BOM, tag characters, and
# filler codepoints that render as nothing. They are stripped
# from both sides of substring search: "T\u200bODO" reads as TODO
# to every human reviewer, so not_contains "TODO" must catch it
# (and contains must not fail on the same invisible noise).
# Variation selectors (U+FE00-FE0F, U+E0100-E01EF), Mongolian
# free variation selectors, shorthand/musical format controls,
# and the specials block are default-ignorable too: "T\ufe0fODO"
# split a forbidden needle exactly like a zero-width space did.
# Every remaining format character (category Cf) rides along:
# the Arabic number signs (U+0600-U+0605, U+0890/U+0891,
# U+08E2) stay legal in claim metadata, and a scaffold gate
# needle "REPLACE_ME" did not match "REPLACE\u0600ME" in the
# artifact, so the filler scaffolded a PASS; U+06DD, U+070F,
# U+110BD/U+110CD and the Egyptian format controls
# (U+13430-U+1343F) split a needle the same way.
_INVISIBLE_RE = re.compile(
    "[\u00ad\u034f\u0600-\u0605\u061c\u06dd\u070f\u0890\u0891"
    "\u08e2\u115f\u1160\u17b4\u17b5\u180b-\u180f"
    "\u200b-\u200f\u202a-\u202e\u2060-\u206f"
    "\u3164\ufe00-\ufe0f\ufeff\uffa0\ufff0-\ufffb"
    "\U000110bd\U000110cd\U00013430-\U0001343f"
    "\U0001bca0-\U0001bca3\U0001d173-\U0001d17a"
    "\U000e0000-\U000e0fff]")


# A soft hyphen at a line break joins one hyphenated word.
# Breaks are LF/FF/VT/NEL/LS/PS (CR already LF-normalized), and
# invisible characters may sit between the soft hyphen, the
# break, and the continuation indent: "secre\u00ad\u200b\ntary"
# and "secre\u00ad\u2028tary" display the same broken word as
# "secre\u00ad\ntary", but the old [^\\S\n\f] indent class
# swallowed VT/NEL/LS as indent and then demanded a second
# LF/FF, and a zero-width character before the break defeated
# the join entirely (the invisible strip ran after, leaving a
# bare newline splitting the word) -- not_contains PASSed and
# contains false-FAILed both spellings.
_SHY_BREAK_RE = re.compile(
    "\u00ad(?:[^\\S\n\f\x0b\u0085\u2028\u2029]"
    "|[\u034f\u0600-\u0605\u061c\u06dd\u070f\u0890\u0891"
    "\u08e2\u115f\u1160\u17b4\u17b5\u180b-\u180f"
    "\u200b-\u200f\u202a-\u202e\u2060-\u206f"
    "\u3164\ufe00-\ufe0f\ufeff\uffa0\ufff0-\ufffb"
    "\U000110bd\U000110cd\U00013430-\U0001343f"
    "\U0001bca0-\U0001bca3\U0001d173-\U0001d17a"
    "\U000e0000-\U000e0fff])*"
    "(?:[\n\f\x0b\u0085\u2028\u2029]"
    "(?:[^\\S\n\f\x0b\u0085\u2028\u2029]"
    "|[\u034f\u0600-\u0605\u061c\u06dd\u070f\u0890\u0891"
    "\u08e2\u115f\u1160\u17b4\u17b5\u180b-\u180f"
    "\u200b-\u200f\u202a-\u202e\u2060-\u206f"
    "\u3164\ufe00-\ufe0f\ufeff\uffa0\ufff0-\ufffb"
    "\U000110bd\U000110cd\U00013430-\U0001343f"
    "\U0001bca0-\U0001bca3\U0001d173-\U0001d17a"
    "\U000e0000-\U000e0fff])*)+")
# Line-break characters a hyphenated word can break at (the
# dehyphenation view in _forbidden_fold and the streaming tail
# collapse share the set with _SHY_BREAK_RE).
_BREAK_CLASS = "\n\f\x0b\u0085\u2028\u2029"

# SGR only (colour/bold): zero-width display noise, stripped for
# every substring search like the invisible format characters
# above -- "SE\x1b[31mCRET" reads SECRET to a reviewer, so
# not_contains must catch it and contains must not fail on the
# same colouring (command-output matching already stripped SGR;
# text/file/json/url/document/data did not, so the same spelling
# PASSed a forbidden gate there). A needle that is ONLY colour
# codes normalizes to nothing and fails as trivial: asserting a
# colour code's presence is not text proof. Erase/cursor CSI and
# OSC string sequences are NOT stripped here: they change what
# is visible, so joining text across them could fake a positive
# match. The forbidden search below strips those too, where
# joining can only fake a FAIL, never a PASS.
_SGR_RE = re.compile(r"(?:\x1b\[|\u009b)[0-9;:]*m")

# Every ANSI escape sequence: CSI (SGR, erase, cursor, private
# modes), OSC/DCS/SOS/PM/APC string sequences (hyperlink wrappers,
# window titles), nF charset designations, known Fe/Fs finals,
# and the C1 spellings of CSI/OSC/string sequences. An
# unterminated string sequence runs to the end of the text.
_ANSI_SEQ_RE = re.compile(
    r"\x1b(?:\[[0-?]*[ -/]*[@-~]"
    r"|\][^\x07\x1b]*(?:\x07|\x1b\\|$)"
    r"|[PX^_][^\x1b]*(?:\x1b\\|$)"
    r"|[ -/]+[0-~]"
    r"|[@-Z\\-_0-9=<>c])"
    r"|\u009b[0-?]*[ -/]*[@-~]"
    r"|\u009d[^\u009c\x07]*(?:\u009c|\x07|$)"
    r"|[\u0090\u0098\u009e\u009f][^\u009c]*(?:\u009c|$)")
# Control characters that render as nothing and split a needle
# exactly like a zero-width space (BEL, BS, NUL, DEL, C1
# controls). Tab/LF/VT/FF/NEL are whitespace: the forbidden fold
# maps them to a space instead of deleting them, so a needle
# with a space still matches its tab/newline spelling while a
# spaceless needle does not join across a visible word break.
_SPLITTER_RE = re.compile(
    "[\x00-\x08\x0e-\x1f\x7f-\x84\x86-\x9f]")
_SPLITTER_DELETE = {code: None for code in
                    (*range(0x09), *range(0x0E, 0x20),
                     *range(0x7F, 0x85), *range(0x86, 0xA0))}


def _has_splitter(text: str) -> bool:
    """Any control splitter in text. translate-delete is
    several times faster than a character-class regex search
    over megabyte haystacks, and this check runs per chunk."""
    return len(text.translate(_SPLITTER_DELETE)) != len(text)


_BIDI_SPECIAL_RE = re.compile("[\u202c\u202d\u202e\n]")
# Streaming tail strip: invisible characters go (an unbounded
# zero-width run must not push a needle out of the overlap),
# but bidi override controls stay -- stripping them lost the
# segment state at a chunk boundary, so a reversed needle
# split across chunks matched neither view. Runs of them
# collapse to the last, so an override run cannot push the
# needle out either.
# The soft hyphen stays too: stripping it at a chunk boundary
# left "secre" + "\ntary", which neither joins (contains) nor
# dehyphenates (not_contains); runs of it collapse in make_tail.
_INVISIBLE_TAIL_RE = re.compile(
    "[\u034f\u0600-\u0605\u061c\u06dd\u070f\u0890\u0891"
    "\u08e2\u115f\u1160\u17b4\u17b5\u180b-\u180f"
    "\u200b-\u200f\u202a\u202b\u2060-\u206f"
    "\u3164\ufe00-\ufe0f\ufeff\uffa0\ufff0-\ufffb"
    "\U000110bd\U000110cd\U00013430-\U0001343f"
    "\U0001bca0-\U0001bca3\U0001d173-\U0001d17a"
    "\U000e0000-\U000e0fff]")
_BIDI_RUN_RE = re.compile("[\u202c\u202d\u202e]+")


def _bidi_visual(text: str) -> str:
    """Explicit bidi override segments in displayed order.

    U+202E (RLO) forces the following characters to display
    right-to-left, so "\u202eTERCES\u202c" reads SECRET to
    every reviewer while the logical text spells it backwards
    (the Trojan Source trick): not_contains must catch it and
    contains must not fail on it. U+202D (LRO) forces
    left-to-right display, i.e. logical order. Embeddings and
    isolates do not reorder characters beyond the normal bidi
    algorithm and are left to the invisible-character strip.

    Segments are rope nodes (str, or a list to be read reversed)
    flattened once at the end: joining and reversing the inner
    segment at every close made deeply nested overrides
    quadratic in the segment length (8000 nested RLOs over an
    8000-char segment copied ~64M chars), and ordinary text
    between specials is appended as one slice, not per char."""
    if "\u202d" not in text and "\u202e" not in text:
        return text
    # Stack of (override mode, rope); PDF or a newline closes
    # every open override, as in terminal/editor rendering.
    stack = [(None, [])]
    pos = 0
    for match in _BIDI_SPECIAL_RE.finditer(text):
        if match.start() > pos:
            stack[-1][1].append(text[pos:match.start()])
        char = match.group()
        pos = match.end()
        if char in ("\u202d", "\u202e"):
            stack.append((char, []))
        else:
            while len(stack) > 1:
                mode, rope = stack.pop()
                # A reversed node is the rope list itself,
                # tagged by wrapping: flatten reads it back to
                # front with each child flipped. Empty ropes
                # contribute nothing either way.
                stack[-1][1].append(
                    (rope,) if mode == "\u202e" and rope else rope)
            if char == "\n":
                stack[-1][1].append(char)
    if pos < len(text):
        stack[-1][1].append(text[pos:])
    while len(stack) > 1:
        mode, rope = stack.pop()
        stack[-1][1].append(
            (rope,) if mode == "\u202e" and rope else rope)
    # Flatten iteratively: (node, reversed?) work stack, so
    # nesting depth is heap, not call stack, and every source
    # character is copied exactly once into the output.
    out = []
    work = [(stack[0][1], False)]
    while work:
        node, flipped = work.pop()
        if isinstance(node, str):
            out.append(node[::-1] if flipped else node)
        elif isinstance(node, tuple):
            work.append((node[0], not flipped))
        elif flipped:
            work.extend((child, True) for child in node)
        else:
            work.extend((child, False)
                        for child in reversed(node))
    return "".join(out)


def _search_norm(text: str) -> str:
    """Normalize for substring search: LF line endings, SGR
    colour codes removed, NFC composition, invisible format
    characters removed, bidi override segments in displayed
    order. Exact-value comparisons (json equals, dict keys,
    hashes) never use this."""
    text = _lf(text)
    if "\x1b" in text or "\u009b" in text:
        text = _SGR_RE.sub("", text)
    if "\u00ad" in text:
        # A soft hyphen at a line break is one word hyphenated
        # ("secre\u00ad\ntary" displays secre-/tary, the word is
        # secretary): join across the break before the
        # invisible-character strip removes the soft hyphen and
        # leaves a bare newline splitting the word.
        text = _SHY_BREAK_RE.sub("", text)
    if text.isascii():
        return text
    return _INVISIBLE_RE.sub("", _nfc(_bidi_visual(text)))


# Whitespace variants fold to a plain space for the forbidden
# search: NFKC already folds NBSP/em/ideographic spaces, but
# tab, LF, VT, FF, NEL, ogham space, and the line/paragraph
# separators survived -- "REPLACE\tME" and a line-wrapped
# "REPLACE\nME" PASSed a "REPLACE ME" gate. Run length is
# preserved (a double space stays double, indentation is
# content), and positive contains keeps tab/newline distinct.
_WS_FOLD = str.maketrans({
    "\t": " ", "\n": " ", "\x0b": " ", "\x0c": " ", "\r": " ",
    "\u0085": " ", "\u1680": " ", "\u2028": " ", "\u2029": " ",
    # Braille blank renders as an empty cell: a visible gap
    # exactly like a space ("REPLACE\u2800ME" reads two words),
    # so it folds for a spaced needle but never joins a
    # spaceless one.
    "\u2800": " "})
_WS_RE = re.compile(
    "[\t\n\x0b\x0c\r\u0085\u1680\u2028\u2029\u2800]")
# Combining enclosing marks (keycap/circle/square/diamond/
# screen, Cyrillic enclosing signs) decorate a letter without
# changing which letter it reads as: "S\ufe0f\u20e3ECRET" and
# "S\u20ddECRET" read SECRET. Forbidden fold only, like the
# confusables: positive contains keeps exact spelling.
_ENCLOSING_DELETE = {code: None for code in
                     (*range(0x20D0, 0x20F1), 0x0488, 0x0489)}


def _lookalike_fold(text: str, fold_ws: bool = True) -> str:
    """NFKC + confusable + whitespace-variant folding of already
    search-normalized text (part of _forbidden_norm, split out
    so the streaming search folds its window without
    re-normalizing). Whitespace folding only matters when a
    needle carries a space; callers pass fold_ws=False for
    spaceless needles, keeping the no-copy ASCII fast path
    over megabyte haystacks."""
    if text.isascii():
        return text.translate(_WS_FOLD) \
            if fold_ws and _WS_RE.search(text) else text
    # Confusables on both sides of NFKC: it folds some keys
    # away first (double low line / overline become space +
    # combining mark) and produces others.
    folded = unicodedata.normalize(
        "NFKC", text.translate(_CONFUSABLES)).translate(
        _CONFUSABLES).translate(_ENCLOSING_DELETE)
    return folded.translate(_WS_FOLD) \
        if fold_ws and _WS_RE.search(folded) else folded


def _forbidden_norm(text: str) -> str:
    """Canonical normalization of a not_contains NEEDLE:
    _search_norm plus ANSI/control splitter removal plus
    lookalike folding, so a forbidden word cannot hide behind
    a homoglyph, fullwidth, ligature, colour code, erase
    sequence, hyperlink wrapper, or control character. A false
    FAIL on legit foreign text that folds onto the needle is
    visible and fixable; a silent PASS on an evasion spelling
    is not. Haystacks use _forbidden_haystack, which searches
    several views at once."""
    return _lookalike_fold(_SPLITTER_RE.sub(
        "", _ANSI_SEQ_RE.sub("", _search_norm(text))))


def _forbidden_fold(text: str, fold_ws: bool = True) -> str:
    """Forbidden-search views of already search-normalized text,
    joined by a zero-width sentinel no normalized needle can
    contain (search normalization strips it from needles), so
    a needle can match within a view but never across views.

    Views: the text as-is (a needle sitting contiguously inside
    an OSC title payload is still present in the file), with
    ANSI sequences and control splitters removed (a needle
    split by an erase sequence or hyperlink wrapper joins),
    with only the control characters removed (a needle split
    by a bare ESC before its next letter joins without that
    letter being eaten as an escape-sequence final), and
    dehyphenated (a word broken "secre-\\ntary" across lines
    or a page break reads as one word). Joining views can
    only fake a FAIL here, never a PASS."""
    base = _lookalike_fold(text, fold_ws)
    views = [base]
    if _has_splitter(text):
        views += [
            _lookalike_fold(_SPLITTER_RE.sub(
                "", _ANSI_SEQ_RE.sub("", text)), fold_ws),
            _lookalike_fold(_SPLITTER_RE.sub("", text), fold_ws)]
    if any(char in text for char in _BREAK_CLASS) and any(
            char in text for char in "-\u2010\u2011\u2212"):
        # Gate on the hyphen alone: "- \n" (trailing space before
        # the break) is the same hyphenated word, and gating on
        # "-\n" let "secre- \ntary" slip past. The hyphen may be
        # spelled U+2010/U+2011/U+2212 (the lookalike fold maps
        # them to "-" only after this view is built), the break
        # may carry NBSP/indent or a blank line (a page break
        # extracted as two newlines), and a compound broken at
        # its own hyphen ("well-\nknown") must also match the
        # hyphenated needle, so both joins are views.
        broken = (r"[-\u2010\u2011\u2212][^\S" + _BREAK_CLASS
                  + r"]*(?:[" + _BREAK_CLASS + r"][^\S"
                  + _BREAK_CLASS + r"]*)+")
        views.append(_lookalike_fold(
            re.sub(broken, "", text), fold_ws))
        views.append(_lookalike_fold(
            re.sub(broken, "-", text), fold_ws))
    if len(views) == 1:
        return base
    return "\u200b".join(dict.fromkeys(views))


def _logical_norm(text: str) -> str:
    """Search normalization WITHOUT bidi reordering: override
    controls are invisible splitters here, so "SE\\u202eCRET"
    joins to the needle a consumer reading the logical string
    (grep, a parsed value, a copy-paste) sees."""
    logical = _lf(text)
    if "\x1b" in logical or "\u009b" in logical:
        logical = _SGR_RE.sub("", logical)
    if "\u00ad" in logical:
        logical = _SHY_BREAK_RE.sub("", logical)
    if logical.isascii():
        return logical
    return _INVISIBLE_RE.sub("", _nfc(logical))


def _forbidden_haystack(text: str,
                        fold_ws: bool = True) -> str:
    """_forbidden_fold over raw text (search-normalizes first).

    A bidi override gets both views: displayed order catches
    "\\u202eTERCES" reading SECRET, logical order catches
    "SE\\u202eCRET" -- the value a consumer reads spells the
    needle with an invisible splitter, exactly like a zero-width
    split, and searching only the visual view (SETERC) let it
    pass a data not_contains gate (loop199: the same spelling
    also passed text/file/url/document, whose in-memory and
    streaming searches used only the visual view)."""
    haystack = _forbidden_fold(_search_norm(text), fold_ws)
    if "\u202d" in text or "\u202e" in text:
        logical = _forbidden_fold(_logical_norm(text), fold_ws)
        if logical != haystack:
            haystack = haystack + "\u200b" + logical
    return haystack


def _search_norms(text: str) -> tuple:
    """Needle readings for contains: displayed order, plus
    logical order when the needle carries a bidi override.
    The haystack already gets both views for not_contains;
    the needle got only the visual one, so a needle spelled
    "SE\u202eCRET" (logical SECRET, displayed SETERC) matched
    neither a plain SECRET file (contains false-FAIL) nor --
    the dangerous direction -- did a not_contains gate with
    that needle catch the plain forbidden word: an invisible
    character in the needle silently rewrote the gate. A
    needle matches when either reading is present."""
    visual = _search_norm(text)
    if "\u202d" not in text and "\u202e" not in text:
        return (visual,)
    return tuple(dict.fromkeys((visual, _logical_norm(text))))


def _forbidden_norms(text: str) -> tuple:
    """_search_norms readings under the forbidden fold."""
    return tuple(dict.fromkeys(
        _lookalike_fold(_SPLITTER_RE.sub(
            "", _ANSI_SEQ_RE.sub("", variant)))
        for variant in _search_norms(text)))


# Streaming ANSI stripping for the file search: a sequence split
# across read chunks, or an unbounded run of sequences inside a
# needle at a chunk boundary, must not push the needle's first
# letters out of the overlap window (the zero-width-run problem
# the tail truncation already solved for invisible characters).
# Complete sequences are dropped; a trailing partial sequence is
# held for the next chunk. A partial longer than the cap (a
# megabyte OSC payload, a 5000-digit SGR parameter run) is
# dropped to a state flag and its continuation consumed, so
# memory stays bounded however long the sequence runs.
_ANSI_PARTIAL = (
    r"\x1b(?:\[[0-?]*[ -/]*|\][^\x07\x1b]*|[PX^_][^\x1b]*"
    r"|[ -/]+|)"
    r"|\u009b[0-?]*[ -/]*"
    r"|\u009d[^\u009c\x07]*"
    r"|[\u0090\u0098\u009e\u009f][^\u009c]*")
_ANSI_STREAM_RE = re.compile(
    r"(?P<seq>\x1b(?:\[[0-?]*[ -/]*[@-~]"
    r"|\][^\x07\x1b]*(?:\x07|\x1b\\)"
    r"|[PX^_][^\x1b]*\x1b\\"
    r"|[ -/]+[0-~]"
    r"|[@-Z\\-_0-9=<>c])"
    r"|\u009b[0-?]*[ -/]*[@-~]"
    r"|\u009d[^\u009c\x07]*(?:\u009c|\x07)"
    r"|[\u0090\u0098\u009e\u009f][^\u009c]*\u009c)"
    r"|(?P<partial>" + _ANSI_PARTIAL + r")\Z"
    r"|(?P<ctrl>[\x00-\x08\x0e-\x1f\x7f-\x84\x86-\x9f])")
_SGR_STREAM_RE = re.compile(
    r"(?P<seq>(?:\x1b\[|\u009b)[0-9;:]*m)"
    r"|(?P<partial>\x1b(?:\[[0-9;:]*|)|"
    r"\u009b[0-9;:]*)\Z")
_STREAM_PENDING_CAP = 8192


class _AnsiStripper:
    """Stateful escape-sequence stripper over streamed chunks.

    sgr_only=True strips only SGR colour codes (the contains
    view: erase/cursor sequences stay, they change what is
    visible); sgr_only=False strips every ANSI sequence and
    control splitter (the forbidden view)."""

    def __init__(self, sgr_only: bool = False):
        self._sgr_only = sgr_only
        self._pattern = _SGR_STREAM_RE if sgr_only \
            else _ANSI_STREAM_RE
        self._pending = ""
        self._overflow = None  # 'csi' | 'string' | 'esc_int'
        self._overflow_esc = False

    def feed(self, text: str) -> str:
        if self._overflow is not None:
            text = self._consume_overflow(text)
            if self._overflow is not None:
                return ""
        if self._pending:
            text = self._pending + text
            self._pending = ""
        if self._sgr_only:
            if "\x1b" not in text and "\u009b" not in text:
                return text
        elif not _has_splitter(text):
            return text
        out, pos = [], 0
        for match in self._pattern.finditer(text):
            out.append(text[pos:match.start()])
            pos = match.end()
            if match.lastgroup == "partial":
                self._hold(match.group())
        out.append(text[pos:])
        return "".join(out)

    def _hold(self, partial: str) -> None:
        if len(partial) <= _STREAM_PENDING_CAP:
            self._pending = partial
        elif partial.startswith(("\x1b[", "\u009b")):
            self._overflow = "csi"
        elif partial.startswith("\x1b") and len(partial) > 1 \
                and partial[1] in "]PX^_":
            self._overflow = "string"
        elif partial[0] in "\u0090\u0098\u009d\u009e\u009f":
            self._overflow = "string"
        else:
            self._overflow = "esc_int"

    def _consume_overflow(self, text: str) -> str:
        """Drop the continuation of an over-cap sequence; return
        whatever follows its terminator ('' while still inside)."""
        if self._overflow_esc:
            self._overflow_esc = False
            if text.startswith("\\"):
                self._overflow = None
                return text[1:]
        if self._overflow == "string":
            end = re.search("\x07|\x1b\\\\|\u009c", text)
            if end is None:
                self._overflow_esc = text.endswith("\x1b")
                return ""
            self._overflow = None
            return text[end.end():]
        pattern = r"[0-?]*[ -/]*([@-~])?" \
            if self._overflow == "csi" else r"[ -/]*([0-~])?"
        match = re.match(pattern, text)
        if match.end() == len(text) and not match.group(1):
            return ""  # still inside the sequence
        self._overflow = None
        return text[match.end():]


def _char_weight(ch: str) -> int:
    """1 when a codepoint is a character in its own right, 0 when
    it only modifies/joins another (combining marks, format
    characters, emoji skin-tone modifiers, control bytes).

    Private-use (Co) and unassigned (Cn) codepoints render as
    tofu or nothing outside a private font agreement, filler
    codepoints (Hangul fillers, U+FFA0) and the blank Braille
    pattern render as empty space: all of them padded a stub to
    any min_length while counting as visible content."""
    if ch in "\t\n":
        return 1
    if "\U0001f3fb" <= ch <= "\U0001f3ff" or ch in "\u2800\ufffc" \
            or _INVISIBLE_RE.match(ch):
        return 0
    category = unicodedata.category(ch)
    return 0 if category in ("Mn", "Me", "Mc", "Cf", "Cc",
                             "Co", "Cn", "Cs") else 1


_RI_RUN_RE = re.compile("[\U0001f1e6-\U0001f1ff]+")


def _content_length(text: str) -> int:
    """Grapheme-ish character count for min_length.

    Raw len() counts codepoints: "e\u0301" x3000 (3000 visible
    characters) measured 6000, a family emoji measured 7, and
    6000 zero-width spaces measured 6000 -- padding a stub to any
    min_length with invisible or combining characters. Count
    instead over NFC/LF-normalized text, weighting combining
    marks, format/control characters, and emoji modifiers as 0,
    a ZWJ-joined sequence as one character, and a regional-
    indicator flag pair as one. Whitespace still counts (it is
    part of a document's length); a whitespace-only file is
    caught by the visible-content gate, not here. ANSI escape
    sequences do not count either: their parameter bytes are
    ordinary digits/letters, so "\\x1b[0m" x50 padded a stub
    past any min_length while rendering as nothing."""
    text = _lf(_nfc(text))
    if _has_splitter(text):
        text = _ANSI_SEQ_RE.sub("", text)
    if text.isascii():
        # Control bytes (NUL padding above all) do not count.
        # One set() pass finds which controls are present at all
        # (ordinary prose has none of them), then str.count runs
        # only for those: counting all 30 control characters
        # unconditionally was 30 full scans of a 16MB prefix.
        present = [ch for ch in set(text)
                   if ord(ch) < 9 or ord(ch) in (11, 12)
                   or 14 <= ord(ch) < 32 or ord(ch) == 127]
        return len(text) - sum(text.count(ch) for ch in present)
    from collections import Counter
    total = sum(count * _char_weight(ch)
                for ch, count in Counter(text).items())
    # Each ZWJ joins the following character into the cluster.
    total -= text.count("\u200d")
    # Flag pairs: two regional indicators, one character.
    total -= sum(len(run) // 2 for run in _RI_RUN_RE.findall(text))
    return max(0, total)


# Long prose units (a sentence, a paragraph line, a table row)
# repeated verbatim are padding, not more document: one real
# paragraph copied thirty times satisfied a 2000-character
# min_length with ~70 characters of actual findings. Short
# repeated units (headings, labels, list markers, refrains)
# still count every time; only units long enough to be a
# copied section are deduplicated, and only for the document
# check's min_length -- the text check keeps raw length for
# logs/code where repetition is the content.
_DUPLICATE_UNIT_MIN = 40
_UNIT_SPLIT_RE = re.compile(r"(?<=[.!?])\s+|[\n\f\v\u0085\u2028\u2029]+")
_UNIT_DIGITS_RE = re.compile(r"(?<!\w)\d+(?!\w)")


def _unique_content_length(text: str) -> tuple:
    """(unique length, duplicate characters excluded) for the
    document min_length gate. A repeated long unit counts once:
    case, whitespace, punctuation and digit-run respellings of
    the same sentence/line ("...region 1." / "...region 2.")
    are the same copied unit, so numbering the copies does not
    mint new content. Near-duplicates with words changed are
    distinct -- this is an exact-copy guard, not a similarity
    judge."""
    total = _content_length(text)
    seen = set()
    duplicate = 0
    for unit in _UNIT_SPLIT_RE.split(text):
        if len(unit) < _DUPLICATE_UNIT_MIN:
            continue
        key = _UNIT_DIGITS_RE.sub(
            "#", _search_norm(unit).casefold())
        key = " ".join(
            "".join(ch if ch.isalnum() or ch == "#" else " "
                    for ch in key).split())
        if len(key) < _DUPLICATE_UNIT_MIN:
            continue
        if key in seen:
            duplicate += _content_length(unit)
        else:
            seen.add(key)
    return max(0, total - duplicate), duplicate


def _has_visible_content(text: str) -> bool:
    """Any character a reader can see: not whitespace, not a
    combining mark standing alone, not invisible format/control.
    An empty, whitespace-only, or zero-width-only text file is a
    blank deliverable however many codepoints it carries. ANSI
    escape sequences are not visible either: a file holding
    only "\\x1b[31m\\x1b[0m" is blank, however visible its
    parameter bytes look to a character scan."""
    if _has_splitter(text):
        text = _ANSI_SEQ_RE.sub("", text)
    if len(text) > 65536:
        # C-speed scan: a visible character almost always sits
        # early, and set() over a 16MB prefix is not free. The
        # excluded ranges mirror _char_weight's zero classes that
        # a regex can name (private use, fillers, blank Braille,
        # variation selectors); a match is then verified with
        # _char_weight so an unassigned-only file is still blank.
        for match in re.finditer(
                r"[^\s\x00-\x1f\x7f\u115f\u1160\u17b4\u17b5"
                r"\u180b-\u180f\u200b-\u200f\u202a-\u202e"
                r"\u2060-\u206f\u2800\u3164\ufe00-\ufe0f\ufeff"
                r"\uffa0\ufff0-\ufffb\ue000-\uf8ff"
                r"\U0001bca0-\U0001bca3\U0001d173-\U0001d17a"
                r"\U000e0000-\U000e0fff"
                r"\U000f0000-\U000ffffd\U00100000-\U0010fffd]",
                text):
            if _char_weight(match.group()):
                return True
        return False
    return any(_char_weight(ch) and not ch.isspace()
               for ch in set(text))


def _short_repr(value, limit: int = 200, _depth: int = 0) -> str:
    """repr() bounded in time, memory, and output length.

    f"{value!r:.200}" builds the FULL repr first: a 2MB json value
    (or a 5000-digit int, whose repr raises ValueError past
    Python's int->str digit cap) turned a clean FAIL message into
    a memory spike or a crashed check. Containers are walked with
    depth/item caps and strings truncated before repr."""
    if isinstance(value, bool) or value is None \
            or isinstance(value, float):
        return repr(value)
    if isinstance(value, int):
        # Respect `limit`, not just the int->str digit cap: a
        # 4000-digit JSON int repr'd in full into a failure that
        # asked for 80 chars.
        digits = int(value.bit_length() * 0.30103) + 1
        if digits > limit:
            return f"<{digits}-digit integer>"
        return repr(value)
    if isinstance(value, str):
        if len(value) <= limit:
            return repr(value)
        return repr(value[:limit]) + f"...<+{len(value) - limit} chars>"
    if isinstance(value, (list, tuple)):
        if _depth > 6:
            return "[...]" if isinstance(value, list) else "(...)"
        if not value:
            return "[]" if isinstance(value, list) else "()"
        parts, size = [], 2
        for item in value[:8]:
            part = _short_repr(item, 60, _depth + 1)
            parts.append(part)
            size += len(part) + 2
            if size > limit:
                break
        more = f", ...<+{len(value) - len(parts)} items>" \
            if len(value) > len(parts) else ""
        close = "]" if isinstance(value, list) else ")"
        return ("[" if isinstance(value, list) else "(") \
            + ", ".join(parts) + more + close
    if isinstance(value, dict):
        if _depth > 6:
            return "{...}"
        if not value:
            return "{}"
        parts, size = [], 2
        for key, item in list(value.items())[:8]:
            part = f"{_short_repr(key, 40, _depth + 1)}: " \
                   f"{_short_repr(item, 60, _depth + 1)}"
            parts.append(part)
            size += len(part) + 2
            if size > limit:
                break
        more = f", ...<+{len(value) - len(parts)} keys>" \
            if len(value) > len(parts) else ""
        return "{" + ", ".join(parts) + more + "}"
    return repr(type(value).__name__)


def _needle_list_failures(check: dict, label: str) -> list:
    """Empty-list / non-string needle guards shared by the needle
    searches. The claim layer rejects both shapes; the runners
    defend themselves too (direct API / MCP): contains: [] used
    to assert nothing and PASS, and contains: 123 was coerced to
    the string "123" and searched -- the type confusion json
    string contains already rejects."""
    failures = []
    for field_name in ("contains", "not_contains"):
        value = check.get(field_name)
        if isinstance(value, list) and not value:
            failures.append(
                f"{label} {field_name} is an empty list; it "
                f"asserts nothing")
        for needle in _as_list(value):
            if not isinstance(needle, str):
                failures.append(
                    f"{label} {field_name} needle "
                    f"{_short_repr(needle)} must be a string")
    return failures


def _contains_failures(text: str, check: dict, label: str) -> list:
    failures = _needle_list_failures(check, label)
    if failures:
        return failures
    # Normalized once and shared: the forbidden side used to
    # re-normalize the whole haystack via _forbidden_norm (a
    # second NFC + invisible-strip over megabytes), and a
    # not_contains-only call (the data gate) normalized it a
    # first time for a contains loop that never ran.
    haystack = None
    logical_haystack = None
    for needle in _as_list(check.get("contains")):
        if haystack is None:
            haystack = _search_norm(text)
            if "\u202d" in text or "\u202e" in text:
                # Logical reading too: "SE\u202eCRET" is the
                # needle split by an invisible character to a
                # consumer, exactly as not_contains judges it.
                logical_haystack = _logical_norm(text)
        variants = _search_norms(needle)
        if not any(variant.strip() for variant in variants):
            # A needle of invisible characters normalizes to
            # nothing, which is contained in everything.
            failures.append(
                f"{label} contains needle {_short_repr(needle)} "
                f"has no visible characters; it proves nothing")
        elif not any(variant in haystack
                     or (logical_haystack is not None
                         and variant in logical_haystack)
                     for variant in variants):
            failures.append(
                f"{label} does not contain {_short_repr(needle)}")
    banned = _as_list(check.get("not_contains"))
    if banned:
        # Forbidden search folds lookalike spellings and strips
        # ANSI/control splitters: see _forbidden_fold. Folding
        # the already-normalized haystack avoids normalizing the
        # text twice.
        if haystack is None:
            haystack = _search_norm(text)
        banned_norm = [(needle, _forbidden_norms(needle))
                       for needle in banned]
        fold_ws = any(" " in variant
                      for _, variants in banned_norm
                      for variant in variants)
        forbidden_haystack = _forbidden_fold(haystack, fold_ws)
        if "\u202d" in text or "\u202e" in text:
            # Logical-order view too (see _forbidden_haystack):
            # "SE\u202eCRET" displays SETERC but every consumer
            # reading the logical string sees the forbidden
            # needle split by an invisible character.
            logical = _forbidden_fold(
                _logical_norm(text), fold_ws)
            if logical != forbidden_haystack:
                forbidden_haystack += "\u200b" + logical
        for needle, variants in banned_norm:
            if not any(variant.strip() for variant in variants):
                failures.append(
                    f"{label} not_contains needle "
                    f"{_short_repr(needle)} has no visible "
                    f"characters; its absence proves nothing")
            elif any(variant in forbidden_haystack
                     for variant in variants):
                failures.append(
                    f"{label} contains forbidden "
                    f"{_short_repr(needle)}")
    return failures


def _parsed_not_contains_failures(data, check: dict, label: str) -> list:
    """not_contains over parsed string keys/values, not just raw
    text: a JSON payload can spell the forbidden needle with a
    unicode escape ("REPLACE\\u005fME") that raw search misses
    while every consumer reads the placeholder."""
    raw_needles = _as_list(check.get("not_contains"))
    if not raw_needles:
        return []
    if any(not isinstance(n, str) for n in raw_needles):
        return [f"{label} not_contains needle must be a string"]
    needles = raw_needles
    # Normalize each needle once: recomputing it per string value
    # made a many-row dataset with many needles quadratic in
    # normalization work on top of the searches themselves.
    # Forbidden normalization folds lookalike spellings, as in
    # _contains_failures: a homoglyph placeholder in a parsed
    # value is still the placeholder.
    normalized = [(needle, _forbidden_norms(needle))
                  for needle in dict.fromkeys(needles)]
    fold_ws = any(" " in variant
                  for _, variants in normalized
                  for variant in variants)
    found = set()
    stack = [data]
    while stack and len(found) < len(normalized):
        value = stack.pop()
        if isinstance(value, str):
            haystack = _forbidden_haystack(value, fold_ws)
            for needle, variants in normalized:
                if needle not in found and any(
                        variant in haystack
                        for variant in variants):
                    found.add(needle)
        elif isinstance(value, dict):
            stack.extend(value.keys())
            stack.extend(value.values())
        elif isinstance(value, (list, tuple)):
            stack.extend(value)
    return [f"{label} contains forbidden {_short_repr(needle)}"
            for needle in needles if needle in found]


def _file_contains_failures(path: str, check: dict, label: str) -> list:
    """contains/not_contains over the WHOLE file, streamed.

    _read_text caps at 16MB; searching only that prefix let a
    forbidden needle parked past the cap pass not_contains. Stream
    in chunks with overlap instead. The stream is DECODED with the
    BOM-declared encoding (UTF-16/32 included), exactly as
    _read_text/regex see it: searching raw UTF-8 bytes let a
    UTF-16 file carry a forbidden needle straight past
    not_contains while regex on the same file found it. Matching
    is search-normalized on both sides (see _search_norm): a
    CRLF file must not slip a forbidden LF needle, and a
    zero-width character must not split a forbidden needle."""
    shape_failures = _needle_list_failures(check, label)
    if shape_failures:
        return shape_failures
    wanted = _as_list(check.get("contains"))
    banned = _as_list(check.get("not_contains"))
    if not wanted and not banned:
        return []

    # Wanted needles match exact spelling (search-normalized);
    # banned needles also fold lookalike spellings, so the two
    # sides search differently-normalized windows.
    wanted_norm = {n: _search_norms(n) for n in wanted}
    banned_norm = {n: _forbidden_norms(n) for n in banned}
    trivial = [f"{label} needle {_short_repr(n)} has no visible "
               f"characters; it proves nothing"
               for n, variants in
               list(wanted_norm.items()) + list(banned_norm.items())
               if not any(variant.strip()
                          for variant in variants)]
    if trivial:
        return trivial

    found_wanted, found_banned = set(), set()
    # Overlap must cover a needle split across chunks plus a
    # combining sequence split from its base character. The raw
    # span is longer than the normalized needle by one char per
    # CRLF pair, so budget for those too; lookalike folding can
    # expand a ligature by a character, hence the slack. Each
    # window is normalized whole, so a CRLF pair split across
    # the chunk boundary still collapses to one LF.
    overlap = max(
        (len(variant) + variant.count("\n")
         for variants in list(wanted_norm.values())
         + list(banned_norm.values())
         for variant in variants),
        default=1) + 64
    # Two streamed views, each stripped statefully so an escape
    # sequence split across chunks (or an unbounded run of them
    # inside a needle at the boundary) cannot push the needle
    # out of the overlap: the contains view strips only SGR,
    # the forbidden view strips every ANSI sequence and control
    # splitter. The contains window also gets the forbidden
    # union fold, so a needle contiguous inside an OSC payload
    # (which the forbidden view deletes) is still caught.
    sgr_stripper = _AnsiStripper(sgr_only=True)
    ansi_stripper = _AnsiStripper() if banned_norm else None
    tail = ""
    forbidden_tail = ""
    # Bidi override stack at the start of the next chunk, so a
    # segment opened before the overlap tail is still known to
    # display reversed (see scan).
    bidi_stack = []

    fold_ws = any(" " in variant
                  for variants in banned_norm.values()
                  for variant in variants)

    def scan(window, forbidden_window, in_rlo=False):
        normalized_window = _search_norm(window)
        logical_window = _logical_norm(window) \
            if "\u202d" in window or "\u202e" in window else None
        for needle, variants in wanted_norm.items():
            if needle not in found_wanted and any(
                    variant in normalized_window
                    or (logical_window is not None
                        and variant in logical_window)
                    for variant in variants):
                found_wanted.add(needle)
        if in_rlo and "\u202e" not in window:
            # The RLO segment opened before the overlap tail, so
            # _bidi_visual never sees it and the window holds the
            # segment in logical (reversed-display) order: a
            # needle wholly inside the segment appears as its
            # reverse, up to the segment close / line end. A
            # forbidden word in a long RLO segment crossing a
            # chunk boundary PASSed not_contains (and contains
            # FAILed) while the same text in one chunk was caught.
            portion = re.split("[\u202c\n]", window,
                               maxsplit=1)[0]
            logical = _search_norm(portion)
            for needle, variants in wanted_norm.items():
                if needle not in found_wanted and any(
                        variant[::-1] in logical
                        for variant in variants):
                    found_wanted.add(needle)
            if banned_norm:
                folded = _forbidden_fold(logical, fold_ws)
                for needle, variants in banned_norm.items():
                    if needle not in found_banned and any(
                            variant[::-1] in folded
                            for variant in variants):
                        found_banned.add(needle)
        if banned_norm:
            # _forbidden_fold, not the plain lookalike fold, even
            # when the two windows agree: the fold also carries
            # the dehyphenated view, and the fast path let
            # "secre-\ntary" PASS a secretary gate in text/file
            # while document/json caught it.
            views = _forbidden_fold(normalized_window, fold_ws)
            if forbidden_window != window:
                views += "\u200b" + _forbidden_fold(
                    _search_norm(forbidden_window), fold_ws)
            # Logical-order view (see _forbidden_haystack): the
            # tail keeps bidi controls, so a needle split by an
            # override at a chunk boundary still carries the
            # control into the window that completes it.
            for raw in (window,) if forbidden_window == window \
                    else (window, forbidden_window):
                if "\u202d" in raw or "\u202e" in raw:
                    views += "\u200b" + _forbidden_fold(
                        _logical_norm(raw), fold_ws)
            for needle, variants in banned_norm.items():
                if needle not in found_banned and any(
                        variant in views for variant in variants):
                    found_banned.add(needle)

    def make_tail(window, forbidden=False):
        # Tail from the whole window, not just this chunk: a
        # needle longer than one chunk spans several, and
        # keeping only the last chunk lost it. Invisible
        # characters are stripped before truncating: an
        # unbounded zero-width run inside a needle at the
        # chunk boundary would otherwise push the needle's
        # first letters out of the overlap and hide it. Bidi
        # override controls stay (collapsed to the last of a
        # run): they carry the segment state the next window's
        # _bidi_visual needs. (No invisible characters exist in
        # ASCII: skip the regex strip over the megabyte window.)
        if not window.isascii():
            window = _BIDI_RUN_RE.sub(
                lambda match: match.group()[-1],
                _INVISIBLE_TAIL_RE.sub("", window))
            window = re.sub("\u00ad+", "\u00ad", window)
        # A soft-hyphen break's indent run is not content (the
        # join removes it): collapse it in both tails, or a
        # 5000-space indent pushed the word's first half out of
        # the overlap exactly like the hyphenated-break case.
        if "\u00ad" in window:
            window = re.sub(
                "(\u00ad[^\\S" + _BREAK_CLASS + "]*["
                + _BREAK_CLASS + "])[^\\S" + _BREAK_CLASS
                + "]+", r"\1", window)
            window = re.sub(
                "\u00ad[^\\S" + _BREAK_CLASS + "]+(?=["
                + _BREAK_CLASS + "]|$)", "\u00ad", window)
        if forbidden:
            # An unbounded indent run after a hyphenated break
            # ("secre-\n" + 5000 spaces + "tary") pushed the
            # word's first half out of the overlap the same way;
            # collapse the run in the forbidden tail only, where
            # joining can only fake a FAIL. The contains tail
            # keeps every space: run length is content there.
            window = re.sub(
                r"([-\u2010\u2011\u2212][^\S" + _BREAK_CLASS
                + r"]*[" + _BREAK_CLASS + r"])[^\S"
                + _BREAK_CLASS + r"]+", r"\1", window)
            window = re.sub(
                r"[-\u2010\u2011\u2212][^\S" + _BREAK_CLASS
                + r"]+(?=[" + _BREAK_CLASS + r"]|$)", "-",
                window)
        return window[-overlap:]

    def note_bidi(text):
        if not bidi_stack and "\u202d" not in text \
                and "\u202e" not in text:
            return
        for match in _BIDI_SPECIAL_RE.finditer(text):
            char = match.group()
            if char in ("\u202d", "\u202e"):
                bidi_stack.append(char)
            else:
                bidi_stack.clear()

    with open(path, "rb") as fh:
        first = fh.read(1 << 20)
        decoder = codecs.getincrementaldecoder(
            _bom_encoding(first))(errors="replace")
        chunk = first
        while chunk:
            decoded = decoder.decode(chunk)
            window = tail + sgr_stripper.feed(decoded)
            forbidden_window = forbidden_tail + (
                ansi_stripper.feed(decoded)
                if ansi_stripper is not None else "")
            scan(window, forbidden_window,
                 in_rlo=bool(bidi_stack)
                 and bidi_stack[-1] == "\u202e")
            note_bidi(decoded)
            # Verdict is settled once every wanted needle is found
            # and either there is nothing banned or a banned needle
            # already failed the check: do not stream a huge file
            # to the end for no new information. (not_contains with
            # nothing found yet must still scan everything.)
            if len(found_wanted) == len(wanted_norm) and (
                    not banned or found_banned):
                break
            tail = make_tail(window)
            forbidden_tail = make_tail(forbidden_window,
                                       forbidden=True)
            chunk = fh.read(1 << 20)
        else:
            # Flush: a truncated final code unit decodes to U+FFFD.
            decoded = decoder.decode(b"", final=True)
            scan(tail + sgr_stripper.feed(decoded),
                 forbidden_tail + (
                     ansi_stripper.feed(decoded)
                     if ansi_stripper is not None else ""),
                 in_rlo=bool(bidi_stack)
                 and bidi_stack[-1] == "\u202e")
    failures = [f"{label} does not contain {_short_repr(n)}"
                for n in wanted if n not in found_wanted]
    failures += [f"{label} contains forbidden {_short_repr(n)}"
                 for n in banned if n in found_banned]
    return failures


_REGEX_TIMEOUT = 5  # seconds; catastrophic patterns FAIL, not hang
_REGEX_MAX_PATTERN = 65536  # compiling a megabyte pattern is its own DoS
# Binary protocol: "<pattern byte length>\n<pattern bytes><text bytes>",
# both UTF-8/surrogatepass. JSON-encoding the pair escaped every NUL /
# control / non-ASCII char to \uXXXX, inflating a 16MB text to ~100MB
# of pipe traffic and timing out legitimate searches on huge files.
_REGEX_CHILD = r"""
import re, sys, unicodedata
data = sys.stdin.buffer.read()
head, _, rest = data.partition(b"\n")
n = int(head)
pattern = rest[:n].decode("utf-8", "surrogatepass")
text = rest[n:].decode("utf-8", "surrogatepass")
ansi = re.compile(
    r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\\\)"
    r"|[PX^_][^\x1b]*\x1b\\|[ -/]+[0-~]|[@-Z\\-_0-9=<>c])")
invisible = "\u115f\u1160\u2800\u3164\uffa0"
bad_cats = ("Mn", "Me", "Mc", "Cf", "Cc", "Co", "Cn", "Cs")
matched = False
visible = False
# Scan every match, not just the first: "\\s|hello" on
# " hello" leftmost-matches the space, and judging only that
# match false-FAILed a pattern with a visible match later.
# A match of only ANSI escape sequences proves nothing: the
# parameter bytes are digits/letters a category scan calls
# visible, but they render as nothing.
for m in re.finditer(pattern, text, re.M):
    matched = True
    group = m.group()
    if "\x1b" in group:
        group = ansi.sub("", group)
    if any(not ch.isspace() and ch not in invisible
           and unicodedata.category(ch) not in bad_cats
           for ch in group):
        visible = True
        break
print(2 if visible else 1 if matched else 0)
"""


# Identical (pattern, text) searches repeat across checks on one
# file (and across verify-dir claims on shared evidence); each
# used to spawn a fresh child and pipe the whole text to it.
# Keyed by the text digest, successes only: a timeout/error must
# re-run, never stick.
_REGEX_CACHE: dict = {}


def _regex_search(pattern: str, text: str):
    """re.search(pattern, text, re.M) in a child process with a
    timeout: a claim-supplied pattern like (a+)+$ against crafted
    text otherwise hangs the verifier (and CI) forever. Returns
    (matched, matched_visible_content): a pattern matching only
    whitespace/invisible characters ("\\s+", "\\u200b+") proves
    nothing, the regex form of a trivial needle. Raises
    TimeoutError or re.error."""
    if len(pattern) > _REGEX_MAX_PATTERN:
        raise re.error(
            f"regex pattern is {len(pattern)} characters, over the "
            f"{_REGEX_MAX_PATTERN}-character limit")
    re.compile(pattern)  # surface syntax errors with a real message
    text_bytes = text.encode("utf-8", "surrogatepass")
    cache_key = (pattern, len(text_bytes),
                 hashlib.sha256(text_bytes).digest())
    with _CACHE_LOCK:
        hit = _REGEX_CACHE.get(cache_key)
    if hit is not None:
        return hit
    pattern_bytes = pattern.encode("utf-8", "surrogatepass")
    payload = (str(len(pattern_bytes)).encode("ascii") + b"\n"
               + pattern_bytes + text_bytes)
    try:
        proc = subprocess.run(
            [sys.executable, "-c", _REGEX_CHILD],
            input=payload,
            capture_output=True, timeout=_REGEX_TIMEOUT,
            env=safe_env())
    except subprocess.TimeoutExpired:
        raise TimeoutError(
            f"regex {_short_repr(pattern)} did not finish within "
            f"{_REGEX_TIMEOUT}s (catastrophic backtracking?)")
    if proc.returncode != 0:
        raise re.error(proc.stderr.decode("utf-8", "replace")
                       .strip()[-200:] or "regex child failed")
    outcome = proc.stdout.strip()
    result = (outcome in (b"1", b"2"), outcome == b"2")
    with _CACHE_LOCK:
        if len(_REGEX_CACHE) > 128:
            _REGEX_CACHE.clear()
        _REGEX_CACHE[cache_key] = result
    return result
