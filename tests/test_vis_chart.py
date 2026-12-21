"""Chart/data-visual proof on the image check (vis/dec17-6).

Bar lengths measured from pixels must match the claimed series
or data file; labels/title verified against spec text (no OCR);
a truncated axis baseline warns instead of silently passing.
"""
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.checks import run_check  # noqa: E402
from showproof.claim import ClaimError, parse_claim  # noqa: E402
from showproof.explain import explain_text, lint_claim  # noqa: E402
from showproof.strength import proof_strength  # noqa: E402
from showproof.visual import _write_png_rgba  # noqa: E402

BAR = (51, 102, 204, 255)
WHITE = (255, 255, 255, 255)
BLACK = (0, 0, 0, 255)


def _chart_png(path, heights, width=640, height=480,
               horizontal=False, color=BAR):
    """Synthetic bar chart: white bg, black axis, solid bars."""
    rgba = bytearray()
    n = len(heights)
    plot_w, plot_h = width - 120, height - 120
    slot = (plot_h if horizontal else plot_w) // n
    bar_w = slot * 3 // 5
    for y in range(height):
        for x in range(width):
            px = WHITE
            if horizontal:
                if x == 80 and 40 <= y < height - 40:
                    px = BLACK
                for i, h in enumerate(heights):
                    top = 60 + i * slot
                    if top <= y < top + bar_w \
                            and 81 <= x < 81 + h:
                        px = color[i] if isinstance(
                            color, list) else color
            else:
                if y == height - 80 and 60 <= x < width - 40:
                    px = BLACK
                for i, h in enumerate(heights):
                    left = 80 + i * slot
                    if left <= x < left + bar_w \
                            and height - 80 - h <= y \
                            < height - 80:
                        px = color[i] if isinstance(
                            color, list) else color
            rgba.extend(px)
    _write_png_rgba(str(path), width, height, bytes(rgba))
    return path.name


def _check(tmp_path, chart, name="chart.png"):
    return run_check(
        {"type": "image", "path": name, "chart": chart},
        base_dir=str(tmp_path))


SERIES = [{"label": "Mercury", "value": 25},
          {"label": "Earth", "value": 50},
          {"label": "Jupiter", "value": 100}]


def test_honest_bars_pass_with_ratios(tmp_path):
    _chart_png(tmp_path / "chart.png", [80, 160, 320])
    result = _check(tmp_path, {"kind": "bar", "series": SERIES})
    assert result.passed, result.failures
    chart = result.evidence["chart"]
    assert chart["bars_measured"] == 3
    ratios = [r["measured_ratio"] for r in chart["bar_ratios"]]
    assert ratios == pytest.approx([0.25, 0.5, 1.0], abs=0.02)
    # No spec named: labels honestly unverified, warned.
    assert chart["labels_verified"] is False
    assert any("labels/title not verified" in w
               for w in chart["warnings"])


def test_wrong_bar_height_fails(tmp_path):
    # Earth drawn as tall as Jupiter: data says half.
    _chart_png(tmp_path / "chart.png", [80, 320, 320])
    result = _check(tmp_path, {"kind": "bar", "series": SERIES})
    assert not result.passed
    assert any("Earth" in f and "does not match" in f
               for f in result.failures), result.failures


def test_reordered_bars_fail(tmp_path):
    _chart_png(tmp_path / "chart.png", [320, 160, 80])
    result = _check(tmp_path, {"kind": "bar", "series": SERIES})
    assert not result.passed
    assert any("Mercury" in f for f in result.failures)


def test_data_file_series_and_spec_labels(tmp_path):
    _chart_png(tmp_path / "chart.png", [80, 160, 320])
    (tmp_path / "planets.csv").write_text(
        "name,diameter\nMercury,25\nEarth,50\nJupiter,100\n")
    (tmp_path / "chart.spec.json").write_text(json.dumps({
        "title": "Planet diameters", "x_label": "Planet",
        "y_label": "Diameter (relative)",
        "labels": ["Mercury", "Earth", "Jupiter"]}))
    result = _check(tmp_path, {
        "kind": "bar", "data": "planets.csv",
        "label_column": "name", "value_column": "diameter",
        "spec": "chart.spec.json",
        "title": "Planet diameters", "x_label": "Planet",
        "y_label": "Diameter (relative)"})
    assert result.passed, result.failures
    chart = result.evidence["chart"]
    assert chart["labels_verified"] is True
    assert chart["title_in_spec"] is True
    assert chart["warnings"] == []


def test_spec_missing_label_and_title_fail(tmp_path):
    _chart_png(tmp_path / "chart.png", [80, 160, 320])
    (tmp_path / "chart.spec.json").write_text(json.dumps({
        "labels": ["Mercury", "Earth"]}))
    result = _check(tmp_path, {
        "kind": "bar", "series": SERIES,
        "spec": "chart.spec.json", "title": "Planet diameters"})
    assert not result.passed
    assert any("Jupiter" in f for f in result.failures)
    assert any("title" in f for f in result.failures)


def test_truncated_baseline_warns_and_measures(tmp_path):
    # Values 60/80/100 from baseline 50: ratios 0.2/0.6/1.0.
    _chart_png(tmp_path / "chart.png", [64, 192, 320])
    series = [{"label": "A", "value": 60},
              {"label": "B", "value": 80},
              {"label": "C", "value": 100}]
    result = _check(tmp_path, {
        "kind": "bar", "series": series, "baseline": 50})
    assert result.passed, result.failures
    warnings = result.evidence["chart"]["warnings"]
    assert any("truncated axis" in w for w in warnings)
    # Same bars claimed from zero must FAIL: ratios lie.
    result = _check(tmp_path, {"kind": "bar", "series": series})
    assert not result.passed
    # Lint warns about the truncated axis too.
    claim = parse_claim({"task": "chart", "checks": [{
        "type": "image", "path": "chart.png",
        "chart": {"kind": "bar", "series": series,
                  "baseline": 50}}]})
    assert any("truncates" in str(w) for w in lint_claim(claim))


def test_horizontal_bars_and_named_color(tmp_path):
    _chart_png(tmp_path / "chart.png", [100, 200, 400],
               horizontal=True, color=(200, 60, 40, 255))
    result = _check(tmp_path, {
        "kind": "bar", "series": SERIES,
        "orientation": "horizontal", "bar_color": "#c83c28"})
    assert result.passed, result.failures
    assert result.evidence["chart"]["bars_measured"] == 3


def test_wrong_bar_count_fails(tmp_path):
    _chart_png(tmp_path / "chart.png", [80, 160])
    result = _check(tmp_path, {"kind": "bar", "series": SERIES})
    assert not result.passed
    assert any("2 bar(s)" in f for f in result.failures)


def test_claim_validation(tmp_path):
    def claim(chart):
        return {"task": "t", "checks": [{
            "type": "image", "path": "chart.png",
            "chart": chart}]}
    parse_claim(claim({"kind": "bar", "series": SERIES}))
    for bad in (
            {"kind": "pie", "series": SERIES},
            {"kind": "bar"},
            {"kind": "bar", "series": SERIES[:1]},
            {"kind": "bar", "series": [
                {"label": "A", "value": -1},
                {"label": "B", "value": 2}]},
            {"kind": "bar", "series": SERIES, "tolerance": 0.9},
            {"kind": "bar", "series": SERIES,
             "title": "No spec"},
            {"kind": "bar", "series": SERIES, "bogus": 1},
            {"kind": "bar", "data": "x.csv"},
    ):
        with pytest.raises(ClaimError):
            parse_claim(claim(bad))


def test_strength_and_explain(tmp_path):
    plain = parse_claim({"task": "t", "checks": [{
        "type": "image", "path": "chart.png",
        "min_width": 640, "min_height": 480}]})
    charted = parse_claim({"task": "t", "checks": [{
        "type": "image", "path": "chart.png",
        "min_width": 640, "min_height": 480,
        "chart": {"kind": "bar", "series": SERIES,
                  "spec": "chart.spec.json",
                  "title": "Planet diameters"}}]})
    assert proof_strength(charted)["score"] \
        > proof_strength(plain)["score"]
    text = explain_text(charted)
    assert "bar" in text and "Mercury" in text


HUGE = [{"label": "Small", "value": 10},
        {"label": "Mid", "value": 100},
        {"label": "Huge", "value": 1000}]


def test_linear_tiny_bars_warn_without_value_labels(tmp_path):
    _chart_png(tmp_path / "chart.png", [4, 36, 360])
    result = _check(tmp_path, {
        "kind": "bar", "series": HUGE, "scale": "linear"})
    assert result.passed, result.failures
    chart = result.evidence["chart"]
    assert chart["scale"] == "linear"
    assert chart["value_range_ratio"] == 100
    assert "Small" in chart["readability"]["tiny_bars"]
    assert any("tiny bar" in w and "value labels" in w
               for w in chart["warnings"])
    claim = parse_claim({"task": "t", "checks": [{
        "type": "image", "path": "chart.png",
        "chart": {"kind": "bar", "series": HUGE,
                  "scale": "linear"}}]})
    assert any("20x or more" in str(w)
               for w in lint_claim(claim))
    # Explicit readability floor turns the warning into a gate.
    result = _check(tmp_path, {
        "kind": "bar", "series": HUGE, "scale": "linear",
        "min_bar_px": 12})
    assert not result.passed
    assert any("min_bar_px" in f for f in result.failures)


def test_huge_range_requires_scale_declaration(tmp_path):
    _chart_png(tmp_path / "chart.png", [4, 36, 360])
    with pytest.raises(ClaimError):
        parse_claim({"task": "t", "checks": [{
            "type": "image", "path": "chart.png",
            "chart": {"kind": "bar", "series": HUGE}}]})
    result = _check(tmp_path, {"kind": "bar", "series": HUGE})
    assert not result.passed
    assert any("scale must be declared" in f
               for f in result.failures)


def test_log_disclosed_passes_measured(tmp_path):
    # log10 ratios from baseline 1: 1/3, 2/3, 1.
    _chart_png(tmp_path / "chart.png", [120, 240, 360])
    (tmp_path / "chart.spec.json").write_text(json.dumps({
        "title": "Range chart", "scale_label": "Log scale",
        "scale": "log", "font_size": 12,
        "labels": ["Small", "Mid", "Huge"],
        "value_labels": ["10", "100", "1000"]}))
    result = _check(tmp_path, {
        "kind": "bar", "series": HUGE, "scale": "log",
        "baseline": 1, "scale_label": "Log scale",
        "spec": "chart.spec.json", "title": "Range chart",
        "value_labels": True, "min_bar_px": 24,
        "min_label_px": 11, "order": "ascending"})
    assert result.passed, result.failures
    chart = result.evidence["chart"]
    assert chart["scale"] == "log"
    assert chart["spec_declares_log_scale"] is True
    assert chart["value_labels_verified"] is True
    ratios = [r["measured_ratio"] for r in chart["bar_ratios"]]
    assert ratios == pytest.approx([1 / 3, 2 / 3, 1.0],
                                   abs=0.02)
    assert not any("truncated" in w
                   for w in chart["warnings"])


def test_log_undisclosed_fails(tmp_path):
    _chart_png(tmp_path / "chart.png", [120, 240, 360])
    # No disclosure words at all: claim validation refuses.
    with pytest.raises(ClaimError):
        parse_claim({"task": "t", "checks": [{
            "type": "image", "path": "chart.png",
            "chart": {"kind": "bar", "series": HUGE,
                      "scale": "log", "baseline": 1}}]})
    # Spec renders log but claim says linear: runtime refuses.
    (tmp_path / "chart.spec.json").write_text(json.dumps({
        "scale": "log",
        "labels": ["Small", "Mid", "Huge"]}))
    result = _check(tmp_path, {
        "kind": "bar", "series": HUGE, "scale": "linear",
        "spec": "chart.spec.json"})
    assert not result.passed
    assert any("undisclosed log" in f
               for f in result.failures)
    # Claim discloses, spec does not: runtime refuses.
    (tmp_path / "chart.spec.json").write_text(json.dumps({
        "labels": ["Small", "Mid", "Huge"]}))
    result = _check(tmp_path, {
        "kind": "bar", "series": HUGE, "scale": "log",
        "baseline": 1, "scale_label": "Log scale",
        "spec": "chart.spec.json"})
    assert not result.passed
    assert any("does not disclose" in f
               or "does not contain claimed scale_label" in f
               for f in result.failures)


def test_value_labels_order_and_label_size_gates(tmp_path):
    _chart_png(tmp_path / "chart.png", [80, 160, 320])
    (tmp_path / "chart.spec.json").write_text(json.dumps({
        "labels": ["Mercury", "Earth", "Jupiter"],
        "value_labels": ["25", "50"], "font_size": 9}))
    result = _check(tmp_path, {
        "kind": "bar", "series": SERIES,
        "spec": "chart.spec.json", "value_labels": True,
        "min_label_px": 11})
    assert not result.passed
    assert any("value label" in f for f in result.failures)
    assert any("min_label_px" in f for f in result.failures)
    with pytest.raises(ClaimError):
        parse_claim({"task": "t", "checks": [{
            "type": "image", "path": "chart.png",
            "chart": {"kind": "bar", "series": SERIES,
                      "order": "descending"}}]})


PALETTE = [(220, 60, 60, 255), (40, 180, 90, 255),
           (60, 90, 230, 255)]


def test_colorful_bars_auto_detected_pass(tmp_path):
    # Rich palette, no colors named in the claim: auto
    # detection unions every bar colour instead of forcing
    # one plain colour.
    _chart_png(tmp_path / "chart.png", [80, 160, 320],
               color=PALETTE)
    result = _check(tmp_path, {"kind": "bar", "series": SERIES})
    assert result.passed, result.failures
    chart = result.evidence["chart"]
    assert chart["auto_detected_colors"] is True
    assert chart["distinct_bar_colors"] == 3
    assert chart["bar_colors_detected"] == [
        "#dc3c3c", "#28b45a", "#3c5ae6"]
    assert chart["bars_measured"] == 3


def test_colorful_wrong_bar_fails(tmp_path):
    _chart_png(tmp_path / "chart.png", [80, 320, 320],
               color=PALETTE)
    result = _check(tmp_path, {"kind": "bar", "series": SERIES})
    assert not result.passed
    assert any("Earth" in f and "does not match" in f
               for f in result.failures), result.failures


def test_plain_single_color_still_passes(tmp_path):
    _chart_png(tmp_path / "chart.png", [80, 160, 320])
    result = _check(tmp_path, {"kind": "bar", "series": SERIES})
    assert result.passed, result.failures
    assert result.evidence["chart"]["distinct_bar_colors"] == 1


def test_value_labels_with_commas(tmp_path):
    series = [{"label": "Mercury", "value": 4879},
              {"label": "Earth", "value": 12742},
              {"label": "Jupiter", "value": 139820}]
    _chart_png(tmp_path / "chart.png", [12, 30, 320],
               color=PALETTE)
    (tmp_path / "chart.spec.json").write_text(json.dumps({
        "labels": ["Mercury", "Earth", "Jupiter"],
        "value_labels": ["4,879", "12,742", "139,820"]}))
    result = _check(tmp_path, {
        "kind": "bar", "series": series, "scale": "linear",
        "spec": "chart.spec.json", "value_labels": True})
    assert result.passed, result.failures
    chart = result.evidence["chart"]
    assert chart["value_labels_verified"] is True
    assert "value_labels_unformatted" not in chart
    assert "linear" in chart["scale_guidance"]
    assert "log" in chart["scale_guidance"]
    # Same labels unformatted: passes, but warned to use commas.
    (tmp_path / "chart.spec.json").write_text(json.dumps({
        "labels": ["Mercury", "Earth", "Jupiter"],
        "value_labels": ["4879", "12742", "139820"]}))
    result = _check(tmp_path, {
        "kind": "bar", "series": series, "scale": "linear",
        "spec": "chart.spec.json", "value_labels": True})
    assert result.passed, result.failures
    assert any("commas" in w for w in
               result.evidence["chart"]["warnings"])
    # Wrong comma label still fails against the series.
    (tmp_path / "chart.spec.json").write_text(json.dumps({
        "labels": ["Mercury", "Earth", "Jupiter"],
        "value_labels": ["4,879", "12,742", "139,821"]}))
    result = _check(tmp_path, {
        "kind": "bar", "series": series, "scale": "linear",
        "spec": "chart.spec.json", "value_labels": True})
    assert not result.passed


def test_title_axis_spacing_collision(tmp_path):
    # Tallest bar nearly touches the top: no room for title.
    _chart_png(tmp_path / "chart.png", [100, 200, 395],
               color=PALETTE)
    (tmp_path / "chart.spec.json").write_text(json.dumps({
        "title": "Planet diameters", "y_label": "Diameter",
        "x_label": "Planet",
        "labels": ["Mercury", "Earth", "Jupiter"]}))
    series = [{"label": "Mercury", "value": 25},
              {"label": "Earth", "value": 51},
              {"label": "Jupiter", "value": 100}]
    result = _check(tmp_path, {
        "kind": "bar", "series": series,
        "spec": "chart.spec.json",
        "title": "Planet diameters", "y_label": "Diameter",
        "x_label": "Planet"})
    assert not result.passed
    assert any("title spacing collision" in f
               for f in result.failures), result.failures
    chart = result.evidence["chart"]
    assert chart["readability"]["plot_margins_px"]["top"] < 20
    # Same claim with headroom passes.
    _chart_png(tmp_path / "chart.png", [80, 160, 320],
               color=PALETTE)
    result = _check(tmp_path, {
        "kind": "bar", "series": SERIES,
        "spec": "chart.spec.json",
        "title": "Planet diameters", "y_label": "Diameter",
        "x_label": "Planet"})
    assert result.passed, result.failures
