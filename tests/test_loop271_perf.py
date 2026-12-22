"""Perf round 11 (loop271): quadratic/blowup hunt in the code
added since perf r10 (loop240) -- badge --check parse (259),
bundle path redaction (260), archive pattern normalization
(254), data canon (250), document caps/entities (251),
strength lint r9 (262), command visible-stream (256), git
preflight (255), image structure gate (261).

Hotspots found and fixed, output identical (fuzzed old vs new
where feasible during the round):

- Document markdown entities: the inline code-span regex
  (`+)(.+?)\\1 backtracked cubicly on a long backtick run
  with a shorter/no closing run (1600 ticks ~0.2s, 102400
  ticks would run for hours inside the 16MiB text cap).
  _protect_code_spans restates the regex semantics with a
  monotone-feasibility binary search over tick runs; fuzzed
  against the regex on 30k random + structured lines, 0 diffs.
- Document caps: _run_caps/_run_hidden/_run_invisible each
  re-walked the basedOn style chain per run (5000-deep chain
  x 1000 runs: caps alone ~8.9s). Resolved run properties
  and scalar style values are memoized per document with
  path compression, cycle-safe; fuzzed against the chain
  semantics on 3000 random style graphs incl. cycles.
- Archive patterns: fnmatch.translate is quadratic on
  unmatched '[' runs (16k brackets ~40s before any member
  was judged), and every pattern regex-matched every member.
  _archive_glob_matcher respells unmatched brackets as
  '[[]', literal patterns match by equality/prefix, and the
  longest literal run prefilters member scans; fuzzed
  against fnmatchcase on 619 patterns x 218 names.
- Strength lint r9: glob_member_factor's class regexes were
  quadratic on bracket runs (64k '[' ~13s); one linear pass
  each, fuzzed vs the regexes on 20k patterns. Constant-
  derived print judging recursed per AST node and crashed
  RecursionError at ~2000 chained subscripts/literal
  concatenations (ast.parse itself past ~20k); _const_expr
  is iterative and parse recursion scores meaningful.
  Self-printed needle judging re-lexed/re-joined/re-scanned
  the command per needle (2000 args x 50 needles ~9.2s):
  _segments is memoized (bounded, fresh lists out) and
  _self_printed_prepared builds the per-segment scan data
  once; fuzzed vs the old scan on 3000 generated commands.
  Assessment of that shape is now ~0.23s.
- Command visible-stream: ESC[<5000 digits>m crashed int()
  conversion in checks and the MCP copy. Only codes
  0/8/28/38/48/58 are judged, so huge digit runs parse by
  stripped length; leading zeros still conceal.
- Git preflight: the refs walk sorted the whole directory
  before its 4096-name visited cap; heapq.nsmallest examines
  the identical first names.
- Bundle path redaction: repeated paths in prose re-paid
  secret scrub + respelling scans + realpath lstats per
  occurrence, and the spaced-path ancestor walk re-split a
  shrinking copy per segment. One cache per redact_text
  call (display/realpath/plausible), ancestor walk by slash
  positions; masking/output unchanged.
- Data canon: wide dict rows re-sorted the same schema per
  row; the canon-key order is cached per key tuple
  (duplicate canon keys keep the tuple sort tiebreak).

Probed sound (linear, capped): badge --check parse (256KiB
cap, title regex and XML walk linear, deep nesting refused
fast), image structure gate (PNG/WebP/GIF chunk walks linear
in file size), data canon decimal/date shapes, archive glob
matching itself (fnmatch atomic groups), bundle
evidence-map/strength-override validation.

Anchors exact: demo 98, junk 100, templates
91/100/95/91/80/87, raw cap 49.
"""
import fnmatch
import glob
import json
import os
import re
import sys
import time
import zipfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import pytest  # noqa: E402

from showproof import checks, document, mcp, report, strength  # noqa: E402
from showproof.claim import load_claim  # noqa: E402
from showproof.document import _markdown_visible, _protect_code_spans  # noqa: E402
from showproof.scaffold import _canon_value  # noqa: E402
from showproof.strength import proof_strength  # noqa: E402
from showproof.templates import TEMPLATE_NAMES, get_template  # noqa: E402

ROOT = os.path.join(os.path.dirname(__file__), "..")


# ------------------------------------------------------- document --

def test_code_span_protection_matches_regex_semantics():
    old = lambda line: re.sub(  # noqa: E731
        r"(`+)(.+?)\1",
        lambda m: m.group(0).replace("<", "\ue000")
        .replace("&", "\ue002"), line, flags=re.S)
    lines = [
        "plain `code <&>` prose\n",
        "``code ` tick <&>`` tail\n",
        "x ```a`` <&>\n",
        "unclosed `code <&\n",
        "`a` and ``b`` and ```c``` <&\n",
        "p " + "`" * 7 + "mid<&" + "`" * 3 + "tail\n",
        "no ticks <&> at all\n",
        "`<tag attr=\"a&b\">` and &#83;ECRET\n",
    ]
    for line in lines:
        assert _protect_code_spans(line) == old(line), line
    # Entity decoding still skips code, decodes prose.
    out, _ = _markdown_visible(
        "&#83;ECRET and `&#83;ECRET <&>`\n")
    assert "SECRET" in out and "&#83;ECRET <&>" in out


def test_markdown_backtick_run_budget():
    for text in ("x " + "`" * 25600 + "a<& prose\n",
                 "x " + "`" * 25600 + "a" + "`" * 12800 + "<&\n"):
        started = time.time()
        out, _ = _markdown_visible(text)
        assert time.time() - started < 2
        assert len(out) == len(text)


def _deep_styles(depth):
    styles = {None: {"doc_rpr": {}, "default_char": "s0"}}
    for i in range(depth):
        styles[f"s{i}"] = {
            "based_on": f"s{i + 1}" if i + 1 < depth else None,
            "hidden": None, "rpr": {}, "ppr_shd": None}
    return styles


def test_style_chain_resolved_once_per_document():
    import xml.etree.ElementTree as ET
    styles = _deep_styles(3000)
    run = ET.fromstring(
        '<w:r xmlns:w="http://schemas.openxmlformats.org/'
        'wordprocessingml/2006/main"><w:t>x</w:t></w:r>')
    ctx = {"para_rpr": {}, "para_shd": None, "cell_shd": None,
           "bg_unknown": False}
    started = time.time()
    for _ in range(2000):
        assert document._run_caps(run, styles, ctx, {}) is False
        assert document._run_hidden(run, styles, None) is False
        assert document._run_invisible(
            run, styles, ctx, {}, document._WHITE, "x") is False
    assert time.time() - started < 3
    # Memoized: the resolved layer is the same object.
    assert document._resolved_rpr(styles, "s0") is \
        document._resolved_rpr(styles, "s0")


def test_style_cycle_resolution():
    styles = {None: {"doc_rpr": {}},
              "a": {"based_on": "b", "hidden": None,
                    "rpr": {"caps": True}, "ppr_shd": None},
              "b": {"based_on": "a", "hidden": True,
                    "rpr": {"caps": False, "sz": 0},
                    "ppr_shd": "shd"}}
    # Nearest declaration scanning the cycle from each member.
    assert document._resolved_rpr(styles, "a")["caps"] is True
    assert document._resolved_rpr(styles, "b")["caps"] is False
    assert document._resolved_rpr(styles, "a")["sz"] == 0
    assert document._style_hidden(styles, "a") is True
    assert document._style_scalar(styles, "b", "ppr_shd") == "shd"


# -------------------------------------------------------- archive --

def test_archive_glob_matcher_equivalence_and_budget():
    pats = ["*.env", "pkg/*/file?.py", "[a-z]*.py", "[!a]b",
            "[]]x", "[!]]x", "[[a]", "data[1].txt", "[", "[[]",
            "[]", "[!]", "[a-", "[z-a]x", "a/**", "**/*.js",
            "file[0-9].txt", "a[b", "pkg/mod1/file1.py"]
    names = ["x.env", "pkg/mod/file1.py", "a.py", "bb", "]x",
             "ax", "[", "[a", "[]", "data[1].txt", "data1.txt",
             "a/b/c", "x.js", "file5.txt", "ab", "a[b", "",
             "pkg/mod1/file1.py", "pkg/mod1/file1.py/extra"]
    for pat in pats:
        plain, under, run = checks._archive_glob_matcher(pat)
        for name in names:
            assert bool(plain(name)) == \
                fnmatch.fnmatchcase(name, pat), (pat, name)
            assert bool(under(name)) == \
                fnmatch.fnmatchcase(name, pat + "/*"), (pat, name)
            if plain(name) or under(name):
                assert not run or run in name, (pat, name, run)
    started = time.time()
    plain, _under, run = checks._archive_glob_matcher("[" * 64000)
    assert time.time() - started < 2
    assert plain("[" * 64000) and run == "[" * 64000


def test_archive_bracket_pattern_member(tmp_path):
    path = tmp_path / "brackets.zip"
    member = "[" * 500 + ".txt"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr(member, "x")
        archive.writestr("pkg/mod/file.py", "x")
    started = time.time()
    result = checks.run_check(
        {"type": "archive", "path": str(path),
         "contains": [member, "pkg/mod/file.py"],
         "not_contains": ["*.env", "[" * 5000]},
        str(tmp_path))
    assert time.time() - started < 5
    assert result.passed, result.failures


# ------------------------------------------------------- strength --

def test_glob_member_factor_bracket_budget():
    assert strength.glob_member_factor("[a-z][a-z].py") == 0.25
    assert strength.glob_member_factor("dist/checkout*") == 0.5
    assert strength.glob_member_factor("exact/name.py") == 1.0
    assert strength.glob_member_factor("[]") == 1.0
    assert strength.glob_member_factor("[a]") == 0.25
    started = time.time()
    assert strength.glob_member_factor("[" * 64000) == 1.0
    assert strength.glob_member_factor("*" + "[" * 64000) == 0.5
    assert time.time() - started < 2


def test_segments_lexed_once(monkeypatch):
    strength._SEGMENTS_CACHE.clear()
    strength._SEGMENTS_CACHE_CHARS[0] = 0
    calls = []
    real_shlex = strength.shlex.shlex

    def counting_shlex(*args, **kwargs):
        calls.append(1)
        return real_shlex(*args, **kwargs)

    monkeypatch.setattr(strength.shlex, "shlex", counting_shlex)
    command = "pytest -q tests/test_loop271_unique.py && echo done"
    first = strength._segments(command)
    first[0][1].append("POISON")
    second = strength._segments(command)
    assert len(calls) == 1
    # Fresh word lists: mutating one result cannot poison the
    # cached segments.
    assert "POISON" not in second[0][1]
    assert second[0][1][:2] == ["pytest", "-q"]


def test_const_print_deep_chains_do_not_crash():
    f = strength._inline_python_is_print_only
    assert f("print('needle'" + "[::-1]" * 2000 + ")") is True
    assert f("print(" + "+".join(["'a'"] * 2000) + ")") is True
    assert f("print(open('x').read())") is False
    # Past the parser's own recursion: scored, not a crash.
    assert isinstance(
        f("print('needle'" + "[::-1]" * 30000 + ")"), bool)


def test_self_printed_prepared_equivalence_and_budget():
    cases = [
        ({"command": "pytest -q && echo '42 passed'"}, "42 passed"),
        ({"command": "grep -q 'needle text' file.txt"},
         "needle text"),
        ({"command": "awk 'BEGIN{print \"needle text\"}' data"},
         "needle text"),
        ({"command": "python3 -c \"x='needle text'; print(x)\""},
         "needle text"),
        ({"command": "python3 -c \"print('checkout ' + "
                     "'total computed')\""},
         "checkout total computed"),
        ({"command": "./app --label 'needle text'"}, "needle text"),
        ({"command": "./app", "env": {"LABEL": "needle text"}},
         "needle text"),
        ({"command": "bash -c \"echo 'needle text'\""},
         "needle text"),
    ]
    for check, needle in cases:
        prepared = strength._self_printed_prepared(check)
        assert strength.self_printed_needle(
            check, needle, prepared) is True, check
        assert strength.self_printed_needle(
            check, "absent needle xyz", prepared) is False
    command = "python3 app.py " + " ".join(
        f"--flag{i}=value{i}" for i in range(2000))
    check = {"type": "command", "command": command,
             "stdout_contains": [
                 f"specific needle number {i} xyz"
                 for i in range(50)]}
    started = time.time()
    assessed = strength.command_assessment(check)
    assert time.time() - started < 4
    assert assessed["points"] == 20
    assert assessed["self_printed"] == []


# -------------------------------------------------------- command --

def test_visible_stream_huge_sgr_digits():
    for visible in (checks._visible_stream_text,
                    mcp._visible_stream_text):
        out = visible("\x1b[" + "9" * 5000 + "mhello")
        assert out.endswith("hello")
        # Leading zeros still conceal; palette colour is not
        # conceal; reset reveals.
        assert visible("\x1b[" + "0" * 5000
                       + "8msecret\x1b[28mshown") \
            .endswith("shown")
        assert "secret" not in visible(
            "\x1b[8msecret\x1b[0mshown")
        assert "shown" in visible("\x1b[38;5;8mshown")


# ------------------------------------------------------------ git --

def test_git_refs_walk_examines_capped_prefix(tmp_path,
                                               monkeypatch):
    refs = tmp_path / "refs" / "heads"
    refs.mkdir(parents=True)
    for i in range(5000):
        (refs / f"r{i:05d}").write_text("x")
    os.mkfifo(refs / "zzzz")
    calls = []
    real_nsmallest = checks.heapq.nsmallest

    def counting_nsmallest(k, iterable):
        calls.append(k)
        return real_nsmallest(k, iterable)

    monkeypatch.setattr(checks.heapq, "nsmallest",
                        counting_nsmallest)
    # The FIFO sorts past the 4096 visited cap: not examined,
    # exactly the old bounded-walk verdict, without sorting
    # all 5001 names to learn it.
    assert checks._git_dir_problem(
        str(tmp_path), str(tmp_path)) is None
    assert calls and max(calls) <= 4097
    os.mkfifo(refs / "aaaa")
    assert checks._git_dir_problem(
        str(tmp_path), str(tmp_path)) == "refs/heads/aaaa"


# --------------------------------------------------------- bundle --

def test_redact_repeated_path_judged_once(monkeypatch):
    calls = []
    real_display = report._display_path

    def counting_display(path, cwd=None, *, directory=False,
                         _cache=None):
        calls.append(path)
        return real_display(path, cwd, directory=directory,
                            _cache=_cache)

    monkeypatch.setattr(report, "_display_path", counting_display)
    out = report.redact_text(
        "/home/alice/project/x.txt and " * 200)
    assert out == "x.txt and " * 200
    assert calls == ["/home/alice/project/x.txt"]


def test_redact_spaced_candidate_judged_once(monkeypatch):
    calls = []
    real_plausible = report._spaced_candidate_plausible

    def counting_plausible(candidate):
        calls.append(candidate)
        return real_plausible(candidate)

    monkeypatch.setattr(report, "_spaced_candidate_plausible",
                        counting_plausible)
    out = report.redact_text("see /tmp/x and /tmp/y " * 100)
    assert out == "see x and y " * 100
    # Distinct candidates only, not one walk per occurrence.
    assert len(calls) == len(set(calls)) < 20


def test_redact_output_samples_unchanged():
    samples = {
        "/home/alice/secret/x.txt and "
        "</home/alice/secret/x.txt>":
            "x.txt and <x.txt>",
        "docs/../README.md and a/../../sibling/x.txt":
            "docs/../README.md and x.txt",
        "ratio=/1/2 https://host.example/a/b":
            "ratio=/1/2 https://host.example/a/b",
        "path=/home/alice/secret/x.txt": "path=x.txt",
    }
    for text, expected in samples.items():
        assert report.redact_text(text) == expected, text


# ----------------------------------------------------------- data --

def test_canon_wide_row_order_cached():
    keys = [f"col{i:05d}" for i in range(2000)]
    row = {key: "1" for key in reversed(keys)}
    first = _canon_value(row)
    assert tuple(row.keys()) in \
        __import__("showproof.scaffold", fromlist=["x"]) \
        ._canon_namespace["_canon_order_cache"]
    assert _canon_value(dict(row)) == first
    # Duplicate canon keys keep value-tiebreak canonical form:
    # insertion order does not mint a distinct row.
    dup_a = {f"K{i}": i for i in range(40)}
    dup_a.update({"A": 1, "a": 2})
    dup_b = dict(reversed(list(dup_a.items())))
    assert _canon_value(dup_a) == _canon_value(dup_b)


# --------------------------------------------------------- anchors --

def test_anchors():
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


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
