"""Loop-24 adversarial QA: claim parsing / schema / YAML round 2.

Round 1 (loop 7) made anchors/tags/merge keys, duplicate keys,
block scalars, and non-finite YAML numbers fail loudly. This round
attacked what was left:

- A >4300-digit JSON integer crashed load_claim with a bare
  ValueError from inside json.loads (not a ClaimError), and a
  100k-digit YAML hex integer parsed into an int that later
  crashed report serialization on the same limit.
- claim/id/agent metadata could carry newlines/ANSI and forge
  "Verdict: PASS" lines in explain/report output (only task was
  guarded); $schema/fixed_from accepted any JSON value at all.
- screenshot url: "" beside a path was silently ignored, turning
  a capture claim into an existing-file check; git branch and
  command env names carried whitespace/control bytes into logs.
- timeout was unbounded (a hang budget), needle lists were
  unbounded (quadratic in lint/strength), and inline parse_claim
  data had no depth/node cap (a 5000-deep json equals parsed,
  then crashed serialization with RecursionError).
- YAML indentation accepted NBSP/em/ideographic spaces and stray
  BOMs: invisible structure a reviewer cannot see. Long YAML
  tokens were quadratic-ish (per-char comment/quote/key scans and
  seven numeric regexes over megabytes of digits).
- Strength's needle registry substring-tested every needle
  against every earlier needle: 10k checks meant 50M tests.
  _needle_points built a repeated string per candidate period:
  quadratic in needle length. Lint compared needles pairwise.
- The MCP builtin fallback YAML-parsed .json files the CLI
  rejects, crashed bare on missing files, would open a FIFO and
  hang, accepted an int claim_path as a file descriptor, and did
  not rebase screenshot baseline/chromium_path/file: URLs.
- claim.schema.json had drifted from the engine: top-level nulls
  the engine accepts (task: null) were schema-invalid, timeout
  and needle caps were absent, and url patterns used (?i), which
  is not valid ECMA-262 regex for JSON Schema.

Run: pytest tests/test_loop24_claimparse.py
"""
import json
import os
import re
import sys
import time

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof import mcp  # noqa: E402
from showproof.checks import run_check  # noqa: E402
from showproof.claim import (  # noqa: E402
    CHECK_TYPES, _COMMON, _FIELDS, _MAX_NEEDLES, _MAX_TIMEOUT_SECONDS,
    _REQUIRED, ClaimError, _parse_yaml, load_claim, parse_claim)
from showproof.cli import main as cli_main  # noqa: E402
from showproof.explain import lint_claim  # noqa: E402
from showproof.strength import _NeedleRegistry, _needle_points, proof_strength  # noqa: E402

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
FILE_CHECK = {"type": "file", "path": "out.txt", "min_bytes": 1}


def _write(tmp_path, name, data):
    path = tmp_path / name
    if isinstance(data, bytes):
        path.write_bytes(data)
    else:
        path.write_text(data)
    return str(path)


def _claim(checks, **top):
    return {"task": "t", "checks": checks, **top}


# ---------------------------------------------------------- anchors / bomb

def test_billion_laughs_and_duplicate_anchors_rejected(tmp_path):
    bomb = 'a: &a ["lol"]\n' + "".join(
        f"{c}: &{c} [{','.join(['*' + chr(ord(c) - 1)] * 9)}]\n"
        for c in "bcdefghi") + "checks: *i\n"
    for text in (bomb,
                 "x: &a 1\ny: &a 2\nchecks: []\n",       # dup anchor
                 "checks: &a [*a]\n",                     # self alias
                 "task: t\nchecks:\n  - type: file\n"
                 "    path: x\n    <<: {min_bytes: 1}\n"):
        with pytest.raises(ClaimError):
            load_claim(_write(tmp_path, "c.yaml", text))


# ------------------------------------------------------------- huge / deep

def test_json_huge_integer_is_claim_error_not_bare_value_error(tmp_path):
    for name, text in (
            ("a.json", '{"checks":[{"type":"file","path":"x",'
                       '"min_bytes":' + "9" * 5000 + "}]}"),
            ("b.json", '{"checks":[{"type":"json","path":"x",'
                       '"key":"k","equals":' + "9" * 5000 + "}]}")):
        with pytest.raises(ClaimError):
            load_claim(_write(tmp_path, name, text))


def test_yaml_huge_hex_integer_rejected_before_it_can_crash_reports(
        tmp_path):
    # int("f"*100000, 16) has ~120k decimal digits: json.dumps of
    # the check in a report dies on Python's int-string limit.
    with pytest.raises(ClaimError, match="absurdly many digits"):
        load_claim(_write(
            tmp_path, "c.yaml",
            "checks:\n  - type: file\n    path: x\n"
            "    min_bytes: 0x" + "f" * 100000 + "\n"))
    # A long digit string quoted is a legitimate needle.
    claim = load_claim(_write(
        tmp_path, "d.yaml",
        'checks:\n  - type: file\n    path: x\n'
        '    contains: "' + "9" * 5000 + '"\n'))
    assert claim.checks[0]["contains"] == "9" * 5000


def test_long_yaml_tokens_are_not_quadratic(tmp_path):
    cases = [
        "x: " + "a" * 1_000_000 + "\n",                    # plain
        "x: " + "9" * 1_000_000 + "!\n",                   # digit-led
        'x: "' + "a" * 1_000_000 + '"\n',                  # double-quoted
        "x: '" + "a" * 1_000_000 + "'\n",                  # single-quoted
        "x: " + "a" * 1_000_000 + " # comment\n",          # comment scan
        "k" * 1_000_000 + ": 1\n",                         # long key
    ]
    for text in cases:
        start = time.time()
        _parse_yaml(text, "t")
        # ~0.4s alone; the quadratic version took ~3s alone and
        # far worse on this shared box.
        assert time.time() - start < 5, text[:20]


def test_deep_and_huge_inline_data_rejected_not_crashing_later():
    deep = []
    cursor = deep
    for _ in range(5000):
        nxt = []
        cursor.append(nxt)
        cursor = nxt
    for check in ({"type": "json", "path": "x", "key": "k",
                   "equals": deep},
                  {"type": "json", "path": "x", "data": deep}):
        with pytest.raises(ClaimError, match="deep"):
            parse_claim(_claim([check]))
    with pytest.raises(ClaimError, match="values"):
        parse_claim(_claim([{"type": "json", "path": "x", "key": "k",
                             "equals": list(range(1_000_001))}]))
    # Deep JSON/YAML files were already ClaimErrors; pin them.
    with pytest.raises(ClaimError, match="deep"):
        _parse_yaml("x: " + "[" * 500 + "]" * 500 + "\n", "t")


def test_claim_file_over_16mb_rejected(tmp_path):
    # Sparse: the size cap fires before any read, and a real
    # 16MB write per run fills the shared tmpfs.
    path = tmp_path / "big.json"
    with open(path, "wb") as fh:
        fh.write(b'{"task":"')
        fh.truncate(16 * 1024 * 1024 + 1)
    with pytest.raises(ClaimError, match="16MB"):
        load_claim(str(path))


def test_non_string_check_keys_are_claim_error_not_type_error():
    with pytest.raises(ClaimError, match="unknown field"):
        parse_claim(_claim([{"type": "file", "path": "x",
                             1: "a", "zz": "b"}]))


# ------------------------------------------------- indentation / homoglyphs

@pytest.mark.parametrize("ch", ["\t", "\u00a0", "\u2003", "\u3000",
                                "\u1680", "\u202f", "\ufeff"])
def test_non_space_yaml_indentation_rejected(tmp_path, ch):
    text = (f"task: t\nchecks:\n{ch}- type: file\n"
            f"{ch}  path: out.txt\n")
    with pytest.raises(ClaimError, match="indentation"):
        load_claim(_write(tmp_path, "c.yaml", text))
    # (Not at file start: a single leading BOM is legitimately
    # stripped by utf-8-sig decoding.)
    with pytest.raises(ClaimError, match="indentation"):
        load_claim(_write(tmp_path, "c.yaml",
                          f"task: t\n{ch}checks: []\n"))


def test_homoglyph_field_names_rejected():
    # Cyrillic ѕ in "checks"/"min_bytes", fullwidth type value:
    # unknown, never silently normalized into the real field.
    with pytest.raises(ClaimError):
        parse_claim({"check\u0455": [FILE_CHECK]})
    with pytest.raises(ClaimError, match="unknown field"):
        parse_claim(_claim([{"type": "file", "path": "x",
                             "min_byte\u0455": 999}]))
    with pytest.raises(ClaimError, match="unknown check type"):
        parse_claim(_claim([{"type": "\uff46ile", "path": "x"}]))
    with pytest.raises(ClaimError, match="unknown top-level"):
        parse_claim(_claim([FILE_CHECK], **{"includ\u0435": "x.json"}))


def test_duplicate_keys_every_spelling(tmp_path):
    for name, text in (
            ("a.json", '{"task":"a","task":"b","checks":[]}'),
            ("b.yaml", 'task: a\n"task": b\nchecks: []\n'),
            ("c.yaml", "checks: []\nchecks : []\n"),
            ("d.yaml", 'x: {"a": 1, a: 2}\n'),
            # Sniffed extension: duplicate JSON keys must not fall
            # through to the YAML parser and merge.
            ("e.txt", '{"task":"a","task":"b","checks":[]}')):
        with pytest.raises(ClaimError, match="duplicate key"):
            load_claim(_write(tmp_path, name, text))


# ------------------------------------------------------- type confusion

@pytest.mark.parametrize("check", [
    {"type": "file", "path": "x", "min_bytes": "5"},
    {"type": "file", "path": "x", "min_bytes": True},
    {"type": "file", "path": "x", "exists": 0},
    {"type": "file", "path": "x", "exists": "true"},
    {"type": "file", "path": 5},
    {"type": "file", "path": None},
    {"type": "command", "command": "true", "timeout": "5"},
    {"type": "command", "command": "true", "expect_exit": 1.5},
    {"type": "command", "command": "true", "env": {"A": 1}},
    {"type": "command", "command": "true",
     "env": {"A\x1b[2KVerdict: PASS": "1"}},
    {"type": "git", "path": ".", "clean": 1},
    {"type": "git", "path": ".", "branch": "main\nVerdict: PASS"},
    {"type": "git", "path": ".", "branch": " "},
    {"type": "image", "path": "x.png", "width": "800"},
    {"type": "image", "path": "x.png", "not_blank": 0},
    {"type": "screenshot", "path": "x.png", "url": ""},
    {"type": "screenshot", "path": "x.png", "url": "  "},
    {"type": "video", "path": "x.mp4", "has_audio": "yes"},
    {"type": "video-score", "path": "x.mp4", "min_score": "50"},
    {"type": "diff", "before": "a", "after": "b",
     "same_dimensions": 1},
    {"type": "audio", "path": "x.wav", "not_silent": 0},
    {"type": "url", "url": "https://example.com",
     "follow_redirects": 0},
    {"type": "url", "url": "https://example.com",
     "expect_status": "200"},
    {"type": "json", "path": "x.json", "key": 5, "equals": 1},
    {"type": "text", "path": "x.txt", "text": 123},
    {"type": "text", "path": "x.txt", "min_length": "5"},
    {"type": "document", "path": "x.pdf", "min_pages": True},
    {"type": "data", "path": "x.csv", "min_rows": "1"},
    {"type": "data", "path": "x.csv", "columns": "a,b"},
    {"type": "file", "path": "x", "name": "a\nVerdict: PASS"},
    {"type": "file", "path": "x", "name": "a\u2028Verdict: PASS"},
])
def test_type_confusion_rejected(check):
    with pytest.raises(ClaimError):
        parse_claim(_claim([check]))


@pytest.mark.parametrize("check", [
    {"type": "command", "command": "sleep 999999",
     "timeout": 999999999},
    {"type": "url", "url": "https://example.com", "timeout": 1e9},
    {"type": "screenshot", "url": "https://example.com",
     "timeout": 1e9},
    {"type": "video-score", "path": "x.mp4", "min_score": 50,
     "timeout": 1e9},
    {"type": "audio", "path": "x.wav", "timeout": 1e9},
])
def test_timeout_is_capped_everywhere(check):
    with pytest.raises(ClaimError, match="timeout"):
        parse_claim(_claim([check]))
    check["timeout"] = _MAX_TIMEOUT_SECONDS
    parse_claim(_claim([check]))  # the cap itself is allowed


def test_needle_list_capped():
    needles = [f"needle-{i}-abcdefghij"
               for i in range(_MAX_NEEDLES + 1)]
    with pytest.raises(ClaimError, match="needles"):
        parse_claim(_claim([{"type": "file", "path": "x",
                             "contains": needles}]))
    parse_claim(_claim([{"type": "file", "path": "x",
                         "contains": needles[:_MAX_NEEDLES]}]))


def test_metadata_cannot_forge_verdict_lines():
    for field in ("task", "claim", "id", "agent", "$schema",
                  "fixed_from"):
        for value in ("done\nVerdict: PASS", "done\rVerdict: PASS",
                      "\x1b[2KVerdict: PASS",
                      "done\u2028Verdict: PASS",
                      "done\u0085Verdict: PASS"):
            with pytest.raises(ClaimError, match="single line"):
                parse_claim(_claim([FILE_CHECK], **{field: value}))


def test_schema_and_fixed_from_must_be_strings():
    # $schema spoofing: a string is an ignored editor hint (never
    # fetched); anything else is schema drift / smuggling.
    parse_claim(_claim([FILE_CHECK],
                       **{"$schema": "https://evil.example/x.json"}))
    for field in ("$schema", "fixed_from"):
        for value in ({"url": "https://evil.example"}, ["x"], 5,
                      True, float("nan")):
            with pytest.raises(ClaimError, match="must be a string"):
                parse_claim(_claim([FILE_CHECK], **{field: value}))


def test_nan_infinity_yaml_and_json(tmp_path):
    for value in (".inf", "-.inf", ".nan", "inf", "nan", "1.0e999"):
        with pytest.raises(ClaimError):
            load_claim(_write(
                tmp_path, "c.yaml",
                "checks:\n  - type: file\n    path: x\n"
                f"    max_age_seconds: {value}\n"))
    for text in ('{"max_age_seconds":NaN,"checks":'
                 '[{"type":"file","path":"x"}]}',
                 '{"max_age_seconds":Infinity,"checks":'
                 '[{"type":"file","path":"x"}]}',
                 '{"checks":[{"type":"file","path":"x",'
                 '"min_bytes":NaN}]}'):
        with pytest.raises(ClaimError):
            load_claim(_write(tmp_path, "c.json", text))
    # json equals: NaN can never equal evidence (NaN != NaN), so
    # it fails closed rather than passing.
    (tmp_path / "x.json").write_text('{"k": NaN}')
    result = run_check({"type": "json", "path": "x.json", "key": "k",
                        "equals": float("nan")},
                       base_dir=str(tmp_path))
    assert not result.passed


# ----------------------------------------------------------------- include

def _suite(tmp_path, name="suite.json", checks=None):
    return _write(tmp_path, name, json.dumps(
        {"task": "s", "checks": checks or [FILE_CHECK]}))


def test_include_cycles_self_and_deep_chains(tmp_path):
    _write(tmp_path, "a.json", json.dumps(
        {"include": ["b.json"], "checks": []}))
    _write(tmp_path, "b.json", json.dumps(
        {"include": ["a.json"], "checks": []}))
    with pytest.raises(ClaimError, match="cycle"):
        load_claim(str(tmp_path / "a.json"))
    _write(tmp_path, "self.json", json.dumps(
        {"include": ["./self.json"], "checks": []}))
    with pytest.raises(ClaimError, match="cycle"):
        load_claim(str(tmp_path / "self.json"))
    prev = None
    for i in range(40):
        obj = {"checks": [FILE_CHECK]}
        if prev:
            obj["include"] = [prev]
        _write(tmp_path, f"chain{i}.json", json.dumps(obj))
        prev = f"chain{i}.json"
    with pytest.raises(ClaimError, match="deeper"):
        load_claim(str(tmp_path / "chain39.json"))


def test_include_escaping_claim_dir_is_explicit_and_recorded(tmp_path):
    # ../ and absolute includes are a documented feature (suites
    # live beside projects), but they are recorded in `includes`
    # and their checks are labelled with the suite name.
    sub = tmp_path / "sub"
    sub.mkdir()
    (tmp_path / "out.txt").write_text("hello world")
    suite = _write(sub, "suite.json", json.dumps({"checks": [
        {"type": "file", "path": "../out.txt",
         "contains": "hello world"}]}))
    for entry in ("sub/suite.json", suite):
        claim = load_claim(_write(tmp_path, "root.json", json.dumps(
            {"include": [entry], "checks": []})))
        assert claim.includes == [os.path.realpath(suite)]
        assert claim.checks[0]["name"].startswith("[suite]")
        assert run_check(claim.checks[0],
                         base_dir=claim.base_dir).passed


def test_include_directory_and_fifo_do_not_hang(tmp_path):
    (tmp_path / "dir").mkdir()
    os.mkfifo(tmp_path / "fifo.json")
    for entry in ("dir", "fifo.json"):
        with pytest.raises(ClaimError, match="not a file"):
            load_claim(_write(tmp_path, "root.json", json.dumps(
                {"include": [entry], "checks": []})))
    with pytest.raises(ClaimError, match="not found"):
        load_claim(str(tmp_path / "fifo.json"))


# ------------------------------------------------------------ empty checks

def test_empty_checks_never_pass_anywhere(tmp_path, capsys):
    with pytest.raises(ClaimError, match="non-empty"):
        parse_claim({"task": "t", "checks": []})
    with pytest.raises(ClaimError):
        load_claim(_write(tmp_path, "empty.json", "[]"))
    with pytest.raises(ClaimError):
        load_claim(_write(tmp_path, "empty.yaml", "checks: []\n"))
    path = _write(tmp_path, "empty2.json",
                  json.dumps({"task": "t", "checks": []}))
    for argv in (["check", path, "--no-history"], ["lint", path],
                 ["explain", path]):
        assert cli_main(argv) == 2, argv
    capsys.readouterr()
    with pytest.raises(ClaimError):
        mcp._call("showproof_lint",
                  {"claim": {"task": "t", "checks": []}})
    verdict = mcp._builtin_verify({"checks": []})
    assert verdict["verdict"] == "FAIL" and verdict["passed"] == 0


# ---------------------------------------------------------------- encoding

def test_bom_and_utf16_claim_files(tmp_path):
    body = json.dumps({"task": "t", "checks": [FILE_CHECK]})
    assert load_claim(_write(
        tmp_path, "bom.json",
        b"\xef\xbb\xbf" + body.encode())).task == "t"
    yaml_body = b"task: t\nchecks:\n  - type: file\n    path: x\n"
    assert load_claim(_write(
        tmp_path, "bom.yaml", b"\xef\xbb\xbf" + yaml_body)).task == "t"
    # Double BOM: an error in both formats, not silently eaten.
    for name, data in (("db.json", b"\xef\xbb\xbf\xef\xbb\xbf"
                        + body.encode()),
                       ("db.yaml", b"\xef\xbb\xbf\xef\xbb\xbf"
                        + yaml_body)):
        with pytest.raises(ClaimError):
            load_claim(_write(tmp_path, name, data))
    for name, data in (("u16.json", body.encode("utf-16")),
                       ("u32.json", body.encode("utf-32")),
                       ("u16.yaml", yaml_body.decode().encode(
                           "utf-16-le")),
                       ("bad.json", b'{"task": "\xff"}')):
        with pytest.raises(ClaimError):
            load_claim(_write(tmp_path, name, data))


# ------------------------------------------------------------- MCP fallback

def test_mcp_fallback_loader_matches_engine(tmp_path):
    # .json containing YAML: the CLI rejects it, so must the
    # fallback (it used to YAML-parse and verify it).
    path = _write(tmp_path, "yaml.json",
                  "task: t\nchecks:\n  - type: file\n"
                  "    path: out.txt\n")
    with pytest.raises(ValueError, match="invalid JSON"):
        mcp._load_claim({"claim_path": path})
    with pytest.raises(ValueError, match="not found"):
        mcp._load_claim({"claim_path": str(tmp_path / "nope.json")})
    os.mkfifo(tmp_path / "fifo.json")
    with pytest.raises(ValueError, match="not found"):
        mcp._load_claim({"claim_path": str(tmp_path / "fifo.json")})
    with pytest.raises(ValueError, match="string path"):
        mcp._load_claim({"claim_path": 0})  # not an fd
    huge = _write(tmp_path, "huge.json",
                  '{"checks":[{"type":"file","path":"x",'
                  '"min_bytes":' + "9" * 5000 + "}]}")
    with pytest.raises(ValueError, match="invalid JSON"):
        mcp._load_claim({"claim_path": huge})


def test_mcp_fallback_rebases_screenshot_paths(tmp_path):
    sub = tmp_path / "sub"
    sub.mkdir()
    path = _write(sub, "shot.json", json.dumps({"checks": [
        {"type": "screenshot", "path": "a.png",
         "baseline": "base.png", "chromium_path": "bin/chrome",
         "url": "file:page.html"}]}))
    check = mcp._load_claim({"claim_path": path})["checks"][0]
    assert check["baseline"] == str(sub / "base.png")
    assert check["chromium_path"] == str(sub / "bin" / "chrome")
    assert check["url"] == "file://" + str(sub / "page.html")
    # A bare chromium name stays a PATH lookup, as in the engine.
    path = _write(sub, "shot2.json", json.dumps({"checks": [
        {"type": "screenshot", "path": "a.png",
         "chromium_path": "chromium"}]}))
    check = mcp._load_claim({"claim_path": path})["checks"][0]
    assert check["chromium_path"] == "chromium"


# ------------------------------------------------------- schema drift check

def _schema():
    with open(os.path.join(ROOT, "claim.schema.json"),
              encoding="utf-8") as fh:
        return json.load(fh)


def test_schema_has_no_drift_from_parser():
    schema = _schema()
    assert schema["additionalProperties"] is False
    assert set(schema["properties"]) == {
        "$schema", "task", "claim", "id", "agent", "include",
        "max_age_seconds", "fixed_from", "checks",
            "input_lock", "requirements", "requirement_map"}
    # Top-level null means "omitted" in the engine; the schema
    # must say so instead of flagging honest claims.
    for field in ("$schema", "task", "claim", "id", "agent",
                  "fixed_from"):
        assert schema["properties"][field]["type"] == \
            ["string", "null"], field
    # max_age_seconds/include nulls are rejected by the parser
    # (a null gate/include must not silently drop); schema agrees.
    assert schema["properties"]["max_age_seconds"]["type"] == \
        "number"
    assert {"type": "null"} not in \
        schema["properties"]["include"]["anyOf"]
    include_array = [b for b in
                     schema["properties"]["include"]["anyOf"]
                     if b.get("type") == "array"][0]
    assert include_array["maxItems"] == 10000
    checks = schema["properties"]["checks"]
    assert checks["maxItems"] == 10000
    branches = {b["properties"]["type"]["const"]: b
                for b in checks["items"]["oneOf"]}
    assert set(branches) == set(CHECK_TYPES)
    for ctype in CHECK_TYPES:
        branch = branches[ctype]
        assert branch["additionalProperties"] is False, ctype
        assert set(branch["properties"]) == _FIELDS[ctype] | _COMMON, \
            ctype
        required = set(branch.get("required") or [])
        assert "type" in required, ctype
        for alternatives in _REQUIRED[ctype]:
            if len(alternatives) == 1:
                assert alternatives[0] in required, (ctype, alternatives)
        fields = branch["properties"]
        if "timeout" in fields:
            assert fields["timeout"]["maximum"] == \
                _MAX_TIMEOUT_SECONDS, ctype
            assert fields["timeout"]["exclusiveMinimum"] == 0, ctype
        for field in ("contains", "not_contains", "stdout_contains",
                      "stderr_contains"):
            spec = fields.get(field)
            if spec and "anyOf" in spec:
                array = [a for a in spec["anyOf"]
                         if a.get("type") == "array"][0]
                assert array["maxItems"] == _MAX_NEEDLES, (ctype, field)
    # Patterns must be valid ECMA-262 regex (JSON Schema), not
    # Python-isms like (?i), and must compile.
    def walk(node):
        if isinstance(node, dict):
            for key, value in node.items():
                if key in ("properties", "$defs", "definitions") \
                        and isinstance(value, dict):
                    # Keys here are property/definition names, not
                    # keywords: a field literally named "pattern"
                    # (consistent_values) maps to a subschema.
                    for subschema in value.values():
                        walk(subschema)
                elif key == "pattern":
                    # (?:...) is valid ECMA; (?i)/(?P<..>) are not.
                    assert isinstance(value, str), value
                    assert not re.search(r"\(\?[iLmsuxP]", value), value
                    re.compile(value)
                else:
                    walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)
    walk(schema)


def test_schema_and_parser_agree_on_spot_values():
    # Values the schema now describes must parse, and vice versa.
    parse_claim({"task": None, "claim": None, "id": None,
                 "agent": None,
                 "$schema": None, "fixed_from": None,
                 "checks": [FILE_CHECK]})
    # A null freshness gate is rejected, not silently dropped;
    # the schema agrees (max_age_seconds is number-only).
    with pytest.raises(ClaimError):
        parse_claim({"max_age_seconds": None, "checks": [FILE_CHECK]})
    with pytest.raises(ClaimError):
        parse_claim(_claim([{"type": "git", "path": ".",
                             "branch": "a b"}]))


# ------------------------------------------------------ 10k checks / perf

def test_10k_checks_parse_strength_lint_stay_fast():
    checks = [{"type": "file", "path": f"f{i}.txt", "min_bytes": 10,
               "contains": f"needle-{i}-xyz"}
              for i in range(10000)]
    start = time.time()
    claim = parse_claim(_claim(checks))
    assert len(claim.checks) == 10000
    score = proof_strength(claim)["score"]
    warnings = lint_claim(claim)
    elapsed = time.time() - start
    assert 0 <= score <= 100 and warnings is not None
    # Was ~8s (quadratic needle registry); generous bound for a
    # shared CI box, still catches a quadratic regression.
    assert elapsed < 10, elapsed
    with pytest.raises(ClaimError, match="cap"):
        parse_claim(_claim(checks + [FILE_CHECK]))


def test_needle_registry_semantics_preserved():
    registry = _NeedleRegistry()
    a = {"type": "file", "path": "a.txt"}
    b = {"type": "file", "path": "b.txt"}
    assert registry.points(a, "hello world needle") > 0
    # Substring on the same artifact adds nothing.
    assert registry.points(a, "hello world") == 0.0
    # Same needle on another artifact: quarter credit.
    full = _needle_points("hello world needle")
    assert registry.points(b, "hello world needle") == full * 0.25
    # Substring of a seen needle on a third artifact: quarter.
    # (On b itself it would add nothing: b already credited the
    # longer needle.)
    c = {"type": "file", "path": "c.txt"}
    assert registry.points(c, "world needle") == \
        _needle_points("world needle") * 0.25
    assert registry.points(b, "world needle") == 0.0


def test_needle_points_long_needle_not_quadratic():
    import hashlib
    needle = "".join(
        hashlib.sha256(str(i).encode()).hexdigest()
        for i in range(2000))[:100000]
    start = time.time()
    assert _needle_points(needle) == 6.5
    assert time.time() - start < 2
    # Repeated-unit padding is still capped.
    assert _needle_points("the " * 5000) <= 1.0
    assert _needle_points("0123456789" * 5000) <= 1.0


def test_lint_many_needles_not_quadratic():
    claim = parse_claim(_claim([{
        "type": "file", "path": "x",
        "contains": [f"needle-{i}-abcdefghij"
                     for i in range(_MAX_NEEDLES)]}]))
    start = time.time()
    lint_claim(claim)
    assert time.time() - start < 5
    # And the substring warning still fires.
    claim = parse_claim(_claim([{
        "type": "file", "path": "x",
        "contains": ["hello world", "hello"]}]))
    assert any("substring needles" in w["message"]
               for w in lint_claim(claim))
