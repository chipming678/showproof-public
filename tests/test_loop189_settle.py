"""Loop-189 settle: loop-7 equivalence oracles vs later semantics.

Settle186 left four loop-7 perf tests failing. Both oracles were
stale, neither code path was wrong:

- test_frame_diff_weighted_identical still referenced the
  luma-only metric. Loop-39 deliberately made the diff
  colour-aware -- max(luma diff, mean RGB channel diff) over
  black/white compositing -- because luma alone measured an
  isoluminant red->green swap as mean 0 / identical, a false
  PASS for a completely different picture. A change detector
  must not miss colour-only change; the oracle now references
  the colour-aware form (independently, via Fractions).
- test_windows_deinterleave_identical still assumed the 16kHz
  taste decode (800-sample windows, subprocess.run). Loop-113
  moved taste windows to 32kHz -- the 16kHz resampler deleted
  everything above ~8kHz before measuring, so 12-15kHz bells
  read silence_ratio 1.0 with zero onsets -- keeping 50ms
  windows at 1600 samples, and loop-49 streamed the decode
  through Popen. The oracle now feeds that shape.

These pins record the reasoning as executable facts so the next
settle does not re-litigate which side was stale.
"""
import io
import os
import random
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof import checks, visual  # noqa: E402


def _luma_only_d(pa, pb):
    """The pre-loop-39 per-pixel difference (opaque pixels)."""
    la = (pa[0] * 299 + pa[1] * 587 + pa[2] * 114) // 1000
    lb = (pb[0] * 299 + pb[1] * 587 + pb[2] * 114) // 1000
    return abs(la - lb)


def test_isoluminant_swap_is_a_large_colour_difference():
    red = (255, 0, 0, 255)
    green = (0, 130, 0, 255)
    # Same luma (76): the old metric called this identical.
    assert _luma_only_d(red, green) == 0
    mean, worst, _diff, changed = visual._frame_diff_stats(
        (1, 1, bytes(red)), (1, 1, bytes(green)))
    # Mean channel diff (255 + 130 + 0) / 3 dominates.
    assert mean == worst == 385 / 3
    assert changed == 1.0


def test_colour_aware_metric_never_shrinks_opaque_luma():
    # Max-with-luma: for opaque pixels no pair the luma-only
    # form caught can start passing under the colour-aware form.
    rng = random.Random(189)
    for _ in range(500):
        pa = tuple(rng.randrange(256) for _ in range(3)) + (255,)
        pb = tuple(rng.randrange(256) for _ in range(3)) + (255,)
        mean, _worst, _diff, _changed = visual._frame_diff_stats(
            (1, 1, bytes(pa)), (1, 1, bytes(pb)))
        assert mean >= _luma_only_d(pa, pb)


def test_invisible_rgb_under_zero_alpha_is_not_content():
    # Compositing first: fully transparent pixels render the
    # background whatever their RGB bytes say, on black and on
    # white alike, so they must not register as a difference.
    mean, worst, _diff, changed = visual._frame_diff_stats(
        (1, 1, bytes((255, 0, 0, 0))), (1, 1, bytes((0, 255, 0, 0))))
    assert (mean, worst, changed) == (0.0, 0.0, 0.0)


def test_translucent_pixel_measured_as_composited():
    # Half-transparent red over white renders (255, 127, 127);
    # against opaque black the white-background channel mean
    # (255 + 127 + 127) / 3 is the difference that counts.
    mean, worst, _diff, changed = visual._frame_diff_stats(
        (1, 1, bytes((255, 0, 0, 128))), (1, 1, bytes((0, 0, 0, 255))))
    assert mean == worst == 509 / 3
    assert changed == 1.0


def test_taste_windows_are_50ms_at_32khz(monkeypatch):
    # Mono source: 1 full-range + 7 band channels. Half a
    # second at 32kHz is 16000 frames = ten 50ms windows; at
    # the old 16kHz width it would have been twenty, and the
    # top onset band (6kHz+) would have seen nothing above
    # the ~8kHz resampler cutoff.
    assert checks._ONSET_BANDS_HZ[-1] == (6000, None)
    assert "aresample=32000" in checks._band_filter_graph(0, 1)
    raw = bytes(16000 * 8 * 2)  # silence, s16le
    commands = []

    class _Proc:
        def __init__(self, cmd):
            commands.append(list(cmd))
            self.stdout = io.BytesIO(raw)

        def wait(self):
            return 0

        def kill(self):
            pass

    monkeypatch.setattr(checks.subprocess, "Popen",
                        lambda cmd, *a, **kw: _Proc(cmd))
    windows, bands = checks._audio_windows_db_uncached(
        "ffmpeg", "x.mp4", 10, 0, 1)
    assert len(commands) == 1
    assert windows == [-120.0] * 10
    assert bands == [[-120.0] * 7 for _ in range(10)]
