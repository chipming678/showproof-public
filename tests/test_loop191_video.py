"""Loop-191 adversarial video round 7 regressions.

Fake-PASSes exposed with synthetic media (2026-12-15):
- Caption timing gaming: soft-subtitle coverage unioned cue
  spans regardless of where speech was, so a track whose only
  cue covered the silent second half measured 100% of speech
  captioned, and text density credited every char in the file
  (a full-span "hi" plus a 0.1s cue carrying 600 chars, or a
  post-runtime cue, passed density). Coverage is now cue time
  intersected with non-silent seconds; chars credit only the
  serialized cue portion that newly covers speech, capped at
  a readable 30 chars/s of that portion.
- Hook gaming: a loud click at 0.00s then dead air until
  speech at 1.4-2.0s read "first sound at 0.00s" and passed
  hook-delay. first_sound_at is now the first sustained
  (>=0.2s) sound.
- Frozen end-card: motion 7s + 3s frozen tail (30% frozen,
  visual-change passing on the moving head) scored 92
  post-ready. Materially frozen (>2s and >25% of runtime)
  caps at 84, like materially black (loop-156), vendored and
  external engines alike.
- Evidence honesty: a default audio-description/commentary/
  dub track was judged as the narration unnamed; 4:2:2/4:4:4
  chroma and a colour-matrix/primaries mismatch scored a
  clean SDR pass naming neither matrix nor pixel format;
  bitrates and chapter count were invisible. Judged-track
  language/title/dispositions, pix_fmt, colour matrix,
  bitrates and chapters are recorded (video + video-score);
  matrix mismatch and 422/444 warn in color-format.

Pinned sound: overlapping duplicate subtitle cues (ffmpeg
serializes them; the surviving text is really displayed),
forced/default subtitle and audio selection, attached_pic /
timed_thumbnails exclusion, VFR average fps, 10-bit 4:2:0
named not warned, short held beats under the frozen cap.
Junk anchors spot-checked outside the suite: junk-01 100,
junk-30 94 (freeze 0s both), junk-25 claim PASS.
"""
import os
import shutil
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

from showproof._videofix.analyze import (  # noqa: E402
    Analysis, Segment, analyze)
from showproof._videofix.probe import (  # noqa: E402
    MediaInfo, probe, selected_audio_stream,
    selected_subtitle_stream, selected_video_stream)
from showproof._videofix.score import score  # noqa: E402
from showproof.checks import (  # noqa: E402
    _cap_static_score, _frame_rate, run_checks)
from showproof.claim import parse_claim  # noqa: E402

pytestmark = pytest.mark.skipif(
    not shutil.which("ffmpeg") or not shutil.which("ffprobe"),
    reason="ffmpeg/ffprobe required")


def _run(cmd):
    subprocess.run(cmd, check=True, capture_output=True, text=True,
                   timeout=300)


def _legs(result):
    return {c["name"]: c for c in result["checks"]}


def _clean(**over):
    """Synthetic clean speech short; override per test."""
    info = MediaInfo(path="x.mp4", duration=10.0, width=720,
                     height=1280, fps=30.0, has_audio=True,
                     has_video=True, container_format="mov,mp4",
                     video_codec="h264", audio_codec="aac",
                     pix_fmt="yuv420p", color_space="bt709",
                     color_primaries="bt709",
                     color_transfer="bt709")
    for key, value in over.pop("info", {}).items():
        setattr(info, key, value)
    fields = {"silences": [], "freezes": [], "blacks": [],
              "scene_cuts": [2.0, 5.5],
              "motion_active_ratio": 0.9,
              "loudness": {"input_i": "-14.0"}, "peak_db": -2.0,
              "video_decoded_seconds": 10.0,
              "audio_decoded_seconds": 10.0}
    fields.update(over)
    return Analysis(info=info, **fields)


@pytest.fixture(scope="module")
def media(tmp_path_factory):
    d = tmp_path_factory.mktemp("loop191")
    f = ["ffmpeg", "-v", "error", "-y"]
    enc = ["-c:v", "libx264", "-preset", "ultrafast",
           "-pix_fmt", "yuv420p"]
    loud = ["-c:a", "aac", "-af", "loudnorm=I=-14:TP=-2"]
    vid = ["-f", "lavfi", "-i",
           "testsrc2=size=360x640:rate=30:duration=6"]
    tone = ["-f", "lavfi", "-i", "sine=frequency=440:duration=6"]
    # Captions only over the silent half (tone 0-3, silence 3-6).
    (d / "late.srt").write_text(
        "1\n00:00:03,000 --> 00:00:06,000\n"
        "these captions cover only the silent half entirely\n")
    _run(f + vid + ["-f", "lavfi", "-i",
                    "aevalsrc=if(lt(t\\,3)\\,"
                    "0.5*sin(2*PI*440*t)\\,0):s=48000:d=6",
                    "-i", str(d / "late.srt"),
                    "-map", "0:v", "-map", "1:a", "-map", "2:s"]
         + enc + loud + ["-c:s", "mov_text", str(d / "latecap.mp4")])
    # Full-span "hi" + a 0.1s cue carrying 600 chars at the end.
    (d / "density.srt").write_text(
        "1\n00:00:00,000 --> 00:00:06,000\nhi\n\n"
        "2\n00:00:05,900 --> 00:00:06,000\n" + "a" * 600 + "\n")
    _run(f + vid + tone + ["-i", str(d / "density.srt"),
                           "-map", "0:v", "-map", "1:a",
                           "-map", "2:s"]
         + enc + loud + ["-c:s", "mov_text",
                         str(d / "density.mp4")])
    # Legit captions: a real cue every 1.5s over continuous tone.
    cues = []
    for i in range(4):
        cues.append(
            f"{i + 1}\n00:00:0{i * 1.5:.3f} --> "
            f"00:00:0{(i + 1) * 1.5:.3f}\n"
            "the narration says this part out loud\n".replace(
                ".500", ",500").replace(".000", ",000"))
    (d / "legit.srt").write_text("\n".join(cues))
    _run(f + vid + tone + ["-i", str(d / "legit.srt"),
                           "-map", "0:v", "-map", "1:a",
                           "-map", "2:s"]
         + enc + loud + ["-c:s", "mov_text", str(d / "legit.mp4")])
    # Click at 0, dead air, tone from 1.4s.
    _run(f + vid + ["-f", "lavfi", "-i",
                    "aevalsrc=if(lt(t\\,0.08)\\,"
                    "0.9*sin(2*PI*1000*t)\\,if(gt(t\\,1.4)\\,"
                    "0.5*sin(2*PI*440*t)\\,0)):s=48000:d=6",
                    "-map", "0:v", "-map", "1:a"]
         + enc + loud + [str(d / "click.mp4")])
    # Frozen end-card: 7s motion + 3s cloned last frame.
    _run(f + ["-f", "lavfi", "-i",
              "testsrc2=size=360x640:rate=30:duration=7",
              "-f", "lavfi", "-i", "sine=frequency=440:duration=10",
              "-filter_complex",
              "[0:v]tpad=stop_mode=clone:stop_duration=3[v]",
              "-map", "[v]", "-map", "1:a"] + enc + loud
         + [str(d / "frozentail.mp4")])
    # Default audio-description track + non-default main (mkv
    # keeps dispositions).
    _run(f + ["-f", "lavfi", "-i",
              "testsrc2=size=360x640:rate=30:duration=3",
              "-f", "lavfi", "-i", "sine=frequency=440:duration=3",
              "-f", "lavfi", "-i", "sine=frequency=880:duration=3",
              "-map", "0:v", "-map", "1:a", "-map", "2:a"] + enc
         + ["-c:a", "aac",
            "-disposition:a:0", "visual_impaired+default",
            "-disposition:a:1", "0",
            "-metadata:s:a:0", "title=Audio description",
            "-metadata:s:a:0", "language=eng",
            "-metadata:s:a:1", "title=Main",
            str(d / "ad.mkv")])
    # 4:4:4 10-bit H.264.
    _run(f + ["-f", "lavfi", "-i",
              "testsrc2=size=360x640:rate=30:duration=3",
              "-f", "lavfi", "-i", "sine=frequency=440:duration=3",
              "-map", "0:v", "-map", "1:a",
              "-c:v", "libx264", "-preset", "ultrafast",
              "-pix_fmt", "yuv444p10le", "-c:a", "aac",
              str(d / "pix444.mp4")])
    # Two chapters.
    (d / "chapters.txt").write_text(
        ";FFMETADATA1\n[CHAPTER]\nTIMEBASE=1/1000\nSTART=0\n"
        "END=3000\ntitle=Intro\n[CHAPTER]\nTIMEBASE=1/1000\n"
        "START=3000\nEND=6000\ntitle=Main\n")
    _run(f + vid + tone + ["-i", str(d / "chapters.txt"),
                           "-map", "0:v", "-map", "1:a",
                           "-map_metadata", "2", "-map_chapters", "2"]
         + enc + loud + [str(d / "chapters.mp4")])
    return d


def _check(media, check):
    claim = parse_claim({"task": "loop191", "checks": [check]})
    claim.base_dir = str(media)
    return run_checks(claim, bundle_dir=str(media / "ev"))[0]


# ------------------------------------------------------- captions --

def test_captions_over_silence_do_not_cover_speech(media):
    analysis = analyze(probe(str(media / "latecap.mp4")))
    assert analysis.subtitle_coverage == 0.0, analysis
    result = score(analysis)
    assert _legs(result)["captions"]["status"] == "fail"
    assert result["score"] <= 84


def test_density_cue_cannot_carry_caption_coverage(media):
    analysis = analyze(probe(str(media / "density.mp4")))
    # "hi" over the speech + 600 chars in the last 0.1s: the
    # credited density is capped at readable speed.
    assert analysis.subtitle_coverage < 0.6, analysis
    assert analysis.subtitle_chars < 60, analysis
    assert _legs(score(analysis))["captions"]["status"] == "fail"


def test_legit_captions_still_pass(media):
    analysis = analyze(probe(str(media / "legit.mp4")))
    assert analysis.subtitle_coverage >= 0.9, analysis
    assert _legs(score(analysis))["captions"]["status"] == "pass"


# ----------------------------------------------------------- hook --

def test_click_does_not_pass_hook(media):
    analysis = analyze(probe(str(media / "click.mp4")))
    assert analysis.first_sound_at > 1.2, analysis.silences
    result = score(analysis, captions_burned=True)
    # 1.4s sustained start: warn, where the click read pass.
    assert _legs(result)["hook-delay"]["status"] == "warn"


def test_first_sound_sustained_unit():
    # Click then gap: hook is where sustained sound starts.
    a = _clean(silences=[Segment(0.08, 2.0)])
    assert a.first_sound_at == 2.0
    assert _legs(score(a, captions_burned=True))[
        "hook-delay"]["status"] == "fail"
    # Short hook word then pause then speech: the sustained
    # start is the honest hook time.
    a = _clean(silences=[Segment(0.15, 0.9)])
    assert a.first_sound_at == 0.9
    # Sound from 0 that stays: unchanged.
    assert _clean().first_sound_at == 0.0
    assert _clean(silences=[Segment(0.0, 1.98)]).first_sound_at \
        == 1.98
    # Nothing but a click: no sustained sound, hook fails at
    # the duration, never reads 0.
    a = _clean(silences=[Segment(0.08, 10.0)])
    assert a.first_sound_at == 10.0


# --------------------------------------------------------- frozen --

def test_frozen_end_card_caps_below_post_ready(media):
    analysis = analyze(probe(str(media / "frozentail.mp4")))
    assert analysis.freeze_seconds > 2.0
    result = score(analysis, captions_burned=True)
    leg = _legs(result)["frozen-frames"]
    assert leg["status"] == "fail" and "capped" in leg["detail"]
    assert result["score"] <= 84, result


def test_frozen_cap_boundaries_unit():
    # 30% frozen over 10s: capped (was 92 post-ready).
    r = score(_clean(freezes=[Segment(7.0, 10.0)]),
              captions_burned=True)
    assert r["score"] == 84 and r["grade"] == "close", r
    # Held beat under both bars: leg fails, no cap.
    r = score(_clean(info={"duration": 20.0},
                     freezes=[Segment(17.5, 20.0)],
                     video_decoded_seconds=20.0,
                     audio_decoded_seconds=20.0),
              captions_burned=True)
    assert "capped" not in _legs(r)["frozen-frames"]["detail"]
    # Frozen padding 1.9s of 6s caps since loop-296 (the cap
    # bar is now the black cap's >1s and >15%).
    r = score(_clean(info={"duration": 6.0},
                     freezes=[Segment(4.1, 6.0)],
                     video_decoded_seconds=6.0,
                     audio_decoded_seconds=6.0),
              captions_burned=True)
    assert "capped" in _legs(r)["frozen-frames"]["detail"]
    assert r["score"] <= 84
    # External engine: the same cap from the leg detail.
    capped = _cap_static_score(
        {"score": 92, "grade": "post-ready", "checks": [
            {"name": "frozen-frames", "status": "fail",
             "detail": "30% frozen (want <=5%)"},
            {"name": "visual-change", "status": "pass",
             "detail": "motion"}]}, duration=10.0)
    assert capped["score"] == 84
    # 20% of 10s is 2s frozen: caps under the loop-296 bar;
    # 10% (1s, not over) does not.
    capped20 = _cap_static_score(
        {"score": 92, "grade": "post-ready", "checks": [
            {"name": "frozen-frames", "status": "fail",
             "detail": "20% frozen (want <=5%)"},
            {"name": "visual-change", "status": "pass",
             "detail": "motion"}]}, duration=10.0)
    assert capped20["score"] == 84
    uncapped = _cap_static_score(
        {"score": 92, "grade": "post-ready", "checks": [
            {"name": "frozen-frames", "status": "fail",
             "detail": "10% frozen (want <=5%)"},
            {"name": "visual-change", "status": "pass",
             "detail": "motion"}]}, duration=10.0)
    assert uncapped["score"] == 92


# ---------------------------------------------- track/colour honesty --

def test_audio_description_track_is_named(media):
    info = probe(str(media / "ad.mkv"))
    # The default (AD) track is the judged one -- what a player
    # plays -- and the receipt now says so.
    assert info.audio_stream_ordinal == 0
    assert info.audio_dispositions == ["visual_impaired"]
    assert info.audio_title == "Audio description"
    assert info.audio_language == "eng"
    result = score(analyze(info), captions_burned=True)
    assert result["audio_dispositions"] == ["visual_impaired"]
    assert result["audio_title"] == "Audio description"
    r = _check(media, {"type": "video", "path": "ad.mkv"})
    assert r.evidence["audio_dispositions"] == ["visual_impaired"]
    assert r.evidence["audio_language"] == "eng"
    r = _check(media, {"type": "video-score", "path": "ad.mkv",
                       "min_score": 1, "captions_burned": True})
    assert r.evidence["audio_dispositions"] == ["visual_impaired"]


def test_pix444_warns_and_is_named(media):
    info = probe(str(media / "pix444.mp4"))
    assert info.pix_fmt == "yuv444p10le"
    result = score(analyze(info), captions_burned=True)
    leg = _legs(result)["color-format"]
    assert leg["status"] == "warn" and "yuv444p10le" in leg["detail"]
    assert not leg["detail"].startswith(";")
    assert result["pix_fmt"] == "yuv444p10le"
    assert result["video_bit_rate"] > 0
    assert result["audio_bit_rate"] > 0


def test_color_matrix_mismatch_warns_unit():
    r = score(_clean(info={"color_space": "smpte170m"}),
              captions_burned=True)
    leg = _legs(r)["color-format"]
    assert leg["status"] == "warn" and "matrix" in leg["detail"]
    assert r["color_space"] == "smpte170m"
    # Matching 601 family: no mismatch warn.
    r = score(_clean(info={"color_space": "smpte170m",
                           "color_primaries": "smpte170m",
                           "color_transfer": "smpte170m"}),
              captions_burned=True)
    assert _legs(r)["color-format"]["status"] == "pass"
    # 10-bit 4:2:0: named, not warned.
    r = score(_clean(info={"pix_fmt": "yuv420p10le"}),
              captions_burned=True)
    leg = _legs(r)["color-format"]
    assert leg["status"] == "pass" and "yuv420p10le" in leg["detail"]
    # 4:2:2 warns like 4:4:4.
    r = score(_clean(info={"pix_fmt": "yuv422p"}),
              captions_burned=True)
    assert _legs(r)["color-format"]["status"] == "warn"


def test_chapters_and_bitrates_recorded(media):
    info = probe(str(media / "chapters.mp4"))
    assert len(info.chapters) == 2
    r = _check(media, {"type": "video", "path": "chapters.mp4"})
    assert r.passed, r.failures
    assert r.evidence["chapters"] == 2
    assert r.evidence["video_bit_rate"] > 0
    assert r.evidence["audio_bit_rate"] > 0
    result = score(analyze(info), captions_burned=True)
    assert result["chapters"] == 2


# ---------------------------------------------------- pinned sound --

def test_stream_selection_pinned():
    def stream(index, kind, **disp):
        return {"index": index, "codec_type": kind,
                "disposition": disp}
    data = {"streams": [
        stream(0, "video", attached_pic=1),
        stream(1, "video", timed_thumbnails=1),
        stream(2, "video"),
        stream(3, "audio"),
        stream(4, "audio", default=1, visual_impaired=1),
        stream(5, "subtitle", forced=1),
        stream(6, "subtitle", default=1)]}
    # Cover art / thumbnail sprite are not the picture.
    assert selected_video_stream(data)["index"] == 2
    # Default audio (even AD) is what plays; default subtitle
    # beats a forced-only first track.
    assert selected_audio_stream(data)["index"] == 4
    assert selected_subtitle_stream(data)["index"] == 6
    # No defaults: first of each kind (forced track judged and
    # measured, so a sparse forced track fails captions).
    data["streams"][4]["disposition"] = {}
    data["streams"][6]["disposition"] = {}
    assert selected_audio_stream(data)["index"] == 3
    assert selected_subtitle_stream(data)["index"] == 5


def test_vfr_average_fps_pinned():
    # avg is the honest rate; r_frame_rate is the timebase guess.
    assert _frame_rate({"avg_frame_rate": "30/1",
                        "r_frame_rate": "90000/1"}) == 30.0
    assert _frame_rate({"avg_frame_rate": "0/0",
                        "r_frame_rate": "90000/1"}) == 0.0
