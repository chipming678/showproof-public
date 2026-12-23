"""Loop-187: init/scaffold round 6.

Proven before fixing:

- JSON keys containing a dot or backslash ("a.b", "a\\.b") were
  pinned verbatim as json-check dot-paths, addressing a nested
  path that does not exist: the scaffolded claim FAILed on its
  own artifact (equals, exists, and nested pins alike).
- Gut-and-pad PASSes: a 53-key JSON object reduced to its 3
  pinned keys plus whitespace padding, a 200-item list reduced
  to [0] plus padding, an archive whose members were emptied
  with the file size padded back by a zip comment, and a
  50-row dataset replaced by 50 copies of row 1 all PASSed
  their scaffolded claims. Recounts now floor JSON structure
  nodes, archive total/pinned-member bytes, and distinct rows.
- Magic-byte laundering: a blank PNG, silent WAV, secret-
  carrying zip, or garbage %PDF renamed .bin/.dat scaffolded a
  size-only PASS because dispatch is by extension and the
  quality gates never ran. Known formats are now refused by
  content with the rename named; single-file compression
  (gzip/bzip2/xz/zstd/7z/rar by content) is refused like .7z.
- Trivial needles ("aaaaaaaaaaaa bbbbbbbbbbbb", tiled units,
  rules of dashes) were pinned as distinctive lines, a generic
  text artifact with only long/short/trivial lines scaffolded
  size-only, and .html got no needle at all. Needles now skip
  trivial lines, pin a verbatim window of a long line, use
  HTML text nodes, and generic text with nothing distinctive
  to pin is refused like a blank document.

Pinned sound: template filled anchors 91/100/95/91/80/87 with
raw cap 49, YAML/JSON scaffold parity, init overwrite/--force/
directory refusal, scaffold freshness (old and future mtimes
FAIL), include composition over a scaffolded claim, secret
lines never pinned as needles.

Run: pytest tests/test_loop187_init.py
"""
import io
import json
import os
import re
import sys
import tarfile
import time
import zipfile

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.checks import run_checks
from showproof.claim import load_claim, parse_claim
from showproof.cli import main as cli_main
from showproof.scaffold import ScaffoldError, scaffold_from_artifact
from showproof.strength import proof_strength
from showproof.templates import TEMPLATE_NAMES, get_template

ANCHORS = {"code": 79, "video": 100, "web": 98, "api": 79,
           "document": 85, "data": 89}


def _scaffold(tmp_path, name, task="Did the claimed work"):
    return scaffold_from_artifact(
        str(tmp_path / name), claim_path=str(tmp_path / "c.json"),
        task=task)


def _passed(claim_dict, base_dir):
    claim = parse_claim(claim_dict)
    claim.base_dir = str(base_dir)
    return all(r.passed for r in run_checks(claim))


def _only_secret_scan_fails(claim_dict, base_dir):
    # Silent secret scan: the artifact itself carries a
    # credential, so the run FAILs on that result alone --
    # every scaffolded check still passes, and the secret is
    # never pinned into the claim (asserted by callers).
    claim = parse_claim(claim_dict)
    claim.base_dir = str(base_dir)
    results = run_checks(claim)
    failed = [r for r in results if not r.passed]
    return len(failed) == 1 and failed[0].type == "secret-scan"


# ------------------------------------------------------------ json keys --

@pytest.mark.parametrize("obj", [
    {"a.b": 1, "title": "Widget report", "count": 3},
    {"a\\.b": 1, "x": 2},
    {"a\\": 1, "x": 2},
    {"a.b": {"deep": [1, 2]}, "c.d": [1]},
    {"cfg.x": {"y.z": 5}},
    {"": "hello world value", "x": 1},
])
def test_json_dot_backslash_keys_pass_own_artifact(tmp_path, obj):
    (tmp_path / "k.json").write_text(json.dumps(obj))
    claim = _scaffold(tmp_path, "k.json")
    assert _passed(claim, tmp_path), claim["checks"]


def test_json_gut_and_whitespace_pad_fails(tmp_path):
    path = tmp_path / "big.json"
    obj = {"status": "ok", "title": "Widget", "count": 42,
           **{f"k{i}": i for i in range(50)},
           "nested": {f"n{i}": i for i in range(20)}}
    path.write_text(json.dumps(obj, indent=2))
    claim = _scaffold(tmp_path, "big.json")
    assert _passed(claim, tmp_path)
    size = path.stat().st_size
    gutted = json.dumps({"status": "ok", "title": "Widget",
                         "count": 42, "nested": {}})
    path.write_text(gutted + " " * (size - len(gutted)))
    assert not _passed(claim, tmp_path)
    # Growth still passes: structure floor, not an exact pin.
    obj["extra"] = {"more": [1, 2, 3]}
    path.write_text(json.dumps(obj))
    assert _passed(claim, tmp_path)


def test_json_list_gut_and_pad_fails(tmp_path):
    path = tmp_path / "list.json"
    path.write_text(json.dumps(list(range(200))))
    claim = _scaffold(tmp_path, "list.json")
    assert _passed(claim, tmp_path)
    size = path.stat().st_size
    path.write_text("[0]" + " " * (size - 3))
    assert not _passed(claim, tmp_path)


# ------------------------------------------------------------- archives --

def test_archive_gut_and_comment_pad_fails(tmp_path):
    path = tmp_path / "pkg.zip"
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("README.md", "# Real package\n" + "line\n" * 50)
        z.writestr("main.py", "print('hi')\n" + "x=1\n" * 100)
        z.writestr("data.txt", "y" * 5000)
    claim = _scaffold(tmp_path, "pkg.zip")
    assert _passed(claim, tmp_path)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_STORED) as z:
        z.writestr("README.md", "x")
        z.writestr("main.py", "x")
        z.writestr("data.txt", "x")
        z.comment = b"P" * 60000
    assert not _passed(claim, tmp_path)


def test_archive_gut_and_junk_member_pad_fails(tmp_path):
    path = tmp_path / "pkg.tar"
    members = [("README.md", b"# hi\n" + b"content\n" * 100),
               ("main.py", b"x=1\n" * 200)]
    with tarfile.open(path, "w") as tar:
        for name, data in members:
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    claim = _scaffold(tmp_path, "pkg.tar")
    assert _passed(claim, tmp_path)
    # Pinned members emptied; a junk member restores total bytes
    # and file size (inside the member/byte ceilings).
    with tarfile.open(path, "w") as tar:
        for name, data in [("README.md", b"x"), ("main.py", b"x"),
                           ("pad.bin", b"P" * 2400)]:
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    assert not _passed(claim, tmp_path)


# ----------------------------------------------------------------- data --

@pytest.mark.parametrize("name,good,bad", [
    ("d.csv",
     "id,name,score\n" + "\n".join(
         f"{i},item{i},{i * 2}" for i in range(50)) + "\n",
     "id,name,score\n" + "\n".join("1,item1,2" for _ in range(50))
     + "\n"),
    ("d.jsonl",
     "\n".join(json.dumps({"id": i, "v": f"v{i}"})
               for i in range(30)),
     "\n".join(json.dumps({"id": 1, "v": "v1"}) for _ in range(30))),
    ("d.json",
     json.dumps([{"id": i, "v": f"v{i}"} for i in range(30)]),
     json.dumps([{"id": 1, "v": "v1"}] * 30)),
])
def test_data_duplicate_row_gut_fails(tmp_path, name, good, bad):
    path = tmp_path / name
    path.write_text(good)
    claim = _scaffold(tmp_path, name)
    assert _passed(claim, tmp_path)
    path.write_text(bad)
    assert not _passed(claim, tmp_path)


def test_data_legit_duplicate_dataset_still_passes(tmp_path):
    # A dataset that really is mostly duplicates scaffolds with
    # its own (low) distinct floor, not an absolute one.
    path = tmp_path / "d.csv"
    path.write_text("id,name\n" + "\n".join(
        "1,item1" for _ in range(50)) + "\n")
    claim = _scaffold(tmp_path, "d.csv")
    assert _passed(claim, tmp_path)


# ------------------------------------------------------- magic laundering --

@pytest.mark.parametrize("name,blob,word", [
    ("blank.bin", b"\x89PNG\r\n\x1a\n" + b"\x00" * 500, "PNG"),
    ("silent.bin", b"RIFF\x00\x00\x00\x00WAVE" + b"\x00" * 500,
     "WAV"),
    ("secret.dat", b"PK\x03\x04" + b"\x00" * 500, "zip"),
    ("fake.bin", b"%PDF-1.4\n" + b"garbage " * 100, "PDF"),
    ("vid.bin", b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 500, "MP4"),
    ("pic.bin", b"\xff\xd8\xff\xe0" + b"\x00" * 500, "JPEG"),
    ("song.bin", b"ID3" + b"\x00" * 500, "MP3"),
    ("data.gz", b"\x1f\x8b\x08\x00" + b"\x00" * 500, "gzip"),
    ("data.bin", b"\xfd7zXZ\x00" + b"\x00" * 500, "xz"),
])
def test_known_format_renamed_generic_refused(tmp_path, name, blob,
                                               word):
    (tmp_path / name).write_bytes(blob)
    with pytest.raises(ScaffoldError, match=word):
        _scaffold(tmp_path, name)


def test_unknown_binary_still_scaffolds_size_only(tmp_path):
    # No check type proves SQLite/ELF/wasm content; size is the
    # honest scaffold and its strength stays moderate, not strong.
    (tmp_path / "db.bin").write_bytes(
        b"SQLite format 3\x00" + bytes(range(256)) * 20)
    claim = _scaffold(tmp_path, "db.bin")
    assert _passed(claim, tmp_path)
    assert proof_strength(claim)["score"] < 80


# --------------------------------------------------------------- needles --

def test_trivial_needles_not_pinned(tmp_path):
    (tmp_path / "t.md").write_text(
        "# Introduction\n\n"
        + "aaaaaaaaaaaa bbbbbbbbbbbb\n" * 10
        + "The the the the the the the.\n" * 10
        + "123456789012 123456789012 123456789012.\n" * 10
        + "The measured results improved every quarter.\n" * 10)
    claim = _scaffold(tmp_path, "t.md")
    needles = claim["checks"][0]["contains"]
    assert "The measured results improved every quarter." in needles
    assert not any("aaaa" in n or n.startswith("The the")
                   or n.startswith("1234") for n in needles)
    assert _passed(claim, tmp_path)


def test_trivial_only_document_refused(tmp_path):
    (tmp_path / "t.md").write_text(
        "# Aaaaaaaaaaaa\n\n" + "bbbbbbbbbbbb cccccccccccc\n" * 30)
    with pytest.raises(ScaffoldError):
        _scaffold(tmp_path, "t.md")


def test_long_line_window_needle(tmp_path):
    paragraph = ("The quarterly widget migration finished ahead "
                 "of schedule and every customer moved over. " * 10)
    (tmp_path / "one.md").write_text("# Report\n\n" + paragraph)
    claim = _scaffold(tmp_path, "one.md")
    assert _passed(claim, tmp_path)
    assert any(len(n) > 50 for n in claim["checks"][0]["contains"])


def test_generic_html_gets_text_needle(tmp_path):
    path = tmp_path / "page.html"
    path.write_text(
        "<html><body><h1>Distinctive Page Title</h1><p>"
        + "Real paragraph content about the launch. " * 30
        + "</p></body></html>")
    claim = _scaffold(tmp_path, "page.html")
    assert any(c["type"] == "text" for c in claim["checks"])
    assert _passed(claim, tmp_path)
    path.write_text("<html><body>" + "junk " * 300 + "</body></html>")
    assert not _passed(claim, tmp_path)


@pytest.mark.parametrize("text", [
    "short\nlines\nonly\nhere\n" * 100,
    "   \n\n" * 100,
    "--------------------\n" * 50,
])
def test_generic_text_no_distinctive_line_refused(tmp_path, text):
    (tmp_path / "x.xyz").write_text(text)
    with pytest.raises(ScaffoldError, match="distinctive"):
        _scaffold(tmp_path, "x.xyz")


def test_secret_line_never_pinned_as_needle(tmp_path):
    (tmp_path / "s.md").write_text(
        "# Report\n\napi_key = sk-" + "live-1234567890abcdef\n\n"
        "The clean distinctive sentence is here.\n"
        + "Ordinary padding sentence content. " * 20)
    claim = _scaffold(tmp_path, "s.md")
    assert "sk-live" not in json.dumps(claim)
    assert _only_secret_scan_fails(claim, tmp_path)


# ------------------------------------------------- templates / init modes --

def test_template_anchors_and_raw_cap():
    assert set(ANCHORS) == set(TEMPLATE_NAMES)
    for name, anchor in ANCHORS.items():
        filled = json.loads(re.sub(
            r"REPLACE_ME[A-Z_]*", "a realistic filled value here",
            json.dumps(get_template(name))))
        assert proof_strength(filled)["score"] == anchor, name
        raw = proof_strength(get_template(name))
        assert raw["score"] == 49, name
        assert raw["cap"]["reason"] == "REPLACE_ME placeholders"


def test_yaml_json_scaffold_parity(tmp_path):
    (tmp_path / "y.md").write_text(
        '# Title: "Quoted" #hash\n\n'
        "- leading dash line with content here\n\n"
        "Tab\there distinctive line content\n\n"
        + "Ordinary sentence for length padding. " * 20)
    for ext in ("json", "yaml", "yml"):
        assert cli_main(["init", str(tmp_path / f"c.{ext}"),
                         "--from", str(tmp_path / "y.md"),
                         "--task", "Real task: yaml # test"]) == 0
    claims = [load_claim(str(tmp_path / f"c.{ext}"))
              for ext in ("json", "yaml", "yml")]
    assert claims[0].checks == claims[1].checks == claims[2].checks
    for claim in claims:
        assert all(r.passed for r in run_checks(claim))


def test_init_overwrite_force_and_directory(tmp_path, capsys):
    target = tmp_path / "c.json"
    target.write_text('{"old": true}')
    assert cli_main(["init", str(target)]) == 2
    assert target.read_text() == '{"old": true}'
    assert cli_main(["init", str(target), "--force"]) == 0
    assert "REPLACE_ME" in target.read_text()
    (tmp_path / "adir").mkdir()
    assert cli_main(["init", str(tmp_path / "adir"),
                     "--force"]) == 2


def test_scaffold_freshness_old_and_future_fail(tmp_path):
    path = tmp_path / "f.txt"
    path.write_text("Distinctive fresh artifact content line.\n"
                    + "pad content here. " * 30)
    claim = _scaffold(tmp_path, "f.txt")
    assert claim["max_age_seconds"] == 3600
    assert _passed(claim, tmp_path)
    old = time.time() - 7200
    os.utime(path, (old, old))
    assert not _passed(claim, tmp_path)
    future = time.time() + 10 * 365 * 86400
    os.utime(path, (future, future))
    assert not _passed(claim, tmp_path)


def test_scaffolded_claim_composes_via_include(tmp_path):
    sub = tmp_path / "sub"
    sub.mkdir()
    (sub / "out.txt").write_text(
        "Distinctive included artifact content line.\n"
        + "pad content here. " * 30)
    assert cli_main(["init", str(sub / "c.json"),
                     "--from", str(sub / "out.txt"),
                     "--task", "Included work"]) == 0
    parent = {"task": "Parent claim", "claim": "includes scaffold",
              "include": ["sub/c.json"],
              "checks": [{"type": "file", "name": "parent file",
                          "path": "sub/out.txt", "min_bytes": 10}]}
    (tmp_path / "parent.json").write_text(json.dumps(parent))
    claim = load_claim(str(tmp_path / "parent.json"))
    assert all(r.passed for r in run_checks(claim))
