"""Tests for opt-in forced-SFX proxies on the audio check.

Calm sparse pops pass; a rising charge-up ending loud fails
max_end_spike_db / max_tail_slope_db_per_second; wall-to-wall pops
fail max_events_per_second / min_silence_ratio. Fixtures are
synthesized with ffmpeg / wave, no binary blobs.

Run: pytest tests/test_audio_taste.py OR python3 tests/test_audio_taste.py
"""
import math
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import wave

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.claim import ClaimError, parse_claim
from showproof.checks import run_checks

FFMPEG = shutil.which("ffmpeg")


def _run(check, base):
    claim = parse_claim({"task": "t", "checks": [check]})
    claim.base_dir = base
    return run_checks(claim)[0]


def _pops(path, seconds, every, gain=0.5):
    sr = 8000
    frames = []
    for i in range(sr * seconds):
        t = i / sr
        phase = t % every
        value = (gain * math.sin(2 * math.pi * 900 * t)
                 * math.exp(-phase * 40)) if phase < 0.1 else 0.0
        frames.append(struct.pack("<h", int(value * 32767)))
    with wave.open(path, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(sr)
        out.writeframes(b"".join(frames))


def _chargeup(path):
    subprocess.run(
        [FFMPEG, "-v", "error", "-y",
         "-f", "lavfi", "-i", "sine=frequency=200:duration=30",
         "-f", "lavfi", "-i", "sine=frequency=1200:duration=6",
         "-filter_complex",
         "[0]volume=0.02[a];"
         "[1]volume='0.02+0.9*t/6':eval=frame,adelay=24000[b];"
         "[a][b]amix=inputs=2:normalize=0", path],
        check=True, capture_output=True)


def test_calm_sparse_sfx_passes():
    if not FFMPEG:
        return
    with tempfile.TemporaryDirectory() as d:
        _pops(os.path.join(d, "calm.wav"), 20, every=2.0)
        result = _run({"type": "audio", "path": "calm.wav",
                       "max_events_per_second": 2,
                       "min_silence_ratio": 0.3,
                       "max_end_spike_db": 6,
                       "max_tail_slope_db_per_second": 1.0}, d)
        assert result.passed, result.failures
        assert result.evidence["events"] >= 8
        assert result.evidence["silence_ratio"] > 0.3


def test_chargeup_finale_fails():
    if not FFMPEG:
        return
    with tempfile.TemporaryDirectory() as d:
        _chargeup(os.path.join(d, "forced.wav"))
        result = _run({"type": "audio", "path": "forced.wav",
                       "max_end_spike_db": 6,
                       "max_tail_slope_db_per_second": 1.0}, d)
        assert not result.passed
        joined = " ".join(result.failures)
        assert "ending energy" in joined, joined
        assert "charge-up" in joined, joined
        assert result.evidence["end_spike_db"] > 10


def test_wall_to_wall_sfx_fails():
    if not FFMPEG:
        return
    with tempfile.TemporaryDirectory() as d:
        _pops(os.path.join(d, "busy.wav"), 10, every=0.25)
        result = _run({"type": "audio", "path": "busy.wav",
                       "max_events_per_second": 2}, d)
        assert not result.passed
        assert "onsets" in " ".join(result.failures)
        assert result.evidence["events_per_second"] > 3


def test_motion_correlation_needs_video():
    if not FFMPEG:
        return
    with tempfile.TemporaryDirectory() as d:
        _pops(os.path.join(d, "calm.wav"), 10, every=2.0)
        result = _run({"type": "audio", "path": "calm.wav",
                       "min_motion_correlation": 0.2}, d)
        assert not result.passed
        assert "motion correlation" in " ".join(result.failures)


def test_taste_fields_validated():
    for check in (
            {"type": "audio", "path": "a.wav",
             "min_silence_ratio": 1.5},
            {"type": "audio", "path": "a.wav",
             "min_silence_ratio": 0.8, "max_silence_ratio": 0.2},
            {"type": "audio", "path": "a.wav",
             "max_events_per_second": 0},
            {"type": "audio", "path": "a.wav",
             "min_motion_correlation": 2}):
        try:
            parse_claim({"task": "t", "checks": [check]})
        except ClaimError:
            continue
        raise AssertionError(f"accepted bad check {check}")


def test_no_taste_fields_no_analysis():
    if not FFMPEG:
        return
    with tempfile.TemporaryDirectory() as d:
        _pops(os.path.join(d, "calm.wav"), 5, every=1.0)
        result = _run({"type": "audio", "path": "calm.wav"}, d)
        assert result.passed, result.failures
        assert "events" not in result.evidence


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
