"""Loop 225 (IMAGE round 8): prefix polyglots + sampled identity.

Bugs proven before fixing:
- Leading data PASSed: an HTML/script or ZIP prefix in front of a
  JPEG, GIF, or JPEG 2000 file decoded exactly like the clean
  file (those decoders scan forward for the signature), so the
  image/diff/baseline gates judged clean pixels while the bundle
  copy was a polyglot a browser sniffs as HTML. The trailing-data
  gate now has its mirror: leading_data_bytes.
- Sampled animation claimed identical: a 100-frame GIF/APNG
  differing only in frame 50 compared 12 sampled frames, measured
  mean diff 0, and reported identical=True. Identical now
  requires every frame compared, like full-size for stills.
- APNG acTL overstating the frame count (100 declared, 2 fcTL)
  recorded frames_total=100 and fps-sampled a 2-frame animation;
  fcTL chunks are the frames a viewer plays.
- Every uncompressed truecolour TGA failed: it starts
  00 00 02 00, byte-identical to a CUR header with count 0, and
  was judged a 0x0 cursor. Implausible ICO/CUR directories now
  fall through to ffprobe, which names the TGA.
- PNG bytes named .jls/.sgi/.rgb/.ras/.j2k/.jpx/.pnm/.targa
  PASSed: supported formats whose extensions were unmapped.

Probed sound (pinned): whitespace/NUL prefix padding (like
trailing padding), metadata secrets absent from evidence,
transparent-colourful blank, single-pixel diff honesty.
"""
import json
import os
import shutil
import struct
import subprocess
import sys
import zlib

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.checks import run_check  # noqa: E402
from showproof.visual import leading_data_bytes  # noqa: E402

pytestmark = pytest.mark.skipif(
    not shutil.which("ffmpeg") or not shutil.which("ffprobe"),
    reason="ffmpeg/ffprobe required")

PREFIX = b"<html><script>alert(1)</script>"


def _chunk(tag, data):
    return (struct.pack(">I", len(data)) + tag + data
            + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))


def _png_bytes(width=200, height=150, marker=None, rect=(0, 0, 0)):
    rows = b""
    for y in range(height):
        row = b""
        for x in range(width):
            if 20 <= x < 120 and 20 <= y < 100:
                row += bytes(rect)
            elif marker is not None and (x, y) == marker:
                row += b"\x01\x01\x01"
            else:
                row += b"\xff\xff\xff"
        rows += b"\x00" + row
    return (b"\x89PNG\r\n\x1a\n"
            + _chunk(b"IHDR", struct.pack(">IIBBBBB", width, height,
                                          8, 2, 0, 0, 0))
            + _chunk(b"IDAT", zlib.compress(rows))
            + _chunk(b"IEND", b""))


@pytest.fixture
def good_png(tmp_path):
    path = tmp_path / "good.png"
    path.write_bytes(_png_bytes())
    return path


def _ffmpeg(args):
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error",
                    "-y"] + args, check=True, capture_output=True,
                   timeout=120)


def _image(tmp_path, name, **extra):
    return run_check({"type": "image", "path": name, **extra},
                     base_dir=str(tmp_path), bundle_dir=None)


def _encoded(tmp_path, good_png, name, args=()):
    _ffmpeg(["-i", str(good_png), *args, str(tmp_path / name)])
    return (tmp_path / name).read_bytes()


# ------------------------------------------------------ leading data --

@pytest.mark.parametrize("name,args", [
    ("img.jpg", []), ("img.gif", []),
    ("img.jp2", ["-c:v", "jpeg2000"]),
    ("img.j2k", ["-c:v", "jpeg2000"]),
])
def test_prefix_polyglot_fails_image(tmp_path, good_png, name, args):
    data = _encoded(tmp_path, good_png, name, args)
    clean = _image(tmp_path, name)
    assert clean.passed, (name, clean.failures)
    (tmp_path / name).write_bytes(PREFIX + data)
    result = _image(tmp_path, name)
    assert not result.passed, name
    if name.endswith(".gif"):
        # Some GIFs' prefix already defeats ffprobe's scan; the
        # verdict fails either way, and the leading gate fires
        # whenever the decoder does accept the prefix (unit-pin
        # below).
        assert leading_data_bytes(str(tmp_path / name),
                                  "gif") == len(PREFIX)
    else:
        assert any("leading data" in f for f in result.failures), \
            (name, result.failures)
        assert result.evidence["leading_bytes"] == len(PREFIX)


def test_zip_prefix_and_padding(tmp_path, good_png):
    data = _encoded(tmp_path, good_png, "img.jpg")
    (tmp_path / "zip.jpg").write_bytes(b"PK\x03\x04" + b"A" * 100
                                       + data)
    result = _image(tmp_path, "zip.jpg")
    assert not result.passed
    assert any("leading data" in f for f in result.failures)
    # Whitespace/NUL padding is not a polyglot (trailing parity).
    (tmp_path / "pad.jpg").write_bytes(b"\n\n\x00\x00" + data)
    assert leading_data_bytes(str(tmp_path / "pad.jpg"),
                              "jpeg") == 0
    result = _image(tmp_path, "pad.jpg")
    assert result.passed, result.failures


def test_prefix_fails_diff_and_baseline(tmp_path, good_png):
    data = _encoded(tmp_path, good_png, "img.jpg")
    (tmp_path / "pre.jpg").write_bytes(PREFIX + data)
    result = run_check(
        {"type": "diff", "before": "img.jpg", "after": "pre.jpg"},
        base_dir=str(tmp_path), bundle_dir=None)
    assert not result.passed
    assert any("after" in f and "leading data" in f
               for f in result.failures), result.failures
    # Screenshot baseline parity: prefix baseline, clean shot.
    shot = _encoded(tmp_path, good_png, "shot.jpg")
    assert shot
    result = run_check(
        {"type": "screenshot", "path": "shot.jpg",
         "baseline": "pre.jpg"},
        base_dir=str(tmp_path), bundle_dir=None)
    assert not result.passed
    assert any("baseline" in f and "leading data" in f
               for f in result.failures), result.failures
    # And a prefix shot against a clean baseline.
    result = run_check(
        {"type": "screenshot", "path": "pre.jpg",
         "baseline": "shot.jpg"},
        base_dir=str(tmp_path), bundle_dir=None)
    assert not result.passed
    assert any("leading data" in f for f in result.failures), \
        result.failures


# ------------------------------------------- sampled animation identity --

def _gif_100(tmp_path, name, mid_rect):
    frames = tmp_path / ("frames_" + name)
    frames.mkdir()
    for i in range(100):
        rect = mid_rect if i == 50 else (0, 0, 0)
        (frames / f"f{i:03d}.png").write_bytes(
            _png_bytes(marker=(i, 149), rect=rect))
    _ffmpeg(["-framerate", "100", "-i", str(frames / "f%03d.png"),
             str(tmp_path / name)])


def test_sampled_animation_is_not_identical(tmp_path):
    _gif_100(tmp_path, "a.gif", (0, 0, 0))
    _gif_100(tmp_path, "b.gif", (255, 0, 0))
    result = run_check(
        {"type": "diff", "before": "a.gif", "after": "b.gif"},
        base_dir=str(tmp_path), bundle_dir=None)
    # The differing frame is unsampled: mean 0 is a sampled match,
    # recorded as such -- never identical.
    assert result.evidence["frames_total_a"] == 100
    assert result.evidence["frames_compared"] < 100
    assert result.evidence["mean_diff"] == 0.0
    assert result.evidence["identical"] is False


def test_fully_compared_animation_can_be_identical(tmp_path,
                                                    good_png):
    _ffmpeg(["-i", str(good_png), "-frames:v", "1",
             str(tmp_path / "one.gif")])
    shutil.copy(tmp_path / "one.gif", tmp_path / "copy.gif")
    result = run_check(
        {"type": "diff", "before": "one.gif", "after": "copy.gif"},
        base_dir=str(tmp_path), bundle_dir=None)
    assert result.passed, result.failures
    assert result.evidence["identical"] is True


def test_apng_actl_overstatement_is_not_frames_total(tmp_path,
                                                     good_png):
    _ffmpeg(["-loop", "1", "-i", str(good_png), "-frames:v", "2",
             "-r", "10", "-f", "apng", str(tmp_path / "anim.png")])
    data = bytearray((tmp_path / "anim.png").read_bytes())
    at = data.find(b"acTL")
    assert at > 0, "ffmpeg did not write an APNG"
    declared = struct.unpack(">I", data[at + 4:at + 8])[0]
    assert declared == 2
    struct.pack_into(">I", data, at + 4, 100)
    length = struct.unpack(">I", data[at - 4:at])[0]
    crc = zlib.crc32(b"acTL" + bytes(data[at + 4:at + 4 + length]))
    struct.pack_into(">I", data, at + 4 + length, crc & 0xFFFFFFFF)
    (tmp_path / "lie.png").write_bytes(bytes(data))
    result = _image(tmp_path, "lie.png")
    assert result.passed, result.failures
    assert result.evidence["frames_total"] == 2
    assert result.evidence["frames_sampled"] == 2


# ------------------------------------------------------------ TGA/CUR --

def _tga_bytes(width=200, height=150):
    header = struct.pack("<BBBHHBHHHHBB", 0, 0, 2, 0, 0, 0, 0, 0,
                         width, height, 24, 0x20)
    pixels = b""
    for y in range(height):
        for x in range(width):
            if 20 <= x < 120 and 20 <= y < 100:
                pixels += b"\x00\x00\x00"
            else:
                pixels += b"\xff\xff\xff"
    return header + pixels


def test_uncompressed_tga_is_not_a_cursor(tmp_path):
    (tmp_path / "img.tga").write_bytes(_tga_bytes())
    result = _image(tmp_path, "img.tga", min_width=200)
    assert result.passed, result.failures
    assert result.evidence["format"] == "tga"
    # The same bytes named .cur are an extension lie, not a cursor.
    (tmp_path / "img.cur").write_bytes(_tga_bytes())
    result = _image(tmp_path, "img.cur")
    assert not result.passed


def test_real_ico_and_corrupt_ico(tmp_path, good_png):
    data = good_png.read_bytes()
    entry = struct.pack("<BBBBHHII", 200, 150, 0, 0, 1, 32,
                        len(data), 6 + 16)
    (tmp_path / "img.ico").write_bytes(
        struct.pack("<HHH", 0, 1, 1) + entry + data)
    result = _image(tmp_path, "img.ico", min_width=200)
    assert result.passed, result.failures
    assert result.evidence["format"] == "ico"
    # Count-0 ICO directory is corrupt, not a pass.
    (tmp_path / "bad.ico").write_bytes(struct.pack("<HHH", 0, 1, 0))
    result = _image(tmp_path, "bad.ico")
    assert not result.passed


# ------------------------------------------------------- extension lies --

@pytest.mark.parametrize("ext", ["jls", "sgi", "rgb", "rgba", "bw",
                                 "ras", "sun", "j2k", "jpx", "jpf",
                                 "pnm", "targa"])
def test_png_named_supported_formats_fail(tmp_path, good_png, ext):
    shutil.copy(good_png, tmp_path / f"lie.{ext}")
    result = _image(tmp_path, f"lie.{ext}")
    assert not result.passed, ext
    assert any("format is png" in f for f in result.failures), \
        (ext, result.failures)


@pytest.mark.parametrize("name,args,fmt", [
    ("img.sgi", [], "sgi"),
    ("img.ras", ["-c:v", "sunrast"], "sunrast"),
    ("img.j2k", ["-c:v", "jpeg2000"], "jpeg2000"),
    ("img.ppm", [], "ppm"),
])
def test_real_new_extensions_pass(tmp_path, good_png, name, args,
                                  fmt):
    _encoded(tmp_path, good_png, name, args)
    if name.endswith(".ppm"):
        # .pnm is the family name for the same bytes.
        shutil.copy(tmp_path / name, tmp_path / "img.pnm")
        name = "img.pnm"
    result = _image(tmp_path, name, min_width=200)
    assert result.passed, (name, result.failures)
    assert result.evidence["format"] == fmt


# --------------------------------------------------------- probed sound --

def test_metadata_secret_not_in_evidence(tmp_path):
    png = _png_bytes()
    secret = b"SECRET_TOKEN_XYZ_12345"
    text = _chunk(b"tEXt", b"Comment\x00" + secret)
    (tmp_path / "s.png").write_bytes(png[:-12] + text + png[-12:])
    result = _image(tmp_path, "s.png")
    assert result.passed, result.failures
    assert secret.decode() not in json.dumps(result.evidence)
    assert secret.decode() not in " ".join(result.failures)


def test_transparent_colourful_is_blank(tmp_path):
    rows = b""
    for y in range(150):
        row = b""
        for x in range(200):
            row += b"\xff\x00\x00\x00" if x < 100 \
                else b"\x00\x00\xff\x00"
        rows += b"\x00" + row
    data = (b"\x89PNG\r\n\x1a\n"
            + _chunk(b"IHDR", struct.pack(">IIBBBBB", 200, 150,
                                          8, 6, 0, 0, 0))
            + _chunk(b"IDAT", zlib.compress(rows))
            + _chunk(b"IEND", b""))
    (tmp_path / "t.png").write_bytes(data)
    result = _image(tmp_path, "t.png")
    assert not result.passed
    assert any("blank" in f for f in result.failures)


def test_single_pixel_diff_honesty(tmp_path, good_png):
    (tmp_path / "one.png").write_bytes(
        _png_bytes(marker=(10, 10)))
    result = run_check(
        {"type": "diff", "before": "good.png", "after": "one.png",
         "min_changed_fraction": 0.01},
        base_dir=str(tmp_path), bundle_dir=None)
    assert not result.passed
    assert result.evidence["identical"] is False
    assert result.evidence["changed_fraction"] < 0.001
    assert result.evidence["max_diff"] > 100
