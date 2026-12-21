"""Image false positives from rematch-4 B (imgfix/dec18).

B's rich screenshot false-flagged two bounds the builder had
to drop: edge-clipping counted two ambient corner-glow caps
(smooth gradient threshold contours touching the edge, max
diff 38/36 from background at judged size), and subtitle
intrusion counted the quiz answer-button row ending 3px into
the bottom zone (20px above, 3px in). Both are now judged on
what makes them defects: a clipped label is high-contrast
and/or flat-coloured, and a subtitle collision reaches
materially into the band. True positives still fail.
"""
import os
import shutil
import struct
import sys
import zlib

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof import checks  # noqa: E402

pytestmark = pytest.mark.skipif(
    not shutil.which("ffmpeg") or not shutil.which("ffprobe"),
    reason="ffmpeg/ffprobe required")


def _png(path, pixel, width=800, height=1000):
    def chunk(tag, data):
        return (struct.pack(">I", len(data)) + tag + data
                + struct.pack(">I", zlib.crc32(tag + data)
                              & 0xFFFFFFFF))
    rows = b"".join(
        b"\x00" + b"".join(bytes(pixel(x, y)) for x in range(width))
        for y in range(height))
    path.write_bytes(
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height,
                                     8, 6, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(rows))
        + chunk(b"IEND", b""))
    return str(path)


def _check(path, **kw):
    return checks._check_image(
        {"type": "screenshot", "path": str(path), **kw}, ".", None)


def _glow_page(x, y):
    # Dark page, ambient radial glow in the top-right and
    # bottom-left corners (full-bleed gradient decoration),
    # white text bars well inside the margins.
    bg = (10, 12, 32)
    r, g, b = bg
    for cx, cy, lift in ((800, 0, (30, 18, 60)),
                         (0, 1000, (5, 30, 58))):
        dist = ((x - cx) ** 2 + (y - cy) ** 2) ** 0.5
        fall = max(0.0, 1.0 - dist / 420.0)
        r += round(lift[0] * fall)
        g += round(lift[1] * fall)
        b += round(lift[2] * fall)
    if 60 <= x < 460 and any(top <= y < top + 20
                             for top in (120, 180, 240)):
        return (255, 255, 255, 255)
    return (min(r, 255), min(g, 255), min(b, 255), 255)


def test_corner_glow_is_not_edge_clipping(tmp_path):
    path = _png(tmp_path / "glow.png", _glow_page)
    evidence, failures = _check(path, no_edge_clipping=True)
    assert evidence["visual_qa"]["edge_clipping_components"] == 0
    assert failures == []


def test_flat_and_saturated_clipped_bars_still_fail(tmp_path):
    def pixel(x, y):
        # Pale flat bar cut by the right edge: low contrast
        # but one flat colour, not a gradient ramp.
        if x >= 760 and 80 <= y < 96:
            return (215, 215, 215, 255)
        # Saturated gradient bar cut by the right edge: a
        # ramp, but far above ambient-glow contrast.
        if x >= 700 and 140 <= y < 156:
            return (255, 40 + (x - 700), 40, 255)
        return (255, 255, 255, 255)
    path = _png(tmp_path / "clipped.png", pixel, height=600)
    evidence, failures = _check(path, no_edge_clipping=True)
    assert evidence["visual_qa"]["edge_clipping_components"] >= 2
    assert any("touching the edge" in failure
               for failure in failures)


def _quiz_page(button_bottom):
    def pixel(x, y):
        # Quiz answer-button row plus footer text fully inside
        # the bottom 12% zone (zone top = 880 at height 1000).
        for i in range(4):
            bx = 40 + i * 190
            if bx <= x < bx + 170 and button_bottom - 33 <= y \
                    < button_bottom:
                return (40, 50, 90, 255)
        if 40 <= x < 520 and (x - 40) % 14 < 8 \
                and 920 <= y < 936:
            return (200, 210, 255, 255)  # footer text
        return (10, 12, 32, 255)
    return pixel


def test_button_row_dipping_into_zone_is_not_intrusion(tmp_path):
    # Buttons end 3px past the zone top at judged size
    # (bottom 883 of 1000; zone top 880) -- the rematch-4 B
    # shape. Footer text inside the zone is page content.
    path = _png(tmp_path / "quiz.png", _quiz_page(883))
    evidence, failures = _check(path, no_subtitle_intrusion=True)
    assert evidence["visual_qa"]["subtitle_zone_crossings"] == 0
    assert failures == []


def test_label_reaching_into_zone_still_fails(tmp_path):
    def pixel(x, y):
        # Label strokes spanning the zone top (880) and
        # reaching 15px past it: a real subtitle collision.
        if 60 <= x < 340 and (x - 60) % 14 < 8 \
                and 855 <= y < 895:
            return (255, 255, 255, 255)
        return (10, 12, 32, 255)
    path = _png(tmp_path / "label.png", pixel)
    evidence, failures = _check(path, no_subtitle_intrusion=True)
    assert evidence["visual_qa"]["subtitle_zone_crossings"] >= 1
    assert any("subtitle safe zone" in failure
               for failure in failures)
