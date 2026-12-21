"""Aesthetic richness: plain vs rich vs garish/noise calibration,
claimable floors on image/screenshot/video/video-score, warn-only
unclaimed, schema/parser/strength/explain/lint parity."""
import json
import random
import os
import struct
import subprocess
import sys
import zlib
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import pytest

from showproof.checks import run_check  # noqa: E402
from showproof.claim import AESTHETIC_FIELDS, ClaimError, parse_claim  # noqa: E402
from showproof.explain import explain_text, lint_claim  # noqa: E402
from showproof.strength import proof_strength  # noqa: E402
from showproof.visual import visual_qa_metrics  # noqa: E402
from showproof._videofix.score import evaluate_cap_legs  # noqa: E402

W, H = 320, 240
ROOT = Path(__file__).resolve().parents[1]


def _rgba(fn):
    data = bytearray()
    for y in range(H):
        for x in range(W):
            data += bytes((*fn(x, y), 255))
    return bytes(data)


def _plain():
    return _rgba(lambda x, y: (40, 40, 50)
                 if 140 < x < 180 and 100 < y < 140
                 else (245, 245, 245))


def _rich_fn(x, y):
    t = y / H
    r, g, b = int(30 + 120 * t), int(80 + 100 * t), int(160 - 60 * t)
    if (x - 230) ** 2 + (y - 60) ** 2 < 1600:
        r, g, b = 250, 200, 80
    if (x - 90) ** 2 + (y - 150) ** 2 < 2500:
        r, g, b = 80, 200, 160
    if 20 < x < 300 and 190 < y < 225:
        r, g, b = 25, 35, 70
    if 35 < x < 220 and 202 < y < 212:
        r, g, b = 240, 245, 255
    return r, g, b


def _garish():
    rng = random.Random(4)
    blocks = [[tuple(rng.randrange(256) for _ in range(3))
               for _ in range(8)] for _ in range(6)]
    return _rgba(lambda x, y: blocks[y // 40][x // 40])


def _noise():
    rng = random.Random(3)
    return bytes(rng.randrange(256) for _ in range(W * H * 4))


def _metrics(data):
    return visual_qa_metrics(W, H, data)


def test_calibration_plain_rich_garish_noise():
    plain = _metrics(_plain())
    rich = _metrics(_rgba(_rich_fn))
    garish = _metrics(_garish())
    noise = _metrics(_noise())
    # Plain: no palette, flat, low score, warns.
    assert plain["palette_hue_families"] < 1.6
    assert plain["gradient_texture_ratio"] == 0
    assert plain["aesthetic_richness_score"] < 35
    assert any("palette looks plain/flat" in w for w in plain["warnings"])
    # Rich: scheme hues, harmony, layers, gradient, high score.
    assert rich["palette_hue_families"] >= 2.5
    assert rich["palette_harmony"] >= 0.4
    assert rich["subject_coverage_ratio"] >= 0.03
    assert rich["composition_balance"] >= 0.6
    assert rich["hierarchy_layers"] >= 4
    assert rich["gradient_texture_ratio"] >= 0.02
    assert rich["aesthetic_richness_score"] > 55
    assert not any("palette" in w or "hierarchy" in w
                   for w in rich["warnings"])
    # Garish: many hues, low harmony, warns, scores below rich.
    assert garish["palette_hue_families"] >= 4
    assert garish["palette_harmony"] < 0.3
    assert any("garish/clashing" in w for w in garish["warnings"])
    assert garish["aesthetic_richness_score"] < 35
    assert garish["aesthetic_richness_score"] < \
        rich["aesthetic_richness_score"]
    # Noise: every hue, no scheme, no layers, low score.
    assert noise["palette_hue_families"] >= 8
    assert noise["palette_harmony"] < 0.1
    assert noise["hierarchy_layers"] < 2
    assert noise["aesthetic_richness_score"] < 35


def _write_png(path, data):
    def chunk(tag, payload):
        return (struct.pack(">I", len(payload)) + tag + payload
                + struct.pack(">I", zlib.crc32(tag + payload)
                              & 0xFFFFFFFF))
    rows = b"".join(b"\x00" + data[y * W * 4:(y + 1) * W * 4]
                    for y in range(H))
    path.write_bytes(
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", W, H, 8, 6, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(rows))
        + chunk(b"IEND", b""))


RICH_FLOORS = {
    "min_palette_hues": 2.5, "min_palette_harmony": 0.4,
    "min_subject_coverage": 0.03, "min_composition_balance": 0.6,
    "min_hierarchy_layers": 4, "min_gradient_texture": 0.02,
}


def test_image_floors_pass_rich_fail_plain(tmp_path):
    rich = tmp_path / "rich.png"
    plain = tmp_path / "plain.png"
    _write_png(rich, _rgba(_rich_fn))
    _write_png(plain, _plain())
    ok = run_check({"type": "image", "path": str(rich),
                    **RICH_FLOORS}, tmp_path)
    assert ok.passed, ok.failures
    bad = run_check({"type": "image", "path": str(plain),
                     **RICH_FLOORS}, tmp_path)
    assert not bad.passed
    assert any("palette hue families" in f for f in bad.failures)


def test_screenshot_unclaimed_warns_and_floors(tmp_path):
    plain = tmp_path / "shot.png"
    _write_png(plain, _plain())
    result = run_check({"type": "screenshot", "path": str(plain)},
                       tmp_path)
    assert result.passed
    qa = result.evidence["visual_qa"]
    assert any("palette looks plain/flat" in w for w in qa["warnings"])
    assert qa["aesthetic_richness_score"] < 35
    floored = run_check(
        {"type": "screenshot", "path": str(plain),
         "min_palette_hues": 2.5}, tmp_path)
    assert not floored.passed


@pytest.mark.parametrize("ctype,extra", [
    ("image", {"path": "x.png"}),
    ("screenshot", {"path": "x.png"}),
    ("video", {"path": "x.mp4"}),
    ("video-score", {"path": "x.mp4", "min_score": 85}),
])
@pytest.mark.parametrize("field,value", [
    ("min_palette_hues", 1.0), ("min_palette_hues", 13),
    ("min_palette_harmony", 0), ("min_palette_harmony", 1.5),
    ("min_subject_coverage", 0), ("min_subject_coverage", True),
    ("min_composition_balance", "high"),
    ("min_hierarchy_layers", 1), ("min_hierarchy_layers", 3.5),
    ("min_gradient_texture", 0), ("min_gradient_texture", 2),
])
def test_validation_rejects_bad_floors(ctype, extra, field, value):
    claim = {"claim": "x", "checks": [
        {"type": ctype, **extra, field: value}]}
    with pytest.raises(ClaimError):
        parse_claim(claim)


def test_schema_has_fields_on_four_types():
    schema = json.loads((ROOT / "claim.schema.json").read_text())
    found = {}
    def walk(node):
        if isinstance(node, dict):
            props = node.get("properties") or {}
            const = (props.get("type") or {}).get("const")
            if const:
                found[const] = set(props)
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)
    walk(schema)
    for ctype in ("image", "screenshot", "video", "video-score"):
        assert set(AESTHETIC_FIELDS) <= found[ctype], ctype


def test_strength_explain_lint():
    base = {"type": "image", "path": "x.png", "not_blank": True}
    rich = {**base, **RICH_FLOORS}
    def strength(check):
        return proof_strength({"claim": "x", "checks": [check]})["score"]
    assert strength(rich) > strength(base)
    claim = {"claim": "x", "checks": [rich]}
    text = explain_text(parse_claim(claim))
    assert "aesthetic richness" in text
    weak = {"claim": "x", "checks": [
        {"type": "video-score", "path": "x.mp4", "min_score": 85,
         "min_palette_hues": 1.2, "min_palette_harmony": 0.1}]}
    warnings = "\n".join(str(w) for w in lint_claim(parse_claim(weak)))
    assert "min_palette_hues is 1.2" in warnings
    assert "min_palette_harmony is 0.1" in warnings


def test_video_score_leg_warn_pass_skip():
    base = dict(edge_detail_ratio=0, edge_persistent_ratio=0,
                contrast_range=200, subject_travel=0.5,
                subject_zones=4, subject_area_ratio=0.1,
                motion_diff_cv=None, scene_palette_variety=0.5,
                label_collision_frame_ratio=0,
                subtitle_intrusion_ratio=0)
    legs = dict((name, status) for name, status, _ in
                evaluate_cap_legs(base, duration=10)[0])
    assert legs["aesthetic-richness"] == "skip"
    legs = dict((name, status) for name, status, _ in
                evaluate_cap_legs(
                    {**base, "aesthetic_richness_score": 19,
                    "aesthetic_palette_hues": 0,
                    "aesthetic_palette_harmony": 0}, duration=10)[0])
    assert legs["aesthetic-richness"] == "warn"
    legs = dict((name, status) for name, status, _ in
                evaluate_cap_legs(
                    {**base, "aesthetic_richness_score": 55,
                    "aesthetic_palette_hues": 5.8,
                    "aesthetic_palette_harmony": 0.19}, duration=10)[0])
    assert legs["aesthetic-richness"] == "warn"  # garish
    legs = dict((name, status) for name, status, _ in
                evaluate_cap_legs(
                    {**base, "aesthetic_richness_score": 80,
                    "aesthetic_palette_hues": 4.2,
                    "aesthetic_palette_harmony": 0.6}, duration=10)[0])
    assert legs["aesthetic-richness"] == "pass"


def _clip(path, rich):
    if rich:
        src = "color=c=0x1e50a0:s=320x240:r=12:d=2"
        vf = ("drawbox=x=0:y=0:w=160:h=240:color=0xf0a050:t=fill,"
              "drawbox=x=160:y=120:w=160:h=120:color=0x50c8a0:t=fill,"
              "drawbox=x=40:y=40:w=80:h=80:color=0xd03050:t=fill,"
              "drawbox=x=200:y=30:w=80:h=60:color=0xf5f5ff:t=fill,"
              "format=yuv420p")
    else:
        src = "color=c=0xf5f5f5:s=320x240:r=12:d=2"
        vf = ("drawbox=x=140:y=100:w=40:h=40:color=0x282832:t=fill,"
              "format=yuv420p")
    subprocess.run(
        ["ffmpeg", "-nostdin", "-y", "-f", "lavfi", "-i", src,
         "-vf", vf, "-c:v", "libx264", "-pix_fmt", "yuv420p",
         str(path)], check=True, capture_output=True, timeout=120)


def test_video_floors_median_frames(tmp_path):
    rich = tmp_path / "rich.mp4"
    plain = tmp_path / "plain.mp4"
    _clip(rich, True)
    _clip(plain, False)
    floors = {"min_palette_hues": 2.0, "min_hierarchy_layers": 3}
    ok = run_check({"type": "video", "path": str(rich), **floors},
                   tmp_path)
    assert ok.passed, ok.failures
    assert ok.evidence["aesthetic_richness"]["frames_sampled"] >= 1
    bad = run_check({"type": "video", "path": str(plain), **floors},
                    tmp_path)
    assert not bad.passed
    assert any("palette hue families" in f for f in bad.failures)
