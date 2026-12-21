"""Perf (loop305): image_metrics content-digest cache.

Profile of a repeat verify of the fix-demo claim (video + audio +
video-score on one mp4): warm run still spawned 25 subprocesses.
24 were the video check's sampled frames -- 8 extracts, then an
ffprobe and an ffmpeg decode per extracted JPEG. The extracts are
byte-identical every run, but rewriting them bumps mtime/ctime, so
the identity-keyed metrics/decode caches always missed.

image_metrics now also keys successful results by content digest
(sha256 + extension + size + params), identity re-verified after
hashing and after decoding so a mid-measure swap cannot poison
the digest. Warm subprocesses 25 -> 9 (8 extracts + 1 audio
decode remain; those are the next gaps), warm wall ~5.7s -> ~3.5s
on the shared box, verdicts unchanged.

These pin the contract: identical bytes at a new path/mtime are
served without a decode and report identical metrics, changed
bytes are never served stale, caller mutation cannot poison the
cache, and SVG (external references are directory-relative) is
never content-keyed.
"""
import os
import shutil
import subprocess
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof import visual  # noqa: E402

pytestmark = pytest.mark.skipif(
    not all(shutil.which(t) for t in ("ffmpeg", "ffprobe")),
    reason="ffmpeg required")


def _png(path, source):
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", source,
         "-frames:v", "1", str(path)],
        check=True, capture_output=True)
    return str(path)


@pytest.fixture()
def textured(tmp_path):
    visual._METRICS_CACHE.clear()
    return _png(tmp_path / "frame.png",
                "testsrc2=size=320x240:rate=1:duration=1")


def _counting_decode(monkeypatch):
    calls = []
    real = visual.decode_image_frames

    def counting(path, **kwargs):
        calls.append(path)
        return real(path, **kwargs)

    monkeypatch.setattr(visual, "decode_image_frames", counting)
    return calls


def test_identical_bytes_new_path_and_mtime_skip_decode(
        textured, tmp_path, monkeypatch):
    calls = _counting_decode(monkeypatch)
    first = visual.image_metrics(textured)
    assert first["ok"] and len(calls) == 1

    # The re-extracted-frame shape: same bytes, new path, new mtime.
    copy = str(tmp_path / "frame.1250.png")
    shutil.copyfile(textured, copy)
    os.utime(copy, (1_000_000, 1_000_000))
    second = visual.image_metrics(copy)
    assert len(calls) == 1  # no ffprobe/decode for identical bytes
    assert second["metrics"] == first["metrics"]
    assert (second["width"], second["height"], second["format"]) == \
        (first["width"], first["height"], first["format"])


def test_changed_bytes_are_never_served_stale(
        textured, tmp_path, monkeypatch):
    calls = _counting_decode(monkeypatch)
    first = visual.image_metrics(textured)
    assert first["metrics"]["stdev"] > 2.0

    blank = _png(tmp_path / "blank.png",
                 "color=white:size=320x240:rate=1:duration=1")
    # Same path the cache just served, now blank bytes.
    shutil.copyfile(blank, textured)
    second = visual.image_metrics(textured)
    assert len(calls) == 2
    assert second["metrics"]["stdev"] < 2.0


def test_caller_mutation_cannot_poison_content_cache(
        textured, tmp_path):
    first = visual.image_metrics(textured)
    stdev = first["metrics"]["stdev"]
    first["metrics"]["stdev"] = -999.0
    first["frames"].clear()

    copy = str(tmp_path / "copy.png")
    shutil.copyfile(textured, copy)
    second = visual.image_metrics(copy)
    assert second["metrics"]["stdev"] == stdev
    assert second["frames"]


def test_svg_and_empty_files_are_never_content_keyed(tmp_path):
    svg = tmp_path / "pic.svg"
    svg.write_text('<svg xmlns="http://www.w3.org/2000/svg" '
                   'width="10" height="10">'
                   '<image href="other.png"/></svg>')
    key = visual._file_cache_key(str(svg))
    assert visual._metrics_content_key(str(svg), key, 24, 640) is None

    # Extensionless SVG is sniffed from the head bytes, same rule.
    bare = tmp_path / "pic"
    bare.write_bytes(svg.read_bytes())
    key = visual._file_cache_key(str(bare))
    assert visual._metrics_content_key(str(bare), key, 24, 640) is None

    empty = tmp_path / "empty.png"
    empty.write_bytes(b"")
    key = visual._file_cache_key(str(empty))
    assert visual._metrics_content_key(str(empty), key, 24, 640) is None
    assert visual._metrics_content_key(str(empty), None, 24, 640) is None
