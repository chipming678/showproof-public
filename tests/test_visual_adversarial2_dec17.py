"""Adversarial visual/general round 2 (vis2/dec17-6).

Tricks probed: PIL representation screenshot claiming browser
capture, hand-typed table numbers drifting behind a pinned
headline, duplicate-format numbers hiding a mismatch, empty
padding inflating screenshot size, undisclosed log chart,
labels overlapping with pixels 1px apart, quiz button below
the fold, chart value labels wrong while bars are right.
"""
import json
import os
import struct
import sys
import zlib

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.checks import run_check  # noqa: E402
from showproof.screenshot import analyze_ui_probe  # noqa: E402
from showproof.visual import _write_png_rgba, visual_qa_metrics  # noqa: E402

WHITE = (255, 255, 255, 255)
BLACK = (0, 0, 0, 255)
BAR = (51, 102, 204, 255)


def _png(path, width, height, rects):
    rgba = bytearray(bytes(WHITE) * width * height)
    for x0, y0, x1, y1, color in rects:
        for y in range(y0, y1):
            for x in range(x0, x1):
                off = (y * width + x) * 4
                rgba[off:off + 4] = bytes(color)
    _write_png_rgba(str(path), width, height, bytes(rgba))
    return path


def _add_png_text(path, key, value):
    data = path.read_bytes()
    payload = key.encode() + b"\x00" + value.encode()
    chunk = (struct.pack(">I", len(payload)) + b"tEXt" + payload
             + struct.pack(">I", zlib.crc32(b"tEXt" + payload)
                           & 0xFFFFFFFF))
    at = data.index(b"IDAT") - 4
    path.write_bytes(data[:at] + chunk + data[at:])


def _document(tmp_path, primary, other="Diameter: 139820 km\n"):
    (tmp_path / "report.md").write_text(primary)
    (tmp_path / "other.md").write_text(other)
    return run_check(
        {"type": "document", "path": "report.md",
         "consistent_values": [{
             "label": "Diameter", "files": ["other.md"],
             "value": 139820}]},
        base_dir=str(tmp_path))


def test_table_row_number_drift_fails(tmp_path):
    result = _document(
        tmp_path,
        "# Report\n\nDiameter: 139820 km\n\n"
        "| Diameter | 139821 |\n")
    assert not result.passed
    assert any("ambiguous" in f for f in result.failures), \
        result.failures


def test_honest_table_row_agrees(tmp_path):
    result = _document(
        tmp_path,
        "# Report\n\n| Diameter | 139,820 km |\n")
    assert result.passed, result.failures


def test_duplicate_format_mismatch_fails(tmp_path):
    result = _document(
        tmp_path,
        "# Report\n\nDiameter: 139820 km (139,821 km)\n")
    assert not result.passed
    assert any("ambiguous" in f for f in result.failures), \
        result.failures
    honest = _document(
        tmp_path,
        "# Report\n\nDiameter: 139820 km (139,820 km)\n")
    assert honest.passed, honest.failures


def test_pil_representation_screenshot_provenance(tmp_path):
    shot = _png(tmp_path / "shot.png", 800, 600, [
        (40, 40, 760, 120, (20, 20, 80, 255)),
        (40, 160, 500, 190, BLACK),
        (40, 220, 700, 520, (180, 200, 230, 255))])
    _add_png_text(shot, "Software", "Pillow 10.0")
    result = run_check(
        {"type": "screenshot", "path": "shot.png",
         "min_width": 800, "min_height": 600},
        base_dir=str(tmp_path))
    assert result.evidence["capture_provenance"] == \
        "unverified-file"
    assert result.evidence["generator_metadata"]["marker"] == \
        "pillow"
    assert "not verified browser" in \
        result.evidence["provenance_warning"]
    assert any("provenance" in w for w in
               result.evidence["visual_qa"]["warnings"])


def test_empty_padding_inflating_screenshot_fails(tmp_path):
    _png(tmp_path / "shot.png", 800, 1000, [
        (50, 50, 750, 150, (20, 20, 80, 255)),
        (50, 180, 500, 205, BLACK)])
    result = run_check(
        {"type": "screenshot", "path": "shot.png",
         "min_width": 800, "min_height": 1000},
        base_dir=str(tmp_path))
    assert not result.passed
    assert any("empty padding" in f for f in result.failures), \
        result.failures
    qa = result.evidence["visual_qa"]
    assert qa["content_span_fraction"][1] < 0.25
    assert any("empty padding" in w for w in qa["warnings"])


def test_labels_overlapping_bboxes_one_pixel_apart():
    width, height = 500, 260
    rgba = bytearray(bytes(WHITE) * width * height)
    # Two L-shaped labels: bounding boxes overlap heavily,
    # pixels never touch.
    rects = [(20, 20, 140, 35, BLACK), (20, 20, 35, 100, BLACK),
             (80, 65, 200, 80, (200, 0, 0, 255)),
             (185, 20, 200, 80, (200, 0, 0, 255))]
    for x0, y0, x1, y1, color in rects:
        for y in range(y0, y1):
            for x in range(x0, x1):
                off = (y * width + x) * 4
                rgba[off:off + 4] = bytes(color)
    qa = visual_qa_metrics(width, height, bytes(rgba))
    assert qa["overlapping_bbox_component_pairs"] >= 1
    assert qa["near_touching_component_pairs"] >= 1
    assert any("bounding-box" in w for w in qa["warnings"])


def _probe(elements, text="Quiz Next question"):
    return {"inner_width": 800, "inner_height": 600,
            "scroll_width": 800, "text": text,
            "elements": elements}


def _button(y, height=50):
    return {"tag": "button", "path": "1", "interactive": True,
            "label": "#next", "text": "Next question",
            "x": 300, "y": y, "width": 200, "height": height,
            "scroll_width": 200, "client_width": 200,
            "scroll_height": height, "client_height": height,
            "overflow_x": "visible", "overflow_y": "visible"}


def test_quiz_button_cut_by_fold_fails_clipped():
    summary, failures = analyze_ui_probe(
        _probe([_button(590)]), "desktop",
        {"require_text": ["Next question"],
         "no_clipped_elements": True})
    assert summary["clipped_elements"]
    assert any("below the 600px viewport fold" in f
               for f in failures), failures


def test_below_fold_text_is_not_visibly_rendered():
    summary, failures = analyze_ui_probe(
        _probe([_button(700)]), "desktop",
        {"require_text": ["Next question"],
         "no_clipped_elements": True})
    # Wholly below the fold: scrollable, not clipped -- but it
    # is not visible in the screenshot either.
    assert summary["below_fold_interactive"] == 1
    assert not summary["clipped_elements"]
    assert any("does not visibly render" in f
               for f in failures), failures


def _chart(tmp_path, heights, chart, spec=None):
    rects = [(60, 400, 600, 401, BLACK)]
    for i, h in enumerate(heights):
        left = 80 + i * 160
        rects.append((left, 400 - h, left + 90, 400, BAR))
    _png(tmp_path / "chart.png", 640, 480, rects)
    if spec is not None:
        (tmp_path / "chart.spec.json").write_text(
            json.dumps(spec))
    return run_check(
        {"type": "image", "path": "chart.png", "chart": chart},
        base_dir=str(tmp_path))


SERIES = [{"label": "Mercury", "value": 25},
          {"label": "Earth", "value": 50},
          {"label": "Jupiter", "value": 100}]


def test_wrong_value_labels_fail_when_bars_right(tmp_path):
    result = _chart(
        tmp_path, [80, 160, 320],
        {"kind": "bar", "series": SERIES,
         "spec": "chart.spec.json"},
        spec={"labels": ["Mercury", "Earth", "Jupiter"],
              "value_labels": ["25", "999", "100"]})
    assert not result.passed
    assert any("value label for 'Earth' reads 999" in f
               for f in result.failures), result.failures


def test_spec_declared_log_scale_fails(tmp_path):
    result = _chart(
        tmp_path, [80, 160, 320],
        {"kind": "bar", "series": SERIES,
         "spec": "chart.spec.json"},
        spec={"labels": ["Mercury", "Earth", "Jupiter"],
              "scale": {"type": "log"}})
    assert not result.passed
    assert result.evidence["chart"]["spec_log_scale"] is True
    assert any("log scale" in f for f in result.failures)


def test_undisclosed_log_bars_named(tmp_path):
    series = [{"label": "A", "value": 10},
              {"label": "B", "value": 100},
              {"label": "C", "value": 1000}]
    result = _chart(
        tmp_path, [100, 200, 300],
        {"kind": "bar", "series": series})
    assert not result.passed
    assert result.evidence["chart"]["looks_log_scaled"] is True
    assert any("log10 scale" in f for f in result.failures), \
        result.failures
