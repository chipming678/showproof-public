"""Beauty round: number formatting + panel composition.

consistent_values agreement stays formatting-insensitive
(139820 == 139,820), duplicate-format disagreement still
FAILs, ungrouped large display numbers warn in evidence and
in claim-visible lint, and a framed empty panel inside an
otherwise filled composition warns / fails its bound while a
filled panel and a saturated hero block do not.
"""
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


def _write(tmp_path, name, text):
    (tmp_path / name).write_text(text, encoding="utf-8")
    return name


def _consistent(tmp_path, entries):
    return checks.run_check(
        {"type": "document", "path": "report.md",
         "consistent_values": entries},
        base_dir=str(tmp_path))


def test_comma_and_unformatted_agree_with_formatting_warning(tmp_path):
    _write(tmp_path, "report.md",
           "# Report\nDiameter: 139820 km\nDistance: 4,495 million km\n")
    _write(tmp_path, "index.html",
           "<p>Diameter: 139,820 km</p><p>Distance: 4495 million km</p>\n")
    result = _consistent(tmp_path, [
        {"label": "Diameter", "files": ["index.html"],
         "value": 139820},
        {"label": "Distance", "files": ["index.html"],
         "value": 4495}])
    assert result.passed, result.failures
    records = result.evidence["consistent_values"]
    assert records[0]["normalized"] == "139820"
    warnings = " | ".join(
        w for record in records
        for w in record.get("formatting_warnings", []))
    assert "139,820" in warnings, warnings
    assert "4,495" in warnings, warnings


def test_duplicate_format_mismatch_still_fails(tmp_path):
    _write(tmp_path, "report.md",
           "Diameter: 139820 km (139,821 km)\n")
    _write(tmp_path, "README.md", "Diameter: 139,820 km\n")
    result = _consistent(tmp_path, [{
        "label": "Diameter", "files": ["README.md"],
        "value": 139820}])
    assert not result.passed
    assert any("ambiguous" in f for f in result.failures), \
        result.failures


def test_duplicate_format_same_value_passes(tmp_path):
    _write(tmp_path, "report.md",
           "Diameter: 139820 km (139,820 km)\n")
    _write(tmp_path, "README.md", "Diameter: 139,820 km\n")
    result = _consistent(tmp_path, [{
        "label": "Diameter", "files": ["README.md"],
        "value": 139820}])
    assert result.passed, result.failures


def test_lint_warns_unformatted_in_ui_and_report_text():
    claim = parse_claim({"task": "ui", "checks": [
        {"type": "screenshot", "path": "shot.png",
         "url": "https://example.org/app",
         "require_text": ["Diameter 139820 km", "Year 2026"]},
        {"type": "document", "path": "report.md",
         "contains": ["Distance: 4495 km",
                      "Diameter: 139,820 km"]}]})
    warnings = " | ".join(w["message"] for w in lint_claim(claim))
    assert "unformatted large number" in warnings
    assert "139,820" in warnings
    assert "4,495" in warnings
    assert "2,026" not in warnings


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


def _panel_pixel(kind):
    def pixel(x, y):
        colour = (245, 245, 245, 255)
        if 40 <= x < 480 and 40 <= y < 560:
            colour = (10, 15, 40, 255)
            if (x // 37 + y // 29) % 3 == 0:
                colour = (240, 200, 80, 255)
        if 520 <= x < 760 and 40 <= y < 560:
            colour = (225, 230, 240, 255)
            if x < 524 or x >= 756 or y < 44 or y >= 556:
                colour = (30, 30, 30, 255)
            if 60 <= y < 150 and 545 <= x < 735 and y % 18 < 7:
                colour = (20, 20, 20, 255)
            if kind == "filled" and 180 <= y < 530 \
                    and 545 <= x < 735 and y % 24 < 8:
                colour = (20, 20, 20, 255)
        if kind == "hero":
            colour = (245, 245, 245, 255)
            if 40 <= x < 760 and 40 <= y < 400:
                colour = (200, 40, 40, 255)
            if 440 <= y < 560 and 40 <= x < 760 and y % 24 < 8:
                colour = (20, 20, 20, 255)
        return colour
    return pixel


def test_empty_panel_warns_and_bound_fails(tmp_path):
    path = _png(tmp_path / "panel.png", _panel_pixel("empty"))
    shot = checks.run_check(
        {"type": "screenshot", "path": path}, base_dir=".")
    assert shot.passed
    qa = shot.evidence["visual_qa"]
    assert qa["interior_empty_region_ratio"] > 0.10, qa
    assert qa["interior_empty_region_bbox_px"]["width"] > 150
    assert any("interior empty panel" in w
               for w in qa["warnings"]), qa["warnings"]

    evidence, failures = checks._check_image(
        {"type": "image", "path": path,
         "max_interior_empty_region_ratio": 0.10}, ".", None)
    assert any("interior empty panel" in f for f in failures), \
        failures
    evidence, failures = checks._check_image(
        {"type": "image", "path": path,
         "max_interior_empty_region_ratio": 0.25}, ".", None)
    assert failures == [], failures


def test_filled_panel_and_hero_block_do_not_warn(tmp_path):
    for kind in ("filled", "hero"):
        path = _png(tmp_path / f"{kind}.png", _panel_pixel(kind))
        evidence, failures = checks._check_image(
            {"type": "image", "path": path,
             "max_interior_empty_region_ratio": 0.10}, ".", None)
        assert failures == [], (kind, failures)
        qa = evidence["visual_qa"]
        assert qa["interior_empty_region_ratio"] <= 0.10, (kind, qa)
        assert not any("interior empty panel" in w
                       for w in qa["warnings"]), (kind, qa)


def test_panel_bound_validation_schema_strength_explain_lint():
    good = {"task": "ui", "checks": [{
        "type": "screenshot", "path": "shot.png",
        "min_width": 800, "min_height": 600,
        "no_edge_clipping": True,
        "max_empty_bottom_ratio": 0.15,
        "max_interior_empty_region_ratio": 0.12}]}
    claim = parse_claim(good)
    explained = explain_claim(claim)["checks"][0]
    assert any("interior empty panel" in item
               for item in explained["will_verify"])
    assert proof_strength(good)["score"] > proof_strength(
        {"task": "ui", "checks": [{
            "type": "screenshot", "path": "shot.png",
            "min_width": 800, "min_height": 600}]})["score"]

    loose = parse_claim({"task": "ui", "checks": [{
        "type": "screenshot", "path": "shot.png",
        "max_interior_empty_region_ratio": 0.6}]})
    warnings = " | ".join(w["message"] for w in lint_claim(loose))
    assert "max_interior_empty_region_ratio is 0.6" in warnings

    for value in (0.96, -0.1, "0.2", True):
        with pytest.raises(ClaimError):
            parse_claim({"task": "ui", "checks": [{
                "type": "image", "path": "x.png",
                "max_interior_empty_region_ratio": value}]})

    schema = json.load(open(os.path.join(
        os.path.dirname(__file__), "..", "claim.schema.json")))
    variants = schema["properties"]["checks"]["items"]["oneOf"]
    for ctype in ("image", "screenshot"):
        props = next(
            variant["properties"] for variant in variants
            if variant["properties"]["type"].get("const") == ctype)
        assert props["max_interior_empty_region_ratio"][
            "maximum"] == 0.95
