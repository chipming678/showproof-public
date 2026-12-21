"""Loop-308 adversarial video round: audio coverage + MKV spans.

Fake-PASSes exposed with synthetic media (2026-12-15):
- Audio existence was the whole has_audio/audio_codec proof in
  the plain video check: a 0.2s AAC sting under 6s of picture
  satisfied has_audio: true + audio_codec: aac + not_static,
  and a track starting at 3.98s satisfied has_audio too. The
  picture leg already failed a stream leaving a material
  head/tail uncovered; audio had no mirror leg, and scaffold /
  template claims assert has_audio whenever a track exists.
  Asserted audio must now cover the container under the same
  slack (max(0.75s, 3%)); unasserted audio stays unjudged.
- Matroska/WebM stream spans read "unknown": ffprobe reports
  no stream duration there, so every tail leg skipped and
  video_duration/audio_duration evidence was None. The muxer's
  DURATION tag holds the stream END timestamp; stream_span
  derives the span from it, shared by the video check and the
  score probe, so the .mkv twin of a short-audio/short-picture
  file fails like the .mp4.

Pinned sound: good .mp4/.mkv/.webm pass has_audio with real
span evidence, audio ending inside the slack passes, and a
short track on a claim that never mentions audio still passes
(no promise broken).
"""
import os
import shutil
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

from showproof._videofix.probe import probe, stream_span  # noqa: E402
from showproof.checks import run_checks  # noqa: E402
from showproof.claim import parse_claim  # noqa: E402

pytestmark = pytest.mark.skipif(
    not shutil.which("ffmpeg") or not shutil.which("ffprobe"),
    reason="ffmpeg/ffprobe required")


def _run(cmd):
    subprocess.run(cmd, check=True, capture_output=True, text=True,
                   timeout=300)


def _check(media, check):
    claim = parse_claim({"task": "loop308", "checks": [check]})
    claim.base_dir = str(media)
    return run_checks(claim, bundle_dir=str(media / "ev"))[0]


@pytest.fixture(scope="module")
def media(tmp_path_factory):
    d = tmp_path_factory.mktemp("loop308")
    f = ["ffmpeg", "-v", "error", "-y"]
    enc = ["-c:v", "libx264", "-preset", "ultrafast", "-crf", "30",
           "-pix_fmt", "yuv420p", "-c:a", "aac"]

    def make(name, v_dur, a_dur, offset=0):
        cmd = f + ["-f", "lavfi", "-i",
                   f"testsrc2=size=360x640:rate=30:duration={v_dur}"]
        if offset:
            cmd += ["-itsoffset", str(offset)]
        cmd += ["-f", "lavfi", "-i", f"sine=duration={a_dur}",
                "-map", "0:v", "-map", "1:a"] + enc + [str(d / name)]
        _run(cmd)

    make("good.mp4", 3, 3)
    make("tiny_audio.mp4", 6, 0.2)
    make("late_audio.mp4", 6, 2, offset=4)
    make("slack_audio.mp4", 6, 5.4)   # ends 0.6s early: legal
    make("short_pic.mp4", 1, 6)
    for src, dst in (("good.mp4", "good.mkv"),
                     ("tiny_audio.mp4", "tiny_audio.mkv"),
                     ("short_pic.mp4", "short_pic.mkv")):
        _run(f + ["-i", str(d / src), "-c", "copy", str(d / dst)])
    _run(f + ["-i", str(d / "good.mp4"), "-c:v", "libvpx-vp9",
              "-deadline", "realtime", "-b:v", "400k",
              "-c:a", "libopus", str(d / "good.webm")])
    return d


def test_stream_span_duration_tag_units():
    # Tag is the END timestamp: start 5 + tag 65.5 = 60.5s span.
    assert stream_span(
        {"start_time": "5.0",
         "tags": {"DURATION": "00:01:05.500000000"}}, 0) == (5.0, 60.5)
    # Container offset (Matroska end-timestamp clock) cancels.
    assert stream_span(
        {"start_time": "3605",
         "tags": {"duration": "01:00:06.000000000"}},
        3600) == (5.0, 1.0)
    # A reported stream duration wins over the tag.
    assert stream_span(
        {"start_time": "0", "duration": "2.5",
         "tags": {"DURATION": "00:00:09.000000000"}}, 0) == (0.0, 2.5)
    # Bogus / impossible tags stay unknown, never a guessed span.
    for tag in ("bogus", "00:00:99.0", "-1", "1:2:3:4", ""):
        assert stream_span({"tags": {"DURATION": tag}}, 0) == (0.0, 0.0)


def test_asserted_audio_must_cover_container(media):
    for name in ("tiny_audio.mp4", "tiny_audio.mkv"):
        for claim_fields in ({"has_audio": True},
                             {"audio_codec": "aac"}):
            r = _check(media, {"type": "video", "path": name,
                               "min_duration": 5, "not_static": True,
                               **claim_fields})
            assert not r.passed, (name, claim_fields, r.failures)
            assert "audio stream ends at" in " ".join(r.failures)
            # Span evidence is real on MKV too, not None.
            assert r.evidence["audio_duration"] is not None
            assert r.evidence["audio_duration"] < 0.5
            assert r.evidence["video_duration"] > 5.5
    # Late-starting asserted audio: silent head fails.
    r = _check(media, {"type": "video", "path": "late_audio.mp4",
                       "has_audio": True})
    assert not r.passed
    assert "audio stream starts at" in " ".join(r.failures)
    # Unasserted audio breaks no promise: still passes.
    r = _check(media, {"type": "video", "path": "tiny_audio.mp4",
                       "min_duration": 5, "not_static": True})
    assert r.passed, r.failures
    # Ending inside the muxing slack stays legal.
    r = _check(media, {"type": "video", "path": "slack_audio.mp4",
                       "has_audio": True, "not_static": True})
    assert r.passed, r.failures


def test_good_containers_pass_with_span_evidence(media):
    for name in ("good.mp4", "good.mkv", "good.webm"):
        r = _check(media, {"type": "video", "path": name,
                           "has_audio": True, "not_static": True})
        assert r.passed, (name, r.failures)
        assert r.evidence["video_duration"] > 2.5
        assert r.evidence["audio_duration"] > 2.5


def test_short_picture_mkv_tail_leg_runs(media):
    r = _check(media, {"type": "video", "path": "short_pic.mkv",
                       "min_duration": 5, "has_audio": True,
                       "frame_at": 0.5})
    assert not r.passed
    assert "video stream ends at" in " ".join(r.failures)
    assert r.evidence["video_duration"] < 1.5


def test_probe_mkv_spans(media):
    info = probe(str(media / "tiny_audio.mkv"))
    assert info.video_duration > 5.5
    assert 0 < info.audio_duration < 0.5
    info = probe(str(media / "good.webm"))
    assert info.video_duration > 2.5
    assert info.audio_duration > 2.5
