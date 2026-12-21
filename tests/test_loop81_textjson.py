"""Loop-81 adversarial tests: text/json/file forbidden-needle
normalization round 4.

Bugs exposed and fixed here: an SGR colour code split a
forbidden needle past not_contains in the json, text, file,
url, and document checks ("SE\\x1b[31mCRET" PASSed a SECRET
gate; only command output and the data parsed scan stripped
SGR). The root fix strips SGR in search normalization for
every substring search, and the forbidden search additionally
strips every ANSI sequence (erase/cursor CSI, OSC hyperlink
and title strings, charset designations, C1 spellings) and
control splitter (BEL/BS/NUL/DEL/C1), folds whitespace
variants (tab/LF/VT/FF/NEL/ogham/line-separator) onto the
space in a needle, and folds squared/negative enclosed
letters plus Armenian/Coptic/Cherokee Latin-shaped letters
and typographic slash/minus. Streaming file search strips
statefully, so a sequence split across read chunks or an
unbounded run of sequences inside a needle at a chunk
boundary cannot hide it. A colour-code-only needle is trivial
everywhere (command stdout_not_contains PASSed any output;
claim validation accepted it), ANSI parameter bytes no longer
pad min_length or make a blank file look visible, and a regex
matching only an ANSI sequence proves nothing. MCP builtin
fallback mirrors all of it.

Deliberate limits pinned: not_contains stays case-sensitive
and accent-sensitive (list the variants), whitespace run
length is content (a double space is not a single space, a
tab/newline is a word break for a spaceless needle), positive
contains keeps tab/NBSP distinct from a space and never joins
across erase sequences, parenthesized letters and regional
indicators are not folded (legit "(s)" text, flag emoji), and
the blank Braille pattern / object-replacement character are
visible blanks, not invisible splitters.

Run: pytest tests/test_loop81_textjson.py
"""
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof import mcp  # noqa: E402
from showproof.checks import _count_text_chars, run_check  # noqa: E402
from showproof.claim import ClaimError, parse_claim  # noqa: E402

ESC = "\x1b"
SPLITTERS = [
    ESC + "[31m",          # SGR colour
    ESC + "[0m",           # SGR reset
    ESC + "[38:2::1:2:3m",  # SGR colon params
    ESC + "[2K",           # erase line
    ESC + "[1C",           # cursor forward
    ESC + "[?25l",         # hide cursor (private mode)
    ESC + "]8;;http://x\x07",  # OSC hyperlink open
    ESC + "]0;title\x07",  # OSC title
    ESC + "(B",            # charset designation
    ESC + "7",             # save cursor
    ESC + "M",             # reverse index
    ESC,                   # bare ESC before the next letter
    "\u009b31m",           # C1 CSI SGR
    "\u009b2K",            # C1 CSI erase
    "\x07",                # BEL
    "\x08",                # backspace
    "\x00",                # NUL
    "\x7f",                # DEL
]


def _write(tmp_path, name, data):
    path = tmp_path / name
    path.write_bytes(data if isinstance(data, bytes)
                     else data.encode("utf-8"))
    return str(path)


def _run(tmp_path, check):
    return run_check(check, base_dir=str(tmp_path))


# ------------------------------------------------- ANSI/control split --

@pytest.mark.parametrize("splitter", SPLITTERS)
def test_forbidden_needle_split_by_ansi_or_control(tmp_path, splitter):
    content = "SE" + splitter + "CRET and other visible text"
    _write(tmp_path, "a.txt", content)
    assert not _run(tmp_path, {"type": "text", "path": "a.txt",
                               "not_contains": ["SECRET"]}).passed
    assert not _run(tmp_path, {"type": "file", "path": "a.txt",
                               "not_contains": ["SECRET"]}).passed
    _write(tmp_path, "a.json", json.dumps({"a": content}))
    assert not _run(tmp_path, {"type": "json", "path": "a.json",
                               "not_contains": ["SECRET"]}).passed
    # MCP builtin parity on the same three shapes.
    assert not mcp._check_text(
        {"path": str(tmp_path / "a.txt"),
         "not_contains": ["SECRET"]})[0]
    assert not mcp._check_file(
        {"path": str(tmp_path / "a.txt"),
         "not_contains": ["SECRET"]})[0]
    assert not mcp._check_json(
        {"path": str(tmp_path / "a.json"),
         "not_contains": ["SECRET"]})[0]


def test_forbidden_needle_inside_osc_payload_still_caught(tmp_path):
    # Stripping the OSC string must not delete a needle that sits
    # contiguously in its payload: the raw bytes carry SECRET.
    _write(tmp_path, "a.txt",
           "before " + ESC + "]0;SECRET\x07 after visible text")
    assert not _run(tmp_path, {"type": "text", "path": "a.txt",
                               "not_contains": ["SECRET"]}).passed
    assert not mcp._check_file(
        {"path": str(tmp_path / "a.txt"),
         "not_contains": ["SECRET"]})[0]


def test_document_and_data_ansi_split(tmp_path):
    _write(tmp_path, "a.md",
           "# Title\n\nSE" + ESC + "[31mCRET and enough text.\n")
    assert not _run(tmp_path, {"type": "document", "path": "a.md",
                               "not_contains": ["SECRET"]}).passed
    _write(tmp_path, "a.csv", "a\nSE" + ESC + "[2KCRET\n")
    assert not _run(tmp_path, {"type": "data", "path": "a.csv",
                               "not_contains": ["SECRET"]}).passed
    _write(tmp_path, "b.jsonl",
           r'{"a":"SE\u001b]8;;http://x\u0007CRET"}' + "\n")
    assert not _run(tmp_path, {"type": "data", "path": "b.jsonl",
                               "not_contains": ["SECRET"]}).passed


def test_command_ansi_split_and_trivial_needle(tmp_path):
    code = ("import sys; sys.stdout.write("
            "'SE\\x1b[2KCRET')")
    result = _run(tmp_path, {
        "type": "command", "command": [sys.executable, "-c", code],
        "stdout_not_contains": ["SECRET"]})
    assert not result.passed
    # A colour-code-only forbidden needle PASSed any output; a
    # colour-code-only contains needle proved only colouring.
    for field in ("stdout_contains", "stdout_not_contains"):
        result = _run(tmp_path, {
            "type": "command",
            "command": [sys.executable, "-c", "print('hello')"],
            field: [ESC + "[31m"]})
        assert not result.passed, field
        assert "visible characters" in result.failures[0]
    # MCP builtin command parity.
    ok, _ = mcp._check_command({
        "command": [sys.executable, "-c", code],
        "stdout_not_contains": ["SECRET"]})
    assert not ok


def test_contains_sgr_split_and_trivial_needle(tmp_path):
    # SGR is zero-width display noise for contains too (as
    # command output already treated it): the visible text is
    # SECRET. Erase sequences still do not join a positive
    # match, and a colour-code-only needle proves nothing.
    _write(tmp_path, "a.txt", "SE" + ESC + "[31mCRET hello")
    assert _run(tmp_path, {"type": "text", "path": "a.txt",
                           "contains": ["SECRET"]}).passed
    assert mcp._check_text({"path": str(tmp_path / "a.txt"),
                            "contains": ["SECRET"]})[0]
    result = _run(tmp_path, {"type": "text", "path": "a.txt",
                             "contains": [ESC + "[31m"]})
    assert not result.passed
    assert "no visible characters" in result.failures[0]
    _write(tmp_path, "b.txt", "SE" + ESC + "[2KCRET hello")
    assert not _run(tmp_path, {"type": "text", "path": "b.txt",
                               "contains": ["SECRET"]}).passed
    # Claim validation rejects the trivial needle up front.
    for field in ("contains", "not_contains",
                  "stdout_not_contains"):
        check = {"type": "text", "path": "a.txt", field: [ESC + "[31m"]}
        if field.startswith("stdout"):
            check = {"type": "command", "command": "true",
                     field: [ESC + "[31m"]}
        with pytest.raises(ClaimError):
            parse_claim({"checks": [check]})


# ------------------------------------------------------- whitespace --

@pytest.mark.parametrize("ws", [" ", "\t", "\n", "\r\n", "\x0b",
                                "\x0c", "\u00a0", "\u202f",
                                "\u3000", "\u1680", "\u2028",
                                "\u2029", "\u0085"])
def test_forbidden_whitespace_variants(tmp_path, ws):
    _write(tmp_path, "a.txt", "REPLACE" + ws + "ME please")
    assert not _run(tmp_path, {"type": "text", "path": "a.txt",
                               "not_contains": ["REPLACE ME"]}).passed
    assert not mcp._check_text(
        {"path": str(tmp_path / "a.txt"),
         "not_contains": ["REPLACE ME"]})[0]


def test_whitespace_pins(tmp_path):
    # Run length is content; a tab/newline is a word break for a
    # spaceless needle; contains keeps tab/NBSP distinct.
    _write(tmp_path, "a.txt", "REPLACE  ME and SE\tCRET here")
    assert _run(tmp_path, {"type": "text", "path": "a.txt",
                           "not_contains": ["REPLACE ME",
                                            "SECRET"]}).passed
    _write(tmp_path, "b.txt", "REPLACE\tME and REPLACE\u00a0ME")
    assert not _run(tmp_path, {"type": "text", "path": "b.txt",
                               "contains": ["REPLACE ME"]}).passed


# -------------------------------------------------------- lookalikes --

@pytest.mark.parametrize("content,needle", [
    ("\U0001f182\U0001f174\U0001f172\U0001f181"
     "\U0001f174\U0001f183", "SECRET"),          # negative squared
    ("\U0001f142\U0001f134\U0001f132\U0001f141"
     "\U0001f134\U0001f143", "SECRET"),          # squared
    ("T\u0585DO", "ToDO"),                      # Armenian o
    ("\u0555K", "OK"),                          # Armenian O
    ("S\u2c88CRET", "SECRET"),                  # Coptic E
    ("\u13a0oor", "Door"),                      # Cherokee D
    ("1\u20442", "1/2"),                        # fraction slash
    ("\u22125 degrees", "-5 degrees"),          # minus sign
])
def test_forbidden_new_lookalikes(tmp_path, content, needle):
    _write(tmp_path, "a.txt", content + " and other text")
    assert not _run(tmp_path, {"type": "text", "path": "a.txt",
                               "not_contains": [needle]}).passed
    assert not mcp._check_text(
        {"path": str(tmp_path / "a.txt"),
         "not_contains": [needle]})[0]


def test_case_accent_and_enclosed_pins(tmp_path):
    # Case and accents are visible distinctions: list variants.
    # Parenthesized letters are legit "(s)" text, regional
    # indicators are flags, blank Braille is a visible blank.
    _write(tmp_path, "a.txt",
           "secret S\u00c9CRET stra\u00dfe item(s) "
           "\U0001f1f8\U0001f1ea S\u2800ECRET")
    assert _run(tmp_path, {"type": "text", "path": "a.txt",
                           "not_contains": ["SECRET", "strasse",
                                            "items", "SE"]}).passed


# ------------------------------------------------- min_length / blank --

def test_ansi_padding_does_not_count(tmp_path):
    _write(tmp_path, "a.txt", ESC + "[31m" + (ESC + "[0m") * 50 + "hi")
    result = _run(tmp_path, {"type": "text", "path": "a.txt",
                             "min_length": 50})
    assert not result.passed
    assert not mcp._check_text(
        {"path": str(tmp_path / "a.txt"), "min_length": 50})[0]
    _write(tmp_path, "b.md", (ESC + "]0;title\x07") * 20 + "hi there\n")
    assert not _run(tmp_path, {"type": "document", "path": "b.md",
                               "min_length": 50}).passed
    # A colour-code-only file is blank, not visible content.
    _write(tmp_path, "c.txt", ESC + "[31m" + ESC + "[0m")
    result = _run(tmp_path, {"type": "text", "path": "c.txt"})
    assert not result.passed
    assert any("no visible content" in f for f in result.failures)
    assert not mcp._check_text({"path": str(tmp_path / "c.txt")})[0]


def test_streamed_count_ansi_split_across_chunks(tmp_path):
    # SGR sequence straddling the 1MiB read boundary: its
    # parameter bytes must not leak into the streamed count.
    pad = "x" * ((1 << 20) - 3)
    path = _write(tmp_path, "big.txt",
                  pad + ESC + "[31m" + "y" * 100)
    assert _count_text_chars(path) == len(pad) + 100


# --------------------------------------------------------- streaming --

@pytest.mark.parametrize("padlen,splitter", [
    ((1 << 20) - 3, ESC + "[31m"),        # ESC at chunk end
    ((1 << 20) - 5, ESC + "[31m"),        # sequence split mid-way
    ((1 << 20) - 2, ESC + "[" + "3" * 5000 + "m"),  # long params
    ((1 << 20) - 2, (ESC + "[31m") * 5000),  # unbounded SGR run
    ((1 << 20) - 2, ESC + "]8;;" + "u" * 20000 + "\x07"),  # OSC
    ((1 << 20) - 2, (ESC + "[2K") * 5000),  # unbounded erase run
])
def test_streaming_ansi_at_chunk_boundary(tmp_path, padlen, splitter):
    content = "x" * padlen + "SE" + splitter + "CRET" + "y" * 100
    _write(tmp_path, "big.txt", content)
    assert not _run(tmp_path, {"type": "text", "path": "big.txt",
                               "not_contains": ["SECRET"]}).passed
    assert not _run(tmp_path, {"type": "file", "path": "big.txt",
                               "not_contains": ["SECRET"]}).passed
    assert not mcp._check_file(
        {"path": str(tmp_path / "big.txt"),
         "not_contains": ["SECRET"]})[0]


def test_streaming_contains_sgr_at_chunk_boundary(tmp_path):
    content = ("x" * ((1 << 20) - 2) + "SE" + (ESC + "[31m") * 5000
               + "CRET" + "y" * 100)
    _write(tmp_path, "big.txt", content)
    assert _run(tmp_path, {"type": "file", "path": "big.txt",
                           "contains": ["SECRET"]}).passed
    assert mcp._check_file({"path": str(tmp_path / "big.txt"),
                            "contains": ["SECRET"]})[0]


# -------------------------------------------------------------- regex --

def test_regex_sgr_and_trivial_ansi_match(tmp_path):
    # The regex haystack is search-normalized, so SGR no longer
    # splits the text a pattern looks for; a pattern matching
    # only an erase sequence proves nothing.
    _write(tmp_path, "a.txt", "SE" + ESC + "[31mCRET hello")
    assert _run(tmp_path, {"type": "text", "path": "a.txt",
                           "regex": "SECRET"}).passed
    _write(tmp_path, "b.txt", "hello " + ESC + "[2K world")
    result = _run(tmp_path, {"type": "text", "path": "b.txt",
                             "regex": r"\x1b\[2K"})
    assert not result.passed
    assert any("proves nothing" in f for f in result.failures)
    assert not mcp._check_text(
        {"path": str(tmp_path / "b.txt"),
         "regex": r"\x1b\[2K"})[0]
    # Anchoring stays multiline-honest.
    _write(tmp_path, "c.txt", "xTODO\nTODO")
    assert _run(tmp_path, {"type": "text", "path": "c.txt",
                           "regex": "^TODO"}).passed
    _write(tmp_path, "d.txt", "xTODO")
    assert not _run(tmp_path, {"type": "text", "path": "d.txt",
                               "regex": "^TODO"}).passed


# ---------------------------------------------------------------- json --

def test_json_escaped_ansi_key_and_value(tmp_path):
    _write(tmp_path, "a.json", r'{"SE\u001b[31mCRET": 1}')
    assert not _run(tmp_path, {"type": "json", "path": "a.json",
                               "not_contains": ["SECRET"]}).passed
    assert not mcp._check_json(
        {"path": str(tmp_path / "a.json"),
         "not_contains": ["SECRET"]})[0]
    # Duplicate keys and deep nesting stay strict (no regression).
    _write(tmp_path, "b.json", r'{"a": "SECRET", "a": "clean"}')
    assert not _run(tmp_path, {"type": "json", "path": "b.json",
                               "not_contains": ["SECRET"]}).passed
    _write(tmp_path, "c.json",
           "[" * 200 + '{"a": "SE\\u001b[31mCRET"}' + "]" * 200)
    assert not _run(tmp_path, {"type": "json", "path": "c.json",
                               "not_contains": ["SECRET"]}).passed
