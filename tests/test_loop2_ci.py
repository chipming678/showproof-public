"""Loop cycle-2 tests: CI + claim-schema sync.

claim.schema.json must advertise exactly the fields/bounds the
runtime enforces (it lagged: max_age_seconds on text/json, test-count
bounds, column_types, audio-taste fields, video stream-spec fields),
the composite GitHub Action and CI workflows must do what they claim
(the CI smoke claim pointed at smoke/smoke/... and could never pass;
claims-dir mode uploaded a bundle with no HTML in it), and the
pre-commit hooks must trigger on the default claim.json name and
forward consumer args without eating their values.

Plain-assert test_* functions; run with pytest or directly:
    python3 tests/test_loop2_ci.py
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.claim import (  # noqa: E402
    CHECK_TYPES, ClaimError, _COMMON, _FIELDS, _REQUIRED, parse_claim)
from showproof.checks import run_check  # noqa: E402
from showproof.cli import main as cli_main  # noqa: E402
from showproof.precommit import main as precommit_main  # noqa: E402
from showproof.precommit import main_lint as precommit_lint  # noqa: E402

ROOT = os.path.join(os.path.dirname(__file__), "..")
FFMPEG = shutil.which("ffmpeg")


def _read(rel):
    with open(os.path.join(ROOT, rel), encoding="utf-8") as fh:
        text = fh.read()
    if rel == "skills/showproof/SKILL.md":
        # Skill split: core + per-task recipes; pins read the bundle.
        import glob as _glob
        for _f in sorted(_glob.glob(os.path.join(
                ROOT, "skills/showproof/recipes/*.md"))):
            with open(_f, encoding="utf-8") as fh:
                text += "\n" + fh.read()
    return text


def _schema():
    return json.loads(_read("claim.schema.json"))


def _branches():
    items = _schema()["properties"]["checks"]["items"]["oneOf"]
    return {b["properties"]["type"]["const"]: b for b in items}


def _tmp():
    return tempfile.mkdtemp(prefix="showproof-loop2-ci-")


def _write(directory, name, data):
    path = os.path.join(directory, name)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    mode = "wb" if isinstance(data, bytes) else "w"
    kwargs = {} if isinstance(data, bytes) else {"encoding": "utf-8"}
    with open(path, mode, **kwargs) as fh:
        fh.write(data)
    return path


def _claim_file(directory, name, checks, **top):
    return _write(directory, name,
                  json.dumps({"task": "t", "checks": checks, **top}))


# ------------------------------------------------------- schema == runtime --

def test_schema_fields_equal_runtime_fields_per_check_type():
    branches = _branches()
    assert set(branches) == set(CHECK_TYPES), (
        sorted(set(CHECK_TYPES) ^ set(branches)))
    for ctype in CHECK_TYPES:
        branch = branches[ctype]
        assert branch.get("additionalProperties") is False, ctype
        schema_fields = set(branch["properties"])
        runtime_fields = _FIELDS[ctype] | _COMMON
        assert schema_fields == runtime_fields, (
            ctype, "missing from schema:",
            sorted(runtime_fields - schema_fields),
            "not in runtime:", sorted(schema_fields - runtime_fields))


def _conditionals(branch):
    """Normalize a branch's allOf if/then required-conditionals.

    Returns {(trigger_tuple, then_tuple)} where a trigger is the
    sorted fields whose presence fires the rule; an if.anyOf of
    single-field requireds (screenshot capture-only fields) expands
    to one trigger per alternative. Forbidden-combo conditionals
    (then is a not/anyOf/properties, loop-76) normalize to
    (("combo",), (canonical if/then JSON,)) so the exact rule is
    pinned, not just its shape. Malformed entries fail with the
    entry named, not a bare KeyError.
    """
    pairs = set()
    for entry in branch.get("allOf") or []:
        cond, then = entry.get("if"), entry.get("then")
        # then: false is a forbidden combo (git clean: false
        # with changed_files_max: 0, loop235), pinned as a
        # combo like the not/anyOf forms.
        assert isinstance(cond, dict) and (
            isinstance(then, dict) or then is False), entry
        if then is False or not then.get("required"):
            pairs.add((("combo",), (json.dumps(
                {"if": cond, "then": then}, sort_keys=True),)))
            continue
        if cond.get("required"):
            triggers = [tuple(sorted(cond["required"]))]
        elif cond.get("anyOf"):
            triggers = []
            for alt in cond["anyOf"]:
                assert alt.get("required"), entry
                triggers.append(tuple(sorted(alt["required"])))
        else:
            raise AssertionError(f"unrecognized conditional: {entry}")
        for trigger in triggers:
            pairs.add((trigger, tuple(sorted(then["required"]))))
    return pairs


def test_schema_required_fields_match_runtime():
    branches = _branches()
    for ctype, alternatives in _REQUIRED.items():
        required = set(branches[ctype].get("required") or [])
        # Exact, not subset: schema must neither drop a runtime
        # requirement nor invent one. Multi-field alternatives
        # (screenshot path|url) live in anyOf, not required;
        # json/text alternatives collapse to path because inline
        # data/text is rejected as non-evidence (asserted below).
        want = {"type"} | {alt[0] for alt in alternatives
                           if len(alt) == 1}
        if ctype in ("json", "text"):
            want.add("path")
        assert required == want, (ctype, sorted(required), sorted(want))
    # screenshot: path OR url, expressed as anyOf.
    any_of = branches["screenshot"].get("anyOf") or []
    assert {tuple(sorted(a.get("required") or ())) for a in any_of} == {
        ("path",), ("url",)}
    # Conditional requirements, exactly: every allOf in every branch
    # must be a known runtime rule (no silent extras, none dropped).
    # Forbidden-combo rules (loop-76) pin their full if/then.
    def combo(cond, then):
        return (("combo",), (json.dumps(
            {"if": cond, "then": then}, sort_keys=True),))

    want_conditionals = {
        "screenshot": {
            (("expect_status",), ("url",)),
            (("max_mean_diff",), ("baseline",)),
            (("max_changed_fraction",), ("baseline",)),
            # capture-only fields assert nothing on an existing file
            (("viewport_width",), ("url",)),
            (("viewport_height",), ("url",)),
            (("wait_ms",), ("url",)),
            (("timeout",), ("url",)),
            (("chromium_path",), ("url",)),
            (("viewports",), ("url",)),
            (("require_text",), ("url",)),
            (("no_console_errors",), ("url",)),
            (("no_horizontal_overflow",), ("url",)),
            (("no_clipped_elements",), ("url",)),
            (("no_overlap",), ("url",)),
            # expect_status has no HTTP status to probe on file:
            combo({"required": ["expect_status"]},
                  {"properties": {
                      "url": {"pattern": "^[Hh][Tt][Tt][Pp][Ss]?://"}}}),
        },
        # file exists: false proves absence only
        "file": {combo(
            {"properties": {"exists": {"const": False}},
             "required": ["exists"]},
            {"not": {"anyOf": [
                {"required": [f]} for f in (
                    "min_bytes", "max_bytes", "sha256", "contains",
                    "not_contains", "max_age_seconds")]}})},
        # trivial diff max bounds pass any pair alone
        "diff": {combo(
            {"anyOf": [
                {"properties": {"max_mean_diff": {"const": 255}},
                 "required": ["max_mean_diff"]},
                {"properties": {"max_changed_fraction": {"const": 1}},
                 "required": ["max_changed_fraction"]}]},
            {"anyOf": [
                {"properties": {
                    "max_mean_diff": {"exclusiveMaximum": 255}},
                 "required": ["max_mean_diff"]},
                {"properties": {
                    "max_changed_fraction": {"exclusiveMaximum": 1}},
                 "required": ["max_changed_fraction"]},
                {"required": ["min_mean_diff"]},
                {"required": ["min_changed_fraction"]},
                {"required": ["same_dimensions"]}]})},
        # captions_burned has no meaning with profile sfx
        "video-score": {combo(
            {"properties": {"profile": {"const": "sfx"}},
             "required": ["profile"]},
            {"not": {"properties": {
                "captions_burned": {"const": True}},
                "required": ["captions_burned"]}})},
        # has_audio: false leaves no stream for audio_codec (loop270)
        "video": {combo(
            {"properties": {"has_audio": {"const": False}},
             "required": ["has_audio", "audio_codec"]},
            False)},
        # git clean: false means >= 1 changed file (loop235)
        "git": {combo(
            {"properties": {"clean": {"const": False},
                            "changed_files_max": {"const": 0}},
             "required": ["clean", "changed_files_max"]},
            False)},
        # json exists is about a key; without one it asserts nothing,
        # and exists: false cannot equal/contain anything
        "json": {(("exists",), ("key",)),
                 combo({"properties": {"exists": {"const": False}},
                        "required": ["exists"]},
                       {"not": {"anyOf": [{"required": ["equals"]},
                                          {"required": ["contains"]}]}})},
    }
    for ctype in CHECK_TYPES:
        got = _conditionals(branches[ctype])
        assert got == want_conditionals.get(ctype, set()), (
            ctype, sorted(got))
    # runtime agrees with the conditional rules above
    for check in (
            {"type": "screenshot", "path": "a.png",
             "viewport_width": 390},
            {"type": "screenshot", "path": "a.png", "wait_ms": 100},
            {"type": "screenshot", "path": "a.png",
             "max_changed_fraction": 0.1},
            {"type": "json", "path": "a.json", "exists": True},
            {"type": "video", "path": "v.mp4", "has_audio": False,
             "audio_codec": "aac"}):
        try:
            parse_claim({"task": "t", "checks": [check]})
        except ClaimError:
            continue
        raise AssertionError(f"runtime accepted {check}")
    parse_claim({"task": "t", "checks": [
        {"type": "screenshot", "url": "https://example.com",
         "viewport_width": 390},
        {"type": "json", "path": "a.json", "key": "status",
         "exists": False}]})
    # json/text: runtime rejects inline data/text as non-evidence, so
    # the schema must require path (it used to bless inline claims
    # the runtime then refused).
    for ctype, inline in (("json", "data"), ("text", "text")):
        assert "path" in branches[ctype]["required"], ctype
        try:
            parse_claim({"task": "t", "checks": [
                {"type": ctype, inline: "x" if ctype == "text" else {}}]})
        except ClaimError:
            pass
        else:
            raise AssertionError(f"inline {ctype} claim parsed")


def test_schema_top_level_fields_match_runtime():
    schema = _schema()
    assert schema.get("additionalProperties") is False
    assert set(schema["properties"]) == {
        "$schema", "task", "claim", "id", "agent", "include",
        "max_age_seconds", "fixed_from", "checks",
            "input_lock", "requirements", "requirement_map"}
    # fixed_from is written by `showproof fix`; runtime accepts it.
    parse_claim({"task": "t", "fixed_from": "claim.json", "checks": [
        {"type": "file", "path": "a.txt"}]})
    # checks cap mirrors the runtime cap.
    assert schema["properties"]["checks"]["maxItems"] == 10000


def test_schema_bounds_match_runtime():
    b = {t: br["properties"] for t, br in _branches().items()}

    def bound(ctype, field, **want):
        got = {k: b[ctype][field].get(k) for k in want}
        assert got == want, (ctype, field, got, want)

    # test-count bounds (exit 0 with zero tests must not pass)
    bound("command", "min_tests_passed", type="integer", minimum=1)
    bound("command", "max_tests_skipped", type="integer", minimum=0)
    # freshness on every file-backed type, incl. text/json/video-score
    # and archive (the 15th type); command/git/url carry no such field
    for ctype in ("file", "image", "screenshot", "video", "video-score",
                  "diff", "audio", "json", "text", "document", "data",
                  "archive"):
        bound(ctype, "max_age_seconds", type="number", minimum=0)
    for ctype in ("command", "git", "url"):
        assert "max_age_seconds" not in b[ctype], ctype
    # archive member/byte floors: an empty archive is not proof
    bound("archive", "min_members", type="integer", minimum=1)
    bound("archive", "max_members", type="integer", minimum=1)
    bound("archive", "max_total_bytes", type="integer", minimum=1)
    # archive format is a pattern, not an enum (runtime normalizes
    # case/space); the whitespace class spells out Python
    # str.strip()'s set exactly, like data format below -- a bare
    # \s would bless \ufeffzip and reject \x85zip opposite to the
    # runtime in editors. Behaviour is probed in the parity walker.
    strip_ws = (r"[\t\n\u000b\u000c\r \u001c-\u001f\u0085\u00a0"
                r"\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000]")
    assert "enum" not in b["archive"]["format"]
    assert b["archive"]["format"]["type"] == "string"
    assert b["archive"]["format"]["pattern"] == (
        "^" + strip_ws + "*([Zz][Ii][Pp]|[Tt][Aa][Rr])"
        + strip_ws + "*$")
    # audio-taste fields
    bound("audio", "max_events_per_second", exclusiveMinimum=0)
    bound("audio", "min_silence_ratio", minimum=0, maximum=1)
    bound("audio", "max_silence_ratio", minimum=0, maximum=1)
    bound("audio", "min_motion_correlation", minimum=-1, maximum=1)
    for field in ("max_end_spike_db", "max_tail_slope_db_per_second"):
        bound("audio", field, type="number")
    # data column_types enum + propertyNames shape
    assert b["data"]["column_types"]["additionalProperties"]["enum"] == [
        "int", "number", "bool", "string", "date"]
    # nonblank = explicit non-Python-whitespace class, not \S
    # (ECMA \S drifts on \x85/\ufeff; settle248 sibling audit)
    assert b["data"]["column_types"]["propertyNames"] == {
        "pattern": (r"[^\t\n\u000b\u000c\r \u001c-\u001f\u0085"
                    r"\u00a0\u1680\u2000-\u200a\u2028\u2029\u202f"
                    r"\u205f\u3000]")}
    # data format is a pattern, not an enum: the runtime normalizes
    # case/space and the ndjson alias, which no finite enum can
    # advertise without rejecting valid spellings. The whitespace
    # class spells out Python str.strip()'s set exactly -- ECMA
    # \s differs (it adds \ufeff, drops \x1c-\x1f/\x85), so a bare
    # \s would bless/reject spellings opposite to the runtime in
    # editors. Behaviour is probed in the parity walker below.
    strip_ws = (r"[\t\n\u000b\u000c\r \u001c-\u001f\u0085\u00a0"
                r"\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000]")
    assert "enum" not in b["data"]["format"]
    assert b["data"]["format"]["type"] == "string"
    assert b["data"]["format"]["pattern"] == (
        "^" + strip_ws + "*([Cc][Ss][Vv]|[Jj][Ss][Oo][Nn]|"
        "[Jj][Ss][Oo][Nn][Ll]|[Nn][Dd][Jj][Ss][Oo][Nn]|"
        "[Ss][Qq][Ll][Ii][Tt][Ee])"
        + strip_ws + "*$")
    # sqlite row ceiling: integer floor 0, capped like min_rows
    bound("data", "max_rows", type="integer", minimum=0)
    assert b["data"]["max_rows"]["maximum"] == \
        b["data"]["min_rows"]["maximum"]
    # url method / headers vocabulary patterns (hyphenated verbs,
    # framing-header ban, tab-only control chars in values)
    assert b["url"]["method"] == {
        "type": "string", "pattern": "^[A-Za-z][A-Za-z0-9-]*$"}
    assert b["url"]["headers"]["additionalProperties"] == {
        "type": "string",
        "pattern": r"^[^\u0000-\u0008\u000a-\u001f\u007f]*$"}
    assert b["url"]["headers"]["propertyNames"] == {"pattern": (
        r"^(?!(?:[Cc][Oo][Nn][Tt][Ee][Nn][Tt]-"
        r"[Ll][Ee][Nn][Gg][Tt][Hh]|[Tt][Rr][Aa][Nn][Ss][Ff][Ee][Rr]-"
        r"[Ee][Nn][Cc][Oo][Dd][Ii][Nn][Gg])$)"
        r"[!#$%&'*+\-.^_`|~0-9A-Za-z]+$")}
    # video stream-spec + dimension bounds; duration 0 is runtime-valid
    bound("video", "min_duration", type="number", minimum=0)
    bound("video", "max_duration", type="number", minimum=0)
    bound("video", "max_width", type="integer", minimum=1)
    bound("video", "max_height", type="integer", minimum=1)
    bound("video", "min_fps", exclusiveMinimum=0)
    bound("video", "max_fps", exclusiveMinimum=0)
    assert "aspect_ratio" in b["video"] and "video_codec" in b["video"]
    # audio duration really is > 0 in the runtime
    bound("audio", "min_duration", exclusiveMinimum=0)
    # blank-image gate floor, diff bounds, status range, score range
    bound("image", "min_stdev", minimum=2)
    bound("screenshot", "min_stdev", minimum=2)
    bound("diff", "max_mean_diff", minimum=0, maximum=255)
    # url expect_status is exact int | "2xx" class | distinct int
    # list (loop110); the 100-599 bounds live inside the anyOf.
    # 500 is the whole distinct range, so maxItems+uniqueItems
    # together are exactly the runtime rule. Screenshot's
    # expect_status stays a plain bounded integer.
    assert b["url"]["expect_status"]["anyOf"] == [
        {"type": "integer", "minimum": 100, "maximum": 599},
        {"type": "string", "pattern": "^[1-5][xX][xX]$"},
        {"type": "array",
         "items": {"type": "integer", "minimum": 100,
                   "maximum": 599},
         "minItems": 1, "maxItems": 500, "uniqueItems": True}]
    bound("screenshot", "expect_status", type="integer",
          minimum=100, maximum=599)
    # header assertions: non-empty, token names, tab-only controls
    # in values, distinct absent names; no invented size cap (the
    # runtime accepts >1000, probed in the parity walker)
    assert b["url"]["expect_headers"]["minProperties"] == 1
    assert "maxProperties" not in b["url"]["expect_headers"]
    assert b["url"]["not_expect_headers"]["minItems"] == 1
    assert b["url"]["not_expect_headers"]["uniqueItems"] is True
    assert "maxItems" not in b["url"]["not_expect_headers"]
    bound("video-score", "min_score", minimum=0, maximum=100)
    # trivial-bound exclusions: screenshot max bounds and diff min
    # bounds reject their endpoint outright in the runtime, so the
    # schema bound must be exclusive there (diff max bounds stay
    # inclusive: 255/1 are valid paired with a positive min bound).
    bound("screenshot", "max_mean_diff", minimum=0, exclusiveMaximum=255)
    bound("screenshot", "max_changed_fraction",
          minimum=0, exclusiveMaximum=1)
    bound("diff", "max_mean_diff", minimum=0, maximum=255)
    bound("diff", "min_mean_diff", exclusiveMinimum=0, maximum=255)
    bound("diff", "max_changed_fraction", minimum=0, maximum=1)
    bound("diff", "min_changed_fraction",
          exclusiveMinimum=0, maximum=1)
    # not_blank is const true (false disables the blank gate), and
    # the identity check matters: 1 == True in Python but not JSON.
    for ctype in ("image", "screenshot"):
        assert b[ctype]["not_blank"].get("const") is True, ctype
    assert b["video-score"]["profile"]["enum"] == ["speech", "sfx"]
    # runtime agrees with the bounds above
    for check in (
            {"type": "command", "command": "pytest",
             "min_tests_passed": 0},
            {"type": "audio", "path": "a.wav", "min_silence_ratio": 2},
            {"type": "data", "path": "d.csv",
             "column_types": {"x": "uuid"}},
            {"type": "video", "path": "v.mp4", "min_fps": 0},
            {"type": "file", "path": "   "},
            {"type": "file", "path": "a", "contains": "  "}):
        try:
            parse_claim({"task": "t", "checks": [check]})
        except ClaimError:
            continue
        raise AssertionError(f"runtime accepted {check}")
    parse_claim({"task": "t", "checks": [
        {"type": "video", "path": "v.mp4", "min_duration": 0,
         "max_width": 1080, "aspect_ratio": "9:16",
         "video_codec": ["h264", "hevc"]}]})


def test_schema_runtime_boundary_parity():
    """Mechanical parity: for every numeric/boolean/enum/const field
    and every pattern/propertyNames vocabulary field, probe the
    runtime at and around the schema bounds and require agreement.
    Drift in either direction (schema loosened, runtime tightened)
    fails here naming the field and value. Fields outside those
    classes are not silently skipped: each is listed in `exempt`
    with its exact pattern set pinned, so an enum->pattern (or
    reverse) change to any field fails here until it gains probes.
    An unknown schema keyword anywhere in a field spec also fails
    (loop76 evaluator precedent) instead of passing unevaluated."""
    base = {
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

    def runtime_ok(check):
        try:
            parse_claim({"task": "t", "checks": [check]})
        except ClaimError:
            return False
        return True

    known = {"description", "type", "const", "enum", "pattern",
             "minimum", "maximum", "exclusiveMinimum",
             "exclusiveMaximum", "minLength", "maxLength",
             "minItems", "maxItems",
             "uniqueItems", "minProperties", "maxProperties",
             "items", "prefixItems",
             "anyOf", "propertyNames", "additionalProperties",
             "properties", "required"}

    def spec_keywords(spec):
        found = set()
        if isinstance(spec, dict):
            found |= set(spec)
            for sub in spec.values():
                found |= spec_keywords(sub)
        elif isinstance(spec, list):
            for sub in spec:
                found |= spec_keywords(sub)
        return found

    def spec_patterns(spec):
        found = set()
        if isinstance(spec, dict):
            if "pattern" in spec:
                found.add(spec["pattern"])
            for sub in spec.values():
                found |= spec_patterns(sub)
        elif isinstance(spec, list):
            for sub in spec:
                found |= spec_patterns(sub)
        return found

    def schema_ok(spec, value):
        if spec is True:
            return True  # free-form JSON value (equals/contains)
        unknown = set(spec) - known
        assert not unknown, \
            f"walker: unhandled schema keywords {unknown} in {spec}"
        if "const" in spec:
            # JSON semantics: 1 is not true.
            return type(value) is type(spec["const"]) \
                and value == spec["const"]
        if "enum" in spec:
            return any(type(value) is type(option)
                       and value == option
                       for option in spec["enum"])
        kind = spec.get("type")
        if kind is not None:
            kinds = kind if isinstance(kind, list) else [kind]
            checks = {
                "string": isinstance(value, str),
                "boolean": isinstance(value, bool),
                "null": value is None,
                "object": isinstance(value, dict),
                "array": isinstance(value, list),
                "integer": isinstance(value, int)
                and not isinstance(value, bool),
                "number": isinstance(value, (int, float))
                and not isinstance(value, bool),
            }
            for one in kinds:
                assert one in checks, f"walker: unknown type {one!r}"
            if not any(checks[one] for one in kinds):
                return False
        if isinstance(value, (int, float)) \
                and not isinstance(value, bool):
            if "minimum" in spec and value < spec["minimum"]:
                return False
            if "maximum" in spec and value > spec["maximum"]:
                return False
            if "exclusiveMinimum" in spec \
                    and value <= spec["exclusiveMinimum"]:
                return False
            if "exclusiveMaximum" in spec \
                    and value >= spec["exclusiveMaximum"]:
                return False
        if isinstance(value, str):
            if "minLength" in spec \
                    and len(value) < spec["minLength"]:
                return False
            if "maxLength" in spec \
                    and len(value) > spec["maxLength"]:
                return False
            if "pattern" in spec \
                    and not re.search(spec["pattern"], value):
                return False
        if isinstance(value, list):
            if "minItems" in spec and len(value) < spec["minItems"]:
                return False
            if "maxItems" in spec and len(value) > spec["maxItems"]:
                return False
            if spec.get("uniqueItems"):
                for i, item in enumerate(value):
                    # JSON equality: 200 == 200.0, but 1 != true
                    if any(item == other
                           and isinstance(item, bool)
                           == isinstance(other, bool)
                           for other in value[:i]):
                        return False
            prefix = spec.get("prefixItems") or []
            for sub, item in zip(prefix, value):
                if not schema_ok(sub, item):
                    return False
            if "items" in spec:
                for item in value[len(prefix):]:
                    if not schema_ok(spec["items"], item):
                        return False
        if isinstance(value, dict):
            if any(key not in value
                   for key in spec.get("required") or []):
                return False
            if "minProperties" in spec \
                    and len(value) < spec["minProperties"]:
                return False
            if "maxProperties" in spec \
                    and len(value) > spec["maxProperties"]:
                return False
            if "propertyNames" in spec:
                for key in value:
                    if not schema_ok(spec["propertyNames"], key):
                        return False
            properties = spec.get("properties") or {}
            for key, subspec in properties.items():
                if key in value and not schema_ok(subspec,
                                                  value[key]):
                    return False
            additional = spec.get("additionalProperties")
            if additional is not None:
                for key, item in value.items():
                    if key in properties:
                        continue
                    if additional is False:
                        return False
                    if not schema_ok(additional, item):
                        return False
        if "anyOf" in spec and not any(
                schema_ok(sub, value) for sub in spec["anyOf"]):
            return False
        return True

    # Pattern/propertyNames vocabulary fields: explicit probes for
    # every spelling class the runtime normalization decides.
    pattern_probes = {
        # enum->pattern (data round 4): case/space-insensitive,
        # ndjson alias; whitespace probes pin the strip() set,
        # incl. \x85/\x1c (runtime strips, ECMA \s does not) and
        # \ufeff (ECMA \s strips, runtime does not).
        ("data", "format"): [
            "csv", "CSV", "CsV", " csv ", "\tcsv\n", "ndjson",
            "NDJSON", " ndjson ", "JSONL", "json", "Json",
            " jsonl ", "\x85csv\x85", "\x1ccsv", "csv\u00a0",
            "\u2003csv", "tsv", "invalid", "", " ", "csvx", "xcsv",
            "cs v", "\ufeffcsv", "sqlite", "SQLite", " sqlite ",
            1, True, None, ["csv"]],
        # sqlite query: nonblank, <=10000 chars (paired sqlite base
        # in the probe loop; blank/oversize reject both sides)
        ("data", "query"): [
            "select id from t", "", " ", "\t\n", "x" * 10000,
            "x" * 10001, 1, None, True, ["select"]],
        # sqlite params: <=100 scalars (paired sqlite+query base)
        ("data", "params"): [
            [1, "a", None, True, 1.5], [], [1] * 100, [1] * 101,
            [[1]], [{"a": 1}], "x", 1, None],
        # hyphenated verbs allowed, underscore/leading digit not
        ("url", "method"): [
            "GET", "get", "M-SEARCH", "G", "G3T-2", "M_SEARCH",
            "1GET", "-GET", "GET ", " GET", "", 1, None, True],
        # propertyNames token + framing ban; values tab-only
        # controls. Case-variant duplicate names are a documented
        # schema gap (loop76), so they are not probed here.
        ("url", "headers"): [
            {"X-Trace": "1"}, {"Content-Length": "3"},
            {"content-length": "3"},
            {"TRANSFER-ENCODING": "chunked"},
            {"X-Content-Length": "3"}, {"Bad Header": "1"},
            {"": "1"}, {"X_Trace": "1"}, {"X-Trace": "a\tb"},
            {"X-Trace": "a\nb"}, {"X-Trace": "a\rb"},
            {"X-Trace": "a\x7fb"}, {"X-Trace": 1},
            {"X-Trace": None}, {}, "x", 1, None],
        # nested enum values + propertyNames keys
        ("data", "column_types"): [
            {"id": "int"}, {"id": "number"}, {"id": "bool"},
            {"id": "string"}, {"id": "date"}, {"id": "INT"},
            {"id": "bogus"}, {"id": 1}, {" id ": "int"},
            {"": "int"}, {" ": "int"}, {}, "x", None],
        ("command", "env"): [
            {"A": "1"}, {"A": None}, {}, {"A=B": "1"}, {"": "1"},
            {"A B": "1"}, {"A": 1}, {"A\nB": "1"}, "x", None],
        # exact int | class | distinct list; 500 distinct statuses
        # is the whole range, one more must repeat and reject
        ("url", "expect_status"): [
            99, 100, 200, 599, 600, "2xx", "2XX", "2xX", "1xx",
            "5xx", "6xx", "0xx", "20x", "2x", "200", [200, 204],
            [100], [200, 200], [], [99], [600], [200, "201"],
            [True], list(range(100, 600)),
            list(range(100, 600)) + [100],
            True, None, 200.0, {"status": 200}],
        # header assertions (loop110). Case-variant duplicate
        # names and present-and-absent contradictions are a
        # documented schema gap (like url headers), not probed.
        # No size cap either side: 1001 names accept in both.
        ("url", "expect_headers"): [
            {"X-Frame-Options": "DENY"}, {"X-A": "a\tb"}, {},
            {"Bad Header": "1"}, {"": "1"}, {"X_A": "1"},
            {"X-A": "a\nb"}, {"X-A": "a\rb"}, {"X-A": "a\x7fb"},
            {"X-A": 1}, {"X-A": None},
            {f"X-{i}": "1" for i in range(1001)},
            "x", 1, None, ["X-A"]],
        ("url", "not_expect_headers"): [
            ["X-Powered-By"], ["X-A", "X-B"], [], ["Bad Header"],
            [""], ["X_A"], ["X-A", "X-A"], ["X-A", 1], [None],
            [f"X-{i}" for i in range(1001)],
            "X-A", 1, None, {"X-A": "1"}],
        # json_assertions: entry shape + type enum. exists:false
        # beside a value assertion and control chars in path are
        # documented runtime-only gaps, not probed.
        ("url", "json_assertions"): [
            [{"path": "user.name", "equals": "Ada"}],
            [{"path": "items.0.id", "type": "integer"}],
            [{"path": "", "type": "object"}],
            [{"path": "roles", "contains": "admin"}],
            [{"path": "missing", "exists": False}],
            [{"path": "x", "type": "date"}],
            [{"path": "x"}], [{"equals": 1}],
            [{"path": "x", "equals": 1, "bogus": 2}],
            [{"path": 1, "equals": 1}],
            [{"path": "x", "exists": "yes"}],
            [], [{"path": "x", "equals": 1}] * 101,
            "x", 1, None, {"path": "x", "equals": 1}],
        # consistent_values: entry shape + caps. Duplicate
        # labels/files, pattern capture-group count, and a
        # non-numeric value without a pattern are documented
        # runtime-only rules, not probed.
        ("document", "consistent_values"): [
            [{"label": "Price", "files": ["README.md"]}],
            [{"label": "Price", "files": ["README.md"],
              "value": 1000}],
            [{"label": "Price", "files": ["README.md"],
              "value": "$1,000"}],
            [{"label": "Release", "files": ["README.md"],
              "pattern": r"(\d{4}-\d{2}-\d{2})",
              "value": "2026-12-17"}],
            [], [{"label": "Price", "files": []}],
            [{"files": ["README.md"]}],
            [{"label": "Price"}],
            [{"label": "", "files": ["README.md"]}],
            [{"label": " ", "files": ["README.md"]}],
            [{"label": "x" * 201, "files": ["README.md"]}],
            [{"label": "Price", "files": [""]}],
            [{"label": "Price", "files": [1]}],
            [{"label": "Price",
              "files": [f"f{i}.md" for i in range(21)]}],
            [{"label": f"L{i}", "files": ["README.md"]}
             for i in range(51)],
            [{"label": "Price", "files": ["README.md"],
              "bogus": 1}],
            [{"label": "Price", "files": ["README.md"],
              "value": ""}],
            [{"label": "Price", "files": ["README.md"],
              "value": True}],
            [{"label": "Price", "files": ["README.md"],
              "pattern": ""}],
            [{"label": "Price", "files": ["README.md"],
              "pattern": "x" * 1001}],
            "x", 1, None, {"label": "Price",
                           "files": ["README.md"]}],
        # table_data: entry shape + caps. Duplicate mapped data
        # columns, decimals+tolerance together, and ignore/mapped
        # overlap are documented runtime-only rules, not probed.
        ("document", "table_data"): [
            [{"data": "data/planets.csv"}],
            [{"data": "data/planets.csv", "decimals": 1}],
            [{"data": "data/planets.csv", "tolerance": 0.5,
              "relative_tolerance": 0.01,
              "key_column": "name", "table_key": "Planet",
              "columns": {"Days": "orbital_period_days"},
              "ignore_columns": ["Rank"],
              "allow_subset": True, "format": "csv"}],
            [], [{}], [{"data": ""}], [{"data": " "}],
            [{"data": 1}], [{"data": "x" * 1001}],
            [{"data": "x.csv", "bogus": 1}],
            [{"data": "x.csv", "tolerance": -1}],
            [{"data": "x.csv", "tolerance": "0.5"}],
            [{"data": "x.csv", "relative_tolerance": 2}],
            [{"data": "x.csv", "decimals": -1}],
            [{"data": "x.csv", "decimals": 13}],
            [{"data": "x.csv", "decimals": 1.5}],
            [{"data": "x.csv", "allow_subset": False}],
            [{"data": "x.csv", "columns": {}}],
            [{"data": "x.csv", "columns": {"Days": ""}}],
            [{"data": "x.csv", "ignore_columns": []}],
            [{"data": "x.csv", "format": "sqlite"}],
            [{"data": "x.csv"}] * 21,
            "x", 1, None, {"data": "x.csv"}],
        # headers_from_env: token names, env-var values.
        # Case-variant duplicates and headers clash are
        # documented runtime-only gaps, not probed.
        ("url", "headers_from_env"): [
            {"Authorization": "API_TOKEN"},
            {"X-Api-Key": "_TOKEN2"}, {},
            {"Bad Header": "API_TOKEN"}, {"": "API_TOKEN"},
            {"X_A": "API_TOKEN"},
            {"Authorization": "not a var"},
            {"Authorization": "1TOKEN"},
            {"Authorization": ""}, {"Authorization": 1},
            {"Authorization": None},
            "x", 1, None, ["Authorization"]],
        # screenshot UI probe: viewport entries + rendered text.
        # Duplicate viewport names / require_text duplicates and
        # viewport-vs-dimension contradictions are runtime-only
        # cross-field rules, not probed.
        ("screenshot", "viewports"): [
            [{"name": "desktop", "width": 1280, "height": 800}],
            [{"name": "mobile", "width": 390, "height": 844,
              "baseline": "m.png"}],
            [{"name": f"v{i}", "width": 100, "height": 100}
             for i in range(4)],
            [{"name": f"v{i}", "width": 100, "height": 100}
             for i in range(5)],
            [], [{"name": "a/b", "width": 390, "height": 844}],
            [{"name": "", "width": 390, "height": 844}],
            [{"name": "x" * 33, "width": 390, "height": 844}],
            [{"name": "m", "width": 0, "height": 844}],
            [{"name": "m", "width": 16385, "height": 844}],
            [{"name": "m", "width": 390.0, "height": 844}],
            [{"name": "m", "width": True, "height": 844}],
            [{"name": "m", "width": 390}],
            [{"width": 390, "height": 844}],
            [{"name": "m", "width": 390, "height": 844,
              "bogus": 1}],
            [{"name": "m", "width": 390, "height": 844,
              "baseline": 1}],
            [{"name": "m", "width": 390, "height": 844,
              "baseline": ""}],
            "x", 1, None, {"name": "m", "width": 390,
                           "height": 844}],
        ("screenshot", "require_text"): [
            ["Pricing"], ["a", "b"],
            [f"t{i}" for i in range(20)],
            [f"t{i}" for i in range(21)],
            [], [""], [" "], ["x" * 500], ["x" * 501], [1],
            [None], "Pricing", 1, None, {"text": "Pricing"}],
        # citations (feat2): true or {min, timeout,
        # expect_status, quotes}; invisible-only quotes are a
        # documented runtime-only gap, not probed.
        ("text", "citations"): [
            True, False, {}, {"min": 1}, {"min": 50},
            {"min": 0}, {"min": 51}, {"min": 1.5},
            {"min": True}, {"timeout": 10}, {"timeout": 300},
            {"timeout": 0}, {"timeout": 301},
            {"expect_status": "2xx"}, {"expect_status": 200},
            {"expect_status": [200, 204]},
            {"expect_status": [200, 200]},
            {"expect_status": "9xx"}, {"bogus": 1},
            {"quotes": [{"url": "https://example.org/p",
                         "quote": "exact text"}]},
            {"quotes": [{"url": "ftp://x", "quote": "q"}]},
            {"quotes": [{"url": "https://example.org",
                         "quote": " "}]},
            {"quotes": [{"url": "https://example.org"}]},
            {"quotes": "x"}, "x", 1, None, []],
        ("document", "citations"): [
            True, False, {}, {"min": 3}, {"min": 0},
            {"quotes": [{"url": "https://example.org/p",
                         "quote": "exact text"}]},
            {"bogus": 1}, "x", None],
        # chart (vis): bar series/data shape + bounds.
        # series+data together, title without spec, duplicate
        # labels, and baseline-vs-values are documented
        # runtime-only rules, not probed.
        ("image", "chart"): [
            {"kind": "bar", "series": [
                {"label": "A", "value": 1},
                {"label": "B", "value": 2}]},
            {"series": [{"label": "A", "value": 0},
                        {"label": "B", "value": 2,
                         "color": "#3366cc"}],
             "baseline": 0, "tolerance": 0.08,
             "orientation": "horizontal",
             "bar_color": "#3366cc"},
            {"data": "d.csv", "label_column": "name",
             "value_column": "value", "spec": "s.json",
             "title": "T", "x_label": "X", "y_label": "Y"},
            {"kind": "pie", "series": [
                {"label": "A", "value": 1},
                {"label": "B", "value": 2}]},
            {"series": [{"label": "A", "value": 1}]},
            {"series": [{"label": "A", "value": -1},
                        {"label": "B", "value": 2}]},
            {"series": [{"label": "", "value": 1},
                        {"label": "B", "value": 2}]},
            {"series": [{"label": "A"},
                        {"label": "B", "value": 2}]},
            {"series": [{"label": "A", "value": 1,
                         "color": "blue"},
                        {"label": "B", "value": 2}]},
            {"series": [{"label": f"L{i}", "value": i + 1}
                        for i in range(51)]},
            {"data": "d.csv", "label_column": "name",
             "value_column": "value", "tolerance": 0.001},
            {"data": "d.csv", "label_column": "name",
             "value_column": "value", "tolerance": 0.9},
            {"data": "", "label_column": "name",
             "value_column": "value"},
            {"series": [{"label": "A", "value": 1},
                        {"label": "B", "value": 2}],
             "orientation": "diagonal"},
            {"series": [{"label": "A", "value": 1},
                        {"label": "B", "value": 2}],
             "bogus": 1},
            # readability/scale (vis2): scale/order enums,
            # value_labels const, pixel bounds. Huge-range
            # scale requirement and log disclosure are
            # documented runtime/claim rules, not probed.
            {"series": [{"label": "A", "value": 1},
                        {"label": "B", "value": 2}],
             "scale": "linear", "order": "ascending",
             "spec": "s.json",
             "min_bar_px": 12, "min_label_px": 11},
            {"series": [{"label": "A", "value": 1},
                        {"label": "B", "value": 2}],
             "scale": "sqrt"},
            {"series": [{"label": "A", "value": 1},
                        {"label": "B", "value": 2}],
             "order": "random"},
            {"series": [{"label": "A", "value": 1},
                        {"label": "B", "value": 2}],
             "value_labels": False},
            {"series": [{"label": "A", "value": 1},
                        {"label": "B", "value": 2}],
             "min_bar_px": 0},
            {"series": [{"label": "A", "value": 1},
                        {"label": "B", "value": 2}],
             "min_label_px": 5},
            {"series": [{"label": "A", "value": 1},
                        {"label": "B", "value": 2}],
             "min_label_px": 73},
            "x", 1, None, []],
        # archive format: case/space-insensitive like data format;
        # whitespace probes pin the strip() set (\x85/\x1c strip in
        # the runtime, \ufeff does not)
        ("archive", "format"): [
            "zip", "ZIP", "Zip", " zip ", "\tzip\n", "tar", "TAR",
            " tar ", "\x85zip\x85", "\x1czip", "zip\u00a0",
            "\u2003zip", "gzip", "7z", "", " ", "zipx", "xzip",
            "z ip", "\ufeffzip", 1, True, None, ["zip"]],
        # aspect_ratio (settle248): "W:H" with both components
        # > 0, or a positive number up to float max. ASCII
        # digits only (Arabic-Indic rejected both sides) and
        # the Python-whitespace set around the colon (\x85
        # strips, \ufeff does not). A component/ratio outside
        # float range is runtime-rejected and noted in the
        # schema description; a pattern cannot express it.
        ("video", "aspect_ratio"): [
            "9:16", "16:9", "1:1", "0.5:16", "9:0.5", "00.10:16",
            "9 : 16", "9\x85:\x8516", "9\u00a0:16", "9\u2003:16",
            "0:16", "9:0", "0.0:16", "9:0.00", "0:0", ".5:16",
            "5.:16", " 9:16", "9:16 ", "9:16\n", "9\ufeff:16",
            "\u0669:\u0661\u0666", "9/16", "9:16:9", "9:", ":16",
            "", "9", 0, -1, 0.0, 1, 0.5625, 10 ** 308,
            10 ** 309, 1.7976931348623157e308, True, None,
            [9, 16], {"w": 9}],
        # sha256 / git refs / codecs (settle248 sibling audit):
        # exact-shape fields, probed instead of exempted.
        # Trailing-newline probes pin the (?![\s\S]) end anchor
        # (Python $ would accept "a"*64 + "\n", runtime and
        # ECMA reject); \x85/\ufeff pin the whitespace set.
        ("file", "sha256"): [
            "a" * 64, "A" * 64, "0123456789abcdef" * 4,
            "a" * 63, "a" * 65, "g" * 64, "a" * 64 + "\n",
            "", 1, None, True, ["a" * 64]],
        ("archive", "sha256"): [
            "a" * 64, "A" * 64, "a" * 63, "a" * 65, "g" * 64,
            "a" * 64 + "\n", "", 1, None, True],
        ("git", "branch"): [
            "main", "-x", "feature/x-1.2", "\ufeff", "a b",
            "a\n", "a\x85b", "a\x7fb", "a\x01b", "", " ",
            1, None, True, ["main"]],
        ("git", "contains_commit"): [
            "abc123", "a-b", "v1.2", "\ufeff", "-abc", "--x",
            "a b", "a\n", "a\x85b", "a\x7fb", "", " ",
            1, None, True, ["abc"]],
        ("video", "video_codec"): [
            "h264", "H264", ["h264", "hevc"], ["h264", "h264"],
            [], ["h264", 1], "h264\n", "-h264", "_h264", "",
            "h 264", 1, None, True],
        ("video", "audio_codec"): [
            "aac", ["aac", "mp3"], ["aac", "aac"], [], "aac\n",
            "-aac", "", 1, None, True],
        ("audio", "audio_codec"): [
            "opus", ["mp3", "aac"], ["aac", "aac"], [],
            "opus\n", "-opus", "", 1, None, True],
        # test_guard nested object: probed explicitly (allowances
        # without reason is a runtime-only combo rule, documented
        # in the schema description, not probed here)
        ("git", "test_guard"): [
            True, False, {}, {"base": "feature-x"},
            {"base": "-x"}, {"base": "a b"}, {"base": ""},
            {"allow_skips_added": 1, "reason": "declared"},
            {"allow_skips_added": -1, "reason": "declared"},
            {"allow_test_count_drop": 2**1024 - 2**970 - 1,
             "reason": "declared"},
            {"allow_test_count_drop": 2**1024 - 2**970,
             "reason": "declared"},
            {"allow_assertion_drop_pct": 50, "reason": "declared"},
            {"allow_assertion_drop_pct": 101, "reason": "declared"},
            {"allow_test_deletions": True, "reason": "declared"},
            {"allow_test_deletions": "yes", "reason": "declared"},
            {"reason": " "}, {"reason": "x" * 501},
            {"unknown_field": 1}, "x", 1, None, []],
    }
    # name cap (loop146): 1024 chars ok, 1025 rejected, both sides
    name_probes = ["ok", "", "a\nb", "a\x85b", 1, None, True,
                   "x" * 1024, "x" * 1025]

    # Remaining fields: free-text/path/needle shapes and free-form
    # values, probed by their own suites. The exact pattern set is
    # pinned so any shape change (incl. gaining an enum/const/
    # propertyNames) fails here and forces real probes above.
    # Sibling audit (settle248): the nonblank pattern is the
    # explicit non-Python-whitespace class, not \S -- ECMA \S
    # accepts \x85/\x1c-\x1f (runtime strips them, so a path of
    # only those is blank) and rejects \ufeff (runtime accepts
    # it as a path). What remains runtime-only stricter, by
    # class: paths reject NUL; needles reject invisible-only
    # text (category-based, not a pattern); archive globs add
    # path rules; urls add host/port/backslash parser rules
    # (noted in their schema descriptions); regex fields add
    # compile/trivial guards; json free-form values reject
    # non-JSON Python objects inline (a JSON file cannot carry
    # them). None of those is schema-stricter than runtime.
    nonblank = {r"[^\t\n\u000b\u000c\r \u001c-\u001f\u0085"
                r"\u00a0\u1680\u2000-\u200a\u2028\u2029\u202f"
                r"\u205f\u3000]"}
    exempt = {}
    for ctype, fields in {
            "file": ["path", "contains", "not_contains"],
            "command": ["command", "cwd", "stdout_contains",
                        "stderr_contains", "stdout_not_contains",
                        "stderr_not_contains"],
            "git": ["path"],
            "image": ["path"],
            "screenshot": ["path", "chromium_path", "baseline"],
            "video": ["path"],
            "video-score": ["path"],
            "diff": ["before", "after"],
            "audio": ["path"],
            "url": ["contains", "not_contains"],
            "json": ["path", "not_contains"],
            "text": ["path", "contains", "not_contains",
                     "sections", "title"],
            "document": ["path", "contains", "not_contains",
                         "sections", "title"],
            "data": ["path", "columns", "no_nulls_in",
                     "not_contains"],
            # member-path globs: path rules (no backslash/..,
            # trivial-wildcard, cross-field) are runtime-only,
            # like other needle fields; shape pinned here
            "archive": ["path", "contains", "not_contains"],
    }.items():
        for field_name in fields:
            exempt[(ctype, field_name)] = nonblank
    exempt.update({
        # url prefix only; host/port/parser rules are
        # runtime-only and noted in the schema descriptions
        ("screenshot", "url"):
            {r"^(?:[Hh][Tt][Tt][Pp][Ss]?://|[Ff][Ii][Ll][Ee]:)"},
        ("url", "url"): {"^[Hh][Tt][Tt][Pp][Ss]?://"},
        # free-form / annotation-only (format: regex)
        ("json", "data"): set(),
        ("json", "key"): set(),
        ("json", "equals"): set(),
        ("data", "equals"): set(),
        ("json", "contains"): set(),
        ("text", "text"): set(),
        ("text", "regex"): set(),
        ("document", "regex"): set(),
    })

    mismatches = []
    seen_probed, seen_exempt = set(), set()
    for ctype, branch in _branches().items():
        for field_name, spec in branch["properties"].items():
            if field_name == "type":
                continue  # branch const, pinned by fields test
            unknown = spec_keywords(spec) - known - {"format"}
            if unknown and (ctype, field_name) not in pattern_probes:
                mismatches.append(
                    (ctype, field_name, "unknown schema keywords",
                     sorted(unknown)))
                continue
            if field_name == "name":
                probes = name_probes
                seen_probed.add((ctype, field_name))
            elif (ctype, field_name) in pattern_probes:
                probes = pattern_probes[(ctype, field_name)]
                seen_probed.add((ctype, field_name))
            elif spec.get("type") in ("integer", "number"):
                step = 1 if spec["type"] == "integer" else 0.5
                probes = [True, "x"]
                for key in ("minimum", "exclusiveMinimum",
                            "maximum", "exclusiveMaximum"):
                    if key in spec:
                        probes += [spec[key] - step, spec[key],
                                   spec[key] + step]
                if len(probes) == 2:  # unbounded number
                    probes += [-1, 0, 1]
                seen_probed.add((ctype, field_name))
            elif spec.get("type") == "boolean" or "const" in spec:
                probes = [True, False, 0, 1, "true"]
                seen_probed.add((ctype, field_name))
            elif "enum" in spec:
                probes = list(spec["enum"]) + ["bogus", 1]
                seen_probed.add((ctype, field_name))
            elif (ctype, field_name) in exempt:
                seen_exempt.add((ctype, field_name))
                if spec_patterns(spec) != exempt[(ctype, field_name)] \
                        or spec_keywords(spec) & {
                            "enum", "const", "propertyNames"}:
                    mismatches.append(
                        (ctype, field_name,
                         "exempt field shape changed; add probes",
                         {k: spec[k] for k in spec
                          if k != "description"}))
                continue
            else:
                mismatches.append(
                    (ctype, field_name,
                     "uncovered field; add probes or an exemption",
                     {k: spec[k] for k in spec
                      if k != "description"}))
                continue
            for value in probes:
                check = dict(base[ctype], **{field_name: value})
                if ctype == "screenshot" and field_name in (
                        "viewport_width", "viewport_height", "wait_ms",
                        "timeout", "chromium_path", "expect_status",
                        "viewports", "require_text",
                        "no_console_errors",
                        "no_horizontal_overflow",
                        "no_clipped_elements", "no_overlap"):
                    check = {"type": "screenshot",
                             "url": "https://example.com",
                             field_name: value}
                if ctype == "command" and \
                        field_name == "expect_runner":
                    # Combo rule: expect_runner is only meaningful
                    # beside a test-count bound; probe paired so the
                    # enum itself is what is compared.
                    check["min_tests_passed"] = 1
                if ctype == "data" and (
                        field_name in ("max_rows", "query", "params",
                                       "equals")
                        or (field_name == "format"
                            and isinstance(value, str)
                            and value.strip().lower() == "sqlite")):
                    # sqlite-only fields (and format: sqlite, which
                    # requires a query): probe on a sqlite base so
                    # the field bound is what is compared, not the
                    # sqlite-only combo rule.
                    check["path"] = "app.db"
                    if field_name != "format":
                        check["format"] = "sqlite"
                    if field_name != "query":
                        check["query"] = "select id from t"
                if field_name == "allow_placeholders_in_code":
                    # Combo rule: the code exemption needs the
                    # placeholder gate; probe paired so the
                    # boolean itself is what is compared.
                    check["no_placeholders"] = True
                if ctype == "diff" and (
                        (field_name, value) in (
                            ("max_mean_diff", 255),
                            ("max_changed_fraction", 1))):
                    # Trivial-max combo rule: the endpoint alone is
                    # rejected, paired with a positive min bound it
                    # is the documented prove-a-change form. Probe
                    # the endpoint paired so the single-field bound
                    # is what is compared.
                    check["min_mean_diff"] = 1
                if runtime_ok(check) != schema_ok(spec, value):
                    mismatches.append(
                        (ctype, field_name, value,
                         "runtime accepts" if runtime_ok(check)
                         else "runtime rejects",
                         {k: spec[k] for k in spec
                          if k != "description"}))
    # Stale probe/exemption entries must not linger unused.
    for key in sorted(set(pattern_probes) - seen_probed):
        mismatches.append((key, "pattern probes for missing field"))
    for key in sorted(set(exempt) - seen_exempt):
        mismatches.append((key, "exemption for missing field"))
    assert not mismatches, mismatches


def test_example_claims_parse():
    from showproof.claim import load_claim
    for name in ("01-code-task", "02-video-task", "03-web-task",
                 "04-composed-task"):
        load_claim(os.path.join(ROOT, "examples", f"{name}.claim.json"))


# ------------------------------------------------------------ freshness --

def test_fresh_types_agree_everywhere():
    from showproof.explain import FRESH_TYPES as explain_fresh
    from showproof.strength import FRESH_TYPES as strength_fresh
    # every file-backed type, archive included; command/git/url
    # produce or fetch their evidence and carry no freshness field
    want = {"file", "image", "screenshot", "video", "video-score",
            "diff", "audio", "document", "data", "text", "json",
            "archive"}
    assert explain_fresh == want, explain_fresh
    assert strength_fresh == want, strength_fresh
    assert want | {"command", "git", "url"} == set(CHECK_TYPES)
    # every fresh type really carries the field in the runtime
    # and in the schema; no other type does in either
    branches = _branches()
    for ctype in CHECK_TYPES:
        assert ("max_age_seconds" in _FIELDS[ctype]) == \
            (ctype in want), ctype
        assert ("max_age_seconds" in branches[ctype]["properties"]) \
            == (ctype in want), ctype


def test_video_score_stale_evidence_fails():
    d = _tmp()
    path = _write(d, "old.mp4", b"not really a video")
    old = time.time() - 86400
    os.utime(path, (old, old))
    result = run_check({"type": "video-score", "path": "old.mp4",
                        "min_score": 0, "max_age_seconds": 60},
                       base_dir=d)
    assert not result.passed
    assert any("stale evidence" in f for f in result.failures), \
        result.failures


def test_lint_and_strength_count_text_json_freshness():
    from showproof.explain import lint_claim
    from showproof.strength import proof_strength
    claim = parse_claim({"task": "t", "checks": [
        {"type": "text", "path": "a.txt", "contains": "hello"}]})
    messages = " | ".join(w["message"] for w in lint_claim(claim))
    assert "freshness" in messages, messages
    fresh = proof_strength(claim)["components"]["freshness"]
    assert fresh["points"] == 0, fresh


def test_video_max_width_height_enforced():
    if not FFMPEG:
        return
    d = _tmp()
    video = os.path.join(d, "v.mp4")
    subprocess.run(
        [FFMPEG, "-hide_banner", "-loglevel", "error", "-y",
         "-f", "lavfi", "-i", "testsrc=size=128x96:rate=10:duration=1",
         "-c:v", "libx264", "-pix_fmt", "yuv420p", video],
        check=True, capture_output=True)
    ok = run_check({"type": "video", "path": "v.mp4",
                    "max_width": 128, "max_height": 96}, base_dir=d)
    assert ok.passed, ok.failures
    bad = run_check({"type": "video", "path": "v.mp4",
                     "max_width": 64}, base_dir=d)
    assert not bad.passed
    assert any("max 64" in f for f in bad.failures), bad.failures


# ------------------------------------------------------------- verify-dir --

def test_verify_dir_bundle_and_error_claim_reported():
    d = _tmp()
    claims = os.path.join(d, "claims")
    _write(claims, "note.txt", "hello proof\n")
    _claim_file(claims, "a.claim.json", [
        {"type": "file", "path": "note.txt", "contains": "hello"}])
    _write(claims, "broken.claim.json", "{not json")
    bundle = os.path.join(d, "bundle")
    junit = os.path.join(bundle, "junit.xml")
    code = cli_main(["verify-dir", claims, "--bundle", bundle,
                     "--junit", junit, "--no-history"])
    assert code == 2, code
    # claims-dir mode must produce the HTML bundle, not just junit
    for name in ("index.html", "receipt.json", "receipt.md",
                 "junit.xml"):
        assert os.path.isfile(os.path.join(bundle, name)), name
    receipt = json.load(open(os.path.join(bundle, "receipt.json")))
    assert receipt["verdict"] == "FAIL", receipt["verdict"]
    names = [c["name"] for c in receipt["checks"]]
    assert any("broken.claim.json" in n for n in names), names
    assert "broken.claim.json" in open(junit).read()


# ------------------------------------------------------------ GitHub Action --

def _action_verify_script():
    """Extract the composite action's Verify-step bash (no yaml dep)."""
    lines = _read("action.yml").splitlines()
    start = next(i for i, ln in enumerate(lines) if "id: check" in ln)
    run_at = next(i for i in range(start, len(lines))
                  if lines[i].strip() == "run: |")
    script = []
    for ln in lines[run_at + 1:]:
        if ln.strip() and not ln.startswith("        "):
            break
        script.append(ln[8:] if ln.startswith("        ") else ln)
    return "\n".join(script)


def _run_action_step(directory, **env):
    shim = os.path.join(directory, "bin")
    os.makedirs(shim, exist_ok=True)
    _write(shim, "showproof",
           f'#!/bin/sh\nexec "{sys.executable}" -m showproof "$@"\n')
    os.chmod(os.path.join(shim, "showproof"), 0o755)
    output = os.path.join(directory, "github-output.txt")
    summary = os.path.join(directory, "github-summary.md")
    open(output, "w").close()
    open(summary, "w").close()
    full_env = dict(
        os.environ,
        PATH=shim + os.pathsep + os.environ["PATH"],
        PYTHONPATH=os.path.join(ROOT, "src"),
        GITHUB_OUTPUT=output, GITHUB_STEP_SUMMARY=summary,
        CLAIM="", CLAIMS_DIR="", BUNDLE_DIR="", MAX_AGE="",
        MIN_STRENGTH="", PROVE="false", LIGHT="false")
    full_env.update(env)
    proc = subprocess.run(["bash", "-c", _action_verify_script()],
                          env=full_env, cwd=directory,
                          capture_output=True, text=True)
    outputs = dict(ln.split("=", 1) for ln in
                   open(output).read().splitlines() if "=" in ln)
    # strength/strength-gate outputs (loop193) are asserted
    # there; this round's exact dicts pin verdict/exit-code.
    outputs.pop("strength", None)
    outputs.pop("strength-gate", None)
    return proc, outputs


def test_action_verify_step_pass_fail_and_claims_dir():
    d = _tmp()
    _write(d, "note.txt", "hello proof\n")
    _claim_file(d, "claim.json", [
        {"type": "file", "path": "note.txt", "contains": "hello"}])
    _claim_file(d, "false.claim.json", [
        {"type": "file", "path": "nope.txt"}])

    bundle = os.path.join(d, "evidence-pass")
    proc, out = _run_action_step(
        d, CLAIM=os.path.join(d, "claim.json"), BUNDLE_DIR=bundle)
    assert proc.returncode == 0, proc.stderr
    assert out == {"verdict": "PASS", "exit-code": "0"}, out
    assert os.path.isfile(os.path.join(bundle, "index.html"))
    assert os.path.isfile(os.path.join(bundle, "junit.xml"))

    bundle = os.path.join(d, "evidence-fail")
    proc, out = _run_action_step(
        d, CLAIM=os.path.join(d, "false.claim.json"), BUNDLE_DIR=bundle)
    assert out == {"verdict": "FAIL", "exit-code": "1"}, out
    assert os.path.isfile(os.path.join(bundle, "index.html"))

    # claims-dir: bundle must contain the HTML receipt, not only junit
    bundle = os.path.join(d, "evidence-dir")
    proc, out = _run_action_step(d, CLAIMS_DIR=d, BUNDLE_DIR=bundle)
    assert out["verdict"] == "FAIL", out  # false.claim.json is in d
    assert os.path.isfile(os.path.join(bundle, "index.html"))
    assert os.path.isfile(os.path.join(bundle, "junit.xml"))


def test_action_verify_step_rejects_empty_inputs():
    d = _tmp()
    _claim_file(d, "claim.json", [{"type": "file", "path": "x"}])
    _, out = _run_action_step(
        d, CLAIM=os.path.join(d, "claim.json"), BUNDLE_DIR="")
    assert out == {"verdict": "FAIL", "exit-code": "2"}, out
    _, out = _run_action_step(d, BUNDLE_DIR=os.path.join(d, "b"))
    assert out == {"verdict": "FAIL", "exit-code": "2"}, out


def test_action_manifest_shape():
    action = _read("action.yml")
    # exit-code is a declared output, not just a step output
    assert re.search(r"^  exit-code:\n", action, re.M)
    assert "steps.check.outputs.exit-code" in action
    # ffmpeg install honours the input on every runner OS
    for os_name in ("Linux", "macOS", "Windows"):
        assert f"runner.os == '{os_name}'" in action, os_name
    # final fail step runs even if the upload step failed
    assert "if: always() && steps.check.outputs.verdict == 'FAIL'" \
        in action


def test_ci_smoke_claim_paths_and_action_job():
    ci = _read(os.path.join(".github", "workflows", "ci.yml"))
    # claim paths resolve relative to the claim file (smoke/), so the
    # smoke claim must not repeat the smoke/ prefix
    assert '"path": "smoke/note.txt"' not in ci
    assert '"path": "smoke/demo.mp4"' not in ci
    assert '"path": "note.txt"' in ci
    assert '"path": "demo.mp4"' in ci
    assert "testsrc2" in ci  # non-blank at every sampled frame
    # the composite action is exercised by CI itself
    assert "uses: ./" in ci
    assert "steps.pass.outputs.verdict" in ci
    assert "steps.fail.outputs.exit-code" in ci


def test_release_workflow_order_and_notes():
    release = _read(os.path.join(".github", "workflows", "release.yml"))
    # GitHub release only after PyPI publish succeeds
    assert "needs: [build, publish-pypi]" in release
    # changelog heading match is literal, not a regex over the version
    assert 'index($0, "## [" ver "]")' in release


# -------------------------------------------------------------- pre-commit --

def test_precommit_hook_manifest_matches_default_claim_name():
    manifest = _read(".pre-commit-hooks.yaml")
    patterns = re.findall(r"files: '([^']+)'", manifest)
    assert len(patterns) == 2, patterns
    for pattern in patterns:
        rx = re.compile(pattern)
        for name in ("claim.json", "x.claim.json", "dir/claim.yaml",
                     "dir/a.claim.yml"):
            assert rx.search(name), (pattern, name)
        for name in ("myclaim.json", "claims.json", "claim.json.bak",
                     "dir/claim.txt"):
            assert not rx.search(name), (pattern, name)
    # entry points the manifest names exist in pyproject
    pyproject = _read("pyproject.toml")
    assert 'showproof-precommit = "showproof.precommit:main"' in pyproject


def test_precommit_value_flags_and_worst_code():
    d = _tmp()
    _write(d, "note.txt", "hello\n")
    good = _claim_file(d, "good.claim.json", [
        {"type": "file", "path": "note.txt", "contains": "hello"}])
    bad = _claim_file(d, "bad.claim.json", [
        {"type": "file", "path": "nope.txt"}])
    # --bundle/--jobs values are flag values, not claim filenames
    bundle = os.path.join(d, "evidence")
    assert precommit_main(
        ["--bundle", bundle, "--jobs", "2", good]) == 0
    assert os.path.isfile(os.path.join(bundle, "index.html"))
    assert precommit_main(
        ["--max-age-seconds=3600", good]) == 0
    # fail (1) and error (2) precedence, all claims still run
    assert precommit_main([good, bad]) == 1
    assert precommit_main([bad, os.path.join(d, "missing.claim.json")]) == 2
    # unknown flag: clean exit 2, not a SystemExit escaping the loop
    assert precommit_main(["--nope", good]) == 2
    # no filenames: tracked claims are discovered from the git
    # index (always_run, loop119), so this must run somewhere with
    # no tracked claims -- from the repo root it would judge this
    # repo's own claims. A fresh tmp dir is not enough (loop242):
    # with TMPDIR inside a repo it is inside one too, and only
    # cwd-relative ls-files kept this green. Run outside any repo.
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from conftest import make_non_repo_dir
    outside = str(make_non_repo_dir())
    cwd = os.getcwd()
    os.chdir(outside)
    try:
        assert precommit_main([]) == 2
    finally:
        os.chdir(cwd)
        shutil.rmtree(outside, ignore_errors=True)


def test_precommit_lint_mode():
    d = _tmp()
    _write(d, "note.txt", "hello\n")
    claim = _claim_file(d, "claim.json", [
        {"type": "file", "path": "note.txt", "contains": "hello"}])
    # weak claim (no freshness limit) -> lint warnings -> exit 1
    assert precommit_lint([claim]) == 1
    # check-only flags on the lint hook are a named config error
    assert precommit_lint(
        ["--max-age-seconds", "60", claim]) == 2
    # --lint in consumer args must not downgrade the check hook
    # to lint (loop89): it is a named config error there.
    assert precommit_main(["--lint", claim]) == 2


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
