"""Loop cycle 5 (IMAGE checks adversarial): formats, EXIF, alpha,
huge dimensions, truncation, animation.

Bugs pinned here (all reproduced before the fix):
- Fully transparent PNG with colourful RGB under alpha=0 PASSED
  not-blank; a black square drawn only in alpha FAILED as blank.
  Diff likewise compared invisible RGB.
- EXIF orientation ignored: a 320x240 JPEG with orientation 6
  (displayed 240x320) failed width=240/height=320 and passed the
  stored dims; diff against an upright copy errored out.
- Truncated/header-only files PASSED with not_blank=false (and
  visual allow_blank=True) on header dimensions alone, including
  0x0 dims and a 30000x30000 header. A 30%-truncated JPEG/GIF even
  passed not-blank: ffmpeg decodes a partial frame and exits 0.
- Animated images judged on frame 1: GIF/APNG first-frame-blank
  failed; animated WebP failed outright (ffmpeg cannot decode it);
  diff called two GIFs identical when only later frames differed.
- SVG viewBox-only / percent sizes reported ffprobe's 100x100
  default; an MP4 renamed as image passed on stream dimensions.
- 1px checkerboard downscaled to 64x64 averaged to grey = "blank".
"""
import os
import shutil
import struct
import subprocess
import sys
import zlib

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof import checks, visual  # noqa: E402
from showproof.checks import run_check  # noqa: E402

pytestmark = pytest.mark.skipif(
    not shutil.which("ffmpeg") or not shutil.which("ffprobe"),
    reason="ffmpeg/ffprobe required")


# ------------------------------------------------------------ fixtures

def _png_rgba(path, width, height, pixel):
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


def _ffmpeg(args):
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y"]
                   + args, check=True, capture_output=True, timeout=120)


def _lavfi_image(path, size="200x200", draw=True, extra=None):
    vf = ("drawbox=x=20:y=20:w=100:h=80:color=black:t=fill"
          if draw else "null")
    args = ["-f", "lavfi", "-i", f"color=c=white:s={size}",
            "-vf", vf, "-frames:v", "1"]
    if extra:
        args += extra
    _ffmpeg(args + [str(path)])
    return str(path)


def _lavfi_anim(path, codec_args, first_blank=True, size="200x200"):
    """1s at 5fps; content appears at t=0.4 (or vanishes then)."""
    enable = "gte(t,0.4)" if first_blank else "lt(t,0.4)"
    _ffmpeg(["-f", "lavfi", "-i", f"color=c=white:s={size}:r=5:d=1",
             "-vf", f"drawbox=x=20:y=20:w=100:h=80:color=black:t=fill"
                    f":enable='{enable}'"]
            + codec_args + [str(path)])
    return str(path)


def _check(path, **kw):
    check = {"type": "image", "path": str(path)}
    check.update(kw)
    return checks._check_image(check, ".", None)


def _exif_blob(orientation):
    # Minimal little-endian TIFF: IFD0 with one Orientation entry.
    return (b"II*\x00\x08\x00\x00\x00"          # header, IFD at 8
            + b"\x01\x00"                       # 1 entry
            + struct.pack("<HHI", 274, 3, 1)    # tag, SHORT, count
            + struct.pack("<H", orientation) + b"\x00\x00"
            + b"\x00\x00\x00\x00")              # no next IFD


@pytest.fixture(scope="module")
def media(tmp_path_factory):
    d = tmp_path_factory.mktemp("img5")
    m = {"dir": d}
    m["content_png"] = _lavfi_image(d / "content.png")
    m["blank_png"] = _lavfi_image(d / "blank.png", draw=False)
    m["solid_red"] = _png_rgba(d / "red.png", 100, 100,
                               lambda x, y: (255, 0, 0, 255))
    m["transparent"] = _png_rgba(
        d / "transparent.png", 200, 200,
        lambda x, y: (255, 0, 0, 0) if x < 100 else (255, 255, 255, 0))
    m["alpha_only"] = _png_rgba(
        d / "alpha.png", 200, 200,
        lambda x, y: (0, 0, 0, 255) if 20 <= x < 180 and 20 <= y < 180
        else (0, 0, 0, 0))
    m["checker"] = _png_rgba(
        d / "checker.png", 512, 512,
        lambda x, y: (0, 0, 0, 255) if (x + y) % 2 else (255, 255, 255, 255))
    m["jpeg"] = _lavfi_image(d / "content.jpg", size="320x240")
    m["webp"] = _lavfi_image(d / "content.webp",
                             extra=["-c:v", "libwebp"])
    m["gif_anim"] = _lavfi_anim(d / "anim.gif", [])
    m["apng_anim"] = _lavfi_anim(d / "anim.png",
                                 ["-c:v", "apng", "-plays", "0",
                                  "-f", "apng"])
    m["webp_anim"] = _lavfi_anim(d / "anim.webp",
                                 ["-c:v", "libwebp_anim", "-loop", "0"])
    m["mp4"] = str(d / "clip.mp4")
    _ffmpeg(["-f", "lavfi", "-i", "testsrc2=s=320x240:r=10:d=1",
             "-c:v", "libx264", "-pix_fmt", "yuv420p", m["mp4"]])
    return m


# ---------------------------------------------------------------- alpha

def test_fully_transparent_is_blank(media):
    _, failures = _check(media["transparent"])
    assert failures and "blank" in failures[0]
    assert visual.check_image(media["transparent"])["ok"] is False


def test_alpha_only_drawing_is_not_blank(media):
    _, failures = _check(media["alpha_only"])
    assert failures == []
    assert visual.check_image(media["alpha_only"])["ok"] is True


def test_solid_colour_is_blank(media):
    _, failures = _check(media["solid_red"])
    assert failures and "blank" in failures[0]


def test_diff_ignores_rgb_under_transparency(media, tmp_path):
    red = _png_rgba(tmp_path / "tred.png", 100, 100,
                    lambda x, y: (255, 0, 0, 0))
    blue = _png_rgba(tmp_path / "tblue.png", 100, 100,
                     lambda x, y: (0, 0, 255, 0))
    white = _png_rgba(tmp_path / "white.png", 100, 100,
                      lambda x, y: (255, 255, 255, 255))
    assert visual.diff_images(red, blue)["identical"] is True
    # Transparent vs opaque white differ on a dark backdrop.
    assert visual.diff_images(red, white)["ok"] is False


def test_checkerboard_is_not_blank(media):
    # Not blank -- but the visual upgrade correctly rejects a
    # checkerboard as test-pattern evidence, not picture content.
    evidence, failures = _check(media["checker"])
    assert evidence["pattern_kind"] == "checkerboard"
    assert failures and "test pattern" in failures[0]
    assert "blank" not in failures[0]


# ----------------------------------------------------------------- EXIF

def test_jpeg_exif_orientation_swaps_display_dims(media, tmp_path):
    data = open(media["jpeg"], "rb").read()
    app1 = b"Exif\x00\x00" + _exif_blob(6)
    segment = b"\xff\xe1" + struct.pack(">H", len(app1) + 2) + app1
    rotated = tmp_path / "exif6.jpg"
    rotated.write_bytes(data[:2] + segment + data[2:])
    evidence, failures = _check(rotated, width=240, height=320)
    assert failures == []
    assert evidence["orientation"] == 6
    assert (evidence["stored_width"], evidence["stored_height"]) == (320, 240)
    # Stored dims are not the displayed dims.
    _, failures = _check(rotated, width=320, height=240)
    assert failures
    assert visual.check_image(str(rotated), min_height=300)["ok"] is True
    # Diff against an upright 240x320 image: same dimensions, no error.
    upright = _lavfi_image(tmp_path / "upright.jpg", size="240x320")
    diff = visual.diff_images(str(rotated), upright)
    assert diff["same_dimensions"] is True and "mean_diff" in diff


def test_png_exif_orientation(media, tmp_path):
    data = open(media["content_png"], "rb").read()

    def chunk(tag, payload):
        return (struct.pack(">I", len(payload)) + tag + payload
                + struct.pack(">I",
                              zlib.crc32(tag + payload) & 0xFFFFFFFF))
    # Insert eXIf right after IHDR (33 bytes: sig + IHDR chunk).
    rotated = tmp_path / "exif6.png"
    rotated.write_bytes(data[:33] + chunk(b"eXIf", _exif_blob(6))
                        + data[33:])
    header = visual.image_dimensions(str(rotated))
    assert (header["width"], header["height"]) == (200, 200)  # square
    assert header["orientation"] == 6


def test_webp_exif_header_parse(tmp_path):
    # VP8X (320x240 canvas) + EXIF orientation 6, no bitstream needed
    # for the header parser.
    def riff_chunk(tag, payload):
        return tag + struct.pack("<I", len(payload)) + payload \
            + (b"\x00" if len(payload) % 2 else b"")
    vp8x = bytes([0x08, 0, 0, 0]) + (319).to_bytes(3, "little") \
        + (239).to_bytes(3, "little")
    body = b"WEBP" + riff_chunk(b"VP8X", vp8x) \
        + riff_chunk(b"EXIF", _exif_blob(6))
    path = tmp_path / "exif6.webp"
    path.write_bytes(b"RIFF" + struct.pack("<I", len(body)) + body)
    header = visual.image_dimensions(str(path))
    assert (header["width"], header["height"]) == (240, 320)
    assert header["orientation"] == 6


def test_jpeg_marker_parsing_edges(tmp_path):
    # Fill-byte padding before SOF0 must not derail the scan.
    sof = (b"\xff\xd8\xff\xff\xff\xc0" + struct.pack(">H", 11)
           + b"\x08" + struct.pack(">HH", 240, 320) + b"\x01\x01\x11\x00")
    path = tmp_path / "pad.jpg"
    path.write_bytes(sof)
    assert checks._image_dimensions(str(path)) == (320, 240, "jpeg")
    # A fake SOF inside scan data (after SOS) must not count.
    fake = (b"\xff\xd8\xff\xda" + struct.pack(">H", 8)
            + b"\x01\x01\x00\x00\x3f\x00\x11\x22"
            + b"\xff\xc0" + struct.pack(">H", 11)
            + b"\x08" + struct.pack(">HH", 240, 320) + b"\x01\x01\x11\x00")
    path.write_bytes(fake)
    dims = checks._image_dimensions(str(path))
    assert dims is None or dims[:2] == (0, 0)
    _, failures = _check(path, not_blank=False)
    assert failures


def test_bmp_core_header_dims(tmp_path):
    # BITMAPCOREHEADER (DIB size 12): uint16 width/height.
    header = b"BM" + struct.pack("<IHHI", 26, 0, 0, 26) \
        + struct.pack("<IHHHH", 12, 320, 240, 1, 24)
    path = tmp_path / "core.bmp"
    path.write_bytes(header)
    assert checks._image_dimensions(str(path)) == (320, 240, "bmp")


# ------------------------------------------------- truncated / corrupt

@pytest.mark.parametrize("ext,codec", [
    ("png", []), ("jpg", []), ("gif", []),
    ("webp", ["-c:v", "libwebp"]), ("bmp", []),
])
def test_truncated_image_fails_even_not_blank_false(tmp_path, ext, codec):
    full = _lavfi_image(tmp_path / f"full.{ext}", extra=codec)
    data = open(full, "rb").read()
    for label, blob in (("30pct", data[:len(data) * 3 // 10]),
                        ("header", data[:40])):
        path = tmp_path / f"trunc-{label}.{ext}"
        path.write_bytes(blob)
        _, failures = _check(path, not_blank=False)
        assert failures, f"{ext} {label} passed on header alone"
        assert visual.check_image(str(path), allow_blank=True)["ok"] \
            is False


def test_truncated_jpeg_fails_even_when_decoder_conceals(
        tmp_path, monkeypatch):
    # CI's ffmpeg decoded the 30%-truncated JPEG above, exited 0
    # and logged nothing recognisable, so check_image passed it;
    # the local build logs "overread" and the same test passed.
    # Simulate the concealing decoder so the structure verdict
    # (no EOI) is what fails it, on every ffmpeg build.
    full = _lavfi_image(tmp_path / "full.jpg")
    data = open(full, "rb").read()
    path = tmp_path / "trunc-30pct.jpg"
    path.write_bytes(data[:len(data) * 3 // 10])
    metrics = {"luma_mean": 200.0, "luma_min": 0, "luma_max": 255,
               "range": 255, "saturation_mean": 0.0, "stdev": 50.0,
               "channel_range": 255, "content_fraction": 0.5}
    monkeypatch.setattr(visual, "image_metrics", lambda p: {
        "ok": True, "width": 200, "height": 200, "codec": "mjpeg",
        "format": "jpeg", "orientation": 1, "animated": False,
        "frames_sampled": 1, "metrics": metrics})
    ev = visual.check_image(str(path), allow_blank=True)
    assert ev["ok"] is False
    assert ev["decodable"] is False
    assert "EOI" in ev["error"]


def test_zero_dimensions_fail(tmp_path):
    def chunk(tag, payload):
        return (struct.pack(">I", len(payload)) + tag + payload
                + struct.pack(">I",
                              zlib.crc32(tag + payload) & 0xFFFFFFFF))
    path = tmp_path / "zero.png"
    path.write_bytes(b"\x89PNG\r\n\x1a\n"
                     + chunk(b"IHDR", struct.pack(">IIBBBBB", 0, 0,
                                                  8, 2, 0, 0, 0))
                     + chunk(b"IEND", b""))
    _, failures = _check(path, not_blank=False)
    assert failures


def test_huge_header_refused_before_decode(tmp_path):
    def chunk(tag, payload):
        return (struct.pack(">I", len(payload)) + tag + payload
                + struct.pack(">I",
                              zlib.crc32(tag + payload) & 0xFFFFFFFF))
    path = tmp_path / "huge.png"
    path.write_bytes(b"\x89PNG\r\n\x1a\n"
                     + chunk(b"IHDR", struct.pack(">IIBBBBB", 30000, 30000,
                                                  8, 2, 0, 0, 0))
                     + chunk(b"IEND", b""))
    evidence, failures = _check(path, not_blank=False, min_width=1000)
    assert failures and "megapixels" in failures[0]
    assert evidence["width"] == 30000
    assert visual.check_image(str(path), allow_blank=True)["ok"] is False
    stamp = visual.stamp_image(str(path), str(tmp_path / "s.png"), "PASS")
    assert stamp["ok"] is False and "megapixels" in stamp["error"]


def test_video_file_is_not_an_image(media):
    _, failures = _check(media["mp4"], not_blank=False)
    assert failures
    assert visual.check_image(media["mp4"])["ok"] is False
    renamed = os.path.join(str(media["dir"]), "clip.png")
    shutil.copyfile(media["mp4"], renamed)
    _, failures = _check(renamed)
    assert failures


# ------------------------------------------------------------- animation

@pytest.mark.parametrize("key", ["gif_anim", "apng_anim", "webp_anim"])
def test_animated_first_frame_blank_still_passes(media, key):
    evidence, failures = _check(media[key])
    assert failures == [], f"{key}: {failures}"
    assert evidence["animated"] is True
    assert evidence["frames_sampled"] > 1


def test_diff_sees_later_animation_frames(tmp_path):
    # Same first frames, different later frames: not identical.
    a = _lavfi_anim(tmp_path / "a.gif", [], first_blank=False)
    b = _lavfi_anim(tmp_path / "b.gif", [], first_blank=True)
    diff = visual.diff_images(a, b)
    assert diff["identical"] is False and diff["ok"] is False
    # 200px is inside diff's 320px budget, so the self-diff runs at
    # full size and identical is honestly claimable (the 192px
    # animation sampling cap used to make this a sampled match).
    self_diff = visual.diff_images(a, a)
    assert self_diff["identical"] is True
    assert self_diff["sampled_dimensions"] == [200, 200]
    # Beyond the budget the match is sampled only: ok, not identical.
    big = _lavfi_anim(tmp_path / "big.gif", [], first_blank=False,
                      size="400x400")
    big_diff = visual.diff_images(big, big)
    assert big_diff["ok"] is True and big_diff["identical"] is False
    assert big_diff["sampled_dimensions"] == [320, 320]
    # A still matching only the first frame does not match the animation.
    still = _lavfi_image(tmp_path / "still.gif")
    assert visual.diff_images(still, a)["ok"] is False


# ------------------------------------------------------------------- SVG

@pytest.mark.parametrize("name,svg", [
    ("plain", '<svg xmlns="http://www.w3.org/2000/svg" width="320" '
              'height="240"><rect width="320" height="240" fill="white"/>'
              '<rect x="20" y="20" width="100" height="80" '
              'fill="black"/></svg>'),
    ("viewbox", '<svg xmlns="http://www.w3.org/2000/svg" '
                'viewBox="0 0 320 240"><rect width="320" height="240" '
                'fill="white"/><rect x="20" y="20" width="100" '
                'height="80" fill="black"/></svg>'),
    ("percent", '<svg xmlns="http://www.w3.org/2000/svg" width="100%" '
                'height="100%" viewBox="0 0 320 240">'
                '<rect width="320" height="240" fill="white"/>'
                '<rect x="20" y="20" width="100" height="80" '
                'fill="black"/></svg>'),
    ("units", '<svg xmlns="http://www.w3.org/2000/svg" width="84.67mm" '
              'height="63.5mm" viewBox="0 0 320 240">'
              '<rect width="320" height="240" fill="white"/>'
              '<rect x="20" y="20" width="100" height="80" '
              'fill="black"/></svg>'),
])
def test_svg_dimensions(tmp_path, name, svg):
    path = tmp_path / f"{name}.svg"
    path.write_text(svg)
    evidence, failures = _check(path, width=320, height=240)
    assert failures == [], f"{name}: {failures}"
    assert evidence["format"] == "svg"


def test_svg_huge_and_dimensionless_fail(tmp_path):
    huge = tmp_path / "huge.svg"
    huge.write_text('<svg xmlns="http://www.w3.org/2000/svg" '
                    'width="100000" height="100000">'
                    '<rect width="100000" height="100000" '
                    'fill="black"/></svg>')
    _, failures = _check(huge, not_blank=False)
    assert failures and "megapixels" in failures[0]
    bare = tmp_path / "bare.svg"
    bare.write_text('<svg xmlns="http://www.w3.org/2000/svg">'
                    '<rect width="10" height="10" fill="black"/></svg>')
    _, failures = _check(bare, not_blank=False)
    assert failures


# ------------------------------------------------------------------ AVIF

def _has_encoder(name):
    proc = subprocess.run(["ffmpeg", "-hide_banner", "-encoders"],
                          capture_output=True, text=True, timeout=30)
    return name in proc.stdout


@pytest.mark.skipif(not _has_encoder("libaom-av1"),
                    reason="libaom-av1 encoder required")
def test_avif_still_and_animated(tmp_path):
    still = str(tmp_path / "still.avif")
    _ffmpeg(["-f", "lavfi", "-i",
             "color=c=white:s=320x240,drawbox=x=20:y=20:w=100:h=80:"
             "color=black:t=fill",
             "-frames:v", "1", "-c:v", "libaom-av1", "-cpu-used", "8",
             "-still-picture", "1", still])
    evidence, failures = _check(still, width=320, height=240)
    assert failures == []
    assert evidence["format"] == "avif"
    # Animated AVIF: primary still is the blank first frame, the
    # sequence carries the content.
    anim = _lavfi_anim(tmp_path / "anim.avif",
                       ["-c:v", "libaom-av1", "-cpu-used", "8",
                        "-pix_fmt", "yuv420p"], size="160x120")
    evidence, failures = _check(anim)
    assert failures == []
    assert evidence["format"] == "avif" and evidence["animated"] is True


# --------------------------------------------------------------- formats

@pytest.mark.parametrize("key,fmt", [("content_png", "png"),
                                     ("jpeg", "jpeg"),
                                     ("webp", "webp")])
def test_still_formats_pass(media, key, fmt):
    evidence, failures = _check(media[key], min_width=100)
    assert failures == []
    assert evidence["format"] == fmt
    assert evidence["decodable"] is True


def test_image_claim_through_run_check(media):
    result = run_check({"type": "image", "path": media["transparent"]},
                       base_dir=".")
    assert result.passed is False
    result = run_check({"type": "image", "path": media["alpha_only"],
                        "min_width": 100}, base_dir=".")
    assert result.passed is True


def test_run_never_raises_on_timeout():
    proc = visual._run(["sleep", "5"], timeout=1)
    assert proc.returncode == 124
    assert "timed out" in proc.stderr


def test_decode_error_classification_ignores_metadata():
    # Attacker-controlled metadata/filename text must not fail a
    # valid image; only ffmpeg component log lines count.
    meta = ("Input #0, png_pipe, from '/tmp/corrupt-truncated.png':\n"
            "  Metadata:\n    title: corrupt truncated damaged\n")
    assert visual._decode_error_kind(meta, 0) is None
    assert visual._decode_error_kind("[mjpeg @ 0x123] overread 8\n", 0) \
        == "corrupt"
    assert visual._decode_error_kind(
        "[vist @ 0x1] Decoder (codec svg) not found\n", 1) \
        == "unsupported"
