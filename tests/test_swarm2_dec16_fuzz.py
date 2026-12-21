"""Fuzz round 2 regressions (swarm2/dec16-3).

Thousands of mutated/malformed claims were fuzzed through
parse_claim, load_claim, run_check and cli.main. The parser and
CLI were already clean (ClaimError / exit 2, no tracebacks, no
hangs). The one crash class found: run_check called directly
(bypassing parse_claim) with a NUL-byte or lone-surrogate path
raised ValueError/UnicodeEncodeError from the evidence-identity
snapshot, which sits outside the runner's exception guard.
A crashed check must FAIL, not raise.
"""
import json

import pytest

from showproof import cli
from showproof.checks import run_check
from showproof.claim import ClaimError, load_claim, parse_claim

FILE_TYPES = ["file", "image", "video", "video-score", "audio",
              "document", "data", "text", "json", "archive"]


@pytest.mark.parametrize("ctype", FILE_TYPES)
@pytest.mark.parametrize("bad_path", ["a\x00b", "\x00", "\ud800x"])
def test_run_check_bad_path_fails_not_raises(ctype, bad_path, tmp_path):
    check = {"type": ctype, "path": bad_path}
    if ctype == "video-score":
        check["min_score"] = 50
    result = run_check(check, base_dir=str(tmp_path))
    assert result.passed is False
    assert result.failures


@pytest.mark.parametrize("bad_path", ["a\x00b", "\ud800x"])
def test_parse_claim_rejects_bad_path_cleanly(bad_path):
    with pytest.raises(ClaimError):
        parse_claim({"task": "t",
                     "checks": [{"type": "file", "path": bad_path}]})


def test_duplicate_keys_rejected(tmp_path):
    p = tmp_path / "dup.json"
    p.write_text('{"task":"t","task":"u","checks":'
                 '[{"type":"file","path":"x"}]}')
    with pytest.raises(ClaimError):
        load_claim(str(p))


def test_circular_include_rejected(tmp_path):
    (tmp_path / "a.json").write_text(json.dumps(
        {"task": "t", "include": ["b.json"],
         "checks": [{"type": "file", "path": "x"}]}))
    (tmp_path / "b.json").write_text(json.dumps(
        {"task": "t", "include": ["a.json"],
         "checks": [{"type": "file", "path": "y"}]}))
    with pytest.raises(ClaimError):
        load_claim(str(tmp_path / "a.json"))


def test_deep_include_chain_rejected_not_hung(tmp_path):
    for i in range(100):
        inc = [f"chain{i + 1}.json"] if i < 99 else []
        (tmp_path / f"chain{i}.json").write_text(json.dumps(
            {"task": "t", "include": inc,
             "checks": [{"type": "file", "path": "x"}]}))
    with pytest.raises(ClaimError):
        load_claim(str(tmp_path / "chain0.json"))


@pytest.mark.parametrize("text", [
    "", "{", "null", "123", '{"task":"t","checks":[{"type":"file",'
    '"path":"a\\u0000b"}]}',
    '{"task":"t","checks":[{"type":"command","command":"true",'
    '"timeout":NaN}]}',
    '{"task":"t","checks":[{"type":"command","command":"true",'
    '"timeout":1e999}]}',
    "task: &a [*a]\nchecks: []\n",
    "task: t\nchecks: !!python/object/apply:os.system ['id']\n",
])
def test_malformed_claim_files_clean_error(text, tmp_path):
    p = tmp_path / "bad.json"
    p.write_text(text)
    with pytest.raises(ClaimError):
        load_claim(str(p))


@pytest.mark.parametrize("argv", [
    ["check"], ["check", "\x00"], ["bogus-command"],
    ["check", "x.json", "--jobs", "0"],
    ["check", "x.json", "--jobs", "999999999999999999999"],
    ["check", "x.json", "--min-strength", "nan"],
    ["check", "x.json", "--min-strength", "1e999"],
    ["init", "--template", "bogus"],
])
def test_cli_bad_argv_exit_2(argv):
    try:
        assert cli.main(argv) == 2
    except SystemExit as exc:  # argparse usage errors
        assert exc.code == 2
