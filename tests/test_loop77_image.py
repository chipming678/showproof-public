"""Loop cycle 77 (IMAGE adversarial round 4).

Bugs pinned here (all reproduced before the fix):
- Blank metrics downscaled by nearest-neighbour, which aliases:
  a 1px black/white dither (visually uniform grey) measured
  stdev 127.5 / content fraction 0.5 and PASSED not-blank at
  800x600 and 1600x1200 while measuring stdev 0 at 1280x960 —
  same picture, verdict by stride parity. 100 3x3 dots parked
  on the sampled positions of a 4000x3000 white image (true
  content fraction 0.0075%) measured 0.13% and passed. Blank
  metrics now area-average like the diff check already did;
  +-20 noise grain over a flat field averages to blank too.
- SVG active-content scan was literal: href="java&#115;cript:"
  and a tab entity inside the scheme passed (entities are legal
  in XML attribute values, browsers decode them and strip
  tab/newline from URLs), and SMIL <set>/<animate> retargeting
  href at an external file passed — the decoder renders one
  arbitrary state, a browser plays the timeline and fetches.
  SMIL/handler/listener now fail like script; href/src values
  are entity-decoded before the scheme check.
- PNG bytes named .svgz/.jpe passed (unknown extension); both
  are known image extensions now.
- Image evidence did not record the size blank metrics ran at,
  the animation frame total behind frames_sampled, or the
  colour-profile/gamma signature raw-pixel metrics ignore.
  sampled_dimensions / frames_total / color_profile recorded.
"""
import gzip
import io
import os
import shutil
import struct
import subprocess
import sys
import zipfile
import zlib

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.checks import run_check  # noqa: E402

pytestmark = pytest.mark.skipif(
    not shutil.which("ffmpeg") or not shutil.which("ffprobe"),
    reason="ffmpeg/ffprobe required")

W = b"\xff\xff\xff\xff"
B = b"\x00\x00\x00\xff"


def _chunk(tag, data):
    return (struct.pack(">I", len(data)) + tag + data
            + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))


def _png(path, width, height, row, extra=b"", trailer=b""):
    rows = b"".join(b"\x00" + row(y) for y in range(height))
    data = (b"\x89PNG\r\n\x1a\n"
            + _chunk(b"IHDR", struct.pack(">IIBBBBB", width, height,
                                          8, 6, 0, 0, 0))
            + extra + _chunk(b"IDAT", zlib.compress(rows))
            + _chunk(b"IEND", b"") + trailer)
    with open(path, "wb") as fh:
        fh.write(data)
    return str(path)


def _rect_row(width, x0=40, x1=340, y0=40, y1=240):
    def row(y):
        if y0 <= y < y1:
            return W * x0 + B * (x1 - x0) + W * (width - x1)
        return W * width
    return row


def _image(tmp_path, name, **kw):
    return run_check({"type": "image", "path": name, **kw},
                     base_dir=str(tmp_path))


# ------------------------------------------------- sampling aliasing

@pytest.mark.parametrize("width,height", [(1600, 1200), (1280, 960)])
def test_1px_dither_in_large_image_is_blank(tmp_path, width, height):
    # Dither far below judged size averages to flat grey; a
    # 512px checkerboard is real texture and still passes
    # (loop5 semantics, pinned in test_real_content... below).
    even = (B + W) * (width // 2)
    odd = (W + B) * (width // 2)
    _png(tmp_path / "dither.png", width, height,
         lambda y: even if y % 2 else odd)
    result = _image(tmp_path, "dither.png")
    assert not result.passed
    assert "blank" in " ".join(result.failures)
    assert result.evidence["content_fraction"] == 0.0


def test_dots_parked_on_sample_positions_are_blank(tmp_path):
    # 100 3x3 dots at the old neighbour-sample centres of a
    # 4000x3000 white image: true content fraction 0.0075%.
    dots = {}
    for i in range(100):
        cx = int((i % 20 + 0.5) * 12.5)
        cy = int((i // 20 + 0.5) * 12.5)
        for oy in (-1, 0, 1):
            dots.setdefault(cy + oy, []).append(cx)

    def row(y):
        buf = bytearray(W * 4000)
        for cx in dots.get(y, ()):
            buf[(cx - 1) * 4:(cx + 2) * 4] = B * 3
        return bytes(buf)
    _png(tmp_path / "dots.png", 4000, 3000, row)
    result = _image(tmp_path, "dots.png", min_width=4000)
    assert not result.passed
    assert "blank" in " ".join(result.failures)


def test_real_content_survives_area_averaging(tmp_path):
    # Large image, sparse login-page layout, thin text lines:
    # area averaging must not flatten genuine content to blank.
    _png(tmp_path / "big.png", 4000, 3000,
         _rect_row(4000, 1000, 1800, 500, 1100))
    _png(tmp_path / "login.png", 1920, 1080,
         lambda y: (W * 800 + B * 300 + W * 820)
         if 500 <= y < 560 or 200 <= y < 240 else W * 1920)
    _png(tmp_path / "corner.png", 800, 600,
         _rect_row(800, 0, 20, 0, 20))
    even = (B + W) * 256
    odd = (W + B) * 256
    _png(tmp_path / "checker512.png", 512, 512,
         lambda y: even if y % 2 else odd)
    for name in ("big.png", "login.png", "corner.png"):
        result = _image(tmp_path, name)
        assert result.passed, (name, result.failures)
    # A 1px checkerboard survives area averaging as texture,
    # but it is a test pattern, not picture content.
    result = _image(tmp_path, "checker512.png")
    assert not result.passed, result.evidence
    assert result.evidence["pattern_kind"] == "checkerboard"


# ------------------------------------------------------------ SVG

_RECT = '<rect x="40" y="40" width="300" height="200" fill="black"/>'


def _svg(tmp_path, name, body):
    path = tmp_path / name
    path.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" '
        'xmlns:xlink="http://www.w3.org/1999/xlink" '
        'width="800" height="600">' + body + "</svg>")
    return name


@pytest.mark.parametrize("name,body", [
    ("entity-js", '<a href="java&#115;cript:alert(1)">'
                  + _RECT + "</a>"),
    ("tab-js", '<a href="jav&#x09;ascript:alert(1)">'
               + _RECT + "</a>"),
    ("colon-js", '<a href="javascript&#58;alert(1)">'
                 + _RECT + "</a>"),
    ("set-href", _RECT + '<image width="800" height="600">'
                 '<set attributeName="href" '
                 'to="https://example.com/x.png"/></image>'),
    ("animate-href", _RECT + '<image width="800" height="600">'
                     '<animate attributeName="href" '
                     'values="https://example.com/x.png" '
                     'dur="1s"/></image>'),
    ("animate-fill", '<rect width="800" height="600" fill="white">'
                     '<animate attributeName="fill" '
                     'values="white;black" dur="10s" '
                     'repeatCount="indefinite"/></rect>' + _RECT),
    ("animate-transform", _RECT + "<animateTransform "
                          'attributeName="transform" type="rotate" '
                          'from="0" to="360" dur="1s"/>'),
    ("handler", '<rect width="300" height="200" fill="black">'
                '<handler ev:event="load" '
                'xmlns:ev="http://www.w3.org/2001/xml-events">'
                "alert(1)</handler></rect>"),
    ("entity-import", "<style>@&#105;mport "
                      '"https://example.com/x.css";</style>'
                      + _RECT),
])
def test_svg_obfuscated_active_content_fails(tmp_path, name, body):
    result = _image(tmp_path, _svg(tmp_path, f"{name}.svg", body))
    assert not result.passed, name
    assert "svg carries" in " ".join(result.failures)
    # The same file must not pass as a screenshot still either.
    result = run_check({"type": "screenshot",
                        "path": f"{name}.svg"},
                       base_dir=str(tmp_path))
    assert not result.passed, name


def test_svg_clean_still_passes(tmp_path):
    body = ('<defs><linearGradient id="g">'
            '<stop offset="0" stop-color="black"/></linearGradient>'
            '</defs><a href="https://example.com/">'
            '<rect x="40" y="40" width="300" height="200" '
            'fill="url(#g)"/></a>')
    result = _image(tmp_path, _svg(tmp_path, "clean.svg", body))
    assert result.passed, result.failures


# ------------------------------------------- format lies / polyglot

def test_png_named_svgz_or_jpe_fails(tmp_path):
    _png(tmp_path / "real.png", 800, 600, _rect_row(800))
    for name in ("lie.svgz", "lie.jpe"):
        shutil.copy(tmp_path / "real.png", tmp_path / name)
        result = _image(tmp_path, name)
        assert not result.passed, name
        assert "format is png" in " ".join(result.failures)
    # Honest gzipped SVG still passes as svg.
    (tmp_path / "img.svgz").write_bytes(gzip.compress(
        b'<svg xmlns="http://www.w3.org/2000/svg" width="800" '
        b'height="600"><rect x="40" y="40" width="300" '
        b'height="200" fill="black"/></svg>'))
    result = _image(tmp_path, "img.svgz")
    assert result.passed, result.failures
    assert result.evidence["format"] == "svg"


@pytest.mark.parametrize("ext,codec", [("webp", "libwebp"),
                                       ("tiff", "tiff"),
                                       ("bmp", "bmp")])
def test_other_formats_named_png_fail(tmp_path, ext, codec):
    subprocess.run(
        ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
         "-f", "lavfi", "-i", "color=c=white:s=800x600",
         "-vf", "drawbox=x=40:y=40:w=300:h=200:color=black:t=fill",
         "-frames:v", "1", "-c:v", codec, str(tmp_path / f"r.{ext}")],
        check=True, capture_output=True, timeout=120)
    shutil.copy(tmp_path / f"r.{ext}", tmp_path / "lie.png")
    result = _image(tmp_path, "lie.png")
    assert not result.passed
    assert f"format is {ext}" in " ".join(result.failures)
    result = _image(tmp_path, f"r.{ext}")
    assert result.passed, result.failures


def test_png_with_appended_zip_fails(tmp_path):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("evil.txt", "hi")
    _png(tmp_path / "poly.png", 800, 600, _rect_row(800),
         trailer=buf.getvalue())
    result = _image(tmp_path, "poly.png")
    assert not result.passed


# ------------------------------------- alpha / bit-depth sound pins

def test_palette_transparent_and_16bit_low_byte_are_blank(tmp_path):
    # Palette image: only index 0, fully transparent, palette red.
    rows = b"".join(b"\x00" + b"\x00" * 800 for _ in range(600))
    data = (b"\x89PNG\r\n\x1a\n"
            + _chunk(b"IHDR", struct.pack(">IIBBBBB", 800, 600,
                                          8, 3, 0, 0, 0))
            + _chunk(b"PLTE", bytes([255, 0, 0]))
            + _chunk(b"tRNS", bytes([0]))
            + _chunk(b"IDAT", zlib.compress(rows))
            + _chunk(b"IEND", b""))
    (tmp_path / "pal.png").write_bytes(data)
    result = _image(tmp_path, "pal.png")
    assert not result.passed
    # 16-bit checker differing only in the low byte: invisible.
    lo = struct.pack(">HHHH", 0x8000, 0x8000, 0x8000, 0xFFFF)
    hi = struct.pack(">HHHH", 0x80FF, 0x80FF, 0x80FF, 0xFFFF)
    rows = b"".join(
        b"\x00" + ((lo + hi) if y % 2 else (hi + lo)) * 400
        for y in range(600))
    data = (b"\x89PNG\r\n\x1a\n"
            + _chunk(b"IHDR", struct.pack(">IIBBBBB", 800, 600,
                                          16, 6, 0, 0, 0))
            + _chunk(b"IDAT", zlib.compress(rows))
            + _chunk(b"IEND", b""))
    (tmp_path / "low16.png").write_bytes(data)
    result = _image(tmp_path, "low16.png")
    assert not result.passed


# ------------------------------------------------------- evidence

def test_evidence_records_sampled_size_and_profile(tmp_path):
    _png(tmp_path / "plain.png", 800, 600, _rect_row(800))
    result = _image(tmp_path, "plain.png")
    assert result.passed, result.failures
    assert result.evidence["sampled_dimensions"] == [640, 480]
    assert result.evidence["color_profile"] == {
        "family": "png", "sha256": None}
    # Extreme gAMA: raw pixels pass, but the signature that a
    # colour-managed viewer would apply is in the receipt.
    _png(tmp_path / "gamma.png", 800, 600, _rect_row(800),
         extra=_chunk(b"gAMA", struct.pack(">I", 1000)))
    result = _image(tmp_path, "gamma.png")
    assert result.passed, result.failures
    assert result.evidence["color_profile"]["family"] == "png"
    assert result.evidence["color_profile"]["sha256"]


def test_evidence_records_animation_frame_total(tmp_path):
    subprocess.run(
        ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
         "-f", "lavfi", "-i", "color=c=white:s=800x600:r=2:d=2",
         "-vf", "drawbox=x=40:y=40:w=300:h=200:color=black:t=fill"
                ":enable='gte(n,2)'",
         "-c:v", "apng", "-plays", "0", "-f", "apng",
         str(tmp_path / "anim.png")],
        check=True, capture_output=True, timeout=120)
    result = _image(tmp_path, "anim.png")
    assert result.passed, result.failures
    assert result.evidence["animated"] is True
    assert result.evidence["frames_total"] == 4
    assert result.evidence["frames_sampled"] >= 1
