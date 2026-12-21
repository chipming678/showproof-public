"""Loop-8 adversarial QA round 2: text/json checks.

Attacks that passed (or crashed / hung) before this round:
- a UTF-16/32 file carried a forbidden needle straight past
  not_contains (contains searched raw UTF-8 bytes while regex
  decoded the BOM), and contains false-failed the same file;
- a decomposed-accent spelling slipped past a composed
  not_contains needle;
- json contains coerced types (contains: 123 matched "abc123",
  contains: true matched "True story") and crashed on an
  unhashable needle against an object value;
- json key indexes accepted non-ASCII digits ('٣' == 3, '²'
  crashed int(), a 5000-digit index crashed the digit cap);
- a double BOM was stripped, accepting invalid JSON;
- equals said inf == inf;
- trivial regexes "..", "\\w\\w", "[\\s\\S]{2}" evaded the probe
  set via its one-character probe, and document regex had no
  trivial guard at all (".*" proved a PDF);
- a huge json value was embedded whole in evidence (receipt
  duplication / RecursionError on deep nesting) and failure
  messages built the full repr before truncating (a 5000-digit
  claimed int crashed repr itself);
- regex search JSON-escaped the text to the child, inflating a
  16MB escape-heavy file to ~100MB of pipe traffic (the huge
  fixtures here are real text, not sparse NUL padding: the
  loop-57 binary-format gate rightly refuses NUL/latin-1 tails
  even when the needle sits at the start, so a sparse file can
  no longer stand in for a huge text deliverable);
- min_length compared against the 16MB prefix, failing a 20MB
  file that really had the claimed characters.

Run: pytest tests/test_loop8_text.py
"""
import json
import os
import sys
import time

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.checks import run_check
from showproof.claim import ClaimError, load_claim


def _write(tmp_path, name, data):
    path = tmp_path / name
    path.write_bytes(data if isinstance(data, bytes)
                     else data.encode("utf-8"))
    return str(path)


def _claim(tmp_path, check):
    path = tmp_path / "claim.json"
    path.write_text(json.dumps(
        {"task": "t", "claim": "c", "checks": [check]}))
    return str(path)


# ---------------------------------------------------------- encoding

@pytest.mark.parametrize("encoding", ["utf-16", "utf-32",
                                      "utf-16-be", "utf-32-be"])
def test_bom_encoded_not_contains_cannot_hide(tmp_path, encoding):
    # utf-16/32 add a BOM; -be variants need one prepended.
    raw = "hello SECRET world".encode(encoding)
    if encoding.endswith("-be"):
        raw = (b"\xfe\xff" if "16" in encoding
               else b"\x00\x00\xfe\xff") + raw
    _write(tmp_path, "a.txt", raw)
    banned = run_check({"type": "text", "path": "a.txt",
                        "not_contains": "SECRET"},
                       base_dir=str(tmp_path))
    assert not banned.passed, encoding
    wanted = run_check({"type": "text", "path": "a.txt",
                        "contains": "hello"},
                       base_dir=str(tmp_path))
    assert wanted.passed, (encoding, wanted.failures)
    # file check shares the streamed search
    as_file = run_check({"type": "file", "path": "a.txt",
                         "not_contains": "SECRET"},
                        base_dir=str(tmp_path))
    assert not as_file.passed, encoding


def test_utf16_needle_split_across_chunks(tmp_path):
    # Needle straddling the 1MB stream chunk, in UTF-16.
    text = "x" * (600 * 1024) + "NEEDLE" + "y" * 100
    _write(tmp_path, "a.txt", text.encode("utf-16"))
    result = run_check({"type": "text", "path": "a.txt",
                        "contains": "NEEDLE"},
                       base_dir=str(tmp_path))
    assert result.passed, result.failures


def test_decomposed_accent_matches_composed_needle(tmp_path):
    _write(tmp_path, "a.txt", "cafe\u0301 SECRET")  # decomposed é
    banned = run_check({"type": "text", "path": "a.txt",
                        "not_contains": "caf\u00e9"},  # composed
                       base_dir=str(tmp_path))
    assert not banned.passed
    wanted = run_check({"type": "text", "path": "a.txt",
                        "contains": "caf\u00e9"},
                       base_dir=str(tmp_path))
    assert wanted.passed, wanted.failures


def test_double_bom_json_is_invalid(tmp_path):
    _write(tmp_path, "a.json", "\ufeff\ufeff{\"a\": 1}")
    result = run_check({"type": "json", "path": "a.json",
                        "key": "a", "equals": 1},
                       base_dir=str(tmp_path))
    assert not result.passed
    assert "invalid JSON" in result.failures[0]
    # a single BOM is still honoured
    _write(tmp_path, "b.json", b"\xef\xbb\xbf{\"a\": 1}")
    ok = run_check({"type": "json", "path": "b.json",
                    "key": "a", "equals": 1},
                   base_dir=str(tmp_path))
    assert ok.passed, ok.failures


# ------------------------------------------------- json equals/contains

def test_json_contains_never_coerces_types(tmp_path):
    _write(tmp_path, "a.json",
           json.dumps({"s": "abc123 True", "o": {"a": 1}}))
    for needle in (123, True, 1.0, None, ["x"], {"x": 1}):
        result = run_check({"type": "json", "path": "a.json",
                            "key": "s", "contains": [needle]},
                           base_dir=str(tmp_path))
        assert not result.passed, needle
        assert "check errored" not in result.failures[0]
    ok = run_check({"type": "json", "path": "a.json", "key": "s",
                    "contains": "123"},
                   base_dir=str(tmp_path))
    assert ok.passed, ok.failures


def test_json_contains_object_unhashable_needle_fails_cleanly(tmp_path):
    _write(tmp_path, "a.json", json.dumps({"o": {"a": 1}}))
    for needle in ([["x"]], [{"a": 1}], [1], [True]):
        result = run_check({"type": "json", "path": "a.json",
                            "key": "o", "contains": needle},
                           base_dir=str(tmp_path))
        assert not result.passed, needle
        assert "check errored" not in result.failures[0], needle
    ok = run_check({"type": "json", "path": "a.json", "key": "o",
                    "contains": "a"},
                   base_dir=str(tmp_path))
    assert ok.passed, ok.failures


def test_json_equals_non_finite_never_matches(tmp_path):
    _write(tmp_path, "a.json", '{"v": 1}')
    for claimed in (float("inf"), float("-inf"), float("nan"),
                    {"x": float("inf")}):
        result = run_check({"type": "json", "path": "a.json",
                            "key": "v", "equals": claimed},
                           base_dir=str(tmp_path))
        assert not result.passed, claimed


def test_json_key_index_ascii_digits_only(tmp_path):
    _write(tmp_path, "a.json", "[10, 20, 30, 40]")
    for key in ("²", "٣", "9" * 5000, "+1", " 1", "1_0", "--1"):
        result = run_check({"type": "json", "path": "a.json",
                            "key": key, "equals": 40},
                           base_dir=str(tmp_path))
        assert not result.passed, key
        assert "check errored" not in result.failures[0], key
        assert len(result.failures[0]) < 300, key
    ok = run_check({"type": "json", "path": "a.json", "key": "-1",
                    "equals": 40}, base_dir=str(tmp_path))
    assert ok.passed, ok.failures


# ------------------------------------------------------------- regex

@pytest.mark.parametrize("pattern", [
    "..", r"\w\w", r"[\s\S]{2}", r"(?![x]$)[\s\S]", ".{2,}",
    r"\w+", ".*", ".+", r"[A-Za-z0-9]{2}",
])
def test_trivial_text_regex_rejected(tmp_path, pattern):
    _write(tmp_path, "a.txt", "hello world")
    with pytest.raises(ClaimError):
        load_claim(_claim(tmp_path, {"type": "text", "path": "a.txt",
                                     "regex": pattern}))


@pytest.mark.parametrize("pattern", [".*", ".+", "", "..", r"\w\w"])
def test_trivial_document_regex_rejected(tmp_path, pattern):
    _write(tmp_path, "a.md", "# Report\n\nRevenue up.\n")
    with pytest.raises(ClaimError):
        load_claim(_claim(tmp_path, {"type": "document",
                                     "path": "a.md",
                                     "regex": pattern}))


@pytest.mark.parametrize("pattern", [
    r"Revenue.*\$[0-9]", r"\d{5}", "hell.", r"^# ", r"[A-Z][a-z]+",
    r"tests: \d+ passed",
])
def test_specific_regex_still_allowed(tmp_path, pattern):
    _write(tmp_path, "a.txt", "hello world")
    load_claim(_claim(tmp_path, {"type": "text", "path": "a.txt",
                                 "regex": pattern}))


def test_huge_regex_pattern_rejected(tmp_path):
    _write(tmp_path, "a.txt", "hello")
    with pytest.raises(ClaimError):
        load_claim(_claim(tmp_path, {"type": "text", "path": "a.txt",
                                     "regex": "a" * 70000}))
    # direct API: clean FAIL, not a compile-time hang
    result = run_check({"type": "text", "path": "a.txt",
                        "regex": "a" * 70000},
                       base_dir=str(tmp_path))
    assert not result.passed
    assert "65536" in result.failures[0]


def test_regex_on_huge_escape_heavy_text_is_fast(tmp_path):
    # 17MB file: searched prefix is 16MB, mostly double quotes.
    # JSON-escaping that to the regex child doubled the pipe
    # traffic (NUL/control filler escaped 6x, but a NUL-padded
    # file is binary, not a text deliverable -- see the gate
    # pin below); the binary pipe protocol must stay fast.
    path = tmp_path / "huge.txt"
    with open(path, "wb") as fh:
        fh.write(b"a" * 100)
        chunk = b'"' * (1024 * 1024)
        for _ in range(17):
            fh.write(chunk)
    started = time.time()
    result = run_check({"type": "text", "path": "huge.txt",
                        "regex": "a{50}"},
                       base_dir=str(tmp_path))
    assert result.passed, result.failures
    assert time.time() - started < 4


def test_catastrophic_regex_still_times_out_as_fail(tmp_path):
    _write(tmp_path, "a.txt", "a" * 30 + "!")
    result = run_check({"type": "text", "path": "a.txt",
                        "regex": "(a+)+$"},
                       base_dir=str(tmp_path))
    assert not result.passed
    assert "did not finish" in result.failures[0]


# -------------------------------------------------------------- huge

def test_huge_json_value_evidence_is_capped(tmp_path):
    _write(tmp_path, "a.json",
           json.dumps({"v": ["x" * 100] * 20000}))
    result = run_check({"type": "json", "path": "a.json", "key": "v",
                        "equals": []},
                       base_dir=str(tmp_path))
    assert not result.passed
    assert len(result.failures[0]) < 600
    evidence = result.evidence["value"]
    assert evidence["_truncated"] is True
    assert evidence["length"] == 20000
    assert len(json.dumps(result.to_dict())) < 5000


def test_deep_json_value_evidence_serializes(tmp_path):
    depth = 5000
    _write(tmp_path, "a.json",
           '{"v": ' + "[" * depth + "]" * depth + "}")
    result = run_check({"type": "json", "path": "a.json", "key": "v"},
                       base_dir=str(tmp_path))
    assert result.passed, result.failures
    assert result.evidence["value"]["_truncated"] is True
    json.dumps(result.to_dict())  # receipt must not RecursionError


def test_small_json_value_evidence_stays_exact(tmp_path):
    _write(tmp_path, "a.json", '{"v": {"a": [1, "x", true]}}')
    result = run_check({"type": "json", "path": "a.json", "key": "v"},
                       base_dir=str(tmp_path))
    assert result.passed, result.failures
    assert result.evidence["value"] == {"a": [1, "x", True]}


def test_bigint_equals_failure_does_not_crash_repr(tmp_path):
    _write(tmp_path, "a.json", '{"v": 1}')
    result = run_check({"type": "json", "path": "a.json", "key": "v",
                        "equals": 10 ** 5000},
                       base_dir=str(tmp_path))
    assert not result.passed
    assert "check errored" not in result.failures[0]
    assert "digit integer" in result.failures[0]


def test_huge_needle_failure_message_bounded(tmp_path):
    _write(tmp_path, "a.txt", "hello")
    result = run_check({"type": "text", "path": "a.txt",
                        "contains": "z" * 100000},
                       base_dir=str(tmp_path))
    assert not result.passed
    assert len(result.failures[0]) < 600


def test_min_length_counts_whole_huge_file(tmp_path):
    path = tmp_path / "huge.txt"
    with open(path, "wb") as fh:
        # Real characters: min_length counts content characters,
        # so a sparse NUL-padded file no longer measures 20M.
        fh.write(b"a" * (20 * 1024 * 1024))
    result = run_check({"type": "text", "path": "huge.txt",
                        "min_length": 17 * 1024 * 1024},
                       base_dir=str(tmp_path))
    assert result.passed, result.failures
    assert result.evidence["length"] == 20 * 1024 * 1024
    too_much = run_check({"type": "text", "path": "huge.txt",
                          "min_length": 21 * 1024 * 1024},
                         base_dir=str(tmp_path))
    assert not too_much.passed


def test_needle_longer_than_stream_chunk_still_found(tmp_path):
    needle = "N" * 2_500_000
    _write(tmp_path, "a.txt", "x" * 100 + needle + "y" * 100)
    result = run_check({"type": "text", "path": "a.txt",
                        "contains": needle},
                       base_dir=str(tmp_path))
    assert result.passed, result.failures[:1]


def test_contains_found_early_in_huge_text_file_is_fast(tmp_path):
    # 128MB of real text, needle at the start. The binary-format
    # gate must still validate the whole file before PASS (a
    # needle early does not excuse a binary tail), but that pass
    # is C-speed decode/NUL scan and the contains search itself
    # stops at the first chunk, so the verdict stays fast. A
    # sparse NUL-padded stand-in would now -- correctly -- FAIL
    # the gate instead of proving anything about text perf.
    path = tmp_path / "huge.txt"
    with open(path, "wb") as fh:
        fh.write(b"NEEDLE" + b"a" * 100 + b"\n")
        chunk = b"word " * (200 * 1024)  # 1MB
        for _ in range(128):
            fh.write(chunk)
    started = time.time()
    result = run_check({"type": "text", "path": "huge.txt",
                        "contains": "NEEDLE"},
                       base_dir=str(tmp_path))
    assert result.passed, result.failures
    assert time.time() - started < 4


def test_streamed_contains_stops_once_verdict_settled(tmp_path,
                                                        monkeypatch):
    # The early exit itself, pinned deterministically at the
    # layer that owns it: the streamed search shared by text and
    # file checks must stop reading once every wanted needle is
    # found and nothing is banned. Sparse is fine here -- this
    # layer makes no text-format claim (the text gate above it
    # does, and the file check is the binary escape hatch).
    from showproof import checks

    path = tmp_path / "huge.bin"
    with open(path, "wb") as fh:
        fh.write(b"NEEDLE" + b"a" * 100)
        fh.truncate(512 * 1024 * 1024)
    real_open = open
    read_total = [0]

    class CountingReader:
        def __init__(self, fh):
            self._fh = fh

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return self._fh.__exit__(*exc)

        def read(self, size=-1):
            data = self._fh.read(size)
            read_total[0] += len(data)
            return data

    def counting_open(file, mode="r", *args, **kwargs):
        fh = real_open(file, mode, *args, **kwargs)
        if str(file) == str(path) and "b" in mode:
            return CountingReader(fh)
        return fh

    monkeypatch.setattr("builtins.open", counting_open)
    failures = checks._file_contains_failures(
        str(path), {"contains": "NEEDLE"}, "text")
    assert failures == []
    # First 1MB chunk settles it; allow one chunk of slack, not
    # a 512MB stream to EOF.
    assert read_total[0] <= 2 * 1024 * 1024


def test_needle_early_does_not_excuse_binary_tail(tmp_path):
    # Settlement pin (loop-57 gate vs loop-8 perf fixtures): a
    # text claim is about the whole deliverable, so finding the
    # needle early never turns a binary file into a PASS --
    # however small the binary fraction. The same bytes are a
    # legitimate file-check contains.
    for name, raw in (
            ("nul-tail.txt", b"NEEDLE hello" + b"\x00" * 100000),
            ("one-nul.txt", b"NEEDLE hello world content\x00"),
            ("latin-tail.txt",
             b"NEEDLE hello " + "café".encode("latin-1") * 1000)):
        _write(tmp_path, name, raw)
        result = run_check({"type": "text", "path": name,
                            "contains": "NEEDLE"},
                           base_dir=str(tmp_path))
        assert not result.passed, name
        as_file = run_check({"type": "file", "path": name,
                             "contains": "NEEDLE"},
                            base_dir=str(tmp_path))
        assert as_file.passed, (name, as_file.failures)
    # Needle absent + binary tail: FAIL, and the format reason
    # is reported alongside the missing needle.
    _write(tmp_path, "absent.txt", b"hello world" + b"\x00" * 1000)
    result = run_check({"type": "text", "path": "absent.txt",
                        "contains": "NEEDLE"},
                       base_dir=str(tmp_path))
    assert not result.passed
    assert any("NUL" in failure for failure in result.failures)
