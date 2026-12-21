"""Label-collision visual legs (vis2/dec17-3).

Lessons from the A/B rematch: inner-planet labels overlapping
the sun/each other, a label touching the subtitle. Image:
colour-segmented label components, claimable bounds
no_label_collisions / no_subtitle_intrusion. Video-score:
warn-only label-collision + subtitle-safe-zone legs.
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

from showproof import checks  # noqa: E402
from showproof.claim import ClaimError, parse_claim  # noqa: E402
from showproof.explain import explain_claim  # noqa: E402
from showproof.strength import proof_strength  # noqa: E402

pytestmark = pytest.mark.skipif(
    not shutil.which("ffmpeg") or not shutil.which("ffprobe"),
    reason="ffmpeg/ffprobe required")


def _png(path, pixel, width=800, height=600):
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


def _strokes(x, y, tops, x0=60, x1=300):
    return x0 <= x < x1 and (x - x0) % 14 < 8 and any(
        top <= y < top + 16 for top in tops)


def _separated(x, y):
    if _strokes(x, y, (60, 110, 160)):
        return (255, 255, 255, 255)
    if (x - 600) ** 2 + (y - 300) ** 2 < 120 ** 2:
        return (255, 200, 40, 255)  # sun, labels clear of it
    return (10, 10, 40, 255)


def _overlapping(x, y):
    # Label rows over the sun, stacked closer than a line
    # height; another label crossing the subtitle zone top.
    if _strokes(x, y, (280, 292), 480, 720):
        return (255, 255, 255, 255)
    if _strokes(x, y, (60, 110, 160)):
        return (255, 255, 255, 255)
    if 60 <= x < 300 and 500 <= y < 545:
        return (255, 255, 255, 255)
    if (x - 600) ** 2 + (y - 300) ** 2 < 120 ** 2:
        return (255, 200, 40, 255)
    return (10, 10, 40, 255)


def _check(path, **kw):
    return checks._check_image(
        {"type": "image", "path": str(path), **kw}, ".", None)


def test_separated_labels_pass(tmp_path):
    path = _png(tmp_path / "sep.png", _separated)
    evidence, failures = _check(
        path, no_label_collisions=True, no_subtitle_intrusion=True)
    assert failures == []
    qa = evidence["visual_qa"]
    assert qa["label_collision_pairs"] == 0
    assert qa["label_subject_overlaps"] == 0
    assert qa["label_crowding_pairs"] == 0
    assert qa["subtitle_zone_crossings"] == 0


def test_overlapping_labels_fail_bounds(tmp_path):
    path = _png(tmp_path / "over.png", _overlapping)
    evidence, failures = _check(
        path, no_label_collisions=True, no_subtitle_intrusion=True)
    qa = evidence["visual_qa"]
    assert qa["label_subject_overlaps"] >= 1
    assert qa["subtitle_zone_crossings"] >= 1
    assert any("label collisions" in f for f in failures)
    assert any("subtitle safe zone" in f for f in failures)
    assert any("overlapping a subject" in w
               for w in qa["warnings"])


def test_crowded_rows_warn(tmp_path):
    def pixel(x, y):
        if _strokes(x, y, (60, 78, 160)):
            return (255, 255, 255, 255)
        return (10, 10, 40, 255)
    path = _png(tmp_path / "crowd.png", pixel)
    evidence, failures = _check(path, no_label_collisions=True)
    qa = evidence["visual_qa"]
    assert qa["label_crowding_pairs"] >= 1 or \
        qa["label_merged_components"] >= 1 or \
        qa["label_collision_pairs"] >= 1
    assert any("label collisions" in f for f in failures)


def test_validation_schema_strength_explain():
    good = {"task": "ui", "checks": [{
        "type": "screenshot", "path": "shot.png",
        "no_label_collisions": True,
        "no_subtitle_intrusion": True}]}
    claim = parse_claim(good)
    explained = explain_claim(claim)["checks"][0]
    assert any("collide" in item
               for item in explained["will_verify"])
    assert any("subtitle safe zone" in item
               for item in explained["will_verify"])
    assert proof_strength(good)["score"] > proof_strength(
        {"task": "ui", "checks": [{
            "type": "screenshot", "path": "shot.png"}]})["score"]
    for field in ("no_label_collisions", "no_subtitle_intrusion"):
        with pytest.raises(ClaimError):
            parse_claim({"task": "ui", "checks": [{
                "type": "image", "path": "x.png", field: False}]})
    schema = json.load(open(os.path.join(
        os.path.dirname(__file__), "..", "claim.schema.json")))
    variants = schema["properties"]["checks"]["items"]["oneOf"]
    for ctype in ("image", "screenshot"):
        props = next(
            variant["properties"] for variant in variants
            if variant["properties"]["type"].get("const") == ctype)
        assert "no_label_collisions" in props
        assert "no_subtitle_intrusion" in props


def _gen(path, post):
    cmd = ["ffmpeg", "-nostdin", "-v", "error", "-y",
           "-f", "lavfi", "-i",
           "color=c=0x223344:size=360x640:rate=30:duration=8",
           "-f", "lavfi", "-i",
           "color=c=0xffcc33:size=60x60:rate=30:duration=8",
           "-f", "lavfi", "-i",
           "anullsrc=r=48000:cl=stereo:d=8",
           "-filter_complex",
           f"[0][1]overlay=x='20+280*t/8':y=200[v];[v]{post}[out]",
           "-map", "[out]", "-map", "2:a", "-shortest",
           "-c:v", "libx264", "-preset", "ultrafast",
           "-pix_fmt", "yuv420p", "-c:a", "aac", str(path)]
    subprocess.run(cmd, check=True, capture_output=True,
                   timeout=120)
    return path


@pytest.fixture(scope="module")
def clips(tmp_path_factory):
    root = tmp_path_factory.mktemp("label-collision")
    return {
        # Two labels stacked 14px apart at fontsize 36
        # (rows overlap), plus a label crossing into the
        # subtitle band above the caption.
        "colliding": _gen(
            root / "colliding.mp4",
            "drawtext=text='MERCURY':fontsize=36:"
            "fontcolor=white:x=60:y=300,"
            "drawtext=text='VENUS':fontsize=36:"
            "fontcolor=0xff8888:x=66:y=314,"
            "drawtext=text='EARTH':fontsize=36:"
            "fontcolor=white:x=60:y=500,"
            "drawtext=text='caption here':fontsize=28:"
            "fontcolor=white:x=90:y=565"),
        "separated": _gen(
            root / "separated.mp4",
            "drawtext=text='MERCURY':fontsize=36:"
            "fontcolor=white:x=60:y=80,"
            "drawtext=text='VENUS':fontsize=36:"
            "fontcolor=white:x=60:y=160,"
            "drawbox=x=60:y=545:w=240:h=54:"
            "color=0x111111@0.85:t=fill,"
            "drawtext=text='caption':fontsize=28:"
            "fontcolor=white:x=130:y=557"),
    }


def _legs(path):
    from showproof._videofix.analyze import analyze
    from showproof._videofix.probe import probe
    from showproof._videofix.score import score
    analysis = analyze(probe(str(path)))
    result = score(analysis, captions_burned=True, profile="sfx")
    return analysis, {c["name"]: c for c in result["checks"]}


def test_video_colliding_labels_warn(clips):
    analysis, legs = _legs(clips["colliding"])
    assert legs["label-collision"]["status"] == "warn"
    assert analysis.label_collision_frame_ratio >= 0.30
    assert legs["subtitle-safe-zone"]["status"] == "warn"
    assert analysis.subtitle_intrusion_ratio >= 0.30


def test_video_separated_labels_pass(clips):
    analysis, legs = _legs(clips["separated"])
    assert legs["label-collision"]["status"] == "pass"
    assert legs["subtitle-safe-zone"]["status"] == "pass"
    assert analysis.subtitle_intrusion_ratio < 0.30


def test_label_legs_never_cap_or_fail_unit():
    from showproof._videofix.score import evaluate_cap_legs
    legs, cap = evaluate_cap_legs(
        {"label_collision_frame_ratio": 1.0,
         "subtitle_intrusion_ratio": 1.0},
        profile="sfx", duration=30.0)
    visual = {name: status for name, status, _d in legs
              if name in ("label-collision",
                          "subtitle-safe-zone")}
    assert visual == {name: "warn" for name in visual}
    assert cap is None
    legs, cap = evaluate_cap_legs({}, profile="sfx", duration=30.0)
    visual = {name: status for name, status, _d in legs
              if name in ("label-collision",
                          "subtitle-safe-zone")}
    assert set(visual.values()) == {"skip"}
    assert cap is None


def _word(rects, x, y, width, height, color):
    # Glyph-like vertical stems with word spacing.
    cursor = x
    while cursor + 5 <= x + width:
        rects.append((cursor, y, cursor + 5, y + height, color))
        cursor += 9
        if (cursor - x) % 63 < 9:
            cursor += 8


def _scene(rects, background, discs=(), rings=()):
    def pixel(x, y):
        for x0, y0, x1, y1, color in reversed(rects):
            if x0 <= x < x1 and y0 <= y < y1:
                return color
        for cx, cy, radius, color in discs:
            if (x - cx) ** 2 + (y - cy) ** 2 < radius ** 2:
                return color
        for cx, cy, radius, color in rings:
            value = ((x - cx) / radius) ** 2 + \
                ((y - cy) / (radius * 0.72)) ** 2
            if abs(value - 1) < 0.035:
                return color
        return background
    return pixel


def test_rich_chart_title_axes_bars_pass(tmp_path):
    dark = (15, 23, 42, 255)
    grey = (100, 116, 139, 255)
    rects = []
    _word(rects, 80, 45, 430, 36, dark)       # chart title
    _word(rects, 80, 105, 330, 16, grey)      # subtitle
    for i in range(6):                        # gridlines
        y = 640 - i * 85
        rects.append((150, y, 1120, y + 2, (203, 213, 225, 255)))
        _word(rects, 70, y - 8, 55, 16, grey)  # tick labels
    rects.append((150, 160, 153, 640, grey))  # axes
    rects.append((150, 640, 1120, 643, grey))
    heights = [20, 60, 64, 34, 450, 375, 170, 160]
    colors = [(148, 163, 184, 255), (217, 119, 6, 255),
              (37, 99, 235, 255), (220, 38, 38, 255),
              (180, 83, 9, 255), (202, 138, 4, 255),
              (8, 145, 178, 255), (79, 70, 229, 255)]
    for i, (bar_h, color) in enumerate(zip(heights, colors)):
        x = 185 + i * 116
        rects.append((x, 640 - bar_h, x + 84, 640, color))
        _word(rects, x + 12, 612 - bar_h, 60, 16, dark)
        _word(rects, x + 8, 656, 68, 16, grey)
    _word(rects, 560, 715, 90, 20, dark)      # axis title
    path = _png(tmp_path / "chart.png",
                _scene(rects, (248, 250, 252, 255)),
                width=1200, height=800)
    evidence, failures = _check(path, no_label_collisions=True)
    qa = evidence["visual_qa"]
    assert failures == [], qa
    assert qa["label_collision_pairs"] == 0
    assert qa["label_crowding_pairs"] == 0
    assert qa["label_merged_components"] == 0
    assert qa["label_subject_overlaps"] == 0


def test_rich_ui_panels_orbits_buttons_pass(tmp_path):
    white = (255, 255, 255, 255)
    muted = (148, 197, 255, 255)
    panel = (15, 23, 42, 255)
    card = (17, 28, 52, 255)
    rects = [(40, 36, 960, 140, panel)]
    _word(rects, 72, 58, 380, 36, white)      # heading
    _word(rects, 72, 108, 280, 16, muted)     # subtitle
    for i in range(3):                        # stat cards
        x = 40 + i * 312
        rects.append((x, 164, x + 288, 268, card))
        _word(rects, x + 24, 188, 110, 16, muted)
        _word(rects, x + 24, 218, 170, 28, white)
    rects.append((40, 292, 640, 820, (3, 7, 18, 255)))
    rects.append((664, 292, 960, 820, panel))  # fact panel
    _word(rects, 696, 326, 120, 32, white)
    for i in range(4):
        y = 392 + i * 96
        _word(rects, 696, y, 110, 16, muted)
        _word(rects, 696, y + 28, 160, 24, white)
        rects.append((696, y + 68, 928, y + 70,
                      (51, 65, 85, 255)))
    discs = [(340, 556, 38, (250, 204, 21, 255))]
    rings = []
    planet_colors = [(148, 163, 184, 255), (217, 119, 6, 255),
                     (37, 99, 235, 255), (220, 38, 38, 255),
                     (180, 83, 9, 255), (202, 138, 4, 255),
                     (8, 145, 178, 255), (79, 70, 229, 255)]
    spots = [(250, 470), (430, 455), (505, 545), (455, 665),
             (300, 700), (180, 635), (155, 500), (545, 430)]
    for i, ((x, y), color) in enumerate(
            zip(spots, planet_colors)):
        radius = 9 + (i % 4) * 5
        rings.append((340, 556, 105 + i * 28,
                      (71, 85, 105, 255)))
        discs.append((x, y, radius, color))
        _word(rects, x - 30, y + radius + 8, 60, 14, white)
    _word(rects, 312, 606, 56, 16, white)     # Sun label
    discs.append((900, 88, 26, (37, 99, 235, 255)))  # avatar
    _word(rects, 888, 80, 24, 16, white)      # initials inside
    for i in range(4):                        # buttons
        x = 40 + i * 236
        rects.append((x, 848, x + 212, 902, (30, 41, 59, 255)))
        _word(rects, x + 58, 866, 96, 18, white)
    rects.append((40, 930, 960, 1160, panel))  # quiz panel
    _word(rects, 72, 958, 300, 26, white)
    _word(rects, 72, 1004, 360, 22, white)
    for i in range(4):
        x = 72 + (i % 2) * 440
        y = 1052 + (i // 2) * 52
        rects.append((x, y, x + 400, y + 40,
                      (30, 41, 59, 255)))
        _word(rects, x + 24, y + 12, 110, 16, white)
    path = _png(tmp_path / "ui.png",
                _scene(rects, (7, 12, 28, 255), discs, rings),
                width=1000, height=1200)
    evidence, failures = _check(path, no_label_collisions=True)
    qa = evidence["visual_qa"]
    assert failures == [], qa
    assert qa["label_collision_pairs"] == 0
    assert qa["label_crowding_pairs"] == 0
    assert qa["label_merged_components"] == 0
    assert qa["label_subject_overlaps"] == 0


def test_merged_two_band_rows_still_fail(tmp_path):
    white = (255, 255, 255, 255)
    rects = []
    _word(rects, 60, 60, 240, 16, white)
    _word(rects, 60, 110, 240, 16, white)
    # Two glyph rows fused by connectors: one wide component
    # with two dense horizontal bands.
    _word(rects, 60, 180, 240, 16, white)
    _word(rects, 60, 204, 240, 16, white)
    for x in (60, 160, 260):
        rects.append((x, 180, x + 4, 220, white))
    rects.append((60, 186, 300, 190, white))
    rects.append((60, 210, 300, 214, white))
    path = _png(tmp_path / "merged.png",
                _scene(rects, (10, 10, 40, 255)))
    evidence, failures = _check(path, no_label_collisions=True)
    qa = evidence["visual_qa"]
    assert qa["label_merged_components"] >= 1, qa
    assert any("label collisions" in f for f in failures)
