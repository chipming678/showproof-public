"""Loop-148 adversarial tests: text/json/diff round 5.

Bugs exposed and fixed here:
- Dehyphenated forbidden needle PASSed text/file: the streaming
  scan's fast path (windows agree, no ANSI/control splitter) used
  the plain lookalike fold, which has no dehyphenated view, so
  "secre-\\ntary" passed a secretary gate while document/json
  caught it. The MCP builtin had no dehyphenated view at all.
  "- \\n" (trailing space before the break) also slipped the
  in-memory gate, and an unbounded indent run after the break at
  a chunk boundary pushed the word's first half out of the
  streaming overlap.
- Bidi override split across read chunks: the streaming tail
  stripped the RLO control, so a reversed needle crossing the
  1MiB boundary (or sitting in a long RLO segment crossing it)
  matched neither view -- not_contains PASSed, contains FAILed.
  The MCP builtin had no bidi handling at all and PASSed the
  Trojan-Source spelling in any file.
- JSON float precision collapse: 1.0000000000000001 parsed as
  1.0 and 9007199254740993.0 as 9007199254740992.0, so equals
  against the collapsed value PASSed a distinct JSON number
  (the underflow-to-zero case was already rejected; this is the
  same silent precision loss). Claim JSON/YAML equals literals
  collapsed the same way. Shortest-round-trip spellings (0.1,
  1.10, 1e2, 0.30000000000000004, 5e-324) still parse.
- JSON deep equals: _json_equal recursed, so identical values
  nested ~500 deep compared unequal in the engine and crashed
  the MCP builtin with RecursionError (its verdict message also
  repr'd the whole value).

Probed sound and pinned: plain/multibyte/CRLF/combining needle
split across chunks, needle longer than a chunk and than the
file, regex-like needles are literal, LF/CRLF/CR needle
normalization both directions, empty/whitespace-only needle
rejected in every shape, duplicate JSON keys including the
\\u-escaped spelling, unicode escapes vs literal needle/key,
BOM per type (double BOM rejected for JSON), sha256+contains
combination, min_bytes counts bytes not chars, not_contains
early-exit honesty (banned early + wanted late reports only the
forbidden hit), diff symlink/hardlink self rejected and diff
of text files is not an image diff.

Run: pytest tests/test_loop148_textjson.py
"""
import hashlib
import os
import struct
import sys
import zlib

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof import mcp  # noqa: E402
from showproof.checks import run_check  # noqa: E402
from showproof.claim import ClaimError, load_claim, parse_claim  # noqa: E402

M = 1 << 20
RLO = "\u202e"
PDF = "\u202c"


def _write(tmp_path, name, data):
    path = tmp_path / name
    path.write_bytes(data if isinstance(data, bytes)
                     else data.encode("utf-8"))
    return str(path)


def _run(tmp_path, check):
    return run_check(check, base_dir=str(tmp_path))


# ------------------------------------------------------- dehyphen --

@pytest.mark.parametrize("content", [
    "the secre-\ntary said so",
    "the secre- \ntary said so",
    "the secre-\t\ntary said so",
    "the secre-\ftary said so",
    "the secre-\r\ntary said so",
    "the secre-\n   tary said so",
])
def test_dehyphenated_forbidden_needle(tmp_path, content):
    _write(tmp_path, "a.txt", content)
    for typ in ("text", "file"):
        assert not _run(tmp_path, {
            "type": typ, "path": "a.txt",
            "not_contains": ["secretary"]}).passed, typ
    assert not mcp._check_text(
        {"path": str(tmp_path / "a.txt"),
         "not_contains": ["secretary"]})[0]
    assert not mcp._check_file(
        {"path": str(tmp_path / "a.txt"),
         "not_contains": ["secretary"]})[0]
    # Positive contains stays literal: the hyphenated spelling
    # is not the joined word.
    assert not _run(tmp_path, {
        "type": "text", "path": "a.txt",
        "contains": ["secretary"]}).passed


@pytest.mark.parametrize("mid", [
    "SECRE-\n" + " " * 5000 + "T",
    "SECRE-" + " " * 5000 + "\nT",
    "SECRE-\n" + "\t" * 5000 + "T",
])
def test_dehyphen_indent_run_at_chunk_boundary(tmp_path, mid):
    _write(tmp_path, "big.txt", "x" * (M - 10) + mid + "y" * 100)
    assert not _run(tmp_path, {
        "type": "file", "path": "big.txt",
        "not_contains": ["SECRET"]}).passed
    assert not mcp._check_file(
        {"path": str(tmp_path / "big.txt"),
         "not_contains": ["SECRET"]})[0]


# ------------------------------------------------------------ bidi --

def test_bidi_mcp_parity_small(tmp_path):
    _write(tmp_path, "a.txt",
           f"Visible {RLO}TERCES{PDF} end")
    assert _run(tmp_path, {"type": "text", "path": "a.txt",
                           "contains": ["SECRET"]}).passed
    assert mcp._check_text({"path": str(tmp_path / "a.txt"),
                            "contains": ["SECRET"]})[0]
    assert not mcp._check_text(
        {"path": str(tmp_path / "a.txt"),
         "not_contains": ["SECRET"]})[0]
    assert not mcp._check_file(
        {"path": str(tmp_path / "a.txt"),
         "not_contains": ["SECRET"]})[0]


def test_bidi_segment_split_across_chunks(tmp_path):
    # RLO is 3 UTF-8 bytes: pad M-6 puts pad+RLO+"TER" exactly
    # in the first 1MiB chunk, "CES" in the second.
    content = "x" * (M - 6) + RLO + "TER" + "CES" + PDF + "y" * 50
    _write(tmp_path, "big.txt", content)
    for typ in ("text", "file"):
        assert _run(tmp_path, {"type": typ, "path": "big.txt",
                               "contains": ["SECRET"]}).passed, typ
        assert not _run(tmp_path, {
            "type": typ, "path": "big.txt",
            "not_contains": ["SECRET"]}).passed, typ
    assert mcp._check_file({"path": str(tmp_path / "big.txt"),
                            "contains": ["SECRET"]})[0]
    assert not mcp._check_file(
        {"path": str(tmp_path / "big.txt"),
         "not_contains": ["SECRET"]})[0]


def test_bidi_long_segment_crossing_chunks(tmp_path):
    content = ("x" * (M - 10) + RLO + "x" * 5000 + "TERCES"
               + "y" * 5000 + PDF + "z" * 50)
    _write(tmp_path, "big.txt", content)
    assert _run(tmp_path, {"type": "file", "path": "big.txt",
                           "contains": ["SECRET"]}).passed
    assert not _run(tmp_path, {"type": "file", "path": "big.txt",
                               "not_contains": ["SECRET"]}).passed
    assert mcp._check_file({"path": str(tmp_path / "big.txt"),
                            "contains": ["SECRET"]})[0]
    assert not mcp._check_file(
        {"path": str(tmp_path / "big.txt"),
         "not_contains": ["SECRET"]})[0]


def test_plain_reversed_text_is_not_bidi(tmp_path):
    # The reverse search must not fire without an open RLO
    # segment: plain "TERCES" is not SECRET, even at a chunk
    # boundary or just before an unrelated RLO segment.
    _write(tmp_path, "a.txt", "x" * (M - 10) + "TERCES" + "y" * 5000)
    assert not _run(tmp_path, {"type": "file", "path": "a.txt",
                               "contains": ["SECRET"]}).passed
    _write(tmp_path, "b.txt",
           "x" * (M - 100) + "TERCES" + "x" * 90
           + RLO + "abc" + PDF + "y" * 100)
    assert not _run(tmp_path, {"type": "file", "path": "b.txt",
                               "contains": ["SECRET"]}).passed


# --------------------------------------------------- json precision --

@pytest.mark.parametrize("doc,equals", [
    ('{"v": 1.0000000000000001}', 1),
    ('{"v": 9007199254740993.0}', 9007199254740992),
    ('{"v": 123456789.123456789}', 123456789.12345679),
    ('{"v": [1.0000000000000001]}', [1]),
])
def test_json_float_precision_collapse_rejected(tmp_path, doc,
                                                equals):
    _write(tmp_path, "a.json", doc)
    verdict = _run(tmp_path, {"type": "json", "path": "a.json",
                              "key": "v", "equals": equals})
    assert not verdict.passed
    assert any("loses precision" in f for f in verdict.failures)
    assert not mcp._check_json(
        {"path": str(tmp_path / "a.json"), "key": "v",
         "equals": equals})[0]


@pytest.mark.parametrize("doc,equals", [
    ('{"v": 1.0}', 1), ('{"v": 1}', 1.0), ('{"v": 1e2}', 100),
    ('{"v": 100}', 1e2), ('{"v": -0}', 0), ('{"v": -0.0}', 0),
    ('{"v": 0}', -0.0), ('{"v": 0.1}', 0.1),
    ('{"v": 1.10}', 1.1), ('{"v": 100.00}', 100),
    ('{"v": 0.30000000000000004}', 0.30000000000000004),
    ('{"v": 5e-324}', 5e-324), ('{"v": 1e100}', 1e100),
    ('{"v": 9007199254740993}', 9007199254740993),
])
def test_json_number_spellings_still_parse(tmp_path, doc, equals):
    _write(tmp_path, "a.json", doc)
    assert _run(tmp_path, {"type": "json", "path": "a.json",
                           "key": "v", "equals": equals}).passed
    assert mcp._check_json({"path": str(tmp_path / "a.json"),
                            "key": "v", "equals": equals})[0]


def test_claim_float_precision_collapse_rejected(tmp_path):
    _write(tmp_path, "a.json", '{"v": 1}')
    _write(tmp_path, "claim.json",
           '{"checks": [{"type": "json", "path": "a.json",'
           ' "key": "v", "equals": 1.0000000000000001}]}')
    with pytest.raises(ClaimError, match="loses precision"):
        load_claim(str(tmp_path / "claim.json"))
    _write(tmp_path, "claim.yaml",
           "checks:\n  - type: json\n    path: a.json\n"
           "    key: v\n    equals: 1.0000000000000001\n")
    with pytest.raises(ClaimError, match="loses precision"):
        load_claim(str(tmp_path / "claim.yaml"))
    # Ordinary decimals in claims still load.
    _write(tmp_path, "ok.yaml",
           "checks:\n  - type: json\n    path: a.json\n"
           "    key: v\n    equals: 0.1\n")
    assert load_claim(str(tmp_path / "ok.yaml")).checks


# -------------------------------------------------------- json deep --

def _nested(depth, leaf=1):
    value = leaf
    for _ in range(depth):
        value = [value]
    return value


@pytest.mark.parametrize("depth", [500, 2000])
def test_json_deep_equals(tmp_path, depth):
    doc = "[" * depth + "1" + "]" * depth
    _write(tmp_path, "a.json", doc)
    assert _run(tmp_path, {"type": "json", "path": "a.json",
                           "equals": _nested(depth)}).passed
    assert not _run(tmp_path, {"type": "json", "path": "a.json",
                               "equals": _nested(depth, 2)}).passed
    assert mcp._check_json({"path": str(tmp_path / "a.json"),
                            "equals": _nested(depth)})[0]
    assert not mcp._check_json({"path": str(tmp_path / "a.json"),
                                "equals": _nested(depth, 2)})[0]
    # Membership of a deep member, and key-path to the leaf.
    _write(tmp_path, "b.json", "[" + doc + "]")
    assert _run(tmp_path, {"type": "json", "path": "b.json",
                           "contains": [_nested(depth)]}).passed
    assert _run(tmp_path, {
        "type": "json", "path": "a.json",
        "key": ".".join(["0"] * depth), "equals": 1}).passed


def test_json_cyclic_claimed_value_terminates(tmp_path):
    _write(tmp_path, "a.json", "[[1]]")
    cyclic = []
    cyclic.append(cyclic)
    assert not _run(tmp_path, {"type": "json", "path": "a.json",
                               "equals": cyclic}).passed
    assert not mcp._check_json({"path": str(tmp_path / "a.json"),
                                "equals": cyclic})[0]


# ----------------------------------------------------- probed sound --

@pytest.mark.parametrize("padlen,content,needle", [
    (M - 3, "SECRET", "SECRET"),
    (M - 1, "cafe\u0301", "café"),
    (M - 2, "a\r\nb", "a\nb"),
    (M - 1, "éé", "éé"),
])
def test_chunk_boundary_needles(tmp_path, padlen, content, needle):
    _write(tmp_path, "big.txt", "x" * padlen + content + "y" * 10)
    assert _run(tmp_path, {"type": "file", "path": "big.txt",
                           "contains": [needle]}).passed
    assert not _run(tmp_path, {"type": "file", "path": "big.txt",
                               "not_contains": [needle]}).passed


def test_needle_longer_than_chunk_and_file(tmp_path):
    needle = "A" * (M + 100) + "END"
    _write(tmp_path, "big.txt", "pre" + needle + "post")
    assert _run(tmp_path, {"type": "file", "path": "big.txt",
                           "contains": [needle]}).passed
    _write(tmp_path, "small.txt", "short text here")
    assert not _run(tmp_path, {
        "type": "text", "path": "small.txt",
        "contains": ["short text here and much more"]}).passed


def test_regex_like_needles_are_literal(tmp_path):
    _write(tmp_path, "a.txt", "value a.c and x*y [TODO] $^ here")
    for needle in ("a.c", "x*y", "[TODO]", "$^"):
        assert _run(tmp_path, {"type": "text", "path": "a.txt",
                               "contains": [needle]}).passed, needle
    assert not _run(tmp_path, {"type": "text", "path": "a.txt",
                               "contains": ["a.*c"]}).passed
    _write(tmp_path, "b.txt", "abc only here")
    assert not _run(tmp_path, {"type": "text", "path": "b.txt",
                               "contains": ["a.c"]}).passed


@pytest.mark.parametrize("content,needle", [
    ("a\r\nb c", "a\nb"), ("a\nb c", "a\r\nb"),
    ("a\rb c", "a\nb"), ("a\nb c", "a\rb"),
])
def test_newline_needle_normalization(tmp_path, content, needle):
    _write(tmp_path, "a.txt", content)
    assert _run(tmp_path, {"type": "text", "path": "a.txt",
                           "contains": [needle]}).passed
    assert not _run(tmp_path, {"type": "text", "path": "a.txt",
                               "not_contains": [needle]}).passed


def test_empty_needle_rejected_everywhere(tmp_path):
    _write(tmp_path, "a.txt", "hello world")
    _write(tmp_path, "a.json", '{"v": "hello"}')
    for check in (
            {"type": "text", "path": "a.txt", "contains": [""]},
            {"type": "text", "path": "a.txt", "not_contains": [""]},
            {"type": "file", "path": "a.txt", "contains": ""},
            {"type": "file", "path": "a.txt", "not_contains": ""},
            {"type": "json", "path": "a.json", "key": "v",
             "contains": ""},
            {"type": "json", "path": "a.json", "not_contains": ""}):
        assert not _run(tmp_path, check).passed, check
        with pytest.raises(ClaimError):
            parse_claim({"checks": [check]})
    assert not mcp._check_text(
        {"path": str(tmp_path / "a.txt"), "contains": [""]})[0]
    assert not mcp._check_file(
        {"path": str(tmp_path / "a.txt"), "not_contains": [""]})[0]
    assert not mcp._check_json(
        {"path": str(tmp_path / "a.json"), "key": "v",
         "contains": ""})[0]


def test_json_duplicate_and_escaped_keys(tmp_path):
    for doc in ('{"a": 1, "a": 2}',
                r'{"a": 1, "\u0061": 2}',
                '{"x": {"a": 1, "a": 2}}'):
        _write(tmp_path, "a.json", doc)
        assert not _run(tmp_path, {"type": "json", "path": "a.json",
                                   "key": "a", "equals": 2}).passed
    _write(tmp_path, "a.json", r'{"v": "café", "café": 1}')
    assert _run(tmp_path, {"type": "json", "path": "a.json",
                           "key": "v", "equals": "café"}).passed
    assert _run(tmp_path, {"type": "json", "path": "a.json",
                           "key": "v", "contains": "fé"}).passed
    assert _run(tmp_path, {"type": "json", "path": "a.json",
                           "key": "café", "equals": 1}).passed
    assert not _run(tmp_path, {"type": "json", "path": "a.json",
                               "not_contains": "café"}).passed
    _write(tmp_path, "a.json", r'{"v": "\ud83d\ude00"}')
    assert _run(tmp_path, {"type": "json", "path": "a.json",
                           "key": "v",
                           "equals": "\U0001f600"}).passed


def test_bom_per_type(tmp_path):
    for data in (b"\xef\xbb\xbfhello world",
                 "hello world".encode("utf-16"),
                 b"\xfe\xff" + "hello world".encode("utf-16-be"),
                 "hello world".encode("utf-32")):
        _write(tmp_path, "a.txt", data)
        assert _run(tmp_path, {"type": "text", "path": "a.txt",
                               "contains": ["hello"]}).passed
        assert _run(tmp_path, {"type": "file", "path": "a.txt",
                               "contains": ["hello"]}).passed
    for data in (b'\xef\xbb\xbf{"v": 1}',
                 '{"v": 1}'.encode("utf-16"),
                 '{"v": 1}'.encode("utf-32")):
        _write(tmp_path, "a.json", data)
        assert _run(tmp_path, {"type": "json", "path": "a.json",
                               "key": "v", "equals": 1}).passed
    _write(tmp_path, "a.json", b'\xef\xbb\xbf\xef\xbb\xbf{"v": 1}')
    assert not _run(tmp_path, {"type": "json", "path": "a.json",
                               "key": "v", "equals": 1}).passed


def test_file_sha_contains_and_min_bytes(tmp_path):
    content = "café ☃ hello".encode("utf-8")
    _write(tmp_path, "a.txt", content)
    sha = hashlib.sha256(content).hexdigest()
    assert _run(tmp_path, {"type": "file", "path": "a.txt",
                           "sha256": sha,
                           "contains": ["café"]}).passed
    assert _run(tmp_path, {"type": "file", "path": "a.txt",
                           "sha256": sha.upper(),
                           "contains": ["café"]}).passed
    assert not _run(tmp_path, {"type": "file", "path": "a.txt",
                               "sha256": sha,
                               "contains": ["nope"]}).passed
    assert not _run(tmp_path, {"type": "file", "path": "a.txt",
                               "sha256": "0" * 64,
                               "contains": ["café"]}).passed
    # min_bytes is bytes, not characters (15 bytes, 12 chars).
    assert len(content) == 15
    assert _run(tmp_path, {"type": "file", "path": "a.txt",
                           "min_bytes": 15}).passed
    assert not _run(tmp_path, {"type": "file", "path": "a.txt",
                               "min_bytes": 16}).passed


def test_not_contains_early_exit_honesty(tmp_path):
    # Banned needle in the first chunk, wanted needle past it:
    # the verdict fails on the forbidden hit alone, with no
    # false "does not contain" for the unscanned tail.
    _write(tmp_path, "big.txt",
           "SECRET " + "x" * M + " WANTED")
    verdict = _run(tmp_path, {"type": "file", "path": "big.txt",
                              "contains": ["WANTED"],
                              "not_contains": ["SECRET"]})
    assert not verdict.passed
    assert verdict.failures == ["file contains forbidden 'SECRET'"]
    # Wanted early, banned late: the banned scan runs to the end.
    _write(tmp_path, "big.txt",
           "WANTED " + "x" * M + " SECRET")
    verdict = _run(tmp_path, {"type": "file", "path": "big.txt",
                              "contains": ["WANTED"],
                              "not_contains": ["SECRET"]})
    assert not verdict.passed
    assert verdict.failures == ["file contains forbidden 'SECRET'"]


def _png(path):
    def chunk(tag, data):
        return (struct.pack(">I", len(data)) + tag + data
                + struct.pack(">I", zlib.crc32(tag + data)
                              & 0xFFFFFFFF))
    row = b"\x00" + b"".join(
        bytes((x * 2 % 256, 128, 64, 255)) for x in range(32))
    path.write_bytes(
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", 32, 32,
                                     8, 6, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(row * 32))
        + chunk(b"IEND", b""))


def test_diff_self_via_symlink_and_hardlink(tmp_path):
    _png(tmp_path / "a.png")
    os.symlink(tmp_path / "a.png", tmp_path / "link.png")
    os.link(tmp_path / "a.png", tmp_path / "hard.png")
    for after in ("a.png", "link.png", "hard.png"):
        verdict = _run(tmp_path, {"type": "diff", "before": "a.png",
                                  "after": after})
        assert not verdict.passed, after
        assert any("same file" in f for f in verdict.failures)


def test_diff_text_files_are_not_an_image_diff(tmp_path):
    # Line-ending-only change: diff judges images, so a text
    # pair fails as unreadable rather than passing as identical.
    _write(tmp_path, "a.txt", "hello\r\nworld\r\n")
    _write(tmp_path, "b.txt", "hello\nworld\n")
    verdict = _run(tmp_path, {"type": "diff", "before": "a.txt",
                              "after": "b.txt"})
    assert not verdict.passed
