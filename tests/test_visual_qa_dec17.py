"""Visual QA calibration: clipped labels, margins, contrast,
colour diversity and blank-region bounds on synthetic images."""
import json
import os
import shutil
import struct
import sys
import zlib

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof import checks  # noqa: E402
from showproof.claim import ClaimError, parse_claim  # noqa: E402
from showproof.explain import explain_claim, lint_claim  # noqa: E402
from showproof.strength import proof_strength  # noqa: E402

pytestmark = pytest.mark.skipif(
    not shutil.which("ffmpeg") or not shutil.which("ffprobe"),
    reason="ffmpeg/ffprobe required")


def _png(path, pixel, width=800, height=600):
    def chunk(tag, data):
        return (struct.pack(">I", len(data)) + tag + data
                + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))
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


def _clean_pixel(x, y):
    # Text-like bars and coloured panels, all with a 48px margin.
    if 48 <= x < 420 and any(top <= y < top + 18
                             for top in (64, 112, 160)):
        return (0, 0, 0, 255)
    if 48 <= x < 240 and 240 <= y < 420:
        return (220, 40, 40, 255)
    if 280 <= x < 480 and 240 <= y < 420:
        return (40, 80, 220, 255)
    if 520 <= x < 720 and 240 <= y < 420:
        return (40, 180, 80, 255)
    return (255, 255, 255, 255)


def _check(path, ctype="image", **kw):
    return checks._check_image(
        {"type": ctype, "path": str(path), **kw}, ".", None)


def test_clean_margins_contrast_diversity_pass(tmp_path):
    path = _png(tmp_path / "clean.png", _clean_pixel)
    evidence, failures = _check(
        path, no_edge_clipping=True, safe_margin_px=24,
        min_contrast_ratio=4.5, min_color_diversity=2,
        max_blank_region_ratio=0.9)
    assert failures == []
    qa = evidence["visual_qa"]
    assert qa["edge_clipping_components"] == 0
    assert qa["content_margin_px"] >= 24
    assert qa["contrast_ratio"] >= 4.5
    assert qa["color_diversity"] >= 2
    assert qa["dominant_background_rgb"] == [255, 255, 255]
    assert qa["warnings"] == []


def test_clipped_label_fails_and_screenshot_warns(tmp_path):
    def pixel(x, y):
        if x >= 760 and any(top <= y < top + 16
                            for top in (80, 120, 160)):
            return (0, 0, 0, 255)  # label bars cut by right edge
        return _clean_pixel(x, y)
    path = _png(tmp_path / "clipped.png", pixel)
    evidence, failures = _check(path, no_edge_clipping=True,
                                safe_margin_px=24)
    assert evidence["visual_qa"]["edge_clipping_components"] >= 1
    assert evidence["visual_qa"]["content_margin_px"] == 0
    assert any("touching the edge" in failure for failure in failures)
    assert any("safe margin" in failure for failure in failures)

    shot = checks.run_check(
        {"type": "screenshot", "path": path}, base_dir=".")
    assert shot.passed  # no bound claimed: warning, not failure
    assert any("clipped" in warning for warning in
               shot.evidence["visual_qa"]["warnings"])


def test_full_bleed_header_is_not_clipping(tmp_path):
    def pixel(x, y):
        if y < 72:
            return (20, 30, 90, 255)  # deliberate full-width header
        return _clean_pixel(x, y)
    path = _png(tmp_path / "header.png", pixel)
    evidence, failures = _check(path, no_edge_clipping=True,
                                safe_margin_px=24)
    assert failures == []
    assert evidence["visual_qa"]["edge_clipping_components"] == 0


def test_low_contrast_fails(tmp_path):
    def pixel(x, y):
        if 48 <= x < 520 and any(top <= y < top + 18
                                 for top in (64, 112, 160, 208)):
            return (190, 190, 190, 255)  # pale grey "text"
        return (255, 255, 255, 255)
    path = _png(tmp_path / "pale.png", pixel)
    evidence, failures = _check(path, min_contrast_ratio=4.5)
    assert evidence["visual_qa"]["contrast_ratio"] < 3.0
    assert any("local contrast" in failure for failure in failures)
    assert any("contrast is low" in warning for warning in
               evidence["visual_qa"]["warnings"])


def test_blank_fails_diversity_and_blank_region(tmp_path):
    path = _png(tmp_path / "blank.png",
                lambda x, y: (255, 255, 255, 255))
    evidence, failures = _check(
        path, min_color_diversity=2, max_blank_region_ratio=0.9)
    qa = evidence["visual_qa"]
    assert qa["blank_region_ratio"] == 1.0
    assert qa["color_diversity"] == 1.0
    assert any("blank" in failure for failure in failures)
    assert any("colour diversity" in failure for failure in failures)
    assert any("blank/background region" in failure
               for failure in failures)


def test_visual_qa_validation_schema_strength_explain_lint():
    good = {"task": "ui", "checks": [{
        "type": "screenshot", "path": "shot.png", "min_width": 800,
        "min_height": 600, "no_edge_clipping": True,
        "safe_margin_px": 16, "min_contrast_ratio": 4.5,
        "min_color_diversity": 4, "max_blank_region_ratio": 0.85}]}
    claim = parse_claim(good)
    explained = explain_claim(claim)["checks"][0]
    assert any("clipped labels" in item
               for item in explained["will_verify"])
    assert any("safe margin" in item
               for item in explained["will_verify"])
    warnings = " | ".join(w["message"] for w in lint_claim(claim))
    assert "no no_edge_clipping" not in warnings

    weak = parse_claim({"task": "ui", "checks": [{
        "type": "screenshot", "path": "shot.png", "min_width": 800,
        "min_height": 600, "min_contrast_ratio": 2.0,
        "max_blank_region_ratio": 0.95}]})
    weak_warnings = " | ".join(w["message"] for w in lint_claim(weak))
    assert "4.5:1 readable-text floor" in weak_warnings
    assert "over 90% blank" in weak_warnings
    assert "clipped label" in weak_warnings
    assert proof_strength(good)["score"] > proof_strength(
        {"task": "ui", "checks": [{
            "type": "screenshot", "path": "shot.png",
            "min_width": 800, "min_height": 600}]})["score"]

    for field, value in (
            ("no_edge_clipping", False), ("safe_margin_px", 0),
            ("safe_margin_px", 1.5), ("min_contrast_ratio", 1.0),
            ("min_contrast_ratio", 22), ("min_color_diversity", 1),
            ("max_blank_region_ratio", 1.0),
            ("max_blank_region_ratio", -0.1)):
        with pytest.raises(ClaimError):
            parse_claim({"task": "ui", "checks": [{
                "type": "image", "path": "x.png", field: value}]})

    schema = json.load(open(os.path.join(
        os.path.dirname(__file__), "..", "claim.schema.json")))
    variants = schema["properties"]["checks"]["items"]["oneOf"]
    for ctype in ("image", "screenshot"):
        props = next(
            variant["properties"] for variant in variants
            if variant["properties"]["type"].get("const") == ctype)
        for field in ("no_edge_clipping", "safe_margin_px",
                      "min_contrast_ratio", "min_color_diversity",
                      "max_blank_region_ratio"):
            assert field in props
