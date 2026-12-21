"""Loop-196 adversarial QA: claim parsing round 6.

Found and fixed this round:

- C1 controls (U+0080-U+009F; U+009B/U+009D are CSI/OSC terminal
  escapes) and the invisible format set (soft hyphen, Mongolian
  vowel separator, zero-width space, word joiner/invisible
  operators, deprecated format controls, interlinear annotation
  anchors, tag characters) passed in claim metadata, check
  names, include entries, archive patterns and env names, while
  the docs promised control characters there are an error and
  badge/report already refused the same set. A name carrying
  U+009B could erase the verdict line it printed in. Loader,
  MCP fallback, scaffold/cli --task, and the schema patterns
  (BMP part) now agree; ZWNJ/ZWJ and script format characters
  (Arabic number signs) stay legal.
- Claim-error echoes were unbounded outside the unknown-field
  path: a 200k-char timeout/sha256/needle/url/header-name (or a
  20k-entry column_types) echoed whole into the ClaimError, and
  an inline int past Python's digit limit (timeout: 10**5000)
  crashed validation with a bare ValueError from repr() inside
  the error being built. Every offending value now echoes
  bounded (head + true length, containers/int digit counts
  summarized, truncation before repr).
- Contradictory dimension/page bounds loaded: min_width above
  max_width, an exact width outside its own min/max (image,
  video, screenshot), pages outside min/max_pages, and
  frame_at past max_duration cannot pass on any evidence but
  only failed after a render, unlike every other min/max pair
  the loader already rejects.
- Unknown-field guidance: a check field at the top level and a
  top-level field inside a check are now named as misplaced,
  not just listed against the valid fields.
- A symlink loop was reported as a "dangling symlink" (claim
  path and include); it now says "symlink loop".
- A YAML anchor/tag decorating a flow collection
  ("[&a {..}]", "{k: !!seq [..]}") died as "unbalanced inline
  value"; it now names the anchor/tag like every other
  position. Schema aspect_ratio pattern also accepted zero
  components ("0:16") the loader rejects.

Attacked and found sound (pinned below): YAML anchors/aliases/
tags/merge keys in value, key, list, flow and flow-key
positions incl. !!python/object and a billion-laughs shape
(first anchor errors, nothing expands), quoted '&'/'*'/'<<'
staying literal, duplicate keys in JSON (nested), YAML block/
flow/quoted-\\u spellings, JSON depth (290-deep equals loads,
5000-deep errors cleanly), NaN/Infinity/precision-loss numbers
in JSON/YAML/inline, include ../ traversal and symlink/hardlink
diamond merging once (composition is trusted input, recorded,
never confined), check-count and needle count boundaries
(10,000 / 1,000-per-field / 20,000-total), a single 1M-char
needle loading (strength budgets needle work; no length cap),
100k-entry columns/env/headers/argv loading (bounded by the
16MB file / node caps), metadata arbitrary nesting rejected,
duplicate check names loading, and claim_hash distinguishing
1 from 1.0 / -0.0 from 0.0 -- decided: leave it. The hash is
exact claim identity; canonicalising numeric spellings would
change every existing receipt hash for a cosmetic gain, and a
conservative "claim changed" is the safe direction.

Run: pytest tests/test_loop196_claimparse.py
"""
import json
import os
import re
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof import claim as claim_mod  # noqa: E402
from showproof.claim import ClaimError, load_claim, parse_claim  # noqa: E402
from showproof.report import claim_hash  # noqa: E402

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
FILE_CHECK = {"type": "file", "path": "out.txt", "contains": "hello"}


def _claim(check=None, **top):
    return dict(top, checks=[check or dict(FILE_CHECK)])


def _write(tmp_path, name, data):
    path = tmp_path / name
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(data, bytes):
        path.write_bytes(data)
    else:
        path.write_text(data, encoding="utf-8")
    return str(path)


# ------------------------------------------------- C1 / invisible --

INVISIBLE = ["\u0080", "\u009b", "\u009d", "\u009f", "\u00ad",
             "\u180e", "\u200b", "\u2060", "\u2064", "\u206a",
             "\u206f", "\ufff9", "\ufffb", "\U000e0001",
             "\U000e0041"]


@pytest.mark.parametrize("ch", INVISIBLE)
def test_c1_and_invisible_format_rejected_in_name_and_metadata(ch):
    with pytest.raises(ClaimError, match="single-line"):
        parse_claim(_claim(dict(FILE_CHECK, name=f"a{ch}b")))
    with pytest.raises(ClaimError, match="single line"):
        parse_claim(_claim(task=f"a{ch}b"))
    with pytest.raises(ClaimError, match="single line"):
        parse_claim(_claim(agent=f"a{ch}b"))


def test_c1_rejected_in_include_archive_and_env(tmp_path):
    suite = _write(tmp_path, "suite.json", json.dumps(_claim()))
    root = _write(tmp_path, "root.json", json.dumps(
        {"include": ["evil\u009b.json"], "checks": []}))
    with pytest.raises(ClaimError, match="control characters"):
        load_claim(root)
    assert load_claim(suite).checks  # the clean suite still loads
    with pytest.raises(ClaimError, match="single-line"):
        parse_claim(_claim({"type": "archive", "path": "a.zip",
                            "contains": "a\u200bb.txt"}))
    with pytest.raises(ClaimError, match="env must map"):
        parse_claim(_claim({"type": "command", "command": "true",
                            "env": {"A\u009bB": "1"}}))


def test_zwnj_zwj_and_script_format_stay_legal():
    # Persian ZWNJ, emoji ZWJ, Arabic number sign (Cf with a
    # visible job): none of these hide or reorder a verdict.
    claim = parse_claim(_claim(
        dict(FILE_CHECK, name="family \U0001f468\u200d\U0001f469"),
        task="می\u200cخواهم \u0600"))
    assert claim.task.startswith("می")


def test_mcp_fallback_c1_parity():
    from showproof import mcp
    for ch in ("\u009b", "\u200b", "\u2060"):
        err = mcp._builtin_claim_error(_claim(task=f"a{ch}b"))
        assert err and "single line" in err
        err = mcp._builtin_check_error(
            dict(FILE_CHECK, name=f"a{ch}b"))
        assert err and "single-line" in err


def test_init_task_c1_refused(tmp_path):
    from showproof.cli import main as cli_main
    for bad in ("a\u009bb", "a\u200bb", "a\u2060b", "a\U000e0041b"):
        assert cli_main(["init", str(tmp_path / "x.json"),
                         "--task", bad]) == 2


def test_scaffold_clean_sanitizes_c1_and_invisible():
    from showproof.scaffold import _clean
    assert _clean("a\u009bb\u200bc\u2060d") == "a b c d"


def test_schema_patterns_reject_c1_and_invisible_like_loader():
    schema = json.load(open(os.path.join(ROOT, "claim.schema.json")))
    for field in ("task", "claim", "id", "agent", "$schema",
                  "fixed_from"):
        pattern = schema["properties"][field]["pattern"]
        for ch in ("\u009b", "\u200b", "\u2060", "\u00ad"):
            assert not re.match(pattern, f"a{ch}b"), (field, ch)
        assert re.match(pattern, "plain task"), field
    include = schema["properties"]["include"]["anyOf"][0]["pattern"]
    assert not re.match(include, "evil\u009b.json")
    for variant in schema["properties"]["checks"]["items"]["oneOf"]:
        name = variant["properties"]["name"]["pattern"]
        assert not re.match(name, "a\u009bb")
        assert re.match(name, "a name")


# ------------------------------------------------------ error echo --

HUGE = "x" * 200_000


@pytest.mark.parametrize("check", [
    {"type": "command", "command": "true", "timeout": HUGE},
    {"type": "file", "path": "x", "sha256": HUGE},
    {"type": "file", "path": "x", "min_bytes": HUGE},
    {"type": "file", "path": HUGE + "\x00"},
    {"type": "file", "path": "x", "contains": " " * 200_000},
    {"type": "file", "path": "x", "contains": [list(range(100_000))]},
    {"type": "image", "path": "i.png", "width": HUGE},
    {"type": "video", "path": "v.mp4", "aspect_ratio": HUGE},
    {"type": "git", "path": ".", "branch": HUGE + " y"},
    {"type": "url", "url": "ftp://example.com/" + HUGE},
    {"type": "url", "url": "https://example.com",
     "headers": {HUGE + " ": "v"}},
    {"type": "url", "url": "https://example.com",
     "expect_headers": {HUGE + " ": "v"}},
    {"type": "screenshot", "url": "http:evil" + HUGE},
    {"type": "data", "path": "d.csv", "format": HUGE},
    {"type": "data", "path": "d.csv",
     "column_types": {f"c{i}": "bogus" for i in range(20_000)}},
    {"type": "archive", "path": "a.zip", "contains": "/" + HUGE},
    {"type": "video-score", "path": "v.mp4", "min_score": 50,
     "profile": HUGE},
    {"type": HUGE, "path": "x"},
])
def test_error_echoes_are_bounded(check):
    with pytest.raises(ClaimError) as excinfo:
        parse_claim(_claim(check))
    assert len(str(excinfo.value)) < 400


def test_error_echoes_bounded_in_files(tmp_path):
    path = _write(tmp_path, "c.json",
                  '{"checks":[{"type":"json","path":"d.json",'
                  '"key":"a","equals":1' + "0" * 200_000 + ".0}]}")
    with pytest.raises(ClaimError) as excinfo:
        load_claim(path)
    assert len(str(excinfo.value)) < 400
    path = _write(tmp_path, "c.yaml",
                  "task: |" + HUGE + "\nchecks: []\n")
    with pytest.raises(ClaimError) as excinfo:
        load_claim(path)
    assert len(str(excinfo.value)) < 400
    path = _write(tmp_path, "c2.yaml",
                  'task: "' + HUGE + "\nchecks: []\n")
    with pytest.raises(ClaimError) as excinfo:
        load_claim(path)
    assert len(str(excinfo.value)) < 400


def test_huge_int_is_claim_error_not_value_error():
    # repr() of an int past the digit limit used to crash the
    # error construction itself with a bare ValueError.
    for check in (
            {"type": "command", "command": "true",
             "timeout": 10 ** 5000},
            {"type": "file", "path": "x", "min_bytes": 10 ** 5000,
             "max_bytes": 1},
            {"type": "screenshot", "url": "https://example.com",
             "viewport_width": 10 ** 5000}):
        with pytest.raises(ClaimError):
            parse_claim(_claim(check))


def test_small_value_echoes_unchanged():
    with pytest.raises(ClaimError, match=r"got 'soon'"):
        parse_claim(_claim({"type": "command", "command": "true",
                            "timeout": "soon"}))
    with pytest.raises(ClaimError, match=r"min_bytes 5 > max_bytes 3"):
        parse_claim(_claim({"type": "file", "path": "x",
                            "min_bytes": 5, "max_bytes": 3}))


# ------------------------------------------- contradictory bounds --

@pytest.mark.parametrize("check", [
    {"type": "image", "path": "i.png", "min_width": 100,
     "max_width": 50},
    {"type": "image", "path": "i.png", "min_height": 100,
     "max_height": 50},
    {"type": "video", "path": "v.mp4", "width": 100,
     "min_width": 101},
    {"type": "video", "path": "v.mp4", "height": 100,
     "max_height": 99},
    {"type": "screenshot", "path": "s.png", "min_width": 100,
     "max_width": 50},
    {"type": "screenshot", "path": "s.png", "width": 100,
     "max_width": 99},
    {"type": "document", "path": "d.pdf", "pages": 2,
     "min_pages": 5},
    {"type": "document", "path": "d.pdf", "pages": 9,
     "max_pages": 5},
    {"type": "video", "path": "v.mp4", "frame_at": 100,
     "max_duration": 10},
])
def test_contradictory_bounds_rejected(check):
    with pytest.raises(ClaimError):
        parse_claim(_claim(check))


@pytest.mark.parametrize("check", [
    {"type": "image", "path": "i.png", "width": 100,
     "min_width": 100, "max_width": 100},
    {"type": "document", "path": "d.pdf", "pages": 5,
     "min_pages": 5, "max_pages": 5},
    {"type": "video", "path": "v.mp4", "frame_at": 10,
     "max_duration": 10},
])
def test_boundary_bounds_load(check):
    assert parse_claim(_claim(check)).checks


# ---------------------------------------------- unknown guidance --

def test_misplaced_fields_named_as_such():
    with pytest.raises(ClaimError, match="path is a check field"):
        parse_claim({"path": "x", "checks": [dict(FILE_CHECK)]})
    with pytest.raises(ClaimError,
                       match="include is a top-level claim field"):
        parse_claim(_claim(dict(FILE_CHECK, include=["a.json"])))
    with pytest.raises(ClaimError,
                       match="task is a top-level claim field"):
        parse_claim(_claim(dict(FILE_CHECK, task="x")))


# -------------------------------------------------- symlink loop --

def test_symlink_loop_wording(tmp_path):
    os.symlink("loop.json", tmp_path / "loop.json")
    with pytest.raises(ClaimError, match="symlink loop"):
        load_claim(str(tmp_path / "loop.json"))
    root = _write(tmp_path, "root.json", json.dumps(
        {"include": ["loop.json"], "checks": []}))
    with pytest.raises(ClaimError, match="symlink loop"):
        load_claim(root)
    # A genuinely dangling link keeps its wording.
    os.symlink("missing.json", tmp_path / "dangling.json")
    with pytest.raises(ClaimError, match="dangling symlink"):
        load_claim(str(tmp_path / "dangling.json"))


# --------------------------------------------------------- YAML --

@pytest.mark.parametrize("text,match", [
    ("checks: [&a {type: file, path: x}]\n", "anchors"),
    ("checks: [!!seq {type: file}]\n", "tags"),
    ("task: {k: &a [1]}\nchecks: []\n", "anchors"),
    ("task: !!python/object/apply:os.system ['id']\nchecks: []\n",
     "tags"),
    ("a: &a [\"lol\", \"lol\"]\nb: &b [*a, *a]\nchecks: []\n",
     "anchors"),  # billion laughs: first anchor errors
    ("checks:\n  - <<: {type: file}\n    path: x\n", "merge"),
    ("checks: [{<<: {type: file}, path: x}]\n", "merge"),
])
def test_yaml_constructs_outside_subset_named(tmp_path, text, match):
    path = _write(tmp_path, "c.yaml", text)
    with pytest.raises(ClaimError, match=match):
        load_claim(path)


def test_yaml_quoted_indicators_stay_literal(tmp_path):
    path = _write(tmp_path, "c.yaml",
                  "task: \"&a *b !!str\"\nchecks:\n"
                  "  - type: archive\n    path: a.zip\n"
                  "    contains: \"*.txt\"\n")
    claim = load_claim(path)
    assert claim.task == "&a *b !!str"
    assert claim.checks[0]["contains"] == "*.txt"


def test_duplicate_keys_every_spelling(tmp_path):
    path = _write(tmp_path, "c.json",
                  '{"checks":[{"type":"json","path":"d.json",'
                  '"key":"a","equals":{"x":1,"x":2}}]}')
    with pytest.raises(ClaimError, match="duplicate key"):
        load_claim(path)
    path = _write(tmp_path, "c.yaml",
                  'checks:\n  - type: file\n    "path": x\n'
                  '    "\\u0070ath": y\n')
    with pytest.raises(ClaimError, match="duplicate key"):
        load_claim(path)
    path = _write(tmp_path, "c2.yaml",
                  "checks: [{type: file, type: file, path: x}]\n")
    with pytest.raises(ClaimError, match="duplicate key"):
        load_claim(path)


# --------------------------------------------- numeric / depth --

def test_nonfinite_and_precision_numbers_rejected(tmp_path):
    with pytest.raises(ClaimError, match="finite"):
        parse_claim(_claim({"type": "json", "path": "d.json",
                            "key": "a", "equals": float("nan")}))
    path = _write(tmp_path, "c.json",
                  '{"checks":[{"type":"json","path":"d.json",'
                  '"key":"a","equals":Infinity}]}')
    with pytest.raises(ClaimError):
        load_claim(path)
    path = _write(tmp_path, "c.yaml",
                  "checks:\n  - type: json\n    path: d.json\n"
                  "    key: a\n    equals: 1.0000000000000001\n")
    with pytest.raises(ClaimError, match="precision"):
        load_claim(path)


def test_json_depth_bounded_cleanly(tmp_path):
    for depth, ok in ((290, True), (5000, False)):
        path = _write(tmp_path, "c.json",
                      '{"checks":[{"type":"json","path":"d.json",'
                      '"key":"a","equals":' + "[" * depth
                      + "]" * depth + "}]}")
        if ok:
            assert load_claim(path).checks
        else:
            with pytest.raises(ClaimError, match="deep"):
                load_claim(path)


# ------------------------------------------------------- include --

def test_include_traversal_and_diamond(tmp_path):
    _write(tmp_path, "outside/suite.json", json.dumps(_claim()))
    root = _write(tmp_path, "sub/root.json", json.dumps(
        {"include": ["../outside/suite.json"],
         "checks": [dict(FILE_CHECK, path="r.txt")]}))
    claim = load_claim(root)
    assert len(claim.checks) == 2  # traversal is recorded, allowed
    os.symlink(tmp_path / "outside" / "suite.json",
               tmp_path / "sub" / "link.json")
    root = _write(tmp_path, "sub/root2.json", json.dumps(
        {"include": ["link.json", "../outside/suite.json"],
         "checks": []}))
    assert len(load_claim(root).checks) == 1  # diamond merges once


# ---------------------------------------------------------- caps --

def test_check_and_needle_count_boundaries():
    checks = [dict(FILE_CHECK) for _ in range(10_000)]
    assert len(parse_claim({"checks": checks}).checks) == 10_000
    with pytest.raises(ClaimError, match="10000 cap"):
        parse_claim({"checks": checks + [dict(FILE_CHECK)]})
    needles = [f"needle-{i}" for i in range(1000)]
    parse_claim(_claim(dict(FILE_CHECK, contains=needles)))
    with pytest.raises(ClaimError, match="1000 cap"):
        parse_claim(_claim(dict(FILE_CHECK,
                                contains=needles + ["one-more"])))
    # 20,000 total across checks loads; 20,001 does not.
    many = [dict(FILE_CHECK, contains=[f"n{i}-{j}"
                                       for j in range(1000)])
            for i in range(20)]
    parse_claim({"checks": many})
    many[0] = dict(FILE_CHECK,
                   contains=[f"n0-{j}" for j in range(1000)],
                   not_contains=["one-more"])
    with pytest.raises(ClaimError, match="total-needles"):
        parse_claim({"checks": many})


def test_long_needle_and_wide_maps_load():
    # No needle-length cap: strength budgets needle work, and a
    # long verbatim needle is a legitimate (if blunt) assertion.
    claim = parse_claim(_claim(dict(FILE_CHECK,
                                    contains="x" * 1_000_000)))
    assert len(claim.checks[0]["contains"]) == 1_000_000
    claim = parse_claim(_claim(
        {"type": "data", "path": "d.csv",
         "columns": [f"c{i}" for i in range(100_000)]}))
    assert len(claim.checks[0]["columns"]) == 100_000


# ------------------------------------------- schema / hash pins --

def test_schema_field_parity():
    schema = json.load(open(os.path.join(ROOT, "claim.schema.json")))
    variants = schema["properties"]["checks"]["items"]["oneOf"]
    assert len(variants) == len(claim_mod.CHECK_TYPES)
    for variant in variants:
        ctype = variant["properties"]["type"]["const"]
        assert set(variant["properties"]) == \
            claim_mod._FIELDS[ctype] | claim_mod._COMMON
        assert variant["additionalProperties"] is False
    assert schema["properties"]["checks"]["maxItems"] == 10_000
    assert schema["properties"]["include"]["anyOf"][1][
        "maxItems"] == 10_000


def test_schema_aspect_ratio_zero_components():
    schema = json.load(open(os.path.join(ROOT, "claim.schema.json")))
    for variant in schema["properties"]["checks"]["items"]["oneOf"]:
        if variant["properties"]["type"]["const"] == "video":
            pattern = variant["properties"]["aspect_ratio"][
                "anyOf"][0]["pattern"]
    for good in ("9:16", "0.5:1", "9:0.5", "10:16"):
        assert re.match(pattern, good), good
    for bad in ("0:16", "9:0", "0.0:16", "9:0.0"):
        assert not re.match(pattern, bad), bad
        with pytest.raises(ClaimError, match="aspect_ratio"):
            parse_claim(_claim({"type": "video", "path": "v.mp4",
                                "aspect_ratio": bad}))


def test_claim_hash_numeric_spelling_is_identity():
    # Decided (loop196): leave int/float spelling distinct in
    # the hash. Exact identity, conservative "changed".
    assert claim_hash({"checks": [{"min_bytes": 1}]}) != \
        claim_hash({"checks": [{"min_bytes": 1.0}]})
    assert claim_hash({"x": -0.0}) != claim_hash({"x": 0.0})
    assert claim_hash({"checks": [{"min_bytes": 1}]}) == \
        claim_hash({"checks": [{"min_bytes": 1}]})


def test_metadata_nesting_and_duplicate_names():
    with pytest.raises(ClaimError, match="must be a string"):
        parse_claim(_claim(task={"nested": True}))
    with pytest.raises(ClaimError, match="must be a string"):
        parse_claim(_claim(fixed_from=["a.json"]))
    claim = parse_claim({"checks": [dict(FILE_CHECK, name="same"),
                                    dict(FILE_CHECK, name="same")]})
    assert len(claim.checks) == 2  # labels, not proof identity
