"""Loop-144: init/scaffold round 5 (adversarial).

Proven before fixing:

- Scaffold's secret-shape regex lagged explain/lint's copy:
  AIza/npm_/hf_/pypi-/SG. keys and URL passwords
  (https://admin:<pw>@host) were pinned verbatim as document
  needles and JSON equals values, and accepted in --task, even
  though lint flags them as secrets once the shareable claim
  exists. A credential-shaped artifact filename
  (sk-live-....txt, password=....md), a token used as a JSON
  key, and a credential-shaped CSV column were likewise copied
  into the claim; a package carrying a token-named member
  scaffolded a clean PASS.
- Homoglyph/fullwidth REPLACE_ME (R\\u0415PLACE_ME) evaded the
  strength cap and lint, and scaffold pinned the homoglyph line
  as its needle -- the gate FAILed the artifact (checks fold
  lookalikes) but fixing it stranded the claim on the pinned
  filler line.
- Animated gif/webp scaffolds FAILed on their own artifact: the
  screenshot check is still-only and rejects animation. Video
  scaffolds ignored subtitle tracks, extra audio tracks, and
  HDR colour tags: stripping captions or re-exporting HDR as
  SDR PASSed the "measured spec" claim.
- --from a FIFO or a URL said "artifact not found".

Attacked but sound (pinned below): polyglot PNG (appended zip),
script/blank SVG scaffolds FAIL their gates; init output
extensions (.txt/.YAML/no ext) write loadable claims that FAIL
until filled; --from+--template conflict refused; completions
carry every init flag; symlinked and huge sparse artifacts
scaffold honestly.

Run: pytest tests/test_loop144_init.py
"""
import json
import os
import shutil
import struct
import subprocess
import sys
import zipfile
import zlib

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.checks import run_checks
from showproof.claim import Claim, ClaimError, parse_claim
from showproof.cli import main as cli_main
from showproof.explain import lint_claim
from showproof.scaffold import ScaffoldError, scaffold_from_artifact
from showproof.strength import proof_strength

needs_ffmpeg = pytest.mark.skipif(
    not (shutil.which("ffmpeg") and shutil.which("ffprobe")),
    reason="ffmpeg/ffprobe required")

GOOGLE_KEY = "AIza" + "SyA1234567890abcdefghijklmnopqrstuv"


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


def _ffmpeg(*args):
    # -nostdin + stdin DEVNULL: ffmpeg polls inherited stdin
    # interactively; under pytest/capture_output that stdin is
    # a pipe held open, and ffmpeg slept 24min on a 2s clip
    # (0.2s with -nostdin). Timeout too, so any future hang
    # fails this test fast instead of stalling the shard.
    # Do NOT cap threads here: -filter_threads 1/-threads 1
    # deadlocked this encode intermittently (futex wait).
    subprocess.run(["ffmpeg", "-nostdin", "-y", "-v", "error",
                    *args],
                   check=True, capture_output=True, timeout=120,
                   stdin=subprocess.DEVNULL)


# ------------------------------------------------------- secret shapes --

SECRET_LINES = [
    "Fetch https://admin:hunter2secret@example.com/internal today",
    f"Google key {GOOGLE_KEY} is configured for the service",
    "HF token hf_" + "abcdefghijklmnopqrstuvwxyz1234567890 in use here",
    "npm token npm_" + "abcdefghijklmnopqrstuvwxyz1234567890 in use here",
    "Sendgrid SG.abcdefghijklmnopqrstuv."
    "abcdefghijklmnopqrstuvwxyz1234567890abcd key is set",
    "PyPI pypi-" + "AgEIcHlwaS5vcmcCJAAAAAAAAAA token for uploads here",
    "Authorization: Basic dXNlcjpodW50ZXIyU2VjcmV0VmFsdWU=",
]


@pytest.mark.parametrize("line", SECRET_LINES)
def test_secret_shapes_never_pinned_as_needles(tmp_path, line):
    (tmp_path / "r.md").write_text(
        "# Report Title Here\n\n" + line + "\n\n"
        "Another clean distinctive sentence for the report.\n"
        + "Ordinary filler sentence to reach length. " * 10)
    claim = _scaffold(tmp_path, "r.md")
    blob = json.dumps(claim)
    for fragment in ("hunter2secret", GOOGLE_KEY, "hf_abc",
                     "npm_abc", "SG.abc", "pypi-Ag", "dXNlcjpo"):
        assert fragment not in blob, line
    if "example.com" in line:
        # Example-domain DSN warns only; it is not a credential.
        assert _passed(claim, tmp_path)
    else:
        assert _only_secret_scan_fails(claim, tmp_path)


def test_secret_shapes_refused_in_task_and_filename(tmp_path):
    (tmp_path / "out.txt").write_text(
        "Distinctive output line for the artifact.\n" + "pad " * 50)
    for task in (f"use {GOOGLE_KEY} for the API",
                 "fetch https://admin:hunter2secret@example.com/x",
                 "token npm_" + "abcdefghijklmnopqrstuvwxyz1234"):
        with pytest.raises(ScaffoldError):
            _scaffold(tmp_path, "out.txt", task=task)
    for name in ("sk-" + "live-abcdefgh12345678.txt",
                 "password=hunter2secret.md"):
        (tmp_path / name).write_text(
            "# Clean Title\n\nA clean distinctive report line.\n"
            + "Ordinary filler sentence to reach length. " * 10)
        with pytest.raises(ScaffoldError) as excinfo:
            _scaffold(tmp_path, name)
        # The credential is never echoed back.
        assert "sk-live" not in str(excinfo.value)
        assert "hunter2" not in str(excinfo.value)


def test_secret_json_key_column_and_archive_member(tmp_path):
    (tmp_path / "k.json").write_text(json.dumps(
        {GOOGLE_KEY: "value-here", "count": 3,
         "endpoint": "https://a:hunter2secret@x.example/"}))
    claim = _scaffold(tmp_path, "k.json")
    assert GOOGLE_KEY not in json.dumps(claim)
    assert "hunter2secret" not in json.dumps(claim)
    assert _only_secret_scan_fails(claim, tmp_path)

    (tmp_path / "d.csv").write_text(
        f"{GOOGLE_KEY},score\nx,1\ny,2\n")
    with pytest.raises(ScaffoldError) as excinfo:
        _scaffold(tmp_path, "d.csv")
    assert GOOGLE_KEY not in str(excinfo.value)

    pkg = tmp_path / "pkg.zip"
    with zipfile.ZipFile(pkg, "w") as archive:
        archive.writestr("README.md", "hello world readme content")
        archive.writestr("sk-" + "live-abcdefgh12345678.txt", "clean")
    claim = _scaffold(tmp_path, "pkg.zip")
    assert "sk-live" not in json.dumps(claim)
    assert not _passed(claim, tmp_path)  # gate FAILs until removed
    with zipfile.ZipFile(pkg, "w") as archive:
        archive.writestr("README.md", "hello world readme content")
        archive.writestr("task-list.txt", "clean")
    assert _passed(claim, tmp_path)  # task- does not trip sk- gate


def test_lint_warns_url_and_sendgrid_secrets(tmp_path):
    (tmp_path / "out.txt").write_text(
        "Distinctive output line for the artifact.\n" + "pad " * 50)
    claim = _scaffold(tmp_path, "out.txt")
    claim["checks"][0]["contains"] = [
        "https://admin:hunter2secret@example.com/x",
        "SG.abcdefghijklmnopqrstuv."
        "abcdefghijklmnopqrstuvwxyz1234567890abcd"]
    warnings = lint_claim(parse_claim(claim, source="x"))
    assert any("looks like it contains a secret" in w["message"]
               for w in warnings)


# ---------------------------------------------- homoglyph placeholders --

@pytest.mark.parametrize("variant", [
    "R\u0415PLACE_ME",                 # Cyrillic IE
    "\uff32\uff25\uff30\uff2c\uff21\uff23\uff25\uff3f\uff2d\uff25",
    "\U0001d411\U0001d404\U0001d40f\U0001d40b\U0001d400"
    "\U0001d402\U0001d404_ME",         # math bold
    "R\u200bEPLACE_ME",                # zero-width splitter
])
def test_lookalike_placeholder_caps_and_lints(tmp_path, variant):
    (tmp_path / "out.txt").write_text(
        "Distinctive output line for the artifact.\n" + "pad " * 50)
    if "\u200b" in variant:
        # Settled round 218: a zero-width space in claim
        # metadata is a validation error by contract
        # (docs/claim-format.md: bidi/invisible format controls
        # in task/name forge verdict lines; ZWNJ/ZWJ and Arabic
        # format signs stay legal), so scaffold must refuse it
        # in --task rather than carry it into a claim its own
        # loader rejects. The cap/lint half still applies
        # wherever the spelling can legally ride (a needle).
        with pytest.raises(ScaffoldError):
            _scaffold(tmp_path, "out.txt",
                      task=f"{variant}: state the intent")
        claim = _scaffold(tmp_path, "out.txt")
        claim["checks"][0]["contains"] = [f"{variant}: intent"]
    else:
        claim = _scaffold(tmp_path, "out.txt",
                          task=f"{variant}: state the intent")
    strength = proof_strength(claim)
    assert strength["score"] == 49, variant
    assert strength["cap"]["reason"] == "REPLACE_ME placeholders"
    if "\u200b" in variant:
        # Settled (loop297): the placeholder needle contradicts
        # the scaffold document check's own not_contains
        # placeholder gate under the search fold, so the claim
        # is rejected at load -- stronger than lint. The lint
        # half still applies to a raw Claim bypassing
        # validation.
        with pytest.raises(ClaimError, match="contradicts"):
            parse_claim(claim, source="x")
        warnings = lint_claim(Claim(
            task=claim["task"], claim=claim.get("claim", ""),
            max_age_seconds=claim["max_age_seconds"],
            checks=claim["checks"]))
    else:
        warnings = lint_claim(parse_claim(claim, source="x"))
    assert any("REPLACE_ME placeholder" in w["message"]
               for w in warnings), variant


def test_homoglyph_filler_not_pinned_and_fix_passes(tmp_path):
    doc = tmp_path / "r.md"
    doc.write_text(
        "# Report Title Here\n\n"
        "R\u0415PLACE_ME fill this section with real content.\n\n"
        "Another distinctive clean sentence goes here now.\n"
        + "Ordinary filler sentence to reach length. " * 10)
    claim = _scaffold(tmp_path, "r.md")
    assert "fill this section" not in json.dumps(claim)
    assert not _passed(claim, tmp_path)  # gate folds homoglyphs
    doc.write_text(
        "# Report Title Here\n\n"
        "The results section reports measured growth.\n\n"
        "Another distinctive clean sentence goes here now.\n"
        + "Ordinary filler sentence to reach length. " * 10)
    assert _passed(claim, tmp_path)

    (tmp_path / "s.json").write_text(json.dumps(
        {"status": "R\u0415PLACE_ME", "count": 3}))
    claim = _scaffold(tmp_path, "s.json")
    assert "R\u0415PLACE_ME" not in json.dumps(
        [c.get("equals") for c in claim["checks"]])
    assert not _passed(claim, tmp_path)
    (tmp_path / "s.json").write_text(json.dumps(
        {"status": "okay-done", "count": 3}))
    assert _passed(claim, tmp_path)


# ------------------------------------------------ animated / HDR / subs --

@needs_ffmpeg
@pytest.mark.parametrize("name", ["anim.gif", "anim.webp"])
def test_animated_image_scaffold_passes_static_fails(tmp_path, name):
    args = ["-f", "lavfi", "-i", "testsrc2=s=160x120:r=10:d=1"]
    if name.endswith(".webp"):
        args += ["-c:v", "libwebp_anim", "-loop", "0"]
    _ffmpeg(*args, str(tmp_path / name))
    claim = _scaffold(tmp_path, name)
    assert not any(c["type"] == "screenshot"
                   for c in claim["checks"])
    assert _passed(claim, tmp_path)
    _ffmpeg("-f", "lavfi",
            "-i", "gradients=s=160x120:c0=red:c1=blue:c2=green"
                  ":c3=yellow",
            "-frames:v", "1", str(tmp_path / ("static" + name[4:])))
    shutil.copy(tmp_path / ("static" + name[4:]), tmp_path / name)
    assert not _passed(claim, tmp_path)


@needs_ffmpeg
def test_subtitle_and_hdr_tracks_survive_scaffold(tmp_path):
    # ultrafast preset: the pin is track/colour inventory, not
    # encode quality; default preset timed out under shard load.
    (tmp_path / "subs.srt").write_text(
        "1\n00:00:00,000 --> 00:00:01,500\nHello captions world\n")
    _ffmpeg("-f", "lavfi", "-i", "testsrc2=s=160x120:r=15:d=2",
            "-f", "lavfi", "-i", "sine=frequency=440:duration=2",
            "-i", str(tmp_path / "subs.srt"),
            "-map", "0:v", "-map", "1:a", "-map", "2:s",
            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
            "-color_primaries", "bt2020", "-color_trc", "smpte2084",
            "-colorspace", "bt2020nc",
            "-x264-params",
            "colorprim=bt2020:transfer=smpte2084:colormatrix=bt2020nc",
            "-c:a", "aac", "-c:s", "mov_text", "-shortest",
            str(tmp_path / "vid.mp4"))
    claim = _scaffold(tmp_path, "vid.mp4")
    assert _passed(claim, tmp_path)
    # Strip captions and re-export SDR: same size/dims/codec/
    # duration, so only the inventory recount can FAIL it.
    _ffmpeg("-i", str(tmp_path / "vid.mp4"),
            "-map", "0:v", "-map", "0:a",
            "-vf", "setparams=range=tv:color_primaries=bt709"
                   ":color_trc=bt709:colorspace=bt709",
            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
            "-x264-params",
            "colorprim=bt709:transfer=bt709:colormatrix=bt709",
            "-c:a", "copy", str(tmp_path / "sdr.mp4"))
    shutil.copy(tmp_path / "sdr.mp4", tmp_path / "vid.mp4")
    with open(tmp_path / "vid.mp4", "ab") as fh:
        fh.write(b"\0" * 20000)  # keep the size floor honest
    assert not _passed(claim, tmp_path)


# ------------------------------------------------------- probed sound --

def test_fifo_and_url_wording(tmp_path):
    fifo = tmp_path / "fifo.txt"
    os.mkfifo(fifo)
    with pytest.raises(ScaffoldError, match="not a regular file"):
        _scaffold(tmp_path, "fifo.txt")
    with pytest.raises(ScaffoldError, match="is a URL"):
        scaffold_from_artifact("https://example.com/final.mp4",
                               task="rendered it")


def test_polyglot_and_script_svg_scaffolds_fail(tmp_path):
    def chunk(kind, data):
        body = struct.pack(">I", len(data)) + kind + data
        return body + struct.pack(
            ">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
    raw = b"".join(
        b"\x00" + b"".join(bytes([x * 4 % 256, y * 4 % 256, 128])
                           for x in range(64))
        for y in range(64))
    png = (b"\x89PNG\r\n\x1a\n"
           + chunk(b"IHDR", struct.pack(">IIBBBBB", 64, 64, 8, 2,
                                        0, 0, 0))
           + chunk(b"IDAT", zlib.compress(raw))
           + chunk(b"IEND", b""))
    (tmp_path / "poly.png").write_bytes(png)
    with zipfile.ZipFile(tmp_path / "poly.png", "a") as archive:
        archive.writestr(".env", "SECRET=1")
    claim = _scaffold(tmp_path, "poly.png")
    assert not _passed(claim, tmp_path)

    (tmp_path / "pic.svg").write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" width="640" '
        'height="480"><script>alert(1)</script>'
        '<rect width="640" height="480" fill="red"/></svg>')
    claim = _scaffold(tmp_path, "pic.svg")
    assert not _passed(claim, tmp_path)


def test_init_extensions_conflict_and_completions(tmp_path, capsys):
    for name in ("c.txt", "c.YAML", "claim"):
        path = tmp_path / name
        assert cli_main(["init", str(path), "--template", "data",
                         "--task", "real task"]) == 0
        capsys.readouterr()
        # Loadable and FAILs until filled (not a load error).
        assert cli_main(["check", str(path)]) == 1
        capsys.readouterr()
    (tmp_path / "out.txt").write_text(
        "Distinctive output line for the artifact.\n" + "pad " * 50)
    assert cli_main(["init", str(tmp_path / "x.json"),
                     "--template", "code",
                     "--from", str(tmp_path / "out.txt")]) == 2
    capsys.readouterr()
    for shell in ("bash", "zsh", "fish"):
        assert cli_main(["completions", shell]) == 0
        out = capsys.readouterr().out
        for flag in ("template", "from", "task", "force"):
            assert flag in out, (shell, flag)


def test_symlink_and_huge_sparse_artifacts(tmp_path):
    (tmp_path / "real.txt").write_text(
        "Distinctive output line for the artifact.\n" + "pad " * 50)
    (tmp_path / "link.txt").symlink_to(tmp_path / "real.txt")
    claim = _scaffold(tmp_path, "link.txt")
    assert _passed(claim, tmp_path)
    huge = tmp_path / "huge.bin"
    with open(huge, "wb") as fh:
        fh.truncate(2_000_000_000)
    claim = _scaffold(tmp_path, "huge.bin")
    assert claim["checks"][0]["min_bytes"] == 1_600_000_000
