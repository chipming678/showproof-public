"""Loop-49 adversarial audio round 3.

Bugs pinned here (all reproduced before the fix):
- A lone audible hit in the final ~50ms failed not_silent as
  "inaudible": the audible-band afftfilt branch never flushed its
  last FFT window (audible-mean -87dB for a -2dB-peak 440Hz hit).
- Quiet-but-audible content (peak -40dB) under a loud ultrasonic
  tone failed as inaudible on the mean-collapse diff alone, while
  a 10ms ultrasonic burst passed not_silent unmeasured (the
  audible branch was skipped below 512 samples).
- 2s of audio starting at t=5 in a 7s container passed
  min_duration 6 (decoded timeline includes the start offset),
  and taste windows decoded it as if at t=0 (silence_ratio 0,
  event at 0.0, motion correlation shifted by the offset).
- A loud 0.2s sting reads -inf LUFS (loudnorm's 400ms gating
  block): it PASSED max_lufs -10 unmeasured and failed min_lufs
  as "too quiet".
- Extension lies passed: WAV named .mp3, Opus named .mp3/.wav
  (the image check already rejects the same lie).
- Taste windows held the whole band decode in RAM (~1.8GB for an
  hour of stereo at 16 channels x 16kHz s16); now streamed.

Attacked and already sound (pinned where cheap): text/empty
files named .wav fail cleanly; a zeroed middle third of a loud
MP3 fails decoded-duration/truncation; a single-sample click in
60s passes not_silent+min_duration but fails min_lufs and
max_silence_ratio (not_silent alone is a weak claim by design --
silence is allowed, sounds tie to events). Known limits, not
pinned: a 5ms ultrasonic burst still passes (its spectrum is
click-wide), 10-14Hz full-scale tones pass (felt more than
heard, leakage indistinguishable from quiet audible content),
and taste windows resample to 16kHz so a continuous 12kHz tone
reads silence_ratio ~0.98 there (not_silent/LUFS still judge it
at full rate; superseded loop-113, taste now decodes at 32kHz).
"""
import math
import os
import shutil
import struct
import subprocess
import sys
import wave

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

from showproof.checks import _stream_window_db, run_checks  # noqa: E402
from showproof.claim import parse_claim  # noqa: E402

pytestmark = pytest.mark.skipif(
    not shutil.which("ffmpeg") or not shutil.which("ffprobe"),
    reason="ffmpeg/ffprobe required")

SR = 48000


def _wav(path, fn, dur=2.0, sr=SR):
    n = int(sr * dur)
    with wave.open(str(path), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(sr)
        out.writeframes(b"".join(
            struct.pack("<h", max(-32768, min(
                32767, int(fn(i / sr) * 32767))))
            for i in range(n)))


def _sine(amp, freq):
    return lambda t: amp * math.sin(2 * math.pi * freq * t)


@pytest.fixture(scope="module")
def media(tmp_path_factory):
    d = tmp_path_factory.mktemp("loop49")
    # Lone audible hit: mid-file control vs final 40ms.
    _wav(d / "hit_mid.wav",
         lambda t: 0.8 * math.sin(2 * math.pi * 440 * t)
         if 1.5 <= t < 1.54 else 0.0, dur=3.0)
    _wav(d / "hit_end.wav",
         lambda t: 0.8 * math.sin(2 * math.pi * 440 * t)
         if t >= 2.96 else 0.0, dur=3.0)
    # Short bursts: ultrasonic vs audible, same length/level.
    _wav(d / "us10ms.wav", _sine(0.9, 19000), dur=0.01)
    _wav(d / "us20ms.wav", _sine(0.9, 19000), dur=0.02)
    _wav(d / "tone10ms.wav", _sine(0.9, 440), dur=0.01)
    # Ultrasonic bed + quiet audible tone (peak -40dB), and a
    # version 20dB quieter still (peak -60dB, at the silence line).
    _wav(d / "mix_audible.wav",
         lambda t: 0.7 * math.sin(2 * math.pi * 19000 * t)
         + 0.01 * math.sin(2 * math.pi * 440 * t))
    _wav(d / "mix_faint.wav",
         lambda t: 0.7 * math.sin(2 * math.pi * 19000 * t)
         + 0.001 * math.sin(2 * math.pi * 440 * t))
    _wav(d / "ultrasonic.wav", _sine(0.9, 19000))
    _wav(d / "infrasonic.wav", _sine(0.9, 5))
    _wav(d / "bass30.wav", _sine(0.9, 30))
    # Loud sting shorter than loudnorm's gating block; silence.
    _wav(d / "sting.wav", _sine(0.5, 440), dur=0.2)
    _wav(d / "silence.wav", lambda t: 0.0)
    _wav(d / "tone.wav", _sine(0.5, 440))
    # Extension lies and honest controls.
    shutil.copy(d / "tone.wav", d / "lie.mp3")
    shutil.copy(d / "tone.wav", d / "unknown.bin")
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-i", str(d / "tone.wav"),
         "-c:a", "libopus", str(d / "real.opus")],
        check=True, capture_output=True)
    shutil.copy(d / "real.opus", d / "lie.wav")
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-i", str(d / "tone.wav"),
         "-c:a", "libmp3lame", str(d / "real.mp3")],
        check=True, capture_output=True)
    # Audio starting at t=5 inside a 7s container.
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y",
         "-f", "lavfi", "-i", "color=black:s=64x64:r=10:d=7",
         "-itsoffset", "5", "-i", str(d / "tone.wav"),
         "-map", "0:v", "-map", "1:a", "-c:v", "libx264",
         "-pix_fmt", "yuv420p", "-c:a", "aac",
         str(d / "offset.mp4")],
        check=True, capture_output=True)
    (d / "text.wav").write_text("hello world " * 100)
    (d / "empty.wav").write_bytes(b"")
    return d


def _check(media, check):
    claim = parse_claim({"task": "loop49", "checks": [check]})
    claim.base_dir = str(media)
    return run_checks(claim)[0]


def test_hit_in_final_50ms_is_audible(media):
    end = _check(media, {"type": "audio", "path": "hit_end.wav",
                         "not_silent": True})
    mid = _check(media, {"type": "audio", "path": "hit_mid.wav",
                         "not_silent": True})
    assert mid.passed, mid.failures
    assert end.passed, end.failures
    # Same hit, same audible-band mean wherever it sits.
    assert abs(end.evidence["audible_mean_db"]
               - mid.evidence["audible_mean_db"]) < 3


@pytest.mark.parametrize("name", ["us10ms.wav", "us20ms.wav",
                                  "ultrasonic.wav", "infrasonic.wav",
                                  "mix_faint.wav"])
def test_out_of_band_only_is_not_sound(media, name):
    r = _check(media, {"type": "audio", "path": name,
                       "not_silent": True})
    assert not r.passed
    assert any("inaudible" in f for f in r.failures), r.failures


@pytest.mark.parametrize("name", ["tone10ms.wav", "mix_audible.wav",
                                  "bass30.wav", "tone.wav"])
def test_audible_controls_pass(media, name):
    r = _check(media, {"type": "audio", "path": name,
                       "not_silent": True})
    assert r.passed, r.failures


def test_start_offset_is_not_audio_duration(media):
    r = _check(media, {"type": "audio", "path": "offset.mp4",
                       "min_duration": 6, "not_silent": True})
    assert not r.passed
    assert r.evidence["audio_start_offset_s"] > 4
    assert r.evidence["decoded_duration"] < 3
    assert r.evidence["container_duration"] > 6
    # The audio that exists is honestly 2s, and taste windows sit
    # on the container timeline: ~5/7 silence, event at ~5s.
    ok = _check(media, {"type": "audio", "path": "offset.mp4",
                        "min_duration": 1.5, "max_duration": 3,
                        "max_silence_ratio": 0.9})
    assert ok.passed, ok.failures
    assert 0.6 < ok.evidence["silence_ratio"] < 0.85
    assert ok.evidence["event_times"][0] > 4.5


def test_short_loud_sting_lufs_bounds_are_unmeasurable(media):
    loud = _check(media, {"type": "audio", "path": "sting.wav",
                          "max_lufs": -10})
    assert not loud.passed
    assert any("unmeasurable" in f for f in loud.failures)
    quiet = _check(media, {"type": "audio", "path": "sting.wav",
                           "min_lufs": -20})
    assert not quiet.passed
    assert any("unmeasurable" in f for f in quiet.failures)
    # A bound the mean volume cannot plausibly breach still passes,
    # as does silence under a max bound (genuinely quiet -inf).
    assert _check(media, {"type": "audio", "path": "sting.wav",
                          "max_lufs": 0}).passed
    assert _check(media, {"type": "audio", "path": "silence.wav",
                          "not_silent": False,
                          "max_lufs": -10}).passed


@pytest.mark.parametrize("name", ["lie.mp3", "lie.wav"])
def test_audio_extension_lie_fails(media, name):
    r = _check(media, {"type": "audio", "path": name,
                       "not_silent": True})
    assert not r.passed
    assert any("named" in f for f in r.failures), r.failures
    assert r.evidence["container_format"]


@pytest.mark.parametrize("name", ["real.mp3", "real.opus",
                                  "unknown.bin", "tone.wav"])
def test_honest_or_unknown_extension_passes(media, name):
    r = _check(media, {"type": "audio", "path": name,
                       "not_silent": True})
    assert r.passed, r.failures


@pytest.mark.parametrize("name", ["text.wav", "empty.wav"])
def test_junk_file_fails_cleanly(media, name):
    r = _check(media, {"type": "audio", "path": name})
    assert not r.passed
    assert r.failures


def test_streamed_windows_match_pattern_and_timeout(media):
    # 2s tone -> 40 windows of 50ms, all loud; streamed reader
    # keeps only dB values, and its timer kills a hung producer.
    windows, bands = None, None
    from showproof.checks import _audio_windows_db_uncached
    windows, bands = _audio_windows_db_uncached(
        "ffmpeg", str(media / "tone.wav"), 30, 0, 1)
    assert len(windows) == 40
    assert all(w > -20 for w in windows)
    assert bands is not None and len(bands) == 40
    with pytest.raises(subprocess.TimeoutExpired):
        _stream_window_db(
            [sys.executable, "-c", "import time; time.sleep(30)"],
            1, 400, 0.5)
