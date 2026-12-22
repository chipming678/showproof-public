"""Loop 293 (IMAGE round 10): thumbnail identity + structure lies.

Bugs proven before fixing:
- Embedded thumbnail differed, diff said identical: two JPEGs
  with the same main pixels but different EXIF thumbnails (one
  the real shot, one blank) -- or a JFIF thumbnail recoloured,
  or a thumbnail against none -- measured mean 0,
  identical=True and PASSed, while file managers show the
  preview, not the main image. Now `embedded_thumbnail_differs`
  fails the diff and blocks identical; the image check records
  `embedded_thumbnail_sha256`; the screenshot baseline records
  the flag without failing (a capture has no preview, so a
  camera-JPEG baseline would always differ there).
- PNG structure viewers reject PASSed on ffmpeg's leniency:
  unknown critical chunk, duplicate PLTE/gAMA/sRGB (the second
  PLTE silently recoloured the judged pixels), gAMA after
  IDAT, palette image with no PLTE or PLTE after IDAT, tRNS
  in an alpha image, hIST without PLTE, malformed
  gAMA/cHRM/sRGB/cICP/sBIT/bKGD/pHYs/PLTE lengths and values,
  IHDR filter method 1 and invalid bit-depth/colour-type
  pairs, APNG dispose_op 9.
- Bogus ICC profiles PASSed: a PNG iCCP / JPEG ICC_PROFILE
  payload that is not an ICC profile at all (no 'acsp', lying
  size field, missing/duplicated JPEG segment) claimed a
  colour space no colour-managed viewer applies.
- GIF frame rects escaping the canvas (or zero-size) PASSed;
  APNG/WebP rect escape already failed.

Probed sound (pinned): concealed truncation with terminator
appended (GIF trailer / WebP RIFF size fixed / BMP/TIFF cut)
already fails decode; the JPEG EOI form only failed where
ffmpeg logged the concealment -- CI's build concealed it
silently and PASSed, so sequential JPEG scans are now judged
structurally (MCU count Huffman-decoded, see
_jpeg_scan_error); fully transparent
colourful, single pixel, LSB-only and faint (range 15)
images fail not-blank; SVG external font/CSS-content/use
fails active-content, opacity-0/display-none content fails
blank; shifted-by-1px diff is not identical; valid palette
PNG, suggested PLTE in RGBA, unknown ancillary chunk, and
eXIf orientation before/after IDAT agree.
"""
import os
import shutil
import struct
import subprocess
import sys
import zlib

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.checks import run_check  # noqa: E402

pytestmark = pytest.mark.skipif(
    not shutil.which("ffmpeg") or not shutil.which("ffprobe"),
    reason="ffmpeg/ffprobe required")

W, H = 200, 150


def _chunk(tag, data):
    return (struct.pack(">I", len(data)) + tag + data
            + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))


def _rows(rect=True):
    out = b""
    for y in range(H):
        row = b"\x00"
        for x in range(W):
            row += bytes((200, 30, 30, 255)) \
                if rect and 20 <= x < 120 and 20 <= y < 100 \
                else bytes((255, 255, 255, 255))
        out += row
    return zlib.compress(out)


def _png(extra=b"", after=b"", ctype=6, depth=8, filt=0, idat=None):
    return (b"\x89PNG\r\n\x1a\n"
            + _chunk(b"IHDR", struct.pack(
                ">IIBBBBB", W, H, depth, ctype, 0, filt, 0))
            + extra
            + _chunk(b"IDAT", _rows() if idat is None else idat)
            + after + _chunk(b"IEND", b""))


def _image(tmp_path, name, **extra):
    return run_check({"type": "image", "path": name, **extra},
                     base_dir=str(tmp_path), bundle_dir=None)


def _diff(tmp_path, before, after):
    return run_check({"type": "diff", "before": before,
                      "after": after},
                     base_dir=str(tmp_path), bundle_dir=None)


def _ffmpeg(args):
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error",
                    "-y"] + args, check=True, capture_output=True,
                   timeout=120)


@pytest.fixture
def good(tmp_path):
    (tmp_path / "good.png").write_bytes(_png())
    _ffmpeg(["-i", str(tmp_path / "good.png"),
             str(tmp_path / "good.jpg")])
    _ffmpeg(["-i", str(tmp_path / "good.png"),
             str(tmp_path / "good.gif")])
    return tmp_path


def _icc_profile():
    profile = bytearray(132)
    struct.pack_into(">I", profile, 0, 132)
    profile[36:40] = b"acsp"
    return bytes(profile)


# ------------------------------------------------- embedded thumbnail --

def _jpeg_with_thumb(main, thumb):
    tiff = b"II*\x00\x08\x00\x00\x00"
    tiff += (struct.pack("<H", 1)
             + struct.pack("<HHI", 274, 3, 1)
             + struct.pack("<H", 1) + b"\x00\x00"
             + struct.pack("<I", 26))
    tiff += struct.pack("<H", 2)
    tiff += struct.pack("<HHII", 513, 4, 1, 56)
    tiff += struct.pack("<HHII", 514, 4, 1, len(thumb))
    tiff += struct.pack("<I", 0)
    payload = b"Exif\x00\x00" + tiff + thumb
    return (main[:2]
            + b"\xff\xe1" + struct.pack(">H", len(payload) + 2)
            + payload + main[2:])


def test_embedded_thumbnail_differs_fails_diff(good):
    jpg = (good / "good.jpg").read_bytes()
    (good / "blank.png").write_bytes(_png(idat=_rows(rect=False)))
    _ffmpeg(["-i", str(good / "blank.png"), str(good / "blank.jpg")])
    blank = (good / "blank.jpg").read_bytes()
    (good / "thumb-real.jpg").write_bytes(_jpeg_with_thumb(jpg, jpg))
    (good / "thumb-blank.jpg").write_bytes(
        _jpeg_with_thumb(jpg, blank))
    # Same main pixels, different preview: not a match.
    result = _diff(good, "thumb-real.jpg", "thumb-blank.jpg")
    assert not result.passed
    assert result.evidence["mean_diff"] == 0.0
    assert result.evidence["identical"] is False
    assert result.evidence["embedded_thumbnail_differs"] is True
    assert any("embedded thumbnail" in f for f in result.failures)
    # Thumbnail against none differs too.
    result = _diff(good, "good.jpg", "thumb-blank.jpg")
    assert not result.passed
    assert result.evidence["embedded_thumbnail_differs"] is True
    # Same thumbnail both sides: identity stands.
    (good / "thumb-real2.jpg").write_bytes(
        _jpeg_with_thumb(jpg, jpg))
    result = _diff(good, "thumb-real.jpg", "thumb-real2.jpg")
    assert result.passed, result.failures
    assert result.evidence["identical"] is True
    # Image evidence names the preview hash.
    result = _image(good, "thumb-blank.jpg")
    assert result.passed, result.failures
    assert result.evidence["embedded_thumbnail_sha256"]
    result = _image(good, "good.jpg")
    assert "embedded_thumbnail_sha256" not in result.evidence
    # Baseline records the flag; the main-image claim stands.
    result = run_check(
        {"type": "screenshot", "path": "good.jpg",
         "baseline": "thumb-blank.jpg"},
        base_dir=str(good), bundle_dir=None)
    assert result.evidence[
        "baseline_embedded_thumbnail_differs"] is True
    assert not any("thumbnail" in f for f in result.failures)


def test_jfif_thumbnail_differs_fails_diff(good):
    jpg = (good / "good.jpg").read_bytes()

    def jfif(rgb):
        payload = (b"JFIF\x00\x01\x01\x00"
                   + struct.pack(">HH", 1, 1) + bytes([2, 2]) + rgb)
        return (jpg[:2] + b"\xff\xe0"
                + struct.pack(">H", len(payload) + 2)
                + payload + jpg[2:])

    (good / "jfif-red.jpg").write_bytes(jfif(bytes([255, 0, 0] * 4)))
    (good / "jfif-blue.jpg").write_bytes(jfif(bytes([0, 0, 255] * 4)))
    result = _diff(good, "jfif-red.jpg", "jfif-blue.jpg")
    assert not result.passed
    assert result.evidence["identical"] is False
    assert result.evidence["embedded_thumbnail_differs"] is True


# ------------------------------------------------------- PNG structure --

_PAL_ROWS = zlib.compress(
    b"".join(b"\x00" + bytes([1] * 100 + [0] * 100)
             for _ in range(H)))
_PAL = _chunk(b"PLTE", bytes([255, 255, 255, 200, 30, 30]))


@pytest.mark.parametrize("name,data,needle", [
    ("unknown-critical.png",
     _png(extra=_chunk(b"ABCD", b"hello")), "unknown critical"),
    ("gama-dup.png",
     _png(extra=_chunk(b"gAMA", struct.pack(">I", 45455))
          + _chunk(b"gAMA", struct.pack(">I", 1000))),
     "duplicate gAMA"),
    ("gama-after.png",
     _png(after=_chunk(b"gAMA", struct.pack(">I", 1000))),
     "gAMA chunk appears after IDAT"),
    ("gama-zero.png",
     _png(extra=_chunk(b"gAMA", struct.pack(">I", 0))),
     "not a positive gamma"),
    ("srgb-bad.png", _png(extra=_chunk(b"sRGB", b"\x09")),
     "rendering intent"),
    ("cicp-bad.png",
     _png(extra=_chunk(b"cICP", bytes([9, 16, 0, 255]))),
     "cICP"),
    ("chrm-short.png", _png(extra=_chunk(b"cHRM", b"\x00" * 10)),
     "cHRM chunk is not 32"),
    ("sbit-bad.png",
     _png(extra=_chunk(b"sBIT", bytes([9, 9, 9, 9]))), "sBIT"),
    ("bkgd-short.png", _png(extra=_chunk(b"bKGD", b"\x00")),
     "bKGD"),
    ("phys-unit.png",
     _png(extra=_chunk(b"pHYs", struct.pack(">IIB", 2835, 2835, 2))),
     "pHYs"),
    ("trns-alpha.png", _png(extra=_chunk(b"tRNS", b"\x00\x00")),
     "tRNS chunk in an alpha image"),
    ("hist-noplte.png",
     _png(extra=_chunk(b"hIST", struct.pack(">H", 5))),
     "hIST chunk without"),
    ("plte-odd.png",
     _png(extra=_chunk(b"PLTE", bytes([1, 2, 3, 4]))),
     "PLTE length"),
    ("pal-noplte.png", _png(ctype=3, idat=_PAL_ROWS),
     "no PLTE chunk"),
    ("pal-after.png",
     _png(ctype=3, idat=_PAL_ROWS, after=_PAL),
     "PLTE chunk appears after IDAT"),
    ("pal-dup.png",
     _png(ctype=3, idat=_PAL_ROWS,
          extra=_PAL + _chunk(b"PLTE", bytes(6))),
     "duplicate PLTE"),
    ("filt1.png", _png(filt=1), "compression/filter/interlace"),
    ("depth3.png", _png(depth=3), "bit depth 3"),
])
def test_png_structure_lies_fail(good, name, data, needle):
    (good / name).write_bytes(data)
    result = _image(good, name)
    assert not result.passed, name
    assert any(needle in f for f in result.failures), \
        (name, result.failures)


def test_png_structure_sound_pins(good):
    # Valid palette, suggested PLTE in RGBA, unknown ancillary.
    (good / "pal.png").write_bytes(
        _png(ctype=3, idat=_PAL_ROWS, extra=_PAL))
    (good / "suggested.png").write_bytes(_png(extra=_PAL))
    (good / "ancillary.png").write_bytes(
        _png(extra=_chunk(b"abCD", b"hello")))
    (good / "valid-colour.png").write_bytes(_png(extra=(
        _chunk(b"gAMA", struct.pack(">I", 45455))
        + _chunk(b"sRGB", b"\x00")
        + _chunk(b"pHYs", struct.pack(">IIB", 2835, 2835, 1)))))
    for name in ("pal.png", "suggested.png", "ancillary.png",
                 "valid-colour.png"):
        result = _image(good, name)
        assert result.passed, (name, result.failures)
    # Diff side parity: a structure lie fails the diff too.
    (good / "gama-after.png").write_bytes(
        _png(after=_chunk(b"gAMA", struct.pack(">I", 1000))))
    result = _diff(good, "good.png", "gama-after.png")
    assert not result.passed
    assert any("gAMA" in f for f in result.failures)


def test_apng_dispose_lie_fails(good):
    seq = 0
    out = (b"\x89PNG\r\n\x1a\n"
           + _chunk(b"IHDR", struct.pack(
               ">IIBBBBB", W, H, 8, 6, 0, 0, 0))
           + _chunk(b"acTL", struct.pack(">II", 2, 0)))
    for content in (False, True):
        out += _chunk(b"fcTL", struct.pack(
            ">IIIIIHHBB", seq, W, H, 0, 0, 1, 2, 9, 0))
        seq += 1
        if content:
            out += _chunk(b"fdAT", struct.pack(">I", seq) + _rows())
            seq += 1
        else:
            out += _chunk(b"IDAT", _rows(rect=False))
    (good / "dispose9.png").write_bytes(out + _chunk(b"IEND", b""))
    result = _image(good, "dispose9.png")
    assert not result.passed
    assert any("dispose/blend" in f for f in result.failures)


# ------------------------------------------------------------ bogus ICC --

def test_bogus_icc_profiles_fail(good):
    (good / "iccp-bogus.png").write_bytes(_png(extra=_chunk(
        b"iCCP", b"fake\x00\x00" + zlib.compress(b"not a profile" * 20))))
    result = _image(good, "iccp-bogus.png")
    assert not result.passed
    assert any("iCCP" in f and "icc profile" in f
               for f in result.failures)
    # A structurally real profile passes; duplicating it fails.
    iccp = _chunk(b"iCCP", b"real\x00\x00"
                  + zlib.compress(_icc_profile()))
    (good / "iccp-real.png").write_bytes(_png(extra=iccp))
    result = _image(good, "iccp-real.png")
    assert result.passed, result.failures
    (good / "iccp-dup.png").write_bytes(_png(extra=iccp + iccp))
    result = _image(good, "iccp-dup.png")
    assert not result.passed
    assert any("duplicate iCCP" in f for f in result.failures)
    # JPEG APP2: bogus payload, and a split profile missing a part.
    jpg = (good / "good.jpg").read_bytes()

    def app2(payload):
        return (b"\xff\xe2" + struct.pack(">H", len(payload) + 2)
                + payload)

    (good / "icc-bogus.jpg").write_bytes(
        jpg[:2] + app2(b"ICC_PROFILE\x00\x01\x01" + b"x" * 130)
        + jpg[2:])
    result = _image(good, "icc-bogus.jpg")
    assert not result.passed
    assert any("icc profile" in f for f in result.failures)
    profile = _icc_profile()
    (good / "icc-part.jpg").write_bytes(
        jpg[:2] + app2(b"ICC_PROFILE\x00\x01\x02" + profile[:66])
        + jpg[2:])
    result = _image(good, "icc-part.jpg")
    assert not result.passed
    assert any("missing segment" in f for f in result.failures)
    (good / "icc-real.jpg").write_bytes(
        jpg[:2]
        + app2(b"ICC_PROFILE\x00\x01\x02" + profile[:66])
        + app2(b"ICC_PROFILE\x00\x02\x02" + profile[66:])
        + jpg[2:])
    result = _image(good, "icc-real.jpg")
    assert result.passed, result.failures


# ------------------------------------------------------------- GIF rect --

def test_gif_frame_rect_escape_fails(good):
    gif = bytearray((good / "good.gif").read_bytes())
    at = gif.find(b",")
    for name, rect in (("escape.gif", (150, 100, W, H)),
                       ("bigframe.gif", (0, 0, 400, 300)),
                       ("zero.gif", (0, 0, 0, 0))):
        data = bytearray(gif)
        struct.pack_into("<HHHH", data, at + 1, *rect)
        (good / name).write_bytes(bytes(data))
        result = _image(good, name)
        assert not result.passed, name
        assert any("frame rectangle" in f
                   for f in result.failures), (name, result.failures)
    result = _image(good, "good.gif")
    assert result.passed, result.failures


# ------------------------------------------------------------ pinned sound --

def test_concealed_truncation_pins(good):
    jpg = (good / "good.jpg").read_bytes()
    (good / "trunc.jpg").write_bytes(
        jpg[:len(jpg) // 2] + b"\xff\xd9")
    gif = (good / "good.gif").read_bytes()
    (good / "trunc.gif").write_bytes(gif[:len(gif) // 2] + b"\x00;")
    for name in ("trunc.jpg", "trunc.gif"):
        result = _image(good, name)
        assert not result.passed, name
    # The JPEG verdict must come from the structure gate, not
    # ffmpeg's error log: CI's ffmpeg conceals the missing
    # rows silently, so a decode-only failure is build luck.
    result = _image(good, "trunc.jpg")
    assert any("scan data ends" in f for f in result.failures), \
        result.failures
    result = _image(good, "good.jpg")
    assert result.passed, result.failures


def test_near_blank_and_alpha_pins(good):
    def rgba(name, fn):
        rows = b""
        for y in range(H):
            row = b"\x00"
            for x in range(W):
                row += bytes(fn(x, y))
            rows += row
        (good / name).write_bytes(
            _png(idat=zlib.compress(rows)))

    rgba("alpha0.png", lambda x, y: (200, 30, 30, 0)
         if x < 120 else (255, 255, 255, 0))
    rgba("onepx.png", lambda x, y: (0, 0, 0, 255)
         if (x, y) == (100, 75) else (255, 255, 255, 255))
    rgba("lsb.png", lambda x, y: (254, 254, 254, 255)
         if 20 <= x < 120 and 20 <= y < 100
         else (255, 255, 255, 255))
    for name in ("alpha0.png", "onepx.png", "lsb.png"):
        result = _image(good, name)
        assert not result.passed, name
        assert any("blank" in f for f in result.failures)


def test_svg_active_and_invisible_pins(good):
    def svg(body):
        return ('<svg xmlns="http://www.w3.org/2000/svg" '
                'width="200" height="150" viewBox="0 0 200 150">'
                + body + "</svg>").encode()

    (good / "font.svg").write_bytes(svg(
        "<style>@font-face{font-family:x;"
        "src:url(https://example.com/f.woff)}</style>"
        '<rect width="200" height="150" fill="red"/>'))
    result = _image(good, "font.svg")
    assert not result.passed
    assert any("external" in f for f in result.failures)
    (good / "invisible.svg").write_bytes(svg(
        '<rect width="200" height="150" fill="white"/>'
        '<g opacity="0"><rect x="20" y="20" width="100" '
        'height="80" fill="red"/></g>'))
    result = _image(good, "invisible.svg")
    assert not result.passed
    assert any("blank" in f for f in result.failures)


def test_shifted_diff_not_identical(good):
    _ffmpeg(["-i", str(good / "good.png"), "-vf",
             "crop=199:150:1:0,pad=200:150:0:0:white",
             str(good / "shifted.png")])
    result = _diff(good, "good.png", "shifted.png")
    assert result.evidence["identical"] is False
    assert result.evidence["mean_diff"] > 0
