"""Loop-270 adversarial QA: claim parsing round 8.

Found and fixed this round:

- Secret echoes: the url/screenshot scheme errors (and the
  screenshot file: control-character error) echoed the URL
  whole, so "ftp://user:SECRET@host/?token=SECRET" printed the
  credential into CI logs in the very error rejecting it, while
  _validate_web_url masked its echoes. The generated check
  label masked userinfo but left "?token=..." riding into
  explain output and included-check names. One masking helper
  now serves every echo.
- Contradictory bounds that loaded: video has_audio: false
  with audio_codec (audio_codec fails with no audio stream,
  has_audio: false fails with one -- no video satisfies both),
  now a claim error and a claim.schema.json allOf conditional.
- Archive pattern contradictions judged by raw spelling:
  contains ["a.txt"] + not_contains ["./a.txt"] / ["A.txt"] /
  ["*.txt"], respelled duplicates, and case/normalization
  twins loaded as claims no archive can pass, although the
  runner normalizes patterns like member names and folds the
  forbidden gate. Duplicate/contradiction judging now shares
  the runner's normalization/fold; the schema description
  notes the runtime-enforced rule (like data subsets).
- Schema/runtime drift note: JSON Schema "integer" admits
  100.0, the runtime rejects the float spelling (deliberate,
  loop146). The schema and claim-format docs now say so
  instead of the editor blessing a claim the loader refuses.
  Fields touched since settle248 (archive patterns, data,
  document, badge --check, video score legs) add no other
  claim fields; badge/video legs are not claim fields.

Attacked and found sound (pinned below): duplicate keys in
every spelling (JSON \\u-escaped, YAML quoted-vs-plain, flow
maps, nested env/equals), deep nesting (JSON/YAML/inline/
cyclic/shared), unicode field names and check types
(homoglyph/fullwidth/zero-width rejected, never normalized),
type confusion per field across all 15 types (bool/int/
float/string/list/dict/null), include cycles and diamond
respellings, and YAML error echoes naming the line without
quoting secret values whole.

Run: pytest tests/test_loop270_claimparse.py
"""
import copy
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.claim import (  # noqa: E402
    CHECK_TYPES, ClaimError, _FIELDS, _generated_label, load_claim,
    parse_claim)

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SECRET = "SECRETVALUE270"


def _claim(check):
    return {"task": "t", "checks": [check]}


def _loads(check):
    parse_claim(_claim(check))


def _write(tmp_path, name, text):
    path = tmp_path / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return str(path)


# ------------------------------------------------------- secret echoes --

@pytest.mark.parametrize("check", [
    {"type": "url",
     "url": f"ftp://user:{SECRET}@host.example/x?token={SECRET}"},
    {"type": "screenshot",
     "url": f"ftp://user:{SECRET}@host.example/x?token={SECRET}"},
    {"type": "screenshot",
     "url": f"file:///tmp/x.html?token={SECRET}\x01"},
    {"type": "url",
     "url": f"https://user:{SECRET}@host.example/\x01?token={SECRET}"},
    {"type": "screenshot",
     "url": f"https://user:{SECRET}@host.example:99999/?token={SECRET}"},
])
def test_url_errors_mask_secrets(check):
    with pytest.raises(ClaimError) as excinfo:
        parse_claim(_claim(check))
    assert SECRET not in str(excinfo.value)
    assert "***" in str(excinfo.value)


@pytest.mark.parametrize("check", [
    {"type": "url",
     "url": f"https://user:{SECRET}@example.com/x?token={SECRET}&ok=1"},
    {"type": "screenshot",
     "url": f"https://example.com/x?api_key={SECRET}"},
    {"type": "command",
     "command": f"curl https://user:{SECRET}@example.com/?token={SECRET}"},
])
def test_generated_label_masks_secrets(check):
    label = _generated_label(check)
    assert SECRET not in label
    assert "***" in label


def test_yaml_errors_do_not_echo_secret_values(tmp_path):
    for name, text in [
            ("anchor.yaml",
             "checks:\n  - type: file\n    path: a\n"
             f"    contains: &x {SECRET}\n"),
            ("dup.yaml",
             f"task: {SECRET}\ntask: other\n"
             "checks: [{type: file, path: a}]\n"),
            ("tag.yaml", f"checks: !!str {SECRET}\n")]:
        with pytest.raises(ClaimError) as excinfo:
            load_claim(_write(tmp_path, name, text))
        assert SECRET not in str(excinfo.value)


# ------------------------------------------------- contradictory bounds --

@pytest.mark.parametrize("codec", ["aac", ["aac", "mp3"]])
def test_video_no_audio_with_codec_rejected(codec):
    with pytest.raises(ClaimError, match="has_audio: false contradicts"):
        parse_claim(_claim({"type": "video", "path": "v.mp4",
                            "has_audio": False, "audio_codec": codec}))


@pytest.mark.parametrize("check", [
    {"type": "video", "path": "v.mp4", "has_audio": False},
    {"type": "video", "path": "v.mp4", "has_audio": True,
     "audio_codec": "aac"},
    {"type": "video", "path": "v.mp4", "audio_codec": "aac"},
    # baseline alone is a real assertion (default max_mean_diff)
    {"type": "screenshot", "path": "a.png", "baseline": "b.png"},
    {"type": "diff", "before": "a.png", "after": "b.png",
     "same_dimensions": False},
])
def test_consistent_video_and_visual_bounds_load(check):
    _loads(check)


@pytest.mark.parametrize("contains,not_contains", [
    (["a.txt"], ["./a.txt"]),
    (["a.txt"], ["A.txt"]),
    (["dist/a.txt"], ["dist//a.txt"]),
    (["dist/\u0430.txt"], ["dist/a.txt"]),       # Cyrillic а folds
    (["a.txt\ufe0f"], ["a.txt"]),                # variation selector
    (["x.whl"], ["*.whl"]),                      # exact in forbidden glob
    (["dist/x.whl"], ["dist"]),                  # exact under forbidden dir
    (["a.txt"], ["a.txt "]),                     # stripped variant
    (["*.whl"], ["./*.WHL"]),                    # folded glob twins
    ("a.txt", "./a.txt"),                        # string spelling
])
def test_archive_required_and_forbidden_rejected(contains, not_contains):
    with pytest.raises(ClaimError, match="required by contains"):
        parse_claim(_claim({"type": "archive", "path": "a.zip",
                            "contains": contains,
                            "not_contains": not_contains}))


@pytest.mark.parametrize("field,patterns", [
    ("contains", ["a.txt", "./a.txt"]),
    ("contains", ["A.txt", "a.txt"]),
    ("contains", ["caf\u00e9.txt", "cafe\u0301.txt"]),  # NFC/NFD twins
    ("not_contains", ["*.env", "./*.env"]),
    ("not_contains", ["*.env", "*.ENV"]),
])
def test_archive_respelled_duplicates_rejected(field, patterns):
    with pytest.raises(ClaimError, match="duplicate member patterns"):
        parse_claim(_claim({"type": "archive", "path": "a.zip",
                            field: patterns}))


@pytest.mark.parametrize("check", [
    # folded contains globs are different exact-spelling gates
    {"type": "archive", "path": "a.zip",
     "contains": ["*.WHL", "*.whl"]},
    {"type": "archive", "path": "a.zip", "contains": ["dist/*.whl"],
     "not_contains": ["*.env", "*.pem"]},
    {"type": "archive", "path": "a.zip", "contains": ["a.txt"],
     "not_contains": ["b.txt"]},
    {"type": "archive", "path": "a.zip",
     "not_contains": ["*.env", "*.pem"]},
])
def test_archive_consistent_patterns_load(check):
    _loads(check)


def test_schema_encodes_video_contradiction_and_notes():
    with open(os.path.join(ROOT, "claim.schema.json")) as fh:
        schema = json.load(fh)
    branches = {b["properties"]["type"]["const"]: b
                for b in schema["properties"]["checks"]["items"]["oneOf"]}
    video_allof = branches["video"].get("allOf", [])
    assert any(
        rule.get("if", {}).get("properties", {})
        .get("has_audio", {}).get("const") is False
        and "audio_codec" in rule.get("if", {}).get("required", [])
        for rule in video_allof), video_allof
    assert "normalization and case/lookalike folding" \
        in branches["archive"]["description"]
    assert "100.0" in schema["description"]


def test_integral_float_spelling_rejected():
    # Deliberate (loop146); schema/docs now note the drift class.
    with pytest.raises(ClaimError):
        parse_claim(_claim({"type": "image", "path": "i.png",
                            "width": 100.0}))


# ------------------------------------------------------- duplicate keys --

@pytest.mark.parametrize("name,text", [
    ("a.json", '{"task":"t","\\u0074ask":"u",'
               '"checks":[{"type":"file","path":"a"}]}'),
    ("b.json", '{"checks":[{"type":"file","path":"a","path":"b"}]}'),
    ("c.json", '{"checks":[{"type":"command","command":"true",'
               '"env":{"A":"1","A":"2"}}]}'),
    ("d.json", '{"checks":[{"type":"json","path":"a.json","key":"k",'
               '"equals":{"x":1,"x":2}}]}'),
    ("e.yaml", 'task: t\n"task": u\nchecks:\n  - type: file\n    path: a\n'),
    ("f.yaml", "{task: t, task: u, checks: [{type: file, path: a}]}\n"),
    ("g.yaml", "checks:\n  - {type: file, path: a, path: b}\n"),
    ("h.yaml", 'checks:\n  - type: command\n    command: "true"\n'
               '    env:\n      A: "1"\n      A: "2"\n'),
    ("i.txt", '{"task":"t","task":"u",'
              '"checks":[{"type":"file","path":"a"}]}'),
])
def test_duplicate_keys_every_spelling(tmp_path, name, text):
    with pytest.raises(ClaimError, match="duplicate key"):
        load_claim(_write(tmp_path, name, text))


# ------------------------------------------------------------ deep/huge --

def test_deep_nesting_bounded_cleanly(tmp_path):
    deep_json = ('{"checks":[{"type":"json","path":"a.json","key":"k",'
                 '"equals":' + "[" * 400 + "]" * 400 + "}]}")
    with pytest.raises(ClaimError, match="absurdly deep"):
        load_claim(_write(tmp_path, "deep.json", deep_json))
    with pytest.raises(ClaimError, match="absurdly deep"):
        load_claim(_write(tmp_path, "deep2.json",
                          "[" * 5000 + "]" * 5000))
    with pytest.raises(ClaimError, match="absurdly deep"):
        load_claim(_write(
            tmp_path, "deep.yaml",
            "checks: [{type: json, path: a.json, key: k, equals: "
            + "[" * 250 + "]" * 250 + "}]\n"))
    value, cursor = [], None
    cursor = value
    for _ in range(400):
        nxt = []
        cursor.append(nxt)
        cursor = nxt
    with pytest.raises(ClaimError, match="absurdly deep"):
        parse_claim(_claim({"type": "json", "path": "a", "key": "k",
                            "equals": value}))
    cyclic = []
    cyclic.append(cyclic)
    with pytest.raises(ClaimError, match="cyclic"):
        parse_claim(_claim({"type": "json", "path": "a", "key": "k",
                            "equals": cyclic}))
    shared = {"x": [1, 2]}  # shared-but-acyclic stays legal
    _loads({"type": "json", "path": "a", "key": "k",
            "equals": {"a": shared, "b": shared}})


# ------------------------------------------------------ unicode spellings --

@pytest.mark.parametrize("data", [
    {"t\u0430sk": "t", "checks": [{"type": "file", "path": "a"}]},
    {"\uff54\uff41\uff53\uff4b": "t",
     "checks": [{"type": "file", "path": "a"}]},
    {"task": "t", "checks": [{"ty\u200bpe": "file", "path": "a"}]},
    {"task": "t", "checks": [{"type": "fil\u0435", "path": "a"}]},
    {"task": "t", "checks": [{"type": "\U0001f4c1", "path": "a"}]},
    {1: "x", "checks": [{"type": "file", "path": "a"}]},
    {"task": "t", "checks": [{"type": "file", "path": "a", True: "x"}]},
])
def test_unicode_field_names_rejected_never_normalized(data):
    with pytest.raises(ClaimError):
        parse_claim(data)


def test_homoglyph_suggestion_names_intent():
    with pytest.raises(ClaimError, match="did you mean 'task'"):
        parse_claim({"t\u0430sk": "t",
                     "checks": [{"type": "file", "path": "a"}]})


# --------------------------------------------------------- include cycles --

def test_include_cycle_and_diamond_spellings(tmp_path):
    _write(tmp_path, "suite.json",
           '{"checks":[{"type":"file","path":"s.txt","contains":"x"}]}')
    (tmp_path / "sub").mkdir()
    root = _write(tmp_path, "root.json", json.dumps({
        "task": "t",
        "include": ["suite.json", "./suite.json", "sub/../suite.json"],
        "checks": [{"type": "file", "path": "a"}]}))
    claim = load_claim(root)
    assert len(claim.checks) == 2  # diamond merges once, any spelling
    self_path = _write(tmp_path, "self.json", json.dumps({
        "include": ["./self.json"],
        "checks": [{"type": "file", "path": "a"}]}))
    with pytest.raises(ClaimError, match="include cycle"):
        load_claim(self_path)
    for entry in ("~/suite.json", "https://example.com/suite.json",
                  "file:suite.json", " suite.json "):
        path = _write(tmp_path, "root2.json", json.dumps({
            "include": [entry],
            "checks": [{"type": "file", "path": "a"}]}))
        with pytest.raises(ClaimError, match="not found"):
            load_claim(path)


# -------------------------------------------------------- type confusion --

_BASE = {
    "file": {"type": "file", "path": "a.txt", "contains": "hello"},
    "command": {"type": "command", "command": "pytest"},
    "git": {"type": "git", "path": "."},
    "image": {"type": "image", "path": "a.png"},
    "screenshot": {"type": "screenshot", "path": "a.png",
                   "baseline": "b.png"},
    "video": {"type": "video", "path": "v.mp4"},
    "video-score": {"type": "video-score", "path": "v.mp4",
                    "min_score": 50.0},
    "diff": {"type": "diff", "before": "a.png", "after": "b.png",
             "max_mean_diff": 2.0},
    "audio": {"type": "audio", "path": "a.wav"},
    "url": {"type": "url", "url": "https://example.com"},
    "json": {"type": "json", "path": "a.json", "key": "k"},
    "text": {"type": "text", "path": "a.txt"},
    "document": {"type": "document", "path": "a.pdf"},
    "data": {"type": "data", "path": "d.csv"},
    "archive": {"type": "archive", "path": "a.zip"},
}
_GOOD = {
    "path": "x.bin", "exists": True, "min_bytes": 1, "max_bytes": 10,
    "contains": "hello", "not_contains": "evil", "sha256": "a" * 64,
    "max_age_seconds": 60.0, "command": "pytest", "cwd": ".",
    "timeout": 5.0, "expect_exit": 0, "stdout_contains": "ok",
    "stderr_contains": "ok", "stdout_not_contains": "bad",
    "stderr_not_contains": "bad", "env": {"A": "1"},
    "min_tests_passed": 1, "max_tests_skipped": 0,
    "expect_runner": "unittest", "clean": True, "test_guard": True,
    "branch": "main", "contains_commit": "abc123",
    "changed_files_max": 0, "width": 100, "height": 100,
    "min_width": 10, "min_height": 10, "max_width": 200,
    "max_height": 200, "not_blank": True, "min_stdev": 5.0,
    "no_edge_clipping": True, "safe_margin_px": 16,
    "min_contrast_ratio": 4.5, "min_color_diversity": 4.0,
    "max_blank_region_ratio": 0.9, "max_empty_band_ratio": 0.2,
    "min_palette_hues": 2.5, "min_palette_harmony": 0.4,
    "min_subject_coverage": 0.03, "min_composition_balance": 0.6,
    "min_hierarchy_layers": 4, "min_gradient_texture": 0.02,
    "max_empty_top_ratio": 0.2, "max_empty_bottom_ratio": 0.15,
    "max_empty_left_ratio": 0.2, "max_empty_right_ratio": 0.2,
    "max_interior_empty_region_ratio": 0.12,
    "no_label_collisions": True, "no_subtitle_intrusion": True,
    "url": "https://example.com", "viewport_width": 1280,
    "viewport_height": 800, "wait_ms": 100,
    "chromium_path": "chromium", "expect_status": 200,
    "baseline": "b.png", "max_mean_diff": 2.0,
    "max_changed_fraction": 0.1, "min_duration": 1.0,
    "max_duration": 60.0, "has_audio": True, "frame_at": 1.0,
    "not_static": True, "aspect_ratio": "9:16", "min_fps": 24.0,
    "max_fps": 60.0, "video_codec": "h264", "audio_codec": "aac",
    "min_score": 50.0, "captions_burned": True, "profile": "speech",
    "audio_stream": 0, "before": "a.png", "after": "b.png",
    "min_mean_diff": 1.0, "min_changed_fraction": 0.1,
    "same_dimensions": True, "not_silent": True, "min_lufs": -20.0,
    "max_lufs": -10.0, "channels": 2, "sample_rate": 48000,
    "max_true_peak_db": -1.0, "max_dc_offset": 0.01,
    "max_clipped_ratio": 0.01, "max_events_per_second": 2.0,
    "min_silence_ratio": 0.1, "max_silence_ratio": 0.9,
    "max_end_spike_db": 3.0, "max_tail_slope_db_per_second": 1.0,
    "min_motion_correlation": 0.5, "headers": {"X-A": "1"},
    "method": "GET", "follow_redirects": True,
    "expect_headers": {"X-A": "1"}, "not_expect_headers": ["X-B"],
    "headers_from_env": {"Authorization": "API_TOKEN"},
    "json_assertions": [{"path": "user.name", "equals": "Ada"}],
    "citations": {"min": 1, "quotes": [
        {"url": "https://example.org/p", "quote": "exact text"}]},
    "consistent_values": [{"label": "Price",
                           "files": ["README.md"], "value": 1000}],
    "table_data": [{"data": "data/planets.csv", "decimals": 1}],
    "chart": {"kind": "bar", "series": [
        {"label": "A", "value": 1},
        {"label": "B", "value": 2}]},
    "data": {"x": 1}, "key": "k", "equals": 1, "text": "hello",
    "regex": "hello", "min_length": 1, "min_pages": 1,
    "max_rows": 10, "query": "select id from t", "params": [1],
    "max_pages": 10, "pages": 3, "format": "csv", "min_rows": 1,
    "columns": ["id"], "no_nulls_in": ["id"],
    "column_types": {"id": "int"}, "min_members": 1,
    "sections": ["Summary"], "title": "Report",
    "require_title": True, "min_words": 10,
    "no_placeholders": True,
    "allow_placeholders_in_code": True, "min_tables": 1,
    "tables_non_empty": True,
    "viewports": [{"name": "desktop", "width": 1280, "height": 800},
                  {"name": "mobile", "width": 390, "height": 844}],
    "require_text": ["Pricing"], "no_console_errors": True,
    "no_horizontal_overflow": True, "no_clipped_elements": True,
    "no_overlap": True,
    "max_members": 10, "max_total_bytes": 1000, "name": "check one",
}
# Documented multi-shape fields: the only wrong-type spellings
# that may load, per field. Everything else must be a ClaimError.
_ACCEPTS = {}
for _ctype in CHECK_TYPES:
    for _field in ("contains", "not_contains", "stdout_contains",
                   "stderr_contains", "stdout_not_contains",
                   "stderr_not_contains"):
        _ACCEPTS[(_ctype, _field)] = {"list"}
_ACCEPTS.update({
    ("command", "command"): {"list"},
    ("video", "aspect_ratio"): {"int", "float", "float-int"},
    ("video", "video_codec"): {"list"},
    ("video", "audio_codec"): {"list"},
    ("audio", "audio_codec"): {"list"},
    # json free-form values: any JSON value is the point
    ("json", "contains"): {"bool", "int", "float", "float-int",
                           "list", "dict"},
    ("json", "data"): {"bool", "int", "float", "float-int",
                       "str", "list"},
    ("json", "equals"): {"bool", "float", "float-int", "str",
                         "list", "dict", "none"},
    ("data", "equals"): {"bool", "float", "float-int", "str",
                         "list", "dict", "none"},
    # citations: true is the short form (false rejects)
    ("text", "citations"): {"bool"},
    ("document", "citations"): {"bool"},
})
_BAD = [("bool", True), ("int", 7), ("float", 1.5),
        ("float-int", 7.0), ("str", "zzz"), ("list", ["zzz"]),
        ("dict", {"z": 1}), ("none", None)]


def _good(ctype, field):
    if field == "format":
        return "zip" if ctype == "archive" else "csv"
    if field == "path" and ctype == "screenshot":
        return "shot.png"
    if field == "contains" and ctype == "archive":
        return "dist/*.whl"
    if field == "not_contains" and ctype == "archive":
        return "*.env"
    return copy.deepcopy(_GOOD[field])


def test_type_confusion_per_field():
    problems = []
    for ctype in CHECK_TYPES:
        for field in sorted(_FIELDS[ctype] | {"name"}):
            base = dict(_BASE[ctype])
            if ctype == "data" and field in (
                    "query", "params", "equals", "max_rows"):
                base = {"type": "data", "path": "d.db",
                        "format": "sqlite",
                        "query": "select id from t"}
            if field == "allow_placeholders_in_code":
                # Only meaningful beside the placeholder gate.
                base = dict(base, no_placeholders=True)
            if ctype == "command" and field == "expect_runner":
                # Only meaningful beside test-count bounds.
                base = dict(base, min_tests_passed=1)
            if ctype == "screenshot" and field in (
                    "url", "viewport_width", "viewport_height",
                    "wait_ms", "timeout", "chromium_path",
                    "expect_status", "viewports", "require_text",
                    "no_console_errors", "no_horizontal_overflow",
                    "no_clipped_elements", "no_overlap"):
                base = {"type": "screenshot",
                        "url": "https://example.com",
                        "baseline": "b.png"}
            good = _good(ctype, field)
            check = dict(base, **{field: good})
            try:
                parse_claim(_claim(check))
            except ClaimError as exc:
                problems.append(f"good rejected {ctype}.{field}: {exc}")
                continue
            for label, value in _BAD:
                if type(value) is type(good):
                    continue
                if isinstance(good, (int, float)) \
                        and not isinstance(good, bool) \
                        and label in ("int", "float"):
                    continue  # number fields take both spellings
                check = dict(base, **{field: copy.deepcopy(value)})
                try:
                    parse_claim(_claim(check))
                except ClaimError:
                    if label in _ACCEPTS.get((ctype, field), set()):
                        problems.append(
                            f"{ctype}.{field} now rejects {label}")
                else:
                    if label not in _ACCEPTS.get((ctype, field), set()):
                        problems.append(
                            f"{ctype}.{field} accepts {label}")
    assert not problems, problems
