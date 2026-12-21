"""Loop-199 adversarial tests: text/json/diff round 6.

Bugs exposed and fixed here:
- Bidi logical-order split: "SE\\u202eCRET" displays SETERC, so
  the visual-only forbidden search PASSed it in text/file (in
  memory and streaming) and the MCP builtin, while every
  consumer reading the logical string sees the forbidden needle
  split by an invisible character. The parsed-data gate already
  searched both views; now every not_contains search does.
- MCP builtin parity gaps the engine already handled: a soft
  hyphen at a line break ("secre\\u00ad\\ntary"), unicode hyphens
  U+2010/U+2011 folding to "-", and dehyphenation variants
  (compound broken at its own hyphen, blank-line/page break,
  NBSP/VT indent, unicode-hyphen break) all PASSed the builtin
  while the engine FAILed them; its streaming tail collapse had
  the same plain-hyphen-only shape.
- MCP json accepted a lone surrogate ("\\ud800") the engine
  rejects: consumers disagree on the value, so it proves
  nothing.
- Runner type defenses: diff string bounds crashed, a NaN
  max_mean_diff paired with a positive min was silently ignored
  (any change PASSed), same_dimensions: "false" asserted
  nothing; text min_length: "5" crashed and -1/1.5/true
  asserted ~nothing, regex: 123 was coerced and regex: ""
  silently dropped; json key: 123 addressed the "123" key and
  exists: "false"/0 PASSed a present key. Claim validation
  already rejected all of these; the runners now defend too.

Probed sound and pinned: case/accent sensitivity is deliberate
(Turkish dotted capital I, German ß vs ss, Greek final sigma
do not fold -- list the variants), NFC/NFD needle matching,
ZWJ/ZWNJ splits, trailing-whitespace needles, UTF-8/16/32 BOM
honesty per type (latin-1 refused by text, strict-failed by
json; the generic file check keeps its documented no-guessing
decode-replacement), CRLF/CR needle normalization, scaffold
dot/backslash key escaping round-trips through the engine
splitter, json numeric equality is exact (1 == 1.0, -0.0 == 0,
big int != collapsed float, array order matters, bool never
equals 1 in list contains), and regex needles are literal
while an explicit (?i) regex folds case.

Run: pytest tests/test_loop199_textjson.py
"""
import math
import os
import struct
import sys
import zlib

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof import checks, mcp  # noqa: E402
from showproof.checks import run_check  # noqa: E402
from showproof.scaffold import _escape_json_key  # noqa: E402

M = 1 << 20
RLO = "\u202e"


def _write(tmp_path, name, data):
    path = tmp_path / name
    path.write_bytes(data if isinstance(data, bytes)
                     else data.encode("utf-8"))
    return str(path)


def _run(tmp_path, check):
    return run_check(check, base_dir=str(tmp_path))


# ------------------------------------------------- bidi logical --

@pytest.mark.parametrize("content", [
    f"xx SE{RLO}CRET yy",
    "xx SE\u202dCRET yy",
    f"the secre{RLO}tary said so",
])
def test_bidi_logical_split_forbidden(tmp_path, content):
    needle = "secretary" if "secre" in content else "SECRET"
    _write(tmp_path, "a.txt", content)
    for typ in ("text", "file"):
        assert not _run(tmp_path, {
            "type": typ, "path": "a.txt",
            "not_contains": [needle]}).passed, typ
    # Inline text and the MCP builtin agree.
    assert checks._contains_failures(
        content, {"not_contains": needle}, "text")
    path = str(tmp_path / "a.txt")
    assert not mcp._check_text(
        {"path": path, "not_contains": needle})[0]
    assert not mcp._check_file(
        {"path": path, "not_contains": needle})[0]


def test_bidi_logical_split_across_chunk_boundary(tmp_path):
    # The override sits in the first chunk, the needle completes
    # in the second: the tail must carry the control (and the
    # logical view must join across it) in both engines.
    content = "x" * (M - 4) + f"SE{RLO}CR" + "ET end"
    path = _write(tmp_path, "big.txt", content)
    assert checks._file_contains_failures(
        path, {"not_contains": "SECRET"}, "file")
    assert not mcp._check_file(
        {"path": path, "not_contains": "SECRET"})[0]


def test_bidi_visual_still_caught_and_contains_unaffected(tmp_path):
    _write(tmp_path, "a.txt", f"xx {RLO}TERCES\u202c yy")
    assert not _run(tmp_path, {
        "type": "text", "path": "a.txt",
        "not_contains": ["SECRET"]}).passed
    assert _run(tmp_path, {
        "type": "text", "path": "a.txt",
        "contains": ["SECRET"]}).passed


# --------------------------------------------------- MCP parity --

@pytest.mark.parametrize("content,needle", [
    ("the secre\u00ad\ntary said so", "secretary"),
    ("a well\u2010known fact", "well-known"),
    ("a well\u2011known fact", "well-known"),
    ("a well-\nknown fact", "well-known"),
    ("the secre-\n\ntary said so", "secretary"),
    ("the secre-\n\u00a0\u00a0tary said so", "secretary"),
    ("the secre\u2010\ntary said so", "secretary"),
    ("the secre-\n\x0b tary said so", "secretary"),
])
def test_mcp_forbidden_parity(tmp_path, content, needle):
    path = _write(tmp_path, "a.txt", content)
    assert not _run(tmp_path, {
        "type": "text", "path": "a.txt",
        "not_contains": [needle]}).passed
    assert not mcp._check_text(
        {"path": path, "not_contains": needle})[0]
    assert not mcp._check_file(
        {"path": path, "not_contains": needle})[0]


def test_mcp_soft_hyphen_contains_parity(tmp_path):
    path = _write(tmp_path, "a.txt", "the secre\u00ad\ntary spoke")
    assert _run(tmp_path, {
        "type": "text", "path": "a.txt",
        "contains": ["secretary"]}).passed
    assert mcp._check_text(
        {"path": path, "contains": "secretary"})[0]


def test_mcp_json_lone_surrogate_rejected(tmp_path):
    path = _write(tmp_path, "a.json", r'{"v": "\ud800"}')
    assert not _run(tmp_path, {
        "type": "json", "path": "a.json", "key": "v"}).passed
    assert not mcp._check_json({"path": path, "key": "v"})[0]
    # A valid pair is one astral codepoint in both.
    path = _write(tmp_path, "b.json", r'{"v": "\ud83d\ude00"}')
    assert _run(tmp_path, {
        "type": "json", "path": "b.json", "key": "v",
        "equals": "\U0001f600"}).passed
    assert mcp._check_json(
        {"path": path, "key": "v", "equals": "\U0001f600"})[0]


# ---------------------------------------------- runner defenses --

def _png(path, rgb):
    raw = b"".join(b"\x00" + bytes(rgb) * 8 for _ in range(8))

    def chunk(kind, data):
        return (struct.pack(">I", len(data)) + kind + data
                + struct.pack(
                    ">I", zlib.crc32(kind + data) & 0xFFFFFFFF))
    path.write_bytes(
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", 8, 8, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw))
        + chunk(b"IEND", b""))


@pytest.mark.parametrize("bound", [
    {"max_mean_diff": "2"},
    {"min_mean_diff": 1, "max_mean_diff": math.nan},
    {"max_mean_diff": 2, "max_changed_fraction": math.nan},
    {"max_changed_fraction": math.inf},
    {"max_mean_diff": -1},
    {"max_changed_fraction": 2},
    {"min_mean_diff": True},
    {"same_dimensions": "false"},
])
def test_diff_runner_bound_defenses(tmp_path, bound):
    _png(tmp_path / "a.png", (0, 0, 0))
    _png(tmp_path / "b.png", (255, 255, 255))
    _, failures = checks._check_diff(
        {"before": "a.png", "after": "b.png", **bound},
        str(tmp_path), None)
    assert failures
    assert any("must be" in f for f in failures), failures


@pytest.mark.parametrize("check", [
    {"min_length": -1}, {"min_length": 1.5},
    {"min_length": True}, {"min_length": "5"},
    {"regex": 123}, {"regex": ""},
])
def test_text_runner_shape_defenses(check):
    _, failures = checks._check_text(
        {"text": "hello world", **check}, ".", None)
    assert failures and "must be" in failures[0]


@pytest.mark.parametrize("check", [
    {"key": 123}, {"key": "v", "exists": "false"},
    {"key": "v", "exists": 0},
])
def test_json_runner_shape_defenses(check):
    _, failures = checks._check_json(
        {"data": '{"v": 1, "123": 2}', **check}, ".", None)
    assert failures and "must be" in failures[0]


# ------------------------------------------------------ pinned --

@pytest.mark.parametrize("content,needle", [
    ("\u0130STANBUL here", "istanbul"),   # Turkish dotted I
    ("die Stra\u00dfe hier", "strasse"),  # ß is not ss
    ("\u039f\u0394\u039f\u03a3 here", "\u03bf\u03b4\u03bf\u03c2"),
    ("todo here", "TODO"),                # case-sensitive
    ("cafe here", "caf\u00e9"),           # accent-sensitive
])
def test_case_accent_sensitivity_is_deliberate(content, needle):
    # Documented limit: list the variants. Both engines agree.
    assert not checks._contains_failures(
        content, {"not_contains": needle}, "text")
    assert not mcp._needle_failures(
        content, {"not_contains": needle}, "text")


@pytest.mark.parametrize("content,needle", [
    ("cafe\u0301 open", "caf\u00e9"),     # NFD vs NFC
    ("SE\u200dCRET here", "SECRET"),      # ZWJ split
    ("SE\u200cCRET here", "SECRET"),      # ZWNJ split
    ("hello   \nworld", "hello   "),      # trailing-ws needle
    ("bad\r\nline here", "bad\nline"),    # CRLF file, LF needle
    ("bad\rline here", "bad\nline"),      # CR file, LF needle
])
def test_normalization_pins(content, needle):
    assert checks._contains_failures(
        content, {"not_contains": needle}, "text")
    assert mcp._needle_failures(
        content, {"not_contains": needle}, "text")


@pytest.mark.parametrize("encoding", [
    "utf-8-sig", "utf-16", "utf-32"])
def test_bom_encodings_honoured(tmp_path, encoding):
    _write(tmp_path, "a.txt",
           "le caf\u00e9 est ouvert".encode(encoding))
    assert _run(tmp_path, {
        "type": "text", "path": "a.txt",
        "contains": ["caf\u00e9"]}).passed
    assert not _run(tmp_path, {
        "type": "text", "path": "a.txt",
        "not_contains": ["caf\u00e9"]}).passed
    _write(tmp_path, "a.json",
           '{"v": "caf\u00e9"}'.encode(encoding))
    assert _run(tmp_path, {
        "type": "json", "path": "a.json", "key": "v",
        "equals": "caf\u00e9"}).passed


def test_latin1_honesty(tmp_path):
    raw = "le caf\u00e9 est ouvert".encode("latin-1")
    _write(tmp_path, "a.txt", raw)
    # Text refuses mojibake outright; json strict-fails.
    assert not _run(tmp_path, {
        "type": "text", "path": "a.txt",
        "not_contains": ["caf\u00e9"]}).passed
    _write(tmp_path, "a.json", b'{"v": "caf\xe9"}')
    assert not _run(tmp_path, {
        "type": "json", "path": "a.json", "key": "v"}).passed


@pytest.mark.parametrize("key", [
    "a.b", r"a\.b", "a\\", "\\", ".", "..", "", "a..b", r"\.",
    "0", "-1", "caf\u00e9",
])
def test_scaffold_key_escape_roundtrip(key):
    assert checks._split_json_key(_escape_json_key(key)) == [key]
    data = {key: {"x": 1}}
    assert checks._json_lookup(
        data, _escape_json_key(key) + ".x") == 1


@pytest.mark.parametrize("data,check,passed", [
    ('{"v": 1}', {"key": "v", "equals": 1.0}, True),
    ('{"v": -0.0}', {"key": "v", "equals": 0}, True),
    ('{"v": 9007199254740993}',
     {"key": "v", "equals": 9007199254740992.0}, False),
    ('{"v": [1, 2]}', {"key": "v", "equals": [2, 1]}, False),
    ('{"v": [1]}', {"key": "v", "contains": [True]}, False),
    ('{"0": "x"}', {"key": "0", "equals": "x"}, True),
    ('["a", "b"]', {"key": "0", "equals": "a"}, True),
    ('{"v": "cafe\\u0301"}',
     {"key": "v", "equals": "caf\u00e9"}, False),  # exact value
])
def test_json_numeric_and_order_pins(data, check, passed):
    _, failures = checks._check_json(
        {"data": data, **check}, ".", None)
    assert (not failures) is passed, failures


def test_regex_literal_needle_and_explicit_case_fold(tmp_path):
    _write(tmp_path, "a.txt", "price (a+)+$ HELLO world")
    # Needles are literal, never regex.
    assert _run(tmp_path, {
        "type": "text", "path": "a.txt",
        "contains": ["(a+)+$"]}).passed
    assert _run(tmp_path, {
        "type": "text", "path": "a.txt",
        "regex": "(?i)hello"}).passed
