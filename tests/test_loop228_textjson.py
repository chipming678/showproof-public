"""Loop-228 adversarial tests: text/json/diff round 7.

Bugs exposed and fixed here:
- Needle-side bidi: a not_contains needle spelled
  "SE\\u202eCRET" normalized to its displayed reading SETERC
  only, so the plain forbidden word SECRET PASSed the gate --
  an invisible character in the needle rewrote it. Needles
  now match on either reading (displayed or logical), and
  contains searches the haystack's logical reading too, in
  memory, streaming, parsed-data, command-stream, and the
  MCP builtin.
- Soft-hyphen/dehyphenation breaks: VT/NEL/LS/PS line breaks
  and invisible characters between the soft hyphen, the
  break, and the indent ("secre\\u00ad\\u200b\\ntary",
  "secre-\\u2028tary") PASSed not_contains and false-FAILed
  contains in both engines; a soft hyphen at a chunk
  boundary was stripped from the streaming tail, and an
  unbounded indent after a soft-hyphen break pushed the
  word's first half out of the overlap.
- MCP invisible-set drift: Arabic number signs, U+06DD,
  U+070F, U+0890/U+0891, U+08E2, and Egyptian format
  controls split a forbidden needle in the builtin while
  the engine caught them.
- Enclosing combining marks (keycap/circle/square) and
  Cherokee/Lisu S shapes read as the plain letter but
  PASSed not_contains; braille blank is a visible gap that
  did not fold for a spaced needle.
- Excerpt PII: text/document/url excerpts and the json
  evidence value/failures masked labelled secrets but
  carried a bare SSN/card/email into the receipt; the
  canonical shaped mask also mangled a literal email's
  word boundaries ("mail jane.doe@example.com SSN" ->
  "m***@example.comSSN"), fixed by masking literal PII
  shapes before the folded pass.

Probed sound and pinned: JSON duplicate keys via \\u escape,
nested duplicates, NaN/Infinity/trailing-comma/leading-zero
refusals, subnormal/precision/underflow numbers, deep
nesting, NFC-vs-NFD keys staying distinct (exact values),
dot-path index spellings (-0/01 address the list, a string
is not indexable), double-BOM and overlong-UTF-8 honesty,
a huge needle spanning streaming chunks, and receipt
compare over CRLF/BOM with duplicate-key/NaN refusal.

Run: pytest tests/test_loop228_textjson.py
"""
import glob
import json
import os
import re
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof import checks, compare, mcp  # noqa: E402
from showproof.checks import run_check  # noqa: E402
from showproof.claim import load_claim  # noqa: E402
from showproof.strength import proof_strength  # noqa: E402
from showproof.templates import TEMPLATE_NAMES, get_template  # noqa: E402

ROOT = os.path.join(os.path.dirname(__file__), "..")
M = 1 << 20
RLO = "\u202e"


def _write(tmp_path, name, data):
    path = tmp_path / name
    path.write_bytes(data if isinstance(data, bytes)
                     else data.encode("utf-8"))
    return str(path)


def _both(content, needle, kind="not_contains"):
    """Engine and MCP builtin agree the search fails/passes."""
    engine = bool(checks._contains_failures(
        content, {kind: needle}, "text"))
    builtin = bool(mcp._needle_failures(
        content, {kind: needle}, "text"))
    assert engine == builtin, (content, needle, kind)
    return engine


# ------------------------------------------------ needle bidi --

@pytest.mark.parametrize("content,needle,kind,fails", [
    # The gate needle itself carries the override: either
    # reading present must trip not_contains.
    ("xx SECRET yy", f"SE{RLO}CRET", "not_contains", True),
    ("xx SETERC yy", f"SE{RLO}CRET", "not_contains", True),
    ("xx SECRET yy", f"{RLO}TERCES", "not_contains", True),
    ("xx TERCES yy", f"{RLO}TERCES", "not_contains", True),
    ("xx SECRET yy", f"SE{RLO}CRET", "contains", False),
    ("xx SETERC yy", f"SE{RLO}CRET", "contains", False),
    # Haystack logical reading satisfies contains, as the
    # displayed reading already did.
    (f"SE{RLO}CRET here", "SECRET", "contains", False),
    (f"{RLO}TERCES here", "SECRET", "contains", False),
    (f"SE{RLO}CRET here", "SECRET", "not_contains", True),
])
def test_needle_side_bidi(content, needle, kind, fails):
    assert _both(content, needle, kind) is fails


def test_needle_bidi_streaming_and_parsed(tmp_path):
    path = _write(tmp_path, "big.txt",
                  "x" * (M - 4) + "SECRET end")
    assert checks._file_contains_failures(
        path, {"not_contains": [f"SE{RLO}CRET"]}, "file")
    assert not mcp._check_file(
        {"path": path, "not_contains": f"SE{RLO}CRET"})[0]
    path = _write(tmp_path, "big2.txt",
                  "x" * (M - 4) + f"SE{RLO}CRET end")
    assert not checks._file_contains_failures(
        path, {"contains": ["SECRET"]}, "file")
    assert mcp._check_file(
        {"path": path, "contains": "SECRET"})[0]
    # Parsed JSON value and command stream agree.
    _, failures = checks._check_json(
        {"data": '{"v": "SECRET"}',
         "not_contains": [f"SE{RLO}CRET"]}, ".", None)
    assert failures
    assert checks._stream_contains(
        ("out SECRET",), f"SE{RLO}CRET", forbidden=True)
    assert mcp._stream_contains(
        ("out SECRET",), f"SE{RLO}CRET", forbidden=True)
    assert checks._stream_contains(
        (f"out SE{RLO}CRET",), "SECRET")
    assert mcp._stream_contains((f"out SE{RLO}CRET",), "SECRET")


# ------------------------------------------- hyphen breaks --

@pytest.mark.parametrize("content", [
    "secre\u00ad\u200b\ntary",      # invisible before break
    "secre\u00ad\ufe0f\ntary",      # variation selector
    "secre\u00ad \u200b\n tary",    # invisible in indent
    "secre\u00ad\u2028tary",        # line separator break
    "secre\u00ad\u2029tary",        # paragraph separator
    "secre\u00ad\x0btary",          # vertical tab
    "secre\u00ad\u0085tary",        # NEL
    "secre\u00ad\f tary",           # form feed + indent
])
def test_soft_hyphen_break_variants(content):
    assert _both(content, "secretary")
    assert not _both(content, "secretary", "contains")


@pytest.mark.parametrize("content", [
    "secre-\u2028tary", "secre-\u2029tary",
    "secre-\x0btary", "secre-\u0085tary",
    "secre\u2010\u2028tary", "well-\u2028known",
])
def test_dehyphenation_break_variants(content):
    needle = "well-known" if "well" in content else "secretary"
    assert _both(content, needle)


def test_hyphen_break_streaming_boundaries(tmp_path):
    # Soft hyphen exactly at the chunk boundary.
    path = _write(tmp_path, "a.txt",
                  "x" * (M - 6) + "secre\u00ad\ntary end")
    assert not checks._file_contains_failures(
        path, {"contains": ["secretary"]}, "file")
    assert checks._file_contains_failures(
        path, {"not_contains": ["secretary"]}, "file")
    assert mcp._check_file(
        {"path": path, "contains": "secretary"})[0]
    assert not mcp._check_file(
        {"path": path, "not_contains": "secretary"})[0]
    # Unbounded indent after the break must not push the
    # first half out of the overlap (either engine/kind).
    path = _write(tmp_path, "b.txt",
                  "x" * (M - 10) + "secre\u00ad\n"
                  + " " * 5000 + "tary")
    assert not checks._file_contains_failures(
        path, {"contains": ["secretary"]}, "file")
    assert mcp._check_file(
        {"path": path, "contains": "secretary"})[0]
    path = _write(tmp_path, "c.txt",
                  "x" * (M - 10) + "secre-\u2028"
                  + " " * 5000 + "tary")
    assert checks._file_contains_failures(
        path, {"not_contains": ["secretary"]}, "file")
    assert not mcp._check_file(
        {"path": path, "not_contains": "secretary"})[0]


# -------------------------------------- invisible/confusable --

@pytest.mark.parametrize("splitter", [
    "\u0600", "\u0605", "\u06dd", "\u070f", "\u0890",
    "\u0891", "\u08e2", "\U000110bd", "\U00013430",
])
def test_mcp_invisible_set_parity(splitter):
    assert _both(f"SE{splitter}CRET", "SECRET")


@pytest.mark.parametrize("content,needle", [
    ("S\ufe0f\u20e3ECRET", "SECRET"),   # keycap
    ("S\u20ddECRET", "SECRET"),         # enclosing circle
    ("S\u20deECRET", "SECRET"),         # enclosing square
    ("S\u0488ECRET", "SECRET"),         # Cyrillic enclosing
    ("\u13daECRET", "SECRET"),          # Cherokee S shape
    ("\ua4e2ECRET", "SECRET"),          # Lisu S shape
    ("REPLACE\u2800ME", "REPLACE ME"),  # braille blank gap
])
def test_enclosing_and_blank_fold(content, needle):
    assert _both(content, needle)
    # Positive contains keeps exact spelling for decorated
    # letters (like fullwidth), and a braille blank does not
    # join a spaceless needle.
    assert _both(content, needle, "contains")


def test_braille_blank_does_not_join_spaceless():
    assert not _both("SE\u2800CRET", "SECRET")


# ------------------------------------------------ excerpt PII --

def test_text_excerpt_and_failure_mask_pii(tmp_path):
    _write(tmp_path, "a.txt",
           "mail jane.doe@example.com SSN 123-45-6789 "
           "card 4111 1111 1111 1111 hello")
    result = run_check(
        {"type": "text", "path": "a.txt",
         "contains": ["hello"]}, base_dir=str(tmp_path))
    assert result.passed
    excerpt = result.evidence["excerpt"]
    for raw in ("jane.doe@example.com", "123-45-6789",
                "4111 1111 1111 1111"):
        assert raw not in excerpt
    # Word boundaries survive masking.
    assert excerpt.startswith("mail j***@example.com SSN ")
    result = run_check(
        {"type": "text", "path": "a.txt",
         "contains": ["123-45-6789"]}, base_dir=str(tmp_path))
    # The needle is present, so this passes; a missing PII
    # needle must not quote itself in the failure.
    assert result.passed
    _write(tmp_path, "b.txt", "nothing here at all")
    result = run_check(
        {"type": "text", "path": "b.txt",
         "contains": ["123-45-6789"]}, base_dir=str(tmp_path))
    assert not result.passed
    assert "123-45-6789" not in result.failures[0]


def test_json_value_and_failure_mask_pii(tmp_path):
    _write(tmp_path, "a.json",
           '{"note": "SSN 123-45-6789 jane.doe@example.com",'
           ' "v": 1}')
    result = run_check(
        {"type": "json", "path": "a.json", "key": "note"},
        base_dir=str(tmp_path))
    assert result.passed
    assert "123-45-6789" not in result.evidence["value"]
    assert "jane.doe@example.com" not in result.evidence["value"]
    result = run_check(
        {"type": "json", "path": "a.json", "key": "v",
         "equals": "123-45-6789"}, base_dir=str(tmp_path))
    assert not result.passed
    assert "123-45-6789" not in result.failures[0]


# ---------------------------------------------------- pinned --

@pytest.mark.parametrize("data", [
    '{"a": 1, "\\u0061": 2}',          # duplicate via escape
    '{"a": {"b": 1, "b": 2}}',         # nested duplicate
    '{"v": NaN}', '{"v": Infinity}', '{"v": -Infinity}',
    '{"v": 1,}', '{"v": 01}', '{"v": +1}', '{"v": .5}',
    '{"v": 1} {"w": 2}', '{"v": 1e999}', '{"v": 1e-999}',
    '{"v": 2.5e-324}',                 # subnormal precision
    '{"v": 1.0000000000000001}',
    "[" * 3000 + "]" * 3000,           # pathological depth
])
def test_json_strict_pins(data):
    _, failures = checks._check_json(
        {"data": data, "key": "v"}, ".", None)
    assert failures, data


@pytest.mark.parametrize("data,check,passed", [
    ('{"v": 5e-324}', {"key": "v", "equals": 5e-324}, True),
    ('{"v": 1e-320}', {"key": "v", "equals": 0}, False),
    # NFC and NFD keys are distinct JSON keys (exact values).
    ('{"caf\\u00e9": 1, "cafe\\u0301": 2}',
     {"key": "caf\u00e9", "equals": 1}, True),
    ('{"caf\\u00e9": 1, "cafe\\u0301": 2}',
     {"key": "cafe\u0301", "equals": 2}, True),
    ('[10, 20]', {"key": "-0", "equals": 10}, True),
    ('[10, 20]', {"key": "01", "equals": 20}, True),
    ('{"v": "abc"}', {"key": "v.0", "equals": "a"}, False),
    ('{"v": [1, 2]}', {"key": "v", "contains": 1.0}, True),
])
def test_json_path_and_value_pins(data, check, passed):
    _, failures = checks._check_json(
        {"data": data, **check}, ".", None)
    assert (not failures) is passed, failures


def test_encoding_honesty_pins(tmp_path):
    # Double UTF-8 BOM: text search strips the stray BOM as
    # invisible noise; JSON refuses the second BOM.
    _write(tmp_path, "a.txt", b"\xef\xbb\xbf\xef\xbb\xbfhello")
    assert run_check(
        {"type": "text", "path": "a.txt",
         "contains": ["hello"]}, base_dir=str(tmp_path)).passed
    _write(tmp_path, "a.json",
           b"\xef\xbb\xbf\xef\xbb\xbf{\"v\": 1}")
    assert not run_check(
        {"type": "json", "path": "a.json", "key": "v"},
        base_dir=str(tmp_path)).passed
    # Overlong UTF-8 and odd-length UTF-16 are not text.
    _write(tmp_path, "b.txt", b"hello \xc0\xaf world")
    assert not run_check(
        {"type": "text", "path": "b.txt",
         "not_contains": ["SECRET"]},
        base_dir=str(tmp_path)).passed
    _write(tmp_path, "c.txt", b"\xff\xfeh\x00i")
    assert not run_check(
        {"type": "text", "path": "c.txt",
         "not_contains": ["SECRET"]},
        base_dir=str(tmp_path)).passed


def test_huge_needle_spanning_chunks(tmp_path):
    needle = "ab" * 100000
    path = _write(tmp_path, "big.txt",
                  "x" * (M - 50000) + needle + " end")
    assert not checks._file_contains_failures(
        path, {"contains": [needle]}, "file")
    assert checks._file_contains_failures(
        path, {"not_contains": [needle]}, "file")
    assert mcp._check_file({"path": path, "contains": needle})[0]
    # A needle far larger than the haystack fails cleanly.
    assert checks._file_contains_failures(
        path, {"contains": ["z" * 3000000]}, "file")


def test_long_token_does_not_hang_labelled_scan(tmp_path):
    # The digit gate's JWT alternative was O(n^2) on a long
    # token: a 1MB single-token text file hung the check's
    # labelled-secret scan. Anchoring it to a token start
    # loses no match (the first segment only grows).
    from showproof.strength import _digit_gate
    assert not _digit_gate("x" * 200000)
    assert _digit_gate("tok " + "a" * 30 + "." + "b" * 6
                       + "." + "c" * 30)
    _write(tmp_path, "big.txt", "x" * (M - 10) + " SECRET")
    assert run_check(
        {"type": "text", "path": "big.txt",
         "contains": ["SECRET"]},
        base_dir=str(tmp_path)).passed


def test_compare_receipt_line_endings_and_strictness(tmp_path):
    receipt = {"verdict": "PASS", "checks": [
        {"type": "text", "name": "t", "status": "pass"}]}
    path = _write(tmp_path, "receipt.json",
                  b"\xef\xbb\xbf"
                  + json.dumps(receipt).replace(
                      "\n", "\r\n").encode()
                  + b"\r\n")
    loaded = compare.load_receipt(path)
    assert loaded["verdict"] == "PASS"
    for raw in (b'{"verdict": "PASS", "verdict": "FAIL",'
                b' "checks": []}',
                b'{"verdict": NaN, "checks": []}'):
        path = _write(tmp_path, "bad.json", raw)
        with pytest.raises(compare.CompareError):
            compare.load_receipt(path)


def test_honest_anchors_exact():
    demo = proof_strength(load_claim(os.path.join(
        ROOT, "examples", "demo", "real.claim.json")))
    assert demo["score"] == 98, demo
    # examples/junks is a local-only fixture (git-ignored, absent
    # from the public export): pin its score where it exists,
    # never fail a clean checkout for lacking it.
    junk_path = os.path.join(
        ROOT, "examples", "junks", "junk-01-bouncing-ball",
        "claim.json")
    if os.path.exists(junk_path):
        junk = proof_strength(load_claim(junk_path))
        assert junk["score"] == 100, junk
    exact = {"code": 91, "video": 100, "web": 98, "api": 91,
             "document": 80, "data": 87}
    for name in TEMPLATE_NAMES:
        raw = proof_strength(get_template(name))
        assert raw["score"] == 49, (name, raw)
        blob = re.sub(r"REPLACE_ME[A-Z_]*",
                      "a realistic filled value here",
                      json.dumps(get_template(name)))
        filled = proof_strength(json.loads(blob))
        assert filled["score"] == exact[name], (name, filled)
    assert glob.glob(os.path.join(ROOT, "examples",
                                  "demo", "*.claim.json"))
