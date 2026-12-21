"""Loop-98 settle: audio_stream schema/runtime/docs parity.

Flagged drift: loop-84 made the disposition-default stream the
judged track (explicit audio_stream, including 0, wins), and
video-score gained audio_stream -- but the audio branch of
claim.schema.json still advertised "(default 0)", and explain
described audio_stream as an assertion ("audio_stream is 0 /
the audio_stream is something else") instead of a selector.

This file pins the settled state both directions:
- parser fields == schema properties for every check type
  (no video_stream/selected-stream field exists on either side);
- audio_stream boundary values agree runtime vs schema, except
  the one gap JSON Schema cannot express: type "integer" accepts
  1.0 (a mathematical integer), the runtime rejects float 1.0;
- the named neighbours (screenshot/url expect_status, data
  format pattern, hyphenated url method, command
  stdout/stderr_not_contains) agree runtime vs schema;
- docs/claim-format.md field tables carry audio_stream on both
  audio and video-score with the disposition-default wording,
  and no surface still says the default is stream 0;
- explain names the judged track (explicit 0 included) and the
  missing-stream failure; strength treats audio_stream as a
  selector (no specificity for naming a track); lint survives
  a huge ordinal; the MCP builtin verifier fail-closes audio
  and video-score checks carrying audio_stream (it implements
  neither type) instead of silently ignoring the selector.
"""
import importlib.util
import json
import os
import re
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

from showproof.claim import (  # noqa: E402
    CHECK_TYPES, _COMMON, _FIELDS, ClaimError, parse_claim)
from showproof.explain import explain_claim, lint_claim  # noqa: E402
from showproof.strength import proof_strength  # noqa: E402

_spec = importlib.util.spec_from_file_location(
    "loop76_schema", os.path.join(ROOT, "tests",
                                  "test_loop76_schema.py"))
_loop76 = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_loop76)
schema_ok = _loop76.schema_ok


def _schema():
    with open(os.path.join(ROOT, "claim.schema.json"),
              encoding="utf-8") as fh:
        return json.load(fh)


def _branches():
    items = _schema()["properties"]["checks"]["items"]["oneOf"]
    return {b["properties"]["type"]["const"]: b for b in items}


def _runtime_ok(check):
    try:
        parse_claim({"task": "t", "checks": [check]})
    except ClaimError:
        return False
    return True


def _probe(cases):
    schema = _schema()
    mismatches = []
    for name, check, want in cases:
        claim = {"task": "t", "checks": [check]}
        runtime, editor = _runtime_ok(check), schema_ok(schema, claim)
        if runtime != want or editor != want:
            mismatches.append((name, f"want={want}",
                               f"runtime={runtime}",
                               f"schema={editor}"))
    assert not mismatches, mismatches


def test_parser_fields_equal_schema_properties_all_types():
    branches = _branches()
    assert set(branches) == set(CHECK_TYPES)
    for ctype in CHECK_TYPES:
        assert set(branches[ctype]["properties"]) == \
            _FIELDS[ctype] | _COMMON, ctype
    # No selected-stream field on either side: video judges the
    # disposition-default stream with no claim knob, and naming
    # one is an unknown-field error, not a silent no-op.
    for ctype in CHECK_TYPES:
        assert "video_stream" not in _FIELDS[ctype]
        assert "video_stream" not in branches[ctype]["properties"]
    _probe([("video video_stream",
             {"type": "video", "path": "v.mp4", "video_stream": 0},
             False),
            ("audio video_stream",
             {"type": "audio", "path": "a.mp4", "video_stream": 0},
             False)])


@pytest.mark.parametrize("base", [
    {"type": "audio", "path": "a.mp4"},
    {"type": "video-score", "path": "v.mp4", "min_score": 80},
])
def test_audio_stream_boundaries_runtime_vs_schema(base):
    cases = [(f"audio_stream={value!r}",
              {**base, "audio_stream": value}, want)
             for value, want in (
                 (-1, False), (0, True), (1, True), (1.5, False),
                 (True, False), ("0", False), (None, False),
                 (10 ** 30, True))]
    _probe(cases)
    # Known inexpressible gap, pinned: JSON Schema "integer"
    # accepts 1.0; the runtime rejects a float ordinal. The
    # schema must not be "fixed" into rejecting plain 1.
    claim = {"task": "t", "checks": [{**base, "audio_stream": 1.0}]}
    assert not _runtime_ok(claim["checks"][0])
    assert schema_ok(_schema(), claim)
    spec = _branches()[base["type"]]["properties"]["audio_stream"]
    assert spec["type"] == "integer" and spec["minimum"] == 0
    assert "disposition-default" in spec["description"]
    assert "default 0" not in spec["description"]


def test_named_neighbour_fields_runtime_vs_schema():
    cases = []
    for value, want in ((99, False), (100, True), (599, True),
                        (600, False), (True, False), ("200", False),
                        (None, False)):
        cases.append((f"screenshot expect_status={value!r}",
                      {"type": "screenshot",
                       "url": "https://example.com",
                       "expect_status": value}, want))
        cases.append((f"url expect_status={value!r}",
                      {"type": "url", "url": "https://example.com",
                       "expect_status": value}, want))
    cases.append(("screenshot expect_status without url",
                  {"type": "screenshot", "path": "a.png",
                   "expect_status": 200}, False))
    for value, want in (("csv", True), ("CSV", True),
                        (" csv ", True), ("\tjsonl\n", True),
                        ("ndjson", True), ("NDJSON", True),
                        ("parquet", False), ("", False),
                        ("c sv", False)):
        cases.append((f"data format={value!r}",
                      {"type": "data", "path": "d.csv",
                       "format": value}, want))
    for value, want in (("GET", True), ("get", True),
                        ("M-SEARCH", True), ("GET-", True),
                        ("-GET", False), ("G_T", False),
                        ("123", False), ("", False)):
        cases.append((f"url method={value!r}",
                      {"type": "url", "url": "https://example.com",
                       "method": value}, want))
    for field_name in ("stdout_not_contains",
                       "stderr_not_contains"):
        for value, want in (("x", True), (["x", "y"], True),
                            ("", False), ([""], False),
                            ([], False), (" ", False),
                            (123, False), (None, False)):
            cases.append((f"command {field_name}={value!r}",
                          {"type": "command", "command": "true",
                           field_name: value}, want))
    _probe(cases)


def test_docs_tables_carry_audio_stream_disposition_default():
    with open(os.path.join(ROOT, "docs", "claim-format.md"),
              encoding="utf-8") as fh:
        docs = fh.read()
    sections = {}
    parts = re.split(r"\n## `([^`]+)`\n", docs)
    for i in range(1, len(parts), 2):
        sections[parts[i]] = parts[i + 1]
    for ctype in ("audio", "video-score"):
        rows = [line for line in sections[ctype].splitlines()
                if line.startswith("| `audio_stream`")]
        assert len(rows) == 1, (ctype, rows)
        assert "disposition-default" in rows[0], (ctype, rows[0])
        assert "default stream" in rows[0], (ctype, rows[0])
    assert "(default 0)" not in docs
    with open(os.path.join(ROOT, "claim.schema.json"),
              encoding="utf-8") as fh:
        assert "(default 0)" not in fh.read()


def test_explain_names_judged_track_including_explicit_zero():
    for check in ({"type": "audio", "path": "a.mp4",
                   "audio_stream": 0},
                  {"type": "video-score", "path": "v.mp4",
                   "min_score": 80, "audio_stream": 0}):
        claim = parse_claim({"task": "t", "checks": [check]})
        explained = explain_claim(claim)["checks"][0]
        will = " ".join(explained["will_verify"])
        could = " ".join(explained["could_fail"])
        assert "audio stream 0" in will, explained
        assert "disposition-default" in will, explained
        assert "no audio stream 0" in could, explained
        # Selector, not assertion: the old wording claimed the
        # file's stream "is" something else on failure.
        assert "audio_stream is" not in will, explained
        assert "something else" not in could, explained


def test_strength_and_lint_treat_audio_stream_as_selector():
    plain = parse_claim({"task": "t", "checks": [
        {"type": "audio", "path": "a.mp4", "min_lufs": -20}]})
    pinned = parse_claim({"task": "t", "checks": [
        {"type": "audio", "path": "a.mp4", "min_lufs": -20,
         "audio_stream": 0}]})
    # Naming a track asserts nothing about its content: no
    # specificity (and no falsy-0 trap either way).
    assert proof_strength(pinned)["score"] == \
        proof_strength(plain)["score"]
    huge = parse_claim({"task": "t", "checks": [
        {"type": "audio", "path": "a.mp4",
         "audio_stream": 10 ** 30}]})
    assert lint_claim(huge) is not None
    assert explain_claim(huge)["checks"][0]["will_verify"]


def test_mcp_builtin_fail_closes_audio_stream_checks():
    from showproof import mcp
    for check in ({"type": "audio", "path": "a.mp4",
                   "audio_stream": 0},
                  {"type": "audio", "path": "a.mp4",
                   "audio_stream": 10 ** 30},
                  {"type": "video-score", "path": "v.mp4",
                   "min_score": 80, "audio_stream": 0}):
        result = mcp._builtin_verify(
            {"task": "t", "checks": [check]})
        assert result["verdict"] == "FAIL", result
        assert result["checks"][0]["pass"] is False
        assert "builtin verifier cannot verify" in \
            result["checks"][0]["detail"], result
