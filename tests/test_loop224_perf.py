"""Loop-224 perf round 9 guards: identical-output speedups.

Profile notes (swarm-loaded VM, wall-clock noisy, so these pin
call/scan counts and exact equivalence, not timings). Baselines
measured before:

- The fold-suspicion character class spelled the small-cap V
  (U+2C7D) as U+02C7 + "d", putting a literal "d" in the class:
  every ordinary text containing that letter paid the per-char
  fold walk in mask/labelled/report scrubbing. Lint on a
  200-check claim folded 1,433 times, explain 5,225, history
  trend on 200 entries 1,606; after, 22 / 811 (the known-secret
  scrubber's deliberate fold, now ASCII-fast) / 3. The mirror
  class in report.py had the same typo, and the real U+2C7D
  was not suspicious at all. Control characters joined the
  class so control-split shapes the accidental "d" used to
  catch ("api_key\\x7f\\x7f=...") still fold and mask; a
  3,043-string fuzz corpus vs the old code differs only where
  masking got stronger (control splits without a "d"),
  whitespace is preserved instead of eaten by a folded span,
  or an SSN glued to an email keeps its designed last-4.
- _fold_view walked every character (NFKD + category) even for
  pure ASCII, which folds to itself; the known-secret
  scrubber folds every prose string. Kept runs now come from
  one regex scan, index map included, byte-identical
  (21,396-case equivalence vs the old walk, all flag pairs).
- _core_occurrence_re refused prefix core pairs, and the
  trigger set has one ("mfa"/"mfa."), so the one-pass
  occurrence scan never engaged for it: every short string
  paid ~105 substring finds in _secret_triggered. Same-delta
  prefixes attempt the identical position, so they are safe;
  different-delta prefixes still refuse. _cores_present and
  scaffold's _looks_secret core gate had the same per-core
  find loop on short strings (65 / 42 finds per member name).
- _document_needles gated its per-line control search on a
  pattern that matches "\\n", so every multiline document
  paid the search per line (30k searches on a 30k-line
  report). The gate now excludes line boundaries splitlines()
  removes, which can never appear in a raw line.
- Archive scaffolding judged root members twice (basename ==
  full name) and repeated basenames per directory;
  _looks_secret verdicts cache per pass.
- Data distinct counting: _canon paid both numeric fullmatch
  regexes (plus the date match, plus re._compile lookups) for
  every word cell, and _canon_key re-walked the same column
  names per row. Numeric/date shapes gate on their first
  character, patterns precompile, keys cache (bounded).
  5,063-case equivalence vs the old canon source.
- explain's digit gate walked every character
  (any(ch.isdigit())); one [0-9] scan settles it (non-ASCII
  already takes the redact branch). MCP _frame_safe regex-
  scanned every frame string for surrogates; ASCII cannot
  carry one.
"""
import json
import os
import re
import sys
import zipfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof import explain, mcp, report, scaffold, strength  # noqa: E402
from showproof.strength import proof_strength  # noqa: E402
from showproof.templates import get_template  # noqa: E402

ROOT = os.path.join(os.path.dirname(__file__), "..")


# ------------------------------------------------------- fold gate --

def test_ordinary_d_text_is_not_fold_suspicious():
    for text in ("distinctive needle phrase 123 xyz",
                 "build the quarterly rendering report artifact",
                 "deadbeef deadbeef", "word " * 50):
        assert strength._fold_suspicious(text) is False, text
        assert report._FOLD_SUSPICIOUS_RE.search(text) is None, text


def test_small_cap_v_and_controls_are_fold_suspicious():
    # U+2C7D folds to "V" via the confusables table; the typo'd
    # class missed it. Controls are dropped by the fold, so a
    # control-split shape must still trigger it.
    assert strength._fold_suspicious("\u2c7dalue") is True
    assert report._FOLD_SUSPICIOUS_RE.search("\u2c7dalue")
    for text in ("api_key\x7f\x7f=abcd1234efgh",
                 "sk-\x00live-abcdefgh12345678",
                 "Bearer\x00 abcdefgh12345678"):
        assert strength._fold_suspicious(text) is True, repr(text)


def test_control_split_shapes_still_mask():
    assert "abcd1234efgh" not in strength.mask_secret_shaped(
        "api_key\x7f\x7f=abcd1234efgh done")
    assert strength.secret_shaped_in(
        "api_key\x00=abcdefgh12345678") is True
    assert "abcdefgh12345678" not in report._scrub_secrets(
        "api_key\x7f:abcdefgh12345678 done")


def test_ordinary_strings_pay_no_fold_walk(monkeypatch):
    calls = []
    real = strength._fold_view

    def counting(*args, **kwargs):
        calls.append(1)
        return real(*args, **kwargs)

    monkeypatch.setattr(strength, "_fold_view", counting)
    text = "distinctive needle phrase 123 xyz"
    assert strength.labelled_secret_values(text) == []
    assert strength.mask_secret_shaped(text) == text
    assert strength.secret_shaped_values(text) == []
    assert report._scrub_secrets(text) == text
    assert calls == []


# ---------------------------------------------------- fold fast path --

def test_fold_view_ascii_exact():
    cases = [
        ("hello world", False, False, ("hello world",
                                      list(range(11)))),
        ("  a  b  ", False, False, ("a b ", [2, 3, 5, 6])),
        ("a.b_c-d", False, True, ("abcd", [0, 2, 4, 6])),
        ("a.b_c-d", True, True, ("abcd", [0, 2, 4, 6])),
        ("a \x00 b", False, False, ("a b", [0, 1, 4])),
        ("a\x00b", False, False, ("ab", [0, 2])),
        ("a\x1cb", False, False, ("a b", [0, 1, 2])),
        ("a\t\tb", True, False, ("ab", [0, 3])),
        ("", False, False, ("", [])),
        ("   ", False, False, ("", [])),
        ("a. b", False, True, ("a b", [0, 2, 3])),
    ]
    for text, drop_ws, drop_sep, expected in cases:
        assert strength._fold_view(text, drop_ws, drop_sep) \
            == expected, repr(text)


def test_fold_view_ascii_skips_normalize(monkeypatch):
    calls = []
    real = strength.unicodedata.normalize

    def counting(*args, **kwargs):
        calls.append(1)
        return real(*args, **kwargs)

    monkeypatch.setattr(strength.unicodedata, "normalize", counting)
    folded, _ = strength._fold_view(
        "distinctive needle phrase 123 xyz",
        drop_whitespace=True, drop_separators=True)
    assert folded == "distinctiveneedlephrase123xyz"
    assert calls == []
    # Non-ASCII still walks (and folds) as before.
    assert strength._fold_view("ｓｋ-ｌｉｖｅ")[0] == "sk-live"
    assert calls


# ---------------------------------------------- core occurrence scan --

def test_trigger_occurrence_scan_engages():
    # The mfa/mfa. prefix pair used to disable this entirely.
    assert strength._core_occurrence_re(
        tuple(strength._SECRET_TRIGGER_ANCHORS)) is not None
    assert strength._core_occurrence_re(
        tuple(strength._SECRET_SHAPED_CORES)) is not None
    # A different-delta prefix pair still refuses: enumeration
    # could miss the second attempt position.
    assert strength._core_occurrence_re(
        (("key=", 1), ("key", 0))) is None


def test_secret_triggered_matches_pattern_search():
    corpus = [
        "distinctive needle phrase 123 xyz", "mfa", "mfa.",
        "mfa.abc", "totp code", "otp", "?key=abcd1234",
        "api_key=abcd1234", "password: hunter2", "token count",
        "ordinary prose about rendering", "sk-" + "live-abcdefgh",
        "Authorization: Bearer abcdefgh", "x" * 200,
        "word " * 40 + "api_key=abcd1234",
    ]
    for text in corpus:
        assert strength._secret_triggered(text) == bool(
            strength._SECRET_TRIGGER_RE.search(text)), repr(text)


def test_cores_present_matches_any():
    cores = strength._SECRET_SHAPED_CORES
    for text in ("file123.txt", "dir1/report-final.pdf",
                 "api_key.txt", "mysecret.txt", "tokenizer.py",
                 "quarterly rendering report", "x" * 200):
        lowered = text.lower()
        assert strength._cores_present(text, lowered, cores) == \
            any(core in lowered for core in cores), text


def test_looks_secret_gate_equivalence():
    for text in ("file123.txt", "api_key=abcd1234efgh",
                 "sk-" + "live-abcdefgh12345678.txt", "report.pdf",
                 "password.txt", "secretary.txt", "tokenizer.py"):
        lowered = text.lower()
        assert bool(scaffold._SECRET_VALUE_CORE_RE.search(
            lowered)) == any(
                core in lowered
                for core in scaffold._SECRET_VALUE_CORES), text
    assert scaffold._looks_secret("api_key=abcd1234efgh") is True
    assert scaffold._looks_secret("file123.txt") is False


# ------------------------------------------------- document needles --

class _CountingPattern:
    def __init__(self, real):
        self.real = real
        self.searches = 0

    def search(self, *args, **kwargs):
        self.searches += 1
        return self.real.search(*args, **kwargs)


def test_document_needles_no_per_line_control_search(monkeypatch):
    counting = _CountingPattern(scaffold._CONTROL_OR_FORMAT_RE)
    monkeypatch.setattr(scaffold, "_CONTROL_OR_FORMAT_RE", counting)
    text = "# Quarterly Rendering Report\n" + "\n".join(
        f"distinctive line number {i} xyz" for i in range(5000))
    assert scaffold._document_needles(text) == [
        "Quarterly Rendering Report",
        "distinctive line number 1000 xyz",
        "distinctive line number 1001 xyz"]
    # Candidate examination only, not 5001 lines.
    assert counting.searches <= 10, counting.searches


def test_document_needles_control_lines_still_skipped():
    text = ("# Quarterly Rendering Report\n"
            "bad\x00line with distinctive content xyz\n"
            "clean distinctive line content abc\n"
            "another clean distinctive line def\n")
    needles = scaffold._document_needles(text)
    assert all("\x00" not in n for n in needles)
    assert "clean distinctive line content abc" in needles


# ------------------------------------------------------ archive pass --

def test_archive_scaffold_judges_each_name_once(tmp_path,
                                                monkeypatch):
    path = tmp_path / "pkg.zip"
    with zipfile.ZipFile(path, "w") as archive:
        for i in range(60):
            archive.writestr(f"file{i}.txt", f"content {i}\n")
    calls = []
    real = scaffold._looks_secret

    def counting(text):
        calls.append(text)
        return real(text)

    monkeypatch.setattr(scaffold, "_looks_secret", counting)
    checks = scaffold._archive_checks(
        str(path), "pkg.zip", os.path.getsize(path))
    assert checks[0]["type"] == "archive"
    # Root members: basename == full name, judged once each
    # (plus at most a handful of gate/pin re-judgements).
    assert len(calls) <= 65, len(calls)
    assert len(calls) == len(set(calls))


# --------------------------------------------------------- data canon --

def test_canon_equivalence_table():
    canon = scaffold._canon_value
    cases = [
        ("01", ("num", "1")), ("+1", ("num", "1")),
        ("-0", ("num", "0")), ("1.0", ("num", "1")),
        (".5", ("num", "0.5")), ("1e5", ("num", "100000")),
        ("2026-01-01", ("date", "2026-01-01")),
        ("2026-01-01T00:00:00", ("date", "2026-01-01")),
        ("item123", ("str", "item123")),
        ("  Hello   World ", ("str", "hello world")),
        ("null", ("null",)), ("TRUE", ("bool", True)),
        # Loop250 (after this table) made other-script decimal
        # digits a respelling fold: Arabic-Indic 123 is the
        # number 123 for distinct counting, so copies respelled
        # that way cannot mint distinct rows. Type inference
        # stays ASCII-only (loop250/298 pin the asymmetry).
        ("١٢٣", ("num", "123")), ("e5", ("str", "e5")),
        ("-", ("str", "-")), (".", ("str", ".")),
    ]
    for value, expected in cases:
        assert canon(value) == expected, repr(value)


def test_canon_key_cache_hit():
    namespace = {}
    exec(scaffold._ROW_CANON_SRC, namespace)
    first = namespace["_canon_key"]("Column Name")
    assert first == "column name"
    assert namespace["_canon_key"]("Column Name") is first
    assert namespace["_canon_key"]("  other\tkey ") == "other key"


# ------------------------------------------------- explain / MCP gates --

def test_explain_digit_gate_equivalence():
    obj = {"a": "ordinary words only", "b": "pin 1234 here",
           "c": "café ²", "d": "api_key=abcd1234efgh"}
    out = explain._redact_secrets_obj(obj)
    assert out["a"] == "ordinary words only"
    assert "abcd1234efgh" not in out["d"]


def test_frame_safe_ascii_identity_and_surrogates():
    text = "ordinary frame text 123"
    assert mcp._frame_safe(text) is text
    assert mcp._frame_safe({"k": text})["k"] is text
    assert mcp._frame_safe("bad\ud800name") == "bad\ufffdname"
    assert mcp._frame_safe({"bad\ud800key": 1}) == \
        {"bad\ufffdkey": 1}


# ------------------------------------------------------------ anchors --

def test_anchors_unchanged():
    for name in ("fake", "real"):
        data = json.loads(open(os.path.join(
            ROOT, "examples", "demo", f"{name}.claim.json")).read())
        assert proof_strength(data)["score"] == 98, name
    anchors = {"code": 89, "video": 100, "web": 98, "api": 91,
               "document": 85, "data": 89}
    for name, anchor in anchors.items():
        blob = re.sub(r"REPLACE_ME[A-Z_]*",
                      "a realistic filled value here",
                      json.dumps(get_template(name)))
        assert proof_strength(json.loads(blob))["score"] == anchor
        assert proof_strength(get_template(name))["score"] == 49
