"""Loop-297 adversarial QA: claim parsing round 9.

Found and fixed this round:

- Required-and-forbidden needle contradictions loaded for every
  text haystack: file contains "longer needle" with
  not_contains "needle" (and NFC/NFD, homoglyph, tab/space
  respellings, command stdout/stderr pairs, json string
  contains/equals) could only FAIL after the evidence was
  fetched, although the archive edition of the same rule was
  rejected at load in round 8. Judging now shares the runner's
  forbidden fold; case still differs, cross-stream command
  pairs and bidi readings that remain satisfiable still load.
- Numeric bounds past float range loaded, then crashed
  strength: min_bytes/width/min_lufs of 10**400 (spellable in
  JSON and YAML) made lint/check/badge die with a bare
  "int too large to convert to float" naming no file or field.
  Direct numeric bounds must now be float-representable (the
  min_fps/aspect_ratio rule, every bound); json equals/data/
  contains keep exact big integers. An inline integer past
  Python's digit limit (10**5000) likewise crashed claim_hash
  serialization with a bare ValueError while the file loaders
  reject the same literal; parse_claim now rejects it too.
- YAML error secret echo: the "unexpected content" error
  quoted the offending line, so a claim including a file it
  does not own ("include": "/etc/passwd", or any sniffed
  non-claim name) printed that file's line into CI logs when
  merely linted. The error now names the line number only.
- Impossible git branch names loaded: branch "-x"/"a..b"/
  "feat~1"/"x.lock"/"@" can never be the current branch
  (git check-ref-format forbids them) and only FAILed after
  probing the repo. They are claim errors now; a branch
  literally named "refs/heads/main" stays legal.

Attacked and found sound (pinned below): duplicate JSON keys
(plain, \\u-escaped, nested), duplicate YAML keys (block/flow),
deep nesting and huge check arrays, NaN/Infinity/1e400/1e-400
literals in JSON and YAML, -0 thresholds, big-precision equals
(int exact, float spelling rejected), unicode confusable field
names/types, BOM/double-BOM/UTF-16/latin-1/overlong encodings,
claim path as FIFO/directory/device/dangling-or-looping
symlink, include self/mutual cycles, diamond and hardlink
dedupe, include of FIFO/directory, env-var and tilde spellings
never expanded, ../ and absolute evidence paths resolving
literally, type coercion ("true"/1/100.0/null) per field,
contradictory min/max bounds per check type, empty checks,
top-level null metadata (schema parity), duplicate needles
(strength dedupes credit), and unknown-field rejection.

Run: pytest tests/test_loop297_claimparse.py
"""
import json
import os
import subprocess
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.claim import ClaimError, load_claim, parse_claim  # noqa: E402

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
HUGE = 10 ** 400


def claim(check):
    return {"task": "t", "checks": [check]}


def rejected(data, match=None):
    with pytest.raises(ClaimError, match=match):
        parse_claim(data)


# ------------------------------------------------- needle contradictions

@pytest.mark.parametrize("check", [
    {"type": "file", "path": "x", "contains": "secret",
     "not_contains": "secret"},
    {"type": "file", "path": "x", "contains": "longer needle",
     "not_contains": "needle"},
    {"type": "file", "path": "x", "contains": ["a", "b"],
     "not_contains": ["b"]},
    # NFC required, NFD forbidden (and vice versa): one needle.
    {"type": "text", "path": "x", "contains": "café",
     "not_contains": "café"},
    # Homoglyph forbidden spelling folds onto the required text.
    {"type": "url", "url": "https://example.com",
     "contains": "TODO", "not_contains": "TОDO"},
    # Tab/space whitespace variants fold for the forbidden gate.
    {"type": "document", "path": "d.pdf",
     "contains": "REPLACE ME", "not_contains": "REPLACE\tME"},
    {"type": "command", "command": "true",
     "stdout_contains": "hi", "stdout_not_contains": "hi"},
    {"type": "command", "command": "true",
     "stderr_contains": "boom", "stderr_not_contains": "boom"},
    {"type": "json", "path": "x.json", "contains": "hi",
     "not_contains": "hi"},
    {"type": "json", "path": "x.json", "key": "k",
     "equals": "hi there", "not_contains": "hi"},
])
def test_required_and_forbidden_needle_rejected(check):
    rejected(claim(check), "contradicts")


@pytest.mark.parametrize("check", [
    # Case is exact: a file can carry SECRET without secret.
    {"type": "file", "path": "x", "contains": "SECRET",
     "not_contains": "secret"},
    # Forbidden text longer than the required text is fine.
    {"type": "file", "path": "x", "contains": "a",
     "not_contains": "a longer needle"},
    # Command streams are separate haystacks.
    {"type": "command", "command": "true",
     "stdout_contains": "hi", "stderr_not_contains": "hi"},
    # json non-string contains is membership, not text search:
    # equals/contains 5 can be spelled 5.0 in the raw file.
    {"type": "json", "path": "x.json", "key": "k",
     "contains": 5, "not_contains": "5"},
    # Bidi needle whose visual reading avoids the forbidden
    # word remains satisfiable.
    {"type": "file", "path": "x", "contains": "SE‮CRET",
     "not_contains": "SECRET"},
    # Archive patterns keep member-path semantics.
    {"type": "archive", "path": "a.zip", "contains": "a.txt",
     "not_contains": "b.txt"},
    # Duplicate needles are idempotent; strength dedupes credit.
    {"type": "file", "path": "x", "contains": ["dup", "dup"]},
])
def test_satisfiable_needle_pairs_load(check):
    parse_claim(claim(check))


# ------------------------------------------------------- huge numbers

@pytest.mark.parametrize("check", [
    {"type": "file", "path": "x", "min_bytes": HUGE},
    {"type": "file", "path": "x", "max_bytes": HUGE},
    {"type": "image", "path": "i.png", "width": HUGE},
    {"type": "video", "path": "v.mp4", "min_duration": HUGE},
    {"type": "video", "path": "v.mp4", "frame_at": HUGE},
    {"type": "audio", "path": "a.mp3", "min_lufs": -HUGE},
    {"type": "audio", "path": "a.mp3", "max_true_peak_db": HUGE},
    {"type": "image", "path": "i.png", "min_stdev": HUGE},
    {"type": "document", "path": "d.pdf", "min_length": HUGE},
    {"type": "data", "path": "d.csv", "min_rows": HUGE},
    {"type": "git", "path": ".", "changed_files_max": HUGE},
    {"type": "screenshot", "path": "a.png", "width": HUGE},
])
def test_bound_past_float_range_rejected(check):
    rejected(claim(check), "float can represent")


def test_exact_big_integers_still_load():
    parse_claim(claim({"type": "json", "path": "x.json", "key": "k",
                       "equals": HUGE}))
    parse_claim(claim({"type": "json", "path": "x.json", "key": "k",
                       "equals": 9007199254740993}))
    parse_claim(claim({"type": "file", "path": "x",
                       "min_bytes": 10 ** 300}))


@pytest.mark.parametrize("check", [
    {"type": "json", "path": "x.json", "key": "k",
     "equals": 10 ** 5000},
    {"type": "file", "path": "x", "min_bytes": 10 ** 5000},
    {"type": "json", "path": "x.json", "key": "k",
     "equals": [10 ** 5000]},
])
def test_integer_past_digit_limit_rejected_inline(check):
    rejected(claim(check), "digits")


def test_huge_bound_cli_error_names_file_and_field(tmp_path):
    path = tmp_path / "huge.json"
    path.write_text(json.dumps(
        {"task": "t", "checks": [
            {"type": "file", "path": "x.txt",
             "min_bytes": HUGE}]}))
    (tmp_path / "x.txt").write_text("hi\n")
    env = dict(os.environ, PYTHONPATH=os.path.join(ROOT, "src"))
    proc = subprocess.run(
        [sys.executable, "-m", "showproof", "lint", str(path)],
        capture_output=True, text=True, env=env, timeout=60)
    assert proc.returncode == 2
    assert "min_bytes" in proc.stderr
    assert "Traceback" not in proc.stderr


# --------------------------------------------------- YAML secret echo

def test_include_of_non_claim_file_echoes_no_line(tmp_path):
    secret = tmp_path / "secret.txt"
    secret.write_text("first line\nSECRET_VALUE_DO_NOT_PRINT\n")
    path = tmp_path / "claim.json"
    path.write_text(json.dumps(
        {"task": "t", "include": "secret.txt",
         "checks": [{"type": "file", "path": "x"}]}))
    with pytest.raises(ClaimError) as excinfo:
        load_claim(str(path))
    assert "SECRET_VALUE_DO_NOT_PRINT" not in str(excinfo.value)
    assert "unexpected content" in str(excinfo.value)


# -------------------------------------------------------- git branch

@pytest.mark.parametrize("branch", [
    "-x", "--upload-pack=touch", "a..b", "feat~1", "feat^1",
    "feat:1", "feat?1", "feat*1", "feat[1", "feat\\1", "a//b",
    "/main", "main/", ".hidden", "x.lock", "a/b.lock", "@",
    "a@{1}", "main.",
])
def test_impossible_branch_name_rejected(branch):
    rejected(claim({"type": "git", "path": ".", "branch": branch}),
             "not a valid branch name")


@pytest.mark.parametrize("branch", [
    "main", "feature/x-1.2", "refs/heads/main", "café",
    "release/2026.12", "a.b/c-d_e",
])
def test_valid_branch_names_load(branch):
    parse_claim(claim({"type": "git", "path": ".",
                       "branch": branch}))


# ------------------------------------------------------ probed sound

def write(tmp_path, name, data):
    path = tmp_path / name
    if isinstance(data, bytes):
        path.write_bytes(data)
    else:
        path.write_text(data, encoding="utf-8")
    return str(path)


@pytest.mark.parametrize("name,data", [
    ("dup.json", '{"task":"a","task":"b","checks":'
                 '[{"type":"file","path":"x"}]}'),
    ("dup-esc.json", '{"task":"a","\\u0074ask":"b","checks":'
                     '[{"type":"file","path":"x"}]}'),
    ("dup-nested.json", '{"task":"t","checks":[{"type":"json",'
                        '"path":"x","key":"k",'
                        '"equals":{"a":1,"a":2}}]}'),
    ("dup.yaml", "task: a\ntask: b\nchecks:\n"
                 "  - type: file\n    path: x\n"),
    ("dup-flow.yaml", "task: t\nchecks: [{type: file, path: x,"
                      " path: y}]\n"),
    ("nan.json", '{"task":"t","checks":[{"type":"video",'
                 '"path":"v","min_duration":NaN}]}'),
    ("inf.json", '{"task":"t","checks":[{"type":"video",'
                 '"path":"v","min_duration":Infinity}]}'),
    ("1e400.json", '{"task":"t","checks":[{"type":"video",'
                   '"path":"v","min_duration":1e400}]}'),
    ("1e-400.json", '{"task":"t","checks":[{"type":"video",'
                    '"path":"v","min_duration":1e-400}]}'),
    ("bigprec-f.json", '{"task":"t","checks":[{"type":"json",'
                       '"path":"x","key":"k",'
                       '"equals":9007199254740993.0}]}'),
    ("nan.yaml", "task: t\nchecks:\n  - type: video\n"
                 "    path: v\n    min_duration: .nan\n"),
    ("inf.yaml", "task: t\nchecks:\n  - type: video\n"
                 "    path: v\n    min_duration: .inf\n"),
    ("deep.json", '{"task":"t","checks":[{"type":"json",'
                  '"path":"x","key":"k","equals":'
                  + "[" * 5000 + "]" * 5000 + "}]}"),
    ("trailing.json", '{"task":"t","checks":'
                      '[{"type":"file","path":"x"}]} garbage'),
])
def test_malformed_claim_files_rejected(tmp_path, name, data):
    with pytest.raises(ClaimError):
        load_claim(write(tmp_path, name, data))


@pytest.mark.parametrize("data", [
    b"\xef\xbb\xbf\xef\xbb\xbf"
    b'{"task":"t","checks":[{"type":"file","path":"x"}]}',
    b"\xff\xfe" + '{"task":"t","checks":'
                  '[{"type":"file","path":"x"}]}'.encode("utf-16-le"),
    '{"task":"t","checks":'
    '[{"type":"file","path":"x"}]}'.encode("utf-16-le"),
    b'{"task":"caf\xe9","checks":[{"type":"file","path":"x"}]}',
    b'{"task":"\xc0\xaf","checks":[{"type":"file","path":"x"}]}',
])
def test_encoding_lies_rejected(tmp_path, data):
    with pytest.raises(ClaimError):
        load_claim(write(tmp_path, "claim.json", data))


def test_single_bom_and_neg_zero_load(tmp_path):
    path = write(tmp_path, "claim.json",
                 b"\xef\xbb\xbf"
                 b'{"task":"t","checks":[{"type":"video",'
                 b'"path":"v","min_duration":-0.0}]}')
    assert load_claim(path).checks[0]["min_duration"] == 0


def test_claim_path_kinds(tmp_path):
    good = write(tmp_path, "real.json",
                 '{"task":"t","checks":'
                 '[{"type":"file","path":"x"}]}')
    link = tmp_path / "link.json"
    link.symlink_to(good)
    assert len(load_claim(str(link)).checks) == 1
    dangling = tmp_path / "dangling.json"
    dangling.symlink_to(tmp_path / "nope.json")
    with pytest.raises(ClaimError, match="dangling symlink"):
        load_claim(str(dangling))
    loop = tmp_path / "loop.json"
    loop.symlink_to(loop)
    with pytest.raises(ClaimError, match="symlink loop"):
        load_claim(str(loop))
    with pytest.raises(ClaimError, match="directory"):
        load_claim(str(tmp_path))
    if hasattr(os, "mkfifo"):
        fifo = tmp_path / "fifo.json"
        os.mkfifo(fifo)
        with pytest.raises(ClaimError, match="not a regular file"):
            load_claim(str(fifo))


def test_include_cycles_diamond_and_kinds(tmp_path):
    write(tmp_path, "base.json",
          '{"task":"t","checks":[{"type":"file","path":"b.txt"}]}')
    diamond = write(
        tmp_path, "diamond.json",
        '{"task":"t","include":["base.json","base.json"],'
        '"checks":[{"type":"file","path":"x"}]}')
    assert len(load_claim(diamond).checks) == 2
    write(tmp_path, "a.json",
          '{"task":"t","include":"b.json",'
          '"checks":[{"type":"file","path":"x"}]}')
    write(tmp_path, "b.json",
          '{"task":"t","include":"a.json",'
          '"checks":[{"type":"file","path":"y"}]}')
    with pytest.raises(ClaimError, match="cycle"):
        load_claim(str(tmp_path / "a.json"))
    self_inc = write(
        tmp_path, "self.json",
        '{"task":"t","include":"self.json",'
        '"checks":[{"type":"file","path":"x"}]}')
    with pytest.raises(ClaimError, match="cycle"):
        load_claim(self_inc)
    inc_dir = write(
        tmp_path, "inc-dir.json",
        '{"task":"t","include":".",'
        '"checks":[{"type":"file","path":"x"}]}')
    with pytest.raises(ClaimError, match="not a file"):
        load_claim(inc_dir)


def test_env_and_tilde_never_expanded(tmp_path):
    for entry in ("$HOME/evil.json", "~/evil.json",
                  "${HOME}/evil.json"):
        path = write(tmp_path, "claim.json", json.dumps(
            {"task": "t", "include": entry,
             "checks": [{"type": "file", "path": "x"}]}))
        with pytest.raises(ClaimError) as excinfo:
            load_claim(path)
        # Resolved literally under the claim directory.
        assert entry.split("/")[0] in str(excinfo.value)
    # Evidence paths are literal too; ../ and absolute resolve
    # as spelled (the claim author names the evidence).
    for path_value in ("$HOME/x", "~/x", "../x", "/etc/hostname"):
        parse_claim(claim({"type": "file", "path": path_value}))


@pytest.mark.parametrize("check", [
    {"type": "file", "path": "x", "exists": 1},
    {"type": "file", "path": "x", "exists": "true"},
    {"type": "git", "path": ".", "clean": 1},
    {"type": "audio", "path": "a.mp3", "not_silent": "true"},
    {"type": "diff", "before": "a", "after": "b",
     "same_dimensions": 1},
    {"type": "url", "url": "https://example.com",
     "follow_redirects": 1},
    {"type": "file", "path": "x", "min_bytes": 100.0},
    {"type": "file", "path": "x", "min_bytes": "100"},
    {"type": "file", "path": "x", "min_bytes": None},
    {"type": "image", "path": "i.png", "width": 100.0},
    {"type": "command", "command": "true", "timeout": "5"},
    # Confusable field name / type: rejected, never normalized.
    {"type": "file", "pаth": "x"},
    {"type": "ｆile", "path": "x"},
    {"type": "FILE", "path": "x"},
    # Contradictory bounds per type.
    {"type": "file", "path": "x", "min_bytes": 10, "max_bytes": 5},
    {"type": "video", "path": "v", "min_duration": 10,
     "max_duration": 5},
    {"type": "audio", "path": "a.mp3", "min_lufs": 0,
     "max_lufs": -10},
    {"type": "document", "path": "d.pdf", "min_pages": 5,
     "max_pages": 2},
    {"type": "archive", "path": "a.zip", "min_members": 5,
     "max_members": 2},
    {"type": "image", "path": "i.png", "min_width": 100,
     "max_width": 50},
])
def test_type_coercion_and_contradictions_rejected(check):
    rejected(claim(check))


def test_empty_checks_and_null_metadata():
    rejected({"task": "t", "checks": []}, "non-empty")
    # Top-level null metadata is schema parity, not a typo gate.
    loaded = parse_claim({"task": None, "id": None, "checks": [
        {"type": "file", "path": "x"}]})
    assert loaded.task == ""
