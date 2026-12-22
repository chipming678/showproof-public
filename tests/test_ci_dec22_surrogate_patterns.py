"""CI Dec 22: surrogate regex literals must not crash collection.

The surrogate-range regexes were spelled with literal U+D800 /
U+DFFF characters inside the pattern string, so the compiled
pattern's own text was not UTF-8-encodable and importing
showproof.report (and showproof.explain, which imports it) raised
UnicodeEncodeError under pytest 9.2 on Python 3.13 during
collection. The patterns now use raw/escaped regex spelling
(r"[\\ud800-\\udfff]"), which re parses to the identical range
while the pattern text stays plain ASCII. These pins keep both
halves: every module-level pattern encodes, and the surrogate
matching behaviour is unchanged. Surrogate test inputs are built
with chr() so this file itself carries no surrogate literal.
"""
import ast
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof import checks, claim, explain, history, mcp, report  # noqa: E402

LO = chr(0xD800)
HI = chr(0xDFFF)
MODULES = (report, explain, checks, claim, history, mcp)


def test_module_level_patterns_are_utf8_encodable():
    for module in MODULES:
        for name, value in vars(module).items():
            if isinstance(value, re.Pattern) \
                    and isinstance(value.pattern, str):
                # Raised UnicodeEncodeError for the old literal-
                # surrogate spelling of the range.
                value.pattern.encode("utf-8")


def test_surrogate_regexes_still_match_the_full_range():
    for module in (report, checks, claim, history, mcp):
        pattern = module._SURROGATE_RE
        assert pattern.search(LO)
        assert pattern.search(chr(0xDBFF))
        assert pattern.search(chr(0xDC00))
        assert pattern.search(HI)
        assert not pattern.search(chr(0xD7FF))
        assert not pattern.search(chr(0xE000))
        assert not pattern.search("a")
        assert not pattern.search("\U0001f600")


def test_composite_patterns_keep_surrogates_and_neighbours():
    # Each composite class kept its other members exactly; only the
    # surrogate range changed spelling.
    assert report._MD_CONTROL_RE.search(LO)
    assert report._MD_CONTROL_RE.search("\x00")
    assert report._MD_CONTROL_RE.search("\u2028")
    assert not report._MD_CONTROL_RE.search("a")
    assert report._DEST_UNSAFE_RE.search(HI)
    assert report._DEST_UNSAFE_RE.search("<")
    assert report._DEST_UNSAFE_RE.search("\\")
    assert not report._DEST_UNSAFE_RE.search("a")
    assert report._XML_UNSAFE_RE.search(LO)
    assert report._XML_UNSAFE_RE.search("\ufffe")
    assert not report._XML_UNSAFE_RE.search("\t")
    assert report._SARIF_CONTROL_RE.search(HI)
    assert report._SARIF_CONTROL_RE.search("\x7f")
    assert not report._SARIF_CONTROL_RE.search("a")
    assert checks._ARCHIVE_BAD_NAME_RE.search(LO)
    assert checks._ARCHIVE_BAD_NAME_RE.search("\u2800")
    assert not checks._ARCHIVE_BAD_NAME_RE.search("a")


def test_surrogate_stripping_behaviour_unchanged():
    assert report._strip_surrogates("a" + LO + "b" + HI) == \
        "a\ufffdb\ufffd"
    assert history._strip_surrogates({"k" + LO: ["v" + HI]}) == \
        {"k\ufffd": ["v\ufffd"]}
    assert mcp._frame_safe("bad" + LO + "name") == "bad\ufffdname"


def test_no_surrogate_string_constants_in_src():
    # The invariant behind the fix: no string constant anywhere in
    # src/ (regex, docstring, or data) carries a literal surrogate;
    # spell the range as a regex escape and a lone char via chr().
    src = os.path.join(os.path.dirname(__file__), "..", "src")
    offenders = []
    for dirpath, _dirnames, filenames in os.walk(src):
        for filename in filenames:
            if not filename.endswith(".py"):
                continue
            path = os.path.join(dirpath, filename)
            with open(path, encoding="utf-8") as handle:
                tree = ast.parse(handle.read(), filename=path)
            for node in ast.walk(tree):
                if isinstance(node, ast.Constant) \
                        and isinstance(node.value, str) \
                        and any(0xD800 <= ord(ch) <= 0xDFFF
                                for ch in node.value):
                    offenders.append((path, node.lineno))
    assert offenders == []
