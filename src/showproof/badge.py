"""SVG verdict badge for READMEs.

Shields-style flat badge, generated locally from a real check run:

    showproof badge claim.json -o .showproof/badge.svg

Then in README.md:

    ![showproof](.showproof/badge.svg)

The badge is only as honest as the last run that wrote it, so generate
it in CI or right before committing, and pair it with the evidence
bundle. A stale green badge is exactly the lie showproof exists to kill;
`showproof log` shows when the verdict was actually earned, and
`showproof badge claim.json --check .showproof/badge.svg` re-runs the
claim and fails if the committed badge no longer matches that run
(or, with `--badge-max-age-seconds`, is older than the operator allows).
"""
from __future__ import annotations

import hashlib
import html
import re
import unicodedata

# White 11px text on the PASS green must meet WCAG AA contrast
# (4.5:1): the old #2ea44f measured 3.21:1, so the verdict word
# itself was the least readable text on the badge. #1a7f37 is
# 5.08:1; FAIL #d1242f is 5.24:1, the label grey 7.46:1.
COLORS = {"PASS": "#1a7f37", "FAIL": "#d1242f"}

# Characters that must never reach the SVG: C0/C1 controls, DEL and
# the U+FFFE/U+FFFF noncharacters make the file not-well-formed XML
# (html.escape does not touch them), lone surrogates cannot be
# encoded as UTF-8 at all, and bidi controls can visually reorder
# the label so the badge reads as a different verdict than it is.
_BIDI_CONTROLS = frozenset(
    "\u200e\u200f\u202a\u202b\u202c\u202d\u202e"
    "\u2066\u2067\u2068\u2069\ufeff")
# Invisible format characters with no legitimate badge-label use:
# soft hyphen, Arabic letter mark, Mongolian vowel separator,
# line/paragraph separators, word joiner + invisible operators,
# deprecated format controls, interlinear annotation anchors, and
# the tag block. They render as nothing (or reorder invisibly), so
# a label can carry hidden text the aria-label/title then repeat.
# ZWJ/ZWNJ stay allowed: emoji sequences and Persian/Arabic script
# need them, and they join visible glyphs rather than hiding text.
_INVISIBLE_FORMAT = frozenset(
    "\u00ad\u061c\u180e\u2028\u2029"
    "\u2060\u2061\u2062\u2063\u2064"
    "\u206a\u206b\u206c\u206d\u206e\u206f"
    "\ufff9\ufffa\ufffb"
    "\U000e0001" + "".join(chr(c) for c in range(0xE0020, 0xE0080))
    # Remaining default-ignorable format controls (musical,
    # shorthand and Egyptian format ranges): same hidden-text
    # problem, newer blocks.
    + "".join(chr(c) for c in range(0x1D173, 0x1D183))
    + "".join(chr(c) for c in range(0x1BCA0, 0x1BCA4))
    + "".join(chr(c) for c in range(0x13430, 0x13439)))
# Glyphs that occupy width but render blank: braille blank and the
# Hangul fillers. A label of only these (or only spaces, combining
# marks, variation selectors or joiners) is a blank badge wearing
# a non-empty aria-label -- the blank-label refusal must not be
# bypassable by spelling the blank invisibly.
_BLANK_GLYPHS = frozenset("\u2800\u115f\u1160\u3164\uffa0\ufffc")


def _has_visible_glyph(label: str) -> bool:
    for ch in label:
        if ch in _BLANK_GLYPHS:
            continue
        # Letters/numbers/punctuation/symbols render; marks,
        # format and separator categories only modify or space
        # a glyph that must exist somewhere in the label.
        if unicodedata.category(ch)[0] in "LNPS":
            return True
    return False


def validate_label(label) -> str:
    """Return `label` if it can appear in a well-formed SVG badge,
    else raise ValueError. The CLI calls this before running any
    checks so a bad label fails fast instead of after the run."""
    if not isinstance(label, str):
        raise ValueError("--label must be text")
    if len(label) > 1000:
        # A badge label is a few words; an unbounded one makes a
        # multi-hundred-KB SVG with a five-figure width attribute.
        raise ValueError("--label must be at most 1000 characters")
    for ch in label:
        code = ord(ch)
        if code < 0x20 or 0x7F <= code <= 0x9F \
                or code in (0xFFFE, 0xFFFF) \
                or 0xD800 <= code <= 0xDFFF \
                or ch in _BIDI_CONTROLS or ch in _INVISIBLE_FORMAT:
            raise ValueError(
                "--label must not contain control characters "
                f"(found U+{code:04X})")
    if label and not _has_visible_glyph(label):
        # Empty stays allowed for API callers (a value-only
        # badge); a non-empty label with no visible glyph --
        # joiners, combining marks, variation selectors, braille
        # blanks -- renders as the blank label the CLI refuses,
        # while its title/aria-label claim a label exists.
        raise ValueError(
            "--label must contain visible text (joiners, "
            "combining marks and blank glyphs alone render as "
            "an empty label)")
    return label


def _text_width(text: str) -> int:
    """Approximate Verdana 11px text width (shields uses a lookup
    table). Wide (CJK/fullwidth) glyphs render ~11px, combining and
    zero-width marks ~0; counting every codepoint as 6.5px clipped
    CJK/emoji labels against the badge edge."""
    width = 10.0
    for ch in text:
        if unicodedata.combining(ch) or unicodedata.category(ch) in (
                "Mn", "Me", "Cf"):
            continue
        width += 11.0 if unicodedata.east_asian_width(ch) in (
            "W", "F") else 6.5
    return int(width)


def badge_value(verdict: str, passed: int, total: int) -> str:
    return f"{verdict} {passed}/{total}"


_CHECKED_AT_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}(?:T\d{2}:\d{2}:\d{2}Z)?$")


def render_badge(verdict: str, passed: int, total: int,
                 label: str = "showproof",
                 checked_at: str | None = None,
                 strength_gate: dict | None = None) -> str:
    """Return a standalone SVG string. verdict is "PASS" or "FAIL".

    Raises ValueError on anything that would make the badge lie or
    not parse: an unknown verdict (previously silently rendered as
    FAIL), negative/impossible counts, or a label containing XML-
    invalid or bidi-control characters. Markup in the label is
    escaped, never injected.

    `checked_at` (ISO date or UTC timestamp) is stamped into the
    SVG title/aria-label: a badge is only as fresh as the run that
    wrote it, and a stale green badge must at least carry the date
    it was earned so a reader can tell it is stale."""
    if not isinstance(verdict, str) \
            or verdict.strip().upper() not in COLORS:
        raise ValueError(
            "badge verdict must be PASS or FAIL")
    verdict = verdict.strip().upper()
    for name, count in (("passed", passed), ("total", total)):
        if not isinstance(count, int) or isinstance(count, bool):
            raise ValueError(
                f"badge {name} must be an int")
    if total < 0 or not 0 <= passed <= total:
        raise ValueError(
            f"badge counts must satisfy 0 <= passed <= total, "
            f"got {passed}/{total}")
    gate = None
    if strength_gate is not None:
        if not isinstance(strength_gate, dict):
            raise ValueError("badge strength_gate must be a dict")
        minimum = strength_gate.get("min_strength")
        score = strength_gate.get("score")
        gate_passed = strength_gate.get("passed")
        if not all(isinstance(v, int) and not isinstance(v, bool)
                   and 0 <= v <= 100 for v in (minimum, score)) \
                or not isinstance(gate_passed, bool) \
                or gate_passed != (score >= minimum):
            raise ValueError(
                "badge strength_gate is malformed")
        gate = {"min_strength": minimum, "score": score,
                "passed": gate_passed}
        if not gate_passed and verdict != "FAIL":
            # A green badge for a gate-failed run is exactly the
            # weak-proof lie --min-strength exists to kill.
            raise ValueError(
                "badge verdict PASS contradicts a failed "
                "strength gate")
    if (verdict == "PASS") != (passed == total) and total \
            and not (verdict == "FAIL" and passed == total
                     and gate is not None and not gate["passed"]):
        # A green "PASS 0/5" (or red "FAIL 5/5") contradicts its
        # own counts in its own title; the colour must not spoof
        # the status the numbers state. 0/0 keeps either verdict:
        # no checks ran, so the caller's word is all there is.
        # The one honest FAIL n/n is a failed strength gate, and
        # the title below says so.
        raise ValueError(
            f"badge verdict {verdict} contradicts counts "
            f"{passed}/{total}")
    label = validate_label(label)
    # Badges get committed to READMEs: a label carrying a labelled
    # credential or a local absolute path is redacted like every
    # other receipt emitter, not rendered verbatim into the SVG.
    # A bare credential value from the verifier's own environment
    # (e.g. the chain key pasted as --label) carries no label for
    # redact_text to match, so known-secret values scrub too --
    # the same exact-value scrub receipts get in summarize().
    from .report import (_known_secret_values, _scrub_known_secrets,
                         redact_text)
    label = _scrub_known_secrets(
        redact_text(label), _known_secret_values({}))
    if checked_at is not None:
        if not isinstance(checked_at, str) \
                or not _CHECKED_AT_RE.match(checked_at):
            raise ValueError(
                "badge checked_at must be an ISO "
                "date/timestamp")
        # Shape is not a date: 9999-99-99 / T99:99:99Z stamped a
        # freshness claim no calendar contains. Parse it for real.
        from datetime import datetime, timedelta, timezone
        try:
            parsed = datetime.strptime(
                checked_at,
                "%Y-%m-%dT%H:%M:%SZ" if "T" in checked_at
                else "%Y-%m-%d")
        except ValueError:
            raise ValueError(
                "badge checked_at is not a real "
                "date/timestamp") from None
        # A future stamp is a freshness claim that cannot be true
        # yet: a PASS "checked 2999-01-01" reads as fresh forever.
        # 48h of tolerance covers date-only stamps from timezones
        # ahead of UTC and ordinary clock skew.
        if parsed.replace(tzinfo=timezone.utc) > \
                datetime.now(timezone.utc) + timedelta(hours=48):
            raise ValueError(
                "badge checked_at is in the future")
    value = badge_value(verdict, passed, total)
    # Integer arithmetic: huge (but consistent) counts cannot
    # overflow float division.
    if total:
        percent, remainder = divmod(100 * passed, total)
        if 2 * remainder > total or (
                2 * remainder == total and percent % 2):
            percent += 1
    else:
        percent = 0
    color = COLORS[verdict]
    label_w = _text_width(label)
    value_w = _text_width(value)
    width = label_w + value_w
    label_x = label_w / 2
    value_x = label_w + value_w / 2
    gate_text = ""
    if gate is not None:
        gate_text = (f", strength gate "
                     f"{'passed' if gate['passed'] else 'FAILED'} "
                     f"({gate['score']} vs min "
                     f"{gate['min_strength']})")
    title = html.escape(
        f"{label}: {verdict}, {passed}/{total} checks passed ({percent}%)"
        + gate_text
        + (f", checked {checked_at}" if checked_at else ""))
    label_e = html.escape(label)
    value_e = html.escape(value)
    # Unique gradient/clip ids per badge content: several badges
    # inlined in one HTML page otherwise share url(#r)/url(#s), and
    # the first badge's clip width silently clips the rest.
    uid = hashlib.sha256(
        f"{label}\0{value}".encode("utf-8")).hexdigest()[:8]
    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="20" role="img" aria-label="{title}">
  <title>{title}</title>
  <linearGradient id="s-{uid}" x2="0" y2="100%">
    <stop offset="0" stop-color="#bbb" stop-opacity=".1"/>
    <stop offset="1" stop-opacity=".1"/>
  </linearGradient>
  <clipPath id="r-{uid}"><rect width="{width}" height="20" rx="3" fill="#fff"/></clipPath>
  <g clip-path="url(#r-{uid})">
    <rect width="{label_w}" height="20" fill="#555"/>
    <rect x="{label_w}" width="{value_w}" height="20" fill="{color}"/>
    <rect width="{width}" height="20" fill="url(#s-{uid})"/>
  </g>
  <g fill="#fff" text-anchor="middle" font-family="Verdana,Geneva,DejaVu Sans,sans-serif" font-size="11">
    <text x="{label_x:.0f}" y="15" fill="#010101" fill-opacity=".3">{label_e}</text>
    <text x="{label_x:.0f}" y="14">{label_e}</text>
    <text x="{value_x:.0f}" y="15" fill="#010101" fill-opacity=".3">{value_e}</text>
    <text x="{value_x:.0f}" y="14">{value_e}</text>
  </g>
</svg>
"""


# ---------------------------------------------------------------------------
# Checking a committed badge (`badge --check`)
#
# A badge in a README is a claim about a past run. Nothing stopped it
# staying green after the evidence broke, the claim grew a check, or
# the strength gate moved -- the date in its title was the only tell,
# and only for a human who opened the SVG. parse_badge reads a badge
# back strictly (the exact shape render_badge emits: title, aria-label,
# visible text and fill colour must all agree, so a hand-edited green
# rect over a FAIL title -- or the reverse -- is malformed, not a
# verdict, and the rendered structure itself -- elements,
# attributes and geometry -- must be exactly render_badge's, so a
# style/opacity/transform/cover-rect forgery that keeps the title
# and text honest while changing what a reader sees is malformed),
# and assess_badge diffs it against a fresh run. Error and
# problem messages never echo badge content: the file is untrusted
# input (a fork PR can commit any SVG), so its label/title must not
# reach a CI log unmasked through an exception string.
# ---------------------------------------------------------------------------

MAX_BADGE_BYTES = 262144

_TITLE_RE = re.compile(
    r"^(?P<label>.*): (?P<verdict>PASS|FAIL), "
    r"(?P<passed>\d{1,10})/(?P<total>\d{1,10}) checks passed "
    r"\((?P<percent>\d{1,3})%\)"
    r"(?:, strength gate (?P<gate_word>passed|FAILED) "
    r"\((?P<score>\d{1,3}) vs min (?P<minimum>\d{1,3})\))?"
    r"(?:, checked (?P<checked_at>\d{4}-\d{2}-\d{2}"
    r"(?:T\d{2}:\d{2}:\d{2}Z)?))?$", re.DOTALL)

_SVG_NS = "{http://www.w3.org/2000/svg}"
_BADGE_ELEMENTS = frozenset(
    _SVG_NS + name for name in (
        "svg", "title", "linearGradient", "stop", "clipPath",
        "rect", "g", "text"))


def _percent(passed: int, total: int) -> int:
    if not total:
        return 0
    percent, remainder = divmod(100 * passed, total)
    if 2 * remainder > total or (
            2 * remainder == total and percent % 2):
        percent += 1
    return percent


def _checked_at_instant(checked_at: str):
    """(aware datetime, is_date_only) or raise ValueError."""
    from datetime import datetime, timezone
    try:
        parsed = datetime.strptime(
            checked_at,
            "%Y-%m-%dT%H:%M:%SZ" if "T" in checked_at
            else "%Y-%m-%d")
    except ValueError:
        raise ValueError(
            "badge checked_at is not a real date/timestamp") from None
    return parsed.replace(tzinfo=timezone.utc), "T" not in checked_at


def _validate_badge_structure(root, label, value, verdict):
    """The rendered shape must be exactly render_badge's shape.

    Checking only that the title, visible text and *a* rect fill
    agree left the rendering itself forgeable: a ``style`` fill
    overriding the green rect to red, ``opacity="0"`` /
    ``display="none"`` / a translate transform hiding the text, a
    white cover rect, an opaque-black gradient overlay, a 1px
    viewBox-cropped root, ``font-size="0"``, a zero-height verdict
    rect, or white-on-green text all parsed as the PASS the title
    claimed while a README reader saw something else (or nothing).
    Attribute order, formatting whitespace, entity/character
    references and CDATA still parse -- they render identically --
    but every element, attribute and geometry value must be the
    one render_badge emits for this label/value/verdict."""
    def bad():
        raise ValueError(
            "badge SVG structure is not the shape showproof emits")

    def blank(text):
        return text is None or not text.strip()

    label_w = _text_width(label)
    value_w = _text_width(value)
    width = label_w + value_w
    uid = hashlib.sha256(
        f"{label}\0{value}".encode("utf-8")).hexdigest()[:8]
    if root.attrib != {"width": str(width), "height": "20",
                       "role": "img",
                       "aria-label": root.get("aria-label")} \
            or not blank(root.text) or not blank(root.tail):
        bad()
    children = list(root)
    if [child.tag for child in children] != [
            _SVG_NS + name for name in (
                "title", "linearGradient", "clipPath", "g", "g")]:
        bad()
    title_el, gradient, clip, rects_g, texts_g = children
    if title_el.attrib or len(title_el) \
            or not blank(title_el.tail):
        bad()
    if gradient.attrib != {"id": f"s-{uid}", "x2": "0",
                           "y2": "100%"} \
            or not blank(gradient.text) \
            or not blank(gradient.tail):
        bad()
    stops = list(gradient)
    if [stop.tag for stop in stops] != [_SVG_NS + "stop"] * 2 \
            or [stop.attrib for stop in stops] != [
            {"offset": "0", "stop-color": "#bbb",
             "stop-opacity": ".1"},
            {"offset": "1", "stop-opacity": ".1"}] \
            or any(len(stop) or not blank(stop.text)
                   or not blank(stop.tail) for stop in stops):
        bad()
    if clip.attrib != {"id": f"r-{uid}"} \
            or not blank(clip.text) or not blank(clip.tail):
        bad()
    clip_rects = list(clip)
    if len(clip_rects) != 1 \
            or clip_rects[0].tag != _SVG_NS + "rect" \
            or clip_rects[0].attrib != {
                "width": str(width), "height": "20", "rx": "3",
                "fill": "#fff"} \
            or len(clip_rects[0]) \
            or not blank(clip_rects[0].text) \
            or not blank(clip_rects[0].tail):
        bad()
    if rects_g.attrib != {"clip-path": f"url(#r-{uid})"} \
            or not blank(rects_g.text) \
            or not blank(rects_g.tail):
        bad()
    rects = list(rects_g)
    if [(rect.tag, rect.attrib) for rect in rects] != [
            (_SVG_NS + "rect",
             {"width": str(label_w), "height": "20",
              "fill": "#555"}),
            (_SVG_NS + "rect",
             {"x": str(label_w), "width": str(value_w),
              "height": "20", "fill": COLORS[verdict]}),
            (_SVG_NS + "rect",
             {"width": str(width), "height": "20",
              "fill": f"url(#s-{uid})"})] \
            or any(len(rect) or not blank(rect.text)
                   or not blank(rect.tail) for rect in rects):
        bad()
    if texts_g.attrib != {
            "fill": "#fff", "text-anchor": "middle",
            "font-family": "Verdana,Geneva,DejaVu Sans,sans-serif",
            "font-size": "11"} \
            or not blank(texts_g.text) \
            or not blank(texts_g.tail):
        bad()
    texts = list(texts_g)
    label_x = f"{label_w / 2:.0f}"
    value_x = f"{label_w + value_w / 2:.0f}"
    expected_texts = [
        ({"x": label_x, "y": "15", "fill": "#010101",
          "fill-opacity": ".3"}, label),
        ({"x": label_x, "y": "14"}, label),
        ({"x": value_x, "y": "15", "fill": "#010101",
          "fill-opacity": ".3"}, value),
        ({"x": value_x, "y": "14"}, value)]
    if [(text.tag, text.attrib, text.text or "")
            for text in texts] != [
            (_SVG_NS + "text", attrib, content)
            for attrib, content in expected_texts] \
            or any(len(text) or not blank(text.tail)
                   for text in texts):
        bad()


def parse_badge(svg) -> dict:
    """Parse a showproof badge SVG back into its stated verdict.

    Returns {label, verdict, passed, total, percent,
    strength_gate (dict|None), checked_at (str|None)}. Raises
    ValueError on anything that is not exactly the shape
    render_badge emits -- a foreign/hand-edited SVG, a title that
    disagrees with the aria-label, visible text or fill colour, an
    impossible count/percent/gate, a script/href/event handler, or
    a DOCTYPE (entity expansion has no place in a badge). A missing
    checked_at parses (old badges predate the stamp); assess_badge
    is what calls that stale. Messages never quote the badge."""
    if isinstance(svg, (bytes, bytearray)):
        if len(svg) > MAX_BADGE_BYTES:
            raise ValueError("badge file is too large to be a badge")
        try:
            svg = bytes(svg).decode("utf-8-sig")
        except UnicodeDecodeError:
            raise ValueError("badge file is not UTF-8 SVG") from None
    if not isinstance(svg, str):
        raise ValueError("badge must be SVG text")
    if len(svg.encode("utf-8", "surrogatepass")) > MAX_BADGE_BYTES:
        raise ValueError("badge file is too large to be a badge")
    lowered = svg.lower()
    if "<!doctype" in lowered or "<!entity" in lowered:
        raise ValueError(
            "badge SVG must not carry a DOCTYPE or entities")
    # Processing instructions (other than an XML declaration) and
    # comments can smuggle a second, different reading of the file
    # past a strict parser; render_badge emits neither.
    body = svg.lstrip("\ufeff \t\r\n")
    if body.startswith("<?xml"):
        end = body.find("?>")
        if end < 0:
            raise ValueError("badge SVG is not well-formed XML")
        body = body[end + 2:]
    if "<?" in body or "<!--" in body:
        raise ValueError(
            "badge SVG must not carry processing instructions "
            "or comments")
    import xml.etree.ElementTree as ET
    try:
        root = ET.fromstring(svg)
    except ET.ParseError:
        raise ValueError("badge SVG is not well-formed XML") from None
    if root.tag != _SVG_NS + "svg" or root.get("role") != "img":
        raise ValueError("badge file is not a showproof badge SVG")
    for element in root.iter():
        if element.tag not in _BADGE_ELEMENTS:
            raise ValueError(
                "badge SVG carries an element showproof never emits")
        for attr in element.attrib:
            local = attr.rsplit("}", 1)[-1].lower()
            if local.startswith("on") or local == "href":
                raise ValueError(
                    "badge SVG carries a handler/link attribute "
                    "showproof never emits")
    titles = [child for child in root
              if child.tag == _SVG_NS + "title"]
    if len(titles) != 1 or titles[0].text is None \
            or len(titles[0]) != 0:
        raise ValueError("badge SVG must carry exactly one title")
    title = titles[0].text
    if root.get("aria-label") != title:
        raise ValueError(
            "badge aria-label disagrees with its title")
    match = _TITLE_RE.match(title)
    if match is None:
        raise ValueError(
            "badge title is not a showproof verdict title")
    label = match.group("label")
    try:
        validate_label(label)
    except ValueError:
        raise ValueError(
            "badge label carries characters a badge must not") \
            from None
    verdict = match.group("verdict")
    passed = int(match.group("passed"))
    total = int(match.group("total"))
    percent = int(match.group("percent"))
    if passed > total or percent != _percent(passed, total):
        raise ValueError(
            "badge counts/percent contradict each other")
    gate = None
    if match.group("gate_word") is not None:
        score = int(match.group("score"))
        minimum = int(match.group("minimum"))
        if score > 100 or minimum > 100:
            raise ValueError("badge strength gate is malformed")
        gate = {"min_strength": minimum, "score": score,
                "passed": match.group("gate_word") == "passed"}
        if gate["passed"] != (score >= minimum):
            raise ValueError("badge strength gate is malformed")
        if not gate["passed"] and verdict != "FAIL":
            raise ValueError(
                "badge verdict PASS contradicts a failed "
                "strength gate")
    if (verdict == "PASS") != (passed == total) and total \
            and not (verdict == "FAIL" and passed == total
                     and gate is not None and not gate["passed"]):
        raise ValueError(
            "badge verdict contradicts its own counts")
    checked_at = match.group("checked_at")
    if checked_at is not None:
        _checked_at_instant(checked_at)  # real calendar date or raise
    value = badge_value(verdict, passed, total)
    # The title must be spelled exactly as render_badge spells it:
    # leading-zero counts/gate numbers ("02/02", "score 050") parse
    # to the same numbers but are a hand edit, not a generated badge.
    gate_text = ""
    if gate is not None:
        gate_text = (f", strength gate "
                     f"{'passed' if gate['passed'] else 'FAILED'} "
                     f"({gate['score']} vs min "
                     f"{gate['min_strength']})")
    expected_title = (
        f"{label}: {verdict}, {passed}/{total} checks passed "
        f"({percent}%)" + gate_text
        + (f", checked {checked_at}" if checked_at else ""))
    if title != expected_title:
        raise ValueError(
            "badge title is not spelled as showproof writes it")
    _validate_badge_structure(root, label, value, verdict)
    return {"label": label, "verdict": verdict, "passed": passed,
            "total": total, "percent": percent,
            "strength_gate": gate, "checked_at": checked_at}


def assess_badge(parsed: dict, *, verdict: str, passed: int,
                 total: int, strength_gate: dict | None = None,
                 expected_label: str | None = None,
                 max_age_seconds: float | None = None,
                 now=None) -> dict:
    """Diff a parsed badge against a fresh run's verdict.

    Returns {current, age_seconds, problems:[{code, message}]}.
    `current` means the badge states exactly what the fresh run
    earned and is inside the operator's age limit -- it says
    nothing about PASS/FAIL, which the caller mirrors in its exit
    code (a current FAIL badge is honest and still exit 1).
    The age limit and the expected label are the operator's, set
    on the command line; a badge/claim cannot widen its own bar.
    A future stamp is not fresh: beyond clock skew (5 minutes for
    a timestamp; 48h for a date-only stamp, which a timezone ahead
    of UTC can legitimately produce) it is a problem, so a badge
    dated tomorrow cannot stay "young" through an age gate."""
    from datetime import datetime, timedelta, timezone
    if now is None:
        now = datetime.now(timezone.utc)
    problems = []

    def problem(code, message):
        problems.append({"code": code, "message": message})

    if parsed["verdict"] != verdict:
        problem(
            "verdict_mismatch",
            f"badge says {parsed['verdict']}, fresh run is "
            f"{verdict}; regenerate the badge")
    if (parsed["passed"], parsed["total"]) != (passed, total):
        problem(
            "counts_mismatch",
            f"badge says {parsed['passed']}/{parsed['total']} "
            f"checks, fresh run is {passed}/{total}; "
            "regenerate the badge")
    badge_gate = parsed.get("strength_gate")
    fresh_gate = None
    if strength_gate is not None:
        fresh_gate = {
            "min_strength": strength_gate["min_strength"],
            "score": strength_gate["score"],
            "passed": strength_gate["passed"]}
    if badge_gate != fresh_gate:
        problem(
            "strength_gate_mismatch",
            "badge strength gate does not match this run's "
            "--min-strength gate; regenerate the badge with "
            "the same gate")
    if expected_label is not None \
            and parsed["label"] != expected_label:
        problem(
            "label_mismatch",
            "badge label does not match --label; regenerate "
            "the badge")
    age_seconds = None
    checked_at = parsed.get("checked_at")
    if checked_at is None:
        problem(
            "missing_checked_at",
            "badge carries no checked date, so its age cannot "
            "be verified; regenerate the badge")
    else:
        instant, date_only = _checked_at_instant(checked_at)
        skew = timedelta(hours=48) if date_only \
            else timedelta(minutes=5)
        if instant > now + skew:
            problem(
                "checked_at_in_future",
                "badge checked date is in the future; "
                "regenerate the badge")
        age_seconds = max(0.0, (now - instant).total_seconds())
        if max_age_seconds is not None \
                and age_seconds > max_age_seconds:
            problem(
                "badge_too_old",
                f"badge is {age_seconds:.0f}s old, over the "
                f"--badge-max-age-seconds {max_age_seconds:g} "
                "limit; regenerate the badge")
    return {"current": not problems,
            "age_seconds": age_seconds, "problems": problems}
