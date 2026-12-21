"""Loop-158 settle: maxLength parity walker vs schema/runtime.

Loop-146 capped check name at 1,024 chars and top-level metadata
(task/claim/id/agent/$schema/fixed_from) at 4,096, mirrored as
claim.schema.json maxLength. The loop-76 whole-schema evaluator
gained maxLength then, but the loop-2 boundary-parity walker did
not: its known-keyword set and string branch knew minLength only,
so test_schema_runtime_boundary_parity failed on all 15 name
fields with "unknown schema keywords ['maxLength']" -- the walker
was stale, not the caps or the schema. The walker now knows and
evaluates maxLength and probes name at 1024/1025 for every type.

Audit of the other keywords the schema uses (pattern,
uniqueItems, anyOf, prefixItems, propertyNames, minProperties,
items, const/enum, bounds, conditionals): both evaluators already
handled them; one fidelity bug fell out -- uniqueItems compared
json.dumps spellings, so 200 and 200.0 counted as distinct where
JSON Schema counts them the same number (1 vs true stays
distinct). Both evaluators now compare by JSON equality.

Pins here: name 1024 ok / 1025 reject on every check type and
metadata 4096/4097 on every field, runtime vs schema agreeing
(code points, so astral characters count once); a static keyword
inventory proving every keyword in claim.schema.json is one the
loop-76 evaluator understands; representative pattern /
uniqueItems / anyOf / prefixItems / propertyNames /
minProperties behaviour agreeing both sides.

Run: pytest tests/test_loop158_settle.py
"""
import importlib.util
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.claim import ClaimError, parse_claim  # noqa: E402

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))

_spec = importlib.util.spec_from_file_location(
    "loop76_schema", os.path.join(ROOT, "tests",
                                  "test_loop76_schema.py"))
_loop76 = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_loop76)
schema_ok = _loop76.schema_ok

BASE = {
    "file": {"type": "file", "path": "a.txt"},
    "command": {"type": "command", "command": "pytest"},
    "git": {"type": "git", "path": "."},
    "image": {"type": "image", "path": "a.png"},
    "screenshot": {"type": "screenshot", "path": "a.png",
                   "baseline": "b.png"},
    "video": {"type": "video", "path": "v.mp4"},
    "video-score": {"type": "video-score", "path": "v.mp4",
                    "min_score": 50},
    "diff": {"type": "diff", "before": "a.png", "after": "b.png"},
    "audio": {"type": "audio", "path": "a.wav"},
    "url": {"type": "url", "url": "https://example.com"},
    "json": {"type": "json", "path": "a.json", "key": "status"},
    "text": {"type": "text", "path": "a.txt"},
    "document": {"type": "document", "path": "a.pdf"},
    "data": {"type": "data", "path": "d.csv"},
    "archive": {"type": "archive", "path": "a.zip"},
}
METADATA = ("task", "claim", "id", "agent", "$schema", "fixed_from")


def _schema():
    with open(os.path.join(ROOT, "claim.schema.json"),
              encoding="utf-8") as fh:
        return json.load(fh)


def _branches(schema):
    items = schema["properties"]["checks"]["items"]["oneOf"]
    return {b["properties"]["type"]["const"]: b for b in items}


def _runtime_ok(claim):
    try:
        parse_claim(claim)
    except ClaimError:
        return False
    return True


def _agree(schema, claim, want, label):
    runtime, editor = _runtime_ok(claim), schema_ok(schema, claim)
    assert runtime == want and editor == want, \
        (label, want, runtime, editor)


def test_name_max_length_boundary_every_type():
    schema = _schema()
    branches = _branches(schema)
    assert set(branches) == set(BASE)
    for ctype, base in BASE.items():
        spec = branches[ctype]["properties"]["name"]
        assert spec["maxLength"] == 1024, ctype
        for length, want in ((1023, True), (1024, True),
                             (1025, False)):
            _agree(schema,
                   {"task": "t",
                    "checks": [{**base, "name": "x" * length}]},
                   want, (ctype, "name", length))


def test_metadata_max_length_boundary_every_field():
    schema = _schema()
    for field_name in METADATA:
        spec = schema["properties"][field_name]
        assert spec["maxLength"] == 4096, field_name
        for length, want in ((4095, True), (4096, True),
                             (4097, False)):
            claim = {"task": "t", "checks": [dict(BASE["file"])],
                     field_name: "x" * length}
            _agree(schema, claim, want, (field_name, length))


def test_max_length_counts_code_points_not_bytes():
    # JSON Schema maxLength counts code points and the runtime
    # uses len(): an astral character is one char on both sides,
    # not 4 UTF-8 bytes or 2 UTF-16 units.
    schema = _schema()
    for length, want in ((1024, True), (1025, False)):
        _agree(schema,
               {"task": "t",
                "checks": [{**BASE["file"],
                            "name": "\U0001F435" * length}]},
               want, ("name astral", length))
    for length, want in ((4096, True), (4097, False)):
        _agree(schema,
               {"task": "\U0001F435" * length,
                "checks": [dict(BASE["file"])]},
               want, ("task astral", length))


def test_every_schema_keyword_is_evaluator_known():
    # Static inventory: walk subschemas (property names under
    # "properties" are field names, not keywords) and require
    # every keyword present to be one the loop-76 evaluator
    # implements. Schema growth with a new keyword fails here
    # even if no probe claim happens to visit that subschema.
    found = set()

    def walk(sub):
        if not isinstance(sub, dict):
            return
        found.update(sub)
        for key, value in sub.items():
            if key == "properties" and isinstance(value, dict):
                for child in value.values():
                    walk(child)
            elif key in ("items", "additionalProperties",
                         "propertyNames", "not", "if", "then",
                         "else") and isinstance(value, dict):
                walk(value)
            elif key in ("anyOf", "oneOf", "allOf",
                         "prefixItems") and isinstance(value, list):
                for child in value:
                    walk(child)

    walk(_schema())
    assert found <= _loop76._KNOWN, sorted(found - _loop76._KNOWN)
    # The audited keywords really are in use, so the probes below
    # are exercising live schema constructs, not dead ones.
    assert {"maxLength", "minLength", "pattern", "uniqueItems",
            "anyOf", "prefixItems", "propertyNames",
            "minProperties", "items", "additionalProperties",
            "const", "enum"} <= found, sorted(found)


def test_audited_keywords_agree_runtime_vs_schema():
    schema = _schema()
    url = BASE["url"]
    cases = [
        # pattern vocabularies
        ({"type": "data", "path": "d.csv", "format": "csv"}, True),
        ({"type": "data", "path": "d.csv", "format": "tsv"}, False),
        ({**url, "method": "M-SEARCH"}, True),
        ({**url, "method": "M_SEARCH"}, False),
        # uniqueItems (incl. the 200/200.0 JSON-number identity)
        ({**url, "not_expect_headers": ["X-A", "X-B"]}, True),
        ({**url, "not_expect_headers": ["X-A", "X-A"]}, False),
        ({**url, "expect_status": [200, 204]}, True),
        ({**url, "expect_status": [200, 200]}, False),
        ({**url, "expect_status": [200, 200.0]}, False),
        # anyOf forms of expect_status
        ({**url, "expect_status": 200}, True),
        ({**url, "expect_status": "2xx"}, True),
        ({**url, "expect_status": "6xx"}, False),
        # prefixItems: argv form, first element non-empty string
        ({"type": "command", "command": ["pytest", "-q"]}, True),
        ({"type": "command", "command": ["", "-q"]}, False),
        ({"type": "command", "command": []}, False),
        ({"type": "command", "command": ["pytest", 1]}, False),
        # minProperties + propertyNames
        ({**url, "expect_headers": {"X-A": "1"}}, True),
        ({**url, "expect_headers": {}}, False),
        ({**url, "headers": {"X-A": "1"}}, True),
        ({**url, "headers": {"Bad Header": "1"}}, False),
    ]
    for check, want in cases:
        _agree(schema, {"task": "t", "checks": [check]}, want, check)
    # Evaluator-level uniqueItems identity, pinned directly:
    # same JSON number spelled two ways is a duplicate; 1 and
    # true are different JSON values and are not.
    assert not schema_ok({"uniqueItems": True}, [200, 200.0])
    assert schema_ok({"uniqueItems": True}, [1, True])
    assert not schema_ok({"uniqueItems": True}, [{"a": 1},
                                                {"a": 1.0}])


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
