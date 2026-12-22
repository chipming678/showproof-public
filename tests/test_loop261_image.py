"""Loop 261 (IMAGE round 9): aspect lies, structure lies, diff publish.

Bugs proven before fixing:
- Pixel aspect ignored: identical pixels with PNG pHYs / JFIF
  density / GIF aspect / TIFF resolution / BMP ppm claiming
  non-square pixels diffed mean 0, identical=True, and PASSed
  diff and screenshot baseline, though honouring viewers
  display one side stretched (SAR 2:1 = twice as wide).
- APNG structure lies: acTL declaring 1 frame with a content
  fcTL frame 2 (viewers play the declared blank frame), acTL
  after IDAT (viewers show the static default), and gapped
  sequence numbers (viewers reject) all PASSed on frames no
  viewer plays.
- WebP VP8X flag lies: clearing the animation flag on an
  animated WebP (libwebp rejects it) or carrying ICC/EXIF
  chunks with their flags clear (libwebp ignores them, so the
  judged orientation/profile was fiction) PASSed.
- Truncation concealed: a PNG whose IDAT zlib stream ends at
  half the rows (CRC recomputed, IEND present) decoded partial
  rows with exit 0 and PASSed; PNG without IEND, JPEG without
  EOI, and GIF without trailer PASSed too.
- Diff image publish followed symlinks: a planted symlink at
  the predictable bundle diff name was written through onto
  its target (victim file overwritten, check PASSed), and the
  baseline diff sha was re-read from the predictable path
  after writing, pinning whatever a sibling swapped in.

Probed sound (pinned): isotropic DPI keeps identity, valid
APNG default-image exclusion, alpha 8 blank vs alpha 48
content, metadata secrets absent from evidence/failures,
blank-vs-blank diff, single-pixel change not identical.
"""
import hashlib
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

pytestmark = pytest.mark.skipif(
    not shutil.which("ffmpeg") or not shutil.which("ffprobe"),
    reason="ffmpeg/ffprobe required")

W, H = 200, 150


def _chunk(tag, data):
    return (struct.pack(">I", len(data)) + tag + data
            + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))


def _rgba_rows(rect=True, alpha=255):
    rows = b""
    for y in range(H):
        row = b"\x00"
        for x in range(W):
            if rect and 20 <= x < 120 and 20 <= y < 100:
                row += bytes((200, 30, 30, alpha))
            else:
                row += bytes((255, 255, 255, 255))
        rows += row
    return zlib.compress(rows)


def _png(extra=b"", rect=True, alpha=255, idat=None, iend=True):
    out = (b"\x89PNG\r\n\x1a\n"
           + _chunk(b"IHDR", struct.pack(">IIBBBBB", W, H,
                                         8, 6, 0, 0, 0))
           + extra
           + _chunk(b"IDAT", _rgba_rows(rect, alpha)
                    if idat is None else idat))
    if iend:
        out += _chunk(b"IEND", b"")
    return out


def _ffmpeg(args):
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error",
                    "-y"] + args, check=True, capture_output=True,
                   timeout=120)


def _image(tmp_path, name, **extra):
    return run_check({"type": "image", "path": name, **extra},
                     base_dir=str(tmp_path), bundle_dir=None)


def _diff(tmp_path, before, after, bundle=None):
    return run_check({"type": "diff", "before": before,
                      "after": after},
                     base_dir=str(tmp_path),
                     bundle_dir=str(bundle) if bundle else None)


@pytest.fixture
def good(tmp_path):
    (tmp_path / "good.png").write_bytes(_png())
    return tmp_path


# ------------------------------------------------------ pixel aspect --

def test_png_phys_aspect_diff_and_baseline(good):
    phys = lambda x, y: _chunk(  # noqa: E731
        b"pHYs", struct.pack(">IIB", x, y, 1))
    (good / "square.png").write_bytes(_png(phys(2835, 2835)))
    (good / "wide.png").write_bytes(_png(phys(5670, 2835)))
    (good / "hidpi.png").write_bytes(_png(phys(11340, 11340)))
    result = _diff(good, "square.png", "wide.png")
    assert not result.passed
    assert result.evidence["mean_diff"] == 0.0
    assert result.evidence["identical"] is False
    assert result.evidence["pixel_aspect_differs"] is True
    assert result.evidence["display_aspect_ratio_b"] == \
        pytest.approx(2 * result.evidence["display_aspect_ratio_a"])
    assert any("pixel aspect" in f for f in result.failures)
    # Isotropic DPI is print size, not shape: identity stands.
    result = _diff(good, "square.png", "hidpi.png")
    assert result.passed, result.failures
    assert result.evidence["identical"] is True
    # Image evidence names the non-square pixels.
    result = _image(good, "wide.png")
    assert result.passed, result.failures
    assert result.evidence["sample_aspect_ratio"] == [1, 2] or \
        result.evidence["sample_aspect_ratio"] == [2, 1]
    # Baseline parity.
    result = run_check(
        {"type": "screenshot", "path": "square.png",
         "baseline": "wide.png"},
        base_dir=str(good), bundle_dir=None)
    assert not result.passed
    assert any("pixel aspect" in f for f in result.failures)


@pytest.mark.parametrize("name", ["img.jpg", "img.bmp", "img.gif"])
def test_aspect_lies_other_formats(good, name):
    _ffmpeg(["-i", str(good / "good.png"), str(good / name)])
    data = bytearray((good / name).read_bytes())
    if name.endswith(".jpg"):
        # ffmpeg writes no JFIF APP0; insert one claiming
        # 144x72 dpi (2:1 pixel aspect).
        app0 = (b"\xff\xe0" + struct.pack(">H", 16)
                + b"JFIF\x00\x01\x01\x01"
                + struct.pack(">HH", 144, 72) + b"\x00\x00")
        data = bytearray(data[:2]) + app0 + data[2:]
    elif name.endswith(".bmp"):
        struct.pack_into("<ii", data, 38, 5670, 2835)
    else:
        data[12] = 32  # GIF aspect byte: (32+15)/64
    (good / ("wide" + os.path.splitext(name)[1])).write_bytes(
        bytes(data))
    result = _diff(good, name,
                   "wide" + os.path.splitext(name)[1])
    assert not result.passed, (name, result.evidence)
    assert result.evidence["identical"] is False
    assert result.evidence["pixel_aspect_differs"] is True


# ------------------------------------------------------------- APNG --

def _apng(declared, contents, seq_start=0, actl_after_idat=False,
          default_rect=True):
    seq = seq_start
    out = (b"\x89PNG\r\n\x1a\n"
           + _chunk(b"IHDR", struct.pack(">IIBBBBB", W, H,
                                         8, 6, 0, 0, 0)))
    actl = _chunk(b"acTL", struct.pack(">II", declared, 0))
    if actl_after_idat:
        out += _chunk(b"IDAT", _rgba_rows(default_rect)) + actl
        for content in contents:
            out += _chunk(b"fcTL", struct.pack(
                ">IIIIIHHBB", seq, W, H, 0, 0, 1, 2, 0, 0))
            seq += 1
            out += _chunk(b"fdAT", struct.pack(">I", seq)
                          + _rgba_rows(content))
            seq += 1
    else:
        out += actl
        for i, content in enumerate(contents):
            out += _chunk(b"fcTL", struct.pack(
                ">IIIIIHHBB", seq, W, H, 0, 0, 1, 2, 0, 0))
            seq += 1
            if i == 0:
                out += _chunk(b"IDAT", _rgba_rows(content))
            else:
                out += _chunk(b"fdAT", struct.pack(">I", seq)
                              + _rgba_rows(content))
                seq += 1
    return out + _chunk(b"IEND", b"")


@pytest.mark.parametrize("name,data,needle", [
    # Declared 1: viewer plays only the blank first frame.
    ("decl1.png", _apng(1, [False, True]), "declares 1"),
    ("decl0.png", _apng(0, [True, True]), "zero frames"),
    ("seqgap.png", _apng(2, [True, True], seq_start=5),
     "sequence number 5"),
    # acTL after IDAT: viewer shows the static default.
    ("late.png", _apng(2, [False, False], actl_after_idat=True),
     "acTL appears after IDAT"),
])
def test_apng_structure_lies_fail(good, name, data, needle):
    (good / name).write_bytes(data)
    result = _image(good, name)
    assert not result.passed, name
    assert any(needle in f for f in result.failures), \
        (name, result.failures)


def test_apng_valid_and_default_exclusion(good):
    (good / "anim.png").write_bytes(_apng(2, [True, False]))
    result = _image(good, "anim.png")
    assert result.passed, result.failures
    # Overstated acTL (loop-225 pin): every fcTL frame plays,
    # frames_total records the real count.
    (good / "over.png").write_bytes(_apng(5, [True, False]))
    result = _image(good, "over.png")
    assert result.passed, result.failures
    assert result.evidence["frames_total"] == 2
    # Default image (content) excluded from the animation,
    # whose frames are blank: a viewer sees blank, so the
    # check must fail blank, not earn the default's content.
    seq = 0
    out = (b"\x89PNG\r\n\x1a\n"
           + _chunk(b"IHDR", struct.pack(">IIBBBBB", W, H,
                                         8, 6, 0, 0, 0))
           + _chunk(b"acTL", struct.pack(">II", 2, 0))
           + _chunk(b"IDAT", _rgba_rows(True)))
    for _ in range(2):
        out += _chunk(b"fcTL", struct.pack(
            ">IIIIIHHBB", seq, W, H, 0, 0, 1, 2, 0, 0))
        seq += 1
        out += _chunk(b"fdAT", struct.pack(">I", seq)
                      + _rgba_rows(False))
        seq += 1
    (good / "default.png").write_bytes(out + _chunk(b"IEND", b""))
    result = _image(good, "default.png")
    assert not result.passed
    assert any("blank" in f for f in result.failures)


def test_animated_decode_fps_mode_spelling_fallback(monkeypatch):
    # ffmpeg 9 removed -vsync (every animated image read as
    # corrupt "no frame decoded"); -fps_mode only exists from
    # ffmpeg 5.1. Modern spelling first, one legacy retry when
    # the binary rejects it, then remembered for that binary.
    from showproof import visual
    calls = []

    def fake_run(cmd, timeout=300, text=True):
        calls.append(list(cmd))
        if "-fps_mode" in cmd:
            return subprocess.CompletedProcess(
                cmd, 8, b"", b"Unrecognized option 'fps_mode'.\n")
        return subprocess.CompletedProcess(
            cmd, 0, b"\x00" * 16,
            b"[Parsed_showinfo_2 @ 0x1] n: 0 s:2x2\n")

    monkeypatch.setattr(visual, "_ffmpeg",
                        lambda: "/fake/ffmpeg-legacy")
    monkeypatch.setattr(visual, "_run", fake_run)
    visual._LEGACY_VSYNC_FFMPEG.discard("/fake/ffmpeg-legacy")
    try:
        frames, kind, _ = visual._ffmpeg_decode_frames(
            "anim.png", 24, 192, None, True, 0.0, 0, 30)
        assert kind is None and len(frames) == 1
        assert "-fps_mode" in calls[0]
        assert calls[1][calls[1].index("-vsync") + 1] == "0"
        # Remembered: next decode goes straight to -vsync.
        visual._ffmpeg_decode_frames(
            "anim.png", 24, 192, None, True, 0.0, 0, 30)
        assert len(calls) == 3 and "-vsync" in calls[2]
    finally:
        visual._LEGACY_VSYNC_FFMPEG.discard("/fake/ffmpeg-legacy")


# ------------------------------------------------------------- WebP --

def _animated_webp(tmp_path):
    (tmp_path / "f0.png").write_bytes(_png(rect=False))
    (tmp_path / "f1.png").write_bytes(_png(rect=True))
    _ffmpeg(["-framerate", "2", "-i", str(tmp_path / "f%d.png"),
             "-c:v", "libwebp_anim", "-loop", "0",
             str(tmp_path / "anim.webp")])
    return bytearray((tmp_path / "anim.webp").read_bytes())


def _vp8x_flags_at(data):
    assert data[12:16] == b"VP8X"
    return 20


def test_webp_animation_flag_lie(good):
    data = _animated_webp(good)
    result = _image(good, "anim.webp")
    assert result.passed, result.failures
    data[_vp8x_flags_at(data)] &= ~0x02
    (good / "noflag.webp").write_bytes(bytes(data))
    result = _image(good, "noflag.webp")
    assert not result.passed
    assert any("animation flag is clear" in f
               for f in result.failures), result.failures


def test_webp_anmf_rect_escapes_canvas(good):
    data = _animated_webp(good)
    at = data.find(b"ANMF")
    assert at > 0
    data[at + 14:at + 17] = (5999).to_bytes(3, "little")
    data[at + 17:at + 20] = (5999).to_bytes(3, "little")
    (good / "bigrect.webp").write_bytes(bytes(data))
    result = _image(good, "bigrect.webp")
    assert not result.passed
    assert any("escapes" in f for f in result.failures), \
        result.failures


def _riff_chunk(tag, payload):
    return (tag + struct.pack("<I", len(payload)) + payload
            + (b"\x00" if len(payload) & 1 else b""))


@pytest.mark.parametrize("tag,payload,flag,label", [
    (b"ICCP", b"FAKEPROFILE" * 4, 0x20, "ICC profile"),
    (b"EXIF", b"II*\x00\x08\x00\x00\x00\x01\x00\x12\x01"
     b"\x03\x00\x01\x00\x00\x00\x06\x00\x00\x00\x00\x00\x00\x00",
     0x08, "EXIF"),
])
def test_webp_metadata_flag_lies(good, tag, payload, flag, label):
    _ffmpeg(["-i", str(good / "good.png"), "-c:v", "libwebp",
             "-lossless", "1", str(good / "still.webp")])
    still = (good / "still.webp").read_bytes()
    for name, flags in (("flag.webp", flag), ("noflag.webp", 0)):
        vp8x = _riff_chunk(
            b"VP8X", bytes([flags, 0, 0, 0])
            + (W - 1).to_bytes(3, "little")
            + (H - 1).to_bytes(3, "little"))
        body = b"WEBP" + vp8x + _riff_chunk(tag, payload) \
            + still[12:]
        (good / name).write_bytes(
            b"RIFF" + struct.pack("<I", len(body)) + body)
    result = _image(good, "flag.webp")
    assert result.passed, (label, result.failures)
    result = _image(good, "noflag.webp")
    assert not result.passed, label
    assert any("flag is clear" in f for f in result.failures), \
        (label, result.failures)


# -------------------------------------------------------- truncation --

def test_png_truncated_idat_stream_fails(good):
    full = _rgba_rows(True)
    (good / "half.png").write_bytes(
        _png(idat=full[:len(full) // 2]))
    result = _image(good, "half.png")
    assert not result.passed
    assert any("zlib stream ends early" in f
               for f in result.failures), result.failures


def test_missing_terminators_fail(good):
    (good / "noiend.png").write_bytes(_png(iend=False))
    _ffmpeg(["-i", str(good / "good.png"), str(good / "img.jpg")])
    _ffmpeg(["-i", str(good / "good.png"), str(good / "img.gif")])
    for name, needle in (("noiend.png", "no IEND"),
                         ("img.jpg", "no EOI"),
                         ("img.gif", "no trailer")):
        if name != "noiend.png":  # already truncated
            assert _image(good, name).passed, name
        data = (good / name).read_bytes()
        if name == "img.jpg":
            assert data.endswith(b"\xff\xd9")
            data = data[:-2]
        elif name == "img.gif":
            assert data.endswith(b";")
            data = data[:-1]
        (good / name).write_bytes(data)
        result = _image(good, name)
        assert not result.passed, name
        assert any(needle in f for f in result.failures), \
            (name, result.failures)


def test_png_split_idat_fails(good):
    data = _rgba_rows(True)
    out = (b"\x89PNG\r\n\x1a\n"
           + _chunk(b"IHDR", struct.pack(">IIBBBBB", W, H,
                                         8, 6, 0, 0, 0))
           + _chunk(b"IDAT", data[:10])
           + _chunk(b"tEXt", b"a\x00b")
           + _chunk(b"IDAT", data[10:])
           + _chunk(b"IEND", b""))
    (good / "split.png").write_bytes(out)
    result = _image(good, "split.png")
    assert not result.passed
    assert any("not consecutive" in f for f in result.failures)


# ---------------------------------------------- diff publish atomicity --

def test_diff_image_symlink_not_followed(good):
    bundle = good / "bundle"
    bundle.mkdir()
    victim = good / "victim.txt"
    victim.write_text("IMPORTANT")
    pair = hashlib.sha256(
        (str(good / "good.png") + "\0"
         + str(good / "good2.png")).encode()).hexdigest()[:8]
    (good / "good2.png").write_bytes(_png())
    link = bundle / f"diff-good2-{pair}.png"
    link.symlink_to(victim)
    result = _diff(good, "good.png", "good2.png", bundle=bundle)
    assert result.passed, result.failures
    assert victim.read_text() == "IMPORTANT"
    assert not link.is_symlink()
    assert result.evidence["diff_image_sha256"] == \
        hashlib.sha256(link.read_bytes()).hexdigest()


def test_baseline_diff_symlink_not_followed(good):
    bundle = good / "bundle"
    bundle.mkdir()
    victim = good / "victim.txt"
    victim.write_text("IMPORTANT")
    (good / "shot.png").write_bytes(_png())
    (good / "base.png").write_bytes(_png())
    pair = hashlib.sha256(
        (str(good / "base.png") + "\0"
         + str(good / "shot.png")).encode()).hexdigest()[:8]
    link = bundle / f"screenshot-baseline-diff-{pair}.png"
    link.symlink_to(victim)
    result = run_check(
        {"type": "screenshot", "path": "shot.png",
         "baseline": "base.png"},
        base_dir=str(good), bundle_dir=str(bundle))
    assert result.passed, result.failures
    assert victim.read_text() == "IMPORTANT"
    assert not link.is_symlink()
    assert result.evidence["baseline_diff_image_sha256"] == \
        hashlib.sha256(link.read_bytes()).hexdigest()


# -------------------------------------------------------- pinned sound --

def test_alpha_and_metadata_secret_pins(good):
    def alpha_png(alpha):
        raw = b""
        for y in range(H):
            row = b"\x00"
            for x in range(W):
                if 20 <= x < 120 and 20 <= y < 100:
                    row += bytes((0, 0, 0, alpha))
                else:
                    row += bytes((255, 255, 255, 0))
            raw += row
        return _png(idat=zlib.compress(raw))
    (good / "alpha8.png").write_bytes(alpha_png(8))
    assert not _image(good, "alpha8.png").passed
    (good / "alpha48.png").write_bytes(alpha_png(48))
    assert _image(good, "alpha48.png").passed
    secret = "sk-" + "TESTSECRET1234567890"
    text = _chunk(b"tEXt", b"Comment\x00api_key=" + secret.encode())
    (good / "secret.png").write_bytes(_png(extra=text))
    result = _image(good, "secret.png")
    assert result.passed, result.failures
    assert secret not in json.dumps(result.evidence, default=str)
    assert secret not in " ".join(result.failures)


def test_blank_blank_and_single_pixel_pins(good):
    (good / "blank.png").write_bytes(_png(rect=False))
    (good / "blank2.png").write_bytes(_png(rect=False))
    result = _diff(good, "blank.png", "blank2.png")
    assert not result.passed
    assert any("blank" in f for f in result.failures)
    # One pixel different: tiny mean, never identical.
    rows = _rgba_rows(True)
    (good / "onepx.png").write_bytes(_png(extra=b""))
    data = bytearray(_png())
    # Rebuild with a single black pixel at (0, 0) instead.
    raw = b""
    for y in range(H):
        row = b"\x00"
        for x in range(W):
            if 20 <= x < 120 and 20 <= y < 100:
                row += bytes((200, 30, 30, 255))
            elif (x, y) == (0, 0):
                row += bytes((0, 0, 0, 255))
            else:
                row += bytes((255, 255, 255, 255))
        raw += row
    (good / "onepx.png").write_bytes(_png(idat=zlib.compress(raw)))
    result = _diff(good, "good.png", "onepx.png")
    assert result.evidence["identical"] is False
    assert result.evidence["max_diff"] > 0
    assert rows  # silence unused-shape confusion
    assert data
