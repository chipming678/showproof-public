"""Adversarial audio checks: formats, channels, rates, defects.

Bugs pinned here (all reproduced before the fix):
- Pure DC offset passed not_silent (peak -6 dB, LUFS -32 from the
  onset step); DC+tone passed with 0.5 offset and no way to bound it.
- All-NaN float audio passed as loud (volumedetect reads NaN
  samples as 0.0 dB); NaN/Inf segments passed too.
- Over-full-scale float (+6 dB) read max_volume/true_peak ~0 dB
  (volumedetect and loudnorm both saturate), and no claim field
  could bound true peak or clipping at all.
- Truncated MP3 passed min_duration on its Xing-header duration
  (2.0s claimed, 0.48s decodes); container duration was trusted.
- Antiphase stereo read silence_ratio 1.0 and 5.1 LFE-only read
  silent (mono downmix cancels/drops them; LUFS excludes LFE).
- Sub-second loud audio read silent (loudnorm gates it to -inf).
- No way to pin codec/channels/sample_rate or select among
  several audio streams; fix resampled 8kHz->48kHz and
  192kHz->48kHz, dropped extra tracks silently, ignored any
  true-peak bound.

Run: pytest tests/test_loop7_audio.py OR
     python3 tests/test_loop7_audio.py
"""
import json
import math
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import wave

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.checks import _parse_astats, _probe_number, run_checks
from showproof.claim import ClaimError, parse_claim
from showproof.explain import explain_text
from showproof.fix import _fix_audio_only, _target_tp

FFMPEG = shutil.which("ffmpeg")
REPO = os.path.join(os.path.dirname(__file__), "..")


def _run(check, base):
    claim = parse_claim({"task": "t", "checks": [check]})
    claim.base_dir = base
    return run_checks(claim)[0]


def _wav(path, chans, sr=48000, dur=2.0):
    n = int(sr * dur)
    frames = b"".join(
        struct.pack("<" + "h" * len(chans),
                    *[max(-32768, min(32767, int(f(i / sr) * 32767)))
                      for f in chans])
        for i in range(n))
    with wave.open(path, "wb") as out:
        out.setnchannels(len(chans))
        out.setsampwidth(2)
        out.setframerate(sr)
        out.writeframes(frames)


def _float_wav(path, fn, sr=48000, dur=2.0):
    raw = b"".join(struct.pack("<f", fn(i / sr))
                   for i in range(int(sr * dur)))
    subprocess.run(
        [FFMPEG, "-v", "error", "-y", "-f", "f32le", "-ar", str(sr),
         "-ac", "1", "-i", "-", "-c:a", "pcm_f32le", path],
        input=raw, check=True, capture_output=True)


def _transcode(src, dst, *args):
    subprocess.run([FFMPEG, "-v", "error", "-y", "-i", src, *args, dst],
                   check=True, capture_output=True)


def _sine(amp=0.25, freq=440):
    return lambda t: amp * math.sin(2 * math.pi * freq * t)


ZERO = lambda t: 0.0  # noqa: E731


def test_formats_and_format_pins():
    if not FFMPEG:
        return
    with tempfile.TemporaryDirectory() as d:
        _wav(os.path.join(d, "master.wav"), [_sine(), _sine()])
        cases = [("tone.mp3", ["-c:a", "libmp3lame", "-b:a", "128k"],
                  "mp3"),
                 ("tone.flac", ["-c:a", "flac"], "flac"),
                 ("tone.opus", ["-c:a", "libopus", "-b:a", "96k"],
                  "opus")]
        for name, args, codec in cases:
            _transcode(os.path.join(d, "master.wav"),
                       os.path.join(d, name), *args)
            result = _run({"type": "audio", "path": name,
                           "min_duration": 1.9, "min_lufs": -20,
                           "max_lufs": -10, "audio_codec": codec,
                           "channels": 2, "sample_rate": 48000,
                           "max_true_peak_db": -1,
                           "max_dc_offset": 0.01,
                           "max_clipped_ratio": 0.01}, d)
            assert result.passed, (name, result.failures)
            assert result.evidence["audio_codec"] == codec, result.evidence
            assert result.evidence["nan_samples"] == 0, result.evidence
        # Wrong pins fail, each naming the field.
        for pin in ({"audio_codec": "flac"}, {"channels": 1},
                    {"sample_rate": 44100}):
            result = _run({"type": "audio", "path": "tone.mp3", **pin}, d)
            assert not result.passed, pin
            assert list(pin)[0] in " ".join(result.failures), \
                result.failures
        # Codec allowlist, case-insensitive.
        result = _run({"type": "audio", "path": "tone.mp3",
                       "audio_codec": ["AAC", "MP3"]}, d)
        assert result.passed, result.failures


def test_mono_stereo_51_and_sample_rates():
    if not FFMPEG:
        return
    with tempfile.TemporaryDirectory() as d:
        _wav(os.path.join(d, "mono.wav"), [_sine()])
        _wav(os.path.join(d, "sr8000.wav"), [_sine()], sr=8000)
        _wav(os.path.join(d, "sr192k.wav"), [_sine()], sr=192000)
        # 5.1 order FL FR FC LFE BL BR: center-only and LFE-only.
        _wav(os.path.join(d, "center51.wav"),
             [ZERO, ZERO, _sine(0.5), ZERO, ZERO, ZERO])
        _wav(os.path.join(d, "lfe51.wav"),
             [ZERO, ZERO, ZERO, _sine(0.9, 60), ZERO, ZERO])
        for name, pin in [("mono.wav", {"channels": 1}),
                          ("sr8000.wav", {"sample_rate": 8000}),
                          ("sr192k.wav", {"sample_rate": 192000}),
                          ("center51.wav", {"channels": 6}),
                          ("lfe51.wav", {"channels": 6})]:
            result = _run({"type": "audio", "path": name, **pin}, d)
            assert result.passed, (name, result.failures)
            assert result.evidence["silent"] is False
        # LFE-only: LUFS is -inf (loudnorm excludes LFE) yet audible,
        # and taste windows must not read it as silence.
        result = _run({"type": "audio", "path": "lfe51.wav",
                       "max_silence_ratio": 0.5}, d)
        assert result.passed, result.failures
        assert result.evidence["integrated_lufs"] == "-inf"
        assert result.evidence["silence_ratio"] == 0.0


def test_antiphase_stereo_is_not_silence():
    if not FFMPEG:
        return
    with tempfile.TemporaryDirectory() as d:
        _wav(os.path.join(d, "anti.wav"),
             [_sine(0.5), lambda t: -0.5 * math.sin(
                 2 * math.pi * 440 * t)])
        result = _run({"type": "audio", "path": "anti.wav",
                       "max_silence_ratio": 0.5,
                       "max_events_per_second": 5}, d)
        assert result.passed, result.failures
        assert result.evidence["silence_ratio"] == 0.0
        assert result.evidence["events"] == 1


def test_dc_offset_is_not_sound_and_is_boundable():
    if not FFMPEG:
        return
    with tempfile.TemporaryDirectory() as d:
        _wav(os.path.join(d, "dc.wav"), [lambda t: 0.5])
        _wav(os.path.join(d, "dc_fade.wav"),
             [lambda t: 0.5 * min(1.0, t / 0.5)], dur=4.0)
        _wav(os.path.join(d, "dc_tone.wav"),
             [lambda t: 0.5 + 0.25 * math.sin(2 * math.pi * 440 * t)])
        _wav(os.path.join(d, "dc_small.wav"),
             [lambda t: 0.005 + 0.25 * math.sin(
                 2 * math.pi * 440 * t)])
        for name in ("dc.wav", "dc_fade.wav"):
            result = _run({"type": "audio", "path": name}, d)
            assert not result.passed, name
            assert result.evidence["silent"] is True
            assert result.evidence["dc_offset"] > 0.4
        # Real tone riding on huge DC: audible, but boundable.
        result = _run({"type": "audio", "path": "dc_tone.wav"}, d)
        assert result.passed, result.failures
        result = _run({"type": "audio", "path": "dc_tone.wav",
                       "max_dc_offset": 0.01}, d)
        assert not result.passed
        assert "DC offset" in " ".join(result.failures)
        result = _run({"type": "audio", "path": "dc_small.wav",
                       "max_dc_offset": 0.01}, d)
        assert result.passed, result.failures


def test_clipping_and_true_peak_bounds():
    if not FFMPEG:
        return
    with tempfile.TemporaryDirectory() as d:
        _wav(os.path.join(d, "square.wav"),
             [lambda t: 1.0 if math.sin(2 * math.pi * 440 * t) >= 0
              else -1.0])
        _wav(os.path.join(d, "fullsine.wav"), [_sine(1.0)])
        result = _run({"type": "audio", "path": "square.wav",
                       "max_clipped_ratio": 0.5}, d)
        assert not result.passed
        assert result.evidence["clipped_ratio"] > 0.9
        # Inter-sample overs: square's true peak exceeds 0 dBTP.
        assert result.evidence["true_peak_db"] > 1.0
        result = _run({"type": "audio", "path": "square.wav",
                       "max_true_peak_db": -1}, d)
        assert not result.passed
        assert "true peak" in " ".join(result.failures)
        # A full-scale sine is hot but not hard-clipped.
        result = _run({"type": "audio", "path": "fullsine.wav",
                       "max_clipped_ratio": 0.5}, d)
        assert result.passed, result.failures
        assert 0.1 < result.evidence["clipped_ratio"] < 0.5


def test_float_over_full_scale_and_intersample_peak():
    if not FFMPEG:
        return
    with tempfile.TemporaryDirectory() as d:
        _float_wav(os.path.join(d, "over.wav"), _sine(2.0))
        result = _run({"type": "audio", "path": "over.wav",
                       "max_true_peak_db": -1}, d)
        assert not result.passed
        # +6 dB material must not read as 0 dB.
        assert result.evidence["sample_peak_db"] > 5.9
        assert result.evidence["true_peak_db"] > 5.9
        # fs/4 sine at 45 degrees: samples at +-1, true peak +3 dB.
        _float_wav(os.path.join(d, "tp.wav"),
                   lambda t: 1.4142 * math.sin(
                       2 * math.pi * 12000 * t + math.pi / 4))
        result = _run({"type": "audio", "path": "tp.wav",
                       "max_true_peak_db": 1}, d)
        assert not result.passed
        assert abs(result.evidence["sample_peak_db"]) < 0.1
        assert result.evidence["true_peak_db"] > 2.5


def test_nan_inf_samples_always_fail():
    if not FFMPEG:
        return
    with tempfile.TemporaryDirectory() as d:
        _float_wav(os.path.join(d, "allnan.wav"),
                   lambda t: float("nan"))
        _float_wav(os.path.join(d, "nanseg.wav"),
                   lambda t: float("nan") if 0.5 < t < 0.6
                   else 0.25 * math.sin(2 * math.pi * 440 * t))
        _float_wav(os.path.join(d, "infseg.wav"),
                   lambda t: float("inf") if 0.5 < t < 0.6
                   else 0.25 * math.sin(2 * math.pi * 440 * t))
        result = _run({"type": "audio", "path": "allnan.wav",
                       "max_true_peak_db": 10}, d)
        assert not result.passed
        assert result.evidence["nan_samples"] > 0
        assert result.evidence["max_volume_db"] == "nan"
        assert result.evidence["true_peak_db"] == "nan"
        json.dumps(result.evidence)  # receipt must stay valid JSON
        for name, key in [("nanseg.wav", "nan_samples"),
                          ("infseg.wav", "inf_samples")]:
            result = _run({"type": "audio", "path": name}, d)
            assert not result.passed, name
            assert result.evidence[key] > 0


def test_truncated_files_fail_decoded_duration():
    if not FFMPEG:
        return
    with tempfile.TemporaryDirectory() as d:
        _wav(os.path.join(d, "master.wav"), [_sine(), _sine()])
        for name, args in [("tone.mp3", ["-c:a", "libmp3lame"]),
                           ("tone.flac", ["-c:a", "flac"])]:
            _transcode(os.path.join(d, "master.wav"),
                       os.path.join(d, name), *args)
            data = open(os.path.join(d, name), "rb").read()
            trunc = "trunc" + os.path.splitext(name)[1]
            with open(os.path.join(d, trunc), "wb") as out:
                out.write(data[:len(data) // 4])
            result = _run({"type": "audio", "path": trunc,
                           "min_duration": 1.9}, d)
            assert not result.passed, trunc
            assert result.evidence["decoded_duration"] < 1.0
            assert result.evidence["container_duration"] > 1.9
            assert "truncated" in " ".join(result.failures)


def test_multi_track_selection():
    if not FFMPEG:
        return
    with tempfile.TemporaryDirectory() as d:
        _wav(os.path.join(d, "sil.wav"), [ZERO, ZERO])
        _wav(os.path.join(d, "loud.wav"), [_sine(0.5), _sine(0.5)])
        subprocess.run(
            [FFMPEG, "-v", "error", "-y",
             "-i", os.path.join(d, "sil.wav"),
             "-i", os.path.join(d, "loud.wav"),
             "-map", "0:a", "-map", "1:a", "-c:a", "aac",
             os.path.join(d, "multi.m4a")],
            check=True, capture_output=True)
        result = _run({"type": "audio", "path": "multi.m4a"}, d)
        assert not result.passed  # first track is silent
        assert result.evidence["audio_streams"] == 2
        result = _run({"type": "audio", "path": "multi.m4a",
                       "audio_stream": 1,
                       "max_silence_ratio": 0.5}, d)
        assert result.passed, result.failures
        result = _run({"type": "audio", "path": "multi.m4a",
                       "audio_stream": 5}, d)
        assert not result.passed
        assert "audio_stream 5" in " ".join(result.failures)


def test_short_and_quiet():
    if not FFMPEG:
        return
    with tempfile.TemporaryDirectory() as d:
        _wav(os.path.join(d, "short.wav"), [_sine(0.5)], dur=0.3)
        _wav(os.path.join(d, "quiet.wav"), [_sine(0.0001)])
        result = _run({"type": "audio", "path": "short.wav"}, d)
        assert result.passed, result.failures
        result = _run({"type": "audio", "path": "quiet.wav"}, d)
        assert not result.passed
        assert result.evidence["silent"] is True


def test_fix_preserves_rate_and_honours_tp_bound():
    if not FFMPEG:
        return
    with tempfile.TemporaryDirectory() as d:
        for name, sr in [("sr8000.wav", 8000), ("sr192k.wav", 192000)]:
            _wav(os.path.join(d, name), [_sine(0.9)], sr=sr)
            out = os.path.join(d, "fixed_" + name)
            detail = _fix_audio_only(os.path.join(d, name), out,
                                     target_lufs=-14.0, target_tp=-3.5)
            assert detail["sample_rate"] == sr, detail
            result = _run({"type": "audio",
                           "path": os.path.basename(out),
                           "sample_rate": sr, "channels": 1,
                           "min_lufs": -16, "max_lufs": -12,
                           "max_true_peak_db": -3}, d)
            assert result.passed, (name, result.failures)
        assert _target_tp([{"type": "audio",
                            "max_true_peak_db": -3}]) == -3.5
        assert _target_tp([{"type": "audio"}]) == -1.0
        assert _target_tp([{"type": "audio",
                            "max_true_peak_db": 0}]) == -1.0


def test_fix_selected_stream_reports_dropped_tracks():
    if not FFMPEG:
        return
    with tempfile.TemporaryDirectory() as d:
        _wav(os.path.join(d, "sil.wav"), [ZERO, ZERO])
        _wav(os.path.join(d, "loud.wav"), [_sine(0.9), _sine(0.9)])
        subprocess.run(
            [FFMPEG, "-v", "error", "-y",
             "-i", os.path.join(d, "sil.wav"),
             "-i", os.path.join(d, "loud.wav"),
             "-map", "0:a", "-map", "1:a", "-c:a", "aac",
             os.path.join(d, "multi.m4a")],
            check=True, capture_output=True)
        out = os.path.join(d, "multi.fixed.m4a")
        detail = _fix_audio_only(os.path.join(d, "multi.m4a"), out,
                                 target_lufs=-14.0, stream_index=1)
        assert detail["extra_audio_tracks_dropped"] == 1
        result = _run({"type": "audio", "path": "multi.fixed.m4a",
                       "min_lufs": -16, "max_lufs": -12}, d)
        assert result.passed, result.failures


def test_validation_and_schema_and_explain():
    bad = [{"channels": 0}, {"channels": 2.0},
           {"sample_rate": "48000"}, {"audio_stream": -1},
           {"audio_stream": True}, {"max_dc_offset": -0.1},
           {"max_clipped_ratio": 1.5}, {"audio_codec": []},
           {"audio_codec": "mp 3"}, {"max_true_peak_db": "loud"}]
    for pin in bad:
        try:
            parse_claim({"task": "t", "checks": [
                {"type": "audio", "path": "a.wav", **pin}]})
        except ClaimError:
            continue
        raise AssertionError(f"accepted bad audio pin {pin}")
    with open(os.path.join(REPO, "claim.schema.json")) as fh:
        schema = json.load(fh)
    audio_props = set()
    for variant in schema["properties"]["checks"]["items"]["oneOf"]:
        props = variant.get("properties", {})
        if props.get("type", {}).get("const") == "audio":
            audio_props = set(props)
    assert {"max_true_peak_db", "max_dc_offset", "max_clipped_ratio",
            "audio_stream", "audio_codec", "channels",
            "sample_rate"} <= audio_props
    claim = parse_claim({"task": "t", "checks": [
        {"type": "audio", "path": "a.wav", "max_true_peak_db": -1,
         "channels": 2}]})
    text = explain_text(claim)
    assert "true peak" in text and "channels" in text


def test_astats_parser_and_probe_numbers():
    assert _probe_number("N/A") == 0.0
    assert _probe_number("inf") == 0.0
    assert _probe_number("2.5") == 2.5
    err = "\n".join([
        "[Parsed_astats_0 @ 0x1] Channel: 1",
        "[Parsed_astats_0 @ 0x1] DC offset: 0.500000",
        "[Parsed_astats_0 @ 0x1] Min level: 16383.000000",
        "[Parsed_astats_0 @ 0x1] Max level: 16383.000000",
        "[Parsed_astats_0 @ 0x1] Peak level dB: -6.020865",
        "[Parsed_astats_0 @ 0x1] RMS level dB: -6.020865",
        "[Parsed_astats_0 @ 0x1] Overall",
        "[Parsed_astats_0 @ 0x1] DC offset: 0.500000",
        "[Parsed_astats_0 @ 0x1] Peak level dB: -6.020865",
        "[Parsed_astats_0 @ 0x1] Number of samples: 96000",
    ])
    stats = _parse_astats(err)
    assert stats["dc_offset"] == 0.5
    assert stats["dc_dominance"] > 0.99
    assert stats["ac_peak_db"] < -60
    assert stats["frames"] == 96000
    assert _parse_astats("no astats here") is None


if __name__ == "__main__":
    failures = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print(f"PASS {name}")
            except Exception as exc:  # noqa: BLE001
                failures += 1
                print(f"FAIL {name}: {exc!r}")
    total = sum(1 for n in globals() if n.startswith("test_"))
    print(f"\n{total - failures}/{total} passed")
    raise SystemExit(1 if failures else 0)
