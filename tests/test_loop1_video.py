"""Loop-1 adversarial video/fix regressions.

Synthetic edge cases: landscape, no-audio, mono, 60fps, HDR-ish,
tiny, long/all silence, burned vs sidecar captions (overlapping,
VTT settings, empty), unicode/spaces paths, misnamed extensions,
dual audio, symlink aliases, and claims whose own bounds
(width-only pin, min_duration, min_silence_ratio, -23 LUFS,
tight max_duration) the fix used to break while repairing another.
"""
import json
import os
import shutil
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

from showproof import fix as fix_mod  # noqa: E402
from showproof._videofix.captions import (  # noqa: E402
    Cue, build_ass, cues_to_words, parse_srt, parse_vtt)
from showproof._videofix.fix import _loudnorm_filter, remap_words  # noqa: E402
from showproof._videofix.analyze import Analysis, Segment  # noqa: E402
from showproof._videofix.probe import MediaInfo  # noqa: E402
from showproof.fix import fix_claim  # noqa: E402

pytestmark = pytest.mark.skipif(
    not shutil.which("ffmpeg") or not shutil.which("ffprobe"),
    reason="ffmpeg/ffprobe required")


@pytest.fixture(autouse=True)
def _vendored_engine(monkeypatch):
    # These regressions live in the vendored engine; a real slopgone
    # install (preferred by _find_slopgone) must not bypass them.
    monkeypatch.setattr(fix_mod, "_find_slopgone",
                        lambda: ("vendored", None))


def _run(cmd):
    subprocess.run(cmd, check=True, capture_output=True, text=True,
                   timeout=300)


def _vid(path, size="270x480", dur=4, rate=24, af="volume=0.5",
         ac=2, audio=True):
    cmd = ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i",
           f"testsrc2=size={size}:rate={rate}:duration={dur}"]
    if audio:
        cmd += ["-f", "lavfi", "-i", f"sine=frequency=440:duration={dur}",
                "-af", af, "-ac", str(ac), "-c:a", "aac"]
    cmd += ["-c:v", "libx264", "-preset", "ultrafast", "-crf", "28",
            "-pix_fmt", "yuv420p", "-shortest", str(path)]
    _run(cmd)
    return str(path)


def _claim(tmp_path, checks):
    path = tmp_path / "claim.json"
    path.write_text(json.dumps({"task": "loop1 probe", "checks": checks}))
    return str(path)


def _pin(w=270, h=480, path="clip.mp4", **kw):
    return {"type": "video", "path": path, "width": w, "height": h,
            "has_audio": True, **kw}


def _loud(path="clip.mp4", **kw):
    return {"type": "audio", "path": path, "not_silent": True,
            "min_lufs": -16, "max_lufs": -12, **kw}


def _probe(path):
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries",
         "stream=codec_type,codec_name,width,height,channels,"
         "sample_rate,color_transfer,color_primaries:format=duration",
         "-of", "json", str(path)],
        check=True, capture_output=True, text=True, timeout=60)
    return json.loads(out.stdout)


def _duration(path):
    return float(_probe(path)["format"]["duration"])


# ------------------------------------------------------------- units --

def test_vtt_settings_and_cue_id_are_not_caption_text():
    cues = parse_vtt(
        "WEBVTT - title\nKind: captions\n\n"
        "intro-cue\n00:00:00.200 --> 00:00:02.000 align:start "
        "position:0%\nHello vtt world\n\n"
        "00:00:02.200 --> 00:00:03.800 line:90%\nSecond line\n")
    assert [(c.start, c.end, c.text) for c in cues] == [
        (0.2, 2.0, "Hello vtt world"), (2.2, 3.8, "Second line")]


def test_srt_coordinates_and_bom():
    cues = parse_srt(
        "\ufeff1\n00:00:00,200 --> 00:00:02,000 X1:10 X2:600\n"
        "Hello there\n")
    assert [(c.start, c.end, c.text) for c in cues] == [
        (0.2, 2.0, "Hello there")]


def test_overlapping_cues_are_serialized():
    words = cues_to_words([Cue(0, 2, "a b c d"), Cue(1, 3, "e f g h")])
    assert [w.text for w in words] == list("abcdefgh")
    for prev, nxt in zip(words, words[1:]):
        assert prev.end <= nxt.start + 1e-9


def test_word_straddling_a_cut_is_clamped_not_dropped():
    words = remap_words(cues_to_words([Cue(1.5, 3.5, "long word")]),
                        [Segment(0, 2), Segment(3, 5)])
    assert [(round(w.start, 2), round(w.end, 2), w.text)
            for w in words] == [(1.5, 2.0, "long"), (2.0, 2.5, "word")]


def test_loudnorm_filter_rejects_infinite_measurements():
    info = MediaInfo(path="x", duration=4, has_audio=True)
    analysis = Analysis(info=info, loudness={
        "input_i": "-inf", "input_tp": "-inf", "input_lra": "0.00",
        "input_thresh": "-70.00", "target_offset": "inf"})
    from showproof._videofix.fix import FixOptions
    assert "measured_I" not in _loudnorm_filter(analysis, FixOptions())


def test_reframe_plan_respects_partial_and_min_pins():
    assert fix_mod._reframe_plan(
        [{"type": "video", "width": 270}])[0] == "none"
    assert fix_mod._reframe_plan(
        [{"type": "video", "height": 720}])[0] == "none"
    assert fix_mod._reframe_plan(
        [{"type": "video", "min_width": 1280}])[0] == "none"
    assert fix_mod._reframe_plan(
        [{"type": "video", "width": 1080, "height": 1920}])[0] == "blur"


def test_target_lufs_follows_claim_window():
    assert fix_mod._target_lufs(
        [{"type": "audio", "min_lufs": -24, "max_lufs": -22}]) == -23
    assert fix_mod._target_lufs(
        [{"type": "audio", "min_lufs": -16, "max_lufs": -12}]) == -14
    assert fix_mod._target_lufs([{"type": "audio"}]) == -14


def test_ass_canvas_matches_landscape_frame():
    ass = build_ass(cues_to_words([Cue(0, 2, "hello world")]), 640, 360)
    assert "PlayResX: 640" in ass and "PlayResY: 360" in ass
    # 64px at 1920 tall scales to 12px at 360 tall, not a giant line.
    assert "Style: Caption,DejaVu Sans,12," in ass


# ------------------------------------------------------- integration --

def test_all_silent_video_fix_does_not_crash_on_minus_inf(tmp_path):
    _vid(tmp_path / "clip.mp4", af="volume=0")
    report = fix_claim(_claim(tmp_path, [_pin(), _loud()]))
    assert report["fixes"][0]["ok"], report
    # Honest: loudnorm cannot invent sound, recheck still fails.
    assert report["after"]["verdict"] == "FAIL"


def test_all_silent_pass_claim_is_left_alone(tmp_path):
    _vid(tmp_path / "clip.mp4", af="volume=0")
    report = fix_claim(_claim(tmp_path, [_pin(min_duration=3)]))
    assert report["before"]["verdict"] == "PASS", report
    assert report["changed"] is False, report
    assert any("silent throughout" in n
               for n in report.get("notes", [])), report


def test_quiet_but_audible_is_not_dead_air(tmp_path):
    # Peak around -44dBFS: below the fixed -35dB silence threshold,
    # so the whole file used to read as dead air.
    _vid(tmp_path / "clip.mp4", af="volume=0.05")
    report = fix_claim(_claim(tmp_path, [
        _pin(), {"type": "audio", "path": "clip.mp4",
                 "min_duration": 3}]))
    assert report["before"]["verdict"] == "PASS", report
    assert report["changed"] is False, report


def test_width_only_pin_survives_fix(tmp_path):
    _vid(tmp_path / "clip.mp4")
    report = fix_claim(_claim(tmp_path, [
        {"type": "video", "path": "clip.mp4", "width": 270,
         "has_audio": True}, _loud()]))
    assert report["after"]["verdict"] == "PASS", report
    stream = _probe(tmp_path / "clip.fixed.mp4")["streams"][0]
    assert stream["width"] == 270


def test_dead_air_cut_respects_min_duration(tmp_path):
    _vid(tmp_path / "clip.mp4", dur=7,
         af="volume='if(between(t,2,5),0,0.5)':eval=frame")
    report = fix_claim(_claim(tmp_path, [
        _pin(min_duration=6), _loud(min_duration=6)]))
    assert report["after"]["verdict"] == "PASS", report
    assert _duration(tmp_path / "clip.fixed.mp4") >= 6


def test_dead_air_cut_respects_intentional_silence(tmp_path):
    _vid(tmp_path / "clip.mp4", dur=7,
         af="volume='if(between(t,2,5),0,0.5)':eval=frame")
    report = fix_claim(_claim(tmp_path, [
        _pin(), _loud(min_silence_ratio=0.3)]))
    assert report["after"]["verdict"] == "PASS", report


def test_broadcast_loudness_target(tmp_path):
    _vid(tmp_path / "clip.mp4")
    report = fix_claim(_claim(tmp_path, [
        _pin(), {"type": "audio", "path": "clip.mp4",
                 "not_silent": True, "min_lufs": -24,
                 "max_lufs": -22}]))
    assert report["after"]["verdict"] == "PASS", report


def test_video_named_mp3_keeps_its_video(tmp_path):
    _vid(tmp_path / "real.mp4")
    shutil.copy(tmp_path / "real.mp4", tmp_path / "clip.mp3")
    report = fix_claim(_claim(tmp_path, [
        _pin(path="clip.mp3"), _loud(path="clip.mp3")]))
    assert report["after"]["verdict"] == "PASS", report
    assert (tmp_path / "clip.fixed.mp4").is_file()


def test_audio_named_mp4_is_fixable(tmp_path):
    _run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i",
          "sine=frequency=440:duration=4", "-af", "volume=0.5",
          "-c:a", "aac", str(tmp_path / "real.m4a")])
    shutil.copy(tmp_path / "real.m4a", tmp_path / "clip.mp4")
    report = fix_claim(_claim(tmp_path, [_loud()]))
    assert report["after"]["verdict"] == "PASS", report
    assert (tmp_path / "clip.fixed.m4a").is_file()


def test_audio_only_wav_stays_48khz_and_no_reframe_note(tmp_path):
    # Source must really be 48kHz (sine defaults to 44.1kHz): the fix
    # preserves the source rate, so "stays 48kHz" needs a 48kHz input.
    _run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i",
          "sine=frequency=440:sample_rate=48000:duration=4",
          "-af", "volume=0.5", str(tmp_path / "clip.wav")])
    report = fix_claim(_claim(tmp_path, [_loud(path="clip.wav")]))
    assert report["after"]["verdict"] == "PASS", report
    stream = _probe(tmp_path / "clip.fixed.wav")["streams"][0]
    assert stream["sample_rate"] == "48000"
    assert not any("reframed" in n
                   for n in report["fixes"][0]["notes"])


def test_empty_sidecar_is_not_reported_as_burned(tmp_path):
    _vid(tmp_path / "clip.mp4")
    (tmp_path / "clip.srt").write_text("\n\n")
    report = fix_claim(_claim(tmp_path, [_pin(), _loud()]))
    entry = report["fixes"][0]
    assert entry["captions_burned"] is False
    assert any("produced no captions" in n for n in entry["notes"])


def test_landscape_overlapping_sidecar_burns(tmp_path):
    _vid(tmp_path / "clip.mp4", size="640x360")
    (tmp_path / "clip.srt").write_text(
        "1\n00:00:00,200 --> 00:00:02,000\nHello brave new world\n\n"
        "2\n00:00:01,000 --> 00:00:03,000\nOverlapping speaker here\n")
    report = fix_claim(_claim(tmp_path, [_pin(640, 360), _loud()]))
    assert report["after"]["verdict"] == "PASS", report
    assert report["fixes"][0]["captions_burned"] is True


def test_tight_max_duration_not_stretched_by_padding(tmp_path):
    _vid(tmp_path / "clip.mp4")
    report = fix_claim(_claim(tmp_path, [
        _pin(max_duration=4.05), _loud()]))
    assert report["after"]["verdict"] == "PASS", report
    assert _duration(tmp_path / "clip.fixed.mp4") <= 4.05


def test_dual_audio_tracks_are_preserved(tmp_path):
    _run(["ffmpeg", "-v", "error", "-y",
          "-f", "lavfi", "-i", "testsrc2=size=270x480:rate=24:duration=4",
          "-f", "lavfi", "-i", "sine=frequency=440:duration=4",
          "-f", "lavfi", "-i", "sine=frequency=880:duration=4",
          "-filter_complex", "[1:a]volume=0.5[a1];[2:a]volume=0.5[a2]",
          "-map", "0:v", "-map", "[a1]", "-map", "[a2]",
          "-c:v", "libx264", "-preset", "ultrafast", "-crf", "28",
          "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest",
          str(tmp_path / "clip.mp4")])
    report = fix_claim(_claim(tmp_path, [_pin(), _loud()]))
    assert report["after"]["verdict"] == "PASS", report
    streams = _probe(tmp_path / "clip.fixed.mp4")["streams"]
    assert sum(1 for s in streams if s["codec_type"] == "audio") == 2


def test_symlink_alias_is_fixed_once(tmp_path):
    _vid(tmp_path / "real.mp4")
    os.symlink("real.mp4", tmp_path / "link.mp4")
    report = fix_claim(_claim(tmp_path, [
        _pin(path="link.mp4"), _loud(path="real.mp4")]))
    assert len(report["fixes"]) == 1, report
    assert report["after"]["verdict"] == "PASS", report


def test_unicode_spaces_mono_60fps(tmp_path):
    name = "my clip ☃ é.mp4"
    _vid(tmp_path / name, rate=60, ac=1, dur=3)
    (tmp_path / "my clip ☃ é.srt").write_text(
        "1\n00:00:00,200 --> 00:00:02,000\nUnicode caption works\n")
    report = fix_claim(_claim(tmp_path, [
        _pin(path=name), _loud(path=name)]))
    assert report["after"]["verdict"] == "PASS", report
    assert report["fixes"][0]["captions_burned"] is True


def test_no_audio_video_fix_is_honest(tmp_path):
    _vid(tmp_path / "clip.mp4", audio=False)
    report = fix_claim(_claim(tmp_path, [
        _pin(), {"type": "audio", "path": "clip.mp4",
                 "not_silent": True}]))
    assert report["fixes"][0]["ok"], report
    assert report["after"]["verdict"] == "FAIL"  # cannot invent audio


def test_tiny_2s_dead_air_cut(tmp_path):
    _vid(tmp_path / "clip.mp4", dur=2,
         af="volume='if(between(t,0.5,1.5),0,0.5)':eval=frame")
    report = fix_claim(_claim(tmp_path, [_pin(), _loud()]))
    assert report["after"]["verdict"] == "PASS", report
    assert _duration(tmp_path / "clip.fixed.mp4") < 1.8


@pytest.mark.skipif(
    "libx265" not in subprocess.run(
        ["ffmpeg", "-hide_banner", "-encoders"], capture_output=True,
        text=True).stdout,
    reason="libx265 required to synthesize HDR")
def test_hdr_output_is_sdr_bt709(tmp_path):
    _run(["ffmpeg", "-v", "error", "-y",
          "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=24:duration=3",
          "-f", "lavfi", "-i", "sine=frequency=440:duration=3",
          "-af", "volume=0.5", "-vf", "format=yuv420p10le",
          "-c:v", "libx265", "-preset", "ultrafast", "-crf", "28",
          "-x265-params",
          "colorprim=bt2020:transfer=smpte2084:colormatrix=bt2020nc",
          "-color_primaries", "bt2020", "-color_trc", "smpte2084",
          "-colorspace", "bt2020nc", "-c:a", "aac", "-shortest",
          str(tmp_path / "clip.mp4")])
    report = fix_claim(_claim(tmp_path, [_pin(320, 180), _loud()]))
    assert report["after"]["verdict"] == "PASS", report
    stream = _probe(tmp_path / "clip.fixed.mp4")["streams"][0]
    assert stream.get("color_transfer") == "bt709"
    assert stream.get("color_primaries") == "bt709"
