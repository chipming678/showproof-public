"""Loop-6 perf round 2 guards: identical-output speedups only.

Profile (junk claims, sequential): video-score ~3.1s, video ~2.3s,
audio ~2.2s of a ~8.3s claim; image ~0.3s, diff ~0.5s. The costs
are decode passes, so round 2 removes/overlaps passes without
changing any measured value:

- analyze(): audio and video legs concurrently (were back-to-back).
- loudnorm measurement shared between the audio check and
  video-score's analyze via a per-file-identity cache (the 192kHz
  loudnorm resample was paid twice per junk claim).
- probe / score / taste-decode / image-decode caches keyed by file
  identity (inode+size+mtime_ns+ctime_ns), copies out.
- _check_video frame stdevs concurrently; diff decodes A/B
  concurrently with a target-size redo when aspects differ;
  audio-taste motion arc concurrently with the windows decode.
- frame_metrics weighted over unique colours; _frame_diff
  identical-frame fast path.

These tests pin equivalence (reference implementations below are
the pre-speedup algorithms) and the concurrency/cache contracts
with barriers and call counts, not wall-clock assertions.
"""
import math
import os
import random
import shutil
import subprocess
import sys
import threading

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof import checks, checks_audio, checks_video, visual  # noqa: E402
from showproof._videofix import analyze as az  # noqa: E402
from showproof._videofix import probe as probe_mod  # noqa: E402

needs_ffmpeg = pytest.mark.skipif(
    not all(shutil.which(t) for t in ("ffmpeg", "ffprobe")),
    reason="ffmpeg required")


def _settle(call, count):
    """Call until the counting wrapper stops firing; return the
    settled count. Identity keys carry ctime, which bumps once
    shortly after a fresh write on overlay/btrfs (delayed
    metadata / relatime), so the first repeat of a just-written
    tmp file can miss and recount (loop186: decode/probe pins
    read 2 where they said 1). Intent: repeats hit once
    identity is stable; a changed file rescans."""
    if not callable(count):
        calls = count
        count = lambda: len(calls)  # noqa: E731
    for _ in range(20):
        before = count()
        call()
        if count() == before:
            return before
    raise AssertionError("cache never settled: every call recounts")


def _settled_result(call, count):
    """(result, settled_count) from a call proven served by cache.

    _settle alone leaves a race: the one-time ctime bump (or a
    clear-on-overflow eviction by a background decode from an
    earlier test) can land between the settle hit and the next
    call, so that call recounts and a count assert reads
    settled+1 (shard failure: assert 2 == 1). Bracket instead:
    settle, then take the asserted result from a call whose
    count did not move; if it moved, identity/eviction just
    changed, so re-settle and retry. Intent unchanged: repeats
    hit once identity is stable."""
    if not callable(count):
        calls = count
        count = lambda: len(calls)  # noqa: E731
    for _ in range(20):
        settled = _settle(call, count)
        result = call()
        if count() == settled:
            return result, settled
    raise AssertionError("cache never settled: every call recounts")


# ------------------------------------------------------- reference --

def _ref_frame_metrics(width, height, rgba):
    """Pre-speedup per-pixel frame_metrics, verbatim semantics."""
    n = width * height
    if n == 0 or len(rgba) < n * 4:
        return {"stdev": 0.0, "range": 0, "luma_mean": 0.0,
                "luma_min": 0, "luma_max": 0, "saturation_mean": 0.0}
    alpha = rgba[3::4]
    sums = [[0, 0, 0], [0, 0, 0]]
    squares = [[0, 0, 0], [0, 0, 0]]
    luma_sum = [0, 0]
    luma_min = [255, 255]
    luma_max = [0, 0]
    sat_sum = 0
    if min(alpha) == 255:
        for r, g, b in zip(rgba[0::4], rgba[1::4], rgba[2::4]):
            for ch, v in enumerate((r, g, b)):
                sums[0][ch] += v
                squares[0][ch] += v * v
            luma = (r * 299 + g * 587 + b * 114) // 1000
            luma_sum[0] += luma
            luma_min[0] = min(luma_min[0], luma)
            luma_max[0] = max(luma_max[0], luma)
            sat_sum += max(r, g, b) - min(r, g, b)
        sums[1] = list(sums[0])
        squares[1] = list(squares[0])
        luma_sum[1] = luma_sum[0]
        luma_min[1], luma_max[1] = luma_min[0], luma_max[0]
    elif max(alpha) == 0:
        return {"stdev": 0.0, "range": 0, "luma_mean": 255.0,
                "luma_min": 255, "luma_max": 255, "saturation_mean": 0.0}
    else:
        for r, g, b, a in zip(rgba[0::4], rgba[1::4], rgba[2::4], alpha):
            inv = 255 - a
            br, bg, bb = r * a // 255, g * a // 255, b * a // 255
            for backdrop, vals in enumerate(
                    ((br, bg, bb), (br + inv, bg + inv, bb + inv))):
                for ch, v in enumerate(vals):
                    sums[backdrop][ch] += v
                    squares[backdrop][ch] += v * v
                luma = (vals[0] * 299 + vals[1] * 587
                        + vals[2] * 114) // 1000
                luma_sum[backdrop] += luma
                luma_min[backdrop] = min(luma_min[backdrop], luma)
                luma_max[backdrop] = max(luma_max[backdrop], luma)
            wr, wg, wb = br + inv, bg + inv, bb + inv
            sat_sum += max(wr, wg, wb) - min(wr, wg, wb)
    best_stdev, best_range, best = 0.0, 0, 1
    for backdrop in (0, 1):
        for ch in range(3):
            mean = sums[backdrop][ch] / n
            var = squares[backdrop][ch] / n - mean * mean
            stdev = math.sqrt(var) if var > 0 else 0.0
            if stdev > best_stdev:
                best_stdev, best = stdev, backdrop
        best_range = max(best_range, luma_max[backdrop] - luma_min[backdrop])
    return {"stdev": round(best_stdev, 3), "range": best_range,
            "luma_mean": round(luma_sum[best] / n, 2),
            "luma_min": luma_min[best], "luma_max": luma_max[best],
            "saturation_mean": round(sat_sum / n, 2)}


def _rgba(w, h, seed, alpha=None):
    rng = random.Random(seed)
    data = bytearray(rng.randrange(256) for _ in range(w * h * 4))
    if alpha is not None:
        data[3::4] = bytes([alpha]) * (w * h)
    return bytes(data)


@pytest.mark.parametrize("w,h,alpha", [(37, 23, 255), (64, 64, None),
                                       (10, 10, 0), (31, 17, 128),
                                       (1, 1, None), (180, 320, 255)])
def test_frame_metrics_identical_to_per_pixel(w, h, alpha):
    rgba = _rgba(w, h, seed=w * 1000 + h, alpha=alpha)
    assert visual.frame_metrics(w, h, rgba) == \
        _ref_frame_metrics(w, h, rgba)


def test_frame_metrics_flat_and_solid():
    solid = bytes((12, 200, 99, 255)) * 500
    assert visual.frame_metrics(25, 20, solid) == \
        _ref_frame_metrics(25, 20, solid)
    assert visual.frame_metrics(25, 20, solid)["stdev"] == 0.0
    assert visual.frame_metrics(0, 0, b"")["stdev"] == 0.0


def test_frame_diff_identical_and_random():
    a = _rgba(40, 30, seed=7)
    b = _rgba(40, 30, seed=8)
    mean, worst, diff = visual._frame_diff((40, 30, a), (40, 30, a))
    assert (mean, worst) == (0.0, 0)
    assert diff == bytes((0, 0, 0, 255)) * 1200
    # Random pair vs the straightforward per-pixel computation.
    # Per-pixel diff is max(luma diff, mean channel diff) over
    # black/white compositing (luma alone missed hue swaps);
    # accumulated in thirds for exactness.
    total = [0, 0]
    ref_worst = 0
    for i in range(1200):
        ra, ga, ba, aa = a[i * 4:i * 4 + 4]
        rb, gb, bb, ab = b[i * 4:i * 4 + 4]
        ca = (ra * aa // 255, ga * aa // 255, ba * aa // 255)
        cb = (rb * ab // 255, gb * ab // 255, bb * ab // 255)
        la = (ca[0] * 299 + ca[1] * 587 + ca[2] * 114) // 1000
        lb = (cb[0] * 299 + cb[1] * 587 + cb[2] * 114) // 1000
        chan_black = sum(abs(x - y) for x, y in zip(ca, cb))
        chan_white = sum(abs((x + 255 - aa) - (y + 255 - ab))
                         for x, y in zip(ca, cb))
        d_black = max(3 * abs(la - lb), chan_black)
        d_white = max(3 * abs((la + 255 - aa) - (lb + 255 - ab)),
                      chan_white)
        total[0] += d_black
        total[1] += d_white
        ref_worst = max(ref_worst, d_black, d_white)
    mean, worst, _ = visual._frame_diff((40, 30, a), (40, 30, b))
    assert mean == max(total) / (3 * 1200)
    assert worst == ref_worst / 3


# ------------------------------------------------------------ caches --

def test_decode_cache_counts_and_isolation(tmp_path, monkeypatch):
    img = tmp_path / "x.png"
    img.write_bytes(b"fake")
    calls = []

    def fake_uncached(path, **kw):
        calls.append(kw)
        return {"ok": True, "frames": [(2, 2, b"\x00" * 16)],
                "width": 2, "height": 2}

    monkeypatch.setattr(visual, "_decode_image_frames_uncached",
                        fake_uncached)
    first = visual.decode_image_frames(str(img))
    first["frames"].append((9, 9, b"junk"))
    first["width"] = 999
    settled = _settle(lambda: visual.decode_image_frames(str(img)),
                      calls)
    second = visual.decode_image_frames(str(img))
    assert len(calls) == settled  # repeats served from cache
    assert second["width"] == 2 and len(second["frames"]) == 1
    # Different parameters are a different decode.
    visual.decode_image_frames(str(img), max_dim=160)
    assert len(calls) == settled + 1
    # Changed file is never served stale.
    img.write_bytes(b"fake-but-longer")
    visual.decode_image_frames(str(img))
    assert len(calls) == settled + 2


def test_decode_failures_not_cached(tmp_path, monkeypatch):
    img = tmp_path / "x.png"
    # Unique bytes: since loop307 the decode cache is also
    # content-keyed, so reusing the previous test's b"fake"
    # would serve its cached success and never reach the fake.
    img.write_bytes(b"fake-failure-not-cached")
    calls = []

    def fake_uncached(path, **kw):
        calls.append(1)
        return {"ok": False, "frames": [], "error": "boom"}

    monkeypatch.setattr(visual, "_decode_image_frames_uncached",
                        fake_uncached)
    visual.decode_image_frames(str(img))
    visual.decode_image_frames(str(img))
    assert len(calls) == 2


def test_probe_cache_counts_and_isolation(tmp_path, monkeypatch):
    media = tmp_path / "x.mp4"
    media.write_bytes(b"fake")
    calls = []

    def fake_uncached(path, audio_stream=None):
        calls.append(path)
        return probe_mod.MediaInfo(path=path, duration=3.0,
                                   raw={"streams": []})

    monkeypatch.setattr(probe_mod, "_probe_uncached", fake_uncached)
    first = probe_mod.probe(str(media))
    first.duration = 99.0
    first.raw["streams"].append("junk")
    settled = _settle(lambda: probe_mod.probe(str(media)), calls)
    second = probe_mod.probe(str(media))
    assert len(calls) == settled
    assert second.duration == 3.0 and second.raw == {"streams": []}
    media.write_bytes(b"fake-longer")
    probe_mod.probe(str(media))
    assert len(calls) == settled + 1


def test_score_cache_counts_and_isolation(tmp_path, monkeypatch):
    media = tmp_path / "x.mp4"
    media.write_bytes(b"fake")
    calls = []

    def fake_uncached(path, **kw):
        calls.append(kw)
        return {"score": 90, "checks": [{"name": "a"}]}

    # _slopgone_score moved to checks_video; patch there.
    monkeypatch.setattr(checks_video, "_slopgone_score_uncached", fake_uncached)
    first = checks._slopgone_score(str(media), profile="sfx")
    first["checks"].append({"name": "junk"})
    settled = _settle(
        lambda: checks._slopgone_score(str(media), profile="sfx"),
        calls)
    second = checks._slopgone_score(str(media), profile="sfx")
    assert len(calls) == settled
    assert second["checks"] == [{"name": "a"}]
    checks._slopgone_score(str(media), profile="speech")
    assert len(calls) == settled + 1  # profile is part of the key
    media.write_bytes(b"changed-longer")
    checks._slopgone_score(str(media), profile="sfx")
    assert len(calls) == settled + 2


def test_taste_cache_counts_and_isolation(tmp_path, monkeypatch):
    media = tmp_path / "x.mp4"
    media.write_bytes(b"fake")
    calls = {"windows": 0, "motion": 0}

    def fake_windows(ffmpeg, path, timeout, stream_index=0,
                     channels=1):
        calls["windows"] += 1
        return [-20.0] * 40, [[-30.0]] * 40

    def fake_motion(ffmpeg, path, timeout):
        calls["motion"] += 1
        return [1.0, 2.0]

    # _audio_windows_db/_motion_arc moved to checks_audio;
    # patch where their callers look them up.
    monkeypatch.setattr(checks_audio, "_audio_windows_db_uncached", fake_windows)
    monkeypatch.setattr(checks_audio, "_motion_arc_uncached", fake_motion)
    # Isolation: a prior test's entry under a reused inode/path
    # must not serve this test's first call.
    with checks._CACHE_LOCK:
        checks._TASTE_CACHE.clear()
    windows, bands = checks._audio_windows_db("ffmpeg", str(media), 10)
    windows.append(0.0)
    bands[0].append(0.0)
    (windows2, bands2), settled = _settled_result(
        lambda: checks._audio_windows_db("ffmpeg", str(media), 10),
        lambda: calls["windows"])
    assert calls["windows"] == settled
    assert len(windows2) == 40 and list(bands2[0]) == [-30.0]
    motion = checks._motion_arc("ffmpeg", str(media), 10)
    motion.append(9.0)
    motion2, settled = _settled_result(
        lambda: checks._motion_arc("ffmpeg", str(media), 10),
        lambda: calls["motion"])
    assert motion2 == [1.0, 2.0]
    assert calls["motion"] == settled


# --------------------------------------------------------- loudnorm --

def test_loudness_cache_skips_loudnorm_filter(tmp_path, monkeypatch):
    media = tmp_path / "x.mp4"
    media.write_bytes(b"fake")
    # Re-store until the identity key stops moving (ctime bump
    # after a fresh write orphans the first entry; see _settle).
    for _ in range(20):
        az.store_loudness(str(media),
                          {"input_i": "-20.0", "input_tp": "-3.0"})
        if az.cached_loudness(str(media)) is not None:
            break
    else:
        raise AssertionError("loudness cache never settled")
    filters = []

    class _Proc:
        returncode = 0
        stderr = "silence_start: 0\nsilence_end: 1.0 | silence_duration: 1\n"

    def fake_run(cmd, timeout=1800):
        filters.append(cmd[cmd.index("-filter_complex") + 1])
        return _Proc()

    monkeypatch.setattr(az, "run", fake_run)
    monkeypatch.setattr(az, "require", lambda name: "/usr/bin/ffmpeg")
    silences, loudness, _decoded, _band = \
        az._analyze_audio_combined(
        str(media), -35.0)
    assert "loudnorm" not in filters[0]
    assert loudness == {"input_i": "-20.0", "input_tp": "-3.0"}
    assert [(s.start, s.end) for s in silences] == [(0.0, 1.0)]
    # measure_loudness is served from the same cache: no ffmpeg run.
    assert az.measure_loudness(str(media))["input_i"] == "-20.0"
    assert len(filters) == 1
    # Changed file: cache miss, loudnorm runs again.
    media.write_bytes(b"fake-longer")
    assert az.cached_loudness(str(media)) is None


# ------------------------------------------------------- concurrency --

def test_analyze_legs_run_concurrently(monkeypatch):
    barrier = threading.Barrier(2, timeout=10)
    video_kwargs = {}

    def fake_audio(path, duration=0.0, noise_db=-35.0,
                   audio_stream_index=None):
        barrier.wait()  # deadlocks if analyze runs legs sequentially
        return [], {"input_tp": "-2.0"}, duration, {}

    def fake_video(path, duration=0.0, stream_index=None,
                   pix_fmt=None):
        # Mirror the real leg's signature: analyze forwards the
        # probed stream index / pixel format, and a fake that
        # rejects them dies before the barrier, masquerading as
        # a concurrency timeout.
        video_kwargs.update(stream_index=stream_index,
                            pix_fmt=pix_fmt)
        barrier.wait()
        return {"freezes": [], "blacks": [], "scene_cuts": [1.0],
                "motion_active_ratio": 0.5, "motion_mean": 2.0}

    monkeypatch.setattr(az, "_silences_loudness_decoded",
                        fake_audio)
    monkeypatch.setattr(az, "_analyze_video_leg", fake_video)
    info = probe_mod.MediaInfo(path="x.mp4", duration=10.0,
                               has_audio=True, has_video=True,
                               video_stream_index=2,
                               pix_fmt="yuv420p10le")
    result = az.analyze(info)
    assert result.peak_db == -2.0
    assert result.scene_cuts == [1.0]
    assert result.motion_active_ratio == 0.5
    assert video_kwargs == {"stream_index": 2,
                            "pix_fmt": "yuv420p10le"}


def test_analyze_audio_error_surfaces_first(monkeypatch):
    def fake_audio(path, duration=0.0, noise_db=-35.0,
                   audio_stream_index=None):
        raise RuntimeError("audio leg failed")

    def fake_video(path, duration=0.0, stream_index=None,
                   pix_fmt=None):
        raise RuntimeError("video leg failed")

    monkeypatch.setattr(az, "_silences_loudness_decoded",
                        fake_audio)
    monkeypatch.setattr(az, "_analyze_video_leg", fake_video)
    info = probe_mod.MediaInfo(path="x.mp4", duration=10.0,
                               has_audio=True, has_video=True)
    with pytest.raises(RuntimeError, match="audio leg"):
        az.analyze(info)


def test_taste_motion_runs_with_windows(monkeypatch):
    barrier = threading.Barrier(2, timeout=10)

    def fake_windows(ffmpeg, path, timeout, stream_index=0,
                     channels=1):
        barrier.wait()
        return [-20.0] * 100, None

    def fake_motion(ffmpeg, path, timeout):
        barrier.wait()
        return [1.0] * 9

    monkeypatch.setattr(checks_audio, "_audio_windows_db", fake_windows)
    monkeypatch.setattr(checks_audio, "_motion_arc", fake_motion)
    # Tool lookup goes through toolpath.safe_which now, not raw
    # shutil.which (which safe_which calls with path= per entry).
    monkeypatch.setattr(checks_audio, "safe_which",
                        lambda name: "/usr/bin/ffmpeg")
    evidence = {}
    failures = checks._audio_taste_failures(
        {"min_motion_correlation": 0.0}, "x.mp4", evidence, 10)
    assert evidence["motion_samples"] == 9
    assert isinstance(failures, list)


# -------------------------------------------------------- integration --

@pytest.fixture()
def clip(tmp_path):
    path = str(tmp_path / "clip.mp4")
    subprocess.run(
        ["ffmpeg", "-y", "-f", "lavfi",
         "-i", "testsrc2=size=180x320:rate=24:duration=3",
         "-f", "lavfi", "-i", "sine=frequency=440:duration=3",
         "-af", "volume=0.2", "-shortest", "-c:v", "libx264",
         "-pix_fmt", "yuv420p", "-c:a", "aac", path],
        check=True, capture_output=True)
    return path


@needs_ffmpeg
def test_audio_check_populates_loudness_for_score(clip, monkeypatch):
    evidence, failures = checks._check_audio(
        {"path": clip, "not_silent": True}, ".", None)
    assert failures == []
    cached = az.cached_loudness(clip)
    assert cached is not None
    assert float(cached["input_i"]) == evidence["integrated_lufs"]
    # Second audio check: the decode still runs (astats+volumedetect
    # defect evidence is fresh), but loudnorm is served from the
    # cache, so it must not appear in the filter graph. The graph
    # is passed via -filter_complex (one decode, several branches),
    # not -af.
    filters = []
    real_run = subprocess.run

    def counting_run(cmd, *a, **kw):
        if cmd:
            for flag in ("-af", "-filter_complex"):
                if flag in cmd:
                    filters.append(cmd[cmd.index(flag) + 1])
        return real_run(cmd, *a, **kw)

    monkeypatch.setattr(checks.subprocess, "run", counting_run)
    evidence2, failures2 = checks._check_audio(
        {"path": clip, "not_silent": True}, ".", None)
    assert failures2 == []
    assert evidence2["integrated_lufs"] == evidence["integrated_lufs"]
    assert filters and all("loudnorm" not in f for f in filters)
    assert any("volumedetect" in f for f in filters)
    # Score side reuses the same entry with no ffmpeg run at all.
    monkeypatch.setattr(
        az, "run",
        lambda *a, **kw: pytest.fail("loudness cache miss"))
    assert az.measure_loudness(clip)["input_i"] == cached["input_i"]


@needs_ffmpeg
def test_video_frame_stdevs_run_concurrently(clip, tmp_path, monkeypatch):
    # Behaviour, not sample count: the blank-guard sample count
    # legitimately changed (3 quarters -> 7 irregular, loop-17),
    # so assert every stdev decode (main + however many samples)
    # overlaps the others, instead of pinning the count.
    lock = threading.Lock()
    state = {"active": 0, "peak": 0, "calls": 0}

    def fake_stdev(path):
        with lock:
            state["active"] += 1
            state["calls"] += 1
            state["peak"] = max(state["peak"], state["active"])
        threading.Event().wait(0.5)  # hold the slot; sequential = peak 1
        with lock:
            state["active"] -= 1
        return 42.0

    # _check_video moved to checks_video; patch where it looks up
    # _image_stdev.
    monkeypatch.setattr(checks_video, "_image_stdev", fake_stdev)
    evidence, failures = checks._check_video(
        {"path": clip, "frame_at": 1.0}, ".", str(tmp_path / "bundle"))
    assert failures == []
    assert evidence["frame_luma_stdev"] == 42.0
    sampled = evidence["sampled_frame_stdevs"]
    assert len(sampled) >= 3 and all(s == 42.0 for s in sampled)
    assert state["calls"] == 1 + len(sampled)
    assert state["peak"] == state["calls"], state


@needs_ffmpeg
def test_diff_parallel_matches_sequential(tmp_path):
    def make_png(name, size, color):
        path = str(tmp_path / name)
        subprocess.run(
            ["ffmpeg", "-y", "-f", "lavfi",
             "-i", f"color=c={color}:size={size}", "-frames:v", "1", path],
            check=True, capture_output=True)
        return path

    # Same aspect (speculative B reused) and different aspect
    # (target-size redo): both must equal the sequential decode.
    for name_b, size_b in (("b1.png", "180x320"), ("b2.png", "320x180")):
        a = make_png("a.png", "180x320", "red")
        b = make_png(name_b, size_b, "blue")
        result = visual.diff_images(a, b)
        head_a = visual.decode_image_frames(a, max_frames=12, max_dim=320)
        target = (head_a["frames"][0][0], head_a["frames"][0][1])
        head_b = visual.decode_image_frames(
            b, max_frames=12, max_dim=320, target_size=target)
        mean, worst, _ = visual._frame_diff(head_a["frames"][0],
                                            head_b["frames"][0])
        assert result["mean_diff"] == round(mean, 3)
        assert result["max_diff"] == float(worst)
        assert result["dimensions_b"] == [head_b["width"],
                                          head_b["height"]]


@needs_ffmpeg
def test_diff_missing_before_keeps_error_shape(tmp_path):
    b = str(tmp_path / "b.png")
    subprocess.run(["ffmpeg", "-y", "-f", "lavfi",
                    "-i", "color=c=blue:size=64x64", "-frames:v", "1", b],
                   check=True, capture_output=True)
    # Corrupt A: decodes fail; B's speculative decode must not leak
    # into evidence (dimensions_b stays [0, 0] as sequential form).
    a = tmp_path / "a.png"
    a.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 40)
    result = visual.diff_images(str(a), b)
    assert result["ok"] is False
    assert result["dimensions_b"] == [0, 0]
    assert result["same_dimensions"] is False
