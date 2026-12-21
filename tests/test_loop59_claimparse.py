"""Loop-59 adversarial QA: claim parsing round 3.

Found and fixed this round:

- Claim JSON was laxer than evidence JSON: NaN/Infinity constants,
  1e999 (overflow to inf), 1e-999 (underflow to 0.0) and lone
  surrogates ("\\ud800") all loaded. equals: NaN/Infinity/1e999
  slipped through the one non-finite-scan exemption, and a
  surrogate path/name loaded, then crashed the runner with a bare
  UnicodeEncodeError. Inline parse_claim data had the same holes.
- Huge ints (10**400) crashed validation with a bare OverflowError
  from math.isfinite() in timeout / min_stdev /
  max_changed_fraction (max_age was fixed in an earlier round),
  and aspect_ratio / min_fps / max_fps huge ints crashed the
  runner's float() conversion instead of failing validation.
- YAML block scalar indent digit 0 (|0) parsed with a meaning no
  YAML reader gives it (spec digit is 1-9), and YAML floats
  underflowing to zero (1e-999) silently became 0.0.

Attacked and found sound (pinned below): anchors/aliases/merge
keys/tags/multi-doc, Norway booleans (loud where a string is
expected, documented YAML 1.1 where a bool is), sexagesimal and
timestamp plain scalars staying strings, duplicate keys at every
level, include cycles (self/mutual/symlink), include of a
directory/FIFO, ~ and $HOME in include paths not expanding,
duplicate check names across includes (diffed by occurrence),
schema/runtime field parity, and strict type coercion.

Run: pytest tests/test_loop59_claimparse.py
"""
import json
import os
import sys
import time

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.claim import (  # noqa: E402
    CHECK_TYPES, _COMMON, _FIELDS, ClaimError, _parse_yaml,
    load_claim, parse_claim)

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
FILE_CHECK = {"type": "file", "path": "out.txt", "min_bytes": 1}
HUGE = 10 ** 400


def _write(tmp_path, name, data):
    path = tmp_path / name
    if isinstance(data, bytes):
        path.write_bytes(data)
    else:
        path.write_text(data)
    return str(path)


def _claim(checks, **top):
    return {"task": "t", "checks": checks, **top}


# ------------------------------------------------- strict claim JSON

@pytest.mark.parametrize("number", ["NaN", "Infinity", "-Infinity",
                                    "1e999", "-1e999", "1e-999"])
def test_json_nonfinite_and_underflow_rejected_everywhere(
        tmp_path, number):
    # equals was the hole: the non-finite scan exempted it, so an
    # invalid-JSON claim loaded and could never match evidence.
    for text in (
            '{"checks":[{"type":"json","path":"x.json","key":"k",'
            f'"equals":{number}}}]}}',
            '{"checks":[{"type":"json","path":"x.json","key":"k",'
            f'"equals":{{"nested":[{number}]}}}}]}}',
            f'{{"max_age_seconds":{number},"checks":'
            '[{"type":"file","path":"x","min_bytes":1}]}'):
        with pytest.raises(ClaimError):
            load_claim(_write(tmp_path, "c.json", text))
    # Extensionless sniffing must not reinterpret it as YAML either.
    with pytest.raises(ClaimError):
        load_claim(_write(
            tmp_path, "claim",
            '{"checks":[{"type":"json","path":"x","key":"k",'
            f'"equals":{number}}}]}}'))


def test_json_zero_spellings_still_load(tmp_path):
    claim = load_claim(_write(
        tmp_path, "c.json",
        '{"checks":[{"type":"json","path":"x.json","key":"k",'
        '"equals":0.0e999},{"type":"file","path":"x",'
        '"min_bytes":-0}]}'))
    assert claim.checks[0]["equals"] == 0.0
    assert claim.checks[1]["min_bytes"] == 0


@pytest.mark.parametrize("text", [
    r'{"checks":[{"type":"file","path":"out\ud800.txt","min_bytes":1}]}',
    r'{"checks":[{"type":"file","path":"x","name":"bad\ud800","min_bytes":1}]}',
    r'{"checks":[{"type":"file","path":"x","contains":"bad\udc00"}]}',
    r'{"checks":[{"type":"json","path":"x","key":"k","equals":{"\ud800":1}}]}',
    r'{"task":"bad\ud800","checks":[{"type":"file","path":"x","min_bytes":1}]}',
])
def test_json_lone_surrogates_rejected(tmp_path, text):
    with pytest.raises(ClaimError, match="surrogate"):
        load_claim(_write(tmp_path, "c.json", text))


def test_json_surrogate_pair_and_literal_escape_still_load(tmp_path):
    claim = load_claim(_write(
        tmp_path, "c.json",
        r'{"checks":[{"type":"file","path":"x","name":"ok\ud83d\ude00",'
        r'"contains":"\\ud800"}]}'))
    assert claim.checks[0]["name"] == "ok\U0001f600"
    assert claim.checks[0]["contains"] == "\\ud800"


def test_inline_nonfinite_equals_and_surrogates_rejected():
    for equals in (float("nan"), float("inf"), {"a": [float("-inf")]}):
        with pytest.raises(ClaimError, match="finite"):
            parse_claim(_claim([{"type": "json", "path": "x.json",
                                 "key": "k", "equals": equals}]))
    for data in (
            _claim([dict(FILE_CHECK, name="bad\ud800")]),
            _claim([{"type": "json", "path": "x", "key": "k",
                     "equals": "bad\ud800"}]),
            _claim([{"type": "json", "path": "x", "key": "k",
                     "equals": {"bad\ud800": 1}}]),
            _claim([FILE_CHECK], task="bad\ud800")):
        with pytest.raises(ClaimError, match="surrogate"):
            parse_claim(data)
    # equals: null stays the one legitimate null.
    parse_claim(_claim([{"type": "json", "path": "x.json",
                         "key": "k", "equals": None}]))


# ------------------------------------------------------- huge numbers

@pytest.mark.parametrize("check", [
    {"type": "command", "command": "true", "timeout": HUGE},
    {"type": "url", "url": "http://x.test/", "timeout": HUGE},
    {"type": "audio", "path": "x.wav", "timeout": HUGE},
    {"type": "video-score", "path": "x.mp4", "min_score": 1,
     "timeout": HUGE},
    {"type": "screenshot", "url": "http://x.test/",
     "timeout": HUGE},
    {"type": "screenshot", "path": "x.png", "baseline": "b.png",
     "max_changed_fraction": HUGE},
    {"type": "video", "path": "x.mp4", "aspect_ratio": HUGE},
    {"type": "video", "path": "x.mp4",
     "aspect_ratio": "9" * 400 + ":16"},
    {"type": "video", "path": "x.mp4", "min_fps": HUGE},
    {"type": "video", "path": "x.mp4", "max_fps": HUGE},
])
def test_huge_int_is_claim_error_not_overflow_crash(check):
    with pytest.raises(ClaimError):
        parse_claim(_claim([check]))


def test_huge_int_bounds_that_fail_closed_still_load():
    # Superseded in loop297: comparisons against these are exact
    # in Python, but proof_strength float-converts every bound,
    # so min_stdev/min_bytes of 10**400 crashed lint/check/badge
    # with a bare OverflowError. Bounds past float range are
    # claim errors now; exact big integers survive only in
    # json equals/data/contains.
    with pytest.raises(ClaimError):
        parse_claim(_claim([{"type": "image", "path": "x.png",
                             "min_stdev": HUGE}]))
    with pytest.raises(ClaimError):
        parse_claim(_claim([{"type": "file", "path": "x",
                             "min_bytes": HUGE}]))


def test_huge_int_via_yaml_and_json_files(tmp_path):
    with pytest.raises(ClaimError):
        load_claim(_write(
            tmp_path, "c.yaml",
            "checks:\n  - type: command\n    command: 'true'\n"
            f"    timeout: {'9' * 400}\n"))
    with pytest.raises(ClaimError):
        load_claim(_write(
            tmp_path, "c.json",
            '{"checks":[{"type":"command","command":"true",'
            f'"timeout":{"9" * 400}}}]}}'))


# ------------------------------------------------------------- YAML

def test_yaml_block_scalar_indent_digit_zero_rejected(tmp_path):
    for header in ("|0", ">0", "|-0", "|0-", ">+0"):
        with pytest.raises(ClaimError, match="block scalar"):
            load_claim(_write(
                tmp_path, "c.yaml",
                f"task: {header}\n  hi\nchecks:\n"
                "  - type: file\n    path: x\n    min_bytes: 1\n"))
    # 1-9 still work, with and without chomping.
    for header, body in (("|2", "  hi"), (">-2", "  hi"),
                         ("|1", " hi")):
        data = _parse_yaml(f"task: {header}\n{body}\nchecks: []\n",
                           "t.yaml")
        assert data["task"].strip() == "hi"


def test_yaml_float_underflow_rejected(tmp_path):
    for token in ("1e-999", "-1.5e-999", "0.1e-999"):
        with pytest.raises(ClaimError, match="underflows"):
            _parse_yaml(f"a: {token}\n", "t.yaml")
    assert _parse_yaml("a: 0.0e999\n", "t.yaml") == {"a": 0.0}
    assert _parse_yaml("a: 1e-320\n", "t.yaml")["a"] != 0.0


def test_yaml_attack_surface_stays_loud(tmp_path):
    bomb = 'a: &a ["lol"]\n' + "".join(
        f"{c}: &{c} [{','.join(['*' + chr(ord(c) - 1)] * 9)}]\n"
        for c in "bcdefghi") + "checks: *i\n"
    for text in (
            bomb,
            "checks: !!seq\n  - type: file\n",
            "checks:\n  - type: file\n    path: x\n"
            "    <<: {min_bytes: 1}\n",
            "task: one\n---\ntask: two\n",
            "task: t\nchecks: [a: 1, a: 2]\n",
            "'checks': []\nchecks: []\n",
            "task:\n\tchecks: []\n"):
        with pytest.raises(ClaimError):
            load_claim(_write(tmp_path, "c.yaml", text))


def test_yaml_plain_scalars_keep_literal_meaning():
    data = _parse_yaml(
        "a: 2026-12-14\nb: 1:30\nc: 0x10\nd: 0o17\ne: .5\n"
        "f: 1_000\ng: ~\nh: yes\ni: 'NO'\n", "t.yaml")
    assert data == {"a": "2026-12-14", "b": "1:30", "c": 16,
                    "d": 15, "e": 0.5, "f": 1000, "g": None,
                    "h": True, "i": "NO"}
    # Norway problem is loud where a string is expected...
    with pytest.raises(ClaimError, match="must be a string"):
        parse_claim(_parse_yaml(
            "checks:\n  - type: file\n    path: x\n"
            "    contains: NO\n", "t.yaml"))
    # ...and CRLF / BOM / block scalars behave.
    data = _parse_yaml("task: |\r\n  hi\r\nchecks: []\r\n", "t.yaml")
    assert data["task"] == "hi\n"


def test_yaml_bom_and_crlf_files(tmp_path):
    claim = load_claim(_write(
        tmp_path, "c.yaml",
        b"\xef\xbb\xbftask: t\r\nchecks:\r\n  - type: file\r\n"
        b"    path: x\r\n    min_bytes: 1\r\n"))
    assert claim.task == "t"
    with pytest.raises(ClaimError):
        load_claim(_write(
            tmp_path, "d.yaml",
            b"\xef\xbb\xbf\xef\xbb\xbftask: t\nchecks: []\n"))


# ------------------------------------------------------------ include

def _suite(tmp_path, rel, name="same"):
    path = tmp_path / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"task": "s", "checks": [
        {"type": "file", "path": "ev.txt", "min_bytes": 1,
         "name": name}]}))
    (path.parent / "ev.txt").write_text("hello")
    return path


def test_include_attacks_stay_loud(tmp_path):
    _suite(tmp_path, "sub/suite.json")
    (tmp_path / "loop.json").write_text(json.dumps(
        {"include": ["link.json"], "checks": []}))
    os.symlink(tmp_path / "loop.json", tmp_path / "link.json")
    os.mkfifo(tmp_path / "pipe.json")
    for entry in ("loop.json", "sub", "pipe.json", "~/suite.json",
                  "$HOME/suite.json", "missing.json"):
        with pytest.raises(ClaimError):
            load_claim(_write(tmp_path, "root.json", json.dumps(
                {"include": [entry], "checks": []})))
    # A claim file that is itself a FIFO/dir errors, never hangs.
    with pytest.raises(ClaimError):
        load_claim(str(tmp_path / "pipe.json"))
    with pytest.raises(ClaimError):
        load_claim(str(tmp_path / "sub"))


def test_include_ordering_and_duplicate_names(tmp_path):
    _suite(tmp_path, "sub/suite.json")
    _suite(tmp_path, "other/suite.json")
    claim = load_claim(_write(tmp_path, "root.json", json.dumps({
        "include": ["sub/suite.json", "other/suite.json"],
        "checks": [dict(FILE_CHECK, name="own")]})))
    # Included first, then own; identical names are kept and
    # diffed by occurrence downstream, paths rebased per suite.
    assert [c["name"] for c in claim.checks] == [
        "[suite] same", "[suite] same", "own"]
    assert claim.checks[0]["path"] != claim.checks[1]["path"]
    assert claim.checks[0]["path"].endswith(
        os.path.join("sub", "ev.txt"))


# ------------------------------------------------- schema / coercion

def test_schema_parity_fields_and_closed_objects():
    with open(os.path.join(ROOT, "claim.schema.json")) as fh:
        schema = json.load(fh)
    assert schema["$schema"].endswith("draft/2020-12/schema")
    assert schema["additionalProperties"] is False
    found = {}

    def walk(obj):
        if isinstance(obj, dict):
            props = obj.get("properties")
            if isinstance(props, dict) and isinstance(
                    props.get("type"), dict) \
                    and "const" in props["type"]:
                found[props["type"]["const"]] = obj
            for value in obj.values():
                walk(value)
        elif isinstance(obj, list):
            for value in obj:
                walk(value)

    walk(schema)
    assert sorted(found) == sorted(CHECK_TYPES)
    for ctype in CHECK_TYPES:
        sub = found[ctype]
        assert set(sub["properties"]) == _FIELDS[ctype] | _COMMON, \
            ctype
        assert sub["additionalProperties"] is False, ctype
        assert "type" in sub["required"], ctype


def test_coercion_traps_stay_loud():
    for check in (
            dict(FILE_CHECK, exists="true"),
            dict(FILE_CHECK, exists=1),
            dict(FILE_CHECK, min_bytes="5"),
            dict(FILE_CHECK, min_bytes=1.0),
            dict(FILE_CHECK, min_bytes=None),
            {"type": "command", "command": "true", "timeout": "5"},
            {"type": "file", "path": "", "min_bytes": 1},
            {"type": "file", "path": "   ", "min_bytes": 1}):
        with pytest.raises(ClaimError):
            parse_claim(_claim([check]))
    for data in ({"checks": []}, {"checks": {}}, {"checks": [None]},
                 "hello", 42, None):
        with pytest.raises(ClaimError):
            parse_claim(data)
    # Bare list shorthand still works.
    assert parse_claim([FILE_CHECK]).checks == [FILE_CHECK]


def test_ten_thousand_checks_parse_fast():
    data = _claim([dict(FILE_CHECK, name=f"c{i}")
                   for i in range(10000)])
    start = time.perf_counter()
    claim = parse_claim(data)
    assert len(claim.checks) == 10000
    assert time.perf_counter() - start < 5.0
