"""Loop-76 tests: forbidden-combo rules in claim.schema.json.

The runtime (claim.py) rejects field combinations that assert
nothing or contradict themselves: file/json exists:false paired
with content assertions, diff trivial max bounds alone, video-score
profile sfx + captions_burned, screenshot expect_status on a file:
url, framing headers, include:null standing in for checks. Those
are now encoded in the schema as allOf if/then conditionals (or
patterns), and this file probes BOTH directions -- an over-strict
schema rejecting a runtime-valid claim is as much a bug as an
under-strict one blessing a claim the runtime refuses.

Rules standard JSON Schema (draft 2020-12) cannot express stay
runtime-enforced and are documented in schema descriptions instead
of faked: cross-field numeric comparisons (the min <= max pairs)
and data column-subset rules (plus case-insensitive duplicate
header names). Those cases are pinned below as known schema gaps:
runtime rejects, schema accepts, description names the rule.

jsonschema is not a dependency, so a small evaluator covers exactly
the constructs claim.schema.json uses; an unknown construct raises
instead of silently passing, so schema growth forces evaluator
growth. Plain-assert test_* functions; run with pytest or directly:
    python3 tests/test_loop76_schema.py
"""
import json
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.claim import ClaimError, parse_claim  # noqa: E402

ROOT = os.path.join(os.path.dirname(__file__), "..")


def _schema():
    with open(os.path.join(ROOT, "claim.schema.json"),
              encoding="utf-8") as fh:
        return json.load(fh)


def _branches():
    items = _schema()["properties"]["checks"]["items"]["oneOf"]
    return {b["properties"]["type"]["const"]: b for b in items}


# ------------------------------------------------- mini schema evaluator --

_KNOWN = {
    "$schema", "$id", "title", "description", "format", "type",
    "properties", "required", "additionalProperties", "items",
    "prefixItems", "anyOf", "oneOf", "allOf", "not", "if", "then",
    "else", "const", "enum", "pattern", "minimum", "maximum",
    "exclusiveMinimum", "exclusiveMaximum", "minLength", "maxLength",
    "minItems",
    "maxItems", "uniqueItems", "minProperties", "maxProperties",
    "propertyNames",
}


def _json_equal(a, b):
    # JSON semantics: 1 is not true, but 255 is 255.0.
    if isinstance(a, bool) or isinstance(b, bool):
        return type(a) is type(b) and a == b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return a == b
    if type(a) is not type(b):
        return False
    if isinstance(a, dict):
        return a.keys() == b.keys() and all(
            _json_equal(a[k], b[k]) for k in a)
    if isinstance(a, list):
        return len(a) == len(b) and all(
            _json_equal(x, y) for x, y in zip(a, b))
    return a == b


def _type_ok(kind, value):
    if kind == "object":
        return isinstance(value, dict)
    if kind == "array":
        return isinstance(value, list)
    if kind == "string":
        return isinstance(value, str)
    if kind == "boolean":
        return isinstance(value, bool)
    if kind == "null":
        return value is None
    if kind == "integer":
        return isinstance(value, int) and not isinstance(value, bool) \
            or (isinstance(value, float) and value.is_integer())
    if kind == "number":
        return isinstance(value, (int, float)) \
            and not isinstance(value, bool)
    raise AssertionError(f"evaluator: unknown type {kind!r}")


def schema_ok(schema, value):
    """True iff value validates against schema (subset above)."""
    unknown = set(schema) - _KNOWN
    assert not unknown, f"evaluator: unhandled keywords {unknown}"
    if "const" in schema and not _json_equal(value, schema["const"]):
        return False
    if "enum" in schema and not any(
            _json_equal(value, option) for option in schema["enum"]):
        return False
    if "type" in schema:
        kinds = schema["type"]
        kinds = kinds if isinstance(kinds, list) else [kinds]
        if not any(_type_ok(kind, value) for kind in kinds):
            return False
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if "minimum" in schema and value < schema["minimum"]:
            return False
        if "maximum" in schema and value > schema["maximum"]:
            return False
        if "exclusiveMinimum" in schema \
                and value <= schema["exclusiveMinimum"]:
            return False
        if "exclusiveMaximum" in schema \
                and value >= schema["exclusiveMaximum"]:
            return False
    if isinstance(value, str):
        if "minLength" in schema and len(value) < schema["minLength"]:
            return False
        if "maxLength" in schema and len(value) > schema["maxLength"]:
            return False
        if "pattern" in schema \
                and not re.search(schema["pattern"], value):
            return False
    if isinstance(value, list):
        if "minItems" in schema and len(value) < schema["minItems"]:
            return False
        if "maxItems" in schema and len(value) > schema["maxItems"]:
            return False
        if schema.get("uniqueItems"):
            # JSON equality, not dumps equality: 200 and 200.0 are
            # the same JSON number (dumps spells them apart), while
            # 1 and true stay distinct (_json_equal guards bool).
            for i, item in enumerate(value):
                if any(_json_equal(item, other)
                       for other in value[:i]):
                    return False
        prefix = schema.get("prefixItems") or []
        for sub, item in zip(prefix, value):
            if not schema_ok(sub, item):
                return False
        if "items" in schema:
            for item in value[len(prefix):]:
                if not schema_ok(schema["items"], item):
                    return False
    if isinstance(value, dict):
        if "minProperties" in schema \
                and len(value) < schema["minProperties"]:
            return False
        if "maxProperties" in schema \
                and len(value) > schema["maxProperties"]:
            return False
        for field_name in schema.get("required") or []:
            if field_name not in value:
                return False
        properties = schema.get("properties") or {}
        for field_name, sub in properties.items():
            if field_name in value \
                    and not schema_ok(sub, value[field_name]):
                return False
        if "propertyNames" in schema:
            for field_name in value:
                if not schema_ok(schema["propertyNames"], field_name):
                    return False
        additional = schema.get("additionalProperties")
        if additional is not None:
            for field_name, item in value.items():
                if field_name in properties:
                    continue
                if additional is False:
                    return False
                if not schema_ok(additional, item):
                    return False
    if "anyOf" in schema and not any(
            schema_ok(sub, value) for sub in schema["anyOf"]):
        return False
    if "oneOf" in schema and sum(
            schema_ok(sub, value) for sub in schema["oneOf"]) != 1:
        return False
    if "allOf" in schema and not all(
            schema_ok(sub, value) for sub in schema["allOf"]):
        return False
    if "not" in schema and schema_ok(schema["not"], value):
        return False
    if "if" in schema:
        if schema_ok(schema["if"], value):
            if "then" in schema \
                    and not schema_ok(schema["then"], value):
                return False
        elif "else" in schema \
                and not schema_ok(schema["else"], value):
            return False
    return True


def _runtime_ok(claim):
    try:
        parse_claim(claim)
    except ClaimError:
        return False
    return True


def _probe(cases):
    """cases: (name, claim, want) with want the verdict BOTH the
    runtime and the schema must give."""
    schema = _schema()
    mismatches = []
    for name, claim, want in cases:
        runtime, editor = _runtime_ok(claim), schema_ok(schema, claim)
        if runtime != want or editor != want:
            mismatches.append(
                (name, f"want={want}", f"runtime={runtime}",
                 f"schema={editor}"))
    assert not mismatches, mismatches


def _claim(check, **top):
    return {"task": "t", "checks": [check], **top}


# ------------------------------------------------------- encoded combos --

def test_file_exists_false_combos():
    base = {"type": "file", "path": "a.txt", "exists": False}
    cases = [("exists:false alone", _claim(base), True),
             # a claim-level freshness limit is composition, not a
             # per-check assertion on the absent file
             ("exists:false + claim max_age",
              _claim(base, max_age_seconds=60), True)]
    for field_name, value in (
            ("min_bytes", 0), ("max_bytes", 10),
            ("sha256", "a" * 64), ("contains", "hello"),
            ("not_contains", "hello"), ("max_age_seconds", 60)):
        cases.append((f"exists:false + {field_name}",
                      _claim({**base, field_name: value}), False))
        cases.append((f"exists:true + {field_name}",
                      _claim({**base, "exists": True,
                              field_name: value}), True))
        cases.append((f"no exists + {field_name}",
                      _claim({"type": "file", "path": "a.txt",
                              field_name: value}), True))
    _probe(cases)


def test_json_exists_false_combos():
    base = {"type": "json", "path": "a.json", "key": "status",
            "exists": False}
    _probe([
        ("exists:false alone", _claim(base), True),
        # not_contains is a raw-text gate over the file, which
        # exists even when the key does not
        ("exists:false + not_contains",
         _claim({**base, "not_contains": "REPLACE_ME"}), True),
        ("exists:false + max_age",
         _claim({**base, "max_age_seconds": 60}), True),
        ("exists:false + equals",
         _claim({**base, "equals": "ok"}), False),
        # equals: null is a real assertion, not an absent field
        ("exists:false + equals null",
         _claim({**base, "equals": None}), False),
        ("exists:false + contains",
         _claim({**base, "contains": "ok"}), False),
        ("exists:true + equals",
         _claim({**base, "exists": True, "equals": "ok"}), True),
        ("exists:true + contains",
         _claim({**base, "exists": True, "contains": "ok"}), True),
        ("equals without exists",
         _claim({"type": "json", "path": "a.json", "key": "status",
                 "equals": None}), True),
        # path+data: inline data is ignored legacy, not an error,
        # when a real path carries the evidence
        ("path + inline data",
         _claim({"type": "json", "path": "a.json",
                 "data": {"status": "ok"}}), True),
    ])


def test_diff_trivial_max_combos():
    base = {"type": "diff", "before": "a.png", "after": "b.png"}
    _probe([
        ("no bounds", _claim(base), True),
        ("same_dimensions alone",
         _claim({**base, "same_dimensions": True}), True),
        ("real max mean", _claim({**base, "max_mean_diff": 10}), True),
        ("real max fraction",
         _claim({**base, "max_changed_fraction": 0.1}), True),
        ("max_mean_diff 255 alone",
         _claim({**base, "max_mean_diff": 255}), False),
        ("max_changed_fraction 1 alone",
         _claim({**base, "max_changed_fraction": 1}), False),
        # the two trivial bounds must not rescue each other
        ("both trivial",
         _claim({**base, "max_mean_diff": 255,
                 "max_changed_fraction": 1}), False),
        # documented prove-a-change / real-bound rescues
        ("255 + positive min_mean_diff",
         _claim({**base, "max_mean_diff": 255,
                 "min_mean_diff": 1}), True),
        ("255 + positive min_changed_fraction",
         _claim({**base, "max_mean_diff": 255,
                 "min_changed_fraction": 0.1}), True),
        ("1 + positive min_mean_diff",
         _claim({**base, "max_changed_fraction": 1,
                 "min_mean_diff": 1}), True),
        ("255 + real fraction bound",
         _claim({**base, "max_mean_diff": 255,
                 "max_changed_fraction": 0.5}), True),
        ("1 + real mean bound",
         _claim({**base, "max_changed_fraction": 1,
                 "max_mean_diff": 10}), True),
        ("255 + same_dimensions false",
         _claim({**base, "max_mean_diff": 255,
                 "same_dimensions": False}), True),
        ("both trivial + same_dimensions",
         _claim({**base, "max_mean_diff": 255,
                 "max_changed_fraction": 1,
                 "same_dimensions": True}), True),
        # a trivial min rescues nothing: min 0 is itself rejected
        ("255 + min_mean_diff 0",
         _claim({**base, "max_mean_diff": 255,
                 "min_mean_diff": 0}), False),
    ])


def test_video_score_sfx_captions_combo():
    base = {"type": "video-score", "path": "v.mp4", "min_score": 80}
    _probe([
        ("sfx + captions_burned true",
         _claim({**base, "profile": "sfx",
                 "captions_burned": True}), False),
        ("sfx + captions_burned false",
         _claim({**base, "profile": "sfx",
                 "captions_burned": False}), True),
        ("sfx alone", _claim({**base, "profile": "sfx"}), True),
        ("speech + captions_burned true",
         _claim({**base, "profile": "speech",
                 "captions_burned": True}), True),
        ("default profile + captions_burned true",
         _claim({**base, "captions_burned": True}), True),
    ])


def test_screenshot_expect_status_url_combo():
    _probe([
        ("expect_status + file url",
         _claim({"type": "screenshot", "url": "file:///a.html",
                 "expect_status": 200}), False),
        ("expect_status + FILE url",
         _claim({"type": "screenshot", "url": "FILE:a.html",
                 "expect_status": 200}), False),
        ("expect_status + https url",
         _claim({"type": "screenshot",
                 "url": "https://example.com",
                 "expect_status": 200}), True),
        ("expect_status + path only",
         _claim({"type": "screenshot", "path": "a.png",
                 "expect_status": 200}), False),
        ("file url without expect_status",
         _claim({"type": "screenshot", "url": "file:///a.html"}),
         True),
        ("path + https url + expect_status",
         _claim({"type": "screenshot", "path": "a.png",
                 "url": "https://example.com",
                 "expect_status": 404}), True),
    ])


def test_url_framing_headers_and_top_level_include():
    base = {"type": "url", "url": "https://example.com"}
    _probe([
        ("Content-Length header",
         _claim({**base, "headers": {"Content-Length": "3"}}), False),
        ("transfer-encoding header",
         _claim({**base, "headers": {"transfer-encoding": "chunked"}}),
         False),
        ("ordinary header",
         _claim({**base, "headers": {"X-Trace": "1"}}), True),
        # names merely containing the framing words are fine
        ("X-Content-Length header",
         _claim({**base, "headers": {"X-Content-Length": "3"}}), True),
        ("include null, no checks",
         {"task": "t", "include": None}, False),
        # null include is rejected outright: it silently drops
        # the included checks it appears to declare
        ("include null + checks",
         {"task": "t", "include": None,
          "checks": [{"type": "file", "path": "a.txt"}]}, False),
        ("empty checks, no include",
         {"task": "t", "checks": []}, False),
        ("no checks, no include", {"task": "t"}, False),
    ])
    # include with a real path: schema-valid; runtime needs a file
    # (parse_claim refuses include by design), so probe schema only.
    schema = _schema()
    assert schema_ok(schema, {"task": "t", "include": "base.json"})
    assert schema_ok(schema, {"task": "t", "include": ["base.json"],
                              "checks": []})
    assert not schema_ok(schema, {"task": "t", "include": [],
                                  "checks": []})


def test_dimension_or_page_window_rules_runtime_only():
    # Loop196: the runtime now rejects contradictory dimension
    # bounds and pages outside their window at load, like every
    # other min/max pair. JSON Schema cannot compare two
    # instance numbers, so the schema still accepts them and
    # the branch descriptions document the gap (see
    # _MIN_MAX_PAIRS below).
    schema = _schema()
    for name, check in (
            ("image min_width > max_width",
             {"type": "image", "path": "a.png",
              "min_width": 100, "max_width": 10}),
            ("video min_height > max_height",
             {"type": "video", "path": "v.mp4",
              "min_height": 100, "max_height": 10}),
            ("screenshot width outside min/max",
             {"type": "screenshot", "path": "a.png", "width": 50,
              "min_width": 100, "max_width": 200}),
            ("document pages outside window",
             {"type": "document", "path": "a.pdf", "pages": 5,
              "min_pages": 10, "max_pages": 20})):
        claim = _claim(check)
        assert not _runtime_ok(claim), name
        assert schema_ok(schema, claim), name
    _probe([
        ("text path + inline text",
         _claim({"type": "text", "path": "a.txt",
                 "text": "ignored legacy"}), True),
        ("data no_nulls_in without columns",
         _claim({"type": "data", "path": "d.csv",
                 "no_nulls_in": ["id"]}), True),
        ("data column_types without columns",
         _claim({"type": "data", "path": "d.csv",
                 "column_types": {"id": "int"}}), True),
    ])


# ------------------------------------------- documented inexpressible --

# Every min <= max pair the runtime enforces, by check type
# (width/height pairs joined in loop196, see the test above).
_MIN_MAX_PAIRS = {
    "file": [("min_bytes", "max_bytes", 5, 1)],
    "image": [("min_width", "max_width", 100, 10),
              ("min_height", "max_height", 100, 10)],
    "screenshot": [("min_width", "max_width", 100, 10),
                   ("min_height", "max_height", 100, 10)],
    "video": [("min_duration", "max_duration", 5, 1),
              ("min_fps", "max_fps", 60, 30),
              ("min_width", "max_width", 100, 10),
              ("min_height", "max_height", 100, 10)],
    "audio": [("min_duration", "max_duration", 5, 1),
              ("min_lufs", "max_lufs", -10, -20),
              ("min_silence_ratio", "max_silence_ratio", 0.9, 0.1)],
    "diff": [("min_mean_diff", "max_mean_diff", 10, 5),
             ("min_changed_fraction", "max_changed_fraction",
              0.5, 0.1)],
    "document": [("min_pages", "max_pages", 5, 1)],
}

_BASES = {
    "file": {"type": "file", "path": "a.txt"},
    "image": {"type": "image", "path": "a.png"},
    "screenshot": {"type": "screenshot", "path": "a.png"},
    "video": {"type": "video", "path": "v.mp4"},
    "audio": {"type": "audio", "path": "a.wav"},
    "diff": {"type": "diff", "before": "a.png", "after": "b.png"},
    "document": {"type": "document", "path": "a.pdf"},
    "data": {"type": "data", "path": "d.csv"},
    "url": {"type": "url", "url": "https://example.com"},
}


def test_min_max_pairs_runtime_only_and_documented():
    schema, branches = _schema(), _branches()
    for ctype, pairs in _MIN_MAX_PAIRS.items():
        description = branches[ctype].get("description") or ""
        for lo, hi, lo_value, hi_value in pairs:
            # the gap is documented on the branch, naming the pair
            assert f"{lo} > {hi}" in description, (ctype, lo, hi)
            inverted = _claim({**_BASES[ctype], lo: lo_value,
                               hi: hi_value})
            assert not _runtime_ok(inverted), (ctype, lo, hi)
            # known schema gap: standard JSON Schema cannot compare
            # two instance numbers; do not fake it
            assert schema_ok(schema, inverted), (ctype, lo, hi)
            ordered = _claim({**_BASES[ctype], lo: hi_value,
                              hi: lo_value})
            assert _runtime_ok(ordered), (ctype, lo, hi)
            assert schema_ok(schema, ordered), (ctype, lo, hi)
            equal = _claim({**_BASES[ctype], lo: hi_value, hi: hi_value})
            assert _runtime_ok(equal), (ctype, lo, hi)
            assert schema_ok(schema, equal), (ctype, lo, hi)


def test_data_subset_rules_runtime_only_and_documented():
    schema, branches = _schema(), _branches()
    assert "subset" in (branches["data"].get("description") or "")
    for name, check in (
            ("no_nulls_in outside columns",
             {**_BASES["data"], "columns": ["id"],
              "no_nulls_in": ["email"]}),
            ("column_types outside columns",
             {**_BASES["data"], "columns": ["id"],
              "column_types": {"email": "string"}})):
        claim = _claim(check)
        assert not _runtime_ok(claim), name
        assert schema_ok(schema, claim), name  # known schema gap
    # subsets proper pass both
    _probe([
        ("no_nulls_in subset",
         _claim({**_BASES["data"], "columns": ["id", "email"],
                 "no_nulls_in": ["id"]}), True),
        ("column_types subset",
         _claim({**_BASES["data"], "columns": ["id", "email"],
                 "column_types": {"id": "int"}}), True),
    ])


def test_duplicate_header_names_runtime_only_and_documented():
    schema, branches = _schema(), _branches()
    headers = branches["url"]["properties"]["headers"]
    assert "case" in (headers.get("description") or "")
    claim = _claim({**_BASES["url"],
                    "headers": {"X-Trace": "1", "x-trace": "2"}})
    assert not _runtime_ok(claim)
    assert schema_ok(schema, claim)  # known schema gap


def test_conditionals_present_with_descriptions():
    # Every encoded combo carries a description naming the rule, so
    # editor hover text explains the rejection. (Exact conditional
    # sets are pinned in test_loop2_ci.)
    branches = _branches()
    for ctype in ("file", "screenshot", "video-score", "diff", "json"):
        entries = branches[ctype].get("allOf") or []
        assert entries, ctype
        for entry in entries:
            assert entry.get("description"), (ctype, entry)


if __name__ == "__main__":
    failures = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print(f"PASS {name}")
            except Exception as exc:  # noqa: BLE001
                failures += 1
                print(f"FAIL {name}: {exc!r}")
    total = sum(1 for n in globals() if n.startswith("test_"))
    print(f"\n{total - failures}/{total} passed")
    raise SystemExit(1 if failures else 0)
