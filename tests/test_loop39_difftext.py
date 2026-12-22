"""Loop 39: diff + text + json adversarial round.

Bugs pinned here (all reproduced before the fix):
- Diff was luma-only: an isoluminant red->green swap measured
  mean_diff 0.0 and identical=True, a guaranteed PASS for a
  completely different colour. The metric is now max(luma, mean
  channel diff), which only ever grows versus luma alone.
- Diff scaled B down to A's sampled size: a 64px white thumbnail
  "matched" a 1024px checkerboard (mean 0, identical=True) while
  the swapped pair differed by 122. Comparison now happens at
  the larger side's sampled size, and identical requires the
  same dimensions.
- same_dimensions: false asserted nothing and passed same-size
  images; max_mean_diff: 255 alone and min_mean_diff: 0 passed
  everything/identical images; min_mean_diff alone above 2 was
  unsatisfiable (the default max bound also applied); two blank
  images matched trivially; two diff checks whose after-images
  shared a stem overwrote one shared evidence image.
- A small region changing completely barely moves the mean:
  max/min_changed_fraction now bound the share of visibly
  changed pixels.
- Text: empty/whitespace/zero-width-only files passed; min_length
  counted codepoints, so combining-mark, zero-width, and NUL
  padding inflated a stub to any length (and a family emoji
  counted 7); not_contains "TODO" passed "T\\u200bODO"; a composed
  regex missed a decomposed file.
- Json: 1e-999 underflowed to 0.0 and satisfied equals: 0; a
  bare check on null/{} passed as a stub; string contains did
  not normalize invisible characters or line endings.
- The MCP builtin verifier diverged: [True] equalled [1],
  duplicate keys and NaN parsed, escaped-dot/empty keys were
  mishandled, and text checks had none of the above gates.
"""
import os
import shutil
import struct
import sys
import time
import zlib

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof import checks, checks_document, checks_text, mcp, visual  # noqa: E402
from showproof.checks import run_check  # noqa: E402
from showproof.claim import ClaimError, parse_claim  # noqa: E402

needs_ffmpeg = pytest.mark.skipif(
    not shutil.which("ffmpeg") or not shutil.which("ffprobe"),
    reason="ffmpeg/ffprobe required")


def _png(path, width, height, pixel):
    def chunk(tag, data):
        return (struct.pack(">I", len(data)) + tag + data
                + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))
    rows = b"".join(
        b"\x00" + b"".join(bytes(pixel(x, y)) for x in range(width))
        for y in range(height))
    data = (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height,
                                         8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows))
            + chunk(b"IEND", b""))
    path.write_bytes(data)
    return str(path)


def _stripes(path, colour, width=120, height=120):
    """Vertical colour/white stripes: real content, not blank."""
    return _png(path, width, height,
                lambda x, y: colour if (x // 10) % 2 else (255, 255, 255, 255))


def _checker(path, width=160, height=160, cell=10,
             dark=(0, 0, 0, 255), light=(255, 255, 255, 255)):
    return _png(path, width, height,
                lambda x, y: dark if (x // cell + y // cell) % 2 else light)


def _rejected(check):
    with pytest.raises(ClaimError):
        parse_claim({"task": "t", "checks": [check]})


def _accepted(check):
    parse_claim({"task": "t", "checks": [check]})


# ---------------------------------------------------------------- diff

@needs_ffmpeg
def test_isoluminant_colour_swap_is_not_identical(tmp_path):
    red = _stripes(tmp_path / "red.png", (255, 0, 0, 255))
    green = _stripes(tmp_path / "green.png", (0, 130, 0, 255))
    result = visual.diff_images(red, green)
    assert result["mean_diff"] > 50
    assert result["identical"] is False
    assert result["changed_fraction"] > 0.4
    verdict = run_check({"type": "diff", "before": "red.png",
                         "after": "green.png"}, str(tmp_path))
    assert not verdict.passed


@needs_ffmpeg
def test_thumbnail_reference_cannot_hide_detail(tmp_path):
    small = _png(tmp_path / "small.png", 64, 64,
                 lambda x, y: (255, 255, 255, 255))
    big = _checker(tmp_path / "big.png", 512, 512, cell=8)
    forward = visual.diff_images(small, big)
    swapped = visual.diff_images(big, small)
    assert forward["mean_diff"] > 50
    assert forward["identical"] is False
    assert abs(forward["mean_diff"] - swapped["mean_diff"]) < 1


@needs_ffmpeg
def test_identical_copies_pass_and_min_bound_alone_works(tmp_path):
    _checker(tmp_path / "a.png")
    shutil.copy(tmp_path / "a.png", tmp_path / "b.png")
    _checker(tmp_path / "c.png", dark=(255, 255, 255, 255),
             light=(0, 0, 0, 255))
    match = run_check({"type": "diff", "before": "a.png",
                       "after": "b.png"}, str(tmp_path))
    assert match.passed and match.evidence["identical"] is True
    # min bound alone: no explicit max. Identical must fail and a
    # real change must pass (the default 2.0 match bound used to
    # make min > 2 unsatisfiable).
    unchanged = run_check({"type": "diff", "before": "a.png",
                           "after": "b.png", "min_mean_diff": 5},
                          str(tmp_path))
    assert not unchanged.passed
    changed = run_check({"type": "diff", "before": "a.png",
                         "after": "c.png", "min_mean_diff": 5},
                        str(tmp_path))
    assert changed.passed


@needs_ffmpeg
def test_same_dimensions_false_asserts_difference(tmp_path):
    _checker(tmp_path / "a.png", 120, 120)
    _checker(tmp_path / "b.png", 120, 120)
    _checker(tmp_path / "c.png", 160, 120)
    same = run_check({"type": "diff", "before": "a.png",
                      "after": "b.png", "same_dimensions": False},
                     str(tmp_path))
    assert not same.passed
    assert any("same_dimensions: false" in f for f in same.failures)
    different = run_check(
        {"type": "diff", "before": "a.png", "after": "c.png",
         "same_dimensions": False, "max_mean_diff": 255},
        str(tmp_path))
    assert different.passed


def test_trivial_diff_bounds_rejected():
    base = {"type": "diff", "before": "a.png", "after": "b.png"}
    _rejected({**base, "max_mean_diff": 255})
    _rejected({**base, "min_mean_diff": 0})
    _rejected({**base, "min_changed_fraction": 0})
    _rejected({**base, "max_changed_fraction": 1})
    _rejected({**base, "max_changed_fraction": 1.5})
    _rejected({**base, "min_changed_fraction": 0.5,
               "max_changed_fraction": 0.1})
    _rejected({"type": "screenshot", "path": "s.png",
               "baseline": "base.png", "max_mean_diff": 255})
    # The documented prove-a-change form stays valid.
    _accepted({**base, "min_mean_diff": 5, "max_mean_diff": 255})
    _accepted({**base, "min_changed_fraction": 0.01,
               "max_mean_diff": 255})
    _accepted({**base, "max_changed_fraction": 0.001})
    _accepted(base)


@needs_ffmpeg
def test_small_region_change_caught_by_changed_fraction(tmp_path):
    def base_pixel(x, y):
        return (235, 235, 235, 255) if (x // 8 + y // 8) % 2 \
            else (255, 255, 255, 255)
    _png(tmp_path / "a.png", 640, 640, base_pixel)
    _png(tmp_path / "b.png", 640, 640,
         lambda x, y: (0, 0, 0, 255) if x < 48 and y < 48
         else base_pixel(x, y))
    mean_only = run_check({"type": "diff", "before": "a.png",
                           "after": "b.png"}, str(tmp_path))
    # The mean bound alone passes: this is the gaming hole.
    assert mean_only.passed
    assert mean_only.evidence["changed_fraction"] > 0.003
    bounded = run_check(
        {"type": "diff", "before": "a.png", "after": "b.png",
         "max_changed_fraction": 0.001}, str(tmp_path))
    assert not bounded.passed
    assert any("changed fraction" in f for f in bounded.failures)


@needs_ffmpeg
def test_global_tint_shift_is_not_a_visible_change(tmp_path):
    _checker(tmp_path / "a.png", dark=(100, 100, 100, 255),
             light=(200, 200, 200, 255))
    _checker(tmp_path / "b.png", dark=(105, 105, 105, 255),
             light=(205, 205, 205, 255))
    verdict = run_check(
        {"type": "diff", "before": "a.png", "after": "b.png",
         "min_mean_diff": 5, "max_mean_diff": 255,
         "min_changed_fraction": 0.01}, str(tmp_path))
    assert not verdict.passed
    assert verdict.evidence["changed_fraction"] == 0.0


@needs_ffmpeg
def test_alpha_only_difference_counts_hidden_rgb_does_not(tmp_path):
    opaque = _png(tmp_path / "opaque.png", 100, 100,
                  lambda x, y: (0, 0, 0, 255) if x < 50
                  else (255, 255, 255, 255))
    transparent = _png(tmp_path / "transp.png", 100, 100,
                       lambda x, y: (0, 0, 0, 0) if x < 50
                       else (255, 255, 255, 255))
    assert visual.diff_images(opaque, transparent)["mean_diff"] > 50
    red_hidden = _png(tmp_path / "rh.png", 60, 60,
                      lambda x, y: (255, 0, 0, 0))
    blue_hidden = _png(tmp_path / "bh.png", 60, 60,
                       lambda x, y: (0, 0, 255, 0))
    hidden = visual.diff_images(red_hidden, blue_hidden)
    assert hidden["mean_diff"] == 0.0 and hidden["identical"] is True


@needs_ffmpeg
def test_blank_blank_match_fails_but_colour_change_passes(tmp_path):
    _png(tmp_path / "red.png", 100, 100, lambda x, y: (255, 0, 0, 255))
    shutil.copy(tmp_path / "red.png", tmp_path / "red2.png")
    _png(tmp_path / "blue.png", 100, 100, lambda x, y: (0, 0, 255, 255))
    match = run_check({"type": "diff", "before": "red.png",
                       "after": "red2.png"}, str(tmp_path))
    assert not match.passed
    assert any("blank" in f for f in match.failures)
    change = run_check({"type": "diff", "before": "red.png",
                        "after": "blue.png", "min_mean_diff": 5,
                        "max_mean_diff": 255}, str(tmp_path))
    assert change.passed


@needs_ffmpeg
def test_diff_evidence_images_do_not_collide(tmp_path):
    _checker(tmp_path / "before.png", 120, 120)
    (tmp_path / "x").mkdir()
    (tmp_path / "y").mkdir()
    _checker(tmp_path / "x" / "shot.png", 120, 120)
    _checker(tmp_path / "y" / "shot.png", 120, 120,
             dark=(255, 255, 255, 255), light=(0, 0, 0, 255))
    bundle = str(tmp_path / "bundle")
    first = run_check({"type": "diff", "before": "before.png",
                       "after": "x/shot.png"}, str(tmp_path), bundle)
    second = run_check({"type": "diff", "before": "before.png",
                        "after": "y/shot.png", "min_mean_diff": 5},
                       str(tmp_path), bundle)
    assert first.passed and second.passed
    path_a = first.evidence["diff_image"]
    path_b = second.evidence["diff_image"]
    assert path_a != path_b
    assert os.path.isfile(path_a) and os.path.isfile(path_b)
    with open(path_a, "rb") as fh:
        bytes_a = fh.read()
    with open(path_b, "rb") as fh:
        bytes_b = fh.read()
    assert bytes_a != bytes_b


# ---------------------------------------------------------------- text

def _text(tmp_path, content, check, name="t.txt"):
    (tmp_path / name).write_text(content, encoding="utf-8")
    return run_check({"type": "text", "path": name, **check},
                     str(tmp_path))


def test_blank_text_fails(tmp_path):
    for content in ("", "   \n\t  ", "\u200b" * 500, "\u0301" * 500):
        verdict = _text(tmp_path, content, {})
        assert not verdict.passed, repr(content[:20])
    # Explicit emptiness claim still passes.
    assert _text(tmp_path, "", {"min_length": 0}).passed
    # Absence from a blank file is vacuous, not proof.
    assert not _text(tmp_path, "  \n",
                     {"not_contains": "TODO"}).passed


def test_min_length_counts_content_not_codepoints(tmp_path):
    decomposed = "e\u0301" * 3000  # 3000 visible, 6000 codepoints
    assert not _text(tmp_path, decomposed,
                     {"min_length": 5000}).passed
    verdict = _text(tmp_path, decomposed, {"min_length": 3000})
    assert verdict.passed
    assert verdict.evidence["content_length"] == 3000
    # Invisible and NUL padding do not count.
    assert not _text(tmp_path, "real " + "\u200b" * 6000,
                     {"min_length": 5000}).passed
    assert not _text(tmp_path, "hello\x00" * 100,
                     {"min_length": 501}).passed
    # A ZWJ family emoji is one character, not seven.
    family = "\U0001f468\u200d\U0001f469\u200d\U0001f467" * 100
    verdict = _text(tmp_path, family, {"min_length": 100})
    assert verdict.passed
    assert verdict.evidence["content_length"] == 100
    assert not _text(tmp_path, family, {"min_length": 101}).passed
    # CRLF counts once, like LF.
    verdict = _text(tmp_path, "ab\r\n" * 100, {"min_length": 300})
    assert verdict.passed
    assert verdict.evidence["content_length"] == 300


def test_not_contains_cannot_hide_behind_invisible_chars(tmp_path):
    verdict = _text(tmp_path, "T\u200bODO and T\u2060ODO",
                    {"not_contains": "TODO"})
    assert not verdict.passed
    # And contains is not defeated by the same noise.
    assert _text(tmp_path, "the T\u200bODO list",
                 {"contains": "TODO"}).passed
    # A needle of invisible characters only is trivial.
    _rejected({"type": "text", "path": "t.txt",
               "contains": "\u200b\u200d"})
    _rejected({"type": "text", "path": "t.txt",
               "not_contains": "\ufeff"})
    assert not _text(tmp_path, "real content here",
                     {"contains": "\u200b"}).passed


def test_contains_list_every_entry_must_hold(tmp_path):
    content = "alpha beta gamma"
    assert _text(tmp_path, content,
                 {"contains": ["alpha", "gamma"]}).passed
    assert not _text(tmp_path, content,
                     {"contains": ["alpha", "delta"]}).passed
    assert not _text(tmp_path, content,
                     {"not_contains": ["delta", "beta"]}).passed


def test_regex_nfc_and_catastrophic_timeout(tmp_path, monkeypatch):
    assert _text(tmp_path, "cafe\u0301 open",
                 {"regex": "café"}).passed
    # _regex_search lives in checks_text now; _extract_consistent
    # in checks_document reads the same constant from its own
    # namespace, so shrink both, as the single pre-split patch did.
    monkeypatch.setattr(checks_text, "_REGEX_TIMEOUT", 1)
    monkeypatch.setattr(checks_document, "_REGEX_TIMEOUT", 1)
    start = time.time()
    verdict = _text(tmp_path, "a" * 40 + "b",
                    {"regex": "(a+)+$"})
    assert not verdict.passed
    assert time.time() - start < 4
    assert any("did not finish" in f for f in verdict.failures)


def test_text_utf16_bom_encoding(tmp_path):
    (tmp_path / "u.txt").write_bytes(
        "hello TODO world".encode("utf-16"))
    verdict = run_check({"type": "text", "path": "u.txt",
                         "contains": "hello",
                         "not_contains": "FIXME"}, str(tmp_path))
    assert verdict.passed
    verdict = run_check({"type": "text", "path": "u.txt",
                         "not_contains": "TODO"}, str(tmp_path))
    assert not verdict.passed


# ---------------------------------------------------------------- json

def _json(tmp_path, content, check):
    (tmp_path / "j.json").write_text(content, encoding="utf-8")
    return run_check({"type": "json", "path": "j.json", **check},
                     str(tmp_path))


def test_json_dot_path_arrays_and_escaped_dots(tmp_path):
    doc = '{"a.b": {"c": 1}, "items": [{"name": "x"}, {"name": "y"}],' \
          ' "": {"": 5}, "s": "xyz"}'
    assert _json(tmp_path, doc,
                 {"key": r"a\.b.c", "equals": 1}).passed
    assert _json(tmp_path, doc,
                 {"key": "items.-1.name", "equals": "y"}).passed
    assert _json(tmp_path, doc,
                 {"key": "items.01.name", "equals": "y"}).passed
    assert _json(tmp_path, doc, {"key": ".", "equals": 5}).passed
    # No string indexing through a scalar.
    assert not _json(tmp_path, doc,
                     {"key": "s.0", "equals": "x"}).passed
    assert not _json(tmp_path, doc,
                     {"key": "items.2.name", "equals": "z"}).passed
    assert _json(tmp_path, doc,
                 {"key": "items.9", "exists": False}).passed


def test_json_equals_and_contains_type_strictness(tmp_path):
    assert not _json(tmp_path, '{"v": [true]}',
                     {"key": "v", "equals": [1]}).passed
    assert not _json(tmp_path, '{"v": {"x": true}}',
                     {"key": "v", "equals": {"x": 1}}).passed
    assert _json(tmp_path, '{"v": 1.0}',
                 {"key": "v", "equals": 1}).passed
    assert not _json(tmp_path, '[true]', {"contains": [1]}).passed
    assert not _json(tmp_path, '[1]', {"contains": [True]}).passed
    # A list needle is a list of needles; nest to probe a member
    # that is itself a list.
    assert _json(tmp_path, '[1, 2]', {"contains": [1, 2]}).passed
    assert not _json(tmp_path, '[[1, 2]]',
                     {"contains": [1, 2]}).passed
    assert _json(tmp_path, '[[1, 2]]',
                 {"contains": [[1, 2]]}).passed
    # Object keys are exact, including invisible spellings.
    assert _json(tmp_path, '{"TODO": 1}',
                 {"contains": "TODO"}).passed
    assert not _json(tmp_path, '{"T\\u200bODO": 1}',
                     {"contains": "TODO"}).passed


def test_json_string_contains_normalizes_like_text(tmp_path):
    assert _json(tmp_path, '{"v": "T\\u200bODO list"}',
                 {"key": "v", "contains": "TODO"}).passed
    assert _json(tmp_path, '{"v": "a\\r\\nb"}',
                 {"key": "v", "contains": "a\nb"}).passed
    assert _json(tmp_path, '{"v": "cafe\\u0301"}',
                 {"key": "v", "contains": "café"}).passed
    # Non-string needles never coerce into a substring search.
    assert not _json(tmp_path, '{"v": "abc123"}',
                     {"key": "v", "contains": 123}).passed


def test_json_underflow_and_bare_stub(tmp_path):
    verdict = _json(tmp_path, '{"v": 1e-999}',
                    {"key": "v", "equals": 0})
    assert not verdict.passed
    assert any("underflows" in f for f in verdict.failures)
    assert _json(tmp_path, '{"v": 0.0}',
                 {"key": "v", "equals": 0}).passed
    for doc in ("null", "{}", "[]", '""'):
        assert not _json(tmp_path, doc, {}).passed, doc
    # Explicit emptiness claims still pass.
    assert _json(tmp_path, "null", {"equals": None}).passed
    assert _json(tmp_path, '{"a": 1}',
                 {"key": "b", "exists": False}).passed
    assert _json(tmp_path, '{"a": 1}', {}).passed


# ------------------------------------------------------- MCP builtin

def test_mcp_builtin_json_parity(tmp_path):
    path = tmp_path / "j.json"
    path.write_text("[true]", encoding="utf-8")
    ok, _ = mcp._check_json({"path": str(path), "equals": [1]})
    assert not ok
    path.write_text('{"a": 1, "a": 2}', encoding="utf-8")
    ok, _ = mcp._check_json({"path": str(path), "key": "a",
                             "equals": 2})
    assert not ok
    path.write_text('{"v": NaN}', encoding="utf-8")
    ok, _ = mcp._check_json({"path": str(path), "key": "v",
                             "exists": True})
    assert not ok
    path.write_text('{"a.b": 3, "": 4}', encoding="utf-8")
    ok, _ = mcp._check_json({"path": str(path), "key": r"a\.b",
                             "equals": 3})
    assert ok
    ok, _ = mcp._check_json({"path": str(path), "key": "",
                             "exists": False})
    assert not ok
    path.write_text('{"v": "REPLACE\\u005fME"}', encoding="utf-8")
    ok, _ = mcp._check_json({"path": str(path),
                             "not_contains": "REPLACE_ME"})
    assert not ok
    path.write_text("null", encoding="utf-8")
    ok, _ = mcp._check_json({"path": str(path)})
    assert not ok


def test_mcp_builtin_text_parity(tmp_path):
    path = tmp_path / "t.txt"
    path.write_text("T\u200bODO", encoding="utf-8")
    ok, _ = mcp._check_text({"path": str(path),
                             "not_contains": "TODO"})
    assert not ok
    path.write_text("e\u0301" * 3000, encoding="utf-8")
    ok, _ = mcp._check_text({"path": str(path), "min_length": 5000})
    assert not ok
    path.write_text("\u200b" * 100, encoding="utf-8")
    ok, _ = mcp._check_text({"path": str(path)})
    assert not ok
    # Diff has no builtin implementation: it must fail closed.
    result = mcp._builtin_verify({"checks": [
        {"type": "diff", "before": "a.png", "after": "b.png"}]})
    assert result["verdict"] == "FAIL"
