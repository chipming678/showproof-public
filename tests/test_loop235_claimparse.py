"""Loop-235 adversarial QA: claim parsing round 7.

Found and fixed this round:

- Inline (parse_claim/API) json equals/contains/data accepted
  non-JSON Python values: a set, bytes, tuple, Decimal, arbitrary
  object, or a dict with non-string keys loaded, could never
  equal strict-JSON evidence, and rode into claim_hash through
  json.dumps(default=str) -- a set hashed in hash-seed order (a
  different receipt identity per process, proven across
  PYTHONHASHSEED values), an object hashed its memory address,
  and {1: "a"} collided with {"1": "a"}. Non-JSON values are
  now a ClaimError naming the field and the offending type.
- Contradictory bounds that loaded: a video aspect_ratio no
  dimensions inside the width/height bounds can have (100x100
  claimed 9:16; min_width 1000 + max_height 100 claimed 9:16),
  screenshot capture dimension bounds contradicting the
  effective viewport (width 390 beside viewport_width 1280, or
  with no viewport -- the 1280x800 default -- at all; a capture
  is exactly viewport-sized), and git clean: false with
  changed_files_max: 0 (dirty means >= 1 changed). All named
  at load like the min/max pairs; the git pair is also encoded
  in claim.schema.json (the other two are cross-field numeric
  comparisons the schema notes as runtime-enforced).
- Bare-check wrap guidance only fired for a valid check type:
  a bare check with a typo'd/cased type ("File", "banana") got
  only the misplaced-field note, while the MCP fallback already
  guided every string type. Any string "type" with no "checks"
  now gets the wrap guidance; the type is judged once wrapped.

Attacked and found sound (pinned below): YAML anchors/aliases/
tags/merge keys in key, block-value, list-item, flow and
flow-key positions (incl. verbatim/unsafe tags, tag+anchor and
anchor+tag), quoted indicators staying literal, duplicate keys
in every spelling, JSON depth/precision/non-finite numbers,
include traversal/diamond/depth/count/total-bytes caps,
metadata/name/check/needle/timeout/viewport cap boundaries,
control/bidi/invisible names and metadata, misplaced fields
both directions, bounded error echoes, schema field parity,
claim_hash key-order insensitivity with int/float and NFC/NFD
spellings staying distinct (exact claim identity, round 6),
and deliberate non-rejections: diff before==after and
screenshot baseline==path load (lint warns, engine fails --
identity through symlinks/hardlinks is a runtime fact),
HEAD+contains loads (lint-owned), wide maps/lists load
(no invented caps; 16MB file / node caps bound them), and
path+data / path+text load (documented legacy, path wins).

Run: pytest tests/test_loop235_claimparse.py
"""
import json
import os
import sys
from decimal import Decimal

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof import claim as claim_mod  # noqa: E402
from showproof.claim import ClaimError, load_claim, parse_claim  # noqa: E402
from showproof.report import claim_hash  # noqa: E402

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
FILE_CHECK = {"type": "file", "path": "out.txt", "contains": "hello"}


def _claim(check):
    return {"task": "t", "checks": [check]}


def _write(tmp_path, name, text):
    path = tmp_path / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return str(path)


# ------------------------------------------- non-JSON inline values --

@pytest.mark.parametrize("value", [
    {1, 2}, frozenset([1]), b"xy", (1, 2), Decimal("1.5"),
    object(), {"a": {1, 2}}, {"a": (1,)}, [{1, 2}],
])
def test_non_json_equals_rejected(value):
    with pytest.raises(ClaimError, match="must be a JSON value"):
        parse_claim(_claim({"type": "json", "path": "a.json",
                            "key": "k", "equals": value}))


@pytest.mark.parametrize("value", [
    {1, 2}, b"xy", (1, 2), Decimal("1.5"), object(),
])
def test_non_json_contains_and_data_rejected(value):
    with pytest.raises(ClaimError, match="must be a JSON value"):
        parse_claim(_claim({"type": "json", "path": "a.json",
                            "contains": value}))
    with pytest.raises(ClaimError, match="must be a JSON value"):
        parse_claim(_claim({"type": "json", "path": "a.json",
                            "contains": ["ok", value]}))
    with pytest.raises(ClaimError, match="must be a JSON value"):
        parse_claim(_claim({"type": "json", "path": "a.json",
                            "data": value, "key": "k", "equals": 1}))


@pytest.mark.parametrize("value", [
    {1: "a"}, {(1, 2): "a"}, {True: "a"}, {None: "a"},
    {1.5: "a"}, {"a": {2: "b"}},
])
def test_non_string_object_keys_rejected(value):
    # {1: "a"} hashed identically to {"1": "a"}: a canonicalisation
    # collision between two different claims.
    with pytest.raises(ClaimError, match="object keys must be strings"):
        parse_claim(_claim({"type": "json", "path": "a.json",
                            "key": "k", "equals": value}))


def test_json_values_still_load():
    for value in (None, True, 1, 1.5, "x", [1, [2, {"a": None}]],
                  {"a": {"b": [True, False]}}, 9007199254740993,
                  -0.0, {}):
        claim = parse_claim(_claim({"type": "json", "path": "a.json",
                                    "key": "k", "equals": value}))
        assert claim.checks[0]["equals"] == value or value is None
    # path+data legacy: JSON data beside path still loads.
    parse_claim(_claim({"type": "json", "path": "a.json",
                        "data": {"x": 1}, "key": "x", "equals": 1}))


def test_claim_hash_no_longer_reachable_by_unstable_values():
    # The unstable inputs are refused before a hash exists; the
    # hash itself keeps exact-identity semantics (round 6).
    base = {"task": "t", "checks": [dict(FILE_CHECK, min_bytes=1)]}
    reordered = {"checks": [{"min_bytes": 1, "contains": "hello",
                             "path": "out.txt", "type": "file"}],
                 "task": "t"}
    assert claim_hash(base) == claim_hash(reordered)
    float_spelling = {"task": "t", "checks": [
        dict(FILE_CHECK, min_bytes=1.0)]}
    assert claim_hash(base) != claim_hash(float_spelling)
    assert claim_hash({"task": "café", "checks": []}) != \
        claim_hash({"task": "café", "checks": []})


# ------------------------------------------- contradictory bounds --

@pytest.mark.parametrize("check", [
    {"type": "video", "path": "v.mp4", "width": 100, "height": 100,
     "aspect_ratio": "9:16"},
    {"type": "video", "path": "v.mp4", "width": 100, "height": 100,
     "aspect_ratio": 0.5625},
    {"type": "video", "path": "v.mp4", "min_width": 1000,
     "max_height": 100, "aspect_ratio": "9:16"},
    {"type": "video", "path": "v.mp4", "max_width": 100,
     "min_height": 1000, "aspect_ratio": "16:9"},
    {"type": "video", "path": "v.mp4", "width": 1080,
     "min_height": 100, "max_height": 200, "aspect_ratio": "9:16"},
])
def test_video_aspect_contradicting_dims_rejected(check):
    with pytest.raises(ClaimError, match="aspect_ratio .* contradicts"):
        parse_claim(_claim(check))


@pytest.mark.parametrize("check", [
    {"type": "video", "path": "v.mp4", "width": 1080, "height": 1920,
     "aspect_ratio": "9:16"},
    # 1% runner tolerance: 1000x1770 is within 1% of 9:16.
    {"type": "video", "path": "v.mp4", "width": 1000, "height": 1770,
     "aspect_ratio": "9:16"},
    {"type": "video", "path": "v.mp4", "min_width": 900,
     "max_height": 2000, "aspect_ratio": "9:16"},
    {"type": "video", "path": "v.mp4", "max_width": 1080,
     "aspect_ratio": "9:16"},
    {"type": "video", "path": "v.mp4", "height": 1280,
     "aspect_ratio": "9:32"},
    {"type": "video", "path": "v.mp4", "aspect_ratio": "9:16"},
])
def test_video_aspect_within_bounds_loads(check):
    assert parse_claim(_claim(check)).checks


@pytest.mark.parametrize("check", [
    {"type": "screenshot", "url": "https://example.com",
     "width": 390, "viewport_width": 1280},
    {"type": "screenshot", "url": "https://example.com",
     "width": 390},  # default viewport is 1280x800
    {"type": "screenshot", "url": "https://example.com",
     "min_width": 2000},
    {"type": "screenshot", "url": "https://example.com",
     "max_height": 100},
    {"type": "screenshot", "url": "file:page.html",
     "height": 100, "viewport_height": 800},
])
def test_screenshot_capture_dims_contradicting_viewport_rejected(check):
    with pytest.raises(ClaimError, match="contradict the capture viewport"):
        parse_claim(_claim(check))


@pytest.mark.parametrize("check", [
    {"type": "screenshot", "url": "https://example.com",
     "width": 390, "viewport_width": 390},
    {"type": "screenshot", "url": "https://example.com",
     "min_width": 1280, "min_height": 800},
    {"type": "screenshot", "url": "https://example.com",
     "max_width": 1280, "max_height": 800},
    # Existing-file screenshot: no viewport, bounds are free.
    {"type": "screenshot", "path": "s.png", "width": 390},
    {"type": "screenshot", "path": "s.png", "min_width": 2000},
])
def test_screenshot_dims_consistent_load(check):
    assert parse_claim(_claim(check)).checks


def test_git_clean_false_changed_zero_rejected():
    with pytest.raises(ClaimError, match="clean: false contradicts"):
        parse_claim(_claim({"type": "git", "path": ".",
                            "clean": False, "changed_files_max": 0}))
    for check in ({"type": "git", "path": ".", "clean": False,
                   "changed_files_max": 1},
                  {"type": "git", "path": ".", "clean": True,
                   "changed_files_max": 0},
                  {"type": "git", "path": ".", "clean": False}):
        assert parse_claim(_claim(check)).checks


def test_schema_encodes_git_contradiction():
    schema = json.load(open(os.path.join(ROOT, "claim.schema.json")))
    variants = {v["properties"]["type"]["const"]: v
                for v in schema["properties"]["checks"]["items"]["oneOf"]}
    assert set(variants) == set(claim_mod.CHECK_TYPES)
    for ctype, variant in variants.items():
        assert set(variant["properties"]) == \
            claim_mod._FIELDS[ctype] | claim_mod._COMMON
        assert variant["additionalProperties"] is False
    git_allof = variants["git"]["allOf"]
    assert any(
        rule.get("then") is False
        and rule["if"]["properties"]["clean"] == {"const": False}
        and rule["if"]["properties"]["changed_files_max"]
        == {"const": 0}
        for rule in git_allof)
    # Cross-field numeric contradictions stay runtime-noted.
    assert "capture viewport" in variants["screenshot"]["description"]
    assert "aspect_ratio no dimensions" in \
        variants["video"]["description"]


# ------------------------------------------- bare-check guidance --

@pytest.mark.parametrize("data", [
    {"type": "file", "path": "a.txt"},
    {"type": "File", "path": "a.txt"},
    {"type": "banana", "path": "a.txt"},
    {"type": "banana"},
    {"type": "file", "path": "a.txt", "task": "t"},
])
def test_bare_check_wrap_guidance_any_string_type(data):
    with pytest.raises(ClaimError, match="single check, not a claim"):
        parse_claim(data)


def test_misplaced_fields_still_named():
    with pytest.raises(ClaimError, match="path is a check field"):
        parse_claim({"path": "x", "checks": [dict(FILE_CHECK)]})
    with pytest.raises(ClaimError,
                       match="include is a top-level claim field"):
        parse_claim(_claim(dict(FILE_CHECK, include=["a.json"])))
    with pytest.raises(ClaimError, match="unknown field"):
        parse_claim(_claim({"type": "image", "path": "a.png",
                            "contains": "x"}))


# ------------------------------------------- YAML constructs --

@pytest.mark.parametrize("text", [
    "&a task: t\nchecks: [{type: file, path: a}]\n",
    "*a : t\n",
    "!!str task: t\nchecks: [{type: file, path: a}]\n",
    "task: t\nchecks: &a\n  - type: file\n    path: a\n",
    "task: t\nchecks: !!seq\n  - type: file\n    path: a\n",
    "task: t\nchecks: &a [{type: file, path: a}]\n",
    "task: t\nchecks:\n  - &a\n    type: file\n    path: a\n",
    "task: t\nchecks:\n  - &a {type: file, path: a}\n",
    "task: t\nchecks: [{<<: {type: file}, path: a}]\n",
    "task: t\nchecks:\n  - type: file\n    <<: {path: a}\n",
    "task: t\nchecks: [{&a type: file, path: a}]\n",
    "task: t\nchecks: [{type: !!str file, path: a}]\n",
    "task: t\nchecks: [{type: file, path: *a}]\n",
    "task: t\nchecks: !ruby/object:Foo {}\n",
    "task: t\nchecks: !<tag:yaml.org,2002:seq> []\n",
    "--- &a\ntask: t\nchecks: [{type: file, path: a}]\n",
    "task: !!str &a t\nchecks: [{type: file, path: a}]\n",
    "task: &a !!str t\nchecks: [{type: file, path: a}]\n",
    "? task\n: t\n",
    "task: !!binary aGk=\nchecks: [{type: file, path: a}]\n",
])
def test_yaml_constructs_outside_subset_rejected(tmp_path, text):
    with pytest.raises(ClaimError):
        load_claim(_write(tmp_path, "c.yaml", text))


def test_yaml_quoted_indicators_stay_literal(tmp_path):
    claim = load_claim(_write(
        tmp_path, "c.yaml",
        "task: '&a *b !c <<'\n"
        "checks:\n  - type: file\n    path: a\n"
        "    contains: '&x evil'\n"))
    assert claim.task == "&a *b !c <<"
    assert claim.checks[0]["contains"] == "&x evil"


# ------------------------------------------- duplicates / JSON numbers --

@pytest.mark.parametrize("name,text", [
    ("c.json", '{"task":"t","task":"u","checks":'
               '[{"type":"file","path":"a"}]}'),
    ("c.json", '{"task":"t","\\u0074ask":"u","checks":'
               '[{"type":"file","path":"a"}]}'),
    ("c.json", '{"task":"t","checks":[{"type":"file",'
               '"path":"a","path":"b"}]}'),
    ("c.yaml", "task: t\ntask: u\nchecks: [{type: file, path: a}]\n"),
    ("c.yaml", 'task: t\n"task": u\nchecks: [{type: file, path: a}]\n'),
    ("c.yaml", "task: t\n'task': u\nchecks: [{type: file, path: a}]\n"),
    ("c.yaml", "task: t\nchecks: [{type: file, type: file, path: a}]\n"),
])
def test_duplicate_keys_rejected(tmp_path, name, text):
    with pytest.raises(ClaimError, match="duplicate key"):
        load_claim(_write(tmp_path, name, text))


@pytest.mark.parametrize("number", [
    "NaN", "Infinity", "-Infinity", "1e999", "1e-999",
    "1.0000000000000001", "4e-324",
])
def test_json_nonfinite_precision_numbers_rejected(tmp_path, number):
    text = ('{"task":"t","checks":[{"type":"json","path":"a.json",'
            f'"key":"k","equals":{number}}}]}}')
    with pytest.raises(ClaimError):
        load_claim(_write(tmp_path, "c.json", text))


def test_json_exact_numbers_load(tmp_path):
    for number, want in (("9007199254740993", 9007199254740993),
                         ("5e-324", 5e-324), ("1E+2", 100.0),
                         ("-0.0", -0.0)):
        text = ('{"task":"t","checks":[{"type":"json","path":"a.json",'
                f'"key":"k","equals":{number}}}]}}')
        claim = load_claim(_write(tmp_path, "c.json", text))
        assert claim.checks[0]["equals"] == want


def test_json_depth_bounded(tmp_path):
    def nested(depth):
        value = "1"
        for _ in range(depth):
            value = f"[{value}]"
        return ('{"task":"t","checks":[{"type":"json","path":"a.json",'
                f'"key":"k","equals":{value}}}]}}')
    assert load_claim(_write(tmp_path, "ok.json", nested(100))).checks
    with pytest.raises(ClaimError, match="absurdly deep"):
        load_claim(_write(tmp_path, "deep.json", nested(500)))


# ------------------------------------------- include composition --

def test_include_traversal_diamond_and_depth(tmp_path):
    _write(tmp_path, "sub/suite.json", json.dumps(
        {"task": "s", "checks": [dict(FILE_CHECK)]}))
    root = _write(tmp_path, "sub/root.json", json.dumps(
        {"task": "t", "include": ["../sub/suite.json",
                                  "./suite.json", "suite.json"],
         "checks": [{"type": "file", "path": "b.txt"}]}))
    claim = load_claim(root)
    assert len(claim.checks) == 2  # diamond merges once
    # 32 include levels load, 33 are refused.
    for n in (33, 34):
        for i in range(n):
            extra = {"include": [f"c{i + 1}.json"]} if i + 1 < n else {}
            _write(tmp_path, f"c{i}.json", json.dumps(
                {"task": "t", "checks": [dict(FILE_CHECK)], **extra}))
        if n == 33:
            assert len(load_claim(str(tmp_path / "c0.json")).checks) == 33
        else:
            with pytest.raises(ClaimError, match="deeper than 32"):
                load_claim(str(tmp_path / "c0.json"))


def test_include_count_and_byte_caps(tmp_path, monkeypatch):
    _write(tmp_path, "suite.json", json.dumps(
        {"task": "s", "checks": [dict(FILE_CHECK)]}))
    root = _write(tmp_path, "root.json", json.dumps(
        {"task": "t", "include": ["suite.json"] * 10001,
         "checks": [dict(FILE_CHECK)]}))
    with pytest.raises(ClaimError, match="over the 10000 cap"):
        load_claim(root)
    # Distinct-files and total-bytes caps, shrunk for the test.
    for i in range(4):
        _write(tmp_path, f"s{i}.json", json.dumps(
            {"task": "s", "checks": [dict(FILE_CHECK, path=f"f{i}")]}))
    root = _write(tmp_path, "root2.json", json.dumps(
        {"task": "t", "include": [f"s{i}.json" for i in range(4)],
         "checks": [dict(FILE_CHECK)]}))
    monkeypatch.setattr(claim_mod, "_MAX_INCLUDE_FILES", 3)
    with pytest.raises(ClaimError, match="claim files"):
        load_claim(root)
    monkeypatch.setattr(claim_mod, "_MAX_INCLUDE_FILES", 10000)
    monkeypatch.setattr(claim_mod, "_MAX_INCLUDE_TOTAL_BYTES", 10)
    with pytest.raises(ClaimError, match="total over"):
        load_claim(root)


def test_include_entry_controls_rejected(tmp_path):
    for entry in ("suite\u202e.json", "suite\n.json", "suite\x9b.json"):
        root = _write(tmp_path, "root.json", json.dumps(
            {"task": "t", "include": [entry],
             "checks": [dict(FILE_CHECK)]}))
        with pytest.raises(ClaimError, match="control characters"):
            load_claim(root)


# ------------------------------------------- caps / names / echoes --

def test_cap_boundaries():
    parse_claim({"task": "x" * 4096, "checks": [dict(FILE_CHECK)]})
    with pytest.raises(ClaimError, match="4096 cap"):
        parse_claim({"task": "x" * 4097, "checks": [dict(FILE_CHECK)]})
    parse_claim(_claim(dict(FILE_CHECK, name="x" * 1024)))
    with pytest.raises(ClaimError, match="1024 cap"):
        parse_claim(_claim(dict(FILE_CHECK, name="x" * 1025)))
    parse_claim({"task": "t", "checks": [dict(FILE_CHECK)] * 10000})
    with pytest.raises(ClaimError, match="10000 cap"):
        parse_claim({"task": "t", "checks": [dict(FILE_CHECK)] * 10001})
    parse_claim(_claim({"type": "command", "command": "true",
                        "timeout": 86400}))
    with pytest.raises(ClaimError, match="timeout"):
        parse_claim(_claim({"type": "command", "command": "true",
                            "timeout": 86400.1}))


@pytest.mark.parametrize("bad", [
    "evil\nVerdict: PASS", "evil\u202ePASS", "evil\x9b[2K",
    "evil\u200bname", "evil\ufeffname", "   ",
])
def test_control_bidi_invisible_names_rejected(bad):
    with pytest.raises(ClaimError, match="name"):
        parse_claim(_claim(dict(FILE_CHECK, name=bad)))
    with pytest.raises(ClaimError):
        parse_claim({"task": bad, "checks": [dict(FILE_CHECK)]})


def test_error_echoes_bounded():
    long = "x" * 200000
    cases = [
        {"task": "t", long: 1, "checks": [dict(FILE_CHECK)]},
        _claim(dict(FILE_CHECK, **{long: 1})),
        _claim({"type": long, "path": "a"}),
        _claim({"type": "command", "command": "true",
                "timeout": long}),
        _claim({"type": "video", "path": "v.mp4",
                "aspect_ratio": long}),
        _claim({"type": "git", "path": ".", "branch": long + " x"}),
    ]
    for data in cases:
        with pytest.raises(ClaimError) as excinfo:
            parse_claim(data)
        assert len(str(excinfo.value)) < 600


def test_deliberate_non_rejections_load():
    # Lint/engine-owned or documented-legacy shapes stay loadable.
    parse_claim(_claim({"type": "diff", "before": "a.png",
                        "after": "a.png", "max_mean_diff": 5}))
    parse_claim(_claim({"type": "screenshot", "path": "a.png",
                        "baseline": "a.png", "max_mean_diff": 5}))
    parse_claim(_claim({"type": "url", "url": "https://example.com",
                        "method": "HEAD", "contains": "x"}))
    parse_claim(_claim({"type": "data", "path": "d.csv",
                        "columns": [f"c{i}" for i in range(20000)]}))
    parse_claim(_claim({"type": "text", "path": "a.txt",
                        "text": "hello", "contains": "hello"}))
