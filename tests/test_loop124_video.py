"""Loop-124 adversarial video round 5 regressions.

Fake-PASSes exposed with synthetic media (2026-12-15):
- Speech-profile legs SKIPPED out of the denominator when their
  input was missing: a silent clip (no audio track) and a
  captionless narrated clip both scored 100 post-ready, and a
  full soft-subtitle track scored identically to no captions.
  Missing audio now fails every speech leg; missing/failed
  captions fail and cap at 84; the judged (default else first)
  subtitle track is measured (cue union + text density over
  speech seconds), so a one-cue stub fails while a full track
  credits. captions_burned stays declared-not-measured, and the
  receipt now says which source credited captions.
- HDR (PQ/HLG/Dolby Vision) scored 100 with no leg naming it,
  while fix tonemaps HDR to SDR bt709. A zero-weight
  color-format leg fails HDR and caps at 84 (SDR scores
  unchanged); bt2020 primaries with SDR transfer only warn.
- MP4 edit-list repeat/hold/dwell segments present longer than
  the container span ffprobe reports (3s media, 6s presented,
  180 frames decoded): duration bounds, sample seeks and score
  denominators judged the span. The elst presentation is now
  parsed; a presentation materially past the span fails the
  video check and the score coverage leg (cap 64), as does a
  decode running past the span. A trim elst stays legal.
- timed_thumbnails / still_image / dependent "video" streams
  were judged as the picture when default-flagged, covering for
  a black main stream; they are excluded like attached_pic.

Pinned honest behaviour: VFR avg_frame_rate is the real average
(a burst-then-freeze file fails min_fps), a moving head over a
long end-card passes not_static but the score frozen/visual
legs cap it, and cover-art/default stream selection is unchanged.
"""
import os
import shutil
import struct
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

from showproof._videofix.analyze import Analysis  # noqa: E402
from showproof._videofix.probe import (  # noqa: E402
    MediaInfo, edit_list_presentation, probe,
    selected_subtitle_stream, selected_video_stream)
from showproof._videofix.score import score  # noqa: E402
from showproof.checks import _cap_static_score, run_checks  # noqa: E402
from showproof.claim import parse_claim  # noqa: E402
from conftest import vfr_args  # noqa: E402

pytestmark = pytest.mark.skipif(
    not shutil.which("ffmpeg") or not shutil.which("ffprobe"),
    reason="ffmpeg/ffprobe required")


def _run(cmd):
    subprocess.run(cmd, check=True, capture_output=True, text=True,
                   timeout=300)


def _patch_elst_repeat(src, dst):
    """Duplicate every track's elst segment: presentation 2x span."""
    data = bytearray(src.read_bytes())

    def find(typ):
        out, i = [], 0
        while True:
            j = data.find(typ, i)
            if j < 0:
                return out
            out.append(j - 4)
            i = j + 4

    for off in sorted(find(b"elst"), reverse=True):
        size = struct.unpack(">I", data[off:off + 4])[0]
        seg, media = struct.unpack(">Ii", data[off + 16:off + 24])
        struct.pack_into(">I", data, off + 12, 2)
        data[off + size:off + size] = struct.pack(
            ">Iihh", seg, media, 1, 0)
        struct.pack_into(">I", data, off, size + 12)
    for typ in (b"edts", b"trak"):
        for off in find(typ):
            size = struct.unpack(">I", data[off:off + 4])[0]
            if 8 < size < len(data):
                struct.pack_into(">I", data, off, size + 12)
    for off in find(b"moov"):
        size = struct.unpack(">I", data[off:off + 4])[0]
        if 8 < size < len(data):
            struct.pack_into(">I", data, off, size + 24)
    dst.write_bytes(data)


@pytest.fixture(scope="module")
def media(tmp_path_factory):
    d = tmp_path_factory.mktemp("loop124")
    f = ["ffmpeg", "-v", "error", "-y"]
    enc = ["-c:v", "libx264", "-preset", "ultrafast",
           "-pix_fmt", "yuv420p"]
    loud = ["-c:a", "aac", "-af", "loudnorm=I=-14:TP=-2"]
    # Post-ready picture+audio, no captions of any kind.
    # Swarm3 caps: testsrc+sine is a capped fake (64), so the
    # clean control is a moving box + speech-like bursts.
    pic = ["-f", "lavfi", "-i",
           "color=c=0x223344:size=720x1280:rate=30:duration=3",
           "-f", "lavfi", "-i",
           "color=c=0xE8B04B:size=300x300:rate=30:duration=3"]
    overlay = ["-filter_complex",
               "[0][1]overlay=x='50+120*t':y=400[v]"]
    _run(f + pic + ["-f", "lavfi", "-i", "aevalsrc=(0.45+0.3*sin(2*PI*3*t))*sin(2*PI*(140+60*sin(2*PI*0.7*t))*t)*lt(mod(t\\,1.0)\\,0.93):s=48000:d=3"]
         + overlay + ["-map", "[v]", "-map", "2:a"] + enc + loud
         + ["-movflags", "+faststart", str(d / "good.mp4")])
    # Same picture, no audio track at all.
    _run(f + pic + overlay + ["-map", "[v]"] + enc
         + [str(d / "silent.mp4")])
    # Soft subtitle tracks: full, one-cue stub, full-span "hi".
    (d / "full.srt").write_text(
        "1\n00:00:00,000 --> 00:00:01,500\n"
        "hello world this is the narration\n\n"
        "2\n00:00:01,500 --> 00:00:03,000\n"
        "and here is the rest of it\n")
    (d / "tiny.srt").write_text(
        "1\n00:00:00,000 --> 00:00:00,200\nhi\n")
    (d / "fake.srt").write_text(
        "1\n00:00:00,000 --> 00:00:03,000\nhi\n")
    for name in ("full", "tiny", "fake"):
        _run(f + ["-i", str(d / "good.mp4"), "-i", str(d / f"{name}.srt"),
                  "-map", "0:v", "-map", "0:a", "-map", "1:s",
                  "-c:v", "copy", "-c:a", "copy", "-c:s", "mov_text",
                  str(d / f"soft{name}.mp4")])
    # HDR PQ/bt2020, otherwise clean.
    _run(f + ["-f", "lavfi", "-i",
              "testsrc2=size=360x640:rate=30:duration=3",
              "-f", "lavfi", "-i", "sine=frequency=440:duration=3",
              "-map", "0:v", "-map", "1:a", "-c:v", "libx265",
              "-preset", "ultrafast", "-pix_fmt", "yuv420p10le",
              "-x265-params",
              "colorprim=bt2020:transfer=smpte2084:colormatrix=bt2020nc",
              "-color_primaries", "bt2020", "-color_trc", "smpte2084",
              "-colorspace", "bt2020nc"] + loud + [str(d / "hdr.mp4")])
    # Small clean clip, moov at end, for the edit-list patch.
    _run(f + ["-f", "lavfi", "-i",
              "testsrc2=size=360x640:rate=30:duration=3",
              "-f", "lavfi", "-i", "sine=frequency=440:duration=3",
              "-map", "0:v", "-map", "1:a"] + enc + loud
         + [str(d / "small.mp4")])
    _patch_elst_repeat(d / "small.mp4", d / "repeat.mp4")
    # VFR: frames only in the first 0.1s and last second.
    _run(f + ["-f", "lavfi", "-i",
              "testsrc2=size=360x640:rate=30:duration=6",
              "-vf", "select='lt(t,0.1)+gte(t,5)'", *vfr_args()]
         + enc + ["-video_track_timescale", "90000",
                  str(d / "vfrburst.mp4")])
    # Moving 1s head, textured still end-card, loud audio.
    _run(f + ["-f", "lavfi", "-i",
              "smptehdbars=size=360x640:rate=1:duration=1",
              "-frames:v", "1", "-q:v", "3", str(d / "still.jpg")])
    _run(f + ["-f", "lavfi", "-i",
              "testsrc2=size=360x640:rate=30:duration=4",
              "-loop", "1", "-i", str(d / "still.jpg"),
              "-f", "lavfi", "-i", "sine=frequency=440:duration=4",
              "-filter_complex",
              "[1:v]scale=360:640,fps=30[card];"
              "[0:v][card]overlay=enable='gte(t,1)'[v]",
              "-map", "[v]", "-map", "2:a"] + enc + loud
         + ["-t", "4", str(d / "endcard.mp4")])
    return d


def _check(media, check):
    claim = parse_claim({"task": "loop124", "checks": [check]})
    claim.base_dir = str(media)
    return run_checks(claim, bundle_dir=str(media / "ev"))[0]


def _leg(result, name):
    return next(c for c in result.evidence["checks"]
                if c["name"] == name)


def test_captionless_speech_cannot_score_post_ready(media):
    r = _check(media, {"type": "video-score", "path": "good.mp4",
                       "min_score": 85})
    assert not r.passed, r.evidence
    assert r.evidence["score"] <= 84
    assert _leg(r, "captions")["status"] == "fail"
    assert r.evidence["captions_source"] == "none"
    # Declared burned captions still credit, named as declared.
    r = _check(media, {"type": "video-score", "path": "good.mp4",
                       "min_score": 85, "captions_burned": True})
    assert r.passed, r.failures
    assert r.evidence["captions_source"] == "burned-declared"
    assert "declared, not measured" in _leg(r, "captions")["detail"]


def test_silent_speech_profile_fails_every_speech_leg(media):
    r = _check(media, {"type": "video-score", "path": "silent.mp4",
                       "min_score": 85, "captions_burned": True})
    assert not r.passed, r.evidence
    assert r.evidence["score"] < 65, r.evidence["score"]
    for name in ("hook-delay", "dead-air", "longest-gap",
                 "loudness", "true-peak", "end-tail"):
        assert _leg(r, name)["status"] == "fail", name


def test_soft_subtitle_track_is_measured(media):
    r = _check(media, {"type": "video-score", "path": "softfull.mp4",
                       "min_score": 85})
    assert r.passed, r.failures
    assert _leg(r, "captions")["status"] == "pass"
    assert r.evidence["captions_source"] == "subtitle-measured"
    assert r.evidence["subtitle_coverage"] >= 0.9
    for name in ("softtiny.mp4", "softfake.mp4"):
        r = _check(media, {"type": "video-score", "path": name,
                           "min_score": 85})
        assert not r.passed, (name, r.evidence.get("score"))
        assert r.evidence["score"] <= 84
        assert _leg(r, "captions")["status"] == "fail", name


def test_hdr_cannot_score_post_ready(media):
    r = _check(media, {"type": "video-score", "path": "hdr.mp4",
                       "min_score": 85, "captions_burned": True})
    assert not r.passed, r.evidence
    assert r.evidence["score"] <= 84
    assert _leg(r, "color-format")["status"] == "fail"
    assert r.evidence["is_hdr"] is True
    # The video check records colour honestly too.
    r = _check(media, {"type": "video", "path": "hdr.mp4",
                       "min_duration": 2})
    assert r.evidence["color_transfer"] == "smpte2084"
    assert r.evidence["is_hdr"] is True


def test_edit_list_repeat_presentation_fails(media):
    info = probe(str(media / "repeat.mp4"))
    assert info.duration < 3.5, info.duration
    assert info.edit_presentation > 5.5, info.edit_presentation
    assert edit_list_presentation(
        str(media / "small.mp4"), "mov,mp4") < 3.5
    r = _check(media, {"type": "video", "path": "repeat.mp4",
                       "max_duration": 4, "not_static": True})
    assert not r.passed, r.evidence
    assert any("edit list presents" in x for x in r.failures)
    assert r.evidence["edit_list_presentation"] > 5.5
    r = _check(media, {"type": "video-score", "path": "repeat.mp4",
                       "min_score": 85, "captions_burned": True})
    assert not r.passed, r.evidence
    assert r.evidence["score"] <= 64
    assert _leg(r, "stream-coverage")["status"] == "fail"
    # The unpatched clip (trim/priming elst only) stays legal.
    r = _check(media, {"type": "video", "path": "small.mp4",
                       "max_duration": 4, "not_static": True})
    assert r.passed, r.failures


def test_vfr_burst_fails_min_fps(media):
    r = _check(media, {"type": "video", "path": "vfrburst.mp4",
                       "min_fps": 24, "min_duration": 5})
    assert not r.passed, r.evidence
    assert r.evidence["fps"] < 10, r.evidence["fps"]
    assert any("fps" in x for x in r.failures)


def test_endcard_not_static_passes_but_score_caps(media):
    r = _check(media, {"type": "video", "path": "endcard.mp4",
                       "not_static": True, "min_duration": 3})
    assert r.passed, r.failures
    r = _check(media, {"type": "video-score", "path": "endcard.mp4",
                       "min_score": 85, "captions_burned": True})
    assert not r.passed, r.evidence
    assert r.evidence["score"] <= 84
    assert _leg(r, "frozen-frames")["status"] == "fail"


def _analysis(**kw):
    info = MediaInfo(
        path="x.mp4", duration=kw.pop("duration", 6.0),
        width=720, height=1280, fps=30.0,
        has_audio=kw.pop("has_audio", True), has_video=True,
        color_transfer=kw.pop("color_transfer", "bt709"),
        color_primaries=kw.pop("color_primaries", "bt709"),
        hdr_kind=kw.pop("hdr_kind", ""),
        edit_presentation=kw.pop("edit_presentation", 0.0),
        subtitle_stream_index=kw.pop("subtitle_stream_index", None),
        subtitle_codec=kw.pop("subtitle_codec", ""),
        video_duration=6.0, audio_duration=6.0)
    defaults = {"loudness": {"input_i": "-14", "input_tp": "-2"},
                "peak_db": -2.0, "motion_active_ratio": 0.9}
    defaults.update(kw)
    return Analysis(info=info, **defaults)


def _legs(result):
    return {c["name"]: c for c in result["checks"]}


def test_score_synthetic_legs():
    # Clean + declared captions: post-ready (control).
    r = score(_analysis(), captions_burned=True)
    assert r["score"] >= 85, r
    assert _legs(r)["color-format"]["status"] == "pass"
    # No captions at all: fail + cap, not a denominator skip.
    r = score(_analysis())
    assert _legs(r)["captions"]["status"] == "fail"
    assert r["score"] <= 84 and r["captions_source"] == "none"
    # Measured soft track: full credits, stub fails + caps.
    r = score(_analysis(subtitle_coverage=1.0, subtitle_cues=9,
                        subtitle_stream_index=2))
    assert _legs(r)["captions"]["status"] == "pass"
    assert r["score"] >= 85
    r = score(_analysis(subtitle_coverage=0.05, subtitle_cues=1,
                        subtitle_stream_index=2))
    assert _legs(r)["captions"]["status"] == "fail"
    assert r["score"] <= 84
    # Bitmap subtitle track: unverified, never credited.
    r = score(_analysis(subtitle_stream_index=2,
                        subtitle_codec="hdmv_pgs_subtitle"))
    assert _legs(r)["captions"]["status"] == "fail"
    assert r["captions_source"] == "subtitle-unmeasured"
    assert r["score"] <= 84
    # Silent speech: every speech leg fails.
    r = score(_analysis(has_audio=False, loudness={}, peak_db=None),
              captions_burned=True)
    for name in ("hook-delay", "dead-air", "longest-gap",
                 "loudness", "true-peak", "end-tail"):
        assert _legs(r)[name]["status"] == "fail", name
    assert r["score"] < 65
    # HDR flavours cap; wide-gamut SDR only warns, no cap.
    for kw in ({"color_transfer": "smpte2084"},
               {"color_transfer": "arib-std-b67"},
               {"hdr_kind": "Dolby Vision"}):
        r = score(_analysis(**kw), captions_burned=True)
        assert _legs(r)["color-format"]["status"] == "fail", kw
        assert r["score"] <= 84, kw
    r = score(_analysis(color_primaries="bt2020"),
              captions_burned=True)
    assert _legs(r)["color-format"]["status"] == "warn"
    assert r["score"] >= 85
    # Presentation past the span: coverage fail + cap 64, by
    # decoded length and by parsed edit list alike.
    r = score(_analysis(video_decoded_seconds=12.0,
                        audio_decoded_seconds=12.0),
              captions_burned=True)
    assert _legs(r)["stream-coverage"]["status"] == "fail"
    assert r["score"] <= 64
    r = score(_analysis(edit_presentation=12.0),
              captions_burned=True)
    assert _legs(r)["stream-coverage"]["status"] == "fail"
    assert r["score"] <= 64


def test_non_picture_dispositions_are_not_the_video():
    def stream(index, **disposition):
        return {"index": index, "codec_type": "video",
                "disposition": disposition}
    for flag in ("attached_pic", "timed_thumbnails",
                 "still_image", "dependent"):
        data = {"streams": [stream(0),
                            stream(1, default=1, **{flag: 1})]}
        assert selected_video_stream(data)["index"] == 0, flag
    # A plain default stream still wins (loop-54 rule intact).
    data = {"streams": [stream(0), stream(1, default=1)]}
    assert selected_video_stream(data)["index"] == 1


def test_selected_subtitle_stream_rule():
    def stream(index, default=0):
        return {"index": index, "codec_type": "subtitle",
                "disposition": {"default": default}}
    assert selected_subtitle_stream(
        {"streams": [stream(2), stream(3)]})["index"] == 2
    assert selected_subtitle_stream(
        {"streams": [stream(2), stream(3, default=1)]})["index"] == 3
    assert selected_subtitle_stream({"streams": []}) is None


def test_external_engine_caps():
    def result(captions, loudness="pass"):
        return {"score": 100, "grade": "post-ready", "checks": [
            {"name": "captions", "status": captions},
            {"name": "loudness", "status": loudness}]}
    # External skip/fail captions or skipped loudness: capped.
    assert _cap_static_score(result("skip"))["score"] == 84
    assert _cap_static_score(result("fail"))["score"] == 84
    assert _cap_static_score(
        result("pass", loudness="skip"))["score"] == 84
    # Declared burned captions + measured loudness: untouched.
    assert _cap_static_score(
        result("pass"), captions_burned=True)["score"] == 100
    # SFX profile captions skip is by design: untouched.
    assert _cap_static_score(
        result("skip"), profile="sfx")["score"] == 100
