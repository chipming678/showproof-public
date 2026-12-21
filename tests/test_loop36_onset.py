"""Onset-over-bed improvement tests (cycle 36).

Gaps from the junks: junk-15 floor-marker ticks 3/6 under the
motor hum, junk-12 second gull flap missed, junk-16 pole thock
missed under wash. Band data at the missed ticks showed three
mechanisms: (1) a tick stands only 4.4-4.9 dB over its hum
band -- under the 5 dB CFAR floor -- while jumping >5 dB in
one window; (2) a loud event 1-2s earlier (door clunk, hum
restart) inflates the 2s MAD history (1.7-2.6 dB) and pins
the CFAR bar at 8 dB after the bed is steady again (1s MAD
0.3-0.6); (3) periodic hits ~0.4s apart fell inside the
0.45s per-band refractory (gull flap pair 17.0/17.42s, sharp
7.9 dB rise, blocked by refractory alone).

Fix (checks.py _audio_taste_failures): CFAR floor 5 -> 4 dB
for sharp hits only (sub-5 contrast needs a >=3.5 dB
one-window rise, so a bed creeping up does not count); a
demonstrably steady last 1s (MAD <=0.65 dB) overrides the
contaminated 2s MAD; per-band refractory 0.45 -> 0.4s.
Trusting a volatile bed's quietest second added gust/crackle
phantoms in synthetic bed-only controls (rolling/sizzle/
wind/wash/hum, 21 beds: 5 phantoms before and after with the
steadiness gate, 9 without it), hence the gate.

Calibration on sfx.wav, old -> new: junk-15 23 -> 26 (ticks
3/6 -> 6/6), junk-12 14 -> 15 (second flap), junk-16 14 ->
16 (pole thock + stroke), junk-03 15 -> 18 (second chirp of
each birdsong call), junk-06 12 -> 13 (panel whirr);
junk-08 13, junk-11 14 and every other junk unchanged.
Silence stays 0; dense sharp SFX still fails density.

Run: pytest tests/test_loop36_onset.py OR
     python3 tests/test_loop36_onset.py
"""
import math
import os
import random
import shutil
import sys
import tempfile
import wave
from array import array

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.checks import _audio_taste_failures

FFMPEG = shutil.which("ffmpeg")
REPO = os.path.join(os.path.dirname(__file__), "..")
SR = 16000


def _write_wav(path, samples):
    frames = array("h", [max(-32767, min(32767, int(s * 32767)))
                         for s in samples])
    if sys.byteorder == "big":
        frames.byteswap()
    with wave.open(path, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(SR)
        out.writeframes(frames.tobytes())


def _norm(raw, rms):
    level = math.sqrt(sum(v * v for v in raw) / len(raw)) or 1.0
    return [v * rms / level for v in raw]


def _hum(seconds, rms=0.10):
    """Motor hum: 120 Hz + harmonics, steady like junk-15."""
    out = []
    for i in range(int(seconds * SR)):
        t = i / SR
        out.append(math.sin(2 * math.pi * 120 * t)
                   + 0.5 * math.sin(2 * math.pi * 240 * t)
                   + 0.25 * math.sin(2 * math.pi * 360 * t)
                   + 0.12 * math.sin(2 * math.pi * 600 * t))
    return _norm(out, rms)


def _wind(seconds, seed=2, rms=0.10):
    """Lowpassed noise with slow AM: a gusting wind bed.
    Seed 2 produced a phantom gust onset when the CFAR bar
    trusted the quietest 1s of a volatile bed."""
    rng = random.Random(seed)
    acc1 = acc2 = 0.0
    out = []
    for i in range(int(seconds * SR)):
        x = rng.gauss(0.0, 1.0)
        acc1 += 0.2 * (x - acc1)
        acc2 += 0.2 * (acc1 - acc2)
        gain = 1 + 0.4 * math.sin(2 * math.pi * 0.5 * i / SR)
        out.append(acc2 * gain)
    return _norm(out, rms)


def _hiss(seconds, seed=3, rms=0.08):
    """Highpassed noise: a sizzle bed filling every band."""
    rng = random.Random(seed)
    acc = 0.0
    out = []
    for _ in range(int(seconds * SR)):
        x = rng.gauss(0.0, 1.0)
        acc += 0.25 * (x - acc)
        out.append(x - acc)
    return _norm(out, rms)


def _tick(amp, freq=1800):
    return [amp * math.sin(2 * math.pi * freq * i / SR)
            * math.exp(-60 * i / SR)
            for i in range(int(0.05 * SR))]


def _click(amp=0.35):
    rng = random.Random(4)
    return [amp * rng.gauss(0.0, 0.6) * math.exp(-50 * i / SR)
            for i in range(int(0.06 * SR))]


def _clunk(amp=0.6):
    return [amp * math.sin(2 * math.pi * 90 * i / SR)
            * math.exp(-14 * i / SR)
            for i in range(int(0.4 * SR))]


def _add(samples, at, signal):
    start = int(at * SR)
    for i, value in enumerate(signal):
        if start + i < len(samples):
            samples[start + i] += value


def _taste(samples, bound=99):
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "bed.wav")
        _write_wav(path, samples)
        evidence = {}
        failures = _audio_taste_failures(
            {"max_events_per_second": bound}, path, evidence, 120)
        return evidence, failures


def _near(times, target, tol=0.2):
    return any(abs(t - target) <= tol for t in times)


def test_periodic_ticks_at_0p4s_all_count():
    if not FFMPEG:
        return
    # Ticks 0.4s apart over a hum: the old 0.45s per-band
    # refractory swallowed every second one.
    samples = _hum(9)
    times = [3.0 + 0.4 * k for k in range(6)]
    for at in times:
        _add(samples, at, _tick(0.35))
    evidence, failures = _taste(samples)
    assert not failures, failures
    for target in times:
        assert _near(evidence["event_times"], target), evidence


def test_tick_after_loud_clunk_counts():
    if not FFMPEG:
        return
    # A clunk 1.45s before the tick inflates the 2s MAD
    # history; the steady last 1s must override it (junk-15
    # ticks at 4.25/14.71s, after the start clunks).
    samples = _hum(9)
    _add(samples, 2.8, _clunk())
    _add(samples, 4.25, _tick(0.10))
    _add(samples, 6.5, _tick(0.10))
    evidence, failures = _taste(samples)
    assert not failures, failures
    assert _near(evidence["event_times"], 4.25), evidence
    assert _near(evidence["event_times"], 6.5), evidence


def test_bed_only_controls_no_phantoms():
    if not FFMPEG:
        return
    # No hits => no onsets past the bed starting, even for
    # the gusting wind seed that fired under an ungated
    # recent-MAD bar. A restrained bed is not punished.
    for bed in (_wind(12, seed=2), _wind(12, seed=4),
                _hiss(12), _hum(12)):
        evidence, failures = _taste(bed)
        assert not failures, failures
        phantoms = [t for t in evidence["event_times"] if t > 1.0]
        assert not phantoms, evidence


def test_dense_sharp_over_bed_still_fails_density():
    if not FFMPEG:
        return
    # Wall-to-wall forced SFX over a bed must still trip the
    # ceiling: the lower floor must not be the only change
    # that matters -- sharp hits count, and count against you.
    samples = _hiss(8)
    for k in range(16):
        _add(samples, 1.5 + k * 0.25, _click())
    evidence, failures = _taste(samples, bound=1)
    assert failures and "onsets" in failures[0], failures
    assert evidence["events"] >= 13, evidence


def test_silence_stays_silent():
    if not FFMPEG:
        return
    evidence, failures = _taste([0.0] * (6 * SR))
    assert not failures, failures
    assert evidence["events"] == 0, evidence


def _junk_evidence(name, filename="sfx.wav"):
    path = os.path.join(REPO, "examples", "junks", name, filename)
    if not FFMPEG or not os.path.exists(path):
        return None
    evidence = {}
    failures = _audio_taste_failures(
        {"max_events_per_second": 99}, path, evidence, 120)
    assert not failures, failures
    return evidence


def test_junk15_all_six_ticks_land():
    evidence = _junk_evidence("junk-15-one-lift")
    if evidence is None:
        return
    for target in (4.25, 5.62, 6.98, 14.71, 15.97, 17.15):
        assert _near(evidence["event_times"], target), evidence
    # Loop-113 32kHz taste decode: the unnamed 11.5s onset
    # (wing-flap extra/phantom) no longer fires; all six
    # floor-marker ticks above still land.
    assert evidence["events"] == 25, evidence


def test_junk12_second_flap_lands():
    evidence = _junk_evidence("junk-12-one-light")
    if evidence is None:
        return
    assert _near(evidence["event_times"], 17.0), evidence
    assert _near(evidence["event_times"], 17.42), evidence
    assert evidence["events"] == 15, evidence


def test_junk11_and_junk08_counts_unchanged():
    # Swell grouping guard: junk-11 stays 14, junk-08 stays 13.
    for name, expected in (("junk-11-one-kite", 14),
                           ("junk-08-one-egg", 13)):
        evidence = _junk_evidence(name, "final.mp4")
        if evidence is None:
            continue
        assert evidence["events"] == expected, (name, evidence)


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
