"""Loop cycle 117 (IMAGE adversarial round 5).

Bugs pinned here (all reproduced before the fix):
- Animated sampling was fps-over-duration with CFR vsync: a 10ms
  content frame between two 5s blanks was stepped over (GIF and
  APNG judged blank), a 2-frame GIF was judged on 24 duplicated
  frames, and a delta-frame animated WebP was pasted onto a fresh
  transparent canvas per frame instead of composited with its
  blend/dispose flags. Animations within the frame budget now
  decode frame for frame; diff pairs frames by normalized
  timeline position.
- diff `identical` ignored animation timing: the same frames at
  100x duration, looped forever vs once, or padded to a different
  frame count measured identical. Frame total/duration/loop are
  recorded and must agree.
- Colour-profile signature only knew PNG gAMA/cHRM/iCCP/sRGB and
  JPEG ICC, and only compared same-family: PNG cICP, WebP/TIFF
  ICC, AVIF colr, and a gamma-tagged PNG vs a plain BMP of the
  same pixels all measured identical / passed a screenshot
  baseline.
- Trailing polyglots passed: JPEG/GIF/WebP/BMP/AVIF with script,
  zip, or a second image appended (and PNG+PNG) decoded clean and
  diffed identical. The logical end is now parsed per container;
  declared gain-map/MPF second JPEGs and padding still pass.
- SVG active scan missed namespaced <s:script>, CSS @keyframes /
  :hover, external srcset, xml-stylesheet PIs, DOCTYPE entity
  subsets, nested data:image/svg+xml carrying script, and any
  script inside a gzipped .svgz (compressed bytes were scanned).
- Format lies: PNG named .ico/.cur/.mpo/.heics/.avifs/.pjpeg/.jng
  passed (unknown extension), plain SVG named .svgz and gzipped
  SVG named .svg passed, and a multi-size ICO was judged on its
  16px first entry instead of the largest.
- A 100000x1000 SVG failed to decode (librsvg refuses the native
  raster) and a 10000x10000 SVG allocated the full raster to
  judge a thumbnail; SVG now renders at judged size.
- Screenshot baseline parity: a blank baseline matching a blank
  shot passed (diff rejects blank/blank), and a polyglot or
  profile-mismatched baseline passed.
"""
import base64
import gzip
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


def _chunk(tag, data):
    return (struct.pack(">I", len(data)) + tag + data
            + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))


def _png(path, width=200, height=150, rect=True, extra=b"",
         trailer=b""):
    rows = b""
    for y in range(height):
        if rect and 20 <= y < 100:
            rows += b"\x00" + W * 20 + B * 100 + W * (width - 120)
        else:
            rows += b"\x00" + W * width
    data = (b"\x89PNG\r\n\x1a\n"
            + _chunk(b"IHDR", struct.pack(">IIBBBBB", width, height,
                                          8, 6, 0, 0, 0))
            + extra + _chunk(b"IDAT", zlib.compress(rows))
            + _chunk(b"IEND", b"") + trailer)
    with open(path, "wb") as fh:
        fh.write(data)
    return str(path)


def _ffmpeg(args):
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error",
                    "-y"] + args, check=True, capture_output=True,
                   timeout=120)


def _lavfi(path, vf, extra, rate=10, duration=0.2, size="200x150"):
    _ffmpeg(["-f", "lavfi", "-i",
             f"color=c=white:s={size}:r={rate}:d={duration}",
             "-vf", vf] + extra + [str(path)])


_RECT_VF = "drawbox=x=20:y=20:w=100:h=80:color=black:t=fill"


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


# ------------------------------------------------------ animated frames

def test_brief_content_frame_is_judged(tmp_path):
    _png(tmp_path / "blank.png", rect=False)
    _png(tmp_path / "content.png")
    (tmp_path / "concat.txt").write_text(
        "file 'blank.png'\nduration 5\n"
        "file 'content.png'\nduration 0.01\n"
        "file 'blank.png'\nduration 5\n"
        "file 'blank.png'\n")
    for name, extra in (("brief.gif", ["-loop", "0"]),
                        ("brief.png", ["-c:v", "apng", "-plays", "0",
                                       "-f", "apng"])):
        _ffmpeg(["-f", "concat", "-safe", "0", "-i",
                 str(tmp_path / "concat.txt"), *vfr_args()]
                + extra + [str(tmp_path / name)])
        result = _image(tmp_path, name)
        assert result.passed, (name, result.failures)
        assert result.evidence["frames_sampled"] == \
            result.evidence["frames_total"]


def test_animation_evidence_is_frame_exact(tmp_path):
    _lavfi(tmp_path / "anim.gif",
           _RECT_VF + ":enable='lt(n,1)'", ["-loop", "0"])
    result = _image(tmp_path, "anim.gif")
    assert result.passed, result.failures
    # Not 24 CFR duplicates of a 2-frame file.
    assert result.evidence["frames_sampled"] == 2
    assert result.evidence["frames_total"] == 2
    assert result.evidence["animation_duration_seconds"] == pytest.approx(
        0.2, abs=0.05)
    assert result.evidence["loop"] == 0


def test_diff_identical_requires_animation_timing(tmp_path):
    vf = _RECT_VF + ":enable='lt(n,1)'"
    _lavfi(tmp_path / "fast.gif", vf, ["-loop", "0"], rate=10)
    _lavfi(tmp_path / "slow.gif", vf, ["-loop", "0"], rate=1,
           duration=2)
    _lavfi(tmp_path / "once.gif", vf, ["-loop", "1"], rate=10)
    for other in ("slow.gif", "once.gif"):
        result = _diff(tmp_path, "fast.gif", other)
        assert result.passed, (other, result.failures)
        assert result.evidence["mean_diff"] == 0.0
        assert result.evidence["identical"] is False, other
    # Same timeline padded to more frames: mean 0 (timeline
    # pairing), still not identical (frame total differs).
    _lavfi(tmp_path / "two.png", _RECT_VF + ":enable='lt(n,1)'",
           ["-c:v", "apng", "-plays", "0", "-f", "apng"], rate=10)
    _lavfi(tmp_path / "four.png", _RECT_VF + ":enable='lt(n,2)'",
           ["-c:v", "apng", "-plays", "0", "-f", "apng"], rate=20)
    result = _diff(tmp_path, "two.png", "four.png")
    assert result.passed, result.failures
    assert result.evidence["mean_diff"] == 0.0
    assert result.evidence["identical"] is False
    assert result.evidence["frames_total_a"] == 2
    assert result.evidence["frames_total_b"] == 4


def test_animated_webp_delta_frames_composite(tmp_path):
    # Frame 2 is a white delta rect over the black rect: judged
    # on a fresh transparent canvas it diffed hugely from the
    # same animation as APNG; composited, it is identical.
    vf = _RECT_VF + ":enable='lt(n,1)'"
    _lavfi(tmp_path / "delta.png", vf,
           ["-c:v", "apng", "-plays", "0", "-f", "apng"])
    _lavfi(tmp_path / "delta.webp", vf,
           ["-c:v", "libwebp_anim", "-lossless", "1", "-loop", "0"])
    result = _diff(tmp_path, "delta.png", "delta.webp")
    assert result.passed, result.failures
    assert result.evidence["mean_diff"] == 0.0
    assert result.evidence["identical"] is True


# ------------------------------------------------------ colour profiles

def test_png_cicp_profile_differs(tmp_path):
    _png(tmp_path / "plain.png")
    _png(tmp_path / "cicp.png",
         extra=_chunk(b"cICP", bytes([9, 16, 0, 1])))
    result = _image(tmp_path, "cicp.png")
    assert result.passed, result.failures
    assert result.evidence["color_profile"]["sha256"]
    result = _diff(tmp_path, "plain.png", "cicp.png")
    assert not result.passed
    assert result.evidence["color_profile_differs"] is True
    assert result.evidence["identical"] is False


def test_webp_icc_profile_differs(tmp_path):
    _lavfi(tmp_path / "still.webp", _RECT_VF,
           ["-frames:v", "1", "-c:v", "libwebp", "-lossless", "1"],
           duration=0.1)
    data = (tmp_path / "still.webp").read_bytes()

    def chunk(cc, payload):
        return (cc + struct.pack("<I", len(payload)) + payload
                + (b"\x00" if len(payload) & 1 else b""))
    vp8x = chunk(b"VP8X", bytes([0x20, 0, 0, 0])
                 + (199).to_bytes(3, "little")
                 + (149).to_bytes(3, "little"))
    iccp = chunk(b"ICCP", b"FAKEICC" * 20)
    body = b"WEBP" + vp8x + iccp + data[12:]
    (tmp_path / "icc.webp").write_bytes(
        b"RIFF" + struct.pack("<I", len(body)) + body)
    result = _image(tmp_path, "icc.webp")
    assert result.passed, result.failures
    assert result.evidence["color_profile"] == {
        "family": "webp",
        "sha256": result.evidence["color_profile"]["sha256"]}
    assert result.evidence["color_profile"]["sha256"]
    result = _diff(tmp_path, "still.webp", "icc.webp")
    assert not result.passed
    assert result.evidence["identical"] is False


def test_cross_format_profile_differs_and_baseline(tmp_path):
    # Gamma-tagged PNG vs plain BMP, same pixels: renders differ
    # in a colour-managed viewer, so neither diff nor a
    # screenshot baseline may call them the same.
    _png(tmp_path / "gamma.png",
         extra=_chunk(b"gAMA", struct.pack(">I", 1000)))
    _lavfi(tmp_path / "plain.bmp", _RECT_VF, ["-frames:v", "1"],
           duration=0.1)
    result = _diff(tmp_path, "gamma.png", "plain.bmp")
    assert not result.passed
    assert result.evidence["identical"] is False
    result = _shot(tmp_path, "plain.bmp", baseline="gamma.png")
    assert not result.passed
    assert "colour profile" in " ".join(result.failures)


# ------------------------------------------------------ trailing polyglot

@pytest.mark.parametrize("name,extra", [
    ("img.jpg", ["-frames:v", "1", "-q:v", "2"]),
    ("img.gif", ["-frames:v", "1"]),
    ("img.webp", ["-frames:v", "1", "-c:v", "libwebp",
                  "-lossless", "1"]),
    ("img.bmp", ["-frames:v", "1"]),
])
def test_trailing_data_fails(tmp_path, name, extra):
    _lavfi(tmp_path / name, _RECT_VF, extra, duration=0.1)
    clean = _image(tmp_path, name)
    assert clean.passed, clean.failures
    data = (tmp_path / name).read_bytes()
    (tmp_path / name).write_bytes(
        data + b"<html><script>alert(1)</script>")
    result = _image(tmp_path, name)
    assert not result.passed, name
    assert "trailing data" in " ".join(result.failures)
    # Screenshot file parity: same verdict through screenshot.
    result = _shot(tmp_path, name)
    assert not result.passed, name


def test_png_second_png_and_avif_trailing_fail(tmp_path):
    _png(tmp_path / "plain.png")
    data = (tmp_path / "plain.png").read_bytes()
    (tmp_path / "double.png").write_bytes(data + data)
    result = _image(tmp_path, "double.png")
    assert not result.passed
    assert "trailing data" in " ".join(result.failures)
    encoders = subprocess.run(
        ["ffmpeg", "-hide_banner", "-encoders"],
        capture_output=True, text=True, timeout=60).stdout
    if "libaom-av1" not in encoders:
        pytest.skip("no AV1 encoder for AVIF fixture")
    _lavfi(tmp_path / "img.avif", _RECT_VF,
           ["-frames:v", "1", "-c:v", "libaom-av1",
            "-still-picture", "1"], duration=0.1)
    assert _image(tmp_path, "img.avif").passed
    data = (tmp_path / "img.avif").read_bytes()
    (tmp_path / "img.avif").write_bytes(data + b"<script>alert(1)")
    result = _image(tmp_path, "img.avif")
    assert not result.passed
    assert "trailing data" in " ".join(result.failures)


def test_declared_gainmap_jpeg_and_padding_pass(tmp_path):
    _lavfi(tmp_path / "img.jpg", _RECT_VF,
           ["-frames:v", "1", "-q:v", "2"], duration=0.1)
    data = (tmp_path / "img.jpg").read_bytes()
    (tmp_path / "pad.jpg").write_bytes(data + b"\x00\x00\r\n")
    assert _image(tmp_path, "pad.jpg").passed
    xmp = (b"http://ns.adobe.com/xap/1.0/\x00"
           b'<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF '
           b'xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
           b'<rdf:Description '
           b'xmlns:hdrgm="http://ns.adobe.com/hdr-gain-map/1.0/" '
           b'hdrgm:Version="1.0"/></rdf:RDF></x:xmpmeta>')
    seg = b"\xff\xe1" + struct.pack(">H", len(xmp) + 2) + xmp
    (tmp_path / "gainmap.jpg").write_bytes(
        data[:2] + seg + data[2:] + data)
    result = _image(tmp_path, "gainmap.jpg")
    assert result.passed, result.failures


# ------------------------------------------------------ SVG active

_RECT = '<rect x="20" y="20" width="100" height="80" fill="black"/>'


def _svg(tmp_path, name, body, head=""):
    (tmp_path / name).write_text(
        head + '<svg xmlns="http://www.w3.org/2000/svg" '
        'xmlns:xlink="http://www.w3.org/1999/xlink" '
        'width="200" height="150">' + body + "</svg>")
    return name


@pytest.mark.parametrize("name,body,head", [
    ("ns-script", '<s:script xmlns:s="http://www.w3.org/2000/svg">'
                  "alert(1)</s:script>" + _RECT, ""),
    ("css-anim", "<style>@keyframes x{from{opacity:0}"
                 "to{opacity:1}} rect{animation:x 1s infinite}"
                 "</style>" + _RECT, ""),
    ("css-hover", "<style>rect:hover{fill:white}</style>" + _RECT,
     ""),
    ("srcset", '<image width="200" height="150" '
               'srcset="https://example.com/x.png 1x"/>' + _RECT, ""),
    ("pi-style", _RECT,
     '<?xml-stylesheet href="https://example.com/x.css"?>'),
    ("doctype-entity", '<a href="&js;">' + _RECT + "</a>",
     '<!DOCTYPE svg [<!ENTITY js "javascript:alert(1)">]>'),
    ("data-html-link",
     '<a href="data:text/html,<script>alert(1)</script>">'
     + _RECT + "</a>", ""),
])
def test_svg_active_variants_fail(tmp_path, name, body, head):
    result = _image(tmp_path, _svg(tmp_path, f"{name}.svg", body,
                                   head))
    assert not result.passed, name
    assert "svg carries" in " ".join(result.failures)


def test_svg_nested_data_document_scanned(tmp_path):
    evil = base64.b64encode(
        b'<svg xmlns="http://www.w3.org/2000/svg" width="200" '
        b'height="150"><script>alert(1)</script>'
        b'<rect width="100" height="80" fill="black"/></svg>'
    ).decode()
    body = (f'<image width="200" height="150" '
            f'href="data:image/svg+xml;base64,{evil}"/>' + _RECT)
    result = _image(tmp_path, _svg(tmp_path, "nested.svg", body))
    assert not result.passed
    assert "svg carries" in " ".join(result.failures)
    clean = base64.b64encode(
        b'<svg xmlns="http://www.w3.org/2000/svg" width="200" '
        b'height="150"><rect x="20" y="20" width="100" '
        b'height="80" fill="black"/></svg>').decode()
    body = (f'<image width="200" height="150" '
            f'href="data:image/svg+xml;base64,{clean}"/>')
    result = _image(tmp_path, _svg(tmp_path, "nested-clean.svg",
                                   body))
    assert result.passed, result.failures


def test_svgz_script_and_compression_lies(tmp_path):
    evil = (b'<svg xmlns="http://www.w3.org/2000/svg" width="200" '
            b'height="150"><script>alert(1)</script>'
            b'<rect x="20" y="20" width="100" height="80" '
            b'fill="black"/></svg>')
    (tmp_path / "evil.svgz").write_bytes(gzip.compress(evil))
    result = _image(tmp_path, "evil.svgz")
    assert not result.passed
    assert "svg carries" in " ".join(result.failures)
    clean = evil.replace(b"<script>alert(1)</script>", b"")
    (tmp_path / "plain.svgz").write_bytes(clean)
    result = _image(tmp_path, "plain.svgz")
    assert not result.passed
    assert "svgz" in " ".join(result.failures)
    (tmp_path / "gz.svg").write_bytes(gzip.compress(clean))
    result = _image(tmp_path, "gz.svg")
    assert not result.passed
    assert "svgz" in " ".join(result.failures)
    (tmp_path / "ok.svgz").write_bytes(gzip.compress(clean))
    assert _image(tmp_path, "ok.svgz").passed


# ------------------------------------------------------ format lies / ICO

@pytest.mark.parametrize("ext", ["ico", "cur", "mpo", "heics",
                                 "avifs", "pjpeg", "jng"])
def test_png_named_other_formats_fail(tmp_path, ext):
    _png(tmp_path / "plain.png")
    shutil.copy(tmp_path / "plain.png", tmp_path / f"lie.{ext}")
    result = _image(tmp_path, f"lie.{ext}")
    assert not result.passed, ext
    assert "format is png" in " ".join(result.failures)


def test_multi_size_ico_judged_at_largest_entry(tmp_path):
    small = _png(tmp_path / "small.png", 16, 16, rect=False)
    big = _png(tmp_path / "big.png", 200, 150)
    entries = []
    offset = 6 + 2 * 16
    blobs = []
    for path, width, height in ((small, 16, 16), (big, 200, 150)):
        data = open(path, "rb").read()
        entries.append(struct.pack(
            "<BBBBHHII", width, height, 0, 0, 1, 32,
            len(data), offset))
        blobs.append(data)
        offset += len(data)
    (tmp_path / "multi.ico").write_bytes(
        struct.pack("<HHH", 0, 1, 2) + b"".join(entries)
        + b"".join(blobs))
    result = _image(tmp_path, "multi.ico", min_width=200)
    assert result.passed, result.failures
    assert result.evidence["width"] == 200
    assert result.evidence["format"] == "ico"


# ------------------------------------------------------ huge SVG

def test_huge_svg_renders_at_judged_size(tmp_path):
    (tmp_path / "huge.svg").write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" width="100000" '
        'height="1000"><rect x="0" y="0" width="50000" '
        'height="1000" fill="black"/></svg>')
    result = _image(tmp_path, "huge.svg", min_width=100000)
    assert result.passed, result.failures
    assert result.evidence["sampled_dimensions"][0] == 640


# ------------------------------------------------------ screenshot parity

def test_screenshot_baseline_blank_and_polyglot_fail(tmp_path):
    _png(tmp_path / "blank.png", rect=False)
    _png(tmp_path / "blank2.png", rect=False)
    result = _shot(tmp_path, "blank.png", not_blank=False,
                   baseline="blank2.png")
    assert not result.passed
    assert "baseline is blank" in " ".join(result.failures)
    _png(tmp_path / "plain.png")
    _lavfi(tmp_path / "base.jpg", _RECT_VF,
           ["-frames:v", "1", "-q:v", "2"], duration=0.1)
    data = (tmp_path / "base.jpg").read_bytes()
    (tmp_path / "base.jpg").write_bytes(data + b"<script>alert(1)")
    result = _shot(tmp_path, "plain.png", baseline="base.jpg")
    assert not result.passed
    assert "trailing data" in " ".join(result.failures)
