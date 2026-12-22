"""Perf (loop307): extracted-frame cache + decode content key.

Loop305 content-keyed image_metrics, but a repeat _check_video of
the same file still spawned 22 subprocesses: 8 ffmpeg frame
extracts (main + 7 blank-guard samples, byte-identical JPEGs
every run) and, for not_static, 7 ffprobe + 7 ffmpeg decodes in
_frame_structure, whose decode_image_frames cache was still
identity-keyed and the re-extracted samples carry fresh mtimes.

Now successful extracts are cached per (video identity,
timestamp, stream, quality, extension) with their stderr -- a
corrupt-GOP extract that exits 0 under error concealment must
reproduce its decode-error count from cache, not pass clean --
and decode_image_frames content-keys like image_metrics.
Warm repeat: 22 subprocesses -> 0, ~2.5s -> ~0.8s on the shared
box, evidence identical.

These pin the contract: repeat video check extracts/decodes
nothing and reports identical evidence, changed bytes are never
served stale, cached stderr still fails a corrupt picture,
identical image bytes at a new path skip the decode (different
decode parameters do not), and the decode byte budget counts
each stored decode once however many keys alias it.
"""
import os
import shutil
import subprocess
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof import checks, checks_video, visual  # noqa: E402

pytestmark = pytest.mark.skipif(
    not all(shutil.which(t) for t in ("ffmpeg", "ffprobe")),
    reason="ffmpeg required")


@pytest.fixture(autouse=True)
def _clear_caches():
    checks._FRAME_CACHE.clear()
    # The byte counter is checks_video's global (the cache dict
    # itself is the same shared object through the re-export).
    checks_video._FRAME_CACHE_BYTES = 0
    visual._DECODE_CACHE.clear()
    visual._DECODE_CACHE_BYTES = 0
    visual._METRICS_CACHE.clear()
    yield


def _video(path, source="testsrc2=size=320x240:rate=30:duration=3"):
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", source,
         "-c:v", "libx264", "-pix_fmt", "yuv420p", str(path)],
        check=True, capture_output=True)
    return str(path)


def _counting_run(monkeypatch):
    calls = []
    real = subprocess.run

    def counting(cmd, *args, **kwargs):
        calls.append(cmd)
        return real(cmd, *args, **kwargs)

    monkeypatch.setattr(checks.subprocess, "run", counting)
    return calls


def test_repeat_video_check_extracts_and_decodes_nothing(
        tmp_path, monkeypatch):
    clip = _video(tmp_path / "clip.mp4")
    check = {"path": clip, "not_static": True}
    first, failures = checks._check_video(
        check, ".", str(tmp_path / "b1"))
    assert failures == []

    calls = _counting_run(monkeypatch)
    second, failures = checks._check_video(
        check, ".", str(tmp_path / "b2"))
    assert failures == []
    assert calls == []  # no extracts, no structure decodes
    for field in ("frame_luma_stdev", "sampled_frame_stdevs",
                  "structural_motion", "decode_error_count"):
        assert second[field] == first[field], field
    with open(first["frame"], "rb") as fh:
        first_bytes = fh.read()
    with open(second["frame"], "rb") as fh:
        assert fh.read() == first_bytes


def test_changed_video_is_never_served_stale_frames(
        tmp_path, monkeypatch):
    clip = _video(tmp_path / "clip.mp4")
    check = {"path": clip, "not_static": True}
    _first, failures = checks._check_video(
        check, ".", str(tmp_path / "b1"))
    assert failures == []

    # Same path, now a flat white still: cached textured frames
    # must not leak into the verdict.
    _video(tmp_path / "blank.mp4",
           "color=white:size=320x240:rate=30:duration=3")
    shutil.copyfile(tmp_path / "blank.mp4", clip)
    calls = _counting_run(monkeypatch)
    evidence, failures = checks._check_video(
        check, ".", str(tmp_path / "b2"))
    assert calls  # re-extracted for the new identity
    assert evidence["frame_luma_stdev"] < 2.0
    assert any("blank" in f or "static" in f for f in failures)


def test_cached_extract_stderr_still_fails_corrupt_picture(
        tmp_path, monkeypatch):
    clip = _video(tmp_path / "clip.mp4")
    check = {"path": clip, "not_static": True}
    _first, failures = checks._check_video(
        check, ".", str(tmp_path / "b1"))
    assert failures == []
    assert checks._FRAME_CACHE

    # What a corrupt-GOP extract leaves behind: exit 0, frames
    # written, decoder errors on stderr. Serving those frames
    # from cache must reproduce the failure, not launder it.
    noisy = "error while decoding\n" * 12
    for key, (_stderr, data) in list(checks._FRAME_CACHE.items()):
        checks._FRAME_CACHE[key] = (noisy, data)
    calls = _counting_run(monkeypatch)
    evidence, failures = checks._check_video(
        check, ".", str(tmp_path / "b2"))
    assert calls == []
    assert evidence["decode_error_count"] >= 10
    assert any("decoder reported" in f for f in failures)


def _png(path, source):
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", source,
         "-frames:v", "1", str(path)],
        check=True, capture_output=True)
    return str(path)


def test_decode_identical_bytes_new_path_skip_decode(
        tmp_path, monkeypatch):
    calls = []
    real = visual._decode_image_frames_uncached

    def counting(path, **kwargs):
        calls.append((path, kwargs))
        return real(path, **kwargs)

    monkeypatch.setattr(visual, "_decode_image_frames_uncached",
                        counting)
    frame = _png(tmp_path / "frame.png",
                 "testsrc2=size=320x240:rate=1:duration=1")
    first = visual.decode_image_frames(frame, max_frames=1,
                                       max_dim=320)
    assert first["ok"] and len(calls) == 1

    # The re-extracted-sample shape: same bytes, new path/mtime.
    # (Extension is part of the content key -- headerless probing
    # is name-sensitive -- so the copy keeps .png.)
    copy = str(tmp_path / "frame.1250.png")
    shutil.copyfile(frame, copy)
    os.utime(copy, (1_000_000, 1_000_000))
    second = visual.decode_image_frames(copy, max_frames=1,
                                        max_dim=320)
    assert len(calls) == 1
    assert second["frames"] == first["frames"]

    # ...while different decode parameters are a different decode.
    third = visual.decode_image_frames(copy, max_frames=1,
                                       max_dim=160)
    assert third["ok"] and len(calls) == 2

    # Caller mutation cannot poison the cached decode.
    second["frames"].clear()
    fourth = visual.decode_image_frames(copy, max_frames=1,
                                        max_dim=320)
    assert fourth["frames"] == first["frames"]


def test_decode_budget_counts_aliased_entry_once(tmp_path):
    frame = _png(tmp_path / "frame.png",
                 "testsrc2=size=320x240:rate=1:duration=1")
    visual.decode_image_frames(frame, max_frames=1, max_dim=320)
    copy = str(tmp_path / "copy.png")
    shutil.copyfile(frame, copy)
    visual.decode_image_frames(copy, max_frames=1, max_dim=320)
    unique = {id(v): v for v in visual._DECODE_CACHE.values()}
    assert visual._DECODE_CACHE_BYTES == sum(
        visual._decoded_size(v) for v in unique.values())
