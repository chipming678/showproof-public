"""Loop 175 (IMAGE round 7): file-size cap + trailing-data audit.

Bugs proven before fixing:
- The image check had no file-size cap: a valid PNG carrying a
  65MiB tEXt chunk PASSed and was copied into the bundle whole
  (68MB bundle copy), and either side of a diff padded the same
  way PASSed. Screenshot/baseline already capped at 64MiB; image
  and diff now share the cap, enforced before hashing, decoding,
  or copying (hashing gigabytes to refuse them is its own DoS).
  The baseline cap also ran after hashing the whole baseline.
- Trailing script/archive payload PASSed on PPM/PGM/PBM/PAM,
  TGA, PCX, EXR, HDR, SGI, XBM (and SunRaster/JP2/XPM/DDS were
  unparsed): the decoder stops at the logical end and judges
  clean pixels while the bundle copy is a polyglot. Logical-end
  parsers now cover those formats (PNM raster/sample counts,
  TGA raw/RLE packets + TRUEVISION footer, PCX scanline total +
  palette, EXR chunk table, HDR flat/RLE scanlines, SGI raw/RLE
  tables, SunRaster header lengths, DDS mip chain, XBM/XPM C
  array close, JP2 box walk, JPEG-LS marker walk).

Probed sound (pinned): QOI trailing data already fails decode;
a gigapixel-dimension PNG header fails the 100MP cap before
decode; metadata needles are not a field (contains_text is an
unknown-field error on image); 16-bit RGB diffs honestly against
8-bit (mean 0, identical only at full size); CMYK JPEG decodes
to near-RGB pixels, not identical (probed, no encoder in CI).
EXIF thumbnails and declared gain maps remain part of the
image, not judged pixels (documented).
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
from showproof.claim import ClaimError, parse_claim  # noqa: E402
from showproof.screenshot import MAX_CAPTURE_BYTES  # noqa: E402
from showproof.visual import MAX_IMAGE_BYTES, trailing_data_bytes  # noqa: E402

pytestmark = pytest.mark.skipif(
    not shutil.which("ffmpeg") or not shutil.which("ffprobe"),
    reason="ffmpeg/ffprobe required")

SCRIPT = b"\n<script>alert(1)</script>" + b"A" * 1000


def _chunk(tag, data):
    return (struct.pack(">I", len(data)) + tag + data
            + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))


def _png_bytes(width=200, height=150):
    rows = b""
    for y in range(height):
        if 20 <= y < 100:
            rows += b"\x00" + b"\xff\xff\xff" * 20 \
                + b"\x00\x00\x00" * 100 + b"\xff\xff\xff" * 80
        else:
            rows += b"\x00" + b"\xff\xff\xff" * width
    return (b"\x89PNG\r\n\x1a\n"
            + _chunk(b"IHDR", struct.pack(">IIBBBBB", width, height,
                                          8, 2, 0, 0, 0))
            + _chunk(b"IDAT", zlib.compress(rows))
            + _chunk(b"IEND", b""))


def _text_png(path, total_bytes):
    """Content PNG padded with a tEXt chunk to exactly total_bytes
    (sparse: the payload reads back as zeros, CRC matches)."""
    png = _png_bytes()
    payload_len = total_bytes - len(png) - 12  # chunk framing
    keyword = b"Comment\x00"
    crc = zlib.crc32(b"tEXt" + keyword)
    remaining = payload_len - len(keyword)
    zeros = b"\x00" * (1024 * 1024)
    while remaining > 0:
        step = min(remaining, len(zeros))
        crc = zlib.crc32(zeros[:step], crc)
        remaining -= step
    with open(path, "wb") as fh:
        fh.write(png[:-12])
        fh.write(struct.pack(">I", payload_len) + b"tEXt" + keyword)
        fh.seek(len(png) - 12 + 8 + payload_len)
        fh.write(struct.pack(">I", crc & 0xFFFFFFFF))
        fh.write(png[-12:])
    assert os.path.getsize(path) == total_bytes
    return path


@pytest.fixture
def good_png(tmp_path):
    path = tmp_path / "good.png"
    path.write_bytes(_png_bytes())
    return path


def _ffmpeg(args):
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error",
                    "-y"] + args, check=True, capture_output=True,
                   timeout=120)


# --------------------------------------------------------- size cap --

def test_image_and_screenshot_caps_agree():
    assert MAX_IMAGE_BYTES == MAX_CAPTURE_BYTES == 64 * 1024 * 1024


def test_oversize_text_chunk_image_fails_not_bundled(tmp_path):
    _text_png(tmp_path / "big.png", MAX_IMAGE_BYTES + 1024 * 1024)
    result = run_check({"type": "image", "path": "big.png"},
                       base_dir=str(tmp_path),
                       bundle_dir=str(tmp_path / "bundle"))
    assert not result.passed
    assert any("64MiB" in f for f in result.failures), result.failures
    assert result.evidence["bytes"] > MAX_IMAGE_BYTES
    # Refused before hashing/copying: no sha, no bundle copy.
    assert "sha256" not in result.evidence
    assert not result.evidence.get("bundle_copy")
    bundle = tmp_path / "bundle"
    assert not bundle.exists() or not os.listdir(bundle)


@pytest.mark.parametrize("side", ["before", "after"])
def test_oversize_text_chunk_diff_side_fails(tmp_path, good_png, side):
    _text_png(tmp_path / "big.png", MAX_IMAGE_BYTES + 1024 * 1024)
    check = {"type": "diff", "before": "good.png", "after": "big.png"}
    if side == "before":
        check = {"type": "diff", "before": "big.png",
                 "after": "good.png"}
    result = run_check(check, base_dir=str(tmp_path),
                       bundle_dir=str(tmp_path / "bundle"))
    assert not result.passed
    assert any(side in f and "64MiB" in f
               for f in result.failures), result.failures
    assert result.evidence[f"{side}_bytes"] > MAX_IMAGE_BYTES
    assert "mean_diff" not in result.evidence


def test_exactly_at_cap_diff_passes(tmp_path, good_png):
    # The cap is a ceiling, not a floor: exactly 64MiB of ancillary
    # payload still judges (and matches the same pixels).
    _text_png(tmp_path / "big.png", MAX_IMAGE_BYTES)
    result = run_check(
        {"type": "diff", "before": "good.png", "after": "big.png"},
        base_dir=str(tmp_path), bundle_dir=None)
    assert result.passed, result.failures
    assert result.evidence["after_bytes"] == MAX_IMAGE_BYTES


def test_oversize_screenshot_single_cap_failure(tmp_path):
    _text_png(tmp_path / "big.png", MAX_IMAGE_BYTES + 1024 * 1024)
    result = run_check({"type": "screenshot", "path": "big.png"},
                       base_dir=str(tmp_path),
                       bundle_dir=str(tmp_path / "bundle"))
    assert not result.passed
    cap = [f for f in result.failures if "64MiB" in f]
    assert len(cap) == 1, result.failures
    assert not result.evidence.get("bundle_copy")


def test_bundle_copy_refuses_growth_during_copy(tmp_path, good_png,
                                                monkeypatch):
    # A sibling swapping in a huge file between judging and the
    # bundle copy must not fill the bundle: the copy is bounded
    # by the statted size and a size change refuses to publish.
    from showproof import checks as checks_mod
    real_getsize = os.path.getsize

    def lying_getsize(path):
        if str(path) == str(good_png):
            return real_getsize(path) - 10
        return real_getsize(path)

    monkeypatch.setattr(checks_mod.os.path, "getsize", lying_getsize)
    with pytest.raises(OSError, match="changed size during bundle copy"):
        checks_mod._copy_evidence(str(good_png),
                                  str(tmp_path / "bundle"), "image")
    bundle = tmp_path / "bundle"
    assert not bundle.exists() or not os.listdir(bundle)


def test_oversize_baseline_refused_before_hashing(tmp_path, good_png):
    _text_png(tmp_path / "big.png", MAX_IMAGE_BYTES + 1024 * 1024)
    result = run_check(
        {"type": "screenshot", "path": "good.png",
         "baseline": "big.png"},
        base_dir=str(tmp_path), bundle_dir=str(tmp_path / "bundle"))
    assert not result.passed
    assert any("baseline" in f and "64MiB" in f
               for f in result.failures), result.failures
    assert "baseline_sha256" not in result.evidence


# ----------------------------------------------------- trailing data --

@pytest.mark.parametrize("name,args", [
    ("img.ppm", []), ("img.pgm", []), ("img.pbm", []),
    ("img.pam", []), ("img.tga", []), ("img.pcx", []),
    ("img.exr", []), ("img.hdr", []), ("img.sgi", []),
    ("img.xbm", []), ("img.ras", ["-c:v", "sunrast"]),
    ("img.jp2", ["-c:v", "jpeg2000"]),
    ("raw.tga", ["-c:v", "targa", "-compression", "0"]),
    ("gray16.pgm", ["-pix_fmt", "gray16be"]),
    ("rgb48.ppm", ["-pix_fmt", "rgb48be"]),
])
def test_trailing_script_fails(tmp_path, good_png, name, args):
    _ffmpeg(["-i", str(good_png)] + args + [str(tmp_path / name)])
    clean = run_check({"type": "image", "path": name},
                      base_dir=str(tmp_path), bundle_dir=None)
    assert clean.passed, (name, clean.failures)
    with open(tmp_path / name, "ab") as fh:
        fh.write(SCRIPT)
    result = run_check({"type": "image", "path": name},
                       base_dir=str(tmp_path), bundle_dir=None)
    assert not result.passed, name
    assert any("trailing data" in f
               for f in result.failures), (name, result.failures)


@pytest.mark.parametrize("name,text", [
    ("a.ppm", "P3\n# comment\n4 2\n255\n"
              + "255 0 0  0 0 0  255 255 255  0 0 0\n" * 2),
    ("a.pgm", "P2\n4 2\n255\n" + "0 255 0 255\n" * 2),
    ("a.pbm", "P1\n8 2\n" + "01010101\n" * 2),
    ("b.pbm", "P1\n8 2\n" + "0 1 0 1 0 1 0 1\n" * 2),
    ("hand.xpm", '/* XPM */\nstatic char *x[] = {\n'
                 '"4 2 2 1",\n". c #ffffff",\n"# c #000000",\n'
                 '".#.#",\n"#.#."\n};\n'),
])
def test_trailing_script_fails_text_formats(tmp_path, name, text):
    (tmp_path / name).write_text(text, encoding="ascii")
    clean = run_check({"type": "image", "path": name},
                      base_dir=str(tmp_path), bundle_dir=None)
    assert clean.passed, (name, clean.failures)
    with open(tmp_path / name, "ab") as fh:
        fh.write(SCRIPT)
    result = run_check({"type": "image", "path": name},
                       base_dir=str(tmp_path), bundle_dir=None)
    assert not result.passed, name
    assert any("trailing data" in f
               for f in result.failures), (name, result.failures)


def test_trailing_script_fails_dds(tmp_path):
    # Hand-built DXT1 8x8 (no DDS encoder in ffmpeg): white/black
    # checker blocks, one mip level.
    header = bytearray(128)
    header[0:4] = b"DDS "
    struct.pack_into("<I", header, 4, 124)
    struct.pack_into("<IIIII", header, 12, 8, 8, 32, 0, 1)
    struct.pack_into("<I", header, 76, 32)
    struct.pack_into("<I", header, 80, 0x4)  # DDPF_FOURCC
    header[84:88] = b"DXT1"
    block = struct.pack("<HHI", 0xFFFF, 0x0000, 0x11441144)
    (tmp_path / "img.dds").write_bytes(bytes(header) + block * 4)
    clean = run_check({"type": "image", "path": "img.dds"},
                      base_dir=str(tmp_path), bundle_dir=None)
    assert clean.passed, clean.failures
    with open(tmp_path / "img.dds", "ab") as fh:
        fh.write(SCRIPT)
    result = run_check({"type": "image", "path": "img.dds"},
                       base_dir=str(tmp_path), bundle_dir=None)
    assert not result.passed
    assert any("trailing data" in f for f in result.failures)


def test_trailing_script_fails_diff_side(tmp_path, good_png):
    _ffmpeg(["-i", str(good_png), str(tmp_path / "img.ppm")])
    shutil.copy(tmp_path / "img.ppm", tmp_path / "other.ppm")
    with open(tmp_path / "other.ppm", "ab") as fh:
        fh.write(SCRIPT)
    result = run_check(
        {"type": "diff", "before": "img.ppm", "after": "other.ppm"},
        base_dir=str(tmp_path), bundle_dir=None)
    assert not result.passed
    assert any("after" in f and "trailing data" in f
               for f in result.failures), result.failures


def test_pcx_palette_is_not_trailing(tmp_path):
    # Raw 8-bit PCX, 4x2, plus the 0x0C + 768-byte palette.
    header = bytearray(128)
    header[0] = 0x0A
    header[1] = 5
    header[2] = 0  # raw
    header[3] = 8
    struct.pack_into("<HHHH", header, 4, 0, 0, 3, 1)
    header[65] = 1
    struct.pack_into("<H", header, 66, 4)
    data = bytes(header) + bytes(range(8)) + b"\x0c" + bytes(768)
    path = tmp_path / "pal.pcx"
    path.write_bytes(data)
    assert trailing_data_bytes(str(path), "pcx") == 0
    path.write_bytes(data + SCRIPT)
    assert trailing_data_bytes(str(path), "pcx") > 0


def test_qoi_trailing_already_fails_decode(tmp_path, good_png):
    _ffmpeg(["-i", str(good_png), str(tmp_path / "img.qoi")])
    with open(tmp_path / "img.qoi", "ab") as fh:
        fh.write(SCRIPT)
    result = run_check({"type": "image", "path": "img.qoi"},
                       base_dir=str(tmp_path), bundle_dir=None)
    assert not result.passed


# -------------------------------------------------------- probed sound --

def test_gigapixel_header_fails_before_decode(tmp_path):
    bomb = (b"\x89PNG\r\n\x1a\n"
            + _chunk(b"IHDR", struct.pack(">IIBBBBB", 20000, 20000,
                                          8, 2, 0, 0, 0))
            + _chunk(b"IEND", b""))
    (tmp_path / "bomb.png").write_bytes(bomb)
    result = run_check({"type": "image", "path": "bomb.png"},
                       base_dir=str(tmp_path), bundle_dir=None)
    assert not result.passed
    assert any("100 megapixels" in f for f in result.failures)


def test_metadata_needle_is_not_a_field():
    with pytest.raises(ClaimError, match="contains_text"):
        parse_claim({"claim": "x", "checks": [
            {"type": "image", "path": "good.png",
             "contains_text": "hello"}]})


def test_16bit_diff_honesty(tmp_path, good_png):
    _ffmpeg(["-i", str(good_png), "-pix_fmt", "rgb48be",
             str(tmp_path / "rgb16.png")])
    result = run_check(
        {"type": "diff", "before": "good.png", "after": "rgb16.png"},
        base_dir=str(tmp_path), bundle_dir=None)
    assert result.passed, result.failures
    assert result.evidence["mean_diff"] == 0.0
