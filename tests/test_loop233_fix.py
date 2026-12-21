"""Loop-233: fix round 7 (adversarial QA + fixes).

Defects proven before the fix:
- History append corrupted numbered fixed outputs: with
  claim.fixed.json already present, `--history-file
  claim.fixed-2.json` appended the history record into the
  fixed claim fix had just written and exited 0/PASS. Audio
  hiding in a .mp4 name fixes to .fixed.m4a, which the
  preflight never protected at all.
- An external slopgone whose FixOptions lacked width/height
  (the claimed reframe size) died with UnboundLocalError --
  the fixed drop tiers never dropped width/height -- instead
  of reframing to its default with a dropped-options note.
  A fix() without a cues parameter likewise killed the repair.
- An external engine writing Matroska bytes into
  <name>.fixed.mp4 was reported [FIXED] with a fixed claim
  pointing at the lying container; only the recheck kept the
  verdict honest. Garbage/text output was the same shape.
- Ctrl-C on the second file of a multi-file fix orphaned the
  first file's .fixed output (no fixed claim, no report), and
  Ctrl-C during the after-score orphaned a complete-looking
  .fixed file.
- Still-FAIL listing deduped by basename/failure text: a
  fixed a/v.mp4 suppressed the unfixable b/v.mp4 entry, and
  one check's failure text suppressed another check's
  identical still-failing text.
- Audio-only loudnorm dropped embedded subtitles/data
  silently (video branch noted them), and a FLAC-in-.ogg
  codec pin failed the recheck with no upfront note.

Probed sound, pinned: antiphase stereo caps the score at 64
and still FAILs after fix (not laundered by loudnorm);
ultrasonic-only audio still FAILs inaudible/silent after
loudnorm; safe-mode fix executes no command check while
repairing media; --min-strength gate parity across
fix_claim/CLI/MCP; originals (symlink target, pre-existing
.fixed file) hash-untouched; normal history append is one
source=fix entry per run.
"""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import types

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

from showproof import fix as fix_mod  # noqa: E402
from showproof.fix import fix_claim, format_fix_report  # noqa: E402

pytestmark = pytest.mark.skipif(
    not shutil.which("ffmpeg") or not shutil.which("ffprobe"),
    reason="ffmpeg/ffprobe required")

LOUD = {"type": "audio", "path": "clip.mp4",
        "min_lufs": -16, "max_lufs": -12}


def _run(*argv):
    subprocess.run(argv, check=True, capture_output=True,
                   text=True, timeout=180, stdin=subprocess.DEVNULL)


def _video(path, af="volume=0.02", freq=440):
    _run("ffmpeg", "-v", "error", "-y",
         "-f", "lavfi", "-i",
         "testsrc2=size=270x480:rate=24:duration=3",
         "-f", "lavfi", "-i",
         f"sine=frequency={freq}:duration=3:sample_rate=48000",
         "-af", af, "-c:v", "libx264", "-preset", "ultrafast",
         "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest",
         str(path))
    return str(path)


@pytest.fixture(scope="module")
def media(tmp_path_factory):
    d = tmp_path_factory.mktemp("loop233")
    _video(d / "quiet.mp4")
    _video(d / "antiphase.mp4",
           af="volume=0.02,pan=stereo|c0=c0|c1=-1*c0")
    _run("ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i",
         "sine=frequency=440:duration=3", "-af", "volume=0.02",
         "-c:a", "aac", str(d / "voice.mp4"))
    _run("ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i",
         "sine=frequency=440:duration=3", "-af", "volume=0.02",
         "-c:a", "flac", str(d / "voice.ogg"))
    _run("ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i",
         "sine=frequency=19500:duration=3:sample_rate=48000",
         "-af", "volume=0.02", "-c:a", "pcm_s16le",
         str(d / "ultra.wav"))
    (d / "sub.srt").write_text(
        "1\n00:00:00,000 --> 00:00:02,000\nhello\n")
    _run("ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i",
         "sine=frequency=440:duration=3", "-i", str(d / "sub.srt"),
         "-af", "volume=0.02", "-c:a", "aac", "-c:s", "srt",
         str(d / "subtitled.mkv"))
    _run("ffmpeg", "-v", "error", "-y", "-i", str(d / "quiet.mp4"),
         "-c", "copy", str(d / "real.mkv"))
    return d


def _setup(tmp_path, media, name, checks, dest=None):
    shutil.copy(media / name, tmp_path / (dest or name))
    path = tmp_path / "claim.json"
    path.write_text(json.dumps({"task": "t", "checks": checks}))
    return str(path)


def _hash(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_history_must_not_corrupt_numbered_fixed_claim(
        tmp_path, media):
    from showproof.cli import main
    claim = _setup(tmp_path, media, "quiet.mp4", [LOUD],
                   dest="clip.mp4")
    (tmp_path / "claim.fixed.json").write_text("{}")
    rc = main(["fix", claim, "--history-file",
               str(tmp_path / "claim.fixed-2.json")])
    assert rc == 2
    # Preflight refusal: no repair ran, nothing written.
    assert not (tmp_path / "claim.fixed-2.json").exists()
    assert not (tmp_path / "clip.fixed.mp4").exists()
    assert (tmp_path / "claim.fixed.json").read_text() == "{}"


def test_history_must_not_corrupt_numbered_or_m4a_fixed_media(
        tmp_path, media):
    from showproof.cli import main
    claim = _setup(tmp_path, media, "quiet.mp4", [LOUD],
                   dest="clip.mp4")
    (tmp_path / "clip.fixed.mp4").write_bytes(b"user file")
    rc = main(["fix", claim, "--history-file",
               str(tmp_path / "clip.fixed-2.mp4")])
    assert rc == 2
    assert (tmp_path / "clip.fixed.mp4").read_bytes() == b"user file"
    # Audio hiding in a .mp4 name fixes to .fixed.m4a.
    sub = tmp_path / "audio"
    sub.mkdir()
    claim = _setup(sub, media, "voice.mp4",
                   [dict(LOUD, path="voice.mp4")])
    rc = main(["fix", claim, "--history-file",
               str(sub / "voice.fixed.m4a")])
    assert rc == 2
    assert not (sub / "voice.fixed.m4a").exists()


def test_history_append_one_fix_entry_per_run(tmp_path, media):
    from showproof.cli import main
    claim = _setup(tmp_path, media, "quiet.mp4", [LOUD],
                   dest="clip.mp4")
    hist = tmp_path / "hist.jsonl"
    assert main(["fix", claim, "--history-file", str(hist)]) == 0
    lines = hist.read_text().strip().splitlines()
    assert len(lines) == 1
    entry = json.loads(lines[0])
    assert entry["source"] == "fix"
    assert entry["verdict"] == "PASS"
    # The fixed claim the history describes is intact JSON.
    fixed = json.loads(
        (tmp_path / "claim.fixed.json").read_text())
    assert fixed["checks"][0]["path"] == "clip.fixed.mp4"


def test_external_import_drops_size_and_captions_with_note(
        tmp_path, media, monkeypatch):
    class OldOptions:
        def __init__(self, reframe=None, cut_silence=True,
                     target_lufs=-14.0):
            pass

    def old_fix(analysis, output, opts):  # no cues parameter
        shutil.copy(analysis, output)
        return {}

    for name in ("slopgone", "slopgone.analyze",
                 "slopgone.captions", "slopgone.cli",
                 "slopgone.fix", "slopgone.probe"):
        monkeypatch.setitem(sys.modules, name,
                            types.ModuleType(name))
    sys.modules["slopgone.analyze"].analyze = lambda info: info
    sys.modules["slopgone.captions"].cues_to_words = lambda c: c
    sys.modules["slopgone.captions"].load_captions = \
        lambda p: [(0.0, 1.0, "hi")]
    sys.modules["slopgone.cli"]._words_to_cues = lambda w: w
    sys.modules["slopgone.probe"].probe = lambda path: path
    sys.modules["slopgone.fix"].FixOptions = OldOptions
    sys.modules["slopgone.fix"].fix = old_fix
    sidecar = tmp_path / "clip.srt"
    sidecar.write_text("1\n00:00:00,000 --> 00:00:01,000\nhi\n")
    out = tmp_path / "out.mp4"
    detail = fix_mod._fix_video_import(
        str(media / "quiet.mp4"), str(out), "blur", "sidecar",
        str(sidecar), target_tp=-3.0, sample_rate=22050,
        channels=1, size=(270, 480))
    assert out.is_file()
    assert set(detail["_dropped_options"]) == {
        "target_tp", "sample_rate", "loudnorm_track",
        "channels", "width", "height", "captions"}


def test_container_lie_output_is_not_fixed(
        tmp_path, media, monkeypatch):
    claim = _setup(tmp_path, media, "quiet.mp4", [LOUD],
                   dest="clip.mp4")
    monkeypatch.setattr(fix_mod, "_find_slopgone",
                        lambda: ("cli", "fake"))
    monkeypatch.setattr(
        fix_mod, "_fix_video_cli",
        lambda exe, path, output, *a, **kw: (
            shutil.copy(media / "real.mkv", output), {})[1])
    report = fix_claim(claim)
    assert report["fixes"][0]["ok"] is False
    assert "lies about its name" in report["fixes"][0]["error"]
    assert not (tmp_path / "clip.fixed.mp4").exists()
    assert report["fixed_claim_file"] is None
    assert report["after"]["verdict"] == "FAIL"
    assert "lies about its name" in format_fix_report(report)


def test_garbage_output_is_not_fixed(tmp_path, media, monkeypatch):
    claim = _setup(tmp_path, media, "quiet.mp4", [LOUD],
                   dest="clip.mp4")
    monkeypatch.setattr(fix_mod, "_find_slopgone",
                        lambda: ("cli", "fake"))

    def garbage(exe, path, output, *a, **kw):
        with open(output, "wb") as fh:
            fh.write(b"not media at all" * 64)
        return {}

    monkeypatch.setattr(fix_mod, "_fix_video_cli", garbage)
    report = fix_claim(claim)
    assert report["fixes"][0]["ok"] is False
    assert not (tmp_path / "clip.fixed.mp4").exists()
    assert report["after"]["verdict"] == "FAIL"


def test_interrupt_multifile_removes_orphan_fixed(
        tmp_path, media, monkeypatch):
    for name in ("a.mp4", "b.mp4"):
        shutil.copy(media / "quiet.mp4", tmp_path / name)
    claim = tmp_path / "claim.json"
    claim.write_text(json.dumps({"task": "t", "checks": [
        dict(LOUD, path="a.mp4"), dict(LOUD, path="b.mp4")]}))
    before = {n: _hash(tmp_path / n) for n in ("a.mp4", "b.mp4")}
    calls = {"n": 0}

    def fake_import(path, output, *a, **kw):
        calls["n"] += 1
        if calls["n"] == 2:
            raise KeyboardInterrupt
        shutil.copy(path, output)
        return {}

    monkeypatch.setattr(fix_mod, "_find_slopgone",
                        lambda: ("vendored", None))
    monkeypatch.setattr(fix_mod, "_fix_video_import", fake_import)
    with pytest.raises(KeyboardInterrupt):
        fix_claim(str(claim))
    assert not (tmp_path / "a.fixed.mp4").exists()
    assert not (tmp_path / "b.fixed.mp4").exists()
    assert not (tmp_path / "claim.fixed.json").exists()
    assert {n: _hash(tmp_path / n)
            for n in before} == before


def test_interrupt_during_after_score_removes_output(
        tmp_path, media, monkeypatch):
    claim = _setup(tmp_path, media, "quiet.mp4", [LOUD],
                   dest="clip.mp4")
    calls = {"n": 0}

    def flaky_score(*a, **kw):
        calls["n"] += 1
        if calls["n"] > 1:  # score_before ok, score_after dies
            raise KeyboardInterrupt
        return None

    monkeypatch.setattr(fix_mod, "_score", flaky_score)
    with pytest.raises(KeyboardInterrupt):
        fix_claim(claim)
    assert not (tmp_path / "clip.fixed.mp4").exists()
    assert not (tmp_path / "claim.fixed.json").exists()


def test_still_failing_dedup_by_identity_not_text():
    report = {
        "task": "t", "claim_file": "c.json",
        "before": {"verdict": "FAIL", "passed": 0, "total": 2,
                   "checks": []},
        "after": {"verdict": "FAIL", "passed": 0, "total": 2,
                  "checks": [
                      {"name": "alpha", "passed": False,
                       "failures": ["same failure text"]},
                      {"name": "beta", "passed": False,
                       "failures": ["same failure text"]}]},
        "fixes": [{"path": "/x/a/v.mp4", "ok": True,
                   "fixed_path": "/x/a/v.fixed.mp4",
                   "score_before": None, "score_after": None,
                   "notes": []}],
        "unfixable": [
            {"name": "v.mp4", "path": "/x/b/v.mp4",
             "reason": "fix engine could not repair this file",
             "failures": ["engine boom"]},
            {"name": "alpha", "reason": "not measurable",
             "failures": ["same failure text"]}],
        "fixed_claim_file": None}
    text = format_fix_report(report)
    assert "[UNFIXABLE] v.mp4" in text
    assert "engine boom" in text
    assert "[STILL FAILING] beta: same failure text" in text


def test_audio_only_subtitle_drop_and_codec_pin_noted(
        tmp_path, media):
    claim = _setup(tmp_path, media, "subtitled.mkv",
                   [dict(LOUD, path="subtitled.mkv")])
    report = fix_claim(claim)
    assert report["after"]["verdict"] == "PASS"
    notes = " ".join(report["fixes"][0]["notes"])
    assert "subtitle stream(s) (1) are not carried" in notes

    sub = tmp_path / "ogg"
    sub.mkdir()
    claim = _setup(sub, media, "voice.ogg",
                   [dict(LOUD, path="voice.ogg",
                         audio_codec="flac")])
    report = fix_claim(claim)
    assert report["after"]["verdict"] == "FAIL"
    notes = " ".join(report["fixes"][0]["notes"])
    assert "audio_codec='flac'" in notes
    assert "fixed file is vorbis" in notes
    assert "[STILL FAILING]" in format_fix_report(report)


def test_antiphase_not_laundered_by_fix(tmp_path, media):
    claim = _setup(tmp_path, media, "antiphase.mp4", [
        dict(LOUD, path="antiphase.mp4"),
        {"type": "video-score", "path": "antiphase.mp4",
         "min_score": 85, "captions_burned": True}])
    report = fix_claim(claim)
    assert report["after"]["verdict"] == "FAIL"
    assert report["fixes"][0]["score_after"] == 64
    failures = " ".join(
        f for c in report["after"]["checks"]
        for f in c["failures"])
    assert "score 64/100" in failures


def test_inaudible_not_laundered_by_fix(tmp_path, media):
    claim = _setup(tmp_path, media, "ultra.wav",
                   [dict(LOUD, path="ultra.wav")])
    report = fix_claim(claim)
    assert report["after"]["verdict"] == "FAIL"
    failures = " ".join(
        f for c in report["after"]["checks"]
        for f in c["failures"])
    assert "inaudible" in failures or "silent" in failures
    assert "[STILL FAILING]" in format_fix_report(report)


def test_safe_mode_fix_executes_nothing(tmp_path, media):
    marker = tmp_path / "ran.txt"
    claim = _setup(tmp_path, media, "quiet.mp4", [
        {"type": "command", "command": f"touch {marker}"},
        LOUD], dest="clip.mp4")
    report = fix_claim(claim, no_commands=True)
    assert not marker.exists()
    assert report["changed"] is True  # media still repaired
    assert report["after"]["verdict"] == "FAIL"
    failures = " ".join(
        f for c in report["after"]["checks"]
        for f in c["failures"])
    assert "blocked by --no-commands" in failures


def test_min_strength_cli_mcp_parity(tmp_path, media):
    from showproof import mcp
    from showproof.cli import main
    cli_dir = tmp_path / "cli"
    cli_dir.mkdir()
    claim = _setup(cli_dir, media, "quiet.mp4", [LOUD],
                   dest="clip.mp4")
    rc = main(["fix", claim, "--min-strength", "100",
               "--no-history"])
    assert rc == 1
    mcp_dir = tmp_path / "mcp"
    mcp_dir.mkdir()
    claim = _setup(mcp_dir, media, "quiet.mp4", [LOUD],
                   dest="clip.mp4")
    payload = mcp._engine_fix({"claim_path": claim,
                               "min_strength": 100})
    assert payload["verdict"] == "FAIL"
    assert payload["after"]["passed"] == payload["after"]["total"]
    assert payload["strength_gate"]["passed"] is False
    assert payload["strength_gate"]["min_strength"] == 100


def test_originals_never_overwritten(tmp_path, media):
    shutil.copy(media / "quiet.mp4", tmp_path / "real.mp4")
    os.symlink(tmp_path / "real.mp4", tmp_path / "clip.mp4")
    (tmp_path / "clip.fixed.mp4").write_bytes(b"user file")
    claim = tmp_path / "claim.json"
    claim.write_text(json.dumps({"task": "t", "checks": [LOUD]}))
    before = (_hash(tmp_path / "real.mp4"),
              _hash(tmp_path / "clip.fixed.mp4"),
              _hash(claim))
    report = fix_claim(str(claim))
    assert report["after"]["verdict"] == "PASS"
    assert report["fixes"][0]["fixed_path"].endswith(
        "clip.fixed-2.mp4")
    assert (_hash(tmp_path / "real.mp4"),
            _hash(tmp_path / "clip.fixed.mp4"),
            _hash(claim)) == before
