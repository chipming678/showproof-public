"""Chart/data-visual proof for the image check.

A chart image that is merely not blank proves nothing about the
data it claims to show: bars can be the wrong height, in the
wrong order, or drawn from a truncated axis that exaggerates
differences. This module adds deterministic, OCR-free proof for
the simple, common case -- a vertical or horizontal bar chart:

* the claim lists the expected series inline (``series``) or
  points at a data file (``data`` CSV/JSON + label/value
  columns), so the numbers judged are the numbers claimed;
* bar lengths are measured from the decoded pixels (columns or
  rows of bar-coloured pixels, grouped into bars) and each
  bar's length ratio against the longest bar must match the
  value ratio ``(value - baseline) / (max - baseline)`` within
  ``tolerance`` -- a wrong-height or reordered bar FAILs;
* labels, title and axis labels cannot be read from pixels
  without OCR, so they are verified against the chart
  spec/source text (``spec``: a Vega-Lite/JSON spec, plotting
  script, or the SVG itself). Every series label must appear
  in the spec, and a claimed ``title``/``x_label``/``y_label``
  must appear there too. No spec, no label proof -- the
  receipt says so instead of implying it;
* a non-zero linear ``baseline`` (truncated axis) is measured
  from that baseline but recorded as a warning in the evidence
  and by lint: the bars may be internally consistent while
  still exaggerating differences visually;
* readability is part of the proof when values span orders of
  magnitude: a max/min ratio of 20x or more must declare
  ``scale`` (``linear`` or ``log``), log bars are measured by
  log ratios and must disclose the log scale in the spec,
  tiny linear bars warn unless value labels are verified, and
  explicit ``min_bar_px`` / ``min_label_px`` / ``order``
  bounds can turn legibility and sorting guidance into gates.

Colourful charts are first-class: with no ``bar_color`` and no
per-bar ``color``, every significant saturated colour cluster
is auto-detected and unioned, so a rich multi-colour palette
(or gradient bars) measures without naming each colour or
flattening the design to one plain colour. Per-bar detected
colours are recorded in the evidence. Naming colours still
works and is stricter when decoration shares the palette.

Honest limits: one series of non-negative bars, bar
colour(s) distinguishable from the background, bars separated
by gaps. Stacked/grouped/diverging charts, line and pie
charts, and gradient/pattern fills are not measured --
claiming them here fails closed (wrong bar count or colour)
rather than passing unjudged. Label legibility is estimated
from bar/slot geometry and spec font sizes, not OCR.
"""
import csv
import io
import json
import math
import os
import re
from collections import Counter

_MAX_BARS = 50
_MAX_SPEC_BYTES = 1024 * 1024
_MAX_DATA_BYTES = 4 * 1024 * 1024
_CHART_KEYS = {"kind", "series", "data", "label_column",
               "value_column", "spec", "title", "x_label",
               "y_label", "baseline", "tolerance", "orientation",
               "bar_color", "scale", "scale_label",
               "value_labels", "min_bar_px", "min_label_px",
               "order"}
_HUGE_RATIO = 20.0
_TINY_RATIO = 0.05
_TINY_BAR_PX = 16
_SERIES_KEYS = {"label", "value", "color"}
_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
_BASELINE_RE = re.compile(
    r'"(?:baseline|axis_min|y_min|x_min|domain_min)"\s*[:=]\s*'
    r'(-?\d+(?:\.\d+)?)')
_LOG_SPEC_RE = re.compile(
    r"(?i)(?:logarithmic|log[ -]?scale|"
    r"(?:scale|yscale|xscale)[\"']?\s*[:=]\s*[\"']?log\b|"
    r"set_[xy]scale\s*\(\s*[\"']log[\"'])")
_FONT_SIZE_RE = re.compile(
    r"(?i)(?:font[-_ ]?size|fontsize|label[-_ ]?size|"
    r"tick[-_ ]?label[-_ ]?size)[\"']?\s*[:=]\s*[\"']?"
    r"(\d+(?:\.\d+)?)\s*(?:px|pt)?")
_LOG_SCALE_RE = re.compile(
    r'(?i)(?:'
    r'"(?:scale|axis|y_?scale|x_?scale)"\s*:\s*'
    r'(?:\{[^}]*?"type"\s*:\s*)?"(?:log|logarithmic)"'
    r'|"(?:log_?scale|logarithmic)"\s*:\s*true'
    r'|\b(?:yscale|xscale|set_yscale|set_xscale)\s*\(\s*'
    r'["\']log(?:arithmic)?["\']'
    r'|\bscale_(?:y|x)_(?:log10|log)\b'
    r'|\blog\s+scale\b)')
_VALUE_LABEL_KEYS = (
    "value_label", "value_labels", "display_value",
    "display_values", "label_value", "annotation",
    "annotations")


def _is_number(value):
    if not isinstance(value, (int, float)) \
            or isinstance(value, bool):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        return False  # int past float range


def _nonblank(value):
    return isinstance(value, str) and bool(value.strip())


def _value_range_ratio(series):
    positives = [e["value"] for e in series if e["value"] > 0]
    if not positives:
        return None
    return max(positives) / min(positives)


def _order_error(chart, series):
    order = chart.get("order", "as-listed")
    values = [e["value"] for e in series]
    if order == "descending" and any(
            b > a for a, b in zip(values, values[1:])):
        return ("image chart order is claimed descending but "
                "the series values are not in descending order")
    if order == "ascending" and any(
            b < a for a, b in zip(values, values[1:])):
        return ("image chart order is claimed ascending but "
                "the series values are not in ascending order")
    return None


def _series_scale_error(chart, series):
    """Scale/order rules needing actual values (inline or data)."""
    scale = chart.get("scale")
    ratio = _value_range_ratio(series)
    if ratio is not None and ratio >= _HUGE_RATIO and not scale:
        return (f"image chart values span {ratio:g}x "
                f"(max/min), so scale must be declared "
                "explicitly: 'linear' (tiny bars need value "
                "labels) or 'log' (disclosed in the spec). "
                f"An undeclared scale at this range is not "
                f"readable proof")
    if scale == "log":
        baseline = chart.get("baseline")
        if baseline is None or baseline <= 0:
            return ("image chart log scale needs a positive "
                    "baseline (the axis minimum the log ratios "
                    "are measured from)")
        values = [e["value"] for e in series]
        if min(values) <= 0:
            return ("image chart log scale cannot show zero "
                    "or negative values; every value must be "
                    "positive")
        if baseline >= min(values):
            return ("image chart log baseline must be below "
                    "the smallest value, or that bar has no "
                    "visible length")
    return _order_error(chart, series)


def chart_config_error(check, allow_undeclared_scale=False):
    """Shape error for image chart config, or None.

    Shared by claim validation and the runner so both judge the
    same shapes (a raw dict bypassing claim validation must not
    pass a shape the claim layer rejects).
    """
    chart = check.get("chart")
    if chart is None:
        return None
    if not isinstance(chart, dict) or not chart:
        return ("image chart must be an object like "
                "{\"kind\": \"bar\", \"series\": "
                "[{\"label\": \"A\", \"value\": 10}, ...]}")
    unknown = sorted(set(chart) - _CHART_KEYS)
    if unknown:
        return (f"image chart has unknown key(s) "
                f"{', '.join(map(str, unknown[:5]))}; valid: "
                f"{', '.join(sorted(_CHART_KEYS))}")
    kind = chart.get("kind", "bar")
    if kind != "bar":
        return (f"image chart kind must be \"bar\" (the only "
                f"measured kind; line/pie/stacked charts are "
                f"not pixel-measured), got {kind!r}")
    orientation = chart.get("orientation", "vertical")
    if orientation not in ("vertical", "horizontal"):
        return ("image chart orientation must be \"vertical\" "
                f"or \"horizontal\", got {orientation!r}")
    scale = chart.get("scale")
    if scale is not None and scale not in ("linear", "log"):
        return ("image chart scale must be \"linear\" or "
                f"\"log\", got {scale!r}")
    order = chart.get("order", "as-listed")
    if order not in ("as-listed", "descending", "ascending"):
        return ("image chart order must be \"as-listed\", "
                "\"descending\" or \"ascending\", got "
                f"{order!r}")
    if chart.get("value_labels") is not None \
            and chart.get("value_labels") is not True:
        return ("image chart value_labels must be true when "
                "claimed (false asserts no readable values)")
    for field_name, low, high in (("min_bar_px", 1, 10000),
                                  ("min_label_px", 6, 72)):
        value = chart.get(field_name)
        if value is not None and (
                not isinstance(value, int)
                or isinstance(value, bool)
                or not low <= value <= high):
            return (f"image chart {field_name} must be an "
                    f"integer {low}-{high}, got {value!r}")
    baseline = chart.get("baseline", 0)
    if not _is_number(baseline):
        return ("image chart baseline must be a finite number, "
                f"got {baseline!r}")
    tolerance = chart.get("tolerance", 0.08)
    if not _is_number(tolerance) or not 0.01 <= tolerance <= 0.5:
        return ("image chart tolerance must be a number "
                f"0.01-0.5 (ratio points), got {tolerance!r}")
    bar_color = chart.get("bar_color")
    if bar_color is not None and not (
            isinstance(bar_color, str)
            and _COLOR_RE.match(bar_color)):
        return ("image chart bar_color must be \"#rrggbb\", "
                f"got {bar_color!r}")
    series = chart.get("series")
    data = chart.get("data")
    if series is not None and data is not None:
        return ("image chart takes series or data, not both "
                "(two sources of truth for the same bars)")
    if series is None and data is None:
        return ("image chart needs series (inline "
                "[{label, value}]) or data (CSV/JSON file with "
                "label_column/value_column): without claimed "
                "values there is nothing to measure bars "
                "against")
    if data is not None:
        if not _nonblank(data):
            return "image chart data must be a non-empty path"
        for field_name in ("label_column", "value_column"):
            if not _nonblank(chart.get(field_name)):
                return (f"image chart data needs {field_name} "
                        f"naming the column to read")
    else:
        for field_name in ("label_column", "value_column"):
            if chart.get(field_name) is not None:
                return (f"image chart {field_name} only "
                        f"applies with data, not inline series")
    if series is not None:
        error = _series_error(series)
        if error:
            return error
        values = [entry["value"] for entry in series]
        if baseline >= max(values):
            return ("image chart baseline must be below the "
                    "largest value, or every bar is clipped "
                    "away")
        scale_error = _series_scale_error(chart, series)
        if scale_error:
            # Runner only: an undeclared scale at huge range is
            # measured so the log signature is named; claim
            # validation still rejects the shape outright.
            ratio = _value_range_ratio(series)
            if not (allow_undeclared_scale
                    and ratio is not None
                    and ratio >= _HUGE_RATIO
                    and not chart.get("scale")):
                return scale_error
    for field_name in ("spec", "title", "x_label", "y_label",
                       "scale_label"):
        value = chart.get(field_name)
        if value is not None and not _nonblank(value):
            return (f"image chart {field_name} must be a "
                    f"non-empty string")
        if isinstance(value, str) and len(value) > 500:
            return f"image chart {field_name} is over 500 chars"
    if any(chart.get(f) is not None
           for f in ("title", "x_label", "y_label",
                     "scale_label")) \
            and not chart.get("spec"):
        return ("image chart title/x_label/y_label/scale_label "
                "are verified against the chart spec/source "
                "text (no OCR), so they need spec naming that "
                "file")
    if chart.get("value_labels") is True \
            and not chart.get("spec"):
        return ("image chart value_labels are verified "
                "against the chart spec/source text (no OCR), "
                "so they need spec naming that file")
    if chart.get("min_label_px") is not None \
            and not chart.get("spec"):
        return ("image chart min_label_px is verified from "
                "font sizes in the chart spec/source text "
                "(no OCR), so it needs spec naming that file")
    if scale == "log" and not chart.get("scale_label"):
        return ("image chart log scale must be disclosed: "
                "set scale_label to the words shown on the "
                "chart (for example \"Log scale\") and name "
                "spec containing them; an undisclosed log "
                "axis misleads readers")
    if scale == "log" and "log" not in \
            chart["scale_label"].lower():
        return ("image chart scale_label must name the log "
                "scale (contain \"log\"), got "
                f"{chart['scale_label']!r}")
    if scale != "log" and chart.get("scale_label") \
            and "log" in chart["scale_label"].lower():
        return ("image chart scale_label claims a log scale "
                "but scale is not \"log\"")
    return None


def _series_error(series):
    if not isinstance(series, list) \
            or not 2 <= len(series) <= _MAX_BARS:
        return (f"image chart series must be a list of "
                f"2-{_MAX_BARS} bars (one bar's ratio against "
                f"itself proves nothing)")
    labels = set()
    for entry in series:
        if not isinstance(entry, dict):
            return ("image chart series entries must be "
                    "{label, value} objects")
        unknown = sorted(set(entry) - _SERIES_KEYS)
        if unknown:
            return (f"image chart series entry has unknown "
                    f"key(s) {', '.join(map(str, unknown[:5]))}")
        label = entry.get("label")
        if not _nonblank(label) or len(label) > 200:
            return ("image chart series label must be a "
                    "non-empty string up to 200 chars")
        if label.strip().lower() in labels:
            return (f"image chart series repeats label "
                    f"{label.strip()!r}")
        labels.add(label.strip().lower())
        value = entry.get("value")
        if not _is_number(value) or value < 0:
            return (f"image chart series value for "
                    f"{label.strip()!r} must be a finite "
                    f"number >= 0 (negative/diverging bars "
                    f"are not measured), got {value!r}")
        color = entry.get("color")
        if color is not None and not (
                isinstance(color, str)
                and _COLOR_RE.match(color)):
            return (f"image chart series color for "
                    f"{label.strip()!r} must be \"#rrggbb\"")
    if max(entry["value"] for entry in series) <= 0:
        return ("image chart series values are all zero; "
                "there are no bars to measure")
    return None


def _resolve(path, base_dir):
    path = os.path.expanduser(path)
    if not os.path.isabs(path):
        path = os.path.join(base_dir, path)
    return os.path.normpath(path)


def _load_series(chart, base_dir):
    """(series, error): inline series or data-file rows."""
    if chart.get("series") is not None:
        return [dict(entry) for entry in chart["series"]], None
    path = _resolve(chart["data"], base_dir)
    if not os.path.isfile(path):
        return None, f"chart data file does not exist: {path}"
    if os.path.getsize(path) > _MAX_DATA_BYTES:
        return None, (f"chart data file is over "
                      f"{_MAX_DATA_BYTES // (1024 * 1024)}MiB: "
                      f"{path}")
    label_col = chart["label_column"]
    value_col = chart["value_column"]
    rows = None
    try:
        with open(path, "rb") as fh:
            raw = fh.read(_MAX_DATA_BYTES + 1)
        text = raw.decode("utf-8-sig")
    except (OSError, UnicodeDecodeError) as exc:
        return None, f"chart data file unreadable: {path} ({exc})"
    if path.lower().endswith(".json"):
        try:
            parsed = json.loads(text)
        except ValueError as exc:
            return None, f"chart data JSON does not parse: {exc}"
        if isinstance(parsed, dict):
            parsed = parsed.get("data") or parsed.get("rows")
        if isinstance(parsed, list):
            rows = parsed
    else:
        try:
            rows = list(csv.DictReader(io.StringIO(text)))
        except csv.Error as exc:
            return None, f"chart data CSV does not parse: {exc}"
    if not isinstance(rows, list) or not rows \
            or not all(isinstance(row, dict) for row in rows):
        return None, ("chart data must be CSV rows or a JSON "
                      "list of objects")
    series = []
    for row in rows:
        if label_col not in row or value_col not in row:
            return None, (f"chart data has no column "
                          f"{label_col!r}/{value_col!r} "
                          f"(columns: "
                          f"{', '.join(map(str, list(row)[:8]))})")
        raw_value = row[value_col]
        try:
            value = float(str(raw_value).replace(",", "")
                          .replace("$", "").strip())
        except (TypeError, ValueError):
            return None, (f"chart data value "
                          f"{raw_value!r} for "
                          f"{row[label_col]!r} is not a number")
        series.append({"label": str(row[label_col]).strip(),
                       "value": value})
    error = _series_error(series)
    if error:
        return None, error.replace("series", "data rows", 1)
    return series, None


def _hex_rgb(color):
    return tuple(int(color[i:i + 2], 16) for i in (1, 3, 5))


def _auto_bar_colors(width, height, rgba):
    """Significant saturated colour clusters, strongest first.

    Quantized clusters merged when their centres are close
    (anti-aliasing/gradient shades of one bar colour), tiny
    specks dropped, and a cluster covering most of the canvas
    treated as background when other candidates exist. This
    is what lets a colourful chart measure without the claim
    naming every bar colour.
    """
    n = width * height
    counts = Counter()
    sums = {}
    for i in range(n):
        r, g, b, a = rgba[i * 4:i * 4 + 4]
        if a < 200 or max(r, g, b) - min(r, g, b) < 40:
            continue
        key = (r // 16, g // 16, b // 16)
        counts[key] += 1
        sr, sg, sb = sums.get(key, (0, 0, 0))
        sums[key] = (sr + r, sg + g, sb + b)
    if not counts:
        return []
    floor = max(60, round(n * 0.00015))
    candidates = []
    for key, count in counts.most_common():
        if count < floor:
            continue
        if count > n * 0.45 and len(counts) > 1:
            continue  # saturated background, not bars
        sr, sg, sb = sums[key]
        centre = (sr // count, sg // count, sb // count)
        if any(sum((c - o) ** 2 for c, o in zip(centre, kept))
               <= 56 ** 2 for kept, _ in candidates):
            continue
        candidates.append((centre, count))
        if len(candidates) >= _MAX_BARS:
            break
    return [centre for centre, _ in candidates]


def _mask_for_colors(width, height, rgba, colors, tolerance):
    n = width * height
    mask = bytearray(n)
    for i in range(n):
        r, g, b, a = rgba[i * 4:i * 4 + 4]
        if a < 128:
            continue
        for tr, tg, tb in colors:
            if abs(r - tr) <= tolerance \
                    and abs(g - tg) <= tolerance \
                    and abs(b - tb) <= tolerance:
                mask[i] = 1
                break
    return bytes(mask)


def _bar_mask(width, height, rgba, colors):
    """Boolean mask (bytes) of bar-coloured pixels.

    ``colors`` is a list of (r, g, b) targets, or None to
    auto-detect every significant saturated colour cluster
    (multi-colour and gradient bars included). Anti-aliased
    edge pixels sit between bar and background, so a per-
    channel tolerance catches the bar body without swallowing
    gridlines/text of a different colour.
    """
    if colors is None:
        colors = _auto_bar_colors(width, height, rgba)
        if not colors:
            return None, None
        return _mask_for_colors(width, height, rgba, colors,
                                40), colors
    return _mask_for_colors(width, height, rgba, colors,
                            32), colors


def _measure_bars_detailed(width, height, mask, orientation):
    """Bar lengths in reading order, from the colour mask.

    Vertical bars: column profile (bar pixels per column),
    contiguous column runs are bars, length is the median
    column count in the run (a value label in bar colour
    above one column cannot inflate it). Horizontal mirrors.
    """
    if orientation == "vertical":
        profile = [0] * width
        for y in range(height):
            row = mask[y * width:(y + 1) * width]
            for x, hit in enumerate(row):
                if hit:
                    profile[x] += 1
        span = height
    else:
        profile = []
        for y in range(height):
            profile.append(sum(mask[y * width:(y + 1) * width]))
        span = width
    # Low floor so genuinely tiny bars are measured (and
    # then readability-warned) instead of vanishing;
    # run width >= 3 below still excludes axis ticks.
    floor = max(2, round(span * 0.005))
    runs = []
    start = None
    gap = 0
    for index, count in enumerate(profile):
        if count >= floor:
            if start is None:
                start = index
            gap = 0
            end = index
        elif start is not None:
            gap += 1
            if gap > 2:
                runs.append((start, end))
                start = None
                gap = 0
    if start is not None:
        runs.append((start, end))
    bars = []
    for start, end in runs:
        if end - start + 1 < 3:
            continue  # axis tick / legend swatch sliver
        counts = sorted(profile[start:end + 1])
        bars.append({
            "length_px": counts[len(counts) // 2],
            "thickness_px": end - start + 1,
            "start_px": start,
            "end_px": end,
        })
    return bars


def _spec_number(raw):
    if isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        return float(raw) if _is_number(raw) else None
    if isinstance(raw, str):
        match = re.fullmatch(
            r"\s*[$\u20ac\u00a3\u00a5]?\s*"
            r"([+-]?[0-9][0-9,_ ]*(?:\.[0-9]+)?)\s*%?\s*",
            raw)
        if match:
            try:
                return float(match.group(1).replace(",", "")
                             .replace("_", "").replace(" ", ""))
            except ValueError:
                return None
    return None


def _spec_value_label_failures(text, series):
    """Wrong printed value labels in the spec/source text.

    Bars can measure right while the number printed over each
    bar lies. Without OCR the spec is the only place those
    labels are readable: label-associated numbers there
    (``{"label": "Earth", "value_label": "999"}``,
    ``value_labels: [...]`` aligned with the series, or
    ``"Earth: 999"`` / ``"Earth (999)"`` in a plotting script)
    must agree with the claimed series values.
    """
    by_label = {entry["label"].strip().lower(): entry
                for entry in series}
    found = []  # (label, printed number)

    def walk(node):
        if isinstance(node, dict):
            label = None
            for key in ("label", "name", "category"):
                value = node.get(key)
                if isinstance(value, str) \
                        and value.strip().lower() in by_label:
                    label = by_label[value.strip().lower()][
                        "label"]
                    break
            if label is not None:
                for key in _VALUE_LABEL_KEYS + ("value",):
                    if key in node:
                        number = _spec_number(node[key])
                        if number is not None:
                            found.append((label, number))
            for key in _VALUE_LABEL_KEYS:
                value = node.get(key)
                if isinstance(value, list) \
                        and len(value) == len(series):
                    for entry, raw in zip(series, value):
                        number = _spec_number(raw)
                        if number is not None:
                            found.append((entry["label"], number))
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    try:
        walk(json.loads(text))
    except ValueError:
        pass
    for entry in series:
        label = re.escape(entry["label"].strip())
        for match in re.finditer(
                r"(?i)(?<![A-Za-z0-9])" + label +
                r"(?![A-Za-z0-9])\s*(?:[:=]|\(|,)\s*"
                r"[$\u20ac\u00a3\u00a5]?\s*"
                r"([+-]?[0-9][0-9,_ ]*(?:\.[0-9]+)?)\s*%?",
                text):
            number = _spec_number(match.group(1))
            if number is not None:
                found.append((entry["label"], number))
    failures = []
    seen = set()
    for label, number in found:
        want = by_label[label.strip().lower()]["value"]
        key = (label, number)
        if key in seen:
            continue
        seen.add(key)
        if abs(number - want) > max(1e-9, abs(want) * 1e-9):
            failures.append(
                f"chart spec value label for {label!r} reads "
                f"{number:g} but the claimed series value is "
                f"{want:g}; bars measuring right do not make "
                f"a wrong printed number true")
    return failures, len(seen)


def _spec_failures(chart, series, base_dir, image_path):
    """(evidence dict, failures, warnings) for spec text."""
    spec = chart.get("spec")
    evidence = {}
    failures, warnings = [], []
    if not spec:
        # An SVG carries its own labels as text: judge them
        # from the file itself when no separate spec is named.
        if image_path.lower().endswith(".svg"):
            spec_path = image_path
        else:
            evidence["labels_verified"] = False
            warnings.append(
                "chart labels/title not verified (no spec/"
                "source text named; pixel measurement proves "
                "bar lengths and order, not the words under "
                "them)")
            return evidence, failures, warnings
    else:
        spec_path = _resolve(spec, base_dir)
    evidence["spec"] = spec_path
    if not os.path.isfile(spec_path):
        return evidence, [f"chart spec does not exist: "
                          f"{spec_path}"], warnings
    if os.path.getsize(spec_path) > _MAX_SPEC_BYTES:
        return evidence, [f"chart spec is over "
                          f"{_MAX_SPEC_BYTES // (1024 * 1024)}"
                          f"MiB: {spec_path}"], warnings
    try:
        with open(spec_path, "rb") as fh:
            text = fh.read(_MAX_SPEC_BYTES + 1).decode(
                "utf-8", "replace")
    except OSError as exc:
        return evidence, [f"chart spec unreadable: {exc}"], \
            warnings
    folded = " ".join(text.lower().split())
    missing = [entry["label"] for entry in series
               if " ".join(entry["label"].lower().split())
               not in folded]
    evidence["labels_verified"] = not missing
    if missing:
        failures.append(
            "chart spec does not contain label(s) "
            + ", ".join(repr(m) for m in missing[:8])
            + "; the rendered labels cannot be verified "
              "against the claimed series")
    for field_name in ("title", "x_label", "y_label"):
        want = chart.get(field_name)
        if want is None:
            continue
        present = " ".join(want.lower().split()) in folded
        evidence[field_name + "_in_spec"] = present
        if not present:
            failures.append(
                f"chart spec does not contain claimed "
                f"{field_name} {want!r}")
    for field_name in ("scale_label",):
        want = chart.get(field_name)
        if want is None:
            continue
        present = " ".join(want.lower().split()) in folded
        evidence[field_name + "_in_spec"] = present
        if not present:
            failures.append(
                f"chart spec does not contain claimed "
                f"{field_name} {want!r}; the scale disclosure "
                f"is not in the chart source")
    spec_log = bool(_LOG_SPEC_RE.search(text)
                    or _LOG_SCALE_RE.search(text))
    evidence["spec_declares_log_scale"] = spec_log
    if spec_log:
        evidence["spec_log_scale"] = True
    if spec_log and chart.get("scale") != "log":
        failures.append(
            "chart spec declares a log scale but the claim "
            "does not declare scale 'log' with a scale_label; "
            "an undisclosed log axis misleads readers and "
            "linear ratios would judge it wrongly")
    if chart.get("scale") == "log" and not spec_log:
        failures.append(
            "chart claim declares a log scale but the spec "
            "does not disclose one (no log-scale wording); "
            "readers cannot tell bar lengths are logarithmic")
    if chart.get("value_labels") is True:
        missing_values = []
        for entry in series:
            value = entry["value"]
            forms = {f"{value:g}", f"{value:,.0f}",
                     f"{value:,.2f}".rstrip("0").rstrip(".")}
            if not any(form.lower() in folded
                       for form in forms):
                missing_values.append(entry["label"])
        evidence["value_labels_verified"] = not missing_values
        # Large printed values without thousands separators
        # are hard to read (139820 vs 139,820). Spec strings
        # are the only readable form without OCR; warn, do
        # not fail -- code may format dynamically.
        try:
            spec_json = json.loads(text)
        except ValueError:
            spec_json = None
        printed = []
        def _collect(node):
            if isinstance(node, dict):
                for key, value in node.items():
                    if key in _VALUE_LABEL_KEYS:
                        if isinstance(value, list):
                            printed.extend(
                                v for v in value
                                if isinstance(v, str))
                        elif isinstance(value, str):
                            printed.append(value)
                    _collect(value)
            elif isinstance(node, list):
                for value in node:
                    _collect(value)
        _collect(spec_json)
        unformatted = [s for s in printed
                       if _spec_number(s) is not None
                       and abs(_spec_number(s)) >= 10000
                       and "," not in s]
        if unformatted:
            evidence["value_labels_unformatted"] = unformatted[:8]
            warnings.append(
                "value label(s) "
                + ", ".join(unformatted[:4])
                + " print large numbers without thousands "
                "separators; format them with commas "
                "(139,820) so readers can parse magnitude")
        if missing_values:
            failures.append(
                "chart spec does not contain value label(s) "
                "for " + ", ".join(
                    repr(m) for m in missing_values[:8])
                + "; tiny bars without readable values "
                  "cannot be judged by a reader")
    if chart.get("min_label_px") is not None:
        sizes = [float(m.group(1))
                 for m in _FONT_SIZE_RE.finditer(text)]
        evidence["spec_font_sizes_px"] = sizes
        if not sizes:
            failures.append(
                "chart spec declares no font size, so "
                f"min_label_px {chart['min_label_px']} label "
                "legibility is unverified (no OCR)")
        elif min(sizes) < chart["min_label_px"]:
            failures.append(
                f"chart spec smallest font size {min(sizes):g}px "
                f"is below claimed min_label_px "
                f"{chart['min_label_px']}; labels that small "
                "are not legible at final size")
    label_failures, labels_checked = \
        _spec_value_label_failures(text, series)
    if labels_checked:
        evidence["value_labels_checked"] = labels_checked
    failures.extend(label_failures)
    declared = _BASELINE_RE.search(text)
    if declared:
        spec_baseline = float(declared.group(1))
        evidence["spec_baseline"] = spec_baseline
        if abs(spec_baseline - chart.get("baseline", 0)) > 1e-9:
            failures.append(
                f"chart spec declares axis baseline "
                f"{spec_baseline:g} but the claim measures "
                f"from {chart.get('baseline', 0):g}; bars "
                f"judged from the wrong baseline prove "
                f"nothing")
    return evidence, failures, warnings


def _bar_geometry(width, height, rgba, mask, bars, orientation):
    """Per-bar bbox + dominant colour, and the plot bbox.

    Colour is the exact most-common masked RGB inside the bar
    segment (a gradient bar reports its dominant shade), so
    evidence shows the palette actually measured per bar.
    """
    boxes, colours = [], []
    for bar in bars:
        counts = Counter()
        x0 = y0 = 10 ** 9
        x1 = y1 = -1
        if orientation == "vertical":
            xs = range(bar["start_px"], bar["end_px"] + 1)
            coords = ((x, y) for y in range(height) for x in xs)
        else:
            ys = range(bar["start_px"], bar["end_px"] + 1)
            coords = ((x, y) for y in ys for x in range(width))
        for x, y in coords:
            i = y * width + x
            if not mask[i]:
                continue
            x0, y0 = min(x0, x), min(y0, y)
            x1, y1 = max(x1, x), max(y1, y)
            counts[tuple(rgba[i * 4:i * 4 + 3])] += 1
        boxes.append([x0, y0, x1, y1])
        colours.append("#%02x%02x%02x" % counts.most_common(1)[0][0]
                       if counts else None)
    plot = [min(b[0] for b in boxes), min(b[1] for b in boxes),
            max(b[2] for b in boxes), max(b[3] for b in boxes)]
    return boxes, colours, plot


def chart_evidence(check, base_dir, image_path):
    """(evidence, failures) for an image check's chart config."""
    chart = check.get("chart") or {}
    error = chart_config_error(
        check, allow_undeclared_scale=True)
    if error:
        return {}, [error]
    series, error = _load_series(chart, base_dir)
    if error:
        return {}, [error]
    scale_error = _series_scale_error(chart, series)
    deferred_scale_error = None
    if scale_error:
        # An undeclared scale at huge range still gets its bars
        # measured (linearly) so an undisclosed log axis is
        # named from the pixels, not hidden behind the
        # declaration failure. Invalid log setups fail closed.
        ratio = _value_range_ratio(series)
        if ratio is not None and ratio >= _HUGE_RATIO \
                and not chart.get("scale"):
            deferred_scale_error = scale_error
        else:
            return {}, [scale_error]
    scale = chart.get("scale") or "linear"
    baseline = chart.get("baseline", 0)
    tolerance = chart.get("tolerance", 0.08)
    orientation = chart.get("orientation", "vertical")
    range_ratio = _value_range_ratio(series)
    values = [e["value"] for e in series]
    evidence = {
        "kind": "bar",
        "orientation": orientation,
        "scale": scale,
        "scale_declared": chart.get("scale") is not None,
        "value_range_ratio": (round(range_ratio, 4)
                              if range_ratio else None),
        "order": chart.get("order", "as-listed"),
        "sorted_descending": all(
            b <= a for a, b in zip(values, values[1:])),
        "sorted_ascending": all(
            b >= a for a, b in zip(values, values[1:])),
        "baseline": baseline,
        "tolerance": tolerance,
        "series": [{"label": e["label"], "value": e["value"]}
                   for e in series],
        "warnings": [],
    }
    failures = []
    if range_ratio is not None and range_ratio >= _HUGE_RATIO:
        evidence["scale_guidance"] = (
            "linear keeps bar lengths honestly comparable but "
            "tiny bars need value labels; disclosed log makes "
            "small values readable but compresses length "
            "differences, so every value must be labelled -- "
            "either is provable, undisclosed log is not")
    if deferred_scale_error:
        failures.append(deferred_scale_error)
    if len(series) >= 6 and not evidence["sorted_descending"] \
            and not evidence["sorted_ascending"] \
            and chart.get("order", "as-listed") == "as-listed":
        evidence["warnings"].append(
            "bars are not sorted by value; sorting descending "
            "usually reads faster unless category or time "
            "order is the point -- claim order descending/"
            "ascending when sorted")
    if scale == "linear" and baseline != 0:
        evidence["warnings"].append(
            f"truncated axis: baseline {baseline:g} is not "
            f"zero, so bar lengths exaggerate differences "
            f"between values; ratios were measured from the "
            f"baseline, but a reader sees the exaggeration")
    spec_evidence, spec_failures, spec_warnings = \
        _spec_failures(chart, series, base_dir, image_path)
    evidence.update(spec_evidence)
    evidence["warnings"].extend(spec_warnings)
    failures.extend(spec_failures)

    from .visual import decode_image_frames
    decoded = decode_image_frames(image_path, max_frames=1,
                                  max_dim=1600)
    if not decoded.get("ok") or not decoded.get("frames"):
        detail = decoded.get(
            "error", "ffmpeg missing or corrupt image")
        failures.append(
            "could not decode chart image to measure bars "
            f"({detail})")
        return evidence, failures
    width, height, rgba = decoded["frames"][0]
    evidence["measured_at"] = [width, height]
    colors = None
    if chart.get("bar_color"):
        colors = [_hex_rgb(chart["bar_color"])]
    elif any(e.get("color") for e in series):
        colors = [_hex_rgb(e["color"]) for e in series
                  if e.get("color")]
    mask, used_colors = _bar_mask(width, height, rgba, colors)
    if mask is None:
        failures.append(
            "no saturated bar colour found in the chart "
            "image; name bar_color (\"#rrggbb\") if the bars "
            "are grey/pastel, or the chart may not be a bar "
            "chart")
        return evidence, failures
    bars = _measure_bars_detailed(width, height, mask,
                                  orientation)
    visible = [e for e in series if e["value"] > baseline]
    if colors is None and len(bars) != len(visible) \
            and len(used_colors) > 1:
        # Decoration sharing the palette can pollute the union;
        # a single-colour chart must not fail for its accents.
        single_mask, _ = _bar_mask(width, height, rgba,
                                   [used_colors[0]])
        single_bars = _measure_bars_detailed(
            width, height, single_mask, orientation)
        if len(single_bars) == len(visible):
            mask, bars = single_mask, single_bars
            used_colors = used_colors[:1]
            evidence["auto_color_fallback"] = "dominant"
    evidence["bar_colors"] = ["#%02x%02x%02x" % c
                              for c in used_colors]
    evidence["auto_detected_colors"] = colors is None
    lengths = [bar["length_px"] for bar in bars]
    clipped = [e["label"] for e in series
               if e["value"] <= baseline and e["value"] > 0]
    if clipped:
        evidence["warnings"].append(
            "value(s) at or below the baseline draw no bar: "
            + ", ".join(clipped[:8]))
    evidence["bars_measured"] = len(lengths)
    evidence["bar_lengths_px"] = lengths
    evidence["bar_thickness_px"] = [
        bar["thickness_px"] for bar in bars]
    if len(lengths) != len(visible):
        failures.append(
            f"chart shows {len(lengths)} bar(s) of the "
            f"measured colour but the claimed series has "
            f"{len(visible)} visible value(s) "
            f"({', '.join(e['label'] for e in visible[:8])}); "
            f"grouped/stacked/legend-swatch charts are not "
            f"measured -- name bar_color/per-bar colors if "
            f"decoration shares the palette")
        return evidence, failures
    longest = max(lengths)
    if scale == "log":
        span = math.log(max(values)) - math.log(baseline)
    else:
        span = max(values) - baseline
    ratios = []
    for entry, length in zip(visible, lengths):
        measured = length / longest
        if scale == "log":
            expected = ((math.log(entry["value"])
                         - math.log(baseline)) / span)
        else:
            expected = (entry["value"] - baseline) / span
        ratios.append({
            "label": entry["label"],
            "value": entry["value"],
            "measured_ratio": round(measured, 4),
            "expected_ratio": round(expected, 4),
        })
        if abs(measured - expected) > tolerance:
            failures.append(
                f"chart bar {entry['label']!r} length ratio "
                f"{measured:.3f} of the longest bar, want "
                f"{expected:.3f} for value "
                f"{entry['value']:g} from baseline "
                f"{baseline:g} (tolerance {tolerance:g}); "
                f"the bar does not match the data")
    evidence["bar_ratios"] = ratios
    # Readability: tiny bars, label geometry, explicit floors.
    tiny = [r["label"] for r, length in zip(ratios, lengths)
            if length < _TINY_BAR_PX
            or r["measured_ratio"] < _TINY_RATIO]
    pitches = [b["start_px"] - a["start_px"]
               for a, b in zip(bars, bars[1:])]
    slot_px = min(pitches) if pitches else None
    longest_label = max(len(e["label"]) for e in visible)
    # Rough 7px/char at a legible 11-12px label size; this is
    # a collision warning, not OCR.
    estimated_label_px = longest_label * 7
    evidence["readability"] = {
        "smallest_bar_px": min(lengths),
        "tiny_bars": tiny,
        "value_labels_claimed":
            chart.get("value_labels") is True,
        "bar_thickness_px": evidence["bar_thickness_px"],
        "slot_px": slot_px,
        "longest_label_chars": longest_label,
        "estimated_label_width_px": estimated_label_px,
    }
    boxes, detected, plot = _bar_geometry(
        width, height, rgba, mask, bars, orientation)
    margins = {"left": plot[0], "top": plot[1],
               "right": width - 1 - plot[2],
               "bottom": height - 1 - plot[3]}
    evidence["bar_colors_detected"] = detected
    evidence["distinct_bar_colors"] = len(set(detected))
    evidence["readability"].update({
        "plot_bbox_px": plot,
        "plot_margins_px": margins,
        "bar_bboxes_px": boxes,
    })
    label_px = chart.get("min_label_px") or 12
    if chart.get("title") and margins["top"] < max(
            20, round(label_px * 1.6)):
        failures.append(
            f"chart title spacing collision: tallest bar "
            f"starts {margins['top']}px from the top edge, "
            f"leaving no room for the claimed title "
            f"{chart['title']!r} above the plot; add top "
            "padding or move the title")
    if chart.get("y_label") and margins["left"] < 28:
        failures.append(
            f"chart axis spacing collision: bars start "
            f"{margins['left']}px from the left edge, leaving "
            f"no room for the claimed y_label "
            f"{chart['y_label']!r} and tick labels; add left "
            "padding")
    if chart.get("x_label") and margins["bottom"] < 24:
        failures.append(
            f"chart axis spacing collision: bars end "
            f"{margins['bottom']}px from the bottom edge, "
            f"leaving no room for category labels and the "
            f"claimed x_label {chart['x_label']!r}; add "
            "bottom padding")
    if chart.get("value_labels") is True \
            and orientation == "vertical" \
            and margins["top"] < 16:
        evidence["warnings"].append(
            "value labels above the tallest bar have under "
            "16px headroom and may collide with the title or "
            "clip; add top padding or label inside bars")
    if min(margins.values()) < 8:
        evidence["warnings"].append(
            "plot area touches a canvas edge (margins "
            + ", ".join(f"{k} {v}px" for k, v in
                        margins.items())
            + "); titles/labels there will clip or collide")
    if chart.get("min_bar_px") is not None \
            and min(lengths) < chart["min_bar_px"]:
        failures.append(
            f"chart smallest bar is {min(lengths)}px, below "
            f"claimed min_bar_px {chart['min_bar_px']}; bars "
            "that small are not readable at final size -- "
            "use a disclosed log scale or value labels")
    if tiny and chart.get("value_labels") is not True:
        evidence["warnings"].append(
            "tiny bar(s) " + ", ".join(tiny[:8])
            + f" are under {_TINY_BAR_PX}px or "
            f"{_TINY_RATIO:g} of the longest bar; a reader "
            "cannot judge them from length alone -- add "
            "value labels (value_labels: true) or a "
            "disclosed log scale")
    if orientation == "vertical" and slot_px is not None \
            and estimated_label_px > slot_px:
        evidence["warnings"].append(
            f"longest category label (~{estimated_label_px}px "
            f"at legible size) is wider than the {slot_px}px "
            "bar slot; labels may collide or need rotation/"
            "abbreviation -- view at final size")
    if min(evidence["bar_thickness_px"]) < 8:
        evidence["warnings"].append(
            "thinnest bar is under 8px thick; bars and their "
            "labels may not read at final size")
    if failures and chart.get("scale") != "log" and baseline == 0 and len(visible) >= 3 \
            and min(e["value"] for e in visible) > 1:
        # Undisclosed log axis with no spec to read: lengths
        # fitting log10(value) while failing linear ratios is
        # the signature. Name it instead of a bare mismatch.
        log_span = math.log10(max(e["value"] for e in visible))
        log_error = max(
            abs(length / longest
                - math.log10(entry["value"]) / log_span)
            for entry, length in zip(visible, lengths))
        linear_error = max(
            abs(r["measured_ratio"] - r["expected_ratio"])
            for r in ratios)
        if log_error <= tolerance < linear_error:
            evidence["looks_log_scaled"] = True
            failures.append(
                "chart bar lengths fit a log10 scale "
                f"(max error {log_error:.3f}) far better than "
                f"the claimed linear scale (max error "
                f"{linear_error:.3f}); an undisclosed log axis "
                "distorts bar comparisons -- disclose it in "
                "the title/axis or redraw linear")
    return evidence, failures
