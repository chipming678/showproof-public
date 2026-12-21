"""Loop-7 adversarial QA: YAML claims.

The subset parser used to read constructs outside the subset as
literal strings instead of erroring, which weakens proof:
"not_contains: &x evil" searched for the literal text "&x evil"
(never present, check passes), a trailing comment after a quoted
or flow value became part of the value, block scalars silently
dropped blank/comment lines and relative indentation, a second
YAML document merged into the first, and "checks: # note" made
checks the string "# note". The MCP builtin fallback went straight
to yaml.safe_load: duplicate keys kept the last "checks", anchors
expanded (alias bomb / cycles), dates and !!set became Python
objects. Numbers diverged from PyYAML in both directions (0100
read as 100 here, 64 there; 0x10 a literal string here, 16 there;
a 5000-digit integer silently became inf). Invalid UTF-8 crashed
load_claim with a bare UnicodeDecodeError, and a BOM broke the
first key. Cyclic claim data hung the type validator.

Run: pytest tests/test_loop7_yaml.py
"""
import os
import sys
import time

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof import mcp
from showproof.checks import run_checks
from showproof.claim import ClaimError, _parse_yaml, load_claim, parse_claim


def _yaml(tmp_path, text, name="claim.yaml"):
    path = tmp_path / name
    path.write_text(text)
    return path


def _rejected_yaml(tmp_path, text, match=None):
    with pytest.raises(ClaimError, match=match):
        load_claim(str(_yaml(tmp_path, text)))


BASE = "task: t\nchecks:\n  - type: file\n    path: out.txt\n"


# ------------------------------------------------------- anchors/tags

@pytest.mark.parametrize("value", [
    "&a evil", "*a", "!!str evil", "!custom evil", "&a", "*",
    "!!int 5",
])
def test_anchor_alias_tag_values_rejected_not_literal(tmp_path, value):
    # The not_contains form is the weakening attack: the literal
    # reading never matches, so the check passed over evil content.
    (tmp_path / "out.txt").write_text("evil\n")
    _rejected_yaml(
        tmp_path,
        "task: t\nchecks:\n  - type: file\n    path: out.txt\n"
        f"    not_contains: {value}\n",
        match="outside the claim subset")


def test_anchor_and_tag_in_flow_and_block_positions(tmp_path):
    for text in (
        "task: t\nchecks: &c\n  - type: file\n    path: x\n",
        "task: t\nchecks: [&a {type: file, path: x}]\n",
        "task: t\nchecks:\n  - !!str type: file\n",
        "&a task: t\nchecks: []\n",
        "!!str task: t\nchecks: []\n",
        "task: t\nchecks:\n  - type: command\n"
        "    command: [echo, *a]\n",
        "task: t\nchecks:\n  - type: command\n"
        "    env: {A: &x 1}\n    command: 'true'\n",
    ):
        _rejected_yaml(tmp_path, text)


def test_merge_key_rejected(tmp_path):
    _rejected_yaml(
        tmp_path,
        "task: t\nchecks:\n  - type: file\n    path: x\n"
        "    <<: {min_bytes: 1}\n",
        match="merge keys")
    _rejected_yaml(tmp_path, "x: {<<: {a: 1}}\n", match="merge keys")


def test_quoted_indicator_characters_still_literal(tmp_path):
    (tmp_path / "out.txt").write_text("*evil* &x !y\n")
    claim = load_claim(str(_yaml(
        tmp_path,
        'task: t\nchecks:\n  - type: file\n    path: out.txt\n'
        '    contains: "*evil*"\n')))
    assert run_checks(claim)[0].passed


# --------------------------------------------------------- duplicate keys

def test_duplicate_keys_all_spellings(tmp_path):
    for text in (
        # quoted vs plain is the same key
        'task: a\n"task": b\nchecks: []\n',
        "task: a\n'task': b\nchecks: []\n",
        # flow map, quoted vs plain (PyYAML keeps the last)
        'x: {"a": 1, a: 2}\n',
        # nested list-of-maps
        "checks:\n  - type: file\n    type: command\n    path: x\n",
        # env map
        "checks:\n  - type: command\n    command: 'true'\n"
        "    env:\n      A: '1'\n      A: '2'\n",
    ):
        _rejected_yaml(tmp_path, text, match="duplicate key")


# ------------------------------------------------------------- comments

def test_trailing_comments_after_quoted_and_flow(tmp_path):
    (tmp_path / "out.txt").write_text("hello\n")
    claim = load_claim(str(_yaml(
        tmp_path,
        'task: "hi" # the task\n'
        "checks: # the checks\n"
        "  - type: file # a file check\n"
        "    path: out.txt\n"
        '    contains: "hello" # needle\n')))
    assert claim.task == "hi"
    assert run_checks(claim)[0].passed
    assert _parse_yaml("x: [a, b] # c\ny: {a: 1} # c\n"
                       "z: 'q' # c\n", "t") == {
        "x": ["a", "b"], "y": {"a": 1}, "z": "q"}


def test_comment_only_value_is_empty_not_a_string(tmp_path):
    claim = load_claim(str(_yaml(
        tmp_path, "task: # filled in later\n" + BASE.split("\n", 1)[1])))
    assert claim.task == ""


def test_hash_inside_quotes_and_plain_words(tmp_path):
    assert _parse_yaml('x: "a # b" # c\ny: a#b\nz: it\'s # note\n',
                       "t") == {"x": "a # b", "y": "a#b", "z": "it's"}


# ---------------------------------------------------------- block scalars

def test_block_scalar_preserves_blank_comment_and_indent():
    text = ("task: |\n  line1\n\n  # not a comment\n"
            "    indented\n  line2\nagent: a\n")
    assert _parse_yaml(text, "t") == {
        "task": "line1\n\n# not a comment\n  indented\nline2\n",
        "agent": "a"}


def test_block_scalar_chomping_and_headers():
    assert _parse_yaml("x: |-\n  a\n  b\n", "t")["x"] == "a\nb"
    assert _parse_yaml("x: |+\n  a\n\n\n", "t")["x"] == "a\n\n\n"
    assert _parse_yaml("x: >\n  a\n  b\n\n  c\n", "t")["x"] == \
        "a b\nc\n"
    assert _parse_yaml("x: >-\n  a\n\n\n  b\n", "t")["x"] == "a\n\nb"
    assert _parse_yaml("x: |2\n   a\n", "t")["x"] == " a\n"
    assert _parse_yaml("x: | # header comment\n  a\n", "t")["x"] == "a\n"
    assert _parse_yaml("x: |\ny: 1\n", "t") == {"x": "", "y": 1}
    assert _parse_yaml("x:\n  - |\n    hi\n  - bye\n", "t") == {
        "x": ["hi\n", "bye"]}
    # Structure-looking content is content.
    assert _parse_yaml("x: |\n  ---\n  key: value\n  - item\ny: 2\n",
                       "t") == {"x": "---\nkey: value\n- item\n",
                                "y": 2}


def test_block_scalar_malformed_header_rejected(tmp_path):
    _rejected_yaml(tmp_path, "task: |x\n  a\n", match="block scalar")
    _rejected_yaml(tmp_path, "task: >>\n  a\n", match="block scalar")


def test_block_scalar_contains_end_to_end(tmp_path):
    (tmp_path / "out.txt").write_text("hello\n\nworld\n")
    claim = load_claim(str(_yaml(
        tmp_path,
        "task: t\nchecks:\n  - type: text\n    path: out.txt\n"
        "    contains: |-\n      hello\n\n      world\n")))
    assert run_checks(claim)[0].passed


# ------------------------------------------------------------- documents

def test_multiple_documents_rejected_not_merged(tmp_path):
    _rejected_yaml(tmp_path, BASE + "---\nagent: other\n",
                   match="multiple YAML documents")
    _rejected_yaml(tmp_path, BASE + "...\n---\nagent: other\n",
                   match="multiple YAML documents")


def test_single_document_markers_ok(tmp_path):
    assert load_claim(str(_yaml(tmp_path, "---\n" + BASE))).task == "t"
    assert load_claim(str(_yaml(tmp_path, "--- # hi\n" + BASE))).task == "t"
    assert load_claim(str(_yaml(tmp_path, BASE + "...\n"))).task == "t"
    assert _parse_yaml('--- {task: t, checks: []}\n', "t")["task"] == "t"


def test_directives_and_complex_keys_rejected(tmp_path):
    _rejected_yaml(tmp_path, "%YAML 1.2\n---\n" + BASE,
                   match="directives")
    _rejected_yaml(tmp_path, "? task\n: t\nchecks: []\n",
                   match="complex")


# ------------------------------------------------------------------ types

def test_number_spellings(tmp_path):
    assert _parse_yaml(
        "x: [0, -0, +5, 1_000, 00.5, .5, 5., 1_000.5, -0x10, "
        "0xFF_FF, 0b101, 0o17]\n", "t")["x"] == [
        0, 0, 5, 1000, 0.5, 0.5, 5.0, 1000.5, -16, 65535, 5, 15]
    # Hex is an integer for a numeric field, not a literal string.
    (tmp_path / "out.txt").write_text("x" * 32)
    claim = load_claim(str(_yaml(
        tmp_path,
        "task: t\nchecks:\n  - type: file\n    path: out.txt\n"
        "    min_bytes: 0x10\n")))
    assert claim.checks[0]["min_bytes"] == 16


@pytest.mark.parametrize("value", [
    "0100", "00", "-0123", ".inf", "-.inf", ".nan", "inf", "nan",
    "1.0e999", "9" * 5000,
])
def test_ambiguous_or_nonfinite_numbers_rejected(tmp_path, value):
    _rejected_yaml(
        tmp_path,
        "task: t\nchecks:\n  - type: file\n    path: x\n"
        f"    min_bytes: {value}\n")


def test_bool_null_spellings_match_pyyaml():
    assert _parse_yaml(
        "x: [yes, Yes, YES, yEs, on, oN, no, off, True, TRUE, "
        "Null, NULL, ~, y, n]\n", "t")["x"] == [
        True, True, True, "yEs", True, "oN", False, False, True,
        True, None, None, None, "y", "n"]


def test_date_and_ratio_stay_strings_unlike_pyyaml():
    # PyYAML: date object / sexagesimal 556. A contains needle and
    # an aspect_ratio mean the literal text.
    assert _parse_yaml("x: 2026-12-14\ny: 9:16\n", "t") == {
        "x": "2026-12-14", "y": "9:16"}


def test_key_value_needs_space_after_colon():
    assert _parse_yaml("task:hello\n", "t") == "task:hello"
    assert _parse_yaml("x: {a:1}\n", "t") == {"x": {"a:1": None}}
    assert _parse_yaml('{"task": "t", "checks": []}\n', "t") == {
        "task": "t", "checks": []}


def test_quoted_and_spaced_keys():
    assert _parse_yaml(
        '"a:b": 1\nx:\n  First Name: string\n', "t") == {
        "a:b": 1, "x": {"First Name": "string"}}


def test_unbalanced_and_junk_rejected(tmp_path):
    for text in ('task: "hi\n', "task: 'hi\n", "task: [hi\n",
                 "task: {a: 1\n", 'task: "hi" junk\n',
                 "task: [a] junk\n", "x: [a,,b]\n", "x: [,a]\n",
                 "task: @foo\n", "task: %foo\n"):
        _rejected_yaml(tmp_path, text)


def test_nested_dash_same_line_rejected(tmp_path):
    _rejected_yaml(tmp_path, "x:\n  - - a\n", match="nested list")


def test_extra_spaces_after_dash():
    assert _parse_yaml(
        "checks:\n  -   type: file\n      path: x\n", "t") == {
        "checks": [{"type": "file", "path": "x"}]}


# ------------------------------------------------------------ huge / deep

def test_deep_nesting_is_claim_error_not_crash(tmp_path):
    _rejected_yaml(tmp_path, "x: " + "[" * 500 + "]" * 500 + "\n",
                   match="deep")
    deep = "".join("  " * i + f"k{i}:\n" for i in range(300))
    _rejected_yaml(tmp_path, deep + "  " * 300 + "leaf: 1\n",
                   match="deep")


def test_deep_flow_with_huge_payload_is_fast(tmp_path):
    # 250 levels around a 2MB string: substring-rescanning parsers
    # pay depth x length here.
    text = "x: " + "[" * 250 + '"' + "a" * 2_000_000 + '"' \
        + "]" * 250 + "\n"
    start = time.time()
    with pytest.raises(ClaimError, match="deep"):
        _parse_yaml(text, "t")
    assert time.time() - start < 5


def test_many_lines_rejected_before_materializing(tmp_path):
    _rejected_yaml(tmp_path, "x:\n" + "  - a\n" * 1_000_001,
                   match="lines")


def test_many_checks_parse(tmp_path):
    text = "checks:\n" + "".join(
        f"  - type: file\n    path: f{i}\n" for i in range(10000))
    start = time.time()
    data = _parse_yaml(text, "t")
    assert len(data["checks"]) == 10000
    assert time.time() - start < 10  # was quadratic in line count


# ------------------------------------------------------------- file bytes

def test_bom_and_invalid_utf8(tmp_path):
    bom = tmp_path / "bom.yaml"
    bom.write_bytes(b"\xef\xbb\xbf" + BASE.encode())
    assert load_claim(str(bom)).task == "t"
    for name, data in (("bad.yaml", b"task: \xff\nchecks: []\n"),
                       ("u16.yaml", BASE.encode("utf-16")),
                       ("bad.json", b'{"task": "\xff"}')):
        path = tmp_path / name
        path.write_bytes(data)
        with pytest.raises(ClaimError, match="UTF-8"):
            load_claim(str(path))


def test_nul_byte_rejected_with_line(tmp_path):
    path = tmp_path / "nul.yaml"
    path.write_bytes(b"task: a\x00b\nchecks: []\n")
    with pytest.raises(ClaimError, match="NUL"):
        load_claim(str(path))


# ------------------------------------------------- MCP fallback divergence

def test_mcp_fallback_yaml_matches_engine(tmp_path):
    cases = {
        "dup.yaml": "task: weak\nchecks:\n  - type: file\n"
                    "    path: missing\nchecks:\n  - type: file\n"
                    "    path: out.txt\n",
        "anchor.yaml": "x: &a [1, 2]\nchecks: *a\n",
        "cycle.yaml": "checks: &a [*a]\n",
        "set.yaml": "task: !!set {a: null}\nchecks: []\n",
        "bomb.yaml": 'a: &a ["lol"]\n' + "".join(
            f"{c}: &{c} [{','.join(['*' + chr(ord(c) - 1)] * 9)}]\n"
            for c in "bcdefghi") + "checks: *i\n",
    }
    for name, text in cases.items():
        path = _yaml(tmp_path, text, name)
        with pytest.raises(ValueError):
            mcp._load_claim({"claim_path": str(path)})
    # A date task is the literal string here, not a date object.
    path = _yaml(tmp_path, "task: 2026-12-14\nchecks: []\n", "d.yaml")
    assert mcp._load_claim({"claim_path": str(path)})["task"] == \
        "2026-12-14"


def test_pyyaml_node_graph_guard():
    yaml = pytest.importorskip("yaml", reason="PyYAML not installed (optional yaml extra)")
    cases = {
        "dup": "a: 1\na: 2\n",
        "cycle": "checks: &a [*a]\n",
        "timestamp": "task: 2026-12-14\n",
        "set": "task: !!set {a: null}\n",
        "bomb": 'a: &a ["lol"]\n' + "".join(
            f"{c}: &{c} [{','.join(['*' + chr(ord(c) - 1)] * 9)}]\n"
            for c in "bcdefghi") + "checks: *i\n",
        "deep": "x: " + "[" * 500 + "]" * 500 + "\n",
    }
    for text in cases.values():
        loader = yaml.SafeLoader(text)
        try:
            # PyYAML's own composer recurses on the deep case;
            # _load_yaml_fallback turns that into ValueError.
            with pytest.raises((ValueError, RecursionError)):
                node = loader.get_single_node()
                mcp._check_yaml_node_graph(node, yaml)
        finally:
            loader.dispose()


# ------------------------------------------------------------------ cycles

def test_cyclic_claim_data_rejected_not_hung():
    cyc = []
    cyc.append(cyc)
    with pytest.raises(ClaimError, match="cyclic"):
        parse_claim({"task": "x", "checks": [
            {"type": "json", "path": "x", "key": "k",
             "equals": cyc}]})
    env = {"type": "command", "command": "true", "env": {}}
    env["env"]["A"] = env
    with pytest.raises(ClaimError, match="cyclic"):
        parse_claim({"task": "x", "checks": [env]})
    # Shared but acyclic is fine.
    shared = [1, 2]
    claim = parse_claim({"task": "x", "checks": [
        {"type": "json", "path": "x", "key": "k", "equals": shared},
        {"type": "json", "path": "y", "key": "k", "equals": shared}]})
    assert len(claim.checks) == 2
