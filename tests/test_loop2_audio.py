"""Regression tests: decaying sounds must not double-count onsets.

Bug (found on examples/junks/junk-01-bouncing-ball, 19 real sounds
vs 29 detected): a thump/bell still decaying at refractory expiry
(+0.20s) re-triggered because the previous-0.5s median still
reflected the silence before it. Fix: an onset must also rise
>=2 dB over the immediately previous 50ms window. The fixtures in
test_audio_taste.py gate decay at 0.1s, so they never saw this;
these fixtures ring for ~1s like real thumps/bells.

Run: pytest tests/test_loop2_audio.py OR
     python3 tests/test_loop2_audio.py
"""
import math
import os
import shutil
import struct
import sys
import tempfile
import wave

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.claim import parse_claim
from showproof.checks import run_checks

FFMPEG = shutil.which("ffmpeg")
REPO = os.path.join(os.path.dirname(__file__), "..")


def _run(check, base):
    claim = parse_claim({"task": "t", "checks": [check]})
    claim.base_dir = base
    return run_checks(claim)[0]


def _bursts(path, seconds, every, decay, gate, offset=0.0, gain=0.5):
    """Decaying sine bursts; gate = audible tail length per burst."""
    sr = 8000
    frames = []
    for i in range(sr * seconds):
        t = i / sr - offset
        phase = t % every if t >= 0 else gate
        value = (gain * math.sin(2 * math.pi * 300 * t)
                 * math.exp(-phase * decay)) if phase < gate else 0.0
        frames.append(struct.pack("<h", int(value * 32767)))
    with wave.open(path, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(sr)
        out.writeframes(b"".join(frames))


def test_sparse_ringing_counts_each_sound_once():
    if not FFMPEG:
        return
    with tempfile.TemporaryDirectory() as d:
        # 10 bell-like rings (slow decay, ~1.5s tail) at 1,3,...,19s.
        # Pre-fix this detected 20: a phantom at +0.20s after each.
        _bursts(os.path.join(d, "bells.wav"), 20, every=2.0,
                decay=3.0, gate=1.5, offset=1.0)
        result = _run({"type": "audio", "path": "bells.wav",
                       "max_events_per_second": 1}, d)
        assert result.passed, result.failures
        assert result.evidence["events"] == 10, result.evidence
        assert result.evidence["event_times"] == [
            float(t) for t in range(1, 20, 2)]


def test_sparse_thumps_count_each_sound_once():
    if not FFMPEG:
        return
    with tempfile.TemporaryDirectory() as d:
        # 10 faster-decaying thumps; pre-fix also 20 (phantom +0.20s).
        _bursts(os.path.join(d, "thumps.wav"), 20, every=2.0,
                decay=14.0, gate=0.6, offset=1.0)
        result = _run({"type": "audio", "path": "thumps.wav",
                       "max_events_per_second": 1}, d)
        assert result.passed, result.failures
        assert result.evidence["events"] == 10, result.evidence


def test_sustained_tone_is_one_onset():
    if not FFMPEG:
        return
    with tempfile.TemporaryDirectory() as d:
        sr = 8000
        frames = [
            struct.pack("<h", int(
                (0.5 * math.sin(2 * math.pi * 440 * i / sr)
                 if sr <= i < 4 * sr else 0.0) * 32767))
            for i in range(sr * 6)]
        with wave.open(os.path.join(d, "tone.wav"), "wb") as out:
            out.setnchannels(1)
            out.setsampwidth(2)
            out.setframerate(sr)
            out.writeframes(b"".join(frames))
        result = _run({"type": "audio", "path": "tone.wav",
                       "max_events_per_second": 2}, d)
        assert result.evidence["events"] == 1, result.evidence


def test_dense_ringing_still_fails_density():
    if not FFMPEG:
        return
    with tempfile.TemporaryDirectory() as d:
        # Ringing bursts every 0.3s: each new burst rises sharply
        # over the decayed tail, so all ~34 must still count.
        _bursts(os.path.join(d, "dense.wav"), 10, every=0.3,
                decay=14.0, gate=0.3)
        result = _run({"type": "audio", "path": "dense.wav",
                       "max_events_per_second": 2}, d)
        assert not result.passed
        assert "onsets" in " ".join(result.failures)
        assert result.evidence["events"] >= 30, result.evidence
        assert result.evidence["events_per_second"] > 3


def test_junk01_bouncing_ball_counts_19():
    # Calibration against the real scrap that exposed the bug:
    # 19 event-tied sounds (15 thumps, 1 spring, 3 bells), 24s.
    # Pre-fix: 29 onsets (1.21/s). Post-fix: 19 (0.79/s).
    base = os.path.join(REPO, "examples", "junks",
                        "junk-01-bouncing-ball")
    if not FFMPEG or not os.path.exists(os.path.join(base, "final.mp4")):
        return
    result = _run({"type": "audio", "path": "final.mp4",
                   "max_events_per_second": 1.5}, base)
    assert result.passed, result.failures
    assert result.evidence["events"] == 19, result.evidence
    times = result.evidence["event_times"]
    assert all(b - a > 0.3 for a, b in zip(times, times[1:])), times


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
