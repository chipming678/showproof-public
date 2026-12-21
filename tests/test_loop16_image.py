"""Loop cycle 16 (IMAGE + SCREENSHOT adversarial round 2).

Bugs pinned here (all reproduced before the fix):
- Near-blank images PASSED not-blank on stdev alone: a 245->255
  gradient (stdev 2.88), +-4 noise (2.58), white-on-248 (3.01),
  pink/green tint halves (6.5), a single black pixel in 100x100
  (2.55), and a lone loading-spinner ring in a 1280x800 screenshot
  (3.66). Blank now also requires channel range > 16 and at least
  0.05% of pixels visibly different from the dominant colour.
- A WebP whose VP8X canvas claimed 1920x1080 around a 64x64 VP8
  frame PASSED min_width=1920/min_height=1080 on the header alone.
  Header dimensions must now match the decoded stream (SVG exempt:
  the renderer picks its own raster size).
- Repeated metadata flipped reported dimensions away from the
  decoder: a second JPEG APP1 EXIF / PNG eXIf / WebP EXIF overrode
  the first (ffmpeg autorotates by the first), a second JPEG SOF
  overrode the frame size, and a TIFF thumbnail IFD overwrote the
  main image's dimensions/orientation. First wins everywhere.
- An SVG head full of unclosed "<!--" took ~19s in the comment
  strip regex (quadratic); it is linear now.
- Screenshot capture to the baseline path overwrote the known-good
  baseline and diffed the fresh shot against itself (mean diff 0,
  guaranteed PASS); file-mode baseline == screenshot and diff
  before == after were the same trivial pass. The baseline-diff /
  diff evidence image could also overwrite its own inputs in the
  bundle. A capture whose pixels were not the claimed viewport
  passed with the requested viewport recorded as evidence.
"""
import math
import os
import shutil
import struct
import subprocess
import sys
import time
import zlib

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof import checks, visual  # noqa: E402
from showproof import screenshot as screenshot_mod  # noqa: E402
from showproof.checks import run_check  # noqa: E402

pytestmark = pytest.mark.skipif(
    not shutil.which("ffmpeg") or not shutil.which("ffprobe"),
    reason="ffmpeg/ffprobe required")


# ------------------------------------------------------------ fixtures

def _png(path, width, height, pixel):
    def chunk(tag, data):
        return (struct.pack(">I", len(data)) + tag + data
                + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))
    rows = b"".join(
        b"\x00" + b"".join(bytes(pixel(x, y)) for x in range(width))
        for y in range(height))
    data = (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height,
                                         8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows))
            + chunk(b"IEND", b""))
    path.write_bytes(data)
    return str(path)


def _png_rect(path, width=800, height=600):
    """White page with a solid black content block."""
    return _png(path, width, height,
                lambda x, y: (0, 0, 0, 255)
                if 40 <= x < 340 and 40 <= y < 240
                else (255, 255, 255, 255))


def _ffmpeg(args):
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y"]
                   + args, check=True, capture_output=True, timeout=120)


def _check(path, **kw):
    return checks._check_image({"type": "image", "path": str(path), **kw},
                               ".", None)


# --------------------------------------------------------- near-blank

@pytest.mark.parametrize("name,pixel", [
    ("gradient245", lambda x, y: (245 + 10 * x // 399,) * 3 + (255,)),
    ("tint-halves", lambda x, y: (255, 242, 242, 255) if x < 200
     else (242, 255, 242, 255)),
    ("noise", lambda x, y: (128 + ((x * 7 + y * 13) % 9) - 4,) * 3
     + (255,)),
    ("white-on-248", lambda x, y: (255, 255, 255, 255)
     if 50 < x < 350 and 100 < y < 200 else (248, 248, 248, 255)),
])
def test_near_blank_fails_despite_stdev(tmp_path, name, pixel):
    path = _png(tmp_path / f"{name}.png", 400, 300, pixel)
    evidence, failures = _check(path)
    assert evidence["luma_stdev"] >= 2.0  # stdev alone used to pass
    assert evidence["channel_range"] <= 16
    assert failures and "blank" in failures[0]
    assert visual.check_image(path)["ok"] is False


def test_single_pixel_and_spinner_are_blank(tmp_path):
    one_px = _png(tmp_path / "px.png", 100, 100,
                  lambda x, y: (0, 0, 0, 255) if x == y == 50
                  else (255, 255, 255, 255))
    evidence, failures = _check(one_px)
    assert evidence["luma_stdev"] >= 2.0
    assert evidence["content_fraction"] < 0.0005
    assert failures and "blank" in failures[0]

    def spinner(x, y):
        d = math.hypot(x - 640, y - 400)
        return (80, 80, 80, 255) if 16 < d < 20 else (255, 255, 255, 255)
    ring = _png(tmp_path / "spin.png", 1280, 800, spinner)
    evidence, failures = _check(ring)
    assert failures and "blank" in failures[0], evidence


def test_sparse_but_real_content_passes(tmp_path):
    # 1% black block in a screenshot-sized image, and a 10x10 mark
    # in a 100x100 icon: sparse, but visible content.
    pct = _png(tmp_path / "pct.png", 1280, 800,
               lambda x, y: (0, 0, 0, 255) if x < 128 and y < 80
               else (255, 255, 255, 255))
    _, failures = _check(pct)
    assert failures == []
    icon = _png(tmp_path / "icon.png", 100, 100,
                lambda x, y: (0, 0, 0, 255) if 45 <= x < 55
                and 45 <= y < 55 else (255, 255, 255, 255))
    _, failures = _check(icon)
    assert failures == []
    # Alpha-only drawing still counts as content.
    alpha = _png(tmp_path / "alpha.png", 200, 200,
                 lambda x, y: (0, 0, 0, 255)
                 if 20 <= x < 180 and 20 <= y < 180 else (0, 0, 0, 0))
    evidence, failures = _check(alpha)
    assert failures == [] and evidence["content_fraction"] > 0.3


def test_near_blank_screenshot_file_fails(tmp_path):
    _png(tmp_path / "shell.png", 800, 600,
         lambda x, y: (246 + 9 * x // 799,) * 3 + (255,))
    result = run_check({"type": "screenshot", "path": "shell.png"},
                       base_dir=str(tmp_path))
    assert not result.passed
    assert any("blank" in f for f in result.failures)


# ------------------------------------------------- header dimension lie

def test_vp8x_canvas_lie_fails(tmp_path):
    small = tmp_path / "small.webp"
    _ffmpeg(["-f", "lavfi", "-i", "color=c=white:s=64x64",
             "-vf", "drawbox=x=8:y=8:w=40:h=40:color=black:t=fill",
             "-frames:v", "1", "-c:v", "libwebp", str(small)])
    data = small.read_bytes()
    pos, kept = 12, []
    while pos + 8 <= len(data):
        length = struct.unpack("<I", data[pos + 4:pos + 8])[0]
        if data[pos:pos + 4] in (b"VP8 ", b"VP8L", b"ALPH"):
            kept.append(data[pos:pos + 8 + length + (length & 1)])
        pos += 8 + length + (length & 1)

    def riff_chunk(tag, payload):
        return tag + struct.pack("<I", len(payload)) + payload \
            + (b"\x00" if len(payload) % 2 else b"")
    vp8x = bytes(4) + (1919).to_bytes(3, "little") \
        + (1079).to_bytes(3, "little")
    body = b"WEBP" + riff_chunk(b"VP8X", vp8x) + b"".join(kept)
    lie = tmp_path / "lie.webp"
    lie.write_bytes(b"RIFF" + struct.pack("<I", len(body)) + body)
    _, failures = _check(lie, min_width=1920, min_height=1080)
    assert failures and "header claims 1920x1080" in " ".join(failures)
    assert visual.check_image(str(lie), min_width=1920)["ok"] is False
    # The honest small file still passes at its real size.
    _, failures = _check(small, width=64, height=64)
    assert failures == []


def _exif_blob(orientation):
    return (b"II*\x00\x08\x00\x00\x00\x01\x00"
            + struct.pack("<HHI", 274, 3, 1)
            + struct.pack("<H", orientation) + b"\x00\x00\x00\x00\x00\x00")


def test_first_exif_wins_jpeg(tmp_path):
    base = tmp_path / "base.jpg"
    _ffmpeg(["-f", "lavfi", "-i", "color=c=white:s=320x240",
             "-vf", "drawbox=x=20:y=20:w=100:h=80:color=black:t=fill",
             "-frames:v", "1", str(base)])
    data = base.read_bytes()

    def app1(orientation):
        payload = b"Exif\x00\x00" + _exif_blob(orientation)
        return b"\xff\xe1" + struct.pack(">H", len(payload) + 2) + payload
    for name, first, second, want in (("61", 6, 1, (240, 320)),
                                      ("16", 1, 6, (320, 240))):
        path = tmp_path / f"exif{name}.jpg"
        path.write_bytes(data[:2] + app1(first) + app1(second) + data[2:])
        header = visual.image_dimensions(str(path))
        assert (header["width"], header["height"]) == want
        assert header["orientation"] == first
        _, failures = _check(path, width=want[0], height=want[1])
        assert failures == []


def test_tiff_thumbnail_ifd_does_not_overwrite_main(tmp_path):
    # IFD0: 400x300 orientation 1; chained IFD1 (thumbnail):
    # 40x30 orientation 6. Parser must report the main image.
    def ifd(entries, next_off):
        out = struct.pack("<H", len(entries))
        for tag, value in entries:
            typ = 3 if tag == 274 else 4
            raw = struct.pack("<H", value) + b"\x00\x00" if typ == 3 \
                else struct.pack("<I", value)
            out += struct.pack("<HHI", tag, typ, 1) + raw
        return out + struct.pack("<I", next_off)
    ifd1_off = 8 + 2 + 3 * 12 + 4
    blob = b"II*\x00" + struct.pack("<I", 8) \
        + ifd([(256, 400), (257, 300), (274, 1)], ifd1_off) \
        + ifd([(256, 40), (257, 30), (274, 6)], 0)
    path = tmp_path / "two.tiff"
    path.write_bytes(blob)
    header = visual.image_dimensions(str(path))
    assert (header["width"], header["height"]) == (400, 300)
    assert header["orientation"] == 1


def test_svg_unclosed_comments_are_linear(tmp_path):
    path = tmp_path / "evil.svg"
    path.write_text('<svg xmlns="http://www.w3.org/2000/svg" '
                    'width="320" height="240"><!--' + "<!--" * 15000)
    start = time.monotonic()
    header = visual.image_dimensions(str(path))
    assert time.monotonic() - start < 2.0
    assert (header["width"], header["height"]) == (320, 240)
    # A fake root inside a closed comment must not win.
    path.write_text('<!-- <svg width="1" height="1"> -->'
                    '<svg xmlns="http://www.w3.org/2000/svg" '
                    'width="320" height="240"></svg>')
    header = visual.image_dimensions(str(path))
    assert (header["width"], header["height"]) == (320, 240)


# ------------------------------------------- baseline / capture guards

def _fake_capture(monkeypatch, viewport=None, size=(800, 600)):
    calls = []

    def _capture(url, path, **kw):
        calls.append(path)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        _png_rect(_Path(path), *size)
        return {"ok": True, "browser": "fake",
                "captured_path": path,
                "viewport": viewport or {"width": kw.get("width", 1280),
                                         "height": kw.get("height", 800)}}
    monkeypatch.setattr(screenshot_mod, "capture_url", _capture)
    return calls


class _Path:
    """Minimal write_bytes shim so _png can write to a str path."""
    def __init__(self, path):
        self._path = path

    def write_bytes(self, data):
        with open(self._path, "wb") as fh:
            fh.write(data)


def test_baseline_same_file_fails(tmp_path):
    _png_rect(tmp_path / "base.png")
    result = run_check({"type": "screenshot", "path": "base.png",
                        "baseline": "base.png"},
                       base_dir=str(tmp_path))
    assert not result.passed
    assert "itself" in " ".join(result.failures)
    # Symlink alias is the same file too.
    os.symlink(tmp_path / "base.png", tmp_path / "alias.png")
    result = run_check({"type": "screenshot", "path": "alias.png",
                        "baseline": "base.png"},
                       base_dir=str(tmp_path))
    assert not result.passed


def test_capture_over_baseline_refused_and_baseline_kept(
        tmp_path, monkeypatch):
    _png_rect(tmp_path / "base.png")
    before = (tmp_path / "base.png").read_bytes()
    (tmp_path / "page.html").write_text("<h1>hi</h1>")
    calls = _fake_capture(monkeypatch)
    result = run_check(
        {"type": "screenshot", "url": "file:page.html",
         "path": "base.png", "baseline": "base.png",
         "viewport_width": 800, "viewport_height": 600},
        base_dir=str(tmp_path))
    assert not result.passed
    assert "overwrite the known-good baseline" in " ".join(result.failures)
    assert calls == []  # capture never ran
    assert (tmp_path / "base.png").read_bytes() == before


def test_capture_over_source_page_refused(tmp_path, monkeypatch):
    (tmp_path / "page.html").write_text("<h1>hi</h1>")
    calls = _fake_capture(monkeypatch)
    result = run_check(
        {"type": "screenshot", "url": "file:page.html",
         "path": "page.html"},
        base_dir=str(tmp_path))
    assert not result.passed
    assert "overwrite the source page" in " ".join(result.failures)
    assert calls == []
    assert (tmp_path / "page.html").read_text() == "<h1>hi</h1>"


def test_viewport_mismatch_fails(tmp_path, monkeypatch):
    (tmp_path / "page.html").write_text("<h1>hi</h1>")
    # Browser ignored the window size: 800x600 pixels, 1280x800 claim.
    _fake_capture(monkeypatch, viewport={"width": 1280, "height": 800},
                  size=(800, 600))
    result = run_check(
        {"type": "screenshot", "url": "file:page.html",
         "viewport_width": 1280, "viewport_height": 800},
        base_dir=str(tmp_path), bundle_dir=str(tmp_path / "bundle"))
    assert not result.passed
    assert "not the claimed viewport" in " ".join(result.failures)
    # Matching viewport passes.
    _fake_capture(monkeypatch, size=(800, 600))
    result = run_check(
        {"type": "screenshot", "url": "file:page.html",
         "viewport_width": 800, "viewport_height": 600},
        base_dir=str(tmp_path), bundle_dir=str(tmp_path / "bundle2"))
    assert result.passed, result.failures


def test_diff_same_file_and_diff_image_collision(tmp_path):
    bundle = tmp_path / "bundle"
    bundle.mkdir()
    _png_rect(bundle / "diff-after.png")
    _png_rect(bundle / "after.png")
    before = (bundle / "diff-after.png").read_bytes()
    result = run_check({"type": "diff", "before": "bundle/diff-after.png",
                        "after": "bundle/after.png"},
                       base_dir=str(tmp_path), bundle_dir=str(bundle))
    assert result.passed, result.failures
    # Diff evidence landed elsewhere; inputs untouched.
    assert (bundle / "diff-after.png").read_bytes() == before
    assert os.path.basename(result.evidence["diff_image"]) != \
        "diff-after.png"
    result = run_check({"type": "diff", "before": "bundle/after.png",
                        "after": "bundle/after.png"},
                       base_dir=str(tmp_path))
    assert not result.passed
    assert "same file" in " ".join(result.failures)


def test_baseline_diff_image_does_not_overwrite_shot(tmp_path):
    bundle = tmp_path / "bundle"
    bundle.mkdir()
    _png_rect(tmp_path / "base.png")
    _png_rect(bundle / "screenshot-baseline-diff.png")
    before = (bundle / "screenshot-baseline-diff.png").read_bytes()
    result = run_check(
        {"type": "screenshot",
         "path": "bundle/screenshot-baseline-diff.png",
         "baseline": "base.png"},
        base_dir=str(tmp_path), bundle_dir=str(bundle))
    assert result.passed, result.failures
    assert (bundle / "screenshot-baseline-diff.png").read_bytes() == before
    assert os.path.basename(result.evidence["baseline_diff_image"]) != \
        "screenshot-baseline-diff.png"
