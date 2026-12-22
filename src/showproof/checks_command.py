"""Command stream judging and test-summary parsing for checks.

Extracted mechanically from checks.py: visible-stream
reconstruction (CSI/SGR/OSC/DCS string sequences, SGR conceal,
equal foreground/background and dynamic-colour hiding),
stdout/stderr contains/not_contains judging over that visible
stream (_stream_contains), test-runner summary parsing
(_summary_screen_text, _summary_candidates,
_parse_test_counts_detailed / _parse_test_counts, and the
per-runner summary regexes), and BOM-aware head/tail stream
decoding (_decode_stream).

checks.py re-exports every name defined here, so existing imports
(`from .checks import _parse_test_counts`,
`checks._stream_contains`, ...) keep working and keep naming the
same objects. This module imports only the standard library plus
.checks_text (_bom_encoding, _forbidden_haystack,
_forbidden_norms, _lf, _search_norms) at top level, so there is
no import cycle. New code should import from here directly.
Monkeypatch where a name is looked up: _stream_contains resolves
_forbidden_haystack in this module, so patches aimed at that
caller belong here, not on checks (the archive/data scans
resolve checks_archive._forbidden_haystack /
checks_data._forbidden_haystack).
"""
from __future__ import annotations

import bisect
import re

from .checks_text import (
    _bom_encoding,
    _forbidden_haystack,
    _forbidden_norms,
    _lf,
    _search_norms,
)


# Non-SGR CSI (erase-line, cursor moves, ...): these change what
# is visible, so text must never be joined across them — a count
# parser that stripped them credited "999\x1b[2K passed in 0.1s"
# (visible: only "passed in 0.1s") as 999 passed tests.
_CSI_RE = re.compile(r"(?:\x1b\[|\u009b)[0-9;?]*[ -/]*[@-~]")
# Runner counts are plain ASCII, at most a dozen digits. \d also
# matches fullwidth/Arabic-Indic digits (int() parses them, so a
# lookalike-digit summary credited tests), and an unbounded digit
# run crashes int() past Python's 4300-digit conversion limit —
# a command printing 5000 digits + " passed in 0.1s" took the
# verifier down instead of failing the bound. The lookbehind
# stops a partial read of a grouped/decimal number ("1,234
# passed" / "1.5 passed" credited 234 / 5): no supported runner
# prints thousands separators, so those shapes are not summaries.
_NUM = r"[0-9]{1,12}"
_COUNT_RE = re.compile(
    r"(?<![0-9.,])(" + _NUM + r")\s+"
    r"(passed|failed|skipped|todo|error|errors|xfailed|xpassed)\b")
# ANSI string sequences (OSC title/hyperlink target, DCS, SOS,
# PM, APC payloads, C1 spellings included): the payload is not
# visible output. A needle sitting only inside one earned a
# stdout_contains PASS for text no reviewer ever saw (and a
# summary inside a DCS payload, or under SGR conceal ESC[8m,
# credited tests) while the OSC form was already stripped for
# counts. An unterminated string sequence consumes the rest of
# the stream, as a terminal would.
_STRING_SEQ_RE = re.compile(
    r"(?:\x1b[\]PX^_]|\u0090|\u0098|\u009d|\u009e|\u009f)"
    r"(?:[^\x07\x1b\u009c]*(?:\x1b(?!\x5c)"
    r"[^\x07\x1b\u009c]*)*)"
    r"(?:\x07|\x1b\\|\u009c|$)")
_SGR_SEQ_RE = re.compile(r"(?:\x1b\[|\u009b)(?P<sgr>[0-9;:]*)m")
# Dynamic-colour OSC (palette redefine 4, default fg/bg
# 10/11, resets 104/110/111): setting the terminal background
# to the foreground's colour hides text exactly like an
# equal SGR fg/bg pair, so these payloads are parsed, not
# just stripped with the other string sequences.
_DYN_OSC_RE = re.compile(
    r"(?:\x1b\]|\u009d)"
    r"(?P<dyn>(?:4|10|11);[^\x07\x1b\u009c]*"
    r"|(?:104|110|111)(?:;[^\x07\x1b\u009c]*)?)"
    r"(?:\x07|\x1b\\|\u009c)")
# One token scan, in stream order: building a token list from
# two finditer passes and sorting it made a flood of colour
# sequences (a megabyte of ESC[31m from a chatty runner, or a
# hostile command) cost seconds of judging after the command
# had already finished, unbounded by its timeout. RIS
# (ESC c, full reset) is a token too: it clears conceal and
# colours, and stays in the output as a splitter (it also
# clears the screen, which summary parsing judges).
_VISIBLE_TOKEN_RE = re.compile(
    _DYN_OSC_RE.pattern + "|" + _STRING_SEQ_RE.pattern + "|"
    + _SGR_SEQ_RE.pattern + r"|(?P<ris>\x1bc)")
# SGR components that can hide text: conceal (8), or a
# foreground and a background that could be equal. When none
# can hide, every token is simply stripped at C speed instead
# of a Python step per sequence. Palette operands can false-
# positive here; that only costs the slow path, never a verdict.
_SGR_CONCEAL_RE = re.compile(
    r"(?:\x1b\[|\u009b)(?:[0-9;:]*;)?0*8(?:;|:|m)")
_SGR_FG_RE = re.compile(
    r"(?:\x1b\[|\u009b)(?:[0-9;:]*;)?"
    r"(?:0*(?:3[0-9]|38|9[0-7]))(?:;|:|m)")
_SGR_BG_RE = re.compile(
    r"(?:\x1b\[|\u009b)(?:[0-9;:]*;)?"
    r"(?:0*(?:4[0-9]|48|10[0-7]))(?:;|:|m)")



# X11 colour names an OSC dynamic-colour spec may carry, at
# their exact RGB values (the names terminals resolve).
_X11_COLOURS = {
    "black": (0, 0, 0), "red": (255, 0, 0),
    "green": (0, 255, 0), "blue": (0, 0, 255),
    "yellow": (255, 255, 0), "cyan": (0, 255, 255),
    "magenta": (255, 0, 255), "white": (255, 255, 255),
    "gray": (190, 190, 190), "grey": (190, 190, 190),
    "orange": (255, 165, 0), "purple": (160, 32, 240),
    "pink": (255, 192, 203), "brown": (165, 42, 42),
}


def _osc_colour(spec: str):
    """RGB tuple for an OSC colour spec, or None.

    rgb:r/g/b (1-4 hex digits per component, scaled),
    rgbi:r/g/b (0-1 floats), #rgb..#rrrrggggbbbb, and the
    common X11 names. A query ("?") or unknown spec is None:
    it changes nothing the model can judge."""
    spec = spec.strip().lower()
    if spec in _X11_COLOURS:
        return ("rgb",) + tuple(str(v) for v in _X11_COLOURS[spec])
    if spec.startswith("#"):
        digits = spec[1:]
        if len(digits) in (3, 6, 9, 12) and all(
                ch in "0123456789abcdef" for ch in digits):
            step = len(digits) // 3
            top = 16 ** step - 1
            return ("rgb",) + tuple(
                str(round(int(digits[i * step:(i + 1) * step], 16)
                          * 255 / top)) for i in range(3))
        return None
    for prefix, scale in (("rgb:", None), ("rgbi:", 255)):
        if spec.startswith(prefix):
            parts = spec[len(prefix):].split("/")
            if len(parts) != 3:
                return None
            values = []
            for part in parts:
                try:
                    if scale is None:
                        if not part or len(part) > 4 or any(
                                ch not in "0123456789abcdef"
                                for ch in part):
                            return None
                        top = 16 ** len(part) - 1
                        values.append(
                            str(round(int(part, 16) * 255 / top)))
                    else:
                        values.append(str(max(0, min(
                            255, round(float(part) * scale)))))
                except ValueError:
                    return None
            return ("rgb",) + tuple(values)
    return None


def _resolve_colour(colour, palette: dict):
    """Comparable key for an explicit colour.

    Palette indices 16-255 have exact RGB definitions (the
    6x6x6 cube and the grey ramp), so ESC[38;5;196m on
    ESC[48;2;255;0;0m is red on red, invisible, however the
    two sides spell it. Indices 0-15 are theme colours and
    stay palette keys (a theme's red need not be #ff0000),
    unless an OSC 4 redefinition pinned the index to an
    exact RGB. RGB components clamp to 255 as terminals do;
    digit runs too long for int() never reach it."""
    if colour is None:
        return None
    kind, values = colour[0], colour[1:]
    if kind == "rgb":
        clamped = []
        for value in values:
            stripped = value.lstrip("0")
            clamped.append(
                "255" if len(stripped) > 3 else
                str(min(255, int(stripped or "0"))))
        return ("rgb",) + tuple(clamped)
    index = values[0].lstrip("0") or "0"
    if len(index) > 3:
        return colour
    number = int(index)
    if number in palette:
        return palette[number]
    if 16 <= number <= 231:
        levels = (0, 95, 135, 175, 215, 255)
        number -= 16
        return ("rgb", str(levels[number // 36]),
                str(levels[(number // 6) % 6]),
                str(levels[number % 6]))
    if 232 <= number <= 255:
        grey = str(8 + 10 * (number - 232))
        return ("rgb", grey, grey, grey)
    return ("pal", index)

def _visible_stream_text(text: str) -> str:
    """Stream text a reviewer could actually see: ANSI string
    payloads, SGR-concealed (ESC[8m ... ESC[28m) spans, and
    spans whose foreground equals their background removed;
    SGR sequences themselves are zero-width and go too.
    Equality is judged on resolved colours: palette cube/grey
    indices against RGB spellings (38;5;196 on 48;2;255;0;0),
    OSC 4 palette redefinitions, OSC 10/11 dynamic default
    fg/bg against either side, and reverse video swapping
    the pair. RIS (ESC c) resets conceal/colours/defaults
    and stays as a splitter. Everything else (erase/cursor
    CSI included, as a splitter) is kept. Positive contains
    and test-count parsing judge this view; forbidden
    searches keep the raw views too, where matching
    invisible text can only fail safe."""
    if "\x1b" not in text and not any(
            ch in text for ch in "\u0090\u0098\u009b\u009d\u009e\u009f"):
        return text
    if not _SGR_CONCEAL_RE.search(text) and not (
            _SGR_FG_RE.search(text) and _SGR_BG_RE.search(text)) \
            and not _DYN_OSC_RE.search(text) \
            and "\x1bc" not in text:
        return _VISIBLE_TOKEN_RE.sub("", text)
    out, pos = [], 0
    concealed = False
    fg = bg = None  # explicit colour keys; None = terminal default
    dyn_fg = dyn_bg = None  # OSC 10/11 defaults, resolved keys
    palette: dict = {}  # OSC 4 index -> resolved RGB key
    reverse = False
    hidden = False
    append = out.append

    def refresh():
        nonlocal hidden
        eff_fg = _resolve_colour(fg, palette) \
            if fg is not None else dyn_fg
        eff_bg = _resolve_colour(bg, palette) \
            if bg is not None else dyn_bg
        if reverse:
            eff_fg, eff_bg = eff_bg, eff_fg
        hidden = concealed or (
            eff_fg is not None and eff_fg == eff_bg)

    for match in _VISIBLE_TOKEN_RE.finditer(text):
        if not hidden and match.start() > pos:
            append(text[pos:match.start()])
        pos = match.end()
        if match.group("ris") is not None:
            concealed = reverse = False
            fg = bg = dyn_fg = dyn_bg = None
            palette = {}
            refresh()
            append("\x1bc")  # splitter; screen judge clears on it
            continue
        dyn = match.group("dyn")
        if dyn is not None:
            code, _, rest = dyn.partition(";")
            specs = rest.split(";")
            if code == "4":
                # Pairs of index;colour; a query pair ("?")
                # pins nothing.
                for i in range(0, len(specs) - 1, 2):
                    index = specs[i].strip().lstrip("0") or "0"
                    colour = _osc_colour(specs[i + 1])
                    if colour is not None and index.isdigit() \
                            and len(index) <= 3:
                        palette[int(index)] = _resolve_colour(
                            colour, {})
            elif code == "104":
                if not rest.strip():
                    palette = {}
                else:
                    for spec in specs:
                        index = spec.strip().lstrip("0") or "0"
                        if index.isdigit() and len(index) <= 3:
                            palette.pop(int(index), None)
            elif code == "10":
                # Further specs set bg, then cursor colour.
                colour = _osc_colour(specs[0]) if specs else None
                if colour is not None:
                    dyn_fg = _resolve_colour(colour, {})
                if len(specs) > 1:
                    colour = _osc_colour(specs[1])
                    if colour is not None:
                        dyn_bg = _resolve_colour(colour, {})
            elif code == "11":
                colour = _osc_colour(specs[0]) if specs else None
                if colour is not None:
                    dyn_bg = _resolve_colour(colour, {})
            elif code == "110":
                dyn_fg = None
            elif code == "111":
                dyn_bg = None
            refresh()
            continue
        params = match.group("sgr")
        if params is None:
            continue  # string payload: never visible
        if params == "8":
            concealed = True
            refresh()
            continue
        if params == "28":
            concealed = False
            refresh()
            continue
        if params in ("0", ""):
            concealed = reverse = False
            fg = bg = None
            refresh()
            continue
        parts = params.split(";") if params else [""]
        index = 0
        while index < len(parts):
            part = parts[index]
            head = part.split(":", 1)[0]
            # Only small codes are judged, so a huge digit run
            # needs no int() -- int() past 4300 digits raised
            # ValueError and crashed the check on a command
            # printing ESC[<5000 digits>m. Leading zeros still
            # count ("0008" conceals).
            stripped = head.lstrip("0")
            code = int(stripped) if head.isdigit() \
                and 0 < len(stripped) <= 3 else \
                -1 if len(stripped) > 3 and head.isdigit() else 0
            if code in (38, 48, 58):
                colour = None
                if ":" in part:
                    sub = part.split(":")[1:]
                    if len(sub) >= 2 and sub[0] == "5":
                        colour = ("pal", sub[1].lstrip("0") or "0")
                    elif len(sub) >= 4 and sub[0] == "2":
                        # 38:2:r:g:b, or 38:2::r:g:b /
                        # 38:2:<space>:r:g:b with a colour
                        # space id before the components.
                        rgb = sub[-3:]
                        colour = ("rgb",) + tuple(
                            v.lstrip("0") or "0" for v in rgb)
                else:
                    nxt = parts[index + 1] \
                        if index + 1 < len(parts) else ""
                    if nxt == "5" and index + 2 < len(parts):
                        colour = ("pal",
                                  parts[index + 2].lstrip("0")
                                  or "0")
                        index += 2
                    elif nxt == "2" and index + 4 < len(parts):
                        colour = ("rgb",) + tuple(
                            v.lstrip("0") or "0"
                            for v in parts[index + 2:index + 5])
                        index += 4
                    elif nxt in ("2", "5"):
                        index += 1
                if code == 38:
                    fg = colour
                elif code == 48:
                    bg = colour
                index += 1
                continue
            if code == 8:
                concealed = True
            elif code == 28:
                concealed = False
            elif code == 7:
                reverse = True
            elif code == 27:
                reverse = False
            elif code == 0:
                concealed = reverse = False
                fg = bg = None
            elif 30 <= code <= 37:
                fg = ("pal", str(code - 30))
            elif 90 <= code <= 97:
                fg = ("pal", str(code - 82))
            elif code == 39:
                fg = None
            elif 40 <= code <= 47:
                bg = ("pal", str(code - 40))
            elif 100 <= code <= 107:
                bg = ("pal", str(code - 92))
            elif code == 49:
                bg = None
            index += 1
        refresh()
    if not hidden and pos < len(text):
        append(text[pos:])
    return "".join(out)


def _stream_contains(haystacks, needle: str,
                     forbidden: bool = False, _cache=None) -> bool:
    """stdout/stderr_contains search over head and tail text.

    Normalized match (NFC, LF line endings, SGR colour codes
    removed) over the VISIBLE stream (_visible_stream_text), so
    CRLF output, decomposed unicode, and per-word colouring
    ("\\x1b[32m5\\x1b[0m passed") verify against the needle a
    human read on screen, while a needle hiding in an OSC title,
    a hyperlink target, a DCS/APC payload, or under SGR conceal
    earns nothing. The tail is searched too: a needle in the
    stream's actual ending was printed, even when the searched
    head hit the capture cap. Forbidden needles
    (stdout/stderr_not_contains) use the full forbidden fold,
    like every other not_contains: a homoglyph, erase-split, or
    hyperlink-split "TODO" printed by a command is still TODO.
    `_cache` (one dict per haystack set, from the caller) memoizes
    the normalized haystack views: rebuilding them per needle
    made 20 forbidden needles over 2MB of non-ASCII output take
    ~53s of judging after the command had already finished."""
    if forbidden:
        for text in haystacks:
            if needle in text:
                return True
        variants = _forbidden_norms(needle)
        if not any(variant.strip() for variant in variants):
            return False
        fold_ws = any(" " in variant for variant in variants)

        def haystack(text):
            if _cache is None:
                return _forbidden_haystack(text, fold_ws=fold_ws)
            key = (id(text), True, fold_ws)
            if key not in _cache:
                _cache[key] = _forbidden_haystack(
                    text, fold_ws=fold_ws)
            return _cache[key]

        return any(variant in haystack(text)
                   for text in haystacks for variant in variants)
    variants = _search_norms(_visible_stream_text(needle))
    if not any(variant.strip() for variant in variants):
        return False

    def haystack_variants(text):
        if _cache is None:
            return _search_norms(_visible_stream_text(text))
        key = (id(text), False, False)
        if key not in _cache:
            _cache[key] = _search_norms(_visible_stream_text(text))
        return _cache[key]

    return any(variant in haystack_variant
               for text in haystacks
               for variant in variants
               for haystack_variant in haystack_variants(text))


def _counts_dict(runner: str, passed: int, failed: int,
                 skipped: int) -> dict:
    return {"runner": runner, "passed": passed, "failed": failed,
            "skipped": skipped, "total": passed + failed + skipped}


def _bucket_counts(pairs):
    """(passed, failed, skipped) from (count, word) pairs, or None.

    Errors are failures; xfailed/todo never proved the behaviour, so
    they count as skipped; xpassed did run and pass. A repeated
    word ("5 passed, 5 passed in 0.1s") is not a runner summary —
    no runner prints a category twice — so it is rejected rather
    than summed into inflated counts."""
    if len({word for _count, word in pairs}) != len(pairs):
        return None
    passed = failed = skipped = 0
    for count, word in pairs:
        if word in ("passed", "xpassed"):
            passed += count
        elif word in ("failed", "error", "errors"):
            failed += count
        else:  # skipped, todo, xfailed
            skipped += count
    return passed, failed, skipped





def _suffix_windows(text: str):
    """(offset, window) suffixes of text, doubling from 64KB to the
    whole text. A runner summary sits at the end of its output, so
    the last summary is almost always in the first window; scanning
    only suffixes keeps a 16MB flood of summary-shaped lines from
    stalling the verifier for tens of seconds after the command
    already finished. Windows start at a line boundary so ^ anchors
    stay honest; the final window is the full text, so a summary
    buried under megabytes of trailing output is still found."""
    size = 65536
    while size < len(text):
        cut = len(text) - size
        newline = text.find("\n", cut)
        if newline == -1:
            break
        offset = newline + 1
        yield offset, text[offset:]
        size *= 4
    yield 0, text


def _last_valid(pattern, text: str, validate, needle=None):
    """(end_position, counts) for the last match validate() accepts,
    or None. Only the last valid summary per format can win, and a
    valid summary found in a suffix window is the global last valid
    one (anything later would be in the window too). `needle` is a
    literal the format cannot match without: a C-speed substring
    check keeps non-matching formats from regex-scanning a flooded
    stream through every expanding window."""
    if needle is not None and not any(n in text for n in
                                      (needle if isinstance(
                                          needle, tuple)
                                       else (needle,))):
        return None
    for offset, window in _suffix_windows(text):
        for match in reversed(list(pattern.finditer(window))):
            counts = validate(match)
            if counts is not None:
                return offset + match.end(), counts
    return None


# Summary lines are short; bounding them (and the leading indent,
# whose \s would otherwise eat megabytes of blank lines) keeps a
# single 16MB line from turning the regexes quadratic.
_JEST_RE = re.compile(r"^\s{0,20}Tests:\s+(.{1,300}?)\s{0,20}$",
                      re.MULTILINE)
_VITEST_RE = re.compile(
    r"^\s{0,20}Tests\s+(.{1,300}?)\s{0,20}\((" + _NUM + r")\)"
    r"\s{0,20}$", re.MULTILINE)
# rerun (pytest-rerunfailures) counts extra attempts of tests
# already counted in passed/failed; subtests passed are inside a
# counted test. Neither is a test of its own, so neither is
# bucketed — but their presence must not make a real summary
# unparseable. Subtests FAILED are failures (handled below).
_PYTEST_RE = re.compile(
    r"^[=\s]{0,40}((?:" + _NUM + r" (?:passed|failed|skipped|"
    r"errors?|xfailed|xpassed|warnings?|deselected|rerun|"
    r"subtests (?:passed|failed))(?:, )?){1,20}) "
    r"in [0-9.]{1,20}s[=\s]{0,40}$", re.MULTILINE)
# dotnet (VSTest): "Passed!  - Failed: 0, Passed: 12, Skipped: 1,
# Total: 13, Duration: ..." (also "Failed!  - ...").
_DOTNET_RE = re.compile(
    r"^(?:Passed|Failed)!\s+-\s+Failed:\s*(" + _NUM + r"),"
    r"\s*Passed:\s*(" + _NUM + r"),\s*Skipped:\s*(" + _NUM + r"),"
    r"\s*Total:\s*(" + _NUM + r")", re.MULTILINE)
# phpunit: "OK (12 tests, 34 assertions)" or the summary line
# "Tests: 12, Assertions: 30, Failures: 2, Skipped: 1."
_PHPUNIT_OK_RE = re.compile(
    r"^OK \(" + _NUM + r" tests?, " + _NUM + r" assertions?\)",
    re.MULTILINE)
_PHPUNIT_OK_COUNT_RE = re.compile(r"^OK \((" + _NUM + r") tests?,")
_PHPUNIT_SUMMARY_RE = re.compile(
    r"^Tests: (" + _NUM + r"), Assertions: " + _NUM
    + r"((?:, (?:PHPUnit )?[A-Za-z]+: " + _NUM + r")*)\.?$",
    re.MULTILINE)
# rspec: "12 examples, 1 failure, 2 pending" (pending optional).
_RSPEC_RE = re.compile(
    r"^(" + _NUM + r") examples?, (" + _NUM + r") failures?"
    r"(?:, (" + _NUM + r") pending)?\s{0,20}$", re.MULTILINE)
# node --test: TAP ("# tests 5" ...) and spec ("ℹ tests 5" ...)
# reporters print the same totals block. Cancelled tests were
# aborted mid-run (failed bucket); todo counts as skipped, like
# jest. The block must account for every test it claims.
_NODE_RE = re.compile(
    r"^(?:#|ℹ) tests (" + _NUM + r")\n"
    r"((?:^(?:#|ℹ) (?:suites|pass|fail|cancelled|skipped|todo) "
    + _NUM + r"\n?){2,7})", re.MULTILINE)
# TAP (prove -v, bats, pgTAP, node-tap, ...): a plan line
# "1..N" (first or last) and N top-level ok/not ok lines.
# Indented lines are subtests/YAML diagnostics of a counted
# parent, never tests of their own. Directives: # SKIP and
# not-ok # TODO never proved anything (skipped bucket); an
# ok # TODO did run and pass. "Bail out!" aborts the block.
_TAP_PLAN_RE = re.compile(
    r"^1\.\.(" + _NUM + r")(?:\s+#\s*(skip|todo)\b.*)?\s{0,20}$",
    re.IGNORECASE)
_TAP_TEST_RE = re.compile(
    r"^(not )?ok(?: (" + _NUM + r"))?(?:\s.*)?$")
_TAP_DIRECTIVE_RE = re.compile(r"#\s*(skip|todo)\b", re.IGNORECASE)
# deno test: "ok | 5 passed | 0 failed | 1 ignored (12ms)"
# (FAILED instead of ok; steps parentheticals are sub-steps of
# counted tests; measured/filtered-out are not tests that ran).
_DENO_RE = re.compile(
    r"^(ok|FAILED) \| (" + _NUM + r") passed"
    r"(?: \([0-9]{1,12} steps?\))? \| (" + _NUM + r") failed"
    r"(?: \([0-9]{1,12} steps?\))?"
    r"(?: \| (" + _NUM + r") ignored"
    r"(?: \([0-9]{1,12} steps?\))?)?"
    r"(?: \| " + _NUM + r" measured)?"
    r"(?: \| (" + _NUM + r") filtered out)?"
    r"(?: \([^)\n]{1,30}\))?\s{0,20}$", re.MULTILINE)
# maven surefire/failsafe (also TestNG through surefire): one
# line per class with Time elapsed, then the aggregate in
# Results without it — the last line wins, so the aggregate is
# what counts. Flakes passed on rerun and are already in the run.
_SUREFIRE_RE = re.compile(
    r"^(?:\[(?:INFO|ERROR|WARNING)\] )?Tests run: (" + _NUM
    + r"), Failures: (" + _NUM + r"), Errors: (" + _NUM
    + r"), Skipped: (" + _NUM + r")"
    r"(?:, Flakes: (" + _NUM + r"))?"
    r"(?:, Time elapsed: [0-9.]{1,20} s(?:ec)?"
    r"(?: <<< FAILURE!)?(?: -- in [^\n]{1,200})?)?"
    r"(?:, Flakes: (" + _NUM + r"))?\s{0,20}$", re.MULTILINE)
# cargo-nextest: "Summary [ 0.123s] 5 tests run: 5 passed,
# 0 skipped" (failed/leaky/flaky variants in between). Its
# "skipped" is nextest's own word for tests not run in this
# invocation (filtered out, partitioned away, or #[ignore]d),
# so it counts as skipped: a shard cannot claim the full suite.
_NEXTEST_RE = re.compile(
    r"^\s{0,20}Summary \[[^\]\n]{1,30}\] (" + _NUM
    + r") tests? run: (" + _NUM + r") passed"
    r"(?: \([0-9]{1,12} (?:leaky|flaky)\))?"
    r"(?:, (" + _NUM + r") failed"
    r"(?: \([0-9]{1,12} due to being leaky\))?)?"
    r", (" + _NUM + r") skipped\s{0,20}$", re.MULTILINE)
# playwright: the passed line carries the duration; failed /
# flaky / skipped / did-not-run lines sit just above it (with
# per-test detail lines interleaved, hence the window scan in
# _summary_candidates). Flaky passed on retry: passed bucket.
_PLAYWRIGHT_PASSED_RE = re.compile(
    r"^\s{0,20}(" + _NUM + r") passed \([^)\n]{1,30}\)\s{0,20}$",
    re.MULTILINE)
_PLAYWRIGHT_OTHER_RE = re.compile(
    r"^\s{0,20}(" + _NUM + r") "
    r"(failed|flaky|skipped|did not run)\s{0,20}$", re.MULTILINE)
# exunit (Elixir): "[1 doctest, ][1 property, ]5 tests, 1 failure
# [, 1 invalid][, 2 skipped]" — doctests/properties are tests of
# their own; the tests count includes skipped/excluded (a tag-
# excluded test prints as skipped), invalid (setup_all failed)
# never proved anything. Passed is what is left.
_EXUNIT_RE = re.compile(
    r"^(?:(" + _NUM + r") doctests?, )?"
    r"(?:(" + _NUM + r") propert(?:y|ies), )?"
    r"(" + _NUM + r") tests?, (" + _NUM + r") failures?"
    r"((?:, " + _NUM + r" (?:invalid|skipped|excluded)){0,3})"
    r"\s{0,20}$", re.MULTILINE)
# minitest (Ruby): "5 runs, 12 assertions, 1 failures, 0 errors,
# 1 skips" (always-plural in core; singular accepted). A run is
# one test; passed is what is left.
_MINITEST_RE = re.compile(
    r"^(" + _NUM + r") runs?, " + _NUM + r" assertions?, "
    r"(" + _NUM + r") failures?, (" + _NUM + r") errors?, "
    r"(" + _NUM + r") skips?\s{0,20}$", re.MULTILINE)
# crystal spec: rspec-shaped but with its own errors field, so
# the rspec pattern never matched it.
_CRYSTAL_RE = re.compile(
    r"^(" + _NUM + r") examples?, (" + _NUM + r") failures?, "
    r"(" + _NUM + r") errors?, (" + _NUM + r") pending"
    r"\s{0,20}$", re.MULTILINE)
# flutter / dart test compact reporter final line:
# "00:01 +5 ~2 -1: Some tests failed." (+passed ~skipped
# -failed; each group optional except passed). Only the verdict
# lines count — progress lines carry a test name instead. The
# verdict must agree with the failed count.
_FLUTTER_RE = re.compile(
    r"^[0-9]{1,4}:[0-9]{2} \+(" + _NUM + r")"
    r"(?: ~(" + _NUM + r"))?(?: -(" + _NUM + r"))?: "
    r"(All tests passed!|Some tests failed\.|No tests ran\.)"
    r"\s{0,20}$", re.MULTILINE)
# testthat (R): "[ FAIL 1 | WARN 0 | SKIP 2 | PASS 5 ]" and the
# R CMD check reporter "[ OK: 5 | SKIP: 2 | WARN: 0 | FAIL: 1 ]".
# PASS counts expectations, the unit testthat itself reports.
_TESTTHAT_RE = re.compile(
    r"^\[ FAIL (" + _NUM + r") \| WARN " + _NUM
    + r" \| SKIP (" + _NUM + r") \| PASS (" + _NUM
    + r") \]\s{0,20}$", re.MULTILINE)
_TESTTHAT_CHECK_RE = re.compile(
    r"^\[ OK: (" + _NUM + r") \| SKIP: (" + _NUM
    + r") \| WARN: " + _NUM + r" \| FAIL: (" + _NUM
    + r") \]\s{0,20}$", re.MULTILINE)
# scalatest (often under sbt's [info] prefix): the three lines
# are one block. "Total number of tests run" is succeeded +
# failed (ignored/pending/canceled never ran); an aborted suite
# hides its tests, so aborted > 0 is not a verifiable summary.
_SCALATEST_RE = re.compile(
    r"^(?:\[(?:info|error)\] )?Total number of tests run: ("
    + _NUM + r")\n"
    r"(?:\[(?:info|error)\] )?Suites: completed " + _NUM
    + r", aborted (" + _NUM + r")\n"
    r"(?:\[(?:info|error)\] )?Tests: succeeded (" + _NUM
    + r"), failed (" + _NUM + r"), canceled (" + _NUM
    + r"), ignored (" + _NUM + r"), pending (" + _NUM
    + r")\s{0,20}$", re.MULTILINE)
# vstest console (dotnet vstest / MSTest): verdict line, total,
# then indented Passed/Failed/Skipped that must add up.
_VSTEST_RE = re.compile(
    r"^Test Run (Successful|Failed)\.\n"
    r"Total tests: (" + _NUM + r")\n"
    r"\s{0,20}Passed: (" + _NUM + r")\n"
    r"(?:\s{0,20}Failed: (" + _NUM + r")\n)?"
    r"(?:\s{0,20}Skipped: (" + _NUM + r")\n)?"
    r"\s{0,20}Total time:", re.MULTILINE)
# bun test: category lines above the "Ran N tests across M
# file(s). [duration]" anchor; the categories must add up to
# the Ran total (block scan in _summary_candidates).
_BUN_RAN_RE = re.compile(
    r"^Ran (" + _NUM + r") tests? across " + _NUM
    + r" files?\. \[[^\]\n]{1,30}\]\s{0,20}$", re.MULTILINE)
_BUN_OTHER_RE = re.compile(
    r"^\s{0,20}(" + _NUM + r") (pass|skip|todo|fail)\s{0,20}$")
_BUN_NOISE_RE = re.compile(
    r"^\s{0,20}(?:[0-9]{1,12} snapshots?, )?"
    r"[0-9]{1,12} expect\(\) calls\s{0,20}$")
# junit-platform console launcher: bracketed tally block.
# found == skipped + successful + failed + aborted, and
# started == successful + failed + aborted when printed.
_JUNIT_LINE_RE = re.compile(
    r"^\[\s{0,20}(" + _NUM + r") (tests|containers) "
    r"(found|skipped|started|aborted|successful|failed)"
    r"\s{0,20}\]\s{0,20}$")
# pest (PHP): jest-shaped category list, but the parenthetical
# is an assertion count, not a total — it used to credit via
# the loose jest parse under the wrong runner name.
_PEST_RE = re.compile(
    r"^\s{0,20}Tests:\s+(.{1,300}?)\s+\(" + _NUM
    + r" assertions?\)\s{0,20}$", re.MULTILINE)
# gtest: the ran total must equal passed+failed+skipped;
# DISABLED tests never ran and land in the skipped bucket
# (block scan in _summary_candidates).
_GTEST_RAN_RE = re.compile(
    r"^\[==========\] (" + _NUM + r") tests? from " + _NUM
    + r" test suites? ran\. \([0-9.]{1,20} (?:ms|s) total\)"
    r"\s{0,20}$", re.MULTILINE)
_GTEST_CAT_RE = re.compile(
    r"^\[\s{0,20}(PASSED|FAILED|SKIPPED)\s{0,20}\] (" + _NUM
    + r") tests?(?:\.|, listed below:)\s{0,20}$")
_GTEST_DISABLED_RE = re.compile(
    r"^\s{0,20}YOU HAVE (" + _NUM + r") DISABLED TESTS?\s{0,20}$",
    re.MULTILINE)
# catch2: the test-cases line (assertions line anchors it), or
# the all-passed line naming its test-case count.
_CATCH2_RE = re.compile(
    r"^test cases:\s{0,20}(" + _NUM + r")\s*\|\s*(" + _NUM
    + r") passed(?:\s*\|\s*(" + _NUM + r") failed)?"
    r"(?:\s*\|\s*(" + _NUM + r") skipped)?\s{0,20}\n"
    r"assertions:\s{0,20}" + _NUM + r"\s*\|[^\n]{1,200}$",
    re.MULTILINE)
_CATCH2_OK_RE = re.compile(
    r"^All tests passed \(" + _NUM + r" assertions? in ("
    + _NUM + r") test cases?\)\s{0,20}$", re.MULTILINE)
# doctest (C++): explicit skipped, status must agree.
_DOCTEST_RE = re.compile(
    r"^\[doctest\] test cases: (" + _NUM + r") \| (" + _NUM
    + r") passed \| (" + _NUM + r") failed \| (" + _NUM
    + r") skipped\s{0,20}\n"
    r"\[doctest\] assertions: [^\n]{1,200}\n"
    r"\[doctest\] Status: (SUCCESS!|FAILURE!)\s{0,20}$",
    re.MULTILINE)
# cucumber / behat: scenarios are the counted unit; the steps
# line below must account for itself too (block validation in
# _summary_candidates).
_CUCUMBER_RE = re.compile(
    r"^(" + _NUM + r") scenarios? \(([^)\n]{1,300})\)\s{0,20}\n"
    r"(" + _NUM + r") steps? \(([^)\n]{1,300})\)", re.MULTILINE)
# busted (Lua): successes/failures/errors/pending, one line.
_BUSTED_RE = re.compile(
    r"^(" + _NUM + r") success(?:es)? / (" + _NUM
    + r") failures? / (" + _NUM + r") errors? / (" + _NUM
    + r") pending : [0-9.]{1,20} seconds?\s{0,20}$", re.MULTILINE)
# testng console summary: parts must add up to the run total.
_TESTNG_RE = re.compile(
    r"^Total tests run: (" + _NUM + r"), Passes: (" + _NUM
    + r"), Failures: (" + _NUM + r"), Skips: (" + _NUM
    + r")\s{0,20}$", re.MULTILINE)
# jasmine: specs = passed + failures + pending.
_JASMINE_RE = re.compile(
    r"^(" + _NUM + r") specs?, (" + _NUM + r") failures?"
    r"(?:, (" + _NUM + r") pending specs?)?\s{0,20}$",
    re.MULTILINE)
# robot framework overall line: parts must add up to the total.
_ROBOT_RE = re.compile(
    r"^(" + _NUM + r") tests?, (" + _NUM + r") passed, ("
    + _NUM + r") failed(?:, (" + _NUM + r") skipped)?\s{0,20}$",
    re.MULTILINE)
# meson test summary block: every label, in order; expected
# fail never proved the behaviour (skipped), unexpected pass
# did (passed), timeout is a failure.
_MESON_RE = re.compile(
    r"^Ok:\s{0,40}(" + _NUM + r")\s{0,20}\n"
    r"Expected Fail:\s{0,40}(" + _NUM + r")\s{0,20}\n"
    r"Fail:\s{0,40}(" + _NUM + r")\s{0,20}\n"
    r"Unexpected Pass:\s{0,40}(" + _NUM + r")\s{0,20}\n"
    r"Skipped:\s{0,40}(" + _NUM + r")\s{0,20}\n"
    r"Timeout:\s{0,40}(" + _NUM + r")\s{0,20}$", re.MULTILINE)
# autotools test-suite summary: TOTAL must account for every
# category line.
_AUTOTOOLS_RE = re.compile(
    r"^# TOTAL: (" + _NUM + r")\n# PASS:\s{0,20}(" + _NUM
    + r")\n# SKIP:\s{0,20}(" + _NUM + r")\n# XFAIL:\s{0,20}("
    + _NUM + r")\n# FAIL:\s{0,20}(" + _NUM
    + r")\n# XPASS:\s{0,20}(" + _NUM + r")\n# ERROR:\s{0,20}("
    + _NUM + r")\s{0,20}$", re.MULTILINE)
# ginkgo: explicit categories; a preceding "Ran X of Y Specs"
# line accounts for focused-away specs (Y - sum) as skipped.
_GINKGO_RE = re.compile(
    r"(?:^Ran " + _NUM + r" of (" + _NUM
    + r") Specs in [^\n]{1,100}\n)?"
    r"^(SUCCESS!|FAIL!) -- (" + _NUM + r") Passed \| ("
    + _NUM + r") Failed \| (" + _NUM + r") Pending \| ("
    + _NUM + r") Skipped\s{0,20}$", re.MULTILINE)
# twisted trial: the Ran total must account for every
# name=value in the verdict line.
_TRIAL_RE = re.compile(
    r"^Ran (" + _NUM + r") tests? in [0-9.]{1,20}s\s{0,20}\n"
    r"\s{0,20}\n(PASSED|FAILED) \(([^)\n]{1,300})\)\s{0,20}$",
    re.MULTILINE)
# behave: features/scenarios/steps lines are one block; the
# scenario line is the counted unit. Undefined steps fail their
# scenario in a real run, so undefined with no failed scenario
# is a dry run (or a lie), not a summary.
_BEHAVE_RE = re.compile(
    r"^" + _NUM + r" features? passed, (" + _NUM
    + r") failed, " + _NUM + r" skipped\n"
    r"(" + _NUM + r") scenarios? passed, (" + _NUM
    + r") failed, (" + _NUM + r") skipped\n"
    r"" + _NUM + r" steps? passed, " + _NUM + r" failed, "
    + _NUM + r" skipped, (" + _NUM + r") undefined"
    r"\s{0,20}$", re.MULTILINE)
# forge (Foundry): the aggregate line only; per-suite
# "Suite result:" lines are partial by construction.
_FORGE_RE = re.compile(
    r"^Ran " + _NUM + r" test suites? in [^:\n]{1,80}: ("
    + _NUM + r") tests passed, (" + _NUM + r") failed, ("
    + _NUM + r") skipped \((" + _NUM + r") total tests\)"
    r"\s{0,20}$", re.MULTILINE)
# ctest: "67% tests passed, 1 tests failed out of 3" counts a
# SKIP_RETURN_CODE skip as passed and excludes DISABLED tests
# from the total; the "did not run" list below is what moves
# them to the skipped bucket (block scan in
# _summary_candidates). The -N listing ("Total Tests: N") and
# an all-disabled run print no summary line at all.
_CTEST_RE = re.compile(
    r"^(" + _NUM + r")% tests passed, (" + _NUM
    + r") tests failed out of (" + _NUM + r")\s{0,20}$",
    re.MULTILINE)
_CTEST_NOT_RUN_RE = re.compile(
    r"^[ \t]{0,20}(" + _NUM + r") - [^\n]{1,300} "
    r"\((Skipped|Disabled)\)\s{0,20}$")
_CTEST_FAILED_RE = re.compile(
    r"^[ \t]{0,20}(" + _NUM + r") - [^\n]{1,300} "
    r"\([^)\n]{1,40}\)\s{0,20}$")
# go test -v: top-level === RUN / --- PASS|FAIL|SKIP pairs,
# a PASS/FAIL verdict, and the package line (block scan in
# _summary_candidates). The count-free `ok pkg` form of a
# plain `go test` stays unaccountable.
_GO_RUN_RE = re.compile(
    r"^=== (?:RUN|FUZZ)\s{1,20}([A-Za-z0-9_]{1,200})\s{0,20}$")
_GO_RESULT_RE = re.compile(
    r"^--- (PASS|FAIL|SKIP): ([A-Za-z0-9_]{1,200}) "
    r"\([0-9.]{1,20}s\)\s{0,20}$")
_GO_PKG_RE = re.compile(
    r"^(ok|FAIL)[ \t]+\S{1,300}[ \t]+"
    r"(?:[0-9.]{1,20}s|\(cached\))\s{0,20}$")
# gotestsum: "DONE 101 tests[, 3 skipped][, 2 failures][, 1 error]
# in 0.103s" — the total includes skipped/failed; errors are
# package build errors, counted as failures so a build break
# cannot hide inside the passed remainder.
_GOTESTSUM_RE = re.compile(
    r"^DONE (" + _NUM + r") tests?"
    r"(?:, (" + _NUM + r") skipped)?"
    r"(?:, (" + _NUM + r") failures?)?"
    r"(?:, (" + _NUM + r") errors?)?"
    r" in [0-9.]{1,20}s\s{0,20}$", re.MULTILINE)
# bazel test: "Executed 91 out of 143 tests: 142 tests pass
# and 1 fails locally." The executed count is the uncached
# subset; pass + fail must account for every test in the
# stated total (cached passes are bazel's own verdict on
# unchanged inputs). A target is the counted unit.
_BAZEL_RE = re.compile(
    r"^Executed (" + _NUM + r") out of (" + _NUM + r") tests?: "
    r"(?:(" + _NUM + r") tests? pass(?:es)?"
    r"(?: and (" + _NUM + r") fails? (?:locally|remotely))?"
    r"|(" + _NUM + r") fails? (?:locally|remotely))\."
    r"\s{0,20}$", re.MULTILINE)


# Erase/cursor/alternate-screen sequences: a summary printed
# and then erased (ESC[2K after it, cursor-up + overwrite,
# ESC[2J, or printed inside the alternate screen and exited)
# is not the visible final summary, exactly like the CR
# overwrite below. Converting CSI to a line break (the old
# rule) kept the erased summary as its own line and credited
# it. When such a sequence is present the stream is judged
# as the final screen instead.
_SCREEN_TRIGGER_RE = re.compile(
    r"(?:\x1b\[|\u009b)[0-9;?<>!=]*[ -/]*"
    r"[ABDEFGHIJKLMPSTXYZ@`abdeflhsu^]"
    r"|\x1b(?:[cMDE78]|#8)|[\x08\u0084\u0085\u008d]")
_SCREEN_TOKEN_RE = re.compile(
    r"(?:\x1b\[|\u009b)([0-9;?<>!=]*)([ -/]*)([@-~])"
    r"|\x1b([ -/]*)([0-~])"
    r"|([\r\n\x08\t\u0084\u0085\u008d])"
    r"|([^\x1b\u009b\r\n\x08\t\u0084\u0085\u008d]+)")


def _summary_screen_text(text: str) -> str:
    """Final-screen text of a stream carrying erase/cursor
    sequences (already string-payload/conceal stripped).
    Rows are sparse and cursor excursions are capped, so a
    hostile ESC[999999999B cannot materialize blank lines;
    a gap wider than one row becomes a sentinel line that
    breaks multi-line summary blocks, as the blank screen
    would."""
    rows: dict = {}
    row = col = 0
    saved_cursor = (0, 0)
    alt_saved = None
    # A cursor move must never join fragments into a summary
    # ("999 ESC[1A passed in 0.1s" is not a visible summary
    # line; the old CSI-as-line-break rule never joined
    # across it). The next write after a move carries a
    # sentinel cell that breaks the line, unless a full
    # erase or a fresh line intervenes -- the redraw shapes
    # (cursor-up, erase, print the real summary) stay clean.
    pending_break = False
    last_char = " "

    def write(run):
        nonlocal col, pending_break, last_char
        if run:
            last_char = run[-1]
        if pending_break:
            pending_break = False
            # Only a row already carrying text can be joined
            # into a fake summary; writing on a blank row
            # (alternate-screen exit, fresh redraw) is clean.
            if any(cell != " "
                   for cell in rows.get(row, ())):
                write("\x00")
        cells = rows.setdefault(row, [])
        if col > len(cells):
            # Cap padding: a summary after a huge cursor jump
            # is indented past every anchored pattern either
            # way, without allocating the whole gap.
            cells.extend(" " * min(col - len(cells), 8192))
            col = len(cells)
        cells[col:col + len(run)] = list(run)
        col += len(run)

    def param(parts, index, default):
        if index >= len(parts) or not parts[index].isdigit():
            return default
        return min(int(parts[index][:9]), 1000000)

    for match in _SCREEN_TOKEN_RE.finditer(text):
        run = match.group(7)
        if run is not None:
            write(run)
            continue
        control = match.group(6)
        if control is not None:
            if control == "\n":
                row += 1
                col = 0
                pending_break = False
            elif control == "\r":
                col = 0
                pending_break = False
            elif control == "\x08":
                col = max(0, col - 1)
                pending_break = True
            elif control == "\u0085":  # NEL: next line
                row += 1
                col = 0
                pending_break = False
            elif control == "\u0084":  # IND: index down
                row += 1
                pending_break = True
            elif control == "\u008d":  # RI: reverse index
                row = max(0, row - 1)
                pending_break = True
            else:  # tab
                col = min((col // 8 + 1) * 8, 1000000)
            continue
        if match.group(5) is not None:
            final = match.group(5)
            if final == "c":  # full reset
                rows, row, col, alt_saved = {}, 0, 0, None
            elif final == "M":
                row = max(0, row - 1)
                pending_break = True
            elif final == "D":
                row += 1
                pending_break = True
            elif final == "E":
                row += 1
                col = 0
                pending_break = True
            elif final == "7":
                saved_cursor = (row, col)
            elif final == "8" and match.group(4) == "#":
                # DECALN: fill the screen with E, cursor home;
                # whatever summary was up is gone.
                rows = {0: ["E"] * 80}
                row = col = 0
                pending_break = True
            elif final == "8":
                row, col = saved_cursor
                pending_break = True
            else:
                write("\x00")
            continue
        params, final = match.group(1), match.group(3)
        private = params.startswith("?")
        parts = params.lstrip("?").split(";") if params else []
        n = param(parts, 0, 1)
        if final in ("h", "l") and private:
            modes = [param(parts, i, 0) for i in range(len(parts))]
            if any(m in (47, 1047, 1049) for m in modes):
                if final == "h" and alt_saved is None:
                    alt_saved = (rows, row, col)
                    rows, row, col = {}, 0, 0
                    pending_break = True
                elif final == "l" and alt_saved is not None:
                    rows, row, col = alt_saved
                    alt_saved = None
                    pending_break = True
            if 1048 in modes:
                if final == "h":
                    saved_cursor = (row, col)
                else:
                    row, col = saved_cursor
                    pending_break = True
            continue
        if final == "A":
            row = max(0, row - n)
            pending_break = True
        elif final in ("B", "e"):
            row += n
            pending_break = True
        elif final in ("C", "a"):
            col = min(col + n, 1000000)
            pending_break = True
        elif final == "D":
            col = max(0, col - n)
            pending_break = True
        elif final == "E":
            row += n
            col = 0
            pending_break = True
        elif final == "F":
            row = max(0, row - n)
            col = 0
            pending_break = True
        elif final in ("G", "`"):
            col = max(0, n - 1)
            pending_break = True
        elif final in ("H", "f"):
            row = max(0, n - 1)
            col = max(0, param(parts, 1, 1) - 1)
            pending_break = True
        elif final == "d":
            row = max(0, n - 1)
            pending_break = True
        elif final == "K":
            pending_break = False
            cells = rows.setdefault(row, [])
            mode = param(parts, 0, 0)
            if mode == 0:
                del cells[col:]
            elif mode == 1:
                cells[:col + 1] = [" "] * min(col + 1,
                                              len(cells))
            elif mode == 2:
                cells.clear()
        elif final == "J":
            pending_break = False
            mode = param(parts, 0, 0)
            if mode == 0:
                cells = rows.setdefault(row, [])
                del cells[col:]
                rows = {r: c for r, c in rows.items()
                        if r <= row}
            elif mode == 1:
                cells = rows.setdefault(row, [])
                cells[:col + 1] = [" "] * min(col + 1,
                                              len(cells))
                rows = {r: c for r, c in rows.items()
                        if r >= row}
            elif mode in (2, 3):
                rows = {}
        elif final == "X":  # erase characters
            cells = rows.setdefault(row, [])
            for i in range(col, min(col + n, len(cells))):
                cells[i] = " "
        elif final == "P":  # delete characters
            cells = rows.setdefault(row, [])
            del cells[col:col + n]
        elif final == "@":  # insert blank characters
            cells = rows.setdefault(row, [])
            cells[col:col] = [" "] * min(n, 8192)
        elif final == "L":  # insert lines at cursor row
            pending_break = True
            rows = {(r + n if r >= row else r): c
                    for r, c in rows.items()}
        elif final == "M":  # delete lines at cursor row
            pending_break = True
            rows = {(r - n if r >= row + n else r): c
                    for r, c in rows.items()
                    if r < row or r >= row + n}
        elif final in ("S", "T", "^"):  # scroll: content off
            rows = {}
            row = col = 0
            pending_break = True
        elif final == "I":  # cursor forward tab stops
            col = min((col // 8 + n) * 8, 1000000)
            pending_break = True
        elif final == "Z":  # cursor backward tab stops
            col = max(0, ((col - 1) // 8 - (n - 1)) * 8) \
                if col else 0
            pending_break = True
        elif final == "b":  # repeat preceding character
            write(last_char * min(n, 8192))
        elif final == "s" and not private \
                and not params[:1] in ("<", ">", "=", "!"):
            saved_cursor = (row, col)
        elif final == "u" and not private \
                and not params[:1] in ("<", ">", "=", "!"):
            # Plain CSI u restores the cursor; the kitty
            # keyboard spellings (CSI >1u, CSI =1u) do not.
            row, col = saved_cursor
            pending_break = True
        elif final in ("h", "l", "m", "r"):
            pass  # mode/SGR/scroll-region: no text change
        else:
            write("\x00")
    lines, previous = [], None
    for index in sorted(rows):
        if previous is not None and index > previous + 1:
            lines.append("\x00")
        lines.append("".join(rows[index]).rstrip(" "))
        previous = index
    return "\n".join(lines)


def _summary_candidates(text: str) -> list:
    """[(end_position, counts)] for every runner summary in ONE
    stream, ANSI/CR-normalized. The caller picks the LAST by
    position, whatever format it is."""
    if "\ufeff" in text:
        # A UTF-8 BOM (Windows runners, PowerShell redirection)
        # is zero-width encoding noise, not output: glued to the
        # summary line it hid the counts from every anchored
        # pattern and failed real bounds.
        text = text.replace("\ufeff", "")
    if "\x1b" in text or "\x08" in text or any(
            ch in text for ch in
            "\u0084\u0085\u008d\u0090\u0098\u009b\u009d\u009e\u009f"):
        # Colour (SGR) is zero-width and ANSI string payloads
        # (OSC titles/hyperlink targets, DCS/APC) and SGR-concealed
        # spans are not visible text, so they go (_visible_stream_
        # text). Erase/cursor CSI changes what is visible: it
        # becomes a line break, never a join, so
        # "999\x1b[2K passed in 0.1s" (visible: "passed in 0.1s")
        # cannot credit 999 tests — the same rule contains
        # searches already applied.
        visible = _visible_stream_text(text)
        if _SCREEN_TRIGGER_RE.search(visible):
            text = _summary_screen_text(visible)
        else:
            text = _CSI_RE.sub("\n", visible)
    if "\r" in text:
        # A lone CR returns the cursor to column 0: what follows
        # overwrites what came before on that line. Splitting on
        # it (the old _lf behaviour) kept the overwritten segment
        # as its own line, so "999 passed in 0.1s\rDone.    "
        # (visible: "Done.") credited 999 invisible tests — the
        # erase-sequence hole in CR form. Keep only the final
        # segment of each line; a trailing CR overwrites nothing
        # yet, so the last non-empty segment is what is visible.
        # CRLF is a line ending, not an overwrite.
        lines = []
        for line in text.replace("\r\n", "\n").split("\n"):
            if "\r" in line:
                segments = line.split("\r")
                line = next((s for s in reversed(segments) if s),
                            "")
            lines.append(line)
        text = "\n".join(lines)
    text = _lf(text)
    candidates = []

    def _add(found):
        if found is not None:
            candidates.append(found)

    # jest: "Tests:       1 failed, 2 skipped, 5 passed, 8 total"
    # The whole category list must be jest's own words, each at
    # most once, ending in the total its parts add up to: a
    # loose scan credited "5 passed, 5 total, 999 total" (the
    # second total ignored) and "5 passed, 999 banana, 5 total"
    # (the unknown category ignored) as clean summaries.
    def _category_list(body, words, separator):
        parts = {}
        for chunk in body.split(separator):
            m = re.fullmatch(r"\s{0,20}(" + _NUM + r") ([a-z]+)"
                             r"\s{0,20}", chunk)
            if m is None or m.group(2) not in words \
                    or m.group(2) in parts:
                return None
            parts[m.group(2)] = int(m.group(1))
        return parts

    def _jest(match):
        parts = _category_list(
            match.group(1),
            {"failed", "skipped", "todo", "passed", "total"}, ",")
        if parts is None or "total" not in parts \
                or len(parts) < 2:
            return None
        total = parts.pop("total")
        if total != sum(parts.values()):
            return None
        return _counts_dict(
            "jest", parts.get("passed", 0), parts.get("failed", 0),
            parts.get("skipped", 0) + parts.get("todo", 0))
    _add(_last_valid(_JEST_RE, text, _jest, needle="Tests:"))

    # pest: "Tests:    1 failed, 2 skipped, 5 passed
    # (10 assertions)" — same category discipline, assertions
    # parenthetical instead of a total.
    def _pest(match):
        parts = _category_list(
            match.group(1),
            {"failed", "skipped", "todo", "passed", "warning"},
            ",")
        if parts is None or not (
                set(parts) & {"passed", "failed", "skipped",
                              "todo"}):
            return None
        return _counts_dict(
            "pest", parts.get("passed", 0), parts.get("failed", 0),
            parts.get("skipped", 0) + parts.get("todo", 0))
    _add(_last_valid(_PEST_RE, text, _pest, needle="Tests:"))

    # vitest: "Tests  5 passed | 2 skipped (7)" — same strict
    # category list, parenthetical total must add up.
    def _vitest(match):
        parts = _category_list(
            match.group(1),
            {"failed", "skipped", "todo", "passed"}, "|")
        if parts is None or not parts \
                or int(match.group(2)) != sum(parts.values()):
            return None
        return _counts_dict(
            "vitest", parts.get("passed", 0),
            parts.get("failed", 0),
            parts.get("skipped", 0) + parts.get("todo", 0))
    _add(_last_valid(_VITEST_RE, text, _vitest, needle="Tests"))

    # dotnet: parts must add up to the stated Total, same rule as
    # jest/vitest.
    def _dotnet(match):
        failed, passed, skipped, total = (
            int(match.group(i)) for i in (1, 2, 3, 4))
        if passed + failed + skipped == total:
            return _counts_dict("dotnet", passed, failed, skipped)
        return None
    _add(_last_valid(_DOTNET_RE, text, _dotnet, needle="Total:"))

    # phpunit summary line; the OK form is handled below. Errors
    # and failures are failures; skipped/incomplete never proved
    # the behaviour. Risky tests ran without assertions: skipped.
    def _phpunit(match):
        total = int(match.group(1))
        failed = skipped = 0
        parts = re.findall(
            r", ((?:PHPUnit )?[A-Za-z]+): (" + _NUM + r")",
            match.group(2))
        if len({name for name, _c in parts}) != len(parts):
            return None  # a category printed twice is not phpunit
        for name, count in parts:
            if name in ("Failures", "Errors"):
                failed += int(count)
            elif name in ("Skipped", "Incomplete", "Risky"):
                skipped += int(count)
            elif name not in ("Warnings", "Deprecations",
                              "PHPUnit Deprecations", "Notices"):
                # A category phpunit never prints ("Whatever:
                # 999") is not its summary; ignoring it credited
                # the stated total as passed.
                return None
        if failed + skipped <= total:
            return _counts_dict("phpunit", total - failed - skipped,
                                failed, skipped)
        return None
    _add(_last_valid(_PHPUNIT_SUMMARY_RE, text, _phpunit,
                     needle="Assertions:"))
    _add(_last_valid(
        _PHPUNIT_OK_RE, text,
        lambda m: _counts_dict(
            "phpunit",
            int(_PHPUNIT_OK_COUNT_RE.match(m.group(0)).group(1)),
            0, 0), needle="OK ("))
    _add(_last_valid(
        re.compile(r"^No tests executed!", re.MULTILINE), text,
        lambda m: _counts_dict("phpunit", 0, 0, 0),
        needle="No tests executed!"))

    # rspec: passed is what is left of the examples.
    def _rspec(match):
        total, failed = int(match.group(1)), int(match.group(2))
        skipped = int(match.group(3) or 0)
        if failed + skipped <= total:
            return _counts_dict("rspec", total - failed - skipped,
                                failed, skipped)
        return None
    _add(_last_valid(_RSPEC_RE, text, _rspec, needle="example"))

    # node --test (TAP and spec reporters): the totals block
    # must account for every test — pass + fail + cancelled +
    # skipped + todo == tests — and print pass and fail. A
    # repeated category is not node's block.
    def _node(match):
        total = int(match.group(1))
        parts = {}
        for name, count in re.findall(
                r"^(?:#|ℹ) (suites|pass|fail|cancelled|skipped|"
                r"todo) (" + _NUM + r")$", match.group(2),
                re.MULTILINE):
            if name in parts:
                return None
            parts[name] = int(count)
        if "pass" not in parts or "fail" not in parts:
            return None
        accounted = sum(parts.get(k, 0) for k in
                        ("pass", "fail", "cancelled", "skipped",
                         "todo"))
        if accounted != total:
            return None
        return _counts_dict(
            "node", parts["pass"],
            parts["fail"] + parts.get("cancelled", 0),
            parts.get("skipped", 0) + parts.get("todo", 0))
    _add(_last_valid(_NODE_RE, text, _node,
                     needle=("# tests ", "ℹ tests ")))

    # TAP: the plan must account for every top-level test line
    # in its block, numbering (when printed) must be sequential,
    # and a Bail out! voids the block. Only the last few plan
    # anchors are examined — the last valid block wins, and a
    # flood of plan-shaped lines must not turn the scan
    # quadratic. Node's TAP totals block sits after its plan,
    # so node still wins there by position.
    if "1.." in text and ("ok" in text or "SKIP" in text
                          or "skip" in text):
        lines = text.split("\n")
        starts, pos = [], 0
        for line in lines:
            starts.append(pos)
            pos += len(line) + 1
        plans = [i for i, line in enumerate(lines)
                 if _TAP_PLAN_RE.match(line)]
        if len(plans) <= 4096:
            def _tap_block(plan_idx, step):
                plan = _TAP_PLAN_RE.match(lines[plan_idx])
                want = int(plan.group(1))
                if want == 0:
                    # "1..0 # SKIP reason": the whole file
                    # skipped; no count was ever stated.
                    if plan.group(2):
                        return (starts[plan_idx]
                                + len(lines[plan_idx]),
                                _counts_dict("tap", 0, 0, 0))
                    return None
                passed = failed = skipped = seen = 0
                numbered = []
                end = starts[plan_idx] + len(lines[plan_idx])
                idx = plan_idx + step
                while 0 <= idx < len(lines):
                    line = lines[idx]
                    if line.startswith("Bail out!"):
                        return None
                    if _TAP_PLAN_RE.match(line):
                        break  # next file's plan ends this block
                    match = _TAP_TEST_RE.match(line)
                    if match:
                        seen += 1
                        if seen > want:
                            return None
                        if match.group(2):
                            numbered.append(int(match.group(2)))
                        directive = _TAP_DIRECTIVE_RE.search(line)
                        word = directive.group(1).lower() \
                            if directive else None
                        if word == "skip" or (match.group(1)
                                              and word == "todo"):
                            skipped += 1
                        elif match.group(1):
                            failed += 1
                        else:
                            passed += 1
                        if step > 0:
                            end = starts[idx] + len(line)
                    elif line.strip() and not line[0].isspace() \
                            and not line.startswith("#") \
                            and not line.startswith("TAP version"):
                        break  # ordinary output ends the block
                    idx += step
                if step < 0:
                    numbered.reverse()
                if seen != want or (numbered and numbered !=
                                    list(range(1, want + 1))):
                    return None
                return end, _counts_dict("tap", passed, failed,
                                         skipped)

            best = None
            for plan_idx in plans[-4:]:
                for step in (1, -1):
                    found = _tap_block(plan_idx, step)
                    if found and (best is None
                                  or found[0] > best[0]):
                        best = found
            if best is not None:
                candidates.append(best)

    # deno: the verdict word must agree with the failed count
    # (FAILED with 0 failed means uncaught errors outside tests;
    # crediting its passed count would hide them).
    def _deno(match):
        passed, failed = int(match.group(2)), int(match.group(3))
        if (match.group(1) == "ok") != (failed == 0):
            return None
        # Filtered-out tests did not run: skipped bucket, like
        # nextest, so a --filter shard cannot claim the suite.
        return _counts_dict("deno", passed, failed,
                            int(match.group(4) or 0)
                            + int(match.group(5) or 0))
    _add(_last_valid(_DENO_RE, text, _deno,
                     needle=(" passed | ", " passed (")))

    # maven surefire: passed is what is left of the run.
    def _surefire(match):
        total, failures, errors, skipped = (
            int(match.group(i)) for i in (1, 2, 3, 4))
        flakes = int(match.group(5) or match.group(6) or 0)
        if failures + errors + skipped <= total \
                and flakes <= total:
            return _counts_dict("surefire",
                                total - failures - errors - skipped,
                                failures + errors, skipped)
        return None
    _add(_last_valid(_SUREFIRE_RE, text, _surefire,
                     needle="Tests run: "))

    # cargo-nextest: passed + failed must be the tests run.
    def _nextest(match):
        run, passed = int(match.group(1)), int(match.group(2))
        failed = int(match.group(3) or 0)
        if passed + failed == run:
            return _counts_dict("nextest", passed, failed,
                                int(match.group(4)))
        return None
    _add(_last_valid(_NEXTEST_RE, text, _nextest,
                     needle=(" tests run: ", " test run: ")))

    # playwright: anchor on the last "N passed (duration)" line
    # and collect the failed/flaky/skipped/did-not-run lines of
    # ITS block — bounded window above the anchor, stopping at
    # an earlier passed line so a previous suite's failures are
    # not glued onto this one. Suffix windows keep a flood of
    # passed-shaped lines from stalling the scan.
    if " passed (" in text:
        for offset, window in _suffix_windows(text):
            anchors = list(_PLAYWRIGHT_PASSED_RE.finditer(window))
            if not anchors:
                continue
            anchor = anchors[-1]
            lo = max(0, anchor.start() - 20000)
            block = window[lo:anchor.start()]
            earlier = list(_PLAYWRIGHT_PASSED_RE.finditer(block))
            if earlier:
                block = block[earlier[-1].end():]
            # The summary block is contiguous: category lines
            # and their indented per-test detail lines, nothing
            # else. A "999 flaky" line a test printed during the
            # run, with ordinary log lines between it and the
            # real "1 passed" anchor, used to glue onto the
            # summary and credit 1000 passed tests. Walk up from
            # the anchor and stop at the first line that is
            # neither a category line nor an indented detail.
            other = {}
            duplicate = False
            for line in reversed(block.split("\n")):
                if not line.strip():
                    continue
                m = _PLAYWRIGHT_OTHER_RE.match(line)
                if m:
                    # A category printed twice in one block is
                    # not playwright's summary: taking the line
                    # closest to the anchor let a stray
                    # "0 skipped" / "0 failed" printed between
                    # the real category line and the anchor
                    # hide the real count.
                    if m.group(2) in other:
                        duplicate = True
                        break
                    other[m.group(2)] = int(m.group(1))
                elif line.startswith("    "):
                    continue  # per-test detail under a category
                else:
                    break
            if duplicate:
                break
            candidates.append((offset + anchor.end(), _counts_dict(
                "playwright",
                int(anchor.group(1)) + other.get("flaky", 0),
                other.get("failed", 0),
                other.get("skipped", 0)
                + other.get("did not run", 0))))
            break

    # exunit: passed is what is left of doctests+properties+
    # tests; invalid counts as failed, skipped/excluded as
    # skipped. A repeated category is not exunit's line.
    def _exunit(match):
        total = sum(int(match.group(i) or 0) for i in (1, 2, 3))
        failed = int(match.group(4))
        skipped = 0
        seen = set()
        for count, word in re.findall(
                r", (" + _NUM + r") (invalid|skipped|excluded)",
                match.group(5)):
            if word in seen:
                return None
            seen.add(word)
            if word == "invalid":
                failed += int(count)
            else:
                skipped += int(count)
        if failed + skipped <= total:
            return _counts_dict("exunit", total - failed - skipped,
                                failed, skipped)
        return None
    _add(_last_valid(_EXUNIT_RE, text, _exunit,
                     needle=(" failure", " failures")))

    def _minitest(match):
        total, failed, errors, skipped = (
            int(match.group(i)) for i in (1, 2, 3, 4))
        failed += errors
        if failed + skipped <= total:
            return _counts_dict("minitest",
                                total - failed - skipped,
                                failed, skipped)
        return None
    _add(_last_valid(_MINITEST_RE, text, _minitest,
                     needle=" assertions, "))

    def _crystal(match):
        total, failures, errors, pending = (
            int(match.group(i)) for i in (1, 2, 3, 4))
        failed = failures + errors
        if failed + pending <= total:
            return _counts_dict("crystal",
                                total - failed - pending,
                                failed, pending)
        return None
    _add(_last_valid(_CRYSTAL_RE, text, _crystal,
                     needle=" pending"))

    def _flutter(match):
        passed = int(match.group(1))
        skipped = int(match.group(2) or 0)
        failed = int(match.group(3) or 0)
        verdict = match.group(4)
        if verdict == "All tests passed!" and failed:
            return None
        if verdict == "Some tests failed." and not failed:
            return None
        if verdict == "No tests ran." and (passed or failed):
            return None
        return _counts_dict("flutter", passed, failed, skipped)
    _add(_last_valid(_FLUTTER_RE, text, _flutter,
                     needle=("All tests passed!",
                             "Some tests failed.",
                             "No tests ran.")))

    _add(_last_valid(
        _TESTTHAT_RE, text,
        lambda m: _counts_dict("testthat", int(m.group(3)),
                               int(m.group(1)), int(m.group(2))),
        needle="[ FAIL "))
    _add(_last_valid(
        _TESTTHAT_CHECK_RE, text,
        lambda m: _counts_dict("testthat", int(m.group(1)),
                               int(m.group(3)), int(m.group(2))),
        needle="[ OK: "))

    def _scalatest(match):
        run, aborted = int(match.group(1)), int(match.group(2))
        succeeded, failed, canceled, ignored, pending = (
            int(match.group(i)) for i in (3, 4, 5, 6, 7))
        if aborted or succeeded + failed != run:
            return None
        return _counts_dict("scalatest", succeeded, failed,
                            canceled + ignored + pending)
    _add(_last_valid(_SCALATEST_RE, text, _scalatest,
                     needle="Total number of tests run: "))

    def _vstest(match):
        total, passed = int(match.group(2)), int(match.group(3))
        failed = int(match.group(4) or 0)
        skipped = int(match.group(5) or 0)
        if passed + failed + skipped != total:
            return None
        if (match.group(1) == "Successful") != (failed == 0):
            return None
        return _counts_dict("vstest", passed, failed, skipped)
    _add(_last_valid(_VSTEST_RE, text, _vstest,
                     needle="Test Run "))

    # bun: anchor on the last "Ran N tests across M file(s)"
    # line and walk up its contiguous category block (pass /
    # skip / todo / fail, plus the expect()/snapshots noise
    # line). Categories must add up to the Ran total and print
    # pass and fail; a stray "999 pass" above unrelated log
    # lines is not part of the block.
    if " tests across " in text or " test across " in text:
        for offset, window in _suffix_windows(text):
            anchors = list(_BUN_RAN_RE.finditer(window))
            if not anchors:
                continue
            anchor = anchors[-1]
            block = window[max(0, anchor.start() - 20000):
                           anchor.start()]
            parts = {}
            duplicate = False
            for line in reversed(block.split("\n")):
                if not line.strip():
                    continue
                m = _BUN_OTHER_RE.match(line)
                if m:
                    if m.group(2) in parts:
                        # One line per category in bun's block;
                        # a repeat is not its summary.
                        duplicate = True
                        break
                    parts[m.group(2)] = int(m.group(1))
                elif _BUN_NOISE_RE.match(line):
                    continue
                else:
                    break
            if not duplicate and "pass" in parts \
                    and "fail" in parts and \
                    sum(parts.values()) == int(anchor.group(1)):
                candidates.append((offset + anchor.end(),
                                   _counts_dict(
                                       "bun", parts["pass"],
                                       parts["fail"],
                                       parts.get("skip", 0)
                                       + parts.get("todo", 0))))
            break

    # junit-platform console: contiguous bracketed tally block
    # ending at the last "tests failed" line; container lines
    # interleave and are ignored. The tally must account for
    # every test it found.
    if " tests failed" in text:
        for offset, window in _suffix_windows(text):
            lines = window.split("\n")
            ends = [i for i, line in enumerate(lines)
                    if (m := _JUNIT_LINE_RE.match(line))
                    and m.group(2) == "tests"
                    and m.group(3) == "failed"]
            if not ends:
                continue
            tally = {}
            for line in reversed(lines[:ends[-1] + 1]):
                m = _JUNIT_LINE_RE.match(line)
                if not m:
                    if line.strip():
                        break
                    continue
                if m.group(2) == "tests":
                    tally.setdefault(m.group(3),
                                     int(m.group(1)))
            if {"found", "skipped", "successful", "failed"} \
                    <= set(tally):
                aborted = tally.get("aborted", 0)
                accounted = (tally["skipped"]
                             + tally["successful"]
                             + tally["failed"] + aborted)
                started = tally.get("started")
                if accounted == tally["found"] and (
                        started is None or started
                        == tally["successful"] + tally["failed"]
                        + aborted):
                    pos = sum(len(line) + 1
                              for line in lines[:ends[-1] + 1]) - 1
                    candidates.append((offset + pos, _counts_dict(
                        "junit-platform", tally["successful"],
                        tally["failed"] + aborted,
                        tally["skipped"])))
            break

    # cargo: one "test result:" line per test binary; sum them.
    # Position is the last binary's line, so a cargo-shaped line
    # printed early by another runner's test cannot outrank that
    # runner's real, later summary. Summing is exactly what makes
    # a fake line dangerous, though: a test printing a result line
    # (--nocapture) used to be ADDED to the real binaries, so
    # 999 fake + 1 real credited 1000. Real lines are anchored,
    # carry the full measured/filtered shape, agree with their
    # ok/FAILED word, and — when the stream carries cargo's
    # "running N tests" headers — each result must consume one
    # header whose N it adds up to (passed+failed+ignored+
    # measured; filtered-out tests never ran). A result with no
    # header to consume is not a binary's summary. Headerless
    # excerpts (a captured tail) still parse, anchored shape only.
    if "test result:" in text \
            and text.count("test result:") <= 4096:
        running = [(m.start(), int(m.group(1))) for m in re.finditer(
            r"^running (" + _NUM + r") tests?\s{0,20}$", text, re.MULTILINE)]
        accepted, consumed = [], set()
        for m in re.finditer(
                r"^test result:\s*(ok|FAILED)\.\s*(" + _NUM + r") passed;"
                r"\s*(" + _NUM + r") failed;\s*(" + _NUM
                + r") ignored;\s*(" + _NUM + r") measured"
                r"(?:;\s*(" + _NUM + r") filtered out)?"
                r"(?:;\s*finished in [0-9.]{1,20}s)?\s{0,20}$",
                text, re.MULTILINE):
            passed, failed, ignored, measured = (
                int(m.group(i)) for i in (2, 3, 4, 5))
            # Filtered-out tests did not run in this invocation:
            # skipped bucket, like nextest, so a filtered shard
            # cannot claim the full suite under max_tests_skipped.
            filtered = int(m.group(6) or 0)
            if (m.group(1) == "ok") != (failed == 0):
                continue
            if running:
                # Header counts only tests that ran: filtered
                # tests are not in it (but land in skipped).
                total = passed + failed + ignored + measured
                header = next(
                    (i for i, (at, n) in enumerate(running)
                     if i not in consumed and at < m.start()
                     and n == total), None)
                if header is None:
                    continue
                consumed.add(header)
            accepted.append((m.end(), passed, failed,
                             ignored + filtered))
        if accepted:
            candidates.append((accepted[-1][0], _counts_dict(
                "cargo",
                sum(a[1] for a in accepted),
                sum(a[2] for a in accepted),
                sum(a[3] for a in accepted))))

    # unittest: "Ran 7 tests in 0.01s" then "OK (skipped=2)" /
    # "FAILED (failures=1, errors=1, skipped=2)". The verdict must
    # belong to THIS run: it must fall before the next "Ran" line,
    # so an interrupted run cannot borrow a later run's OK. Only
    # the last valid run can win; suffix windows bound the scan.
    # Anchored whole lines: an unanchored "Ran" matched mid-log
    # ("log: Ran 999 tests in 0.1s") and the verdict matched a
    # prefix ("OKAY", "FAILEDx", "OK whatever"), crediting a
    # summary unittest never printed.
    ran_re = re.compile(r"^Ran (" + _NUM + r") tests? in "
                        r"[0-9.]{1,20}s\s{0,20}$", re.MULTILINE)
    status_re = re.compile(r"^(OK|FAILED|NO TESTS RAN)"
                           r"(?: \(([^)\n]{1,200})\))?\s{0,20}$",
                           re.MULTILINE)
    for offset, window in (_suffix_windows(text)
                           if "Ran " in text else ()):
        statuses = list(status_re.finditer(window))
        if not statuses:
            continue
        starts = [m.start() for m in statuses]
        ran = list(ran_re.finditer(window))
        found = None
        for index in range(len(ran) - 1, -1, -1):
            match = ran[index]
            stop = ran[index + 1].start() if index + 1 < len(ran) \
                else len(window)
            pos = bisect.bisect_left(starts, match.end())
            if pos >= len(statuses) or statuses[pos].start() >= stop:
                continue
            status = statuses[pos]
            detail = status.group(2) or ""
            # Parse "name=value" pairs whole: a substring search
            # for failures= also matched inside "expected
            # failures=1", counting an expected failure as BOTH
            # failed and skipped — an OK run then failed the
            # bounds gate for reporting failures. A repeated
            # name keeps the larger value (conservative).
            kws = {}
            for name, value in re.findall(
                    r"([a-z ]+)=(" + _NUM + r")(?![0-9])", detail):
                name = name.strip()
                kws[name] = max(kws.get(name, 0), int(value))
            if set(kws) - {"failures", "errors", "skipped",
                           "expected failures",
                           "unexpected successes"}:
                continue  # a detail unittest never prints
            failed = (kws.get("failures", 0) + kws.get("errors", 0)
                      + kws.get("unexpected successes", 0))
            skipped = (kws.get("skipped", 0)
                       + kws.get("expected failures", 0))
            total = int(match.group(1))
            if failed + skipped > total:
                continue  # parts exceeding the run are not unittest
            # The verdict word must agree with its own detail:
            # "OK (failures=1)" / "FAILED (skipped=1)" / a NO
            # TESTS RAN after running tests is not unittest.
            verdict = status.group(1)
            if (verdict == "OK" and failed) \
                    or (verdict == "FAILED" and not failed) \
                    or (verdict == "NO TESTS RAN"
                        and (total or failed)):
                continue
            found = (offset + status.end(), _counts_dict(
                "unittest", total - failed - skipped, failed, skipped))
            break
        if found is not None:
            candidates.append(found)
            break

    # pytest: "5 passed, 2 skipped in 0.12s" (optionally wrapped
    # in ===), or "no tests ran in 0.01s".
    def _pytest(match):
        # Every category phrase at most once, the non-bucket
        # ones included: _bucket_counts already rejects a
        # repeated passed/failed/..., but "5 passed,
        # 1 deselected, 999 deselected in 0.1s" credited the
        # first deselected count and hid the second from
        # max_tests_skipped (same for subtests failed).
        phrases = [phrase.rstrip("s") if phrase in
                   ("warnings", "errors") else phrase
                   for _n, phrase in re.findall(
                       r"(" + _NUM + r") (passed|failed|skipped|"
                       r"errors?|xfailed|xpassed|warnings?|"
                       r"deselected|rerun|subtests passed|"
                       r"subtests failed)\b", match.group(1))]
        if len(set(phrases)) != len(phrases):
            return None
        bucket = _bucket_counts(
            [(int(n), w) for n, w in _COUNT_RE.findall(match.group(1))])
        if bucket is None:
            return None
        passed, failed, skipped = bucket
        sub_failed = re.search(r"(" + _NUM + r") subtests failed",
                               match.group(1))
        if sub_failed:
            failed += int(sub_failed.group(1))
        # Deselected tests were filtered out of this invocation
        # (-k/-m/--deselect): skipped bucket, like nextest's
        # filtered tests, so a filtered shard cannot claim the
        # full suite under max_tests_skipped.
        deselected = re.search(r"(" + _NUM + r") deselected",
                               match.group(1))
        if deselected:
            skipped += int(deselected.group(1))
        return _counts_dict("pytest", passed, failed, skipped)
    _add(_last_valid(
        _PYTEST_RE, text, _pytest,
        needle=("passed", "failed", "skipped", "error", "xfailed",
                "xpassed", "warning", "deselected", "rerun")))
    _add(_last_valid(
        re.compile(r"no tests ran in [0-9.]{1,20}s"), text,
        lambda m: _counts_dict("pytest", 0, 0, 0),
        needle="no tests ran"))

    # mocha: summary lines are anchored ("  5 passing (10ms)",
    # "  1 failing", "  2 pending"); "999 passing grades" in a
    # log line is not a summary. The lines form one adjacent
    # block, so categories are only combined within a few lines
    # of the latest passing/failing line: taking the last line
    # of each word from anywhere in the stream glued a stray
    # "999 pending" (or an early fake "999 passing" beside a
    # later lone "1 failing") onto a summary it never belonged
    # to. rfind from the end (C-speed) instead of regex passes
    # over a flooded stream; each candidate line is validated.
    last_line = {}
    for word, key in (("passing", "passed"), ("failing", "failed"),
                      ("pending", "skipped")):
        needle = " " + word
        pos = len(text)
        while pos > 0:
            idx = text.rfind(needle, 0, pos)
            if idx == -1:
                break
            after = idx + len(needle)
            boundary = after >= len(text) or not (
                text[after].isalnum() or text[after] == "_")
            line_start = text.rfind("\n", 0, idx) + 1
            prefix = re.fullmatch(r"\s{0,20}(" + _NUM + r")",
                                  text[line_start:idx])
            if boundary and prefix:
                last_line[key] = (int(prefix.group(1)), line_start, after)
                break
            pos = idx
    anchors = [last_line[k] for k in ("passed", "failed")
               if k in last_line]
    if anchors:
        _value, anchor_start, anchor_end = max(
            anchors, key=lambda a: a[1])
        # Rescan only the block around the anchor (bounded slice)
        # for each category's line within 3 lines of it.
        lo = max(0, anchor_start - 1000)
        block = text[lo:anchor_end + 1000]
        mocha, mocha_end = {}, anchor_end
        duplicate = False
        for m in re.finditer(
                r"^\s{0,20}(" + _NUM + r") (passing|failing|pending)\b",
                block, re.MULTILINE):
            start = lo + m.start()
            between = text[min(start, anchor_start):
                           max(start, anchor_start)]
            if between.count("\n") > 3:
                continue
            key = {"passing": "passed", "failing": "failed",
                   "pending": "skipped"}[m.group(2)]
            if key in mocha:
                # Mocha prints each category once per summary:
                # last-in-block-wins let a stray "999 passing"
                # inflate, or "0 pending" hide, the real line
                # beside it.
                duplicate = True
                break
            mocha[key] = int(m.group(1))
            mocha_end = max(mocha_end, lo + m.end())
        if not duplicate and ("passed" in mocha
                              or "failed" in mocha):
            candidates.append((mocha_end, _counts_dict(
                "mocha", mocha.get("passed", 0),
                mocha.get("failed", 0), mocha.get("skipped", 0))))

    # catch2 / doctest (C++): totals-accounted summary blocks.
    def _catch2(match):
        total, passed = int(match.group(1)), int(match.group(2))
        failed = int(match.group(3) or 0)
        skipped = int(match.group(4) or 0)
        if passed + failed + skipped == total:
            return _counts_dict("catch2", passed, failed, skipped)
        return None
    _add(_last_valid(_CATCH2_RE, text, _catch2,
                     needle="test cases:"))
    _add(_last_valid(
        _CATCH2_OK_RE, text,
        lambda m: _counts_dict("catch2", int(m.group(1)), 0, 0),
        needle="All tests passed ("))

    def _doctest(match):
        total, passed, failed, skipped = (
            int(match.group(i)) for i in (1, 2, 3, 4))
        if passed + failed + skipped != total:
            return None
        if (match.group(5) == "SUCCESS!") != (failed == 0):
            return None
        return _counts_dict("doctest", passed, failed, skipped)
    _add(_last_valid(_DOCTEST_RE, text, _doctest,
                     needle="[doctest] test cases:"))

    # cucumber / behat: scenario categories and the steps line
    # must each account for their own total; undefined and
    # pending scenarios never proved anything (skipped).
    def _cucumber(match):
        def _parts(body):
            parts = {}
            for chunk in body.split(","):
                m = re.fullmatch(
                    r"\s{0,20}(" + _NUM + r") "
                    r"(passed|failed|skipped|pending|undefined)"
                    r"\s{0,20}", chunk)
                if m is None or m.group(2) in parts:
                    return None
                parts[m.group(2)] = int(m.group(1))
            return parts
        scenarios = _parts(match.group(2))
        steps = _parts(match.group(4))
        if scenarios is None or steps is None \
                or sum(scenarios.values()) != int(match.group(1)) \
                or sum(steps.values()) != int(match.group(3)):
            return None
        return _counts_dict(
            "cucumber", scenarios.get("passed", 0),
            scenarios.get("failed", 0),
            scenarios.get("skipped", 0)
            + scenarios.get("pending", 0)
            + scenarios.get("undefined", 0))
    _add(_last_valid(_CUCUMBER_RE, text, _cucumber,
                     needle=(" scenario", " scenarios")))

    # busted: errors are failures, pending is skipped.
    _add(_last_valid(
        _BUSTED_RE, text,
        lambda m: _counts_dict(
            "busted", int(m.group(1)),
            int(m.group(2)) + int(m.group(3)), int(m.group(4))),
        needle=" pending : "))

    def _testng(match):
        total, passed, failed, skipped = (
            int(match.group(i)) for i in (1, 2, 3, 4))
        if passed + failed + skipped == total:
            return _counts_dict("testng", passed, failed, skipped)
        return None
    _add(_last_valid(_TESTNG_RE, text, _testng,
                     needle="Total tests run: "))

    def _jasmine(match):
        total, failed = int(match.group(1)), int(match.group(2))
        skipped = int(match.group(3) or 0)
        if failed + skipped <= total:
            return _counts_dict("jasmine", total - failed - skipped,
                                failed, skipped)
        return None
    _add(_last_valid(_JASMINE_RE, text, _jasmine, needle=" spec"))

    def _robot(match):
        total, passed, failed = (
            int(match.group(i)) for i in (1, 2, 3))
        skipped = int(match.group(4) or 0)
        if passed + failed + skipped == total:
            return _counts_dict("robot", passed, failed, skipped)
        return None
    _add(_last_valid(_ROBOT_RE, text, _robot, needle=" passed, "))

    def _meson(match):
        ok, xfail, fail, xpass, skipped, timeout = (
            int(match.group(i)) for i in range(1, 7))
        return _counts_dict("meson", ok + xpass, fail + timeout,
                            skipped + xfail)
    _add(_last_valid(_MESON_RE, text, _meson,
                     needle="Expected Fail:"))

    def _autotools(match):
        total, passed, skipped, xfail, failed, xpass, errors = (
            int(match.group(i)) for i in range(1, 8))
        if passed + skipped + xfail + failed + xpass + errors \
                != total:
            return None
        return _counts_dict("autotools", passed + xpass,
                            failed + errors, skipped + xfail)
    _add(_last_valid(_AUTOTOOLS_RE, text, _autotools,
                     needle="# TOTAL: "))

    def _ginkgo(match):
        passed, failed, pending, skipped = (
            int(match.group(i)) for i in (3, 4, 5, 6))
        if (match.group(2) == "SUCCESS!") != (failed == 0):
            return None
        if match.group(1) is not None:
            # Focused run: specs that never ran are skipped,
            # so a focus shard cannot claim the full suite.
            unrun = int(match.group(1)) - (
                passed + failed + pending + skipped)
            if unrun < 0:
                return None
            skipped += unrun
        return _counts_dict("ginkgo", passed, failed,
                            pending + skipped)
    _add(_last_valid(_GINKGO_RE, text, _ginkgo,
                     needle=("SUCCESS! -- ", "FAIL! -- ")))

    def _trial(match):
        total = int(match.group(1))
        parts = {}
        for chunk in match.group(3).split(","):
            m = re.fullmatch(
                r"\s{0,20}(successes|failures|errors|skips|"
                r"expected failures|unexpected successes)="
                r"(" + _NUM + r")\s{0,20}", chunk)
            if m is None or m.group(1) in parts:
                return None
            parts[m.group(1)] = int(m.group(2))
        if sum(parts.values()) != total:
            return None
        failed = (parts.get("failures", 0)
                  + parts.get("errors", 0)
                  + parts.get("unexpected successes", 0))
        if (match.group(2) == "PASSED") != (failed == 0):
            return None
        return _counts_dict(
            "trial", parts.get("successes", 0), failed,
            parts.get("skips", 0)
            + parts.get("expected failures", 0))
    _add(_last_valid(_TRIAL_RE, text, _trial,
                     needle=("PASSED (", "FAILED (")))

    def _behave(match):
        feat_failed, passed, failed, skipped, undefined = (
            int(match.group(i)) for i in range(1, 6))
        if undefined and not failed:
            return None  # dry run: nothing actually ran
        if failed and not feat_failed:
            return None
        return _counts_dict("behave", passed, failed, skipped)
    _add(_last_valid(_BEHAVE_RE, text, _behave,
                     needle=" scenarios"))

    def _forge(match):
        passed, failed, skipped, total = (
            int(match.group(i)) for i in range(1, 5))
        if passed + failed + skipped != total:
            return None
        return _counts_dict("forge", passed, failed, skipped)
    _add(_last_valid(_FORGE_RE, text, _forge,
                     needle=" total tests)"))

    # ctest: anchor on the last summary line whose following
    # did-not-run / FAILED lists (when printed) account for it.
    if "% tests passed, " in text:
        for offset, window in _suffix_windows(text):
            found = None
            for anchor in reversed(
                    list(_CTEST_RE.finditer(window))):
                pct, failed, total = (
                    int(anchor.group(i)) for i in range(1, 4))
                if not total or failed > total or pct > 100 \
                        or abs(pct - 100 * (total - failed)
                               / total) >= 1:
                    continue
                # Bound the list scan at the next summary line
                # so a later run's lists cannot account for
                # this one (and a flood stays linear).
                nxt = window.find("% tests passed, ",
                                  anchor.end())
                rest = window[anchor.end():
                              nxt if nxt != -1 else len(window)]
                skipped = disabled = 0
                end = anchor.end()
                valid = True
                lines = rest.split("\n")
                for index, line in enumerate(lines):
                    if line == "The following tests did not run:":
                        seen = set()
                        for entry in lines[index + 1:]:
                            m = _CTEST_NOT_RUN_RE.match(entry)
                            if m is None:
                                break
                            if m.group(1) in seen:
                                valid = False
                                break
                            seen.add(m.group(1))
                            if m.group(2) == "Skipped":
                                skipped += 1
                            else:
                                disabled += 1
                            end = anchor.end() + sum(
                                len(l) + 1 for l in
                                lines[:index + 1]
                                ) + sum(
                                len(l) + 1 for l in
                                lines[index + 1:
                                      index + 2 + len(seen)])
                    elif line == "The following tests FAILED:":
                        listed = 0
                        seen = set()
                        for entry in lines[index + 1:]:
                            m = _CTEST_FAILED_RE.match(entry)
                            if m is None:
                                break
                            if m.group(1) in seen:
                                valid = False
                                break
                            seen.add(m.group(1))
                            listed += 1
                        if listed != failed:
                            valid = False
                if not valid or skipped > total - failed:
                    continue
                found = (offset + end, _counts_dict(
                    "ctest", total - failed - skipped, failed,
                    skipped + disabled))
                break
            if found is not None:
                candidates.append(found)
                break

    # gtest: anchor on the last "ran" line whose following
    # category lines account for it; DISABLED tests after the
    # block (before the next binary's ran line) are skipped.
    if "test suites ran." in text or "test suite ran." in text:
        for offset, window in _suffix_windows(text):
            anchors = list(_GTEST_RAN_RE.finditer(window))
            found = None
            for anchor in reversed(anchors):
                total = int(anchor.group(1))
                # Bound rest at the next binary's ran line
                # BEFORE slicing: slicing to the window end
                # per anchor made a flood of ran lines
                # quadratic in the window size.
                nxt = window.find("\n[==========] ", anchor.end())
                rest = window[anchor.end():
                              nxt if nxt != -1 else len(window)]
                parts = {}
                for line in rest.split("\n")[1:]:
                    m = _GTEST_CAT_RE.match(line)
                    if m:
                        if m.group(1) in parts:
                            parts = None
                            break
                        parts[m.group(1)] = int(m.group(2))
                    elif line.strip() and not parts:
                        break  # summary must follow the ran line
                    elif parts and not line.startswith("["):
                        break  # listed names / blank end the block
                if not parts or "PASSED" not in parts:
                    continue
                passed = parts["PASSED"]
                failed = parts.get("FAILED", 0)
                skipped = parts.get("SKIPPED", 0)
                if passed + failed + skipped != total:
                    continue
                disabled = _GTEST_DISABLED_RE.search(rest)
                end = anchor.end()
                if disabled is not None:
                    skipped += int(disabled.group(1))
                    end += disabled.end()
                else:
                    # Position at the last category line, not
                    # the ran line, so a summary printed in
                    # the listed-names area cannot outrank it.
                    for m in re.finditer(
                            r"^\[\s{0,20}(?:PASSED|FAILED|SKIPPED)"
                            r"\s{0,20}\] " + _NUM
                            + r" tests?(?:\.|, listed below:)",
                            rest, re.MULTILINE):
                        end = anchor.end() + m.end()
                found = (offset + end, _counts_dict(
                    "gtest", passed, failed, skipped))
                break
            if found is not None:
                candidates.append(found)
                break

    # go test -v: sum package blocks like cargo sums binaries.
    # Each top-level result must consume a preceding unmatched
    # === RUN/FUZZ of the same name (subtests are indented and
    # slashed, never counted), the bare PASS/FAIL verdict must
    # agree with the failed count, and the package line must
    # agree with the verdict. A block with no verdict/package
    # line (panic, truncated tail) accounts for nothing.
    if "=== RUN" in text or "=== FUZZ" in text \
            or "\nPASS\nok" in text or text.startswith("PASS\nok"):
        lines = text.split("\n")
        starts, pos = [], 0
        for line in lines:
            starts.append(pos)
            pos += len(line) + 1
        pending, blocks = {}, []
        passed = failed = skipped = unpaired = 0
        verdict = None
        for index, line in enumerate(lines):
            run = _GO_RUN_RE.match(line)
            if run:
                pending[run.group(1)] = \
                    pending.get(run.group(1), 0) + 1
                continue
            result = _GO_RESULT_RE.match(line)
            if result:
                if pending.get(result.group(2), 0) <= 0:
                    # A result with no RUN is not go's output;
                    # it voids the block rather than being
                    # ignored into a clean zero-test summary.
                    unpaired += 1
                    continue
                pending[result.group(2)] -= 1
                if result.group(1) == "PASS":
                    passed += 1
                elif result.group(1) == "FAIL":
                    failed += 1
                else:
                    skipped += 1
                continue
            if _GO_PKG_RE.match(line):
                # Package boundary with no verdict above it
                # (panic/build failure): the partial block
                # accounts for nothing and must not void the
                # next package's block.
                pending = {}
                passed = failed = skipped = unpaired = 0
                continue
            if line in ("PASS", "FAIL") and index + 1 < len(lines):
                pkg = _GO_PKG_RE.match(lines[index + 1])
                if pkg is not None:
                    verdict = line
                    # A RUN with no result at the verdict means
                    # the block is incomplete (or the RUN lines
                    # were printed by a test): account nothing.
                    agree = not unpaired \
                        and not any(pending.values()) \
                        and (verdict == "PASS") == (failed == 0) \
                        and (pkg.group(1) == "ok") \
                        == (verdict == "PASS")
                    if agree:
                        blocks.append((
                            starts[index + 1]
                            + len(lines[index + 1]),
                            passed, failed, skipped))
                    pending, verdict = {}, None
                    passed = failed = skipped = unpaired = 0
        if blocks:
            candidates.append((blocks[-1][0], _counts_dict(
                "go", sum(b[1] for b in blocks),
                sum(b[2] for b in blocks),
                sum(b[3] for b in blocks))))

    # gotestsum DONE line: parts must fit inside the stated
    # total (build errors may exceed it only when no tests ran
    # at all — then nothing passed and the error is the failure).
    def _gotestsum(match):
        total = int(match.group(1))
        skipped = int(match.group(2) or 0)
        failed = int(match.group(3) or 0) \
            + int(match.group(4) or 0)
        if skipped + failed > total and total:
            return None
        return _counts_dict(
            "gotestsum", max(0, total - skipped - failed),
            failed, skipped)
    _add(_last_valid(_GOTESTSUM_RE, text, _gotestsum,
                     needle="DONE "))

    # bazel: pass + fail must add up to the stated total, and
    # the executed (uncached) count cannot exceed it.
    def _bazel(match):
        executed, total = int(match.group(1)), int(match.group(2))
        passed = int(match.group(3) or 0)
        failed = int(match.group(4) or match.group(5) or 0)
        if executed > total or passed + failed != total:
            return None
        return _counts_dict("bazel", passed, failed, 0)
    _add(_last_valid(_BAZEL_RE, text, _bazel, needle="Executed "))
    return candidates


def _parse_test_counts_detailed(stdout: str, stderr: str):
    """(counts_or_None, ambiguous_bool).

    The LAST summary in the output wins — by position, not by
    format. Format precedence let a test that merely PRINTED a
    jest/cargo-shaped line ("Tests: 999 passed, 999 total") during
    a 1-test pytest run outrank pytest's real summary, because
    jest was checked first: min_tests_passed credited 999 tests
    that never ran, under a perfectly legitimate command.

    Streams are parsed separately: stdout and stderr have no
    recoverable interleaving, so summaries in BOTH streams that
    disagree are ambiguous (a fake summary on stderr would
    otherwise always sort after the real one on stdout). The
    same counts echoed to both streams are one summary."""
    per_stream = []
    for text in (stdout, stderr):
        candidates = _summary_candidates(text or "")
        if candidates:
            per_stream.append(max(candidates, key=lambda c: c[0])[1])
    if not per_stream:
        return None, False
    if len(per_stream) == 2 and per_stream[0] != per_stream[1]:
        return None, True
    return per_stream[0], False


def _parse_test_counts(stdout: str, stderr: str):
    """Test counts from a runner's own summary, or None.

    Exit code 0 alone proves nothing about tests: pytest exits 0
    when every test is skipped, jest/vitest pass with suites
    skipped, and a wrong path can run zero tests. When a claim sets
    min_tests_passed / max_tests_skipped, the counts are read from
    the summary the runner itself printed — pytest, unittest, jest,
    vitest, cargo (summed across test binaries), mocha, dotnet,
    phpunit, rspec, node --test (TAP/spec), deno, maven surefire,
    cargo-nextest, playwright, exunit, minitest, crystal,
    flutter/dart, testthat, scalatest, vstest, bun,
    junit-platform, pest, go test -v (RUN/result pairs summed
    across packages), gotestsum, gtest, catch2, doctest,
    cucumber/behat
    scenarios, busted, testng, jasmine, robot framework,
    meson, autotools, ginkgo, twisted trial, behave, forge,
    ctest, bazel, and TAP
    (plan-accounted ok/not ok lines).
    The last summary in the output
    wins: one suite per command check, split
    checks for several suites. No summary (or disagreeing
    summaries across stdout/stderr) -> None, and the bounds FAIL
    rather than guess."""
    return _parse_test_counts_detailed(stdout, stderr)[0]


def _decode_stream(data: bytes, tail: bytes, total: int):
    """(head_text, tail_text) for one captured stream.

    UTF-8 normally; a UTF-16/32 BOM (PowerShell redirection,
    Windows runners) decodes as what it declares — decoded as
    UTF-8 it was NUL-riddled mojibake in which no needle and
    no test summary could ever match, so a real suite FAILed
    as unparseable. The tail is decoded in the same encoding,
    aligned to the stream's character boundary (its start
    offset is total - len(tail)); a tail cut mid-character
    loses that character, never the whole tail. No BOM, no
    guessing: latin-1/cp1252 bytes decode with replacement,
    like the file check — the claim needle must match the
    decoded text."""
    encoding = _bom_encoding(data) if data else "utf-8"
    text = data.decode(encoding, errors="replace")
    if encoding in ("utf-16", "utf-32"):
        unit = 2 if encoding == "utf-16" else 4
        endian = "le" if data[:1] == bytes([0xFF]) else "be"
        start = total - len(tail)
        skip = (unit - start % unit) % unit
        tail_text = tail[skip:].decode(
            f"{encoding}-{endian}", errors="replace")
        if start == 0 and tail_text.startswith("\ufeff"):
            tail_text = tail_text[1:]  # the BOM itself
    else:
        tail_text = tail.decode(encoding, errors="replace")
    return text, tail_text
