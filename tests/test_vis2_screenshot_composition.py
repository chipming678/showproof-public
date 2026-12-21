"""Screenshot composition calibration: empty bands, fitted frame,
fold-sliced controls. Synthetic images + pure DOM-probe geometry."""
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
from showproof.screenshot import analyze_ui_probe  # noqa: E402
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


def _fitted(x, y):
    # Content fills the frame with a modest margin on every side.
    if 40 <= x < 760 and any(top <= y < top + 20
                             for top in (40, 100, 160)):
        return (0, 0, 0, 255)
    if 40 <= x < 380 and 240 <= y < 560:
        return (220, 40, 40, 255)
    if 420 <= x < 760 and 240 <= y < 560:
        return (40, 80, 220, 255)
    return (255, 255, 255, 255)


def _check(path, **kw):
    return checks._check_image(
        {"type": "image", "path": str(path), **kw}, ".", None)


def test_fitted_composition_passes(tmp_path):
    path = _png(tmp_path / "fitted.png", _fitted)
    evidence, failures = _check(
        path, max_empty_band_ratio=0.2,
        max_empty_bottom_ratio=0.15)
    assert failures == []
    qa = evidence["visual_qa"]
    assert qa["empty_band_ratios"]["bottom"] < 0.1
    assert qa["composition_bbox_ratio"]["height"] > 0.8
    assert qa["composition_bbox_px"]["width"] >= 700
    assert not any("empty" in w for w in qa["warnings"])


def test_large_empty_bottom_fails_and_warns_unclaimed(tmp_path):
    def pixel(x, y):
        # Page content ends at y=240; the rest is dead bottom,
        # plus one tiny speck that must not "fill" the band.
        if y >= 240:
            return (0, 0, 0, 255) if (x, y) == (400, 590) \
                else (255, 255, 255, 255)
        return _fitted(x, y)
    path = _png(tmp_path / "dead-bottom.png", pixel)
    evidence, failures = _check(path, max_empty_bottom_ratio=0.2)
    qa = evidence["visual_qa"]
    assert qa["empty_band_ratios"]["bottom"] > 0.55
    assert any("empty bottom band" in f for f in failures)
    assert any("empty bottom band" in w for w in qa["warnings"])

    shot = checks.run_check(
        {"type": "screenshot", "path": path}, base_dir=".")
    assert shot.passed  # unclaimed: warning, not failure
    assert any("empty bottom" in w for w in
               shot.evidence["visual_qa"]["warnings"])


def test_empty_side_and_top_bands_fail(tmp_path):
    def pixel(x, y):
        # Content squeezed into the bottom-right quadrant.
        if x < 400 or y < 300:
            return (255, 255, 255, 255)
        return _fitted(x, y)
    path = _png(tmp_path / "quadrant.png", pixel)
    evidence, failures = _check(path, max_empty_band_ratio=0.25)
    bands = evidence["visual_qa"]["empty_band_ratios"]
    assert bands["left"] > 0.45 and bands["top"] > 0.45
    assert any("empty left band" in f for f in failures)
    assert any("empty top band" in f for f in failures)


def _probe(elements, **over):
    probe = {"title": "Page", "text": "Play Next",
             "inner_width": 390, "inner_height": 844,
             "scroll_width": 390, "console_errors": [],
             "elements": elements}
    probe.update(over)
    return probe


def _el(tag, text, x, y, width, height, interactive=True, **kw):
    el = {"tag": tag, "label": "", "text": text, "path": kw.pop(
        "path", "0"), "interactive": interactive, "x": x, "y": y,
        "width": width, "height": height, "scroll_width": width,
        "client_width": width, "scroll_height": height,
        "client_height": height, "overflow_x": "visible",
        "overflow_y": "visible"}
    el.update(kw)
    return el


_OPTS = {"no_clipped_elements": True}


def test_button_partially_below_fold_fails():
    # Quiz "Next" button sliced by the 844px viewport bottom.
    probe = _probe([_el("button", "Next question", 20, 820, 200, 48)])
    summary, failures = analyze_ui_probe(probe, "mobile", _OPTS)
    assert any("partially below" in f for f in failures)
    assert summary["partially_below_fold"][0]["cut_off_px"] == 24


def test_icon_button_below_fold_and_ancestor_clip_fail():
    probe = _probe([
        _el("button", "", 20, 830, 48, 48, path="0"),
        _el("a", "Docs", 20, 100, 120, 40, path="1",
            clip_rect={"x": 0, "y": 0, "right": 390,
                       "bottom": 120}),
    ])
    _summary, failures = analyze_ui_probe(probe, "mobile", _OPTS)
    joined = "\n".join(failures)
    assert "partially below" in joined
    assert "overflow-hidden/clip ancestor" in joined


def test_fully_below_fold_scroll_content_passes():
    probe = _probe([
        _el("button", "Play", 20, 80, 100, 40, path="0"),
        _el("button", "Later section", 20, 1200, 200, 48, path="1"),
    ])
    summary, failures = analyze_ui_probe(probe, "mobile", _OPTS)
    assert failures == []
    assert summary["partially_below_fold"] == []


def test_composition_validation_schema_strength_explain_lint():
    good = {"task": "ui", "checks": [{
        "type": "screenshot", "path": "shot.png", "min_width": 800,
        "min_height": 600, "no_edge_clipping": True,
        "max_empty_band_ratio": 0.2,
        "max_empty_bottom_ratio": 0.15}]}
    claim = parse_claim(good)
    explained = explain_claim(claim)["checks"][0]
    assert any("empty bottom band" in item
               for item in explained["will_verify"])
    warnings = " | ".join(w["message"] for w in lint_claim(claim))
    assert "max_empty_bottom_ratio bound" not in warnings
    assert proof_strength(good)["score"] > proof_strength(
        {"task": "ui", "checks": [{
            "type": "screenshot", "path": "shot.png",
            "min_width": 800, "min_height": 600}]})["score"]

    loose = parse_claim({"task": "ui", "checks": [{
        "type": "screenshot", "path": "shot.png",
        "max_empty_bottom_ratio": 0.6}]})
    loose_warnings = " | ".join(
        w["message"] for w in lint_claim(loose))
    assert "over 35% empty" in loose_warnings

    bare = parse_claim({"task": "ui", "checks": [{
        "type": "screenshot", "path": "shot.png"}]})
    bare_warnings = " | ".join(w["message"] for w in lint_claim(bare))
    assert "empty bottom" in bare_warnings

    for field, value in (
            ("max_empty_band_ratio", 0.96),
            ("max_empty_bottom_ratio", -0.1),
            ("max_empty_top_ratio", "0.2"),
            ("max_empty_left_ratio", True)):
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
        for field in ("max_empty_band_ratio",
                      "max_empty_top_ratio",
                      "max_empty_bottom_ratio",
                      "max_empty_left_ratio",
                      "max_empty_right_ratio"):
            assert props[field]["maximum"] == 0.95
