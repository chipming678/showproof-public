"""End-spike baseline regression tests (cycle 11).

False positive: a sparse body plus one ordinary tail event read
as a forced finale. The old baseline was the median audible body
second; on sparse SFX most body seconds are quiet bed/decay
between events, so the median sits near the bed and a tail event
at the same level as every body event spikes far over it
(junk-09 one-seed: the bee's departure buzz measured +6.0 dB
over the sparse body median and had to be quietened; the
synthetic sparse track below measured +18.7 dB at the template
bound of 6).

Fix (checks.py _ending_spike_db): baseline = median of the
loudest max(3, tail_len) audible body seconds (~90th-percentile
body second, smoothed so one freak loud second cannot raise
it). A finale must beat the level the body's own loud seconds
already reached.

Calibration 2026-12-14, old -> new end_spike_db, every junk
still inside its claim bound (0/2/6): junk-01 -93.7 -> -97.9,
junk-02 -6.4 -> -15.5, junk-03 -9.6 -> -10.7, junk-04 -17.1 ->
-27.2, junk-05 -27.4 -> -32.1, junk-06 -98.0 -> -104.6,
junk-07 -18.9 -> -22.0, junk-08 -22.4 -> -22.6, junk-09 -2.4
-> -17.2, junk-10 -12.3 -> -25.5. The baseline only rises
where the body is sparse: continuous-bed junks barely move
(junk-08 sizzle 0.3 dB, junk-03 city bed 1.1 dB), sparse junks
move 9-15 dB (junk-09/10). Synthetic: sparse + normal tail
event +18.7 -> -4.7 (pass), sparse + sustained finale +18.6
(fail), sparse + one huge tail hit +11.5 (fail), one freak
loud body second does not mask a +13.3 finale, continuous
normal ending 0.0, continuous finale +15.7 (fail).

Run: pytest tests/test_loop11_endspike.py OR
     python3 tests/test_loop11_endspike.py
"""
import math
import os
import shutil
import sys
import tempfile
import wave
from array import array

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.checks import _audio_taste_failures, _ending_spike_db

FFMPEG = shutil.which("ffmpeg")
REPO = os.path.join(os.path.dirname(__file__), "..")
SR = 16000

SPARSE_BODY = [-48, -46, -44, -24, -47, -49, -45, -43, -24, -48,
               -46, -44, -47, -24, -45, -48, -43, -46, -49, -44,
               -47]


# --- helper-level scenarios (per-second dB arrays, no ffmpeg) ---

def test_sparse_normal_tail_event_is_not_a_finale():
    # One tail event at the body-event level, then quiet: the
    # old median baseline (-46) called this +15.3 dB.
    spike, baseline, _ = _ending_spike_db(
        SPARSE_BODY + [-26, -48, -70])
    assert baseline == -24, baseline
    assert spike < 0, spike


def test_sparse_tail_events_every_second_still_pass():
    # Ending as busy as the body's loud seconds, no louder.
    spike, _, _ = _ending_spike_db(SPARSE_BODY + [-25, -24, -26])
    assert spike < 2, spike


def test_sparse_sustained_finale_still_fails():
    spike, _, _ = _ending_spike_db(SPARSE_BODY + [-12, -12, -12])
    assert spike > 10, spike


def test_sparse_single_huge_tail_hit_still_fails():
    spike, _, _ = _ending_spike_db(SPARSE_BODY + [-4, -70, -70])
    assert spike > 10, spike


def test_one_freak_loud_body_second_does_not_mask_finale():
    # Quiet continuous body, one crash, then a finale 10 dB over
    # the quiet body but below the crash second. An energy-mean
    # or max baseline would hide it; the loud-set median must not.
    per_second = [-35] * 10 + [-10] + [-35] * 10 + [-25] * 3
    spike, baseline, _ = _ending_spike_db(per_second)
    assert baseline == -35, baseline
    assert spike == 10, spike


def test_continuous_body_barely_moves():
    body = [-21, -20, -22, -19, -20, -21, -18, -20, -22, -20,
            -19, -21, -20, -20, -19, -22, -20, -21, -20, -19,
            -20]
    spike, baseline, _ = _ending_spike_db(body + [-20, -21, -20])
    assert abs(spike) < 2, spike
    assert -20 < baseline < -17, baseline
    spike, _, _ = _ending_spike_db(body + [-10, -10, -10])
    assert spike > 6, spike


def test_short_and_degenerate_inputs():
    # 8s sparse track, normal last-second event.
    spike, _, _ = _ending_spike_db(
        [-46, -24, -47, -45, -24, -46, -44, -25])
    assert spike < 2, spike
    # 8s quiet track, loud last second.
    spike, _, _ = _ending_spike_db([-37] * 7 + [-15])
    assert spike > 6, spike
    # No audible body / nothing at all: unmeasurable, not a pass
    # value (the bound check turns None into a failure).
    assert _ending_spike_db([-120] * 10) == (None, None, None)
    assert _ending_spike_db([]) == (None, None, None)
    assert _ending_spike_db([-20]) == (None, None, None)


# --- end-to-end synthetic audio ---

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


def _track(bed=0.004, events=(), sustained_tail=None, seconds=24):
    """Quiet bed + decaying bursts; tail = last 3 of 24 seconds."""
    samples = [bed * math.sin(2 * math.pi * 180 * i / SR)
               for i in range(seconds * SR)]
    for at, amp, decay in events:
        for j in range(int(0.6 * SR)):
            i = int(at * SR) + j
            if i < len(samples):
                samples[i] += (amp * math.sin(2 * math.pi * 900 * j / SR)
                               * math.exp(-decay * j / SR))
    if sustained_tail is not None:
        for i in range(21 * SR, seconds * SR):
            samples[i] += sustained_tail * math.sin(
                2 * math.pi * 700 * i / SR)
    return samples


_BODY_EVENTS = [(3, 0.25, 9), (8, 0.25, 9), (13, 0.25, 9),
                (18, 0.25, 9)]


def _evidence(samples, bound=6):
    if not FFMPEG:
        return None, None
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "track.wav")
        _write_wav(path, samples)
        evidence = {}
        failures = _audio_taste_failures(
            {"max_end_spike_db": bound}, path, evidence, 60)
        return evidence, failures


def test_audio_sparse_normal_tail_passes():
    # -51 dB bed, -27.6 dB event seconds, same event in the
    # tail. Old baseline: +18.7 dB, a forced-finale FAIL.
    evidence, failures = _evidence(
        _track(events=_BODY_EVENTS + [(21.5, 0.25, 9)]))
    if evidence is None:
        return
    assert failures == [], failures
    assert evidence["end_spike_db"] < 0, evidence
    assert evidence["end_spike_baseline_db"] > -30, evidence
    assert evidence["end_tail_db"] < evidence[
        "end_spike_baseline_db"], evidence


def test_audio_sparse_finale_and_huge_hit_fail():
    for samples in (_track(events=_BODY_EVENTS,
                           sustained_tail=0.5),
                    _track(events=_BODY_EVENTS + [(21.2, 0.95, 3)])):
        evidence, failures = _evidence(samples)
        if evidence is None:
            return
        assert evidence["end_spike_db"] > 10, evidence
        assert failures and "forced" in failures[0], failures
        assert "loud-second baseline" in failures[0], failures


def test_audio_freak_body_second_does_not_mask_finale():
    evidence, failures = _evidence(_track(
        bed=0.02, events=[(5, 0.9, 9)], sustained_tail=0.09))
    if evidence is None:
        return
    assert evidence["end_spike_db"] > 10, evidence
    assert failures, evidence


def test_audio_continuous_normal_and_finale():
    evidence, failures = _evidence(_track(bed=0.05))
    if evidence is None:
        return
    assert failures == [], failures
    assert abs(evidence["end_spike_db"]) < 1, evidence
    evidence, failures = _evidence(
        _track(bed=0.05, sustained_tail=0.3))
    assert evidence["end_spike_db"] > 10, evidence
    assert failures, evidence


def test_junk09_sparse_body_no_longer_near_bound():
    # The scrap that exposed the false positive (bee departure
    # buzz +6.0 dB over the old median). Local-only render:
    # absent in a fresh clone, so skip there.
    path = os.path.join(REPO, "examples", "junks",
                        "junk-09-one-seed", "final.mp4")
    if not FFMPEG or not os.path.exists(path):
        return
    evidence = {}
    failures = _audio_taste_failures(
        {"max_end_spike_db": 2}, path, evidence, 60)
    assert failures == [], failures
    # Was -2.35 under the median baseline (after the buzz was
    # quietened to pass); the loud-second baseline is -22.5 dB.
    assert evidence["end_spike_db"] < -10, evidence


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
