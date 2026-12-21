"""Sound-to-visible sync warn-only leg in video-score.

Synthetic flashes + beeps: synced passes, deliberately offset
(+1.0s) warns with no cap/fail, silent skips (quiet work must
not warn falsely). Unit pins: warn never caps.
"""
import os
import subprocess
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof._videofix.analyze import analyze  # noqa: E402
from showproof._videofix.probe import probe  # noqa: E402
from showproof._videofix.score import evaluate_cap_legs, score  # noqa: E402

DUR = 8
EVENTS = (1.0, 2.5, 4.0, 5.5)


def _gen(path, audio, offset=0.0):
    enables = "+".join(
        f"between(t,{t},{t + 0.4})" for t in EVENTS)
    graph = (f"[0]drawbox=x=80:y=200:w=200:h=200:color=white:"
             f"t=fill:enable='{enables}'[v]")
    cmd = ["ffmpeg", "-nostdin", "-v", "error", "-y",
           "-f", "lavfi", "-i",
           f"color=c=0x223344:size=360x640:rate=30:duration={DUR}",
           "-f", "lavfi", "-i", audio,
           "-filter_complex", graph, "-map", "[v]", "-map", "1:a",
           "-shortest", "-c:v", "libx264", "-preset", "ultrafast",
           "-pix_fmt", "yuv420p", "-c:a", "aac", str(path)]
    subprocess.run(cmd, check=True, capture_output=True, timeout=120)
    return path


def _beeps(offset):
    gates = "+".join(
        f"between(t\\,{t + offset}\\,{t + offset + 0.15})"
        for t in EVENTS)
    return (f"aevalsrc=0.6*sin(2*PI*880*t)*({gates})"
            f":s=48000:d={DUR}")


@pytest.fixture(scope="module")
def clips(tmp_path_factory):
    root = tmp_path_factory.mktemp("sound-sync")
    return {
        "synced": _gen(root / "synced.mp4", _beeps(0.0)),
        "offset": _gen(root / "offset.mp4", _beeps(1.0)),
        "silent": _gen(root / "silent.mp4",
                       f"anullsrc=r=48000:cl=stereo:d={DUR}"),
    }


def _leg(path):
    analysis = analyze(probe(str(path)))
    result = score(analysis, captions_burned=True, profile="sfx")
    legs = {c["name"]: c for c in result["checks"]}
    return analysis, result, legs["sound-sync"]


def test_synced_no_warn(clips):
    analysis, _result, leg = _leg(clips["synced"])
    assert analysis.sync_audio_events >= 3
    assert analysis.sync_visual_events >= 3
    assert leg["status"] in ("pass", "skip")
    assert analysis.sync_correlation >= 0.3


def test_offset_warns_no_cap(clips):
    analysis, result, leg = _leg(clips["offset"])
    assert leg["status"] == "warn"
    assert abs(analysis.sync_best_lag_seconds) >= 0.75
    assert analysis.sync_best_correlation >= 0.5
    assert analysis.sync_correlation < 0.2
    # Warn only: leg is zero-weight, score is whatever the
    # weighted legs say -- never capped by sync.
    _legs, cap = evaluate_cap_legs(
        {"sync_correlation": analysis.sync_correlation,
         "sync_best_correlation": analysis.sync_best_correlation,
         "sync_best_lag_seconds": analysis.sync_best_lag_seconds,
         "sync_audio_events": analysis.sync_audio_events,
         "sync_visual_events": analysis.sync_visual_events},
        profile="sfx", duration=DUR)
    assert cap is None
    assert result["sync_best_lag_seconds"] is not None


def test_silent_no_warn(clips):
    _analysis, _result, leg = _leg(clips["silent"])
    assert leg["status"] == "skip"


def test_warn_never_caps_unit():
    legs, cap = evaluate_cap_legs(
        {"sync_correlation": -0.1, "sync_best_correlation": 0.9,
         "sync_best_lag_seconds": 1.5, "sync_audio_events": 5,
         "sync_visual_events": 5},
        profile="speech", duration=10.0)
    sync = [leg for leg in legs if leg[0] == "sound-sync"]
    assert sync and sync[0][1] == "warn"
    assert cap is None


def test_quiet_unit_skips():
    legs, cap = evaluate_cap_legs(
        {"sync_audio_events": 1, "sync_visual_events": 6},
        profile="sfx", duration=10.0)
    sync = [leg for leg in legs if leg[0] == "sound-sync"]
    assert sync and sync[0][1] == "skip"
    assert cap is None
