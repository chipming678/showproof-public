"""Loop cycle-62 adversarial tests: init/scaffold round 3.

Proven before fixing:

- Secret-looking content was copied verbatim into scaffolded
  claims (claims/bundles get shared): an `api_key = sk-live-...`
  document line pinned as a needle, `{"note": "password=..."}` as
  a JSON equals pin, a token as a list-contains pin, an
  AWS_SECRET_ACCESS_KEY line as a generic-text needle. Only
  secret-looking JSON *keys* were guarded.
- A dash-prefixed media artifact ("-evil.wav" beside the claim)
  scaffolded an ffprobe recount that ffprobe parsed as options:
  the claim failed its own artifact (and a crafted name is an
  option-injection channel).
- Tabbed document lines scaffolded needles with tabs rewritten to
  spaces, so the claim failed its own artifact.
- JSON NaN/Infinity pins crashed the scaffold (claim loader
  rejects non-finite equals); 5000-digit ints and 100k-deep
  nesting escaped as bare ValueError/RecursionError instead of
  ScaffoldError.
- JSONL renamed .csv parsed as a two-column CSV of JSON fragments
  and scaffolded a PASS (extension lie).
- --task with U+2028 wrote (template path) a claim the loader
  rejects; bidi U+202E in --task/filename visually reorders
  receipts.
- init --force onto a 0444 claim preserved read-only mode (new
  claim uneditable); init through a parent symlink-to-file said
  "already exists" for a path that does not exist.
- Templates did not teach stdout_not_contains /
  max_changed_fraction where they fit.

Attacked but sound (pinned below): old artifact scaffold fails
stale immediately, untouched scaffold capped at 49, overwrite
refused, read-only dir honest error, spaces/unicode/dash claim
paths, fake PDF/PNG-magic text refused.

Run: pytest tests/test_loop62_init.py
"""
import json
import math
import os
import shutil
import stat
import struct
import sys
import time
import wave

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.checks import run_checks
from showproof.claim import parse_claim
from showproof.cli import main as cli_main
from showproof.scaffold import ScaffoldError, scaffold_from_artifact
from showproof.strength import proof_strength
from showproof.templates import get_template

needs_ffprobe = pytest.mark.skipif(
    not shutil.which("ffprobe"), reason="ffprobe not installed")


def _write(tmp_path, name, content):
    path = tmp_path / name
    path.write_text(content, encoding="utf-8")
    return path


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


def _blob(claim):
    return json.dumps(claim)


# --- secret content never copied into the claim -------------------

def test_secret_document_line_not_pinned_but_scaffold_passes(tmp_path):
    _write(tmp_path, "d.md",
           "# Release notes for the widget\n\n"
           "api_key = sk-" + "live-1234567890abcdef secret line\n\n"
           "Some other ordinary paragraph line of text here.\n")
    claim = _scaffold(tmp_path, "d.md")
    assert "sk-live" not in _blob(claim)
    assert _only_secret_scan_fails(claim, tmp_path)


def test_secret_generic_and_json_values_not_pinned(tmp_path):
    _write(tmp_path, "e.xyz",
           "AWS_SECRET_ACCESS_KEY=wJalrXUtnFEMI/K7MDENG/bPxRfiCY\n"
           "An ordinary distinctive line of content here.\n")
    claim = _scaffold(tmp_path, "e.xyz")
    assert "wJalrXUtnFEMI" not in _blob(claim)

    _write(tmp_path, "c.json", json.dumps(
        {"note": "password=hunter2secretvalue", "count": 3}))
    claim = _scaffold(tmp_path, "c.json")
    assert "hunter2secretvalue" not in _blob(claim)
    assert _only_secret_scan_fails(claim, tmp_path)

    _write(tmp_path, "f.json",
           json.dumps(["sk-" + "live-1234567890abcdef"]))
    with pytest.raises(ScaffoldError):
        _scaffold(tmp_path, "f.json")


def test_prose_about_passwords_still_scaffolds(tmp_path):
    _write(tmp_path, "p.md",
           "# Password policy for the team\n\n"
           "Passwords must rotate every ninety days for everyone.\n"
           "Tokens expire after one hour of inactivity here.\n")
    claim = _scaffold(tmp_path, "p.md")
    assert _passed(claim, tmp_path)


# --- scaffolded claim must pass its own honest artifact -----------

@needs_ffprobe
def test_dash_prefixed_audio_scaffold_passes(tmp_path):
    path = tmp_path / "-evil.wav"
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(8000)
        wf.writeframes(b"".join(
            struct.pack("<h", int(8000 * math.sin(i / 10)))
            for i in range(24000)))
    claim = _scaffold(tmp_path, "-evil.wav")
    ffprobe_cmd = [c for c in claim["checks"]
                   if c["type"] == "command"][0]["command"]
    assert ffprobe_cmd[-1] == "./-evil.wav"
    assert _passed(claim, tmp_path)


def test_tabbed_document_lines_scaffold_passing_needles(tmp_path):
    _write(tmp_path, "tab.md",
           "# Heading with\ttab inside it\n\n"
           "A line\twith a tab and enough length here.\n"
           "Another plain ordinary line of text here.\n")
    claim = _scaffold(tmp_path, "tab.md")
    assert _passed(claim, tmp_path)


def test_json_nan_refused_not_crashed(tmp_path):
    _write(tmp_path, "nan.json", '{"score": NaN, "name": "widget"}')
    with pytest.raises(ScaffoldError, match="NaN"):
        _scaffold(tmp_path, "nan.json")
    _write(tmp_path, "inf.json", '{"score": Infinity}')
    with pytest.raises(ScaffoldError):
        _scaffold(tmp_path, "inf.json")


def test_json_deep_and_bigint_raise_scaffold_error(tmp_path):
    _write(tmp_path, "deep.json", "[" * 100000 + "]" * 100000)
    with pytest.raises(ScaffoldError):
        _scaffold(tmp_path, "deep.json")
    _write(tmp_path, "big.json", '{"n": ' + "9" * 5000 + "}")
    with pytest.raises(ScaffoldError):
        _scaffold(tmp_path, "big.json")


def test_nested_json_pins_scalar_not_exists_only(tmp_path):
    _write(tmp_path, "nested.json",
           json.dumps({"config": {"x": 1, "y": 2}}))
    claim = _scaffold(tmp_path, "nested.json")
    pins = [c for c in claim["checks"] if c["type"] == "json"]
    assert pins and all("equals" in c for c in pins)
    assert _passed(claim, tmp_path)


def test_jsonl_renamed_csv_refused(tmp_path):
    _write(tmp_path, "l.csv", '{"a": 1, "b": 2}\n{"a": 3, "b": 4}\n')
    with pytest.raises(ScaffoldError, match="JSON"):
        _scaffold(tmp_path, "l.csv")


# --- task / filename injection -------------------------------------

@pytest.mark.parametrize("task", ["a\u2028b", "do \u202ePASS thing",
                                  "x\u0085y"])
def test_task_format_chars_rejected(tmp_path, task):
    _write(tmp_path, "o.txt",
           "A distinctive line of content for the document.\n"
           "Another ordinary line for padding length here.\n")
    with pytest.raises(ScaffoldError):
        _scaffold(tmp_path, "o.txt", task=task)
    out = tmp_path / "claim.json"
    assert cli_main(["init", str(out), "--template", "code",
                     "--task", task]) == 2
    assert not out.exists()


def test_bidi_filename_cleaned_from_claim_text(tmp_path):
    _write(tmp_path, "evil\u202egnp.txt",
           "A distinctive line of content for the document.\n"
           "Another ordinary line for padding length here.\n")
    claim = scaffold_from_artifact(
        str(tmp_path / "evil\u202egnp.txt"),
        claim_path=str(tmp_path / "c.json"))
    assert "\u202e" not in claim["task"]
    assert "\u202e" not in claim["claim"]


# --- overwrite safety ----------------------------------------------

def test_force_onto_readonly_claim_stays_editable(tmp_path):
    out = tmp_path / "claim.json"
    assert cli_main(["init", str(out), "--template", "code"]) == 0
    out.chmod(0o444)
    assert cli_main(["init", str(out), "--template", "data",
                     "--force"]) == 0
    assert stat.S_IMODE(out.stat().st_mode) & 0o200


def test_init_through_parent_symlink_to_file_honest_error(
        tmp_path, capsys):
    target = _write(tmp_path, "afile", "x")
    link = tmp_path / "linkfile"
    link.symlink_to(target)
    assert cli_main(["init", str(link / "claim.json")]) == 2
    err = capsys.readouterr().err
    assert "already exists" not in err
    assert "cannot write" in err


def test_overwrite_refused_and_readonly_dir_honest(tmp_path):
    out = tmp_path / "claim.json"
    assert cli_main(["init", str(out), "--template", "code"]) == 0
    assert cli_main(["init", str(out), "--template", "data"]) == 2
    ro = tmp_path / "ro"
    ro.mkdir()
    ro.chmod(0o555)
    try:
        if os.access(ro, os.W_OK):  # running as root: skip body
            pytest.skip("read-only dir writable for this user")
        assert cli_main(["init", str(ro / "claim.json")]) == 2
    finally:
        ro.chmod(0o755)


def test_init_spaces_unicode_dash_path(tmp_path):
    out = tmp_path / "sp ace" / "-café claim.json"
    assert cli_main(["init", str(out), "--template", "code"]) == 0
    parse_claim(json.loads(out.read_text(encoding="utf-8")))


# --- anti-laundering, attacked but sound ---------------------------

def test_old_artifact_scaffold_fails_stale_immediately(tmp_path):
    path = _write(tmp_path, "old.txt",
                  "A distinctive line of content for the document.\n"
                  "Another ordinary line for padding length here.\n")
    past = time.time() - 86400 * 30
    os.utime(path, (past, past))
    claim = _scaffold(tmp_path, "old.txt")
    assert not _passed(claim, tmp_path)


def test_untouched_scaffold_capped_weak(tmp_path):
    _write(tmp_path, "new.txt",
           "A distinctive line of content for the document.\n"
           "Another ordinary line for padding length here.\n")
    claim = scaffold_from_artifact(
        str(tmp_path / "new.txt"),
        claim_path=str(tmp_path / "c.json"))
    assert proof_strength(claim)["score"] <= 49


def test_type_lies_refused(tmp_path):
    _write(tmp_path, "k.pdf",
           "Plain text pretending to be a pdf document here.\n"
           "Second line of the fake pdf content goes here.\n")
    with pytest.raises(ScaffoldError):
        _scaffold(tmp_path, "k.pdf")
    (tmp_path / "j.txt").write_bytes(b"\x89PNG\r\n\x1a\n" + b"\0" * 200)
    with pytest.raises(ScaffoldError):
        _scaffold(tmp_path, "j.txt")


# --- template guidance currency ------------------------------------

def test_templates_teach_current_fields():
    for name in ("code", "api"):
        cmds = [c for c in get_template(name)["checks"]
                if c["type"] == "command"
                and c.get("min_tests_passed")]
        assert cmds and all(
            c.get("stdout_not_contains") for c in cmds), name
    baseline = [c for c in get_template("web")["checks"]
                if c.get("baseline")][0]
    assert 0 < baseline["max_changed_fraction"] <= 1
    video = [c for c in get_template("video")["checks"]
             if c["type"] == "video"][0]
    assert video["not_static"] is True
