"""Adversarial visual fake-done round (2026-12-17).

Tricks probed against image/screenshot/video checks:
- random-noise image, SMPTE colour bars, full-frame checkerboard
  (1px/4px/16px cells) all passed not_blank with high stdev
  while picturing nothing -> pattern gate in _check_image.
- duplicated still + strong additive noise overlay passed
  video not_static (edge diff 0.52 over the 0.45 global leg;
  plain grain stays under it) -> blur noise veto.
- path-only screenshot (different page / stock image) earned
  the same visual quality as a live url capture and no lint
  warning -> strength cap + lint warning; baseline/url bind.
Already caught before this round (pinned elsewhere): grain /
pulse / hue / timestamp / letterbox fake motion (loop54),
mostly-black sampling, blank/stock-dimension lint.
Residual, deliberate: a pretty stock/chart/trailer unrelated to
the product is not deterministically separable from the real
picture without a baseline, hash pin, or url capture binding.
"""
import os
import random
import shutil
import subprocess
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.checks import run_check  # noqa: E402
from showproof.claim import parse_claim  # noqa: E402
from showproof.explain import lint_claim  # noqa: E402
from showproof.strength import _visual_quality  # noqa: E402
from showproof.visual import _write_png_rgba  # noqa: E402

pytestmark = pytest.mark.skipif(
    not shutil.which("ffmpeg") or not shutil.which("ffprobe"),
    reason="ffmpeg/ffprobe required")

W, H = 640, 360


def _png(path, pixel):
    rgba = bytearray(W * H * 4)
    for y in range(H):
        for x in range(W):
            r, g, b = pixel(x, y)
            i = (y * W + x) * 4
            rgba[i:i + 4] = bytes((r, g, b, 255))
    _write_png_rgba(str(path), W, H, bytes(rgba))
    return path.name


@pytest.fixture(scope="module")
def images(tmp_path_factory):
    d = tmp_path_factory.mktemp("visadv")
    rng = random.Random(1)
    noise = [(rng.randrange(256),) * 3 for _ in range(W * H)]
    _png(d / "noise.png", lambda x, y: noise[y * W + x])
    bars = [(192, 192, 192), (192, 192, 0), (0, 192, 192),
            (0, 192, 0), (192, 0, 192), (192, 0, 0), (0, 0, 192)]
    _png(d / "bars.png", lambda x, y: bars[min(6, x * 7 // W)])
    for cell in (4, 16):
        _png(d / f"checker{cell}.png",
             lambda x, y, c=cell: ((x // c + y // c) % 2 * 255,) * 3)
    # UI-like control: dark page, header, shapes, button.
    def ui(x, y):
        if y < 44:
            return (30, 34, 60)
        if 16 <= x < 176 and 310 <= y < 345:
            return (40, 90, 200)
        if (x - 320) ** 2 + (y - 180) ** 2 < 42 ** 2:
            return (255, 180, 0)
        if (x - 430) ** 2 + (y - 180) ** 2 < 14 ** 2:
            return (80, 140, 255)
        if (x - 230) ** 2 + (y - 130) ** 2 < 10 ** 2:
            return (255, 100, 80)
        return (18, 20, 38)
    _png(d / "ui.png", ui)
    # Chart-like control: bars on white with axis.
    heights = [90, 170, 130, 240, 200]
    def chart(x, y):
        for i, h in enumerate(heights):
            if 60 + i * 110 <= x < 130 + i * 110 \
                    and 320 - h <= y < 320:
                return (40, 90, 200)
        if y == 320 and 40 <= x < 620:
            return (0, 0, 0)
        return (255, 255, 255)
    _png(d / "chart.png", chart)
    # Starfield control: sparse dots on a dominant background.
    stars = {(rng.randrange(W), rng.randrange(H))
             for _ in range(500)}
    _png(d / "stars.png",
         lambda x, y: (255, 255, 255) if (x, y) in stars
         else (5, 5, 20))
    return d


def _image(images, name, **kw):
    return run_check({"type": "image", "path": name,
                      "min_width": 640, "min_height": 360, **kw},
                     base_dir=str(images))


@pytest.mark.parametrize("name,kind", [
    ("noise.png", "noise"), ("bars.png", "smpte-bars"),
    ("checker4.png", "checkerboard"),
    ("checker16.png", "checkerboard")])
def test_test_pattern_image_fails_not_blank(images, name, kind):
    r = _image(images, name)
    assert not r.passed, r.evidence
    assert r.evidence["pattern_kind"] == kind
    assert any("test pattern" in f for f in r.failures), r.failures


@pytest.mark.parametrize("name", ["ui.png", "chart.png", "stars.png"])
def test_real_picture_passes_pattern_gate(images, name):
    r = _image(images, name)
    assert r.passed, r.failures
    assert "pattern_kind" not in r.evidence


def test_pattern_is_not_visual_evidence_even_sized(images):
    # Dimensions alone cannot launder a test pattern: the
    # pattern gate rides on not_blank, which claim validation
    # will not let a claim switch off.
    r = _image(images, "bars.png", width=640, height=360)
    assert not r.passed, r.evidence


def test_screenshot_of_noise_fails(images):
    r = run_check({"type": "screenshot", "path": "noise.png",
                   "min_width": 640, "min_height": 360},
                  base_dir=str(images))
    assert not r.passed, r.evidence


def test_path_only_screenshot_lint_and_strength_cap():
    claim = {"task": "ui", "checks": [
        {"type": "screenshot", "path": "shot.png",
         "min_width": 1280, "min_height": 800}]}
    warnings = lint_claim(parse_claim(claim))
    assert any("not bound" in w["message"] or
               "nothing binds" in w["message"] for w in warnings), \
        warnings
    unbound = _visual_quality(claim["checks"][0])
    bound = _visual_quality(
        {"type": "screenshot", "url": "http://localhost:3000/app",
         "min_width": 1280, "min_height": 800})
    baseline = _visual_quality(
        {"type": "screenshot", "path": "shot.png",
         "baseline": "approved.png",
         "min_width": 1280, "min_height": 800})
    assert unbound < bound, (unbound, bound)
    assert unbound < baseline, (unbound, baseline)


def _ffmpeg(args):
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y"]
                   + args, check=True, capture_output=True,
                   text=True, timeout=300)


@pytest.fixture(scope="module")
def videos(images, tmp_path_factory):
    d = tmp_path_factory.mktemp("visadv-video")
    # Detailed still (gradient, rings, text bars) at 800x450.
    w, h = 800, 450
    rgba = bytearray(w * h * 4)
    for y in range(h):
        for x in range(w):
            r, g, b = 18, 20, 38
            if y < 50:
                r, g, b = 30, 34, 60
            if 20 <= x < 300 and 18 <= y < 32 and x % 14 < 9:
                r, g, b = 255, 255, 255  # title text bars
            for cx, cy, rad, colour in (
                    (400, 240, 40, (255, 180, 0)),
                    (520, 240, 12, (80, 140, 255)),
                    (300, 180, 9, (255, 100, 80)),
                    (620, 300, 16, (200, 160, 90))):
                if (x - cx) ** 2 + (y - cy) ** 2 < rad ** 2:
                    r, g, b = colour
            if 380 <= y < 425 and 20 <= x < 220:
                r, g, b = 40, 90, 200
            if 395 <= y < 408 and 40 <= x < 160 and x % 12 < 8:
                r, g, b = 255, 255, 255  # button text bars
            j = (y * w + x) * 4
            rgba[j:j + 4] = bytes((r, g, b, 255))
    _write_png_rgba(str(d / "still.png"), w, h, bytes(rgba))
    # Duplicated still + strong additive noise overlay.
    _ffmpeg(["-loop", "1", "-i", str(d / "still.png"),
             "-f", "lavfi", "-i",
             "nullsrc=s=800x450:r=24:d=4,"
             "geq=r='random(1)*60':g='random(1)*60'"
             ":b='random(1)*60'",
             "-filter_complex",
             "[0][1]blend=all_mode=addition:all_opacity=0.5,"
             "scale=640:360",
             "-t", "4", "-c:v", "libx264", "-preset", "ultrafast",
             "-pix_fmt", "yuv420p", str(d / "dup-noise.mp4")])
    _ffmpeg(["-f", "lavfi", "-i",
             "testsrc2=size=640x360:rate=24:duration=3",
             "-c:v", "libx264", "-preset", "ultrafast",
             "-pix_fmt", "yuv420p", str(d / "moving.mp4")])
    return d


def test_duplicate_still_under_noise_is_not_motion(videos):
    r = run_check({"type": "video", "path": "dup-noise.mp4",
                   "not_static": True, "min_duration": 2},
                  base_dir=str(videos))
    assert not r.passed, r.evidence.get("structural_motion")
    motion = r.evidence["structural_motion"]
    # Depending on the noise seed the overlay either stays
    # under the global leg or clears it and is vetoed by blur.
    assert motion["moving"] is False, motion
    if motion["edge_diff"] >= 0.45:
        assert motion["noise_veto"] is True, motion
        assert motion["blurred_edge_diff"] < 0.2, motion


def test_noise_veto_logic(monkeypatch):
    # Synthetic grids: uniform high edge floor, global-leg diff,
    # blurred diff collapses -> vetoed. Concentrated/real
    # structure (low floor) is never vetoed.
    import showproof.checks as checks
    import showproof.checks_video as checks_video
    size = 45 * 80
    noisy = [[0.8 + (0.6 if i % 2 else 0.0) for i in range(size)],
             [0.8 + (0.0 if i % 2 else 0.6) for i in range(size)]]
    blurred = [[0.9] * size, [0.95] * size]
    calls = {"n": 0}

    def fake_structure(path, blur_radius=0):
        if blur_radius:
            return blurred[int(path[-1])]
        return noisy[int(path[-1])]

    # _structural_motion moved to checks_video; patch there.
    monkeypatch.setattr(checks_video, "_frame_structure", fake_structure)
    motion = checks._structural_motion(["f0", "f1"])
    assert motion["edge_diff"] >= 0.45, motion
    assert motion["moving"] is False, motion
    assert motion["noise_veto"] is True, motion


def test_real_motion_survives_noise_veto(videos):
    r = run_check({"type": "video", "path": "moving.mp4",
                   "not_static": True, "min_duration": 2},
                  base_dir=str(videos))
    assert r.passed, r.failures
    assert r.evidence["structural_motion"]["moving"] is True
