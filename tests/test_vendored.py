"""Vendored _videofix engine: fix/score work with no slopgone install."""
import json
import os
import subprocess
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof import fix as fixmod  # noqa: E402
from showproof.checks import _slopgone_score  # noqa: E402

pytestmark = pytest.mark.skipif(
    not all(__import__("shutil").which(t) for t in ("ffmpeg", "ffprobe")),
    reason="ffmpeg required")


@pytest.fixture()
def bad_video(tmp_path):
    """Quiet vertical video with dead air at the head."""
    path = str(tmp_path / "bad.mp4")
    subprocess.run(
        ["ffmpeg", "-y", "-f", "lavfi",
         "-i", "testsrc2=size=720x1280:rate=24:duration=6",
         "-f", "lavfi", "-i", "sine=frequency=440:duration=6",
         "-af", "volume=0.02,adelay=3000|3000",
         "-shortest", "-c:v", "libx264", "-pix_fmt", "yuv420p",
         "-c:a", "aac", path],
        check=True, capture_output=True)
    return path


def test_vendored_score(bad_video):
    from showproof._videofix.analyze import analyze
    from showproof._videofix.probe import probe
    from showproof._videofix.score import score
    result = score(analyze(probe(bad_video)))
    assert 0 <= result["score"] <= 100 and result["checks"]


def test_vendored_fix_standalone(bad_video, tmp_path, monkeypatch):
    monkeypatch.setattr(fixmod, "_find_slopgone",
                        lambda: ("vendored", None))
    claim = {"task": "fix me", "checks": [
        {"type": "audio", "path": "bad.mp4", "not_silent": True,
         "min_lufs": -16, "max_lufs": -12}]}
    claim_path = tmp_path / "claim.json"
    claim_path.write_text(json.dumps(claim))
    report = fixmod.fix_claim(str(claim_path))
    assert report["after"]["verdict"] == "PASS", report
    assert os.path.isfile(str(tmp_path / "bad.fixed.mp4"))
    assert os.path.isfile(bad_video)  # original untouched


def test_score_falls_back_without_slopgone(bad_video, monkeypatch):
    import builtins
    real_import = builtins.__import__

    def no_slopgone(name, *a, **k):
        if name.startswith("slopgone"):
            raise ImportError("blocked in test")
        return real_import(name, *a, **k)

    monkeypatch.setattr(builtins, "__import__", no_slopgone)
    result = _slopgone_score(bad_video)
    assert result["via"] == "vendored"
