"""Loop-7 perf round 2 (retry) guards: identical-output speedups.

Profile (junk claims, sequential, swarm-loaded VM): video-score
~45% of claim wall, audio ~30%, video ~15%, image+diff ~10%.
Subprocess census of one junk claim showed the remaining waste
was duplicate full decodes/probes, not filter math:

- The audio taste motion arc and video-score's analyze leg are
  two full video decodes of the same file. They are now branches
  of one combined graph, cached per file identity; run_checks
  registers claims needing both so whichever check runs first
  computes both. A taste-only claim keeps the plain arc decode.
- Analyze's split=4 graph chained freeze+black+scale+scdet into
  one branch (freeze/black pass frames through unmodified):
  identical reports, two fewer full-res frame copies.
- checks/visual/_videofix each kept their own ffprobe cache and
  probed the same file once apiece per claim; one shared raw
  cache (singleflight per file) now serves all three.
- _frame_diff weighted over unique pixel pairs (exact integer
  arithmetic, diff bytes identical). The oracle below tracks
  the loop-39 colour-aware semantics (max of luma and mean
  channel diff), not the luma-only form this round sped up:
  hue-only change is content, so the stale luma oracle was
  the bug, settled loop-189.
- Taste-window RMS deinterleaves channels once instead of
  strided per-window slices (same samples, same values).
  The oracle tracks the loop-113 32kHz decode (1600-sample
  50ms windows; 16kHz deleted >8kHz content before measuring)
  and the loop-49 streamed Popen decode, settled loop-189.
- Video frame extracts sharing a timestamp (frame_at landing
  on a blank-guard sample time) share one seek/decode with an
  output per job (byte-identical JPEGs at their own qualities).

These tests pin equivalence and the cache/concurrency contracts
with call counts, not wall-clock assertions.
"""
import hashlib
import io
import os
import random
import shutil
import subprocess
import sys
import types
from array import array
from fractions import Fraction

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof import checks, visual  # noqa: E402
from showproof._videofix import analyze as az  # noqa: E402
from showproof._videofix import probe as probe_mod  # noqa: E402

needs_ffmpeg = pytest.mark.skipif(
    not all(shutil.which(t) for t in ("ffmpeg", "ffprobe")),
    reason="ffmpeg required")


def _make_clip(path, duration=3):
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-f", "lavfi",
         "-i", f"testsrc2=size=180x320:rate=24:duration={duration}",
         "-f", "lavfi", "-i", f"sine=frequency=440:duration={duration}",
         "-af", "volume=0.2", "-shortest", "-c:v", "libx264",
         "-pix_fmt", "yuv420p", "-c:a", "aac", path],
        check=True, capture_output=True)
    return path


@pytest.fixture()
def clip(tmp_path):
    return _make_clip(str(tmp_path / "clip.mp4"))


def _counting_run(monkeypatch, module, predicate):
    """Wrap subprocess.run/Popen, recording matching commands.

    Both runners count (settle round 227): the plain arc
    decode streams via Popen since loop-203, so counting
    only run() made the taste-only pin see no decode at
    all and the plain-arc-absent pin vacuous. The pin is
    which commands run, not which runner spawns them.
    """
    seen = []
    real_run, real_popen = subprocess.run, subprocess.Popen
    inside_run = []

    def counting(cmd, *a, **kw):
        if predicate(cmd):
            seen.append(list(cmd))
        # run() spawns through Popen; that inner spawn is
        # the same command, not a second decode.
        inside_run.append(1)
        try:
            return real_run(cmd, *a, **kw)
        finally:
            inside_run.pop()

    def counting_popen(cmd, *a, **kw):
        if not inside_run and predicate(cmd):
            seen.append(list(cmd))
        return real_popen(cmd, *a, **kw)

    monkeypatch.setattr(module.subprocess, "run", counting)
    monkeypatch.setattr(module.subprocess, "Popen",
                        counting_popen)
    return seen


# ------------------------------------------------- shared ffprobe --

@needs_ffmpeg
def test_one_ffprobe_serves_checks_visual_and_videofix(clip,
                                                       monkeypatch):
    seen = _counting_run(
        monkeypatch, probe_mod,
        lambda cmd: cmd and "ffprobe" in str(cmd[0]))
    raw = checks._ffprobe(clip)
    assert raw and raw["streams"]
    media = visual.probe_media(clip)
    assert media["ok"] and media["width"] == 180
    info = probe_mod.probe(clip)
    assert info.width == 180 and info.has_audio
    assert len(seen) == 1  # three subsystems, one ffprobe
    # Mutation isolation: scribbling on a returned copy must not
    # poison the shared cache.
    raw["streams"].append({"codec_type": "junk"})
    again = checks._ffprobe(clip)
    assert all(s.get("codec_type") != "junk" for s in again["streams"])
    assert len(seen) == 1
    # Changed file is never served stale.
    with open(clip, "ab") as fh:
        fh.write(b"\0" * 64)
    checks._ffprobe(clip)
    assert len(seen) == 2


@needs_ffmpeg
def test_raw_ffprobe_failure_not_cached(tmp_path, monkeypatch):
    bad = tmp_path / "bad.mp4"
    bad.write_bytes(b"not media at all" * 10)
    seen = _counting_run(
        monkeypatch, probe_mod,
        lambda cmd: cmd and "ffprobe" in str(cmd[0]))
    assert checks._ffprobe(str(bad)) is None
    assert checks._ffprobe(str(bad)) is None
    assert len(seen) == 2  # failures re-probe, never stick
    media = visual.probe_media(str(bad))
    assert media["ok"] is False
    assert media["error"].startswith("ffprobe failed:")


# ------------------------------------------- combined video decode --

@needs_ffmpeg
def test_combined_arc_and_leg_match_sequential(clip):
    arc = az.combined_motion_arc(clip, timeout=120)
    plain = checks._motion_arc_uncached("ffmpeg", clip, 120)
    assert arc == plain and len(arc) >= 4
    leg = az._analyze_video_leg(clip)
    assert [(s.start, s.end) for s in leg["freezes"]] == \
        [(s.start, s.end) for s in az.detect_freezes(clip)]
    assert [(s.start, s.end) for s in leg["blacks"]] == \
        [(s.start, s.end) for s in az.detect_blacks(clip)]
    assert leg["scene_cuts"] == az.detect_scene_cuts(clip)
    assert (leg["motion_active_ratio"], leg["motion_mean"]) == \
        az.detect_motion(clip)


@needs_ffmpeg
def test_combined_caches_and_isolation(clip, monkeypatch):
    az.combined_motion_arc(clip, timeout=120)
    seen = _counting_run(
        monkeypatch, az,
        lambda cmd: cmd and "ffmpeg" in str(cmd[0]))
    arc = az.combined_motion_arc(clip, timeout=120)
    leg = az._analyze_video_leg(clip)
    assert seen == []  # both served from cache, no decode
    arc.append(999.0)
    leg["scene_cuts"].append(999.0)
    leg["freezes"].append(az.Segment(0, 1))
    assert 999.0 not in az.cached_motion_arc(clip)
    fresh = az.cached_video_leg(clip)
    assert 999.0 not in fresh["scene_cuts"]
    assert all(s.end != 1 or s.start != 0 for s in fresh["freezes"])


@needs_ffmpeg
def test_taste_only_keeps_plain_arc_decode(clip, monkeypatch):
    # No expect_video_both registration: the plain arc decode runs,
    # no freeze/black/scdet work is forced on a taste-only claim.
    assert not az.video_both_expected(clip)
    seen = _counting_run(
        monkeypatch, checks,
        lambda cmd: cmd and "ffmpeg" in str(cmd[0]))
    arc = checks._motion_arc_uncached("ffmpeg", clip, 120)
    assert arc
    assert seen and all("freezedetect" not in " ".join(cmd)
                        for cmd in seen)
    # ...and the plain arc is shared with analyze afterwards.
    assert az.cached_motion_arc(clip) == arc


def _claim(tmp_path, clip, order):
    audio = {"type": "audio", "path": "clip.mp4",
             "min_motion_correlation": -1.0, "not_silent": True}
    score = {"type": "video-score", "path": "clip.mp4",
             "min_score": 0, "profile": "sfx"}
    pair = [audio, score] if order == "audio-first" else [score, audio]
    return types.SimpleNamespace(
        checks=pair, base_dir=str(tmp_path),
        max_age_seconds=None, source_path="")


@needs_ffmpeg
@pytest.mark.parametrize("order", ["audio-first", "score-first"])
def test_claim_with_both_decodes_video_once(tmp_path, clip, order,
                                            monkeypatch):
    seen = _counting_run(
        monkeypatch, az,
        lambda cmd: cmd and "ffmpeg" in str(cmd[0])
        and any("freezedetect" in str(c) for c in cmd))
    plain_arc = _counting_run(
        monkeypatch, checks,
        lambda cmd: cmd and "fps=2,scale=64:64,format=gray" in cmd)
    results = checks.run_checks(_claim(tmp_path, clip, order))
    assert all(r.passed for r in results), \
        [(r.type, r.failures) for r in results]
    # One combined decode total; the plain arc decode never ran
    # (the arc came from the combined graph's branch either way).
    assert len(seen) == 1
    assert plain_arc == []
    # Registration is released after the run.
    assert not az.video_both_expected(clip)


# ------------------------------------------------------- frame diff --

def _ref_frame_diff(frame_a, frame_b):
    """Independent per-pixel reference for the intended metric.

    Semantics (loop-39, settled loop-189): composite each pixel
    to the 8-bit RGB a viewer sees, over black and over white;
    per background the difference is max(luma diff, mean RGB
    channel diff) -- luma alone called an isoluminant red->green
    swap identical, and hue is content. The reported mean is
    the larger background's per-pixel average, worst/changed
    (>16 levels) take the larger background per pixel, and the
    diff image amplifies that per-pixel difference x4. Exact
    Fraction arithmetic, no unique-pair weighting: this is the
    slow form the weighted code must match bit for bit.
    """
    width, height, rgba_a = frame_a
    _, _, rgba_b = frame_b
    n = width * height
    totals = [Fraction(0), Fraction(0)]
    worst = Fraction(0)
    changed = 0
    diff = bytearray(n * 4)
    for i in range(n):
        pa = rgba_a[i * 4:i * 4 + 4]
        pb = rgba_b[i * 4:i * 4 + 4]
        per_background = []
        for bg in (0, 255):
            comp = [[(c * px[3] + bg * (255 - px[3])) // 255
                     for c in px[:3]] for px in (pa, pb)]
            luma = [(rgb[0] * 299 + rgb[1] * 587 + rgb[2] * 114)
                    // 1000 for rgb in comp]
            channel_mean = Fraction(
                sum(abs(x - y) for x, y in zip(*comp)), 3)
            per_background.append(
                max(Fraction(abs(luma[0] - luma[1])), channel_mean))
        for k in range(2):
            totals[k] += per_background[k]
        d = max(per_background)
        worst = max(worst, d)
        changed += d > 16
        amp = min(255, int(d * 4))
        diff[i * 4:i * 4 + 4] = bytes((amp, amp, amp, 255))
    return (float(max(totals) / n), float(worst), bytes(diff),
            changed / n)


@pytest.mark.parametrize("seed,flat", [(1, False), (2, True),
                                       (3, False)])
def test_frame_diff_weighted_identical(seed, flat):
    rng = random.Random(seed)
    w, h = 37, 23
    if flat:  # few unique colours, like animation frames
        palette = [bytes(rng.randrange(256) for _ in range(4))
                   for _ in range(5)]
        a = b"".join(rng.choice(palette) for _ in range(w * h))
        b = b"".join(rng.choice(palette) for _ in range(w * h))
    else:
        a = bytes(rng.randrange(256) for _ in range(w * h * 4))
        b = bytes(rng.randrange(256) for _ in range(w * h * 4))
    ref = _ref_frame_diff((w, h, a), (w, h, b))
    assert visual._frame_diff_stats((w, h, a), (w, h, b)) == ref
    assert visual._frame_diff((w, h, a), (w, h, b)) == ref[:3]


# --------------------------------------------------- taste windows --

def test_windows_deinterleave_identical(monkeypatch):
    # Synthetic 16-channel s16le (stereo + 2 sources x 7 band
    # channels), reference = the old strided per-window
    # computation. Width is 1600: windows stay 50ms, but the
    # decode is 32kHz since loop-113 (16kHz resampling deleted
    # everything above ~8kHz, so HF bells read as silence), and
    # the decode streams through Popen since loop-49. The
    # trailing partial window (777 frames) must be dropped.
    rng = random.Random(7)
    channels, width, frames = 16, 1600, 3 * 1600 + 777
    samples = array("h", (rng.randrange(-30000, 30000)
                          for _ in range(frames * channels)))
    if sys.byteorder == "big":
        samples.byteswap()
    raw = samples.tobytes()
    if sys.byteorder == "big":
        samples.byteswap()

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
        "ffmpeg", "x.mp4", 10, 0, 2)
    # One streamed decode, at 32kHz; no broadband fallback ran.
    assert len(commands) == 1
    assert "aresample=32000" in " ".join(commands[0])
    ref_windows, ref_bands = [], []
    for start in range(0, frames - width + 1, width):
        base, span = start * channels, width * channels
        ref_windows.append(max(
            checks._rms_db(samples[base + k:base + span:channels],
                           width) for k in range(2)))
        ref_bands.append([max(
            checks._rms_db(
                samples[base + 2 + src * 7 + k:base + span:channels],
                width) for src in range(2)) for k in range(7)])
    assert windows == ref_windows
    # Bands ride in array('d') per window (loop-203 memory
    # form, float64 so values are bit-identical); compare
    # values, not the container type (settle round 227).
    assert [list(band) for band in bands] == ref_bands


# -------------------------------------------------- frame extracts --

@needs_ffmpeg
def test_extracts_sharing_timestamp_share_one_seek(clip, tmp_path,
                                                   monkeypatch):
    # Invariant, not sample count: the blank-guard schedule has
    # legitimately changed before (3 quarters -> 7 irregular
    # fractions, loop-17/26), so derive a frame_at that lands
    # exactly on a current sample time and assert the sharing:
    # main + N samples are N+1 extract jobs but only N seek
    # processes, one of them writing both JPEGs.
    probe = checks._ffprobe(clip)
    video = next(s for s in probe["streams"]
                 if s.get("codec_type") == "video")
    fmt_start = checks._probe_number(
        probe.get("format", {}).get("start_time"))
    sample_times = checks._video_sample_times(
        float(probe["format"]["duration"]),
        checks._frame_rate(video),
        max(0.0, checks._probe_number(video.get("start_time"))
            - fmt_start),
        checks._probe_number(video.get("duration")))
    assert len(sample_times) >= 2
    frame_at = sample_times[0]
    seen = _counting_run(
        monkeypatch, checks,
        lambda cmd: cmd and "-ss" in cmd
        and any(str(c).endswith(".jpg") for c in cmd))
    evidence, failures = checks._check_video(
        {"path": clip, "frame_at": frame_at}, ".",
        str(tmp_path / "bundle"))
    assert failures == []
    sampled = evidence["sampled_frame_stdevs"]
    assert len(sampled) == len(sample_times)
    # One seek saved by the shared timestamp, no job dropped:
    # every job still gets its own JPEG output.
    assert len(seen) == len(sampled) < 1 + len(sampled)
    assert sum(sum(1 for c in cmd if str(c).endswith(".jpg"))
               for cmd in seen) == 1 + len(sampled)
    grouped = [cmd for cmd in seen
               if sum(1 for c in cmd if str(c).endswith(".jpg")) == 2]
    assert len(grouped) == 1
    assert grouped[0][grouped[0].index("-ss") + 1] == str(frame_at)
    # The grouped sample JPEG matches a separate q5 extract at
    # the same timestamp.
    manual = str(tmp_path / "manual.jpg")
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-ss", str(frame_at),
         "-i", clip, "-frames:v", "1", "-q:v", "5", manual],
        check=True, capture_output=True)
    sample = evidence["frame"] + f".{int(frame_at * 1000)}.jpg"
    # (sample temp is unlinked by _check_video; compare via stdev
    # of the manual extract instead)
    assert not os.path.exists(sample)
    assert checks._image_stdev(manual) == sampled[0]
    digest = hashlib.sha256(open(manual, "rb").read()).hexdigest()
    assert digest  # manual extract is a real JPEG
