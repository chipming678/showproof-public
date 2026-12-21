"""Loop cycle 150 (IMAGE adversarial round 6).

Bugs pinned here (all reproduced before the fix):
- Animated JPEG XL probes as codec/format jpegxl_anim and TGA as
  targa; only the still names were known, so both real images
  failed as "not an image" and an animated JXL was never sampled
  past frame 1. A boxed (ISOBMFF) JXL also ignored trailing junk
  the naked codestream decoder rejects.
- AVIF/HEIF format came from the major brand alone: a valid
  mif1/mif2/msf1/MA1A-major AVIF failed named .avif and passed
  named .heic, heim/heis/hevm/hevs majors were unrecognized, and
  an MP4 with its ftyp major patched to avif passed as an
  animated image (no meta box). Compatible brands + codec now
  decide, and a meta box is required.
- Multi-page TIFF: ffmpeg decodes page 1 only, so page 2 was
  invisible -- content page 1 diffed identical to a single-page
  file with a different page 2, a multi-page baseline passed,
  and a script appended after the last strip was not trailing
  data. Pages are counted (reduced-resolution thumbnail IFDs
  excluded), multi-page fails image/diff/baseline, and the
  furthest referenced extent bounds trailing data.
- PNG chunk CRCs were ignored by the decoder: corrupt
  IHDR/IDAT/tEXt CRCs passed every gate.
- SVG active scan missed CSS escapes (@\\69mport, @keyfr\\61mes,
  anim\\61tion, :h\\6fver, \\75rl(...) in style blocks/attributes),
  script nested three data:image/svg+xml deep (depth cap 2), and
  percent-encoded nested SVG (the payload regex stopped at '.').

Pinned sound: PNG interlace/16-bit/palette-tRNS/gray+alpha, GIF
local colour tables, BMP top-down/RLE8, EXIF-rotated min
dimensions (JPEG APP1 + PNG eXIf), not_blank noise/gradient
boundaries, baseline threshold equality, huge-IHDR lie and
truncated/no IDAT, SVG text/foreignObject.
"""
import base64
import hashlib
import os
import shutil
import struct
import subprocess
import sys
import zlib

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.checks import run_check  # noqa: E402
from conftest import vfr_args  # noqa: E402

pytestmark = pytest.mark.skipif(
    not shutil.which("ffmpeg") or not shutil.which("ffprobe"),
    reason="ffmpeg/ffprobe required")

W = b"\xff\xff\xff\xff"
B = b"\x00\x00\x00\xff"
RECT = '<rect x="20" y="20" width="100" height="80" fill="black"/>'


def _chunk(tag, data, crc=None):
    return (struct.pack(">I", len(data)) + tag + data
            + struct.pack(">I", (zlib.crc32(tag + data) & 0xFFFFFFFF)
                          if crc is None else crc))


def _png(path, width=200, height=150, rect=True, shade=0):
    rows = b""
    dark = bytes([shade, shade, shade, 255])
    for y in range(height):
        if rect and 20 <= y < 100:
            rows += b"\x00" + W * 20 + dark * 100 + W * (width - 120)
        else:
            rows += b"\x00" + W * width
    data = (b"\x89PNG\r\n\x1a\n"
            + _chunk(b"IHDR", struct.pack(">IIBBBBB", width, height,
                                          8, 6, 0, 0, 0))
            + _chunk(b"IDAT", zlib.compress(rows))
            + _chunk(b"IEND", b""))
    with open(path, "wb") as fh:
        fh.write(data)
    return str(path)


def _ffmpeg(args):
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error",
                    "-y"] + args, check=True, capture_output=True,
                   timeout=120)


def _encoders():
    return subprocess.run(["ffmpeg", "-hide_banner", "-encoders"],
                          capture_output=True, text=True,
                          timeout=60).stdout


def _image(tmp_path, name, **kw):
    return run_check({"type": "image", "path": name, **kw},
                     base_dir=str(tmp_path))


def _diff(tmp_path, before, after, **kw):
    return run_check({"type": "diff", "before": before,
                      "after": after, **kw},
                     base_dir=str(tmp_path))


def _shot(tmp_path, name, **kw):
    return run_check({"type": "screenshot", "path": name, **kw},
                     base_dir=str(tmp_path))


# ------------------------------------------------- JPEG XL / TGA codecs

def test_jpegxl_still_animated_and_boxed_trailing(tmp_path):
    if "libjxl" not in _encoders():
        pytest.skip("no libjxl encoder for JPEG XL fixture")
    _png(tmp_path / "base.png")
    _png(tmp_path / "blank.png", rect=False)
    _ffmpeg(["-i", str(tmp_path / "base.png"), "-frames:v", "1",
             "-c:v", "libjxl", str(tmp_path / "still.jxl")])
    result = _image(tmp_path, "still.jxl", min_width=200)
    assert result.passed, result.failures
    assert result.evidence["format"] == "jpegxl"
    assert result.evidence["animated"] is False
    data = (tmp_path / "still.jxl").read_bytes()
    (tmp_path / "trail.jxl").write_bytes(data + b"<script>alert(1)")
    assert not _image(tmp_path, "trail.jxl").passed
    # Boxed container: signature + ftyp + jxlc. The decoder
    # ignores junk after the last box; the box walk must not.
    def box(tag, payload):
        return struct.pack(">I", 8 + len(payload)) + tag + payload
    boxed = (bytes.fromhex("0000000c4a584c200d0a870a")
             + box(b"ftyp", b"jxl \x00\x00\x00\x00jxl ")
             + box(b"jxlc", data))
    (tmp_path / "boxed.jxl").write_bytes(boxed)
    assert _image(tmp_path, "boxed.jxl").passed
    (tmp_path / "boxed-trail.jxl").write_bytes(
        boxed + b"<script>alert(1)")
    result = _image(tmp_path, "boxed-trail.jxl")
    assert not result.passed
    assert "trailing data" in " ".join(result.failures)
    if "libjxl_anim" not in _encoders():
        pytest.skip("no libjxl_anim encoder for animated fixture")
    # Blank first frame, content second: judged on frame 1 alone
    # this failed not-blank (and as "not an image" before that).
    (tmp_path / "concat.txt").write_text(
        "file 'blank.png'\nduration 0.1\n"
        "file 'base.png'\nduration 0.1\nfile 'base.png'\n")
    _ffmpeg(["-f", "concat", "-safe", "0", "-i",
             str(tmp_path / "concat.txt"), *vfr_args(),
             "-c:v", "libjxl_anim", "-f", "image2pipe",
             str(tmp_path / "anim.jxl")])
    result = _image(tmp_path, "anim.jxl")
    assert result.passed, result.failures
    assert result.evidence["format"] == "jpegxl"
    assert result.evidence["animated"] is True
    assert result.evidence["frames_sampled"] >= 2


def test_tga_codec_alias(tmp_path):
    _png(tmp_path / "base.png")
    _ffmpeg(["-i", str(tmp_path / "base.png"), "-frames:v", "1",
             str(tmp_path / "still.tga")])
    result = _image(tmp_path, "still.tga", min_width=200)
    assert result.passed, result.failures
    assert result.evidence["format"] == "tga"


# ------------------------------------------------------ AVIF/HEIF brands

def _avif(tmp_path):
    if "libaom-av1" not in _encoders():
        pytest.skip("no AV1 encoder for AVIF fixture")
    _png(tmp_path / "base.png")
    _ffmpeg(["-i", str(tmp_path / "base.png"), "-frames:v", "1",
             "-c:v", "libaom-av1", "-still-picture", "1",
             str(tmp_path / "still.avif")])
    return bytearray((tmp_path / "still.avif").read_bytes())


@pytest.mark.parametrize("brand", [b"mif1", b"mif2", b"msf1",
                                   b"MA1A", b"avis"])
def test_avif_major_brand_variants(tmp_path, brand):
    data = _avif(tmp_path)
    data[8:12] = brand
    (tmp_path / "img.avif").write_bytes(data)
    result = _image(tmp_path, "img.avif")
    assert result.passed, (brand, result.failures)
    assert result.evidence["format"] == "avif"
    # The same AV1 bytes named .heic are a format lie.
    (tmp_path / "img.heic").write_bytes(data)
    result = _image(tmp_path, "img.heic")
    assert not result.passed, brand
    assert "format is avif" in " ".join(result.failures)


def test_heif_brand_over_av1_content_is_a_lie(tmp_path):
    data = _avif(tmp_path)
    data[8:12] = b"heic"
    (tmp_path / "img.heic").write_bytes(data)
    result = _image(tmp_path, "img.heic")
    assert not result.passed
    assert "format is avif" in " ".join(result.failures)


def test_mp4_patched_to_avif_brand_is_not_an_image(tmp_path):
    if "libaom-av1" not in _encoders():
        pytest.skip("no AV1 encoder for MP4 fixture")
    _ffmpeg(["-f", "lavfi", "-i",
             "color=c=white:s=200x150:r=10:d=1",
             "-vf", "drawbox=x=20:y=20:w=100:h=80:color=black:t=fill",
             "-c:v", "libaom-av1", "-pix_fmt", "yuv420p",
             str(tmp_path / "vid.mp4")])
    data = bytearray((tmp_path / "vid.mp4").read_bytes())
    data[8:12] = b"avif"
    data[16:24] = b"avifmif1"
    (tmp_path / "vid.avif").write_bytes(data)
    result = _image(tmp_path, "vid.avif")
    assert not result.passed
    assert "could not read image dimensions" in " ".join(
        result.failures)


# ------------------------------------------------------------ TIFF pages

def _tiff(path, pages):
    """Classic TIFF from [(width, height, rect, subfile_type)]."""
    # Layout: header, then per page IFD + BitsPerSample + strip.
    entries_per_page = 10
    ifd_size = 2 + entries_per_page * 12 + 4
    offsets = []
    pos = 8
    for width, height, _rect, _sub in pages:
        offsets.append((pos, pos + ifd_size,
                        pos + ifd_size + 6))
        pos += ifd_size + 6 + width * height * 3
    out = bytearray(b"II*\x00" + struct.pack("<I", 8))
    for index, (width, height, rect, subfile) in enumerate(pages):
        ifd_off, bits_off, strip_off = offsets[index]
        nxt = offsets[index + 1][0] if index + 1 < len(pages) else 0
        strip = b""
        for y in range(height):
            for x in range(width):
                black = rect and width // 10 <= x < width * 3 // 5 \
                    and height // 8 <= y < height * 2 // 3
                strip += b"\x00\x00\x00" if black else b"\xff" * 3

        def entry(tag, typ, count, value):
            if typ == 3 and count == 1:
                raw = struct.pack("<H", value) + b"\x00\x00"
            else:
                raw = struct.pack("<I", value)
            return struct.pack("<HHI", tag, typ, count) + raw
        entries = b"".join([
            entry(254, 4, 1, subfile),
            entry(256, 4, 1, width),
            entry(257, 4, 1, height),
            entry(258, 3, 3, bits_off),
            entry(259, 3, 1, 1),
            entry(262, 3, 1, 2),
            entry(273, 4, 1, strip_off),
            entry(277, 3, 1, 3),
            entry(278, 4, 1, height),
            entry(279, 4, 1, len(strip)),
        ])
        assert len(out) == ifd_off
        out += struct.pack("<H", entries_per_page) + entries \
            + struct.pack("<I", nxt)
        out += struct.pack("<HHH", 8, 8, 8)
        out += strip
    with open(path, "wb") as fh:
        fh.write(out)
    return str(path)


def test_tiff_single_thumbnail_and_trailing(tmp_path):
    _tiff(tmp_path / "single.tiff", [(200, 150, True, 0)])
    result = _image(tmp_path, "single.tiff", min_width=200)
    assert result.passed, result.failures
    assert result.evidence["pages"] == 1
    # Reduced-resolution thumbnail IFD is not a second page.
    _tiff(tmp_path / "thumb.tiff",
          [(200, 150, True, 0), (40, 30, True, 1)])
    result = _image(tmp_path, "thumb.tiff")
    assert result.passed, result.failures
    assert result.evidence["pages"] == 1
    data = (tmp_path / "single.tiff").read_bytes()
    (tmp_path / "pad.tiff").write_bytes(data + b"\x00\x00\r\n")
    assert _image(tmp_path, "pad.tiff").passed
    (tmp_path / "trail.tiff").write_bytes(
        data + b"<script>alert(1)</script>")
    result = _image(tmp_path, "trail.tiff")
    assert not result.passed
    assert "trailing data" in " ".join(result.failures)


def test_tiff_multipage_fails_everywhere(tmp_path):
    _tiff(tmp_path / "single.tiff", [(200, 150, True, 0)])
    _tiff(tmp_path / "multi.tiff",
          [(200, 150, True, 0), (200, 150, False, 0)])
    _tiff(tmp_path / "multi-blank.tiff",
          [(200, 150, False, 0), (200, 150, True, 0)])
    for name in ("multi.tiff", "multi-blank.tiff"):
        result = _image(tmp_path, name)
        assert not result.passed, name
        assert "multi-page tiff (2 pages" in " ".join(
            result.failures)
        assert result.evidence["pages"] == 2
    result = _diff(tmp_path, "single.tiff", "multi.tiff")
    assert not result.passed
    assert result.evidence["mean_diff"] == 0.0
    assert result.evidence["identical"] is False
    assert result.evidence["pages_b"] == 2
    result = _shot(tmp_path, "single.tiff", baseline="multi.tiff")
    assert not result.passed
    assert "multi-page" in " ".join(result.failures)
    result = _shot(tmp_path, "multi.tiff")
    assert not result.passed
    assert "multi-page" in " ".join(result.failures)


def test_bigtiff_is_unsupported_not_corrupt(tmp_path):
    width, height = 200, 150
    strip = b""
    for y in range(height):
        for x in range(width):
            black = 20 <= x < 120 and 20 <= y < 100
            strip += b"\x00\x00\x00" if black else b"\xff\xff\xff"
    entries = [(254, 4, 1, 0), (256, 4, 1, width),
               (257, 4, 1, height), (258, 3, 3, None),
               (259, 3, 1, 1), (262, 3, 1, 2), (273, 16, 1, None),
               (277, 3, 1, 3), (278, 4, 1, height),
               (279, 16, 1, len(strip))]
    ifd_size = 8 + len(entries) * 20 + 8
    bits_off = 16 + ifd_size
    strip_off = bits_off + 6
    out = bytearray(b"II+\x00" + struct.pack("<HHQ", 8, 0, 16))
    body = struct.pack("<Q", len(entries))
    for tag, typ, count, value in entries:
        if tag == 258:
            value = bits_off
        if tag == 273:
            value = strip_off
        if typ == 3 and count == 1:
            raw = struct.pack("<H", value) + b"\x00" * 6
        elif typ == 16:
            raw = struct.pack("<Q", value)
        else:
            raw = struct.pack("<I", value) + b"\x00" * 4
        body += struct.pack("<HHQ", tag, typ, count) + raw
    out += body + struct.pack("<Q", 0) \
        + struct.pack("<HHH", 8, 8, 8) + strip
    (tmp_path / "big.tiff").write_bytes(out)
    result = _image(tmp_path, "big.tiff", min_width=200,
                    not_blank=False)
    # Either this ffmpeg decodes BigTIFF, or the receipt says
    # decode-unverified -- never "corrupt" for a valid file.
    assert result.passed, result.failures
    assert result.evidence["pages"] == 1
    (tmp_path / "big-trail.tiff").write_bytes(
        bytes(out) + b"<script>alert(1)")
    result = _image(tmp_path, "big-trail.tiff", not_blank=False)
    assert not result.passed
    assert "trailing data" in " ".join(result.failures)


# --------------------------------------------------------------- PNG CRC

def test_png_crc_corruption_fails(tmp_path):
    _png(tmp_path / "base.png")
    raw = (tmp_path / "base.png").read_bytes()
    idat = raw.find(b"IDAT")
    length = struct.unpack(">I", raw[idat - 4:idat])[0]
    bad = bytearray(raw)
    bad[idat + 4 + length] ^= 0xFF
    (tmp_path / "crc-idat.png").write_bytes(bad)
    bad = bytearray(raw)
    bad[29] ^= 0xFF  # IHDR CRC
    (tmp_path / "crc-ihdr.png").write_bytes(bad)
    text = _chunk(b"tEXt", b"Comment\x00hello", crc=0)
    (tmp_path / "crc-text.png").write_bytes(
        raw[:idat - 4] + text + raw[idat - 4:])
    for name, chunk in (("crc-idat.png", "IDAT"),
                        ("crc-ihdr.png", "IHDR"),
                        ("crc-text.png", "tEXt")):
        result = _image(tmp_path, name)
        assert not result.passed, name
        assert f"chunk {chunk} has a corrupt CRC" in " ".join(
            result.failures)
    assert not _diff(tmp_path, "base.png", "crc-idat.png").passed
    result = _shot(tmp_path, "base.png", baseline="crc-text.png")
    assert not result.passed
    assert "corrupt CRC" in " ".join(result.failures)


def test_png_truncated_and_huge_header_lie_fail(tmp_path):
    _png(tmp_path / "base.png")
    raw = (tmp_path / "base.png").read_bytes()
    (tmp_path / "trunc.png").write_bytes(raw[:len(raw) // 2])
    assert not _image(tmp_path, "trunc.png").passed
    rows = b"".join(b"\x00" + W * 200 for _ in range(150))
    huge = (b"\x89PNG\r\n\x1a\n"
            + _chunk(b"IHDR", struct.pack(
                ">IIBBBBB", 100000, 100, 8, 6, 0, 0, 0))
            + _chunk(b"IDAT", zlib.compress(rows))
            + _chunk(b"IEND", b""))
    (tmp_path / "huge.png").write_bytes(huge)
    result = _image(tmp_path, "huge.png", min_width=100000)
    assert not result.passed
    noidat = (b"\x89PNG\r\n\x1a\n"
              + _chunk(b"IHDR", struct.pack(
                  ">IIBBBBB", 200, 150, 8, 6, 0, 0, 0))
              + _chunk(b"IEND", b""))
    (tmp_path / "noidat.png").write_bytes(noidat)
    assert not _image(tmp_path, "noidat.png",
                      not_blank=False).passed


# ------------------------------------------- PNG variants pinned sound

def test_png_palette_trns_16bit_and_gray_alpha(tmp_path):
    # Palette: index 0 white opaque, index 1 black; tRNS makes
    # the black rect transparent (a hole in opaque white is
    # visible on a dark backdrop) or opaque -- both content.
    indices = b""
    for y in range(150):
        if 20 <= y < 100:
            indices += b"\x00" + b"\x00" * 20 + b"\x01" * 100 \
                + b"\x00" * 80
        else:
            indices += b"\x00" + b"\x00" * 200
    for name, alpha in (("pal-hole.png", bytes([255, 0])),
                        ("pal-solid.png", bytes([255, 255]))):
        data = (b"\x89PNG\r\n\x1a\n"
                + _chunk(b"IHDR", struct.pack(
                    ">IIBBBBB", 200, 150, 8, 3, 0, 0, 0))
                + _chunk(b"PLTE", b"\xff\xff\xff\x00\x00\x00")
                + _chunk(b"tRNS", alpha)
                + _chunk(b"IDAT", zlib.compress(indices))
                + _chunk(b"IEND", b""))
        (tmp_path / name).write_bytes(data)
        assert _image(tmp_path, name).passed, name
    # 16-bit grayscale: full-range rect passes, low-byte-only
    # content (0x00ff on 0x0000) is blank at 8-bit rendering.
    for name, bg, want in (("16bit.png", 0xFFFF, True),
                           ("16bit-low.png", 0x00FF, False)):
        rows = b""
        for y in range(150):
            row = b""
            for x in range(200):
                value = 0 if 20 <= x < 120 and 20 <= y < 100 else bg
                row += struct.pack(">H", value)
            rows += b"\x00" + row
        data = (b"\x89PNG\r\n\x1a\n"
                + _chunk(b"IHDR", struct.pack(
                    ">IIBBBBB", 200, 150, 16, 0, 0, 0, 0))
                + _chunk(b"IDAT", zlib.compress(rows))
                + _chunk(b"IEND", b""))
        (tmp_path / name).write_bytes(data)
        assert _image(tmp_path, name).passed is want, name
    # Gray+alpha: alpha-only rect passes, hidden RGB fails.
    for name, bg, rect, want in (
            ("la.png", b"\xff\x00", b"\x00\xff", True),
            ("la-hidden.png", b"\x00\x00", b"\xff\x00", False)):
        rows = b""
        for y in range(150):
            if 20 <= y < 100:
                rows += b"\x00" + bg * 20 + rect * 100 + bg * 80
            else:
                rows += b"\x00" + bg * 200
        data = (b"\x89PNG\r\n\x1a\n"
                + _chunk(b"IHDR", struct.pack(
                    ">IIBBBBB", 200, 150, 8, 4, 0, 0, 0))
                + _chunk(b"IDAT", zlib.compress(rows))
                + _chunk(b"IEND", b""))
        (tmp_path / name).write_bytes(data)
        assert _image(tmp_path, name).passed is want, name


def test_png_interlaced(tmp_path):
    width, height = 200, 150
    passes = [(0, 0, 8, 8), (4, 0, 8, 8), (0, 4, 4, 8),
              (2, 0, 4, 4), (0, 2, 2, 4), (1, 0, 2, 2),
              (0, 1, 1, 2)]
    raw = b""
    for x0, y0, dx, dy in passes:
        for y in range(y0, height, dy):
            raw += b"\x00"
            for x in range(x0, width, dx):
                raw += B if 20 <= x < 120 and 20 <= y < 100 else W
    data = (b"\x89PNG\r\n\x1a\n"
            + _chunk(b"IHDR", struct.pack(
                ">IIBBBBB", width, height, 8, 6, 0, 0, 1))
            + _chunk(b"IDAT", zlib.compress(raw))
            + _chunk(b"IEND", b""))
    (tmp_path / "interlaced.png").write_bytes(data)
    result = _image(tmp_path, "interlaced.png")
    assert result.passed, result.failures


# --------------------------------------------- GIF/BMP variants sound

def test_gif_local_colour_table(tmp_path):
    _png(tmp_path / "base.png")
    _png(tmp_path / "blank.png", rect=False)
    _ffmpeg(["-framerate", "10", "-i", str(tmp_path / "base.png"),
             "-i", str(tmp_path / "blank.png"),
             "-filter_complex", "[0][1]concat=n=2:v=1",
             "-loop", "0", str(tmp_path / "anim.gif")])
    data = (tmp_path / "anim.gif").read_bytes()
    packed = data[10]
    assert packed & 0x80  # ffmpeg writes a global table
    gct_size = 3 * (2 ** ((packed & 0x07) + 1))
    gct = data[13:13 + gct_size]
    # Rewrite: no global table, the palette moves into a local
    # table on every image descriptor that lacks one.
    out = bytearray(data[:10] + bytes([packed & 0x7F]) + data[11:13])
    pos = 13 + gct_size

    def subblocks(start):
        while True:
            size = data[start]
            start += 1 + size
            if size == 0:
                return start
    while pos < len(data):
        marker = data[pos]
        if marker == 0x2C:
            desc = bytearray(data[pos:pos + 10])
            pos += 10
            if desc[9] & 0x80:
                local = 3 * (2 ** ((desc[9] & 0x07) + 1))
                out += desc + data[pos:pos + local]
                pos += local
            else:
                desc[9] |= 0x80 | (packed & 0x07)
                out += desc + gct
            end = subblocks(pos + 1)
            out += data[pos:end]
            pos = end
        elif marker == 0x21:
            end = subblocks(pos + 2)
            out += data[pos:end]
            pos = end
        elif marker == 0x3B:
            out += b";"
            break
        else:  # pragma: no cover - fixture shape changed
            raise AssertionError(f"unknown GIF block {marker:#x}")
    (tmp_path / "lct.gif").write_bytes(out)
    result = _image(tmp_path, "lct.gif")
    assert result.passed, result.failures
    assert result.evidence["frames_total"] == 2


def test_bmp_top_down_and_rle8(tmp_path):
    width, height = 200, 150
    row_size = ((width * 3 + 3) // 4) * 4
    pix = bytearray()
    for y in range(height):  # top-down rows
        row = bytearray()
        for x in range(width):
            black = 20 <= x < 120 and 20 <= y < 100
            row += b"\x00\x00\x00" if black else b"\xff\xff\xff"
        pix += row + b"\x00" * (row_size - width * 3)
    header = (b"BM" + struct.pack("<IHHI", 54 + len(pix), 0, 0, 54)
              + struct.pack("<IiiHHIIiiII", 40, width, -height, 1,
                            24, 0, len(pix), 2835, 2835, 0, 0))
    (tmp_path / "topdown.bmp").write_bytes(header + pix)
    _png(tmp_path / "base.png")
    result = _diff(tmp_path, "topdown.bmp", "base.png")
    assert result.passed, result.failures
    assert result.evidence["identical"] is True
    palette = b"\xff\xff\xff\x00\x00\x00\x00\xff" + b"\x00" * 4 * 254
    rle = bytearray()
    for y in range(height - 1, -1, -1):  # RLE rows are bottom-up
        if 20 <= y < 100:
            rle += bytes([20, 0, 100, 1, 80, 0])
        else:
            rle += bytes([200, 0])
        rle += b"\x00\x00"
    rle += b"\x00\x01"
    offset = 54 + len(palette)
    header = (b"BM" + struct.pack("<IHHI", offset + len(rle), 0, 0,
                                  offset)
              + struct.pack("<IiiHHIIiiII", 40, width, height, 1, 8,
                            1, len(rle), 2835, 2835, 256, 0))
    (tmp_path / "rle8.bmp").write_bytes(header + palette + rle)
    result = _diff(tmp_path, "rle8.bmp", "base.png")
    assert result.passed, result.failures
    assert result.evidence["identical"] is True


# ------------------------------------------------------------ SVG active

def _svg(tmp_path, name, body):
    (tmp_path / name).write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" width="200" '
        'height="150">' + body + "</svg>")
    return name


@pytest.mark.parametrize("name,body", [
    ("esc-import", r'<style>@\69mport "https://example.com/x.css";'
                   "</style>" + RECT),
    ("esc-url", r"<style>@font-face{font-family:X;"
                r"src:\75rl(https://example.com/x.woff2)}</style>"
                + RECT),
    ("esc-anim", r"<style>@keyfr\61mes x{from{opacity:0}"
                 r"to{opacity:1}} rect{anim\61tion:x 1s infinite}"
                 "</style>" + RECT),
    ("esc-hover", r"<style>rect:h\6fver{fill:white}</style>" + RECT),
    ("esc-style-attr",
     r'<rect x="20" y="20" width="100" height="80" fill="black" '
     r'style="anim\61tion:x 1s"/>'),
    ("foreign-object",
     '<foreignObject width="200" height="150">'
     '<div xmlns="http://www.w3.org/1999/xhtml">hi</div>'
     "</foreignObject>" + RECT),
])
def test_svg_css_escapes_and_foreign_object_fail(tmp_path, name,
                                                 body):
    result = _image(tmp_path, _svg(tmp_path, f"{name}.svg", body))
    assert not result.passed, name
    assert "svg carries" in " ".join(result.failures)


def test_svg_nested_data_depth_and_percent(tmp_path):
    inner = ('<svg xmlns="http://www.w3.org/2000/svg" width="200" '
             'height="150"><script>alert(1)</script>'
             + RECT + "</svg>")
    doc = inner
    for _ in range(4):
        payload = base64.b64encode(doc.encode()).decode()
        doc = ('<svg xmlns="http://www.w3.org/2000/svg" '
               'width="200" height="150">'
               f'<image width="200" height="150" '
               f'href="data:image/svg+xml;base64,{payload}"/>'
               + RECT + "</svg>")
    (tmp_path / "nest4.svg").write_text(doc)
    result = _image(tmp_path, "nest4.svg")
    assert not result.passed
    assert "svg carries" in " ".join(result.failures)
    payload = ("%3Csvg%20xmlns%3D%22http%3A%2F%2Fwww.w3.org%2F"
               "2000%2Fsvg%22%20width%3D%22200%22%20height%3D"
               "%22150%22%3E%3Cscript%3Ealert(1)%3C%2Fscript%3E"
               "%3Crect%20width%3D%22100%22%20height%3D%2280%22"
               "%20fill%3D%22black%22%2F%3E%3C%2Fsvg%3E")
    result = _image(tmp_path, _svg(
        tmp_path, "nest-pct.svg",
        f'<image width="200" height="150" '
        f'href="data:image/svg+xml;charset=utf-8,{payload}"/>'
        + RECT))
    assert not result.passed
    assert "svg carries" in " ".join(result.failures)
    # Clean nested icon and plain text still pass.
    clean = base64.b64encode(
        ('<svg xmlns="http://www.w3.org/2000/svg" width="200" '
         'height="150">' + RECT + "</svg>").encode()).decode()
    result = _image(tmp_path, _svg(
        tmp_path, "nest-clean.svg",
        f'<image width="200" height="150" '
        f'href="data:image/svg+xml;base64,{clean}"/>'))
    assert result.passed, result.failures
    result = _image(tmp_path, _svg(
        tmp_path, "text.svg",
        '<text x="20" y="80" font-size="40" fill="black">'
        "Hello</text>"))
    assert result.passed, result.failures


# ------------------------------------------- EXIF dims / blank / bounds

def test_exif_rotated_min_dimensions(tmp_path):
    _png(tmp_path / "base.png")
    _ffmpeg(["-i", str(tmp_path / "base.png"), "-frames:v", "1",
             "-q:v", "2", str(tmp_path / "plain.jpg")])
    exif = (b"Exif\x00\x00II*\x00" + struct.pack("<I", 8)
            + struct.pack("<H", 1)
            + struct.pack("<HHIHH", 274, 3, 1, 6, 0)
            + struct.pack("<I", 0))
    app1 = b"\xff\xe1" + struct.pack(">H", len(exif) + 2) + exif
    data = (tmp_path / "plain.jpg").read_bytes()
    (tmp_path / "rot.jpg").write_bytes(data[:2] + app1 + data[2:])
    raw = (tmp_path / "base.png").read_bytes()
    idat = raw.find(b"IDAT") - 4
    (tmp_path / "rot.png").write_bytes(
        raw[:idat] + _chunk(b"eXIf", exif[6:]) + raw[idat:])
    for name in ("rot.jpg", "rot.png"):
        result = _image(tmp_path, name, min_width=200)
        assert not result.passed, name
        assert "width 150 < min 200" in " ".join(result.failures)
        result = _image(tmp_path, name, min_height=200)
        assert result.passed, (name, result.failures)
        assert (result.evidence["width"],
                result.evidence["height"]) == (150, 200)


def test_not_blank_noise_and_gradient_boundaries(tmp_path):
    def gray_png(name, value_at):
        rows = b""
        for y in range(150):
            rows += b"\x00" + b"".join(
                bytes([value_at(x, y)] * 3) + b"\xff"
                for x in range(200))
        data = (b"\x89PNG\r\n\x1a\n"
                + _chunk(b"IHDR", struct.pack(
                    ">IIBBBBB", 200, 150, 8, 6, 0, 0, 0))
                + _chunk(b"IDAT", zlib.compress(rows))
                + _chunk(b"IEND", b""))
        (tmp_path / name).write_bytes(data)
    # Deterministic full-range noise clears every blank gate
    # (high stdev, full content) but pictures nothing: the
    # test-pattern gate now fails it as noise, not blank.
    # Hash-based values: the old arithmetic formula is
    # anticorrelated in both axes and classifies as a
    # checkerboard, not noise.
    gray_png("noise.png",
             lambda x, y: hashlib.sha256(
                 f"{x},{y}".encode()).digest()[0])
    result = _image(tmp_path, "noise.png")
    assert not result.passed
    assert "test pattern (noise)" in " ".join(result.failures)
    gray_png("grad.png", lambda x, y: x * 255 // 199)
    assert _image(tmp_path, "grad.png").passed
    # Channel range 16 is near-blank, and 17 still fails the
    # content-fraction gate (a 238->255 wash is not content);
    # a 223->255 gradient clears both.
    gray_png("grad16.png", lambda x, y: 239 + x * 16 // 199)
    assert not _image(tmp_path, "grad16.png").passed
    gray_png("grad17.png", lambda x, y: 238 + x * 17 // 199)
    result = _image(tmp_path, "grad17.png")
    assert not result.passed
    assert result.evidence["channel_range"] == 17
    gray_png("grad32.png", lambda x, y: 223 + x * 32 // 199)
    assert _image(tmp_path, "grad32.png").passed


def test_baseline_threshold_equality(tmp_path):
    _png(tmp_path / "base.png")
    _png(tmp_path / "shade.png", shade=30)
    result = _diff(tmp_path, "base.png", "shade.png")
    assert result.evidence["mean_diff"] == 8.0
    assert _diff(tmp_path, "base.png", "shade.png",
                 max_mean_diff=8.0).passed
    assert not _diff(tmp_path, "base.png", "shade.png",
                     max_mean_diff=7.999).passed
    assert _shot(tmp_path, "shade.png", baseline="base.png",
                 max_mean_diff=8.0).passed
    assert not _shot(tmp_path, "shade.png", baseline="base.png",
                     max_mean_diff=7.999).passed
