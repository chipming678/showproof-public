"""Audio-leg cache: repeat analyze/silence calls on an unchanged
file must not re-decode; a changed file or different parameters
must. Also the taste-cache size bound, which never applied to
windows results (kind is "windows:<stream>:<channels>")."""
import os
import shutil
import subprocess

import pytest

from showproof import checks
from showproof._videofix import analyze as az

pytestmark = pytest.mark.skipif(
    not shutil.which("ffmpeg"), reason="ffmpeg required")


def _make_wav(path, freq=440, seconds=2):
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i",
         f"sine=frequency={freq}:duration={seconds}",
         str(path)], check=True)
    return str(path)


@pytest.fixture
def ffmpeg_calls(monkeypatch):
    calls = []
    orig = az.run

    def counting(cmd, **kw):
        calls.append(cmd)
        return orig(cmd, **kw)

    monkeypatch.setattr(az, "run", counting)
    return calls


def test_repeat_silences_and_loudness_decodes_once(
        tmp_path, ffmpeg_calls):
    path = _make_wav(tmp_path / "a.wav")
    first = az.silences_and_loudness(path, duration=2.0)
    second = az.silences_and_loudness(path, duration=2.0)
    third = az.silences_and_loudness(path, duration=2.0)
    assert len(ffmpeg_calls) == 1
    assert first[1]["input_i"] == second[1]["input_i"] \
        == third[1]["input_i"]
    assert [(s.start, s.end) for s in first[0]] == \
        [(s.start, s.end) for s in second[0]]


def test_changed_file_redecodes(tmp_path, ffmpeg_calls):
    path = _make_wav(tmp_path / "b.wav", freq=440)
    az.silences_and_loudness(path, duration=2.0)
    _make_wav(tmp_path / "b.wav", freq=880, seconds=3)
    az.silences_and_loudness(path, duration=3.0)
    assert len(ffmpeg_calls) == 2


def test_different_noise_db_redecodes(tmp_path, ffmpeg_calls):
    path = _make_wav(tmp_path / "c.wav")
    az.silences_and_loudness(path, duration=2.0, noise_db=-35.0)
    az.silences_and_loudness(path, duration=2.0, noise_db=-20.0)
    assert len(ffmpeg_calls) == 2


def test_detect_silences_cached_and_copy_safe(
        tmp_path, ffmpeg_calls):
    path = _make_wav(tmp_path / "d.wav")
    first = az.detect_silences(path)
    first.append(az.Segment(99.0, 100.0))  # mutate caller's copy
    second = az.detect_silences(path)
    assert len(ffmpeg_calls) == 1
    assert all(s.start < 99.0 for s in second)


def test_failed_silence_decode_not_cached(tmp_path, monkeypatch):
    path = tmp_path / "junk.wav"
    path.write_bytes(b"not audio at all")
    calls = []
    orig = az.run

    def counting(cmd, **kw):
        calls.append(cmd)
        return orig(cmd, **kw)

    monkeypatch.setattr(az, "run", counting)
    assert az.detect_silences(str(path)) == []
    assert az.detect_silences(str(path)) == []
    assert len(calls) == 2  # failure never sticks in the cache


def test_taste_windows_size_bound_applies(tmp_path):
    path = _make_wav(tmp_path / "e.wav")
    big = ([0.0] * 20001, [[0.0]] * 20001)
    checks._taste_cached("windows:0:1", path, lambda: big)
    key = ("windows:0:1", checks._file_key(path))
    assert key not in checks._TASTE_CACHE
    small = ([0.0] * 10, [[0.0]] * 10)
    checks._taste_cached("windows:0:2", path, lambda: small)
    assert ("windows:0:2", checks._file_key(path)) \
        in checks._TASTE_CACHE
    assert os.path.exists(path)
