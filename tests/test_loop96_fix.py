"""Loop-96: fix-loop round 4 + loudnorm stream coherence.

Bugs pinned here (all reproduced before the fix, loud track 0 +
quiet disposition-default track 1 and the reverse, through
check/score/fix):
- `fix` loudnormed track 0 blindly: a loud non-default track was
  "fixed" while the quiet default track players play stayed
  quiet; the output's default flag reset to the first track, so
  the recheck judged the swapped track and PASSed (fake PASS by
  content swap). Reverse (silent track 0, quiet default) failed
  the recheck on the silent track now marked default.
- Measured loudnorm values were assumed to describe track 0
  (``measured=(track == 0)``) while analyze measures the
  disposition-default / explicitly claimed track: linear
  loudnorm applied one track's measurements to another.
- The loudness cache was keyed by file alone: an explicit-track
  measurement was served for the default track and vice versa;
  the audio check only shared it for single-track files, so
  audio check and video-score could measure different tracks.
- Audio-only fix kept track 0 (wrong content, PASS) when the
  default track was claimed, and left an explicit
  ``audio_stream: 1`` pointing past the single-track fixed file
  when the claimed track was kept (honest FAIL of a fixed file).
- Loudness bounds split across two claimed tracks intersected
  into a target neither track claimed; the first-listed claimed
  track was loudnormed even when only the other was failing.
- Dead-air scan/cut followed the default track even when the
  claim explicitly judged another: a gap on the non-claimed
  track cut the claimed track's speech, and a gap on the
  claimed track behind a continuous default was missed.
- video-score had no ``audio_stream``: it always judged the
  default track even when the claim's audio check judged
  another, and its evidence never named the judged track.
Plus honesty pins: a 100%-frozen, zero-motion picture scored
exactly 85 (post-ready) once fix repaired its loudness/framing
-- static pictures now cap at 84 -- and still FAILs after fix
(fix cannot invent motion), fix on the fixed claim is a no-op,
caption words straddling a cut clamp and gap words drop,
non-h264/aac source re-encode is noted without a codec pin.
Originals hash-checked untouched in the fix cases.
"""
import hashlib
import json
import math
import os
import shutil
import struct
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

from showproof import fix as fix_mod  # noqa: E402
from showproof.claim import ClaimError, parse_claim  # noqa: E402
from showproof.fix import fix_claim  # noqa: E402

pytestmark = pytest.mark.skipif(
    not shutil.which("ffmpeg") or not shutil.which("ffprobe"),
    reason="ffmpeg/ffprobe required")


def _run(*argv):
    subprocess.run(argv, check=True, capture_output=True, text=True,
                   timeout=180)


def _video(path, vols, default, duration=3, gaps=(None, None),
           vcodec="libx264"):
    """Two audio tracks (440Hz, 660Hz) at `vols`, `default` ordinal
    marked disposition-default; gaps[i]=(start,end) silences it."""
    filters = []
    for i, vol in enumerate(vols):
        expr = f"volume={vol}"
        if gaps[i]:
            expr = (f"volume='if(between(t,{gaps[i][0]},{gaps[i][1]}),"
                    f"0,{vol})':eval=frame")
        filters.append(f"[{i + 1}:a]{expr}[a{i}]")
    _run("ffmpeg", "-v", "error", "-y",
         "-f", "lavfi", "-i",
         f"testsrc2=size=270x480:rate=24:duration={duration}",
         "-f", "lavfi", "-i", f"sine=frequency=440:duration={duration}",
         "-f", "lavfi", "-i", f"sine=frequency=660:duration={duration}",
         "-filter_complex", ";".join(filters),
         "-map", "0:v", "-map", "[a0]", "-map", "[a1]",
         "-c:v", vcodec, "-preset", "ultrafast", "-crf", "28",
         "-pix_fmt", "yuv420p", "-c:a", "aac",
         "-disposition:a:0", "default" if default == 0 else "0",
         "-disposition:a:1", "default" if default == 1 else "0",
         "-shortest", str(path))
    return str(path)


def _audio(path, vols, default):
    _run("ffmpeg", "-v", "error", "-y",
         "-f", "lavfi", "-i", "sine=frequency=440:duration=3",
         "-f", "lavfi", "-i", "sine=frequency=660:duration=3",
         "-filter_complex",
         f"[0:a]volume={vols[0]}[a0];[1:a]volume={vols[1]}[a1]",
         "-map", "[a0]", "-map", "[a1]", "-c:a", "aac",
         "-disposition:a:0", "default" if default == 0 else "0",
         "-disposition:a:1", "default" if default == 1 else "0",
         str(path))
    return str(path)


@pytest.fixture(scope="module")
def media(tmp_path_factory):
    d = tmp_path_factory.mktemp("loop96")
    # Track levels (sine source): vol 0.5 ~= -27 LUFS, 0.02 ~= -56.
    _video(d / "loud0_quietdef.mp4", [0.5, 0.02], default=1)
    _video(d / "silent0_quietdef.mp4", [0.0, 0.02], default=1)
    _video(d / "quiet0_quieterdef.mp4", [0.1, 0.005], default=1)
    _audio(d / "loud0_quietdef.mka", [0.5, 0.02], default=1)
    _audio(d / "louddef_quiet1.mka", [0.5, 0.02], default=0)
    # Dead-air: gap only on the default track / only on track 0.
    _video(d / "gapdef.mp4", [0.5, 0.5], default=1, duration=7,
           gaps=(None, (2, 5)))
    _video(d / "gap0.mp4", [0.5, 0.5], default=1, duration=7,
           gaps=((2, 5), None))
    # Frozen picture, quiet single track.
    _run("ffmpeg", "-v", "error", "-y",
         "-f", "lavfi", "-i", "color=c=blue:size=270x480:rate=24:duration=3",
         "-f", "lavfi", "-i", "sine=frequency=440:duration=3",
         "-af", "volume=0.02",
         "-c:v", "libx264", "-preset", "ultrafast", "-crf", "28",
         "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest",
         str(d / "frozen.mp4"))
    # Non-h264 source (codec-conversion note).
    _run("ffmpeg", "-v", "error", "-y",
         "-f", "lavfi", "-i", "testsrc2=size=270x480:rate=24:duration=3",
         "-f", "lavfi", "-i", "sine=frequency=440:duration=3",
         "-af", "volume=0.02",
         "-c:v", "mpeg4", "-pix_fmt", "yuv420p", "-c:a", "aac",
         "-shortest", str(d / "mpeg4.mp4"))
    return d


def _claim(tmp_path, checks, name="claim.json"):
    path = tmp_path / name
    path.write_text(json.dumps({"task": "loop96", "checks": checks}))
    return str(path)


def _copy(media, tmp_path, name):
    shutil.copy(media / name, tmp_path / name)
    return name


def _sha(path):
    return hashlib.sha256(open(path, "rb").read()).hexdigest()


def _dispositions(path):
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries",
         "stream=index,codec_type:stream_disposition=default",
         "-of", "json", str(path)],
        check=True, capture_output=True, text=True)
    return [(s["codec_type"], s.get("disposition", {}).get("default"))
            for s in json.loads(out.stdout)["streams"]]


def _tone_energy(path, freq):
    """Goertzel energy at `freq` in the decoded mono track."""
    raw = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(path), "-ac", "1",
         "-ar", "8000", "-f", "s16le", "-"],
        check=True, capture_output=True).stdout
    samples = struct.unpack(f"<{len(raw) // 2}h", raw)
    re = sum(s * math.cos(2 * math.pi * freq * i / 8000)
             for i, s in enumerate(samples))
    im = sum(s * math.sin(2 * math.pi * freq * i / 8000)
             for i, s in enumerate(samples))
    return re * re + im * im


def test_loudness_cache_is_per_stream(media):
    from showproof._videofix.analyze import (
        measure_loudness, silences_and_loudness)
    from showproof._videofix.probe import probe
    path = str(media / "loud0_quietdef.mp4")
    info = probe(path)
    assert info.audio_stream_ordinal == 1
    assert info.audio_stream_index == 2
    default = measure_loudness(path)
    assert float(default["input_i"]) < -45  # quiet default track
    # Explicit loud track 0 (absolute index 1): its own loudness,
    # not the cached default measurement.
    _silences, loud = silences_and_loudness(
        path, duration=3, audio_stream_index=1)
    assert float(loud["input_i"]) > float(default["input_i"]) + 15
    # And the default measurement is still the quiet one after.
    assert float(measure_loudness(path)["input_i"]) < -45


def test_score_judges_default_and_records_track(media, tmp_path):
    from showproof.checks import run_checks
    _copy(media, tmp_path, "loud0_quietdef.mp4")
    claim = parse_claim({"task": "t", "checks": [
        {"type": "video-score", "path": "loud0_quietdef.mp4",
         "min_score": 1},
        {"type": "video-score", "path": "loud0_quietdef.mp4",
         "min_score": 1, "audio_stream": 0},
        {"type": "audio", "path": "loud0_quietdef.mp4",
         "not_silent": True}]})
    claim.base_dir = str(tmp_path)
    by_default, explicit, audio = run_checks(claim)
    assert by_default.evidence["audio_stream"] == 1
    assert by_default.evidence["audio_stream_index"] == 2
    assert by_default.evidence["audio_streams"] == 2
    loudness = {c["name"]: c for c in by_default.evidence["checks"]}
    assert loudness["loudness"]["status"] == "fail"  # quiet default
    assert explicit.evidence["audio_stream"] == 0
    loudness0 = {c["name"]: c for c in explicit.evidence["checks"]}
    assert float(loudness0["loudness"]["detail"].split()[0]) > -35
    assert audio.evidence["audio_stream"] == 1
    assert audio.evidence["audio_stream_index"] == 2
    assert audio.evidence["audio_stream_is_default"] is True
    with pytest.raises(ClaimError):
        parse_claim({"task": "t", "checks": [
            {"type": "video-score", "path": "x.mp4", "min_score": 1,
             "audio_stream": -1}]})


@pytest.mark.parametrize("name", ["loud0_quietdef.mp4",
                                  "silent0_quietdef.mp4"])
def test_fix_loudnorms_default_track_and_preserves_flag(
        media, tmp_path, name):
    _copy(media, tmp_path, name)
    before = _sha(tmp_path / name)
    claim = _claim(tmp_path, [
        {"type": "video", "path": name, "width": 270, "height": 480},
        {"type": "audio", "path": name, "not_silent": True,
         "min_lufs": -16, "max_lufs": -12}])
    report = fix_claim(claim)
    assert report["after"]["verdict"] == "PASS", report
    after_audio = report["after"]["checks"][1]
    # Recheck still judges track 1 (the default), now at target --
    # not the swapped-in track 0.
    assert after_audio["evidence"]["audio_stream"] == 1
    assert -16 <= after_audio["evidence"]["integrated_lufs"] <= -12
    entry = report["fixes"][0]
    assert entry["audio_stream"] == 1
    assert entry["loudnorm_track"] == 1
    assert _dispositions(entry["fixed_path"]) == [
        ("video", 1), ("audio", 0), ("audio", 1)]
    assert _sha(tmp_path / name) == before  # original untouched


def test_fix_explicit_track_keeps_default_flag_and_score_honest(
        media, tmp_path):
    name = _copy(media, tmp_path, "quiet0_quieterdef.mp4")
    claim = _claim(tmp_path, [
        {"type": "video", "path": name, "width": 270, "height": 480},
        {"type": "audio", "path": name, "audio_stream": 0,
         "min_lufs": -16, "max_lufs": -12,
         "max_true_peak_db": -1}])
    report = fix_claim(claim)
    assert report["after"]["verdict"] == "PASS", report
    entry = report["fixes"][0]
    assert entry["loudnorm_track"] == 0
    assert _dispositions(entry["fixed_path"]) == [
        ("video", 1), ("audio", 0), ("audio", 1)]
    # Score judges the (still quiet) default track: fixing the
    # explicit track must not inflate score_after via a default
    # reset (it read 47 -> 95 before).
    assert entry["score_after"] <= entry["score_before"] + 5


def test_fix_audio_only_keeps_default_track_content(media, tmp_path):
    name = _copy(media, tmp_path, "loud0_quietdef.mka")
    before = _sha(tmp_path / name)
    claim = _claim(tmp_path, [
        {"type": "audio", "path": name, "not_silent": True,
         "min_lufs": -16, "max_lufs": -12}])
    report = fix_claim(claim)
    assert report["after"]["verdict"] == "PASS", report
    fixed = report["fixes"][0]["fixed_path"]
    # Kept content is the 660Hz default track, not loud 440Hz.
    assert _tone_energy(fixed, 660) > 10 * _tone_energy(fixed, 440)
    assert _sha(tmp_path / name) == before


def test_fix_audio_only_explicit_track_remapped(media, tmp_path):
    name = _copy(media, tmp_path, "louddef_quiet1.mka")
    claim = _claim(tmp_path, [
        {"type": "audio", "path": name, "audio_stream": 1,
         "min_lufs": -16, "max_lufs": -12}])
    report = fix_claim(claim)
    assert report["after"]["verdict"] == "PASS", report
    fixed_claim = json.loads(
        open(report["fixed_claim_file"]).read())
    assert fixed_claim["checks"][0]["audio_stream"] == 0
    assert any("remapped to 0" in n for n in report["notes"])
    fixed = report["fixes"][0]["fixed_path"]
    assert _tone_energy(fixed, 660) > 10 * _tone_energy(fixed, 440)


def test_fix_conflicting_claimed_tracks(media, tmp_path):
    # Track 0 claimed in a window it already meets, track 1
    # claimed at feed norm and failing: fix the failing track,
    # leave the passing one (and its window) alone.
    name = _copy(media, tmp_path, "loud0_quietdef.mp4")
    claim = _claim(tmp_path, [
        {"type": "video", "path": name, "width": 270, "height": 480},
        {"type": "audio", "path": name, "audio_stream": 0,
         "min_lufs": -32, "max_lufs": -22},
        {"type": "audio", "path": name, "audio_stream": 1,
         "min_lufs": -16, "max_lufs": -12}])
    report = fix_claim(claim)
    assert report["after"]["verdict"] == "PASS", report
    assert report["fixes"][0]["loudnorm_track"] == 1


def test_fix_both_claimed_tracks_failing_is_honest(media, tmp_path):
    name = _copy(media, tmp_path, "loud0_quietdef.mp4")
    claim = _claim(tmp_path, [
        {"type": "video", "path": name, "width": 270, "height": 480},
        {"type": "audio", "path": name, "audio_stream": 0,
         "min_lufs": -16, "max_lufs": -12},
        {"type": "audio", "path": name, "audio_stream": 1,
         "min_lufs": -16, "max_lufs": -12}])
    report = fix_claim(claim)
    # One loudnorm pass repairs one track; the other still fails
    # and the report says so instead of intersecting targets.
    assert report["after"]["verdict"] == "FAIL", report
    passed = [c["passed"] for c in report["after"]["checks"][1:]]
    assert passed.count(True) == 1
    assert any("several audio tracks" in n
               for n in report["fixes"][0]["notes"])


def test_target_bounds_do_not_intersect_across_tracks():
    checks = [
        {"type": "audio", "audio_stream": 0,
         "min_lufs": -24, "max_lufs": -22},
        {"type": "audio", "audio_stream": 1,
         "min_lufs": -16, "max_lufs": -12}]
    assert fix_mod._target_lufs(checks, selected=0) == -23.0
    assert fix_mod._target_lufs(checks, selected=1) == -14.0
    assert fix_mod._audio_stream_index(checks) == 0
    assert fix_mod._audio_stream_index(
        [{"type": "audio"}],
        summary={"audio_default_ordinal": 1}) == 1


def test_dead_air_scan_follows_claimed_track(media, tmp_path):
    # Gap only on the default track; claim judges track 0 and
    # PASSes: fix must not cut track 0's continuous sound.
    name = _copy(media, tmp_path, "gapdef.mp4")
    claim = _claim(tmp_path, [
        {"type": "video", "path": name, "width": 270, "height": 480},
        {"type": "audio", "path": name, "audio_stream": 0,
         "not_silent": True}])
    report = fix_claim(claim)
    assert report["before"]["verdict"] == "PASS", report
    assert report["changed"] is False, report
    assert not list(tmp_path.glob("*.fixed*"))


def test_dead_air_on_claimed_track_is_cut(media, tmp_path):
    # Gap only on claimed track 0 behind a continuous default:
    # the PASS-claim scan must still find and cut it.
    name = _copy(media, tmp_path, "gap0.mp4")
    claim = _claim(tmp_path, [
        {"type": "video", "path": name, "width": 270, "height": 480},
        {"type": "audio", "path": name, "audio_stream": 0,
         "not_silent": True}])
    report = fix_claim(claim)
    assert report["changed"] is True, report
    entry = report["fixes"][0]
    assert entry["duration_after"] < entry["duration_before"] - 1.5
    assert report["after"]["verdict"] == "PASS", report


def test_frozen_picture_fix_fails_honestly(media, tmp_path):
    name = _copy(media, tmp_path, "frozen.mp4")
    # profile sfx forces the vendored scoring engine (an external
    # slopgone, when installed, is preferred for speech and its
    # frozen leg is its own contract).
    claim = _claim(tmp_path, [
        {"type": "video-score", "path": name, "min_score": 85,
         "profile": "sfx"},
        {"type": "audio", "path": name, "min_lufs": -16,
         "max_lufs": -12}])
    report = fix_claim(claim)
    # Loudness is repaired; frozen frames cannot be invented, so
    # the after verdict stays FAIL with the leg named.
    assert report["after"]["verdict"] == "FAIL", report
    score_check = report["after"]["checks"][0]
    legs = {c["name"]: c["status"]
            for c in score_check["evidence"]["checks"]}
    assert legs["frozen-frames"] == "fail"
    assert legs["loudness"] == "pass"


def test_fix_on_fixed_claim_is_noop(media, tmp_path):
    name = _copy(media, tmp_path, "loud0_quietdef.mp4")
    claim = _claim(tmp_path, [
        {"type": "video", "path": name, "width": 270, "height": 480},
        {"type": "audio", "path": name, "min_lufs": -16,
         "max_lufs": -12}])
    first = fix_claim(claim)
    assert first["after"]["verdict"] == "PASS", first
    second = fix_claim(first["fixed_claim_file"])
    assert second["before"]["verdict"] == "PASS", second
    assert second["changed"] is False, second
    assert not list(tmp_path.glob("*.fixed-2*"))


def test_codec_reencode_noted_without_pin(media, tmp_path):
    name = _copy(media, tmp_path, "mpeg4.mp4")
    claim = _claim(tmp_path, [
        {"type": "video", "path": name, "width": 270, "height": 480},
        {"type": "audio", "path": name, "min_lufs": -16,
         "max_lufs": -12}])
    report = fix_claim(claim)
    assert report["after"]["verdict"] == "PASS", report
    assert any("re-encoded to h264/aac" in n
               for n in report["fixes"][0]["notes"])


def test_static_score_cap_applies_to_external_engine_result():
    from showproof.checks import _cap_static_score
    result = {"score": 85, "grade": "post-ready", "checks": [
        {"name": "frozen-frames", "status": "fail"},
        {"name": "visual-change", "status": "fail"}]}
    capped = _cap_static_score(result)
    assert capped["score"] == 84 and capped["grade"] == "close"
    moving = {"score": 95, "grade": "post-ready", "checks": [
        {"name": "frozen-frames", "status": "pass"},
        {"name": "visual-change", "status": "fail"}]}
    assert _cap_static_score(moving)["score"] == 95


def test_vendored_fix_track_validation_and_caption_remap(media):
    from showproof._videofix.analyze import Analysis, Segment
    from showproof._videofix.captions import Word
    from showproof._videofix.fix import (
        FixOptions, fix, keep_segments, remap_words)
    from showproof._videofix.probe import probe
    assert FixOptions().loudnorm_track is None  # judged track
    info = probe(str(media / "loud0_quietdef.mp4"))
    with pytest.raises(ValueError):
        fix(Analysis(info=info), str(media / "nope.mp4"),
            FixOptions(loudnorm_track=5))
    # Caption timing across a cut: straddling word clamps to the
    # cut edge, gap word drops, later word shifts by the cut.
    keeps = keep_segments(
        Analysis(info=info, silences=[Segment(1, 2)]), FixOptions())
    words = remap_words([Word(0.5, 1.5, "straddle"),
                         Word(1.2, 1.8, "gap"),
                         Word(2.5, 2.9, "after")], keeps)
    assert [(w.text, round(w.start, 2), round(w.end, 2))
            for w in words] == [("straddle", 0.5, 1.12),
                                ("after", 1.74, 2.14)]
