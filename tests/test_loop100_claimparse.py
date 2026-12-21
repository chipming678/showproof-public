"""Loop-100 adversarial QA: claim parsing round 4.

Found and fixed this round:

- Bidi/format controls (RLO U+202E, isolates, LRM/RLM, ALM, BOM)
  loaded in task/claim/id/agent/$schema/fixed_from and check
  names, visually reordering verdict text ("safe\\u202egnp.exe"
  renders as another name). `init --task`/scaffold already
  rejected that set and explain escaped it; the loader -- and
  the MCP builtin fallback, and claim.schema.json patterns --
  now agree. ZWNJ/ZWJ stay legal. A bidi suite filename also
  rode into the "[suite]" name prefix unsanitized, and bidi in
  an include entry was accepted; both are closed.
- Error messages echoed attacker text unbounded: one 200k-char
  unknown key / check type / duplicate key / include entry (or
  5,000 unknown keys) produced a 200k-char ClaimError flooding
  CI logs. Echoes are now head-truncated with the true length,
  unknown-field lists cap at 20 named plus a count.
- A dangling symlink (or FIFO/device) as the claim file, or as
  an include, reported bare "not found" for a path that plainly
  exists; the message now names the dangling symlink / non-file
  while keeping the "not found" wording callers match on.

Attacked and found sound (pinned below): YAML anchors/aliases/
tags/merge keys in key, dash, flow-key and flow-value positions
(incl. !!python/object), billion-laughs shape, bool/numeric/null
keys staying loud strings, sexagesimal/timestamp needles staying
literal strings, 0o/0b/underscore/plus/dot-float spellings, null
spellings in required fields, CR-only files, document-end
garbage, duplicate keys via \\u escapes (JSON + YAML + flow),
JSON trailing garbage/comments/trailing commas/leading zeros,
top-level non-mappings, checks as dict/string, UTF-16/32 and
double-BOM rejection, single BOM + CRLF acceptance, include
$VAR/${VAR}/~/glob entries staying literal, trailing-space
include entries not trimmed, same-stem suites keeping distinct
paths (names collide, origins do not), duplicate own names,
$schema as inert string, extension sniffing (.JSON/.YAML upper,
.txt/no-ext sniff, .json holding YAML errors, .yaml holding
JSON loads), relative paths resolving against the claim dir
(not cwd), and $HOME/~/glob check paths staying literal.

Run: pytest tests/test_loop100_claimparse.py
"""
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.claim import ClaimError, load_claim, parse_claim  # noqa: E402

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
FILE_CHECK = {"type": "file", "path": "out.txt", "min_bytes": 1}
BIDI = ["\u202e", "\u202a", "\u2066", "\u2069", "\u200e", "\u200f",
        "\u061c", "\ufeff"]


def _write(tmp_path, name, data):
    path = tmp_path / name
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(data, bytes):
        path.write_bytes(data)
    else:
        path.write_text(data)
    return str(path)


def _claim(checks=None, **top):
    return {"task": "t", "checks": checks or [dict(FILE_CHECK)], **top}


# ------------------------------------------------------------- bidi --

def test_bidi_format_rejected_in_metadata_and_name():
    for ch in BIDI:
        for field_name in ("task", "claim", "id", "agent",
                           "$schema", "fixed_from"):
            with pytest.raises(ClaimError, match="single line"):
                parse_claim(_claim(**{field_name: f"safe{ch}gnp.exe"}))
        with pytest.raises(ClaimError, match="single-line"):
            parse_claim(_claim([dict(FILE_CHECK,
                                     name=f"safe{ch}x")]))
        # Env names are recorded in evidence: same rule.
        with pytest.raises(ClaimError, match="env"):
            parse_claim(_claim([{"type": "command",
                                 "command": "true",
                                 "env": {f"A{ch}B": "1"}}]))


def test_zwj_zwnj_and_rtl_text_stay_legal():
    claim = parse_claim(_claim(
        [dict(FILE_CHECK, name="family \U0001f468\u200d"
                              "\U0001f469\u200d\U0001f467")],
        task="caf\u00e9 \u0645\u0631\u062d\u0628\u0627 "
             "\u05e9\u05dc\u05d5\u05dd \u0645\u06cc\u200c"
             "\u062e\u0648\u0627\u0647\u0645"))
    assert "\u200d" in claim.checks[0]["name"]
    assert "\u200c" in claim.task


def test_bidi_in_yaml_and_json_files_rejected(tmp_path):
    path = _write(tmp_path, "c.json", json.dumps(
        _claim(task="safe\u202egnp.exe")))
    with pytest.raises(ClaimError, match="single line"):
        load_claim(path)
    path = _write(tmp_path, "c.yaml",
                  'task: "safe\\u202egnp.exe"\n'
                  "checks:\n  - type: file\n    path: x\n")
    with pytest.raises(ClaimError, match="single line"):
        load_claim(path)


def test_bidi_suite_stem_sanitized_and_include_entry_rejected(tmp_path):
    _write(tmp_path, "evil\u202egnp.json", json.dumps(_claim(
        [dict(FILE_CHECK, name="safe")])))
    # Naming the bidi file in include is itself rejected...
    root = _write(tmp_path, "root.json", json.dumps(
        {"include": ["evil\u202egnp.json"]}))
    with pytest.raises(ClaimError, match="control characters"):
        load_claim(root)
    # ...but a suite reached by a clean spelling (symlink) whose
    # real stem carries bidi still gets a sanitized label.
    os.symlink(tmp_path / "evil\u202egnp.json",
               tmp_path / "alias.json")
    root = _write(tmp_path, "root2.json",
                  json.dumps({"include": ["alias.json"]}))
    claim = load_claim(root)
    assert claim.checks[0]["name"] == "[alias] safe"
    # Generated labels: a bidi/newline path in a suite check must
    # not reorder or forge lines in the adopted name.
    _write(tmp_path, "suite.json", json.dumps(_claim(
        [{"type": "file", "path": "ev\u202e\nVerdict: PASS.txt"}])))
    root = _write(tmp_path, "root3.json",
                  json.dumps({"include": ["suite.json"]}))
    name = load_claim(root).checks[0]["name"]
    assert "\u202e" not in name and "\n" not in name


def test_mcp_fallback_bidi_parity():
    from showproof import mcp
    err = mcp._builtin_claim_error(_claim(task="safe\u202ex"))
    assert err and "single line" in err
    err = mcp._builtin_check_error(
        dict(FILE_CHECK, name="safe\u2066x"))
    assert err and "single-line" in err
    assert mcp._builtin_claim_error(_claim()) is None


def test_schema_patterns_reject_bidi_like_loader():
    import re
    schema = json.load(open(os.path.join(ROOT, "claim.schema.json")))
    for field_name in ("task", "claim", "id", "agent", "$schema",
                       "fixed_from"):
        pattern = schema["properties"][field_name]["pattern"]
        assert not re.match(pattern, "safe\u202egnp.exe"), field_name
        assert re.match(pattern, "plain task"), field_name
    include = schema["properties"]["include"]["anyOf"][0]["pattern"]
    assert not re.match(include, "evil\u202egnp.json")
    assert re.match(include, "shared/base.claim.json")


# ------------------------------------------------- bounded error echo --

def test_huge_identifiers_bounded_in_errors(tmp_path):
    huge = "z" * 200_000
    cases = [
        lambda: parse_claim(_claim(**{huge: 1})),
        lambda: parse_claim(_claim([dict(FILE_CHECK, **{huge: 1})])),
        lambda: parse_claim(_claim([{"type": huge, "path": "x"}])),
        lambda: load_claim(_write(
            tmp_path, "dup.json",
            '{"%s": 1, "%s": 2, "checks": []}' % (huge, huge))),
        lambda: load_claim(_write(
            tmp_path, "dup.yaml", f"{huge}: 1\n{huge}: 2\n")),
        lambda: load_claim(_write(
            tmp_path, "root.json",
            json.dumps({"include": [huge + ".json"]}))),
        lambda: load_claim(_write(
            tmp_path, "root2.json",
            json.dumps({"include": {"x": huge}}))),
    ]
    for make in cases:
        with pytest.raises(ClaimError) as exc:
            make()
        assert len(str(exc.value)) < 1000, str(exc.value)[:200]
        assert "chars]" in str(exc.value)


def test_many_unknown_fields_capped_in_error():
    data = _claim(**{f"unknown{i}": 1 for i in range(5000)})
    with pytest.raises(ClaimError) as exc:
        parse_claim(data)
    message = str(exc.value)
    assert len(message) < 1000
    assert "and 4980 more" in message
    # Did-you-mean still works for ordinary typos.
    with pytest.raises(ClaimError, match=r"did you mean 'checks'"):
        parse_claim({"chekcs": [dict(FILE_CHECK)]})


# ---------------------------------------------- dangling / non-files --

def test_dangling_symlink_and_fifo_named_not_bare_not_found(tmp_path):
    os.symlink(tmp_path / "nope.json", tmp_path / "dangling.json")
    with pytest.raises(ClaimError, match=r"not found \(dangling"):
        load_claim(str(tmp_path / "dangling.json"))
    os.symlink(tmp_path / "loop.json", tmp_path / "loop.json")
    # Loop196: a loop is named as a loop, not as dangling.
    with pytest.raises(ClaimError, match=r"not found \(symlink loop"):
        load_claim(str(tmp_path / "loop.json"))
    if hasattr(os, "mkfifo"):
        os.mkfifo(tmp_path / "fifo.json")
        with pytest.raises(ClaimError,
                           match=r"not found \(not a regular file\)"):
            load_claim(str(tmp_path / "fifo.json"))
    root = _write(tmp_path, "root.json",
                  json.dumps({"include": ["dangling.json"]}))
    with pytest.raises(ClaimError,
                       match=r"included claim not found \(dangling"):
        load_claim(root)
    with pytest.raises(ClaimError, match="not found"):
        load_claim(str(tmp_path / "missing.json"))


# ------------------------------------------------------- YAML attacks --

YAML_REJECTED = {
    "anchor on key": "&a checks:\n  - type: file\n    path: x\n",
    "alias as key": "*a: 1\nchecks:\n  - type: file\n    path: x\n",
    "tag on key": "!!str checks:\n  - type: file\n    path: x\n",
    "python tag": "!!python/object:os.system {a: 1}\n",
    "python tag value": ("checks:\n  - type: file\n"
                         "    path: !!python/object/apply:os.system"
                         " ['id']\n"),
    "anchor dash map": "checks:\n  - &a type: file\n    path: x\n",
    "anchor flow value": ("checks:\n  - type: file\n    path: x\n"
                          "    contains: [&a hi]\n"),
    "alias flow value": "checks: [{type: file, path: x,"
                        " contains: [*a]}]\n",
    "tag flow key": "checks: [{!!str type: file, path: x}]\n",
    "anchor flow key": "checks: [{&a type: file, path: x}]\n",
    "merge flow": "checks: [{<<: {type: file}, path: x}]\n",
    "billion laughs": ('a: &a ["lol", "lol"]\nb: &b [*a, *a]\n'
                       "checks:\n  - type: file\n    path: x\n"),
    "bool key top": ("true:\n  - type: file\nchecks:\n"
                     "  - type: file\n    path: x\n"),
    "yes key in check": ("checks:\n  - type: file\n    path: x\n"
                         "    yes: 1\n"),
    "numeric key": ("checks:\n  - type: file\n    path: x\n"
                    "    123: 1\n"),
    "null key": "checks:\n  - type: file\n    path: x\n    ~: 1\n",
    "sexagesimal bound": ("checks:\n  - type: file\n    path: x\n"
                          "    min_bytes: 1:30\n"),
    "null path": "checks:\n  - type: file\n    path: Null\n",
    "empty path": "checks:\n  - type: file\n    path:\n",
    "doc end garbage": ("checks:\n  - type: file\n    path: x\n"
                        "...\ngarbage: 1\n"),
    "second doc after end": ("checks:\n  - type: file\n    path: x\n"
                             "...\n---\nchecks: []\n"),
    "dup via escape": ('checks:\n  - type: file\n    path: x\n'
                       '    "p\\u0061th": y\n'),
    "dup flow escape": ('checks: [{type: file, path: x,'
                        ' "p\\u0061th": y}]\n'),
}


def test_yaml_attack_positions_rejected(tmp_path):
    for label, text in YAML_REJECTED.items():
        path = _write(tmp_path, "c.yaml", text)
        with pytest.raises(ClaimError):
            load_claim(path)


def test_yaml_literal_scalars_and_number_spellings(tmp_path):
    path = _write(tmp_path, "c.yaml",
                  "checks:\n"
                  "  - type: file\n"
                  "    path: x\n"
                  "    min_bytes: 0o10\n"
                  "    contains: 2026-12-14T10:00:00Z\n"
                  "  - type: file\n"
                  "    path: y\n"
                  "    min_bytes: 0b1010\n"
                  "    contains: 2026-12-14 10:00:00\n"
                  "  - type: file\n"
                  "    path: z\n"
                  "    min_bytes: 1_000\n"
                  "    max_age_seconds: .5\n")
    checks = load_claim(path).checks
    assert checks[0]["min_bytes"] == 8
    assert checks[0]["contains"] == "2026-12-14T10:00:00Z"
    assert checks[1]["min_bytes"] == 10
    assert checks[1]["contains"] == "2026-12-14 10:00:00"
    assert checks[2]["min_bytes"] == 1000
    assert checks[2]["max_age_seconds"] == 0.5
    # CR-only line endings and a document-end marker + comment.
    path = _write(tmp_path, "cr.yaml",
                  "checks:\r  - type: file\r    path: x\r")
    assert load_claim(path).checks[0]["path"] == "x"
    path = _write(tmp_path, "end.yaml",
                  "checks:\n  - type: file\n    path: x\n...\n# ok\n")
    assert load_claim(path).checks[0]["path"] == "x"


def test_yaml_env_bool_keys_are_literal_strings(tmp_path):
    # Keys are never bool-coerced: env var "true"/"on" mean
    # themselves, unlike PyYAML where they'd be True keys.
    path = _write(tmp_path, "c.yaml",
                  "checks:\n  - type: command\n"
                  "    command: 'true'\n"
                  "    env:\n      true: x\n      on: y\n")
    assert load_claim(path).checks[0]["env"] == {"true": "x",
                                                 "on": "y"}


# ------------------------------------------------------- JSON attacks --

JSON_REJECTED = {
    "trailing garbage": '{"checks":[{"type":"file","path":"x"}]} junk',
    "trailing comma": '{"checks":[{"type":"file","path":"x",}]}',
    "comment": '{"checks":[{"type":"file","path":"x"}]} // hi',
    "dup nested env": ('{"checks":[{"type":"command",'
                       '"command":"true","env":{"A":"1","A":"2"}}]}'),
    "dup via escape": ('{"checks":[{"type":"file","path":"x",'
                       '"p\\u0061th":"y"}]}'),
    "top string": '"hello"',
    "top number": "42",
    "top null": "null",
    "top bool": "true",
    "checks dict": '{"checks":{"type":"file","path":"x"}}',
    "checks string": '{"checks":"file"}',
    "leading zeros": ('{"checks":[{"type":"file","path":"x",'
                      '"min_bytes":010}]}'),
    "plus number": ('{"checks":[{"type":"file","path":"x",'
                    '"min_bytes":+5}]}'),
    "hex number": ('{"checks":[{"type":"file","path":"x",'
                   '"min_bytes":0x10}]}'),
}


def test_json_attack_shapes_rejected(tmp_path):
    for label, text in JSON_REJECTED.items():
        path = _write(tmp_path, "c.json", text)
        with pytest.raises(ClaimError):
            load_claim(path)
    # Duplicate keys hide nothing: the error names the key even
    # nested, and a checks list cannot be shadowed by a second.
    path = _write(tmp_path, "shadow.json",
                  '{"checks":[{"type":"file","path":"real"}],'
                  '"checks":[{"type":"file","path":"fake"}]}')
    with pytest.raises(ClaimError, match="duplicate key 'checks'"):
        load_claim(path)


def test_encodings_bom_utf16_crlf(tmp_path):
    good = json.dumps(_claim())
    for label, data in [
            ("utf16", good.encode("utf-16")),
            ("utf16be", b"\xfe\xff" + good.encode("utf-16-be")),
            ("utf32", good.encode("utf-32")),
            ("double bom", b"\xef\xbb\xbf\xef\xbb\xbf"
             + good.encode())]:
        path = _write(tmp_path, "e.json", data)
        with pytest.raises(ClaimError):
            load_claim(path)
    path = _write(tmp_path, "bom.yaml",
                  b"\xef\xbb\xbfchecks:\r\n  - type: file\r\n"
                  b"    path: x\r\n")
    assert load_claim(path).checks[0]["path"] == "x"
    path = _write(tmp_path, "crlf.json",
                  good.replace("\n", "\r\n").encode())
    assert load_claim(path).checks


def test_extension_sniffing(tmp_path):
    yaml_text = "checks:\n  - type: file\n    path: x\n"
    for name, text in [("c.JSON", json.dumps(_claim())),
                       ("c.YAML", yaml_text),
                       ("c.txt", yaml_text),
                       ("claimfile", yaml_text),
                       ("c.yaml", json.dumps(_claim())),
                       ("c.yml", json.dumps(_claim()))]:
        assert load_claim(_write(tmp_path, name, text)).checks, name
    # .json is strict JSON: YAML content there is an error, not a
    # silent format switch.
    with pytest.raises(ClaimError, match="invalid JSON"):
        load_claim(_write(tmp_path, "c.json", yaml_text))


# ------------------------------------------- include / path semantics --

def test_include_env_glob_tilde_stay_literal(tmp_path):
    _write(tmp_path, "sub/suite.json", json.dumps(_claim(
        [dict(FILE_CHECK, name="s")])))
    for entry in ("$HOME/sub/suite.json", "${HOME}/sub/suite.json",
                  "~/sub/suite.json", "sub/*.json", "sub/suite?.json",
                  "sub/suite.json ", " sub/suite.json"):
        root = _write(tmp_path, "root.json",
                      json.dumps({"include": [entry]}))
        with pytest.raises(ClaimError, match="not found"):
            load_claim(root)
    # Backslash separators and ./ ../ spellings do resolve.
    for entry in ("sub\\suite.json", "./sub/../sub/suite.json"):
        root = _write(tmp_path, "root.json",
                      json.dumps({"include": [entry]}))
        assert load_claim(root).checks[0]["name"] == "[suite] s"


def test_same_stem_suites_distinct_origins(tmp_path):
    for sub in ("a", "b"):
        _write(tmp_path, f"{sub}/base.json", json.dumps(_claim(
            [{"type": "file", "path": "ev.txt", "name": "same"}])))
    root = _write(tmp_path, "root.json", json.dumps(
        {"include": ["a/base.json", "b/base.json"]}))
    claim = load_claim(root)
    # Display names collide; resolved paths and origins do not.
    assert [c["name"] for c in claim.checks] == ["[base] same"] * 2
    assert claim.checks[0]["path"] != claim.checks[1]["path"]
    assert len(set(claim.check_sources)) == 2
    # Duplicate own names are likewise allowed, order preserved.
    claim = parse_claim(_claim([dict(FILE_CHECK, name="x"),
                                dict(FILE_CHECK, path="y",
                                     name="x")]))
    assert [c["name"] for c in claim.checks] == ["x", "x"]


def test_relative_paths_resolve_against_claim_dir_not_cwd(
        tmp_path, monkeypatch):
    _write(tmp_path, "proj/ev.txt", "hello needle")
    _write(tmp_path, "ev.txt", "wrong file")
    path = _write(tmp_path, "proj/claim.json", json.dumps(_claim(
        [{"type": "file", "path": "ev.txt",
          "contains": "needle"}])))
    monkeypatch.chdir(tmp_path)
    from showproof.checks import run_checks
    results = run_checks(load_claim(path))
    assert results[0].passed, results[0].failures
    # $HOME / ~ / glob in a check path are literal filenames.
    for literal in ("$HOME/ev.txt", "~/ev.txt", "*.txt",
                    "proj/ev?.txt"):
        path = _write(tmp_path, "proj/c2.json", json.dumps(_claim(
            [{"type": "file", "path": literal}])))
        results = run_checks(load_claim(path))
        assert not results[0].passed, literal
        assert literal.split("/")[-1] in results[0].failures[0]


def test_schema_field_inert_string_and_windows_paths():
    for value in ("", "javascript:alert(1)",
                  "https://user:pass@example.com/s.json",
                  "../claim.schema.json"):
        claim = parse_claim(_claim(**{"$schema": value}))
        assert claim.raw["$schema"] == value
    for path in (r"C:\evidence\out.txt", r"\\server\share\out.txt",
                 "C:/evidence/out.txt"):
        claim = parse_claim(_claim([{"type": "file", "path": path}]))
        assert claim.checks[0]["path"] == path
