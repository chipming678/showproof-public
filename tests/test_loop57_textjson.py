"""Loop 57: diff/text/json adversarial round 3.

Bugs pinned here (all reproduced before the fix):
- Text/json not_contains evasion by lookalike spelling: Cyrillic
  "T\\u041eDO", Greek omicron, fullwidth, mathematical bold,
  circled, small-cap, and ligature ("\\ufb01le" vs "file")
  spellings of a forbidden needle passed. Forbidden search now
  folds lookalikes (NFKC + confusables); positive contains stays
  exact-spelling. Variation selectors and other default-ignorable
  format characters (U+FE0F, Mongolian FVS, shorthand/musical
  format controls) also split a forbidden needle.
- Text check searched binary bytes: PNG/PDF/zip magic with
  "hello" appended satisfied contains, a BOM-less UTF-16 file
  satisfied not_contains + min_length while carrying the
  forbidden word, and a latin-1 file hid a non-ASCII forbidden
  needle behind decode-replacement mojibake. The text check now
  refuses binary magic, NUL bytes outside a UTF-16/32 BOM, and
  bytes that do not strictly decode (document-check parity).
- min_length/visible-content padding with private-use,
  unassigned, filler (Hangul/U+FFA0), blank-Braille, and
  object-replacement codepoints counted as visible characters.
- Regex proved nothing: "\\s+" / "\\u200b+" patterns passed on
  any file with a space / zero-width character, while a real
  pattern ("TODO") false-failed text split by an invisible
  character that contains found. Regex now searches the
  search-normalized haystack and the match must contain visible
  content.
- Vacuous/type-confused assertions passed at the runner layer:
  contains: [] / not_contains: [] (text, json, file) and
  contains: 123 coerced to the string "123".
- Diff trivial bounds rescued each other:
  {max_mean_diff: 255, max_changed_fraction: 1} passed any pair
  of images in both claim validation and the runner; min bounds
  of 0 passed the runner.
- Diff neighbour-sampled at a 4x stride: inverting every 4th
  column of a 1280px image (25% of pixels) measured mean 0 and
  identical=True. Downscaling is now area-averaged, identical
  is claimed only for a full-size comparison, and the receipt
  records sampled_dimensions.
- Diff ignored colour metadata: identical pixels with different
  PNG gAMA chunks measured identical=True though colour-managed
  viewers render them differently.
"""
import os
import shutil
import struct
import sys
import zlib

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof import mcp  # noqa: E402
from showproof.checks import run_check  # noqa: E402
from showproof.claim import ClaimError, parse_claim  # noqa: E402

needs_ffmpeg = pytest.mark.skipif(
    not shutil.which("ffmpeg") or not shutil.which("ffprobe"),
    reason="ffmpeg/ffprobe required")


def _text(tmp_path, content, check, name="t.txt"):
    if isinstance(content, bytes):
        (tmp_path / name).write_bytes(content)
    else:
        (tmp_path / name).write_text(content, encoding="utf-8")
    return run_check({"type": "text", "path": name, **check},
                     str(tmp_path))


def _json(tmp_path, content, check, name="j.json"):
    (tmp_path / name).write_text(content, encoding="utf-8")
    return run_check({"type": "json", "path": name, **check},
                     str(tmp_path))


def _png(path, width, height, row_pixel, extra=b""):
    """row_pixel(x) -> RGBA tuple; every row identical (fast)."""
    def chunk(tag, data):
        return (struct.pack(">I", len(data)) + tag + data
                + struct.pack(">I", zlib.crc32(tag + data)
                              & 0xFFFFFFFF))
    row = b"\x00" + b"".join(bytes(row_pixel(x))
                             for x in range(width))
    data = (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height,
                                         8, 6, 0, 0, 0))
            + extra
            + chunk(b"IDAT", zlib.compress(row * height))
            + chunk(b"IEND", b""))
    path.write_bytes(data)
    return str(path)


def _stripes(path, colour, width=120, height=120):
    return _png(path, width, height,
                lambda x: colour if (x // 10) % 2
                else (255, 255, 255, 255))


# ---------------------------------------------------------------- text

def test_not_contains_lookalike_spellings(tmp_path):
    spellings = [
        "T\u041eDO",                    # Cyrillic O
        "T\u039fDO",                    # Greek omicron
        "\uff34\uff2f\uff24\uff2f",      # fullwidth
        "\U0001d413\U0001d40e\U0001d403\U0001d40e",  # math bold
        "\u24c9\u24c4\u24b9\u24c4",      # circled
        "\u1d1b\u1d0f\u1d05\u1d0f",      # small caps
        "\u1d40\u1d3c\u1d30\u1d3c",      # modifier capitals
    ]
    for spelling in spellings:
        verdict = _text(tmp_path, f"the {spelling} list",
                        {"not_contains": "TODO"})
        assert not verdict.passed, repr(spelling)
    # Ligature: the forbidden word spelled with U+FB01.
    assert not _text(tmp_path, "the \ufb01le is here",
                     {"not_contains": "file"}).passed
    # Positive contains stays exact-spelling: a homoglyph file
    # does not prove the literal text, and literal text passes.
    assert not _text(tmp_path, "T\u041eDO list",
                     {"contains": "TODO"}).passed
    assert _text(tmp_path, "TODO list",
                 {"contains": "TODO"}).passed
    # Unrelated foreign text is not a false positive.
    assert _text(tmp_path, "привет мир, всё готово",
                 {"not_contains": "TODO"}).passed


def test_not_contains_default_ignorable_splits(tmp_path):
    for splitter in ("\ufe0f", "\U000e0100", "\u180b", "\u2065",
                     "\U0001bca0", "\U0001d173"):
        verdict = _text(tmp_path, f"T{splitter}ODO list",
                        {"not_contains": "TODO"})
        assert not verdict.passed, hex(ord(splitter))
        assert _text(tmp_path, f"T{splitter}ODO list",
                     {"contains": "TODO"}).passed


def test_text_binary_and_encoding_honesty(tmp_path):
    for raw in (b"\x89PNG\r\n\x1a\nhello world content",
                b"%PDF-1.7 hello world content",
                b"PK\x03\x04hello world content",
                b"hello\x00world content here",
                "TODO hello world".encode("utf-16-le"),
                "le café est ouvert".encode("latin-1"),
                b"\x80\x81 hello world content"):
        verdict = _text(tmp_path, raw, {"contains": "hello"})
        assert not verdict.passed, raw[:20]
    # The latin-1 evasion direction specifically.
    assert not _text(tmp_path,
                     "le café est ouvert".encode("latin-1"),
                     {"not_contains": "café"}).passed
    # BOM-declared encodings still work.
    assert _text(tmp_path, "hello TODO world".encode("utf-16"),
                 {"contains": "hello",
                  "not_contains": "FIXME"}).passed
    assert _text(tmp_path, b"\xef\xbb\xbfhello world",
                 {"contains": "hello"}).passed


def test_min_length_invisible_padding_classes(tmp_path):
    for ch in ("\ue000", "\u0378", "\u3164", "\uffa0", "\u115f",
               "\u2800", "\ufffc"):
        verdict = _text(tmp_path, ch * 6000, {"min_length": 5000})
        assert not verdict.passed, hex(ord(ch))
        assert verdict.evidence["content_length"] == 0


def test_regex_visible_match_and_invisible_split(tmp_path):
    # A real pattern finds text split by an invisible character,
    # like contains does.
    assert _text(tmp_path, "T\u200bODO here",
                 {"regex": "TODO"}).passed
    assert _text(tmp_path, "T\ufe0fODO here",
                 {"regex": "TODO"}).passed
    # Whitespace/invisible-only matches prove nothing.
    for pattern in (r"\s+", r"\n\n", "\u200b+"):
        verdict = _text(tmp_path, "real content \u200b here\n\nmore",
                        {"regex": pattern})
        assert not verdict.passed, pattern
    # A pattern whose match includes visible content passes.
    assert _text(tmp_path, "Revenue $42 today",
                 {"regex": r"Revenue.*\$[0-9]"}).passed


def test_vacuous_and_type_confused_needles(tmp_path):
    assert not _text(tmp_path, "real content",
                     {"contains": []}).passed
    assert not _text(tmp_path, "TODO real",
                     {"not_contains": []}).passed
    assert not _text(tmp_path, "abc123 real",
                     {"contains": 123}).passed
    (tmp_path / "f.bin").write_text("real content",
                                    encoding="utf-8")
    verdict = run_check({"type": "file", "path": "f.bin",
                         "contains": []}, str(tmp_path))
    assert not verdict.passed


# ---------------------------------------------------------------- json

def test_json_not_contains_lookalikes(tmp_path):
    assert not _json(tmp_path, '{"T\u041eDO": 1, "x": 2}',
                     {"not_contains": "TODO"}).passed
    assert not _json(tmp_path,
                     '{"x": "\uff34\uff2f\uff24\uff2f"}',
                     {"not_contains": "TODO"}).passed
    assert not _json(tmp_path, '{"x": "T\\ufe0fODO"}',
                     {"not_contains": "TODO"}).passed
    assert not _json(tmp_path, '{"a": "hello"}',
                     {"key": "a", "contains": []}).passed
    assert not _json(tmp_path, '{"a": "hello"}',
                     {"not_contains": 123}).passed


def test_json_strictness_pins(tmp_path):
    for content in ('{"a":1} {"b":2}', '{"a":1,}',
                    '{"a":1 /*x*/}', "{'a':1}", '{"a": NaN}',
                    '{"a": Infinity}', '{"a": 1e999}',
                    '{"a":{"b":1,"b":2}}',
                    '{"a":1,"\\u0061":2}'):
        assert not _json(tmp_path, content,
                         {"key": "a", "equals": 1}).passed, content
    # exists:false against a present null, equals:null on missing.
    assert not _json(tmp_path, '{"a": null}',
                     {"key": "a", "exists": False}).passed
    assert not _json(tmp_path, '{"b": 1}',
                     {"key": "a", "equals": None}).passed
    assert _json(tmp_path, '{"a": null}',
                 {"key": "a", "equals": None}).passed
    # Wildcard is a literal key; indexing into a string is absent.
    assert not _json(tmp_path, '{"a": {"b": 1}}',
                     {"key": "a.*", "exists": True}).passed
    assert not _json(tmp_path, '{"a": "hello"}',
                     {"key": "a.0", "equals": "h"}).passed


# ---------------------------------------------------------------- diff

@needs_ffmpeg
def test_diff_stride_aliasing_and_sampled_honesty(tmp_path):
    base = lambda x: (255, 0, 0, 255) if (x // 40) % 2 \
        else (255, 255, 255, 255)
    _png(tmp_path / "a.png", 1280, 720, base)
    _png(tmp_path / "b.png", 1280, 720,
         lambda x: tuple(255 - c for c in base(x)[:3]) + (255,)
         if x % 4 == 1 else base(x))
    verdict = run_check({"type": "diff", "before": "a.png",
                         "after": "b.png"}, str(tmp_path))
    assert not verdict.passed
    assert verdict.evidence["mean_diff"] > 2.0
    assert verdict.evidence["identical"] is False
    assert verdict.evidence["sampled_dimensions"] == [320, 180]
    # A sampled match of large copies passes the match bound but
    # is not claimed identical; a full-size match is.
    _png(tmp_path / "c.png", 1280, 720, base)
    verdict = run_check({"type": "diff", "before": "a.png",
                         "after": "c.png"}, str(tmp_path))
    assert verdict.passed
    assert verdict.evidence["identical"] is False
    _stripes(tmp_path / "s1.png", (255, 0, 0, 255))
    _stripes(tmp_path / "s2.png", (255, 0, 0, 255))
    verdict = run_check({"type": "diff", "before": "s1.png",
                         "after": "s2.png"}, str(tmp_path))
    assert verdict.passed
    assert verdict.evidence["identical"] is True
    assert verdict.evidence["sampled_dimensions"] == [120, 120]


@needs_ffmpeg
def test_diff_colour_metadata_differs(tmp_path):
    def chunk(tag, data):
        return (struct.pack(">I", len(data)) + tag + data
                + struct.pack(">I", zlib.crc32(tag + data)
                              & 0xFFFFFFFF))
    pix = lambda x: (200, 100, 50, 255) if (x // 10) % 2 \
        else (30, 60, 90, 255)
    _png(tmp_path / "g1.png", 120, 120, pix,
         chunk(b"gAMA", struct.pack(">I", 45000)))
    _png(tmp_path / "g2.png", 120, 120, pix,
         chunk(b"gAMA", struct.pack(">I", 220000)))
    verdict = run_check({"type": "diff", "before": "g1.png",
                         "after": "g2.png"}, str(tmp_path))
    assert not verdict.passed
    assert verdict.evidence["mean_diff"] == 0.0
    assert verdict.evidence["identical"] is False
    assert verdict.evidence["color_profile_differs"] is True


@needs_ffmpeg
def test_diff_trivial_bounds_do_not_rescue_each_other(tmp_path):
    _stripes(tmp_path / "a.png", (255, 0, 0, 255))
    _stripes(tmp_path / "b.png", (0, 0, 255, 255))
    combo = {"type": "diff", "before": "a.png", "after": "b.png",
             "max_mean_diff": 255, "max_changed_fraction": 1}
    with pytest.raises(ClaimError):
        parse_claim({"task": "t", "checks": [combo]})
    assert not run_check(combo, str(tmp_path)).passed
    for trivial in ({"min_mean_diff": 0},
                    {"min_changed_fraction": 0},
                    {"max_changed_fraction": 1}):
        check = {"type": "diff", "before": "a.png",
                 "after": "b.png", **trivial}
        with pytest.raises(ClaimError):
            parse_claim({"task": "t", "checks": [check]})
        assert not run_check(check, str(tmp_path)).passed
    # The documented prove-a-change form stays valid.
    parse_claim({"task": "t", "checks": [
        {"type": "diff", "before": "a.png", "after": "b.png",
         "max_mean_diff": 255, "min_mean_diff": 10}]})


# ----------------------------------------------------------------- mcp

def test_mcp_builtin_parity(tmp_path):
    path = tmp_path / "t.txt"
    path.write_text("T\u041eDO list", encoding="utf-8")
    ok, _ = mcp._check_text({"path": str(path),
                             "not_contains": "TODO"})
    assert not ok
    path.write_bytes(b"\x89PNG\r\n\x1a\nhello world")
    ok, _ = mcp._check_text({"path": str(path),
                             "contains": "hello"})
    assert not ok
    path.write_bytes("TODO hello".encode("utf-16-le"))
    ok, _ = mcp._check_text({"path": str(path),
                             "not_contains": "TODO"})
    assert not ok
    path.write_text("\ue000" * 6000, encoding="utf-8")
    ok, _ = mcp._check_text({"path": str(path),
                             "min_length": 5000})
    assert not ok
    path.write_text("real content here", encoding="utf-8")
    ok, _ = mcp._check_text({"path": str(path), "regex": r"\s+"})
    assert not ok
    ok, _ = mcp._check_text({"path": str(path), "contains": []})
    assert not ok
    jpath = tmp_path / "j.json"
    jpath.write_text('{"x": "T\u041eDO"}', encoding="utf-8")
    ok, _ = mcp._check_json({"path": str(jpath),
                             "not_contains": "TODO"})
    assert not ok
    jpath.write_text('{"a": "hello"}', encoding="utf-8")
    ok, _ = mcp._check_json({"path": str(jpath), "key": "a",
                             "contains": []})
    assert not ok
