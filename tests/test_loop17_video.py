"""Loop-17 adversarial video/audio check-side regressions.

Fake-PASSes exposed with synthetic media (2026-12-15):
- cover art (attached_pic) satisfying the video check; its
  r_frame_rate timebase reading as fps 90000;
- anamorphic SAR ignored by aspect + score format (coded 9:16
  SAR 2:1 displays landscape, scored 100);
- freezedetect emitting no freeze_end at EOF, so a fully static
  video scored 0% frozen;
- temporal grain over a static frame faking motion (sfx score 91);
- picture covering only part of the container (starts at t=5,
  or ends early under long audio) satisfying min_duration;
- 92%-black video with textured flashes at the sample points;
- ultrasonic/infrasonic tones passing not_silent + LUFS bounds
  while inaudible; antiphase mono cancellation unrecorded.
"""
import os
import shutil
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

from showproof._videofix.analyze import (  # noqa: E402
    Analysis, Segment, _parse_freezes, detect_freezes, detect_motion)
from showproof._videofix.probe import MediaInfo  # noqa: E402
from showproof._videofix.score import score  # noqa: E402
from showproof.checks import _display_dimensions, _frame_rate, run_checks  # noqa: E402
from showproof.claim import parse_claim  # noqa: E402

pytestmark = pytest.mark.skipif(
    not shutil.which("ffmpeg") or not shutil.which("ffprobe"),
    reason="ffmpeg/ffprobe required")


def _run(cmd):
    subprocess.run(cmd, check=True, capture_output=True, text=True,
                   timeout=300)


@pytest.fixture(scope="module")
def media(tmp_path_factory):
    d = tmp_path_factory.mktemp("loop17")
    f = ["ffmpeg", "-v", "error", "-y"]
    # Detailed still used as cover art / static frame.
    _run(f + ["-f", "lavfi", "-i",
              "testsrc2=size=360x640:rate=1:duration=1",
              "-frames:v", "1", "-q:v", "3", str(d / "cover.jpg")])
    _run(f + ["-f", "lavfi", "-i", "sine=frequency=440:duration=4",
              "-i", str(d / "cover.jpg"), "-map", "0:a", "-map", "1:v",
              "-c:a", "libmp3lame", "-c:v", "copy",
              "-disposition:v", "attached_pic", "-id3v2_version", "3",
              str(d / "cover.mp3")])
    # Coded 180x320 SAR 2:1 -> displays 360x320.
    _run(f + ["-f", "lavfi", "-i",
              "testsrc2=size=180x320:rate=30:duration=3",
              "-f", "lavfi", "-i", "sine=frequency=440:duration=3",
              "-vf", "setsar=2/1", "-c:v", "libx264", "-preset",
              "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac",
              "-shortest", str(d / "sar.mp4")])
    # Fully static detailed frame + continuous tone.
    _run(f + ["-loop", "1", "-i", str(d / "cover.jpg"),
              "-f", "lavfi", "-i", "sine=frequency=440:duration=6",
              "-vf", "scale=360:640,fps=30", "-c:v", "libx264",
              "-preset", "ultrafast", "-pix_fmt", "yuv420p",
              "-c:a", "aac", "-t", "6", str(d / "static.mp4")])
    # Same static frame under heavy temporal grain.
    _run(f + ["-loop", "1", "-i", str(d / "cover.jpg"),
              "-f", "lavfi", "-i", "sine=frequency=440:duration=6",
              "-vf", "scale=360:640,fps=30,noise=alls=40:allf=t",
              "-c:v", "libx264", "-preset", "ultrafast", "-crf", "18",
              "-pix_fmt", "yuv420p", "-c:a", "aac", "-t", "6",
              str(d / "noise.mp4")])
    # Genuinely moving picture (motion control).
    _run(f + ["-f", "lavfi", "-i",
              "testsrc2=size=360x640:rate=30:duration=4",
              "-c:v", "libx264", "-preset", "ultrafast",
              "-pix_fmt", "yuv420p", str(d / "moving.mp4")])
    # Picture only 3s, starting at t=5, under 8s of audio.
    _run(f + ["-itsoffset", "5", "-f", "lavfi", "-i",
              "testsrc2=size=180x320:rate=30:duration=3",
              "-f", "lavfi", "-i", "sine=frequency=440:duration=8",
              "-map", "0:v", "-map", "1:a", "-c:v", "libx264",
              "-preset", "ultrafast", "-pix_fmt", "yuv420p",
              "-c:a", "aac", str(d / "offset.mp4")])
    # Mostly black; textured flashes at 1/2/4/6s of 8s only.
    _run(f + ["-f", "lavfi", "-i",
              "color=black:size=180x320:rate=30:duration=8",
              "-f", "lavfi", "-i",
              "testsrc2=size=180x320:rate=30:duration=8",
              "-f", "lavfi", "-i", "sine=frequency=440:duration=8",
              "-filter_complex",
              "[0:v][1:v]overlay=enable='between(t,0.9,1.1)"
              "+between(t,1.9,2.1)+between(t,3.9,4.1)"
              "+between(t,5.9,6.1)'",
              "-c:v", "libx264", "-preset", "ultrafast",
              "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest",
              str(d / "blackgamed.mp4")])
    # Inaudible / mono-silent audio, all loud on the meters.
    _run(f + ["-f", "lavfi", "-i",
              "sine=frequency=19000:sample_rate=48000:duration=3",
              "-af", "volume=7", str(d / "ultra.wav")])
    _run(f + ["-f", "lavfi", "-i",
              "sine=frequency=5:sample_rate=48000:duration=3",
              "-af", "volume=7", str(d / "infra.wav")])
    _run(f + ["-f", "lavfi", "-i", "sine=frequency=440:duration=3",
              "-af", "volume=7,pan=stereo|c0=c0|c1=-1*c0",
              str(d / "antiphase.wav")])
    # Controls: normal stereo, short click, low-but-audible tone.
    _run(f + ["-f", "lavfi", "-i", "sine=frequency=440:duration=3",
              "-af", "volume=7,pan=stereo|c0=c0|c1=c0",
              str(d / "stereo.wav")])
    _run(f + ["-f", "lavfi", "-i", "sine=frequency=440:duration=0.2",
              "-af", "volume=7", str(d / "click.wav")])
    _run(f + ["-f", "lavfi", "-i",
              "sine=frequency=40:sample_rate=48000:duration=3",
              "-af", "volume=7", str(d / "lfe.wav")])
    return d


def _check(media, check):
    claim = parse_claim({"task": "loop17", "checks": [check]})
    claim.base_dir = str(media)
    return run_checks(claim, bundle_dir=str(media / "ev"))[0]


def test_cover_art_is_not_video(media):
    r = _check(media, {"type": "video", "path": "cover.mp3",
                       "min_duration": 3, "width": 360, "height": 640,
                       "has_audio": True, "aspect_ratio": "9:16",
                       "min_fps": 24})
    assert not r.passed
    assert any("attached_pic" in x for x in r.failures), r.failures


def test_frame_rate_timebase_is_not_fps():
    cover = {"avg_frame_rate": "0/0", "r_frame_rate": "90000/1"}
    assert _frame_rate(cover) == 0.0
    assert _frame_rate({"avg_frame_rate": "30000/1001",
                        "r_frame_rate": "30/1"}) == pytest.approx(
                            29.97, abs=0.01)
    assert _frame_rate({"avg_frame_rate": "0/0",
                        "r_frame_rate": "30/1"}) == 30.0


def test_sar_counts_in_aspect(media):
    assert _display_dimensions(
        {"sample_aspect_ratio": "2:1"}, 180, 320) == (360, 320)
    r = _check(media, {"type": "video", "path": "sar.mp4",
                       "aspect_ratio": "9:16", "min_fps": 24})
    assert not r.passed
    assert r.evidence["display_width"] == 360
    assert any("aspect ratio" in x for x in r.failures), r.failures


def test_score_format_uses_display_dims():
    def fmt(info):
        result = score(Analysis(info=info), profile="sfx")
        return next(c for c in result["checks"]
                    if c["name"] == "format")
    # Coded vertical, SAR stretches it landscape.
    sar = MediaInfo(path="x", duration=6, width=720, height=1280,
                    fps=30, sample_aspect_ratio="2:1")
    assert fmt(sar)["status"] == "fail"
    # Coded vertical rotated to landscape display.
    rot = MediaInfo(path="x", duration=6, width=720, height=1280,
                    fps=30, rotation=90)
    assert fmt(rot)["status"] == "fail"
    # Coded landscape rotated to vertical display: legit phone clip.
    phone = MediaInfo(path="x", duration=6, width=1280, height=720,
                      fps=30, rotation=90)
    assert fmt(phone)["status"] == "pass"


def test_parse_freezes_closes_at_eof():
    err = "[Parsed_freezedetect_0 @ 0x0] lavfi.freezedetect.freeze_start: 0\n"
    assert _parse_freezes(err, duration=6.0) == [Segment(0.0, 6.0)]
    closed = err + ("[Parsed_freezedetect_0 @ 0x0] "
                    "lavfi.freezedetect.freeze_end: 2.5\n")
    assert _parse_freezes(closed, duration=6.0) == [Segment(0.0, 2.5)]


def test_static_video_is_frozen_and_scores_low(media):
    freezes = detect_freezes(str(media / "static.mp4"))
    assert sum(s.duration for s in freezes) > 5.0, freezes
    r = _check(media, {"type": "video-score", "path": "static.mp4",
                       "min_score": 85, "profile": "sfx"})
    assert not r.passed
    frozen = next(c for c in r.evidence["checks"]
                  if c["name"] == "frozen-frames")
    assert frozen["status"] == "fail", frozen


def test_grain_overlay_is_not_motion(media):
    active, _mean = detect_motion(str(media / "noise.mp4"))
    assert active is not None and active < 0.3, active
    active, _mean = detect_motion(str(media / "moving.mp4"))
    assert active is not None and active > 0.55, active
    r = _check(media, {"type": "video-score", "path": "noise.mp4",
                       "min_score": 85, "profile": "sfx"})
    assert not r.passed, r.evidence.get("score")


def test_picture_must_cover_container(media):
    r = _check(media, {"type": "video", "path": "offset.mp4",
                       "min_duration": 7, "aspect_ratio": "9:16"})
    assert not r.passed
    assert any("no picture for the first" in x for x in r.failures), \
        r.failures


def test_mostly_black_with_sample_flashes_fails(media):
    r = _check(media, {"type": "video", "path": "blackgamed.mp4",
                       "min_duration": 7, "aspect_ratio": "9:16"})
    assert not r.passed
    assert any("mostly blank/black" in x for x in r.failures), r.failures


@pytest.mark.parametrize("name", ["ultra.wav", "infra.wav"])
def test_out_of_band_tone_is_not_sound(media, name):
    r = _check(media, {"type": "audio", "path": name,
                       "not_silent": True, "min_lufs": -20})
    assert not r.passed
    assert any("inaudible" in x for x in r.failures), r.failures


def test_antiphase_mono_cancellation_is_evidence(media):
    # Antiphase is audible in stereo (loop-7 decision: not silence),
    # but the receipt must show it cancels in mono fold-down.
    r = _check(media, {"type": "audio", "path": "antiphase.wav",
                       "not_silent": True, "min_lufs": -20})
    assert r.passed, r.failures
    assert r.evidence["mono_peak_db"] <= -60, r.evidence


@pytest.mark.parametrize("name", ["stereo.wav", "click.wav", "lfe.wav"])
def test_audible_controls_still_pass(media, name):
    r = _check(media, {"type": "audio", "path": name,
                       "not_silent": True})
    assert r.passed, r.failures
