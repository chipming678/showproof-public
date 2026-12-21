"""Loop-217 adversarial video round 8 + junk-30 drift settle.

Settle: junk-30 audio events read 21 on final.mp4 vs the
loop-178 doc's 20. Neither side drifted -- the loop-113/178
calibrations measured sfx.wav (20; the real 13.2s footstep is
swell-suppressed there), while final.mp4 reads 21, matching
its README's creation count: the AAC encode lifts that step
out of suppression. Score 94 and the 1.2/s claim bound pass
either way. Both counts/times pinned exact below; the docs
now name which file each count describes.

Fake-PASSes exposed with synthetic media (2026-12-15):
- Extension/container lies past the loop-156 table: an MP4
  renamed .mp3/.m4a/.wav/.gif/.png scored 100 post-ready and
  passed the video check, and Matroska-muxed VP9+AAC named
  .webm scored 100 (WebM audio is Vorbis/Opus only). Audio/
  playlist names on a picture file, image names on a video
  container, and the WebM audio codec now fail/cap; real
  GIF/WebP/PNG and VP9+Opus WebM keep their names.
- Stereo honesty: antiphase stereo (R = -L) scored 95 with
  in-range LUFS while cancelling to silence in mono fold-down;
  a dead right channel scored 95 with one earbud silent.
  Analyze now measures the mono fold-down and per-channel
  RMS; cancellation caps at 64 like inaudible audio, a dead
  channel caps below post-ready. Legit wide stereo and quiet
  5.1 surrounds are not faults.
- Invisible ASS captions: every cue {\\alpha&HFF&} measured
  100% coverage / score 100 (SRT conversion strips styling).
  ASS tracks now decode as ASS; transparent / off-screen /
  zero-size / drawing-mode cues earn no credit and are
  counted in the receipt. Visible ASS still credits.
- Black strobe under the detector minimum: 0.25s black /
  0.25s white (50% black) reported 0.00s black at
  blackdetect d=0.4 and scored post-ready on scene cuts.
  d=0.1 now; a dip-to-black transition totals only its real
  black seconds.
- SFX-profile wall of sound: a continuous bed declared
  profile sfx scored 100 (every silence leg skips). A
  zero-weight sfx-restraint leg caps <5% silence below
  post-ready; junk-01 (77%) / junk-30 (52%) unchanged.
- Resource bound: freeze/black judged full-res frames (8K
  split branches holding several 33Mpx frames); they now
  judge a <=960px-wide copy, native size at phone widths.

Pinned sound: rotation+SAR displayed dimensions in the video
check, avg_frame_rate preference for VFR, corrupt file fails
(not crashes) both checks, fix re-encode honesty on an
antiphase claim (original hash untouched, distinct .fixed
output, after-score still capped -- fix does not launder it).
Known limits pinned: grayscale/blur/starved-bitrate pictures
still score post-ready (mono/soft looks are legit; bitrate is
recorded, loop-191), and an AAC-smoothed clipped
square is histogram-invisible (loop-178 limit).
Anchors: junk-01 score 100, junk-30 score 94.
"""
import hashlib
import json
import os
import shutil
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

from showproof._videofix.analyze import Analysis, _ass_cues, analyze  # noqa: E402
from showproof._videofix.probe import (  # noqa: E402
    MediaInfo, probe, video_extension_mismatch)
from showproof._videofix.score import score  # noqa: E402
from showproof.checks import (  # noqa: E402
    _audio_taste_failures, _frame_rate, run_checks)
from showproof.claim import parse_claim  # noqa: E402

pytestmark = pytest.mark.skipif(
    not shutil.which("ffmpeg") or not shutil.which("ffprobe"),
    reason="ffmpeg/ffprobe required")


def _run(cmd):
    subprocess.run(cmd, check=True, capture_output=True, text=True,
                   timeout=300)


def _legs(result):
    return {c["name"]: c for c in result["checks"]}


def _check(media, checks):
    claim = parse_claim({"task": "loop217", "checks": checks})
    claim.base_dir = str(media)
    return run_checks(claim, bundle_dir=str(media / "ev"))


def _clean(**over):
    info = MediaInfo(path="x.mp4", duration=10.0, width=720,
                     height=1280, fps=30.0, has_audio=True,
                     has_video=True, container_format="mov,mp4",
                     video_codec="h264", audio_codec="aac",
                     pix_fmt="yuv420p", color_space="bt709",
                     color_primaries="bt709",
                     color_transfer="bt709", channels=2)
    for key, value in over.pop("info", {}).items():
        setattr(info, key, value)
    fields = {"silences": [], "freezes": [], "blacks": [],
              "scene_cuts": [2.0, 5.5],
              "motion_active_ratio": 0.9,
              "loudness": {"input_i": "-14.0"}, "peak_db": -2.0,
              "video_decoded_seconds": 10.0,
              "audio_decoded_seconds": 10.0,
              "mean_volume_db": -14.0, "audible_mean_db": -14.0,
              "channel_rms_db": [-14.0, -14.5],
              "mono_mean_db": -15.0}
    fields.update(over)
    return Analysis(info=info, **fields)


ASS_HEAD = """[Script Info]
ScriptType: v4.00+
PlayResX: 720
PlayResY: 1280
[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,Arial,48,&H00FFFFFF,&H0000FFFF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,2,0,2,10,10,40,1
Style: Ghost,Arial,48,&HFFFFFFFF,&H0000FFFF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,2,0,2,10,10,40,1
[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""


@pytest.fixture(scope="module")
def media(tmp_path_factory):
    d = tmp_path_factory.mktemp("loop217")
    f = ["ffmpeg", "-v", "error", "-y"]
    enc = ["-c:v", "libx264", "-preset", "ultrafast", "-crf", "28",
           "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "160k"]
    vid = ["-f", "lavfi", "-i",
           "testsrc2=size=720x1280:rate=30:duration=6"]
    tone = ["-f", "lavfi", "-i",
            "sine=frequency=440:duration=6:sample_rate=48000"]
    base = f + vid + tone + ["-map", "0:v", "-map", "1:a"]
    _run(base + ["-af", "volume=2.5"] + enc
         + ["-shortest", str(d / "clean.mp4")])
    _run(base + ["-af", "volume=2.5,pan=stereo|c0=c0|c1=-1*c0"]
         + enc + ["-shortest", str(d / "antiphase.mp4")])
    _run(base + ["-af", "volume=3.5,pan=stereo|c0=c0|c1=0*c0"]
         + enc + ["-shortest", str(d / "leftonly.mp4")])
    # Legit wide stereo: different tones per channel.
    _run(f + vid + ["-f", "lavfi", "-i",
                    "aevalsrc=0.4*sin(2*PI*440*t)|"
                    "0.4*sin(2*PI*554*t):s=48000:d=6:c=stereo",
                    "-map", "0:v", "-map", "1:a"] + enc
         + ["-shortest", str(d / "wide.mp4")])
    # Black/white strobe, 0.25s halves.
    _run(f + ["-f", "lavfi", "-i",
              "color=c=white:size=720x1280:rate=30:duration=6"]
         + tone + ["-vf",
                   "drawbox=x=100:y=100:w=200:h=200:color=red:"
                   "t=fill,eq=brightness='if(lt(mod(t,0.5),"
                   "0.25),-1,0)':eval=frame",
                   "-af", "volume=2.5", "-map", "0:v",
                   "-map", "1:a"] + enc
         + ["-shortest", str(d / "bwstrobe.mp4")])
    # 5 unique fps in a 30fps container (loop-296: frame-rate
    # judges the picture-change rate, parity with honest 5fps).
    _run(f + ["-f", "lavfi", "-i",
              "testsrc2=size=720x1280:rate=5:duration=6"]
         + tone + ["-vf", "fps=30", "-af", "volume=2.5",
                   "-map", "0:v", "-map", "1:a"] + enc
         + ["-shortest", str(d / "uniq5.mp4")])
    # Sparse event-tied SFX: bursts with breathing room.
    _run(f + vid + ["-f", "lavfi", "-i",
                    "aevalsrc=if(lt(mod(t\\,2)\\,0.2)\\,"
                    "0.6*sin(2*PI*880*t)\\,0):s=48000:d=6",
                    "-map", "0:v", "-map", "1:a"] + enc
         + ["-shortest", str(d / "sparse.mp4")])
    # Invisible vs visible ASS captions over the clean tone.
    for name, tag in (("invcap", "{\\alpha&HFF&}"), ("viscap", "")):
        (d / f"{name}.ass").write_text(
            ASS_HEAD
            + f"Dialogue: 0,0:00:00.00,0:00:03.00,Default,,0,0,0,,"
              f"{tag}This narration is fully captioned here\n"
            + f"Dialogue: 0,0:00:03.00,0:00:06.00,Default,,0,0,0,,"
              f"{tag}Every word appears on screen for viewers\n")
        _run(f + ["-i", str(d / "clean.mp4"),
                  "-i", str(d / f"{name}.ass"),
                  "-map", "0:v", "-map", "0:a", "-map", "1:s",
                  "-c:v", "copy", "-c:a", "copy", "-c:s", "ass",
                  str(d / f"{name}.mkv")])
    for ext in ("mp3", "gif", "m4a", "png", "wav"):
        shutil.copy(d / "clean.mp4", d / f"clean.{ext}")
    # VP9+AAC forced through the Matroska muxer, named .webm.
    _run(base + ["-af", "volume=2.5", "-c:v", "libvpx-vp9",
                 "-b:v", "800k", "-pix_fmt", "yuv420p",
                 "-c:a", "aac", "-b:a", "160k", "-shortest",
                 "-f", "matroska", str(d / "webmaac.webm")])
    # Huge dimensions, short: freeze/black judge a scaled copy.
    _run(f + ["-f", "lavfi", "-i",
              "testsrc2=size=2160x3840:rate=10:duration=2"]
         + ["-f", "lavfi", "-i",
            "sine=frequency=440:duration=2:sample_rate=48000",
            "-af", "volume=2.5", "-map", "0:v", "-map", "1:a",
            "-c:v", "libx264", "-preset", "ultrafast", "-crf", "35",
            "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest",
            str(d / "huge.mp4")])
    # Coded 640x360, SAR 2:1, rotate 90: displays 360x1280.
    _run(f + ["-f", "lavfi", "-i",
              "testsrc2=size=640x360:rate=30:duration=3"]
         + ["-f", "lavfi", "-i",
            "sine=frequency=440:duration=3:sample_rate=48000",
            "-vf", "setsar=2/1", "-af", "volume=2.5",
            "-map", "0:v", "-map", "1:a"] + enc
         + ["-shortest", str(d / "rotsar-raw.mp4")])
    _run(f + ["-display_rotation", "90",
              "-i", str(d / "rotsar-raw.mp4"), "-c", "copy",
              str(d / "rotsar.mp4")])
    (d / "garbage.mp4").write_bytes(b"not a video" * 1000)
    return d


def _score(path, **kw):
    return score(analyze(probe(str(path))), **kw)


# ---------------------------------------------------------- settle --

def test_junk30_event_count_settle_exact():
    junk = os.path.join(ROOT, "examples", "junks",
                        "junk-30-one-tailor")
    if not os.path.exists(os.path.join(junk, "final.mp4")):
        pytest.skip("junk anchor media is local-only "
                    "(gitignored); absent in clean clone")
    counts = {}
    for name in ("final.mp4", "sfx.wav"):
        evidence = {}
        failures = _audio_taste_failures(
            {"max_events_per_second": 1.2},
            os.path.join(junk, name), evidence, 120)
        assert failures == []
        counts[name] = evidence
    # final.mp4: 21, including the real 13.2s footstep.
    assert counts["final.mp4"]["events"] == 21
    assert counts["final.mp4"]["event_times"] == [
        2.0, 2.7, 3.2, 3.8, 6.5, 6.9, 9.5, 12.3, 12.75, 13.2,
        13.8, 14.4, 15.0, 15.7, 16.3, 17.0, 17.7, 18.8, 19.4,
        21.3, 21.8]
    # sfx.wav: 20 -- the same step swell-suppressed pre-encode.
    assert counts["sfx.wav"]["events"] == 20
    assert 13.2 not in counts["sfx.wav"]["event_times"]
    assert counts["final.mp4"]["offset_events"] == 0
    assert counts["sfx.wav"]["offset_events"] == 0


def test_junk_anchors_exact():
    for junk, want in (("junk-01-bouncing-ball", 100),
                       ("junk-30-one-tailor", 94)):
        if not os.path.exists(os.path.join(
                ROOT, "examples", "junks", junk, "final.mp4")):
            pytest.skip("junk anchor media is local-only "
                        "(gitignored); absent in clean clone")
        result = _score(os.path.join(
            ROOT, "examples", "junks", junk, "final.mp4"),
            profile="sfx")
        assert result["score"] == want, (junk, result["checks"])
        assert _legs(result)["sfx-restraint"]["status"] == "pass"


# ------------------------------------------------------ extensions --

def test_extension_lies_unit():
    lie = video_extension_mismatch
    for name in ("x.mp3", "x.m4a", "x.wav", "x.flac", "x.opus",
                 "x.m3u", "x.mid", "x.wma"):
        assert lie(name, "mov,mp4,m4a,3gp,3g2,mj2", "h264"), name
    for name, fmt in (("x.gif", "mov,mp4"), ("x.png", "mov,mp4"),
                      ("x.jpg", "matroska,webm"),
                      ("x.webp", "mov,mp4"),
                      ("x.mkv", "mov,mp4"), ("x.avi", "mpegts")):
        assert lie(name, fmt, "h264"), name
    # WebM judged by both codecs.
    assert lie("x.webm", "matroska,webm", "vp9", "aac")
    assert lie("x.webm", "matroska,webm", "h264", "opus")
    assert lie("x.webm", "matroska,webm", "vp9", "opus") is None
    assert lie("x.webm", "matroska,webm", "av1", "") is None
    # Honest names keep passing.
    assert lie("x.gif", "gif", "gif") is None
    assert lie("x.webp", "webp", "webp") is None
    assert lie("x.png", "png_pipe", "png") is None
    assert lie("x.jpg", "jpeg_pipe", "mjpeg") is None
    assert lie("x.ogg", "ogg", "theora", "vorbis") is None
    assert lie("x.mp4", "mov,mp4,m4a,3gp,3g2,mj2", "h264",
               "aac") is None
    assert lie("x.xyz", "mov,mp4", "h264") is None


def test_extension_lie_scores_capped(media):
    for name in ("clean.mp3", "clean.gif", "clean.m4a",
                 "clean.png", "webmaac.webm"):
        result = _score(media / name, captions_burned=True)
        assert _legs(result)["container"]["status"] == "fail", name
        assert result["score"] <= 84, name
    # The video check fails the same lie outright.
    result = _check(media, [
        {"type": "video", "path": "clean.mp3",
         "min_duration": 5}])[0]
    assert not result.passed
    assert any("audio name" in f for f in result.failures)


# ---------------------------------------------------- stereo honesty --

def test_antiphase_and_dead_channel_capped(media):
    result = _score(media / "antiphase.mp4", captions_burned=True)
    assert result["score"] <= 64
    assert result["audio_channel_fault"] == "mono-cancellation"
    assert _legs(result)["loudness"]["status"] == "fail"
    assert result["mono_mean_db"] == "-inf" \
        or result["mono_mean_db"] < -60

    result = _score(media / "leftonly.mp4", captions_burned=True)
    assert result["score"] <= 84
    assert result["audio_channel_fault"] == "dead-channel"
    assert result["channel_rms_db"][1] == "-inf"

    # Legit wide stereo and the clean mono tone are not faults.
    # (Swarm3: both are constant tones under testsrc2 declared
    # as speech, so speech-presence caps them at 64; the stereo
    # verdict itself is unchanged.)
    for name in ("wide.mp4", "clean.mp4"):
        result = _score(media / name, captions_burned=True)
        assert result["audio_channel_fault"] == "", name
        assert _legs(result)["speech-presence"]["status"] == "fail"
        assert result["score"] <= 64, name


def test_channel_fault_synthetic_bounds():
    # Quiet 5.1 surrounds are legit, not a dead channel.
    result = score(_clean(
        info={"channels": 6},
        channel_rms_db=[-20.0, -20.0, -14.0, -30.0, -90.0, -90.0],
        mono_mean_db=None), captions_burned=True)
    assert result["audio_channel_fault"] == ""
    # Hard-panned but present partner (-20 dB) is not dead.
    result = score(_clean(channel_rms_db=[-14.0, -34.0]),
                   captions_burned=True)
    assert result["audio_channel_fault"] == ""
    # Wide stereo folding down 6 dB is not cancellation.
    result = score(_clean(mono_mean_db=-20.0),
                   captions_burned=True)
    assert result["audio_channel_fault"] == ""
    # Evidence shape for the claim receipt.
    assert result["channel_rms_db"] == [-14.0, -14.5]
    assert result["mono_mean_db"] == -20.0


# --------------------------------------------------- invisible ASS --

def test_invisible_ass_captions_earn_no_credit(media):
    result = _score(media / "invcap.mkv")
    assert _legs(result)["captions"]["status"] == "fail"
    assert result["score"] <= 84
    assert result["subtitle_invisible_cues"] == 2
    assert result["subtitle_coverage"] == 0.0
    # The same track visible credits fully.
    result = _score(media / "viscap.mkv")
    assert _legs(result)["captions"]["status"] == "pass"
    assert result["subtitle_invisible_cues"] == 0
    # Swarm3: tone under testsrc2 caps at 64 despite captions.
    assert result["score"] <= 64


def test_ass_cue_visibility_variants():
    def cues(text):
        return _ass_cues(ASS_HEAD + text, 10.0)

    visible, hidden = cues(
        "Dialogue: 0,0:00:00.00,0:00:02.00,Default,,0,0,0,,"
        "{\\pos(360,1100)\\kf50}hello visible world\n")
    assert len(visible) == 1 and hidden == 0
    for text in (
            # Style-level transparent primary colour.
            "Dialogue: 0,0:00:00.00,0:00:02.00,Ghost,,0,0,0,,"
            "ghost style text here\n",
            # Parked off-screen.
            "Dialogue: 0,0:00:00.00,0:00:02.00,Default,,0,0,0,,"
            "{\\pos(5000,5000)}off screen text here\n",
            # Zero font size / scale.
            "Dialogue: 0,0:00:00.00,0:00:02.00,Default,,0,0,0,,"
            "{\\fs0}zero size text here\n",
            "Dialogue: 0,0:00:00.00,0:00:02.00,Default,,0,0,0,,"
            "{\\fscx0}zero scale text here\n",
            # Drawing mode: coordinates, not caption text.
            "Dialogue: 0,0:00:00.00,0:00:02.00,Default,,0,0,0,,"
            "{\\p1}m 0 0 l 100 100 200 0\n"):
        visible, hidden = cues(text)
        assert visible == [] and hidden == 1, text


# ------------------------------------------------- strobe / sfx bed --

def test_black_strobe_under_detector_minimum(media):
    result = _score(media / "bwstrobe.mp4", captions_burned=True)
    assert _legs(result)["black-frames"]["status"] == "fail"
    assert result["score"] <= 84


def test_sfx_continuous_bed_capped_sparse_passes(media):
    result = _score(media / "clean.mp4", profile="sfx")
    assert _legs(result)["sfx-restraint"]["status"] == "fail"
    # Swarm3: flat-envelope bed caps at 64, not 84.
    assert result["score"] <= 64
    result = _score(media / "sparse.mp4", profile="sfx")
    assert _legs(result)["sfx-restraint"]["status"] == "pass"
    # Speech profile leg list unchanged (no restraint leg).
    result = _score(media / "clean.mp4", captions_burned=True)
    assert "sfx-restraint" not in _legs(result)
    # Swarm3: the "clean" tone/testsrc2 fake caps at 64.
    assert result["score"] <= 64


# ------------------------------------------- spec / corrupt / huge --

def test_rotation_sar_displayed_dimensions(media):
    result = _check(media, [
        {"type": "video", "path": "rotsar.mp4", "width": 360,
         "height": 1280, "aspect_ratio": "9:32"}])[0]
    evidence = result.evidence
    assert evidence["display_width"] == 360, evidence
    assert evidence["display_height"] == 1280, evidence
    assert result.passed, result.failures


def test_frame_rate_avg_preference_and_cap():
    # VFR/slideshow: avg is the honest rate, r is the timebase.
    assert _frame_rate({"avg_frame_rate": "5/1",
                        "r_frame_rate": "30/1"}) == 5.0
    assert _frame_rate({"avg_frame_rate": "0/0",
                        "r_frame_rate": "90000/1"}) == 0.0
    assert _frame_rate({"avg_frame_rate": "30000/1001",
                        "r_frame_rate": "30/1"}) == pytest.approx(
                            29.97, abs=0.01)


def test_corrupt_file_fails_not_crashes(media):
    results = _check(media, [
        {"type": "video", "path": "garbage.mp4",
         "min_duration": 1},
        {"type": "video-score", "path": "garbage.mp4",
         "min_score": 85}])
    assert all(not c.passed and c.failures for c in results)


def test_huge_dimensions_score_completes(media):
    result = _score(media / "huge.mp4", captions_burned=True)
    legs = _legs(result)
    assert legs["format"]["status"] == "pass"
    assert legs["frozen-frames"]["status"] == "pass"
    assert legs["black-frames"]["status"] == "pass"


def test_known_limits_unique_fps(media):
    # Stop-motion / held-frame animation is a legit look and
    # still scores post-ready, but since loop-296 the frame-rate
    # leg judges the measured picture-change rate: duplicated
    # frames gain nothing over an honest 5fps file.
    result = _score(media / "uniq5.mp4", captions_burned=True)
    assert _legs(result)["frame-rate"]["status"] == "fail"
    # Swarm3: tone under testsrc2 caps at 64 regardless.
    assert result["score"] <= 64


# -------------------------------------------------------- fix loop --

def test_fix_antiphase_honest_original_untouched(tmp_path):
    from showproof import fix as fixmod
    path = tmp_path / "anti.mp4"
    _run(["ffmpeg", "-v", "error", "-y",
          "-f", "lavfi", "-i",
          "testsrc2=size=360x640:rate=30:duration=4",
          "-f", "lavfi", "-i",
          "sine=frequency=440:duration=4:sample_rate=48000",
          "-af", "volume=2.5,pan=stereo|c0=c0|c1=-1*c0",
          "-map", "0:v", "-map", "1:a",
          "-c:v", "libx264", "-preset", "ultrafast",
          "-pix_fmt", "yuv420p", "-c:a", "aac",
          "-shortest", str(path)])
    before_hash = hashlib.sha256(path.read_bytes()).hexdigest()
    claim = {"task": "fix me", "checks": [
        {"type": "video-score", "path": "anti.mp4",
         "min_score": 85, "captions_burned": True}]}
    claim_path = tmp_path / "claim.json"
    claim_path.write_text(json.dumps(claim))
    report = fixmod.fix_claim(str(claim_path))
    # Original never overwritten; output is a distinct file.
    assert hashlib.sha256(path.read_bytes()).hexdigest() \
        == before_hash
    fixed = [p for p in tmp_path.glob("anti.fixed*.mp4")]
    assert fixed and all(p != path for p in fixed)
    # Fix loudnorms/reframes but cannot launder antiphase into
    # a PASS: the after verdict stays honest.
    assert report["after"]["verdict"] == "FAIL", report
