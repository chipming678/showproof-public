"""The image and diff check runners.

Extracted mechanically from checks.py: _check_image (dimensions,
structure, SVG active-content, aesthetic bounds, chart evidence),
the image-format/extension agreement helpers, _display_dimensions
(display rotation/SAR, shared with the video runner), and
_check_diff (before/after image comparison).

checks.py re-exports every name defined here, so existing imports
(`from .checks import _check_image`, `checks._image_dimensions`,
...) keep working and keep naming the same objects. This module
imports only the standard library plus .claim (aesthetic bounds),
.checks_core, .checks_text and .toolpath at top level, so there
is no import cycle; visual.py / chart.py stay function-local
imports exactly as they were inside checks.py. New code should
import from here directly. Monkeypatch where a name is looked up:
_check_image / _check_diff resolve _image_dimensions,
_image_structure_failure and friends in this module, so patches
aimed at those callers belong here, not on checks.
"""

from __future__ import annotations

import hashlib
import html as _html
import math
import os
import re

from .checks_core import (
    _claim_evidence_path,
    _copy_evidence,
    _ffprobe,
    _resolve,
    _same_file,
    _sha256,
    _stable_file_key,
)
from .checks_text import _short_repr
from .claim import (
    AESTHETIC_BOUNDS,
    AESTHETIC_FIELDS,
)
from .toolpath import safe_which


# --------------------------------------------------------------- image ---

def _image_dimensions(path: str):
    """(width, height, format) display dimensions, or None.

    Headers are parsed directly (PNG/JPEG/GIF/BMP/WebP/SVG/TIFF, EXIF
    orientation applied) so dimension checks work without ffmpeg;
    AVIF/HEIF and anything unrecognized fall back to ffprobe, but only
    for actual image codecs/containers: a video file renamed .png
    must not pass as an image on its stream dimensions."""
    from .visual import IMAGE_CODECS, image_dimensions
    header = image_dimensions(path)
    if header and header["width"] and header["height"]:
        return header["width"], header["height"], header["format"]
    if header and header["format"] not in ("avif", "heif"):
        # Recognized header with zero dims is corrupt, not a reason to
        # go shopping for friendlier numbers from ffprobe.
        return 0, 0, header["format"]
    try:
        probe = _ffprobe(path)
    except Exception:
        probe = None
    if probe:
        videos = [s for s in probe.get("streams", [])
                  if s.get("codec_type") == "video"]
        # Animated AVIF/HEIF: prefer the sequence stream over the
        # primary still (same dims, honest frame count downstream).
        chosen = None
        for stream in videos:
            try:
                frames = int(stream.get("nb_frames") or 0)
            except (TypeError, ValueError):
                frames = 0
            if stream.get("codec_name") in ("av1", "hevc") and frames > 1:
                chosen = stream
                break
        if chosen is None and videos:
            chosen = next(
                (s for s in videos
                 if not (s.get("disposition") or {}).get("attached_pic")),
                videos[0])
        if chosen is not None:
            codec = chosen.get("codec_name", "unknown")
            if header and header["format"] in ("avif", "heif"):
                # Codec is content, brand is a claim: AV1 under a
                # generic mif1 (or lying heic) brand is AVIF,
                # HEVC under mif1/avif is HEIF.
                fmt = {"av1": "avif", "hevc": "heif"}.get(
                    codec, header["format"])
            elif codec in IMAGE_CODECS:
                from .visual import CODEC_FORMATS
                fmt = CODEC_FORMATS.get(codec, codec)
            else:
                return None  # video/audio codec: not image evidence
            width = int(chosen.get("width", 0) or 0)
            height = int(chosen.get("height", 0) or 0)
            width, height = _display_dimensions(chosen, width, height)
            return width, height, fmt
    if header:  # avif/heif brand but ffprobe could not read dims
        return 0, 0, header["format"]
    return None


def _image_stdev(path: str):
    """Alpha-aware flatness stdev of the least-blank sampled frame.

    ~0 means blank on both black and white backdrops (a fully
    transparent image is blank however colourful its hidden RGB; an
    alpha-only drawing is not). Animated images are sampled across
    their duration. None when the image cannot be decoded (missing
    ffmpeg, corrupt/truncated, over 100 megapixels, not an image)."""
    from .visual import image_metrics
    try:
        decoded = image_metrics(path)
    except Exception:
        return None
    if not decoded["ok"] or not decoded["metrics"]:
        return None
    return decoded["metrics"]["stdev"]


# Known image extensions -> the format the bytes must actually be.
# A PNG named photo.jpg passed every dimension/blank gate while
# breaking every downstream consumer that trusts the extension
# (and a url capture writes PNG bytes whatever path it is given).
# Unknown/absent extensions are not judged: format is recorded.
_IMAGE_EXT_FORMATS = {
    ".png": "png", ".apng": "png", ".jpg": "jpeg", ".jpeg": "jpeg",
    ".jfif": "jpeg", ".jpe": "jpeg", ".jfi": "jpeg",
    ".pjpeg": "jpeg", ".pjp": "jpeg", ".mpo": "jpeg",
    ".gif": "gif", ".webp": "webp",
    ".bmp": "bmp", ".dib": "bmp", ".svg": "svg", ".svgz": "svg",
    ".tif": "tiff", ".tiff": "tiff", ".ico": "ico", ".cur": "cur",
    ".jng": "jng",
    ".avif": "avif", ".avifs": "avif", ".heic": "heif",
    ".heif": "heif", ".heics": "heif", ".heifs": "heif",
    ".hif": "heif",
    ".jp2": "jpeg2000", ".jxl": "jpegxl", ".tga": "tga",
    ".ppm": "ppm", ".pgm": "pgm", ".pbm": "pbm", ".pam": "pam",
    ".exr": "exr", ".hdr": "hdr", ".qoi": "qoi", ".pcx": "pcx",
    ".xbm": "xbm", ".xpm": "xpm", ".dds": "dds",
    # Supported formats whose extensions were unmapped: PNG bytes
    # named .jls/.sgi/.ras/.j2k passed every gate (the real files
    # decode and record jpegls/sgi/sunrast/jpeg2000).
    ".jls": "jpegls",
    ".sgi": "sgi", ".rgb": "sgi", ".rgba": "sgi", ".bw": "sgi",
    ".ras": "sunrast", ".sun": "sunrast", ".sr": "sunrast",
    ".j2k": "jpeg2000", ".j2c": "jpeg2000", ".jpf": "jpeg2000",
    ".jpx": "jpeg2000", ".jpm": "jpeg2000",
    ".targa": "tga",
}
# .pnm is the family name: any PNM raster format satisfies it.
_IMAGE_EXT_FAMILIES = {".pnm": ("ppm", "pgm", "pbm", "pam")}


def _format_extension_mismatch(path: str, fmt) -> str | None:
    """Failure text when a known image extension lies about format."""
    ext = os.path.splitext(path)[1].lower()
    want = _IMAGE_EXT_FORMATS.get(ext)
    if want is None:
        family = _IMAGE_EXT_FAMILIES.get(ext)
        if family is None or not fmt or fmt in family:
            return None
        return (f"image format is {fmt} but the file is named {ext} "
                f"({path}); rename it to match its actual format or "
                f"convert it — extension-trusting consumers would "
                f"read the wrong format")
    if not fmt:
        return None
    if fmt == want == "svg" and ext in (".svg", ".svgz"):
        # .svgz is gzipped SVG and .svg is not: the decoder
        # sniffs either, extension-trusting servers/consumers
        # (Content-Encoding, unzip) do not.
        try:
            with open(path, "rb") as fh:
                gzipped = fh.read(2) == b"\x1f\x8b"
        except OSError:
            gzipped = ext == ".svgz"
        if gzipped != (ext == ".svgz"):
            return (f"image format is svg but the file is named "
                    f"{ext} and is {'gzipped' if gzipped else 'not gzipped'} "
                    f"({path}); .svgz must be gzipped SVG and .svg "
                    f"must not be")
        return None
    if fmt == want:
        return None
    return (f"image format is {fmt} but the file is named {ext} "
            f"({path}); rename it to match its actual format or "
            f"convert it — extension-trusting consumers would "
            f"read the wrong format")


_SVG_ACTIVE = re.compile(
    # An optional namespace prefix does not change the element:
    # <s:script> with s bound to the SVG namespace is a script
    # element to an XML parser, whatever the prefix is called.
    r"<\s*(?:[\w.-]+:)?(?:script|foreignobject|handler|listener)\b"
    # SMIL animation is active content the decoder does not
    # sample: librsvg renders one arbitrary state while a browser
    # plays the timeline, and <set>/<animate> can retarget href
    # at an external file after load. Animated raster evidence
    # (GIF/APNG/WebP) is sampled across its duration; SMIL cannot
    # be, so it fails like script instead of passing on one state.
    r"|<\s*(?:[\w.-]+:)?(?:animate|animatetransform|animatemotion"
    r"|animatecolor|set|mpath)\b"
    r"|(?<![-\w])(?:[\w.-]+:)?on[a-z]+\s*="
    r"|(?:href|src)\s*=\s*[\"']\s*javascript:"
    r"|<\s*(?:[\w.-]+:)?(?:image|use|feimage)\b[^>]*?"
    r"(?:xlink:href|href|src|srcset)\s*=\s*[\"']\s*"
    r"(?!#|data:image/)[^\"']"
    r"|@import\b"
    r"|url\(\s*[\"']?\s*(?!#|data:)"
    # An xml-stylesheet PI fetches CSS a browser applies and the
    # decoder does not; a DOCTYPE internal subset defines the
    # entities attribute values then expand from, hiding the
    # real href scheme from any literal scan.
    r"|<\?\s*xml-stylesheet\b[^>]*?(?:href)\s*=\s*[\"']\s*"
    r"(?!#|data:)[^\"']"
    r"|<!DOCTYPE[^>\[]*\["
    r"|<!ENTITY\b",
    re.IGNORECASE)

_SVG_HREF_VALUE = re.compile(
    r"(?:href|src)\s*=\s*([\"'])(.*?)\1",
    re.IGNORECASE | re.DOTALL)

# CSS animation/interaction is SMIL by another name: the decoder
# renders the first state, a browser plays @keyframes or restyles
# on :hover, so the judged pixels are one arbitrary frame.
_SVG_CSS_ACTIVE = re.compile(
    r"@keyframes\b|\banimation(?:-name)?\s*:|"
    r":(?:hover|focus|active|target)\b",
    re.IGNORECASE)

_SVG_NESTED_DATA = re.compile(
    r"data:image/svg\+xml(?:;[^,\"'() ]*)?,"
    r"([A-Za-z0-9+/=%_.\-~!$&*+,;:@]+)",
    re.IGNORECASE)

_SVG_STYLE_BLOCK = re.compile(
    r"<\s*(?:[\w.-]+:)?style\b[^>]*>(.*?)</\s*(?:[\w.-]+:)?style\s*>"
    r"|\bstyle\s*=\s*\"([^\"]*)\"|\bstyle\s*=\s*'([^']*)'",
    re.IGNORECASE | re.DOTALL)

_SVG_CSS_URL_EXTERNAL = re.compile(
    r"url\(\s*[\"']?\s*(?!#|data:)", re.IGNORECASE)


def _css_unescape(text: str) -> str:
    """CSS escape decoding: \\69mport, @keyfr\\61mes, \\75rl(...).

    A browser's CSS parser unescapes identifiers before matching
    @import/@keyframes/animation/:hover/url, so the literal scan
    passed every escaped spelling while the bundle copy fetched
    or animated in a browser."""
    def repl(match):
        if match.group(1):
            code = int(match.group(1), 16)
            return chr(code) if 0 < code <= 0x10FFFF else "\ufffd"
        return match.group(2)
    return re.sub(r"\\(?:([0-9a-fA-F]{1,6})[ \t\r\n\f]?|(.))",
                  repl, text, flags=re.DOTALL)


def _svg_text_active(text: str, depth: int = 0) -> bool:
    """Active-content scan over one SVG text (see caller)."""
    import base64 as _base64
    import html as _html
    import urllib.parse as _urlparse
    if _SVG_ACTIVE.search(text):
        return True
    decoded = _html.unescape(text)
    # @import with an entity in the keyword is legal XML inside
    # <style> and live CSS once parsed; same for CSS animation.
    if "@import" in decoded.lower() \
            or _SVG_CSS_ACTIVE.search(decoded):
        return True
    # CSS escapes are the same trick without entities, but only
    # inside CSS contexts (<style> bodies, style attributes):
    # unescape those and re-scan, so a benign backslash in text
    # content is not judged as CSS.
    for match in _SVG_STYLE_BLOCK.finditer(decoded):
        css = _css_unescape(next(
            group for group in match.groups() if group is not None))
        if "@import" in css.lower() \
                or _SVG_CSS_ACTIVE.search(css) \
                or _SVG_CSS_URL_EXTERNAL.search(css):
            return True
    nested_values = []
    for match in _SVG_HREF_VALUE.finditer(text):
        value = _html.unescape(match.group(2))
        value = re.sub(r"[\t\r\n]", "", value)
        # Browsers strip leading C0 controls + space from URLs
        # before scheme matching, so "\x01javascript:..." still
        # executes. strip(" \x00-\x20") was a character SET
        # (space, NUL, '-', 'x', '2', '0'), not a range, and let
        # every other control character through.
        value = value.lstrip(
            "".join(chr(code) for code in range(0x21)))
        if value.lower().startswith(
                ("javascript:", "vbscript:", "data:text/html",
                 "data:application/xhtml+xml",
                 "data:text/javascript")):
            return True
        if value.lower().startswith("data:image/svg+xml"):
            nested_values.append(value)
    if depth >= 32:
        # Nesting shrinks every level (the inner document is
        # contained in the outer), so depth is naturally bounded;
        # past the cap the scan cannot vouch for the innermost
        # document, which is itself a failure. The old cap of 2
        # passed script three data-URIs deep.
        return bool(nested_values) or bool(
            _SVG_NESTED_DATA.search(text))
    # A nested data:image/svg+xml is a whole SVG document: scan
    # what it carries, not just that it is inline. A clean nested
    # icon still passes. href/src values are the exact payload
    # (percent-encoded payloads carry '.'/':' the regex form
    # stopped at, truncating the scan before the script); the
    # regex form covers style url(data:...) contexts.
    payloads = []
    for value in nested_values:
        head, sep, payload = value.partition(",")
        if sep:
            payloads.append((";base64" in head.lower(), payload))
    for match in _SVG_NESTED_DATA.finditer(text):
        payloads.append(
            (";base64" in match.group(0).split(",", 1)[0].lower(),
             match.group(1)))
    for is_base64, payload in dict.fromkeys(payloads):
        payload = payload.strip()
        if len(payload) > 4 * 1024 * 1024:
            return True
        try:
            if is_base64:
                nested = _base64.b64decode(
                    re.sub(r"\s", "", payload),
                    validate=False).decode("utf-8", "ignore")
            else:
                nested = _urlparse.unquote(payload)
        except Exception:
            return True
        if _svg_text_active(nested, depth + 1):
            return True
    return False


def _svg_active_content(path: str) -> bool:
    """True when an SVG carries script/handlers/external refs.

    ffmpeg renders none of that (external images decode blank,
    script never runs), so the pixels judged are not what a
    browser shows from the bundle copy — and the bundle copy
    would execute the script / fetch the external file when
    opened. Evidence must be self-contained: inline assets as
    data: URIs and drop script. Streamed with overlap so a tag
    split across chunks (or parked past a head cap) still counts;
    comments are not stripped, so a commented-out script also
    fails — remove it, it is not evidence either way.

    Attribute values are entity-decoded before the scheme check:
    entities are legal in XML attribute values and browsers
    decode them, so href="java&#115;cript:..." and a tab entity
    inside the scheme (browsers strip tab/newline from URLs)
    passed the literal regex while still executing on click.
    The overlap tail is wide enough that a value padded with
    entities/space past a chunk boundary still counts.
    """
    tail = ""
    try:
        # A gzipped .svgz is still an SVG document: scanning the
        # compressed bytes saw no script in a script-carrying
        # svgz, which passed and would run from the bundle copy.
        with open(path, "rb") as probe_fh:
            gzipped = probe_fh.read(2) == b"\x1f\x8b"
        if gzipped:
            import gzip as _gzip
            fh = _gzip.open(path, "rb")
        else:
            fh = open(path, "rb")
        with fh:
            while True:
                chunk = fh.read(1 << 20)
                if not chunk:
                    return False
                text = tail + chunk.decode("utf-8", "ignore")
                if _svg_text_active(text):
                    return True
                tail = text[-262144:]
    except (OSError, EOFError):
        return False



def _image_structure_failure(path: str, fmt) -> str | None:
    """Failure text for structure the decoder does not judge.

    A PNG chunk CRC mismatch (ffmpeg ignores CRCs: corrupt
    IHDR/IDAT/tEXt passed) and a multi-page TIFF (ffmpeg decodes
    page 1 only: page 2 was invisible to image/diff/baseline)
    are not whole-file evidence however clean the judged pixels
    look; neither is APNG/WebP structure viewers reject or
    ignore while ffmpeg decodes it, a PNG IDAT stream ending
    early, or a missing JPEG/GIF/PNG terminator. Shared by
    image, diff sides, and screenshot baseline."""
    if fmt == "png":
        from .visual import png_crc_error
        chunk = png_crc_error(path)
        if chunk:
            return (f"png chunk {chunk} has a corrupt CRC "
                    f"({path}); the bytes are not what the writer "
                    f"wrote — re-export the image")
    if fmt == "tiff":
        from .visual import image_dimensions
        header = image_dimensions(path)
        pages = (header or {}).get("pages") or 1
        if pages > 1:
            return (f"multi-page tiff ({pages} pages, {path}); "
                    f"the decoder judges the first page only, so "
                    f"the other pages are unjudged evidence — "
                    f"export the page you mean as a single image")
    if fmt in ("png", "webp", "jpeg", "gif"):
        # Container structure viewers judge but ffmpeg does
        # not: APNG acTL/fcTL disagreement, WebP VP8X flag/chunk
        # disagreement, a PNG IDAT zlib stream ending early,
        # missing JPEG EOI / GIF trailer / PNG IEND. The judged
        # pixels were not the viewer-visible whole image.
        from .visual import image_structure_error
        structure = image_structure_error(path, fmt)
        if structure:
            return f"{structure} ({path})"
    return None



def _aesthetic_failures(check, metrics, noun):
    """Claimed aesthetic-richness floors vs measured metrics."""
    failures = []
    if not isinstance(metrics, dict):
        if any(check.get(f) is not None for f in AESTHETIC_FIELDS):
            failures.append(
                f"could not measure aesthetic richness for {noun} "
                "(palette/subject/composition/hierarchy/texture)")
        return failures
    for field_name, metric, _lo, _hi, _integer, label in \
            AESTHETIC_BOUNDS:
        floor = check.get(field_name)
        if floor is None:
            continue
        actual = metrics.get(metric)
        if actual is None or actual < floor:
            failures.append(
                f"{noun} {label} {actual} < min {floor} "
                f"(aesthetic richness "
                f"{metrics.get('aesthetic_richness_score')}/100; "
                "richen the palette/subject/composition or "
                "lower the claimed floor to the viewed artifact)")
    return failures


def _check_image(check, base_dir, bundle_dir):
    path = _resolve(check["path"], base_dir)
    evidence = {"path": path, "exists": os.path.isfile(path)}
    if not evidence["exists"]:
        return evidence, [f"image does not exist: {path}"]
    evidence["bytes"] = os.path.getsize(path)
    from .visual import MAX_IMAGE_BYTES
    if evidence["bytes"] > MAX_IMAGE_BYTES:
        # Same 64MiB proof cap as screenshot/baseline: a valid
        # PNG carrying a 65MiB tEXt chunk PASSed and was copied
        # into the bundle whole. Fail before hashing/decoding/
        # copying -- ancillary payload (tEXt/iTXt/zTXt, EXIF,
        # XMP) is not proof, and hashing gigabytes to refuse
        # them would be its own denial of service.
        return evidence, [
            f"image is {evidence['bytes']} bytes, over the "
            f"{MAX_IMAGE_BYTES // (1024 * 1024)}MiB image limit; "
            f"strip ancillary chunks (tEXt/iTXt/EXIF/XMP) or "
            f"shrink the image"]
    evidence["sha256"] = _sha256(path)
    from .visual import (MAX_IMAGE_PIXELS, _metrics_look_blank,
                         image_dimensions, image_generator_metadata,
                         image_metrics)
    generator = image_generator_metadata(path)
    if generator:
        evidence["generator_metadata"] = generator
    header = image_dimensions(path)
    dims = _image_dimensions(path)
    failures = []
    if dims is None:
        # Formats without a parsed header (TGA/PPM/QOI/JXL/...)
        # get dimensions from ffprobe only: with ffprobe off PATH
        # a valid file read as "corrupt" (loop304). Name the tool.
        if not safe_which("ffprobe"):
            failures.append(
                f"could not read image dimensions: ffprobe is "
                f"missing (install FFmpeg) and this format's "
                f"dimensions are not in a header showproof parses "
                f"directly: {path}")
        else:
            failures.append(f"could not read image dimensions (corrupt, "
                            f"unsupported format, or not an image): {path}")
        width = height = 0
    else:
        width, height, fmt = dims
        evidence.update({"width": width, "height": height, "format": fmt})
        if header:
            if header["orientation"] != 1:
                evidence["orientation"] = header["orientation"]
                evidence["stored_width"] = header["stored_width"]
                evidence["stored_height"] = header["stored_height"]
            evidence["animated"] = header["animated"]
            if header.get("pages"):
                evidence["pages"] = header["pages"]
        if not width or not height:
            if fmt in ("avif", "heif") and not safe_which("ffprobe"):
                # AVIF/HEIF dimensions live in boxes only ffprobe
                # reads here; missing tool, not a corrupt file.
                failures.append(
                    f"could not read {fmt} image dimensions: "
                    f"ffprobe is missing (install FFmpeg): {path}")
            else:
                failures.append(f"image has zero/unreadable dimensions "
                                f"(corrupt or unsupported format): {path}")
        elif width * height > MAX_IMAGE_PIXELS:
            failures.append(
                f"image is {width}x{height} (over "
                f"{MAX_IMAGE_PIXELS // 1_000_000} megapixels); too large "
                f"to decode safely, downscale it first")
        mismatch = _format_extension_mismatch(path, fmt)
        if mismatch:
            failures.append(mismatch)
        from .visual import trailing_data_bytes
        trailing = trailing_data_bytes(path, fmt)
        if trailing:
            # Appended script/zip/second image: the decoder stops
            # at the logical end and judges clean pixels while
            # the bundle copy is a polyglot.
            evidence["trailing_bytes"] = trailing
            failures.append(
                f"image has {trailing} bytes of trailing data "
                f"after the {fmt} logical end (appended "
                f"script/archive/second image); the judged pixels "
                f"are not the whole file — strip the trailing data")
        from .visual import leading_data_bytes
        leading = leading_data_bytes(path, fmt)
        if leading:
            # Prefix script/archive: JPEG/GIF/JPEG2000 decoders
            # scan forward for the signature and judge clean
            # pixels while the bundle copy is a polyglot a
            # browser sniffs as HTML (the trailing gate's mirror).
            evidence["leading_bytes"] = leading
            failures.append(
                f"image has {leading} bytes of leading data "
                f"before the {fmt} signature (prepended "
                f"script/archive); the judged pixels are not the "
                f"whole file — strip the leading data")
        if fmt == "svg" and _svg_active_content(path):
            failures.append(
                "svg carries script, event handlers, or external "
                "references; the decoder renders none of that, so "
                "the judged pixels are not what a browser shows "
                "from the bundle copy (which would run/fetch it) "
                "— inline assets as data: URIs and remove script")
        structure = _image_structure_failure(path, fmt)
        if structure:
            failures.append(structure)
    for field_name, actual in (("width", width), ("height", height)):
        if check.get(field_name) is not None and actual != check[field_name]:
            failures.append(f"image {field_name} {actual}, "
                            f"want {check[field_name]}")
        lo, hi = check.get(f"min_{field_name}"), check.get(f"max_{field_name}")
        if lo is not None and actual < lo:
            failures.append(f"image {field_name} {actual} < min {lo}")
        if hi is not None and actual > hi:
            failures.append(f"image {field_name} {actual} > max {hi}")
    # A header is not proof: whenever ffmpeg is present the image must
    # actually decode, even with not_blank=false (a 40-byte PNG header
    # with claimed dimensions used to pass). Without ffmpeg, dimension
    # checks still work from headers and only the blank test fails.
    not_blank = check.get("not_blank", True)
    visual_qa_fields = ("no_edge_clipping", "safe_margin_px",
                        "min_contrast_ratio", "min_color_diversity",
                        "max_blank_region_ratio",
                        "max_empty_band_ratio",
                        "max_empty_top_ratio",
                        "max_empty_bottom_ratio",
                        "max_empty_left_ratio",
                        "max_empty_right_ratio",
                        "max_interior_empty_region_ratio",
                        "no_label_collisions",
                        "no_subtitle_intrusion",
                        *AESTHETIC_FIELDS)
    want_visual_qa = bool(check.get("_visual_qa")) or any(
        check.get(field_name) is not None
        for field_name in visual_qa_fields)
    if width and height and width * height <= MAX_IMAGE_PIXELS \
            and safe_which("ffmpeg"):
        decoded = image_metrics(path, visual_qa=want_visual_qa)
        evidence["animated"] = decoded["animated"]
        evidence["frames_sampled"] = decoded["frames_sampled"]
        if decoded.get("animated"):
            if decoded.get("duration"):
                evidence["animation_duration_seconds"] = round(
                    decoded["duration"], 3)
            if decoded.get("loop") is not None:
                evidence["loop"] = decoded["loop"]
        if decoded.get("frames_total"):
            # Sampled 24 of N: the receipt must not imply every
            # frame was judged (least-blank sampled frame wins).
            evidence["frames_total"] = decoded["frames_total"]
        if decoded.get("frames"):
            # The size blank metrics actually ran at (area-averaged
            # downscale), like the diff check's sampled_dimensions.
            evidence["sampled_dimensions"] = [
                decoded["frames"][0][0], decoded["frames"][0][1]]
        evidence["decodable"] = decoded["ok"]
        # Colour-rendering metadata is recorded, not applied:
        # blank metrics judge raw pixels, a colour-managed viewer
        # applies gamma/ICC (an extreme gAMA can flatten midtone
        # content the raw pixels call visible). The signature in
        # the receipt makes that gap visible instead of silent.
        if decoded.get("sample_aspect_ratio") not in (
                None, [1, 1]):
            # Non-square pixels: displayed shape is not
            # width/height (PNG pHYs, JFIF density, ...).
            evidence["sample_aspect_ratio"] = decoded[
                "sample_aspect_ratio"]
        from .visual import _color_profile_signature
        signature = _color_profile_signature(path)
        if signature is not None:
            evidence["color_profile"] = {
                "family": signature[0],
                "sha256": signature[1] or None}
        from .visual import _embedded_thumbnail_signature
        thumbnail = _embedded_thumbnail_signature(path)
        if thumbnail:
            # The preview a file manager shows is not the
            # judged main image; naming its hash makes a
            # stale/blank embedded thumbnail visible.
            evidence["embedded_thumbnail_sha256"] = thumbnail
        if decoded["metrics"]:
            evidence["luma_stdev"] = decoded["metrics"]["stdev"]
            evidence["channel_range"] = \
                decoded["metrics"]["channel_range"]
            evidence["content_fraction"] = \
                decoded["metrics"]["content_fraction"]
            qa = decoded["metrics"].get("visual_qa")
            if isinstance(qa, dict):
                qa = dict(qa)
                sampled = evidence.get("sampled_dimensions") or [
                    width, height]
                margins = qa.get("content_margins_px")
                if isinstance(margins, dict) and sampled[0] \
                        and sampled[1]:
                    # Metrics run on the area-averaged judged
                    # frame; report margins in original pixels so
                    # safe_margin_px means what the claim says.
                    margins = {
                        "left": int(margins["left"] * width
                                    / sampled[0]),
                        "right": int(margins["right"] * width
                                     / sampled[0]),
                        "top": int(margins["top"] * height
                                   / sampled[1]),
                        "bottom": int(margins["bottom"] * height
                                      / sampled[1]),
                    }
                    qa["content_margins_px"] = margins
                    qa["content_margin_px"] = min(margins.values())
                comp_margins = qa.get("composition_margins_px")
                if isinstance(comp_margins, dict) and sampled[0] \
                        and sampled[1]:
                    qa["composition_margins_px"] = {
                        "left": int(comp_margins["left"] * width
                                    / sampled[0]),
                        "right": int(comp_margins["right"] * width
                                     / sampled[0]),
                        "top": int(comp_margins["top"] * height
                                   / sampled[1]),
                        "bottom": int(comp_margins["bottom"] * height
                                      / sampled[1]),
                    }
                bbox = qa.get("composition_bbox_px")
                if isinstance(bbox, dict) and sampled[0] \
                        and sampled[1]:
                    qa["composition_bbox_px"] = {
                        "x": int(bbox["x"] * width / sampled[0]),
                        "y": int(bbox["y"] * height / sampled[1]),
                        "width": int(bbox["width"] * width
                                     / sampled[0]),
                        "height": int(bbox["height"] * height
                                      / sampled[1]),
                    }
                interior = qa.get(
                    "interior_empty_region_bbox_px")
                if isinstance(interior, dict) and sampled[0] \
                        and sampled[1]:
                    qa["interior_empty_region_bbox_px"] = {
                        "x": int(interior["x"] * width / sampled[0]),
                        "y": int(interior["y"] * height
                                 / sampled[1]),
                        "width": int(interior["width"] * width
                                     / sampled[0]),
                        "height": int(interior["height"] * height
                                      / sampled[1]),
                    }
                evidence["visual_qa"] = qa
            if decoded["metrics"].get("pattern_kind"):
                evidence["pattern_kind"] = \
                    decoded["metrics"]["pattern_kind"]
        if not decoded["ok"]:
            if decoded.get("error_kind") == "unsupported" and not not_blank:
                # This ffmpeg lacks the decoder (e.g. SVG without
                # librsvg); the file may be fine. Recorded, not hidden.
                evidence["decode_unverified"] = decoded.get("error")
            else:
                failures.append(
                    f"could not decode image (truncated/corrupt or "
                    f"unsupported): {decoded.get('error', path)}")
        elif not_blank:
            metrics = decoded["metrics"]
            min_stdev = check.get("min_stdev", 2.0)
            if metrics.get("pattern_kind"):
                # Noise / SMPTE bars / checkerboard clear every
                # blank gate (high stdev, full content fraction)
                # while picturing nothing: a test pattern is not
                # visual evidence of the claimed picture. A
                # deliverable that really is a pattern/texture
                # can claim not_blank: false with dimensions.
                failures.append(
                    f"image looks like a test pattern "
                    f"({metrics['pattern_kind']}), not picture "
                    f"content: stdev {metrics['stdev']}, content "
                    f"fraction {metrics['content_fraction']} "
                    f"(sampled {decoded['frames_sampled']} "
                    f"frame(s)); ship the real picture (a "
                    f"pattern deliverable needs a file/hash "
                    f"check, not visual evidence)")
            elif _metrics_look_blank(metrics, min_stdev):
                # Stdev alone passed near-blank evidence: a
                # 245->255 gradient, +-4 noise, white-on-248, a
                # single pixel in 100x100, a lone spinner ring.
                failures.append(
                    f"image looks blank/flat: stdev "
                    f"{metrics['stdev']} (min {min_stdev}), channel "
                    f"range {metrics['channel_range']}/255, content "
                    f"fraction {metrics['content_fraction']} "
                    f"(alpha-aware, sampled "
                    f"{decoded['frames_sampled']} frame(s))")
        if want_visual_qa and decoded["ok"]:
            qa = evidence.get("visual_qa")
            if not isinstance(qa, dict):
                failures.append(
                    "could not measure visual QA (edge clipping, "
                    "contrast, colour diversity, blank region)")
            else:
                if check.get("no_edge_clipping") is True and \
                        qa["edge_clipping_components"]:
                    failures.append(
                        "image has "
                        f"{qa['edge_clipping_components']} "
                        "label-sized foreground component(s) touching "
                        "the edge (possible clipped label/content); "
                        "add safe margin or move the content inward")
                margin = check.get("safe_margin_px")
                if margin is not None and (
                        qa["content_margin_px"] is None
                        or qa["content_margin_px"] < margin):
                    failures.append(
                        f"image content margin "
                        f"{qa['content_margin_px']}px < safe margin "
                        f"{margin}px (margins {qa['content_margins_px']})")
                contrast = check.get("min_contrast_ratio")
                if contrast is not None and \
                        qa["contrast_ratio"] < contrast:
                    failures.append(
                        f"image local contrast "
                        f"{qa['contrast_ratio']}:1 < min "
                        f"{contrast}:1 (labels/text may be unreadable)")
                diversity = check.get("min_color_diversity")
                if diversity is not None and \
                        qa["color_diversity"] < diversity:
                    failures.append(
                        f"image colour diversity "
                        f"{qa['color_diversity']} effective colours "
                        f"< min {diversity}")
                blank_ratio = check.get("max_blank_region_ratio")
                if blank_ratio is not None and \
                        qa["blank_region_ratio"] > blank_ratio:
                    failures.append(
                        f"image blank/background region "
                        f"{qa['blank_region_ratio']:.1%} > max "
                        f"{blank_ratio:.1%}")
                empty_bands = qa.get("empty_band_ratios") or {}
                for side in ("top", "bottom", "left", "right"):
                    caps = [check.get("max_empty_band_ratio"),
                            check.get(f"max_empty_{side}_ratio")]
                    actual = empty_bands.get(side)
                    for cap in caps:
                        if cap is not None and (
                                actual is None or actual > cap):
                            failures.append(
                                f"image empty {side} band "
                                f"{actual if actual is None else format(actual, '.1%')} "
                                f"> max {cap:.1%} (content bbox "
                                f"{qa.get('composition_bbox_px')}, "
                                f"composition margins "
                                f"{qa.get('composition_margins_px')}); "
                                "fit the viewport height/crop to "
                                "the content instead of shipping "
                                "dead space")
                interior_cap = check.get(
                    "max_interior_empty_region_ratio")
                if interior_cap is not None:
                    interior_ratio = qa.get(
                        "interior_empty_region_ratio")
                    if interior_ratio is None \
                            or interior_ratio > interior_cap:
                        failures.append(
                            "image largest interior empty panel "
                            f"region {interior_ratio if interior_ratio is None else format(interior_ratio, '.1%')} "
                            f"> max {interior_cap:.1%} of the "
                            "content bounding box (region "
                            f"{qa.get('interior_empty_region_bbox_px')}); "
                            "fill the panel, shrink it, or "
                            "rebalance the layout instead of "
                            "shipping a framed empty section")
                if check.get("no_label_collisions") is True and (
                        qa.get("label_collision_pairs")
                        or qa.get("label_subject_overlaps")
                        or qa.get("label_crowding_pairs")
                        or qa.get("label_merged_components")):
                    failures.append(
                        "image has possible label collisions: "
                        f"{qa.get('label_collision_pairs', 0)} "
                        "colliding pair(s), "
                        f"{qa.get('label_subject_overlaps', 0)} "
                        "label component(s) over a subject, "
                        f"{qa.get('label_crowding_pairs', 0)} "
                        "crowded pair(s), "
                        f"{qa.get('label_merged_components', 0)} "
                        "merged label component(s); separate the "
                        "labels or move them off the subject")
                failures += _aesthetic_failures(check, qa, "image")
                if check.get("no_subtitle_intrusion") is True and \
                        qa.get("subtitle_zone_crossings"):
                    failures.append(
                        "image has "
                        f"{qa['subtitle_zone_crossings']} label "
                        "component(s) crossing into the bottom "
                        "subtitle safe zone; keep labels above "
                        "the subtitle band or fully inside it")
                # Empty padding must not inflate a size claim:
                # content spanning under half the claimed
                # minimum dimension is a small picture on a
                # big canvas, not evidence at that size.
                span = qa.get("content_span_fraction") or [0, 0]
                for axis, claimed, actual, fraction in (
                        ("width", check.get("min_width"), width,
                         span[0]),
                        ("height", check.get("min_height"), height,
                         span[1])):
                    if claimed and actual and \
                            fraction * actual < claimed * 0.5:
                        failures.append(
                            f"image content spans only "
                            f"{fraction:.0%} of its {axis} "
                            f"({fraction * actual:.0f}px of "
                            f"{actual}px), under half the claimed "
                            f"min_{axis} {claimed}px; empty "
                            f"padding is inflating the size claim")
    elif not_blank:
        evidence["luma_stdev"] = None
        if not failures:
            failures.append("could not decode image to verify it is not "
                            "blank (ffmpeg missing or corrupt image)")
    if check.get("chart") is not None:
        # Chart/data-visual proof: measured bar lengths must
        # match the claimed series/data, labels/title verified
        # against the spec text (no OCR), truncated baseline
        # warned in evidence. See chart.py for honest limits.
        from .chart import chart_evidence
        chart_ev, chart_failures = chart_evidence(
            check, base_dir, path)
        evidence["chart"] = chart_ev
        failures.extend(chart_failures)
    copied = _copy_evidence(path, bundle_dir, "image")
    if copied:
        evidence["bundle_copy"] = copied
    return evidence, failures


def _display_dimensions(stream, width, height):
    """(width, height) as displayed: phone clips store coded dims
    landscape plus a rotation flag, so aspect must use swapped dims
    for 90/270-degree rotation (side_data or legacy rotate tag), and
    anamorphic SAR stretches coded pixels (coded 180x320 SAR 2:1
    displays 360x320 near-square but satisfied aspect 9:16 before
    this, loop-17). Display width is rounded to whole pixels."""
    sar = 1.0
    try:
        num, den = (float(p) for p in
                    str(stream.get("sample_aspect_ratio") or "")
                    .split(":"))
        if den and num > 0:
            sar = num / den
    except ValueError:
        sar = 1.0
    width = int(round(width * sar))
    rotation = 0
    for side in stream.get("side_data_list") or []:
        if isinstance(side, dict) and side.get("rotation") is not None:
            try:
                rotation = int(side["rotation"])
            except (TypeError, ValueError):
                pass
    if not rotation:
        try:
            rotation = int((stream.get("tags") or {}).get("rotate", 0))
        except (TypeError, ValueError):
            rotation = 0
    # Rotated bounding box: right angles swap the axes, a
    # 45-degree displaymatrix displays near-square for 16:9 --
    # unswapped coded dims claimed the unrotated aspect.
    angle = math.radians(abs(rotation) % 180)
    cos, sin = abs(math.cos(angle)), abs(math.sin(angle))
    return (int(round(width * cos + height * sin)),
            int(round(width * sin + height * cos)))


# ---------------------------------------------------------------- diff ---

def _check_diff(check, base_dir, bundle_dir):
    """Prove two images match — or that they changed.

    {type: diff, before, after, max_mean_diff}  near-identical (default 2.0)
    {type: diff, before, after, min_mean_diff}  visibly changed
    Mean per-pixel difference 0-255 (max of luma and mean channel
    diff, alpha-aware) via visual.diff_images; the amplified diff
    image lands in the bundle as evidence. max_changed_fraction
    bounds the share of visibly changed pixels, which a mean
    bound alone cannot: a small region changing completely
    barely moves the mean. same_dimensions: false asserts the
    dimensions differ (it used to assert nothing).
    """
    from .visual import diff_images

    # Runner bound defenses (claim layer rejects these shapes):
    # a string bound crashed the trivial-bound comparison, a
    # NaN max paired with a positive min was silently ignored
    # (every NaN comparison is False, so any change PASSed),
    # and same_dimensions: "false" asserted nothing.
    for field_name, hi in (("max_mean_diff", 255),
                           ("min_mean_diff", 255),
                           ("max_changed_fraction", 1),
                           ("min_changed_fraction", 1)):
        value = check.get(field_name)
        if value is not None and (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(value)
                or not 0 <= value <= hi):
            return {"before": check.get("before"),
                    "after": check.get("after")}, [
                f"diff {field_name} must be a finite number "
                f"0-{hi}, got {_short_repr(value)}"]
    if check.get("same_dimensions") is not None \
            and not isinstance(check["same_dimensions"], bool):
        return {"before": check.get("before"),
                "after": check.get("after")}, [
            f"diff same_dimensions must be true/false, got "
            f"{_short_repr(check['same_dimensions'])}"]
    before = _resolve(check["before"], base_dir)
    after = _resolve(check["after"], base_dir)
    # The 2.0 match bound is the default only for a match claim:
    # with a min bound present and no explicit max, applying it
    # made min_mean_diff > 2 unsatisfiable (mean had to be both
    # >= min and <= 2) -- a prove-a-change claim that could
    # never pass. An explicit max still bounds both sides.
    if check.get("max_mean_diff") is not None:
        max_diff = check["max_mean_diff"]
    elif check.get("min_mean_diff") is not None \
            or check.get("min_changed_fraction") is not None:
        max_diff = 255.0
    else:
        max_diff = 2.0
    evidence = {"path": after, "before": before, "after": after,
                "max_mean_diff": max_diff}
    failures = []
    for label, path in (("before", before), ("after", after)):
        if not os.path.isfile(path):
            failures.append(f"{label} image does not exist: {path}")
    if failures:
        return evidence, failures
    from .visual import MAX_IMAGE_BYTES
    for label, path in (("before", before), ("after", after)):
        evidence[f"{label}_bytes"] = os.path.getsize(path)
        if evidence[f"{label}_bytes"] > MAX_IMAGE_BYTES:
            # Same 64MiB proof cap as image/screenshot: either
            # side padded with a 65MiB tEXt chunk PASSed the
            # diff while carrying ancillary payload no verdict
            # judged. Fail before hashing/decoding either side.
            failures.append(
                f"{label} image is {evidence[f'{label}_bytes']} "
                f"bytes, over the "
                f"{MAX_IMAGE_BYTES // (1024 * 1024)}MiB image "
                f"limit; strip ancillary chunks "
                f"(tEXt/iTXt/EXIF/XMP) or shrink the image")
    if failures:
        return evidence, failures
    keys_before = (_stable_file_key(before),
                   _stable_file_key(after))
    evidence["before_sha256"] = _sha256(before)
    evidence["after_sha256"] = _sha256(after)
    if _same_file(before, after):
        return evidence, [f"diff before and after are the same file "
                          f"({before}); a diff against itself proves "
                          f"nothing"]
    for label, path in (("before", before), ("after", after)):
        dims = _image_dimensions(path)
        if dims:
            mismatch = _format_extension_mismatch(path, dims[2])
            if mismatch:
                failures.append(f"{label} {mismatch}")
            from .visual import trailing_data_bytes
            trailing = trailing_data_bytes(path, dims[2])
            if trailing:
                failures.append(
                    f"{label} image has {trailing} bytes of "
                    f"trailing data after the {dims[2]} logical "
                    f"end (appended script/archive/second image); "
                    f"the diff does not judge the whole file")
            from .visual import leading_data_bytes
            leading = leading_data_bytes(path, dims[2])
            if leading:
                failures.append(
                    f"{label} image has {leading} bytes of "
                    f"leading data before the {dims[2]} signature "
                    f"(prepended script/archive); the diff does "
                    f"not judge the whole file")
            if dims[2] == "svg" and _svg_active_content(path):
                failures.append(
                    f"{label} svg carries script, event handlers, "
                    f"or external references; the decoder renders "
                    f"none of that, so the diff is not what a "
                    f"browser shows")
            structure = _image_structure_failure(path, dims[2])
            if structure:
                failures.append(f"{label} {structure}")
    min_diff = check.get("min_mean_diff")
    min_changed = check.get("min_changed_fraction")
    # Trivial bounds (the claim layer rejects these shapes; the
    # runner defends too): a min of 0 asserts no change, and a
    # max of 255 / changed-fraction 1 bounds nothing. The two
    # trivial max bounds used to rescue each other --
    # {max_mean_diff: 255, max_changed_fraction: 1} passed any
    # pair of images in both layers. With a positive min bound
    # a 255 max is the documented prove-a-change form, and
    # same_dimensions alone is a real (if narrow) assertion.
    if min_diff is not None and not min_diff > 0:
        failures.append(
            "diff min_mean_diff 0 is trivial (identical images "
            "pass); set a positive bound or omit it")
    if min_changed is not None and not min_changed > 0:
        failures.append(
            "diff min_changed_fraction 0 is trivial (identical "
            "images pass); set a positive bound or omit it")
    max_changed = check.get("max_changed_fraction")
    has_real_bound = (
        (check.get("max_mean_diff") is not None and max_diff < 255)
        or (max_changed is not None and max_changed < 1)
        or (min_diff and min_diff > 0)
        or (min_changed and min_changed > 0))
    if not has_real_bound \
            and check.get("same_dimensions") is None \
            and (check.get("max_mean_diff") is not None
                 or max_changed is not None):
        failures.append(
            "diff bounds are trivial (max_mean_diff 255 / "
            "max_changed_fraction 1 pass any two images); set a "
            "real match bound, or min_mean_diff/"
            "min_changed_fraction to prove a change")
    out_diff = None
    if bundle_dir:
        os.makedirs(bundle_dir, exist_ok=True)
        stem = os.path.splitext(os.path.basename(after))[0]
        # Two diff checks whose after-images share a stem
        # (a/shot.png, b/shot.png) used to write the same
        # diff-shot.png: the second overwrote the first check's
        # evidence while both receipts pointed at it. The input
        # paths hash into the name, so distinct pairs keep
        # distinct evidence and a re-run of the same pair
        # refreshes its own.
        pair = hashlib.sha256(
            (os.path.abspath(before) + "\0"
             + os.path.abspath(after)).encode()).hexdigest()[:8]
        out_diff = os.path.join(bundle_dir,
                                f"diff-{stem}-{pair}.png")
        while _same_file(out_diff, before) \
                or _same_file(out_diff, after):
            # The diff image must not overwrite its own inputs.
            stem2, ext = os.path.splitext(out_diff)
            out_diff = stem2 + "-evidence" + ext
        out_diff = _claim_evidence_path(out_diff)
    result = diff_images(before, after, out_diff=out_diff,
                         max_mean_diff=max_diff)
    for key in ("mean_diff", "max_diff", "identical", "dimensions_a",
                "dimensions_b", "same_dimensions", "diff_image",
                "animated_a", "animated_b", "frames_compared",
                "changed_fraction", "blank_a", "blank_b",
                "sampled_dimensions", "color_profile_differs",
                "embedded_thumbnail_differs",
                "pixel_aspect_differs", "sample_aspect_ratio_a",
                "sample_aspect_ratio_b", "display_aspect_ratio_a",
                "display_aspect_ratio_b", "diff_image_sha256",
                "frames_total_a", "frames_total_b", "pages_a",
                "pages_b", "duration_a",
                "duration_b", "loop_a", "loop_b"):
        if key in result:
            evidence[key] = result[key]
    if "mean_diff" not in result:
        return evidence, failures + [
            result.get("error", "image diff failed")]
    if result.get("color_profile_differs"):
        # Same decoded pixels, different PNG colour chunks /
        # JPEG ICC profile: colour-managed viewers render the
        # pair differently, so a pixel diff of 0 is not proof
        # they look the same (and a change claim measured 0).
        failures.append(
            "colour profile/gamma metadata differs between "
            "before and after (PNG gAMA/cHRM/iCCP/sRGB/cICP, "
            "JPEG/WebP/TIFF/BMP ICC, or AVIF/HEIF colr); the "
            "decoder ignores it but colour-managed "
            "viewers do not, so the pixel diff does not prove "
            "the images look the same")
    if result.get("embedded_thumbnail_differs"):
        # Same main pixels, different embedded preview: file
        # managers show the EXIF/JFIF thumbnail, so the pair's
        # previews disagree while the pixel diff reads 0.
        failures.append(
            "embedded thumbnail differs between before and "
            "after (EXIF/JFIF preview); file managers show the "
            "thumbnail, not the main image, so the pixel diff "
            "does not prove the images look the same — strip "
            "or regenerate the embedded thumbnail")
    if result.get("pixel_aspect_differs"):
        # Same decoded pixels, different pixel aspect: one side
        # displays stretched (PNG pHYs/JFIF density/GIF aspect/
        # TIFF resolution/BMP ppm/AVIF pasp), so a pixel diff
        # of 0 is not proof they look the same.
        failures.append(
            "pixel aspect differs between before and after "
            "(non-square pixels: PNG pHYs, JFIF density, GIF "
            "aspect, TIFF resolution, BMP ppm, or AVIF pasp); "
            "the decoder ignores it but honouring viewers "
            "stretch one side, so the pixel diff does not "
            "prove the images look the same")
    mean = result["mean_diff"]
    if mean > max_diff:
        failures.append(f"images differ too much: mean diff {mean} "
                        f"> max_mean_diff {max_diff}")
    if min_diff is not None:
        evidence["min_mean_diff"] = min_diff
        if mean < min_diff:
            failures.append(f"images barely changed: mean diff {mean} "
                            f"< min_mean_diff {min_diff} "
                            f"(claimed change is not visible)")
    changed = result.get("changed_fraction", 0.0)
    for field_name, bound, wording in (
            ("max_changed_fraction", check.get("max_changed_fraction"),
             "more pixels changed than claimed"),
            ("min_changed_fraction", min_changed,
             "fewer pixels changed than claimed")):
        if bound is None:
            continue
        evidence[field_name] = bound
        if field_name.startswith("max") and changed > bound:
            failures.append(
                f"changed fraction {changed} > {field_name} "
                f"{bound} ({wording}; a small region changing "
                f"completely barely moves the mean diff)")
        if field_name.startswith("min") and changed < bound:
            failures.append(
                f"changed fraction {changed} < {field_name} "
                f"{bound} ({wording}; a global tint shift is not "
                f"a visible change)")
    if check.get("same_dimensions") is True \
            and not result.get("same_dimensions"):
        failures.append(f"dimensions differ: before "
                        f"{result.get('dimensions_a')} vs after "
                        f"{result.get('dimensions_b')}")
    if check.get("same_dimensions") is False \
            and result.get("same_dimensions"):
        failures.append(
            f"dimensions are the same "
            f"({result.get('dimensions_a')}) but claim says they "
            f"differ (same_dimensions: false)")
    if result.get("blank_a") and result.get("blank_b") \
            and not (min_diff and min_diff > 0) \
            and not (min_changed and min_changed > 0):
        # Two blank images match trivially and prove nothing
        # about content (the image check rejects blank evidence
        # outright). A change claim between two solid colours
        # still passes via its min bound.
        failures.append(
            "both images are blank/near-blank; their match "
            "proves nothing about content")
    if (_stable_file_key(before),
                _stable_file_key(after)) != keys_before:
        failures.append(
            "diff input changed during the check (hashes and "
            "diff may describe different versions; re-run)")
    return evidence, failures
