"""Loop-92 adversarial video round 4 regressions.

Fake-PASSes exposed with synthetic media (2026-12-15):
- video-score judged only the frames/samples that exist: a
  1.5s picture under 6s of audio, a 1s audio track under 6s of
  picture, a picture starting at t=4, and a file truncated at
  55% (ffmpeg decodes the prefix, exit 0) all scored 100
  post-ready. The stream-coverage leg now judges probe stream
  spans plus the end timestamp each leg decoded to, and caps
  the score when the tail is uncovered/unverified.
- Matroska/ASF report the END timestamp as format duration: a
  6s clip at a 3600s offset probed as 3606s, satisfying
  min_duration 3000 and sending sample seeks past the picture
  (a legit offset capture false-failed sampling). Duration is
  the container span, format-scoped (MPEG-TS already spans).
- audio_codec/channels judged the FIRST audio stream: a loud
  non-default AAC track satisfied the claim while players
  played the silent default Opus track. The disposition-
  default audio stream is judged and decoded everywhere.
- a Matroska file renamed .mp4 (and H.264 named .webm)
  satisfied the video spec; a known extension must now match
  the actual container, as the audio check already required.
- a 45-degree displaymatrix claimed the unrotated aspect;
  display dims are the rotated bounding box. An avg_frame_rate
  past any camera (timebase in disguise) read as a real rate.

Pinned deliberate limit: not_static proves structural change
somewhere across the samples, so a moving head over a long
textured end-card passes it; the score's frozen-frames leg is
the tail proof.
"""
import os
import shutil
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

from showproof._videofix.analyze import Analysis  # noqa: E402
from showproof._videofix.probe import (  # noqa: E402
    MediaInfo, container_span, probe, selected_audio_stream)
from showproof._videofix.score import score  # noqa: E402
from showproof.checks import (  # noqa: E402
    _cap_static_score, _display_dimensions, _frame_rate,
    _video_extension_mismatch, run_checks)
from showproof.claim import parse_claim  # noqa: E402

pytestmark = pytest.mark.skipif(
    not shutil.which("ffmpeg") or not shutil.which("ffprobe"),
    reason="ffmpeg/ffprobe required")


def _run(cmd):
    subprocess.run(cmd, check=True, capture_output=True, text=True,
                   timeout=300)


@pytest.fixture(scope="module")
def media(tmp_path_factory):
    d = tmp_path_factory.mktemp("loop92")
    f = ["ffmpeg", "-v", "error", "-y"]
    enc = ["-c:v", "libx264", "-preset", "ultrafast",
           "-pix_fmt", "yuv420p", "-c:a", "aac"]
    # Post-ready control: 720x1280 moving, loudness at the norm.
    # Swarm3 caps: testsrc+sine caps at 64, so the clean control
    # is a moving box + speech-like bursts.
    _run(f + ["-f", "lavfi", "-i",
              "color=c=0x223344:size=720x1280:rate=30:duration=4",
              "-f", "lavfi", "-i",
              "color=c=0xE8B04B:size=300x300:rate=30:duration=4",
              "-f", "lavfi", "-i", "aevalsrc=(0.45+0.3*sin(2*PI*3*t))*sin(2*PI*(140+60*sin(2*PI*0.7*t))*t)*lt(mod(t\\,1.0)\\,0.93):s=48000:d=4",
              "-filter_complex",
              "[0][1]overlay=x='50+90*t':y=400[v]",
              "-map", "[v]", "-map", "2:a"] + enc
         + ["-af", "loudnorm=I=-14:TP=-2",
            "-movflags", "+faststart", str(d / "good.mp4")])
    # Same picture, audio ends at 1s; same audio, picture 1s.
    _run(f + ["-i", str(d / "good.mp4"),
              "-f", "lavfi", "-i", "sine=frequency=440:duration=1",
              "-map", "0:v", "-map", "1:a", "-c:v", "copy",
              "-c:a", "aac", "-af", "loudnorm=I=-14:TP=-2",
              str(d / "audioshort.mp4")])
    # Trim the picture stream itself to ~1s by re-muxing packets
    # only up to 1s of video under the full audio.
    _run(f + ["-i", str(d / "good.mp4"), "-map", "0:v",
              "-c:v", "copy", "-t", "1", str(d / "pic1.mp4")])
    _run(f + ["-i", str(d / "pic1.mp4"), "-i", str(d / "good.mp4"),
              "-map", "0:v", "-map", "1:a", "-c", "copy",
              str(d / "videoshort.mp4")])
    # Truncated at 55%: header still claims the full duration.
    data = (d / "good.mp4").read_bytes()
    (d / "trunc.mp4").write_bytes(data[:int(len(data) * 0.55)])
    # Timestamp-offset Matroska (duration field = end timestamp).
    _run(f + ["-i", str(d / "good.mp4"), "-c", "copy",
              "-output_ts_offset", "3600", str(d / "offset.mkv")])
    # Loud non-default AAC, silent default Opus.
    _run(f + ["-f", "lavfi", "-i",
              "testsrc2=size=360x640:rate=30:duration=3",
              "-f", "lavfi", "-i", "sine=frequency=440:duration=3",
              "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo",
              "-map", "0:v", "-map", "1:a", "-map", "2:a",
              "-c:v", "libx264", "-preset", "ultrafast",
              "-pix_fmt", "yuv420p", "-c:a:0", "aac",
              "-c:a:1", "libopus", "-disposition:a:0", "0",
              "-disposition:a:1", "default", "-t", "3",
              str(d / "multiaudio.mkv")])
    shutil.copy(d / "multiaudio.mkv", d / "renamed.mp4")
    shutil.copy(d / "multiaudio.mkv", d / "renamed.webm")
    # Moving 1s head, textured still end-card for 3s.
    _run(f + ["-f", "lavfi", "-i",
              "smptehdbars=size=360x640:rate=1:duration=1",
              "-frames:v", "1", "-q:v", "3", str(d / "still.jpg")])
    _run(f + ["-f", "lavfi", "-i",
              "testsrc2=size=360x640:rate=30:duration=4",
              "-loop", "1", "-i", str(d / "still.jpg"),
              "-filter_complex",
              "[1:v]scale=360:640,fps=30[card];"
              "[0:v][card]overlay=enable='gte(t,1)'[v]",
              "-map", "[v]", "-c:v", "libx264", "-preset",
              "ultrafast", "-pix_fmt", "yuv420p", "-t", "4",
              str(d / "endcard.mp4")])
    return d


def _check(media, check):
    claim = parse_claim({"task": "loop92", "checks": [check]})
    claim.base_dir = str(media)
    return run_checks(claim, bundle_dir=str(media / "ev"))[0]


def _coverage(result):
    return next(c for c in result.evidence["checks"]
                if c["name"] == "stream-coverage")


def test_good_video_scores_post_ready(media):
    r = _check(media, {"type": "video-score", "path": "good.mp4",
                       "min_score": 85, "captions_burned": True})
    assert r.passed, r.failures
    assert _coverage(r)["status"] == "pass", _coverage(r)


@pytest.mark.parametrize("name", ["audioshort.mp4",
                                  "videoshort.mp4", "trunc.mp4"])
def test_uncovered_tail_cannot_score_post_ready(media, name):
    r = _check(media, {"type": "video-score", "path": name,
                       "min_score": 85, "captions_burned": True})
    assert not r.passed, (name, r.evidence.get("score"))
    assert r.evidence["score"] <= 64, r.evidence["score"]
    assert _coverage(r)["status"] == "fail", _coverage(r)


def test_external_result_without_coverage_leg_caps():
    # An external engine predating stream-coverage reports no
    # leg at all; absence must cap like failure, never pass
    # post-ready with the tail unverified.
    for via in ("import", "cli"):
        result = _cap_static_score({
            "score": 100, "grade": "post-ready", "via": via,
            "checks": [{"name": "loudness", "status": "pass",
                        "detail": "x"}]})
        assert result["score"] == 64, via
    # Vendored results always carry the leg; a minimal vendored
    # dict is not second-guessed here.
    result = _cap_static_score({
        "score": 100, "grade": "post-ready", "via": "vendored",
        "checks": []})
    assert result["score"] == 100


def test_offset_container_duration_is_the_span(media):
    info = probe(str(media / "offset.mkv"))
    assert 3.5 < info.duration < 4.5, info.duration
    r = _check(media, {"type": "video", "path": "offset.mkv",
                       "min_duration": 3, "max_duration": 5})
    assert r.passed, r.failures
    assert r.evidence["duration"] < 5
    r = _check(media, {"type": "video", "path": "offset.mkv",
                       "min_duration": 3000})
    assert not r.passed
    assert any("duration" in x for x in r.failures), r.failures


def test_container_span_is_format_scoped():
    def data(fmt, duration, start):
        return {"format": {"format_name": fmt,
                           "duration": str(duration),
                           "start_time": str(start)}}
    assert container_span(data("matroska,webm", 3606, 3600)) == 6
    assert container_span(data("asf", 3606, 3600)) == 6
    # MPEG-TS / MP4 already report a span; never subtract.
    assert container_span(data("mpegts", 6.01, 3601.4)) == 6.01
    assert container_span(
        data("mov,mp4,m4a,3gp,3g2,mj2", 6.01, 3600)) == 6.01
    assert container_span(data("matroska,webm", 6, 0)) == 6
    assert container_span({"format": {}}) == 0.0
    assert container_span(data("matroska,webm", "nan", 5)) == 0.0


def test_default_audio_stream_is_the_judged_stream(media):
    info = probe(str(media / "multiaudio.mkv"))
    assert info.audio_codec == "opus", info.audio_codec
    assert info.audio_stream_index == 2
    r = _check(media, {"type": "video", "path": "multiaudio.mkv",
                       "audio_codec": "aac"})
    assert not r.passed, r.evidence
    assert r.evidence["audio_codec"] == "opus"
    assert r.evidence["audio_stream_count"] == 2
    r = _check(media, {"type": "video", "path": "multiaudio.mkv",
                       "audio_codec": "opus"})
    assert r.passed, r.failures


def test_selected_audio_stream_rule():
    def stream(index, default=0):
        return {"index": index, "codec_type": "audio",
                "disposition": {"default": default}}
    assert selected_audio_stream(
        {"streams": [stream(1), stream(2)]})["index"] == 1
    assert selected_audio_stream(
        {"streams": [stream(1), stream(2, default=1)]})["index"] == 2
    assert selected_audio_stream({"streams": []}) is None


@pytest.mark.parametrize("name", ["renamed.mp4", "renamed.webm"])
def test_extension_must_match_container(media, name):
    r = _check(media, {"type": "video", "path": name,
                       "min_duration": 2})
    assert not r.passed, r.evidence
    assert any("named" in x for x in r.failures), r.failures
    assert r.evidence["container_format"] == "matroska,webm"


def test_extension_mismatch_units():
    assert _video_extension_mismatch(
        "a.mp4", "mov,mp4,m4a,3gp,3g2,mj2", "vp9") is None
    assert _video_extension_mismatch(
        "a.mkv", "matroska,webm", "h264") is None
    assert _video_extension_mismatch(
        "a.webm", "matroska,webm", "vp9") is None
    assert _video_extension_mismatch(
        "a.webm", "matroska,webm", "h264") is not None
    assert _video_extension_mismatch(
        "a.mp4", "matroska,webm", "h264") is not None
    # Unknown extension / unknown format: no invented failure.
    assert _video_extension_mismatch("a.xyz", "matroska,webm",
                                     "h264") is None
    assert _video_extension_mismatch("a.mp4", "", "h264") is None


def test_rotation_display_box():
    def stream(rotation):
        return {"side_data_list": [{"rotation": rotation}]}
    assert _display_dimensions(stream(0), 640, 360) == (640, 360)
    assert _display_dimensions(stream(90), 640, 360) == (360, 640)
    assert _display_dimensions(stream(-90), 640, 360) == (360, 640)
    assert _display_dimensions(stream(180), 640, 360) == (640, 360)
    assert _display_dimensions(stream(270), 640, 360) == (360, 640)
    w, h = _display_dimensions(stream(45), 640, 360)
    assert w == h == 707, (w, h)
    info = MediaInfo(path="x", width=640, height=360, rotation=45)
    assert abs(info.aspect - 1.0) < 0.01, info.aspect
    assert not info.is_vertical


def test_frame_rate_timebase_cap():
    assert _frame_rate({"avg_frame_rate": "90000/1",
                        "r_frame_rate": "30/1"}) == 30
    assert _frame_rate({"avg_frame_rate": "90000/1",
                        "r_frame_rate": "90000/1"}) == 0.0
    assert _frame_rate({"avg_frame_rate": "30000/1001"}) == \
        pytest.approx(29.97, abs=0.01)


def _analysis(**kw):
    info = MediaInfo(path="x", duration=kw.pop("duration", 6),
                     width=720, height=1280, fps=30,
                     has_audio=True, has_video=True,
                     video_duration=kw.pop("video_duration", 0.0),
                     audio_duration=kw.pop("audio_duration", 0.0),
                     video_start=kw.pop("video_start", 0.0),
                     audio_start=kw.pop("audio_start", 0.0))
    return Analysis(info=info, **kw)


def _cov(result):
    return next(c for c in result["checks"]
                if c["name"] == "stream-coverage")


def test_score_coverage_synthetic():
    loud = {"input_i": "-14", "input_tp": "-2"}
    # Decoded prefix only (truncated): capped below "close".
    result = score(_analysis(loudness=loud, peak_db=-2.0,
                             video_decoded_seconds=3.3,
                             audio_decoded_seconds=3.3),
                   captions_burned=True)
    assert _cov(result)["status"] == "fail"
    assert result["score"] <= 64, result["score"]
    # Late picture start from probe spans alone.
    result = score(_analysis(loudness=loud, peak_db=-2.0,
                             video_start=4.0, video_duration=2.0,
                             audio_duration=6.0),
                   captions_burned=True)
    assert _cov(result)["status"] == "fail"
    assert result["score"] <= 64
    # Full coverage passes; small muxing slack stays legal.
    result = score(_analysis(loudness=loud, peak_db=-2.0,
                             video_duration=5.6,
                             audio_duration=5.5),
                   captions_burned=True)
    assert _cov(result)["status"] == "pass", _cov(result)
    # Nothing measured: skip, never a vacuous pass.
    result = score(_analysis(loudness=loud, peak_db=-2.0),
                   captions_burned=True)
    assert _cov(result)["status"] == "skip", _cov(result)


def test_not_static_endcard_limit_pinned(media):
    # Deliberate limit: structural change somewhere across the
    # samples passes not_static even with a 3s static tail; the
    # score's frozen-frames leg is the tail proof.
    r = _check(media, {"type": "video", "path": "endcard.mp4",
                       "not_static": True, "min_duration": 3})
    assert r.passed, r.failures
    assert r.evidence["structural_motion"]["moving"] is True
