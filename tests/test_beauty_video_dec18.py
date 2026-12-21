"""Video beauty warn legs in video-score (beauty/dec18-5).

Synthetic calibration (360x640, 30fps, 8s): plain flat
monochrome centre-bounce warns palette/composition/depth/
title; rich layered gradient + travelling subject + title
fade passes all six; garish saturated rainbow warns
palette; teleport easing warns easing; frame-filling
subject warns subject-scale. All zero-weight warn-only:
never cap, never fail, scores unchanged by construction.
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
AUDIO = f"anullsrc=r=48000:cl=stereo:d={DUR}"
BEAUTY = ("palette-richness", "subject-scale",
          "composition-thirds", "easing", "depth-layers",
          "title-reveal")


def _clip(path, graph, inputs):
    cmd = ["ffmpeg", "-nostdin", "-v", "error", "-y"]
    for source in inputs:
        cmd += ["-f", "lavfi", "-i", source]
    cmd += ["-filter_complex", graph, "-map", "[out]",
            "-map", f"{len(inputs) - 1}:a", "-shortest",
            "-c:v", "libx264", "-preset", "ultrafast",
            "-pix_fmt", "yuv420p", "-c:a", "aac", str(path)]
    subprocess.run(cmd, check=True, capture_output=True,
                   timeout=180)
    return path


@pytest.fixture(scope="module")
def clips(tmp_path_factory):
    root = tmp_path_factory.mktemp("beauty-video")
    return {
        "plain": _clip(
            root / "plain.mp4",
            "[0][1]overlay=x=165:y='280+40*sin(t*3)'[out]",
            [f"color=c=0x334455:size=360x640:rate=30:"
             f"duration={DUR}",
             f"color=c=0x557799:size=30x30:rate=30:"
             f"duration={DUR}", AUDIO]),
        "rich": _clip(
            root / "rich.mp4",
            "[0]crop=360:640:x='10+10*t/8':y=0[bg];"
            "[bg][1]overlay="
            "x='30+220*(1-cos(PI*t/8))/2':"
            "y='300+80*sin(t*0.9)'[v];"
            "[v]drawtext=text='SOLAR SYSTEM':fontsize=40:"
            "fontcolor=white:x=(w-text_w)/2:y=60:"
            "alpha='min(1,max(0,(t-0.5)/1.5))',"
            "drawtext=text='eight planets':fontsize=24:"
            "fontcolor=0xffdd88:x=(w-text_w)/2:y=115:"
            "alpha='min(1,max(0,(t-1)/1.5))'[out]",
            # seed pinned: gradients defaults to a random seed,
            # so the backdrop geometry (and with it the motion
            # bbox subject-scale reads) changed every run and
            # the rich clip flaked warn/pass. Seed 11 measured
            # subject-scale 0.225, depth bands 3, parallax 0.71
            # -- every beauty leg passes with margin.
            [f"gradients=s=380x640:c0=0x0b1e3a:c1=0x274b73:"
             f"c2=0x7a4a2b:c3=0x1a5c4d:nb_colors=4:seed=11:"
             f"speed=0.01:duration={DUR}:rate=30",
             f"color=c=0xffaa33:size=110x110:rate=30:"
             f"duration={DUR}", AUDIO]),
        "garish": _clip(
            root / "garish.mp4",
            "[0]crop=360:640:x='mod(t*90,360)':y=0[bg];"
            "[bg][1]overlay=x='30+240*t/8':y=280[out]",
            [f"testsrc2=size=720x640:rate=30:duration={DUR}",
             f"color=c=0xff00ff:size=80x80:rate=30:"
             f"duration={DUR}", AUDIO]),
        "teleport": _clip(
            root / "teleport.mp4",
            "[0][1]overlay=x='if(lt(t,2),30,"
            "if(lt(t,4),260,if(lt(t,6),60,240)))':y=280[out]",
            [f"color=c=0x223344:size=360x640:rate=30:"
             f"duration={DUR}",
             f"color=c=0xffcc33:size=80x80:rate=30:"
             f"duration={DUR}", AUDIO]),
        "huge": _clip(
            root / "huge.mp4",
            "[0][1]overlay=x='10+20*t/8':y=40[out]",
            [f"color=c=0x223344:size=360x640:rate=30:"
             f"duration={DUR}",
             f"color=c=0x33cc99:size=340x560:rate=30:"
             f"duration={DUR}", AUDIO]),
    }


def _legs(path):
    analysis = analyze(probe(str(path)))
    result = score(analysis, captions_burned=True,
                   profile="sfx")
    return analysis, result, {
        c["name"]: c for c in result["checks"]}


def test_plain_warns_beauty(clips):
    analysis, _result, legs = _legs(clips["plain"])
    assert legs["palette-richness"]["status"] == "warn"
    assert analysis.palette_hue_bins <= 1
    assert legs["composition-thirds"]["status"] == "warn"
    assert legs["depth-layers"]["status"] == "warn"
    assert legs["title-reveal"]["status"] == "warn"
    assert analysis.title_detail_peak_ratio < 0.002


def test_rich_passes_beauty(clips):
    analysis, _result, legs = _legs(clips["rich"])
    for name in BEAUTY:
        assert legs[name]["status"] == "pass", legs[name]
    assert analysis.palette_hue_bins >= 3
    assert analysis.title_reveal_ratio > 0.01
    assert analysis.depth_detail_bands >= 2


def test_garish_warns_palette(clips):
    analysis, _result, legs = _legs(clips["garish"])
    assert legs["palette-richness"]["status"] == "warn"
    assert analysis.palette_hue_bins >= 8
    assert analysis.palette_saturation > 0.65


def test_teleport_warns_easing(clips):
    analysis, _result, legs = _legs(clips["teleport"])
    assert legs["easing"]["status"] == "warn"
    assert analysis.easing_jerk_ratio > 4.0


def test_huge_warns_scale(clips):
    analysis, _result, legs = _legs(clips["huge"])
    assert legs["subject-scale"]["status"] == "warn"
    assert analysis.subject_scale_height_ratio > 0.85


def test_beauty_legs_never_cap_or_fail_unit():
    legs, cap = evaluate_cap_legs(
        {"palette_hue_bins": 1, "palette_saturation": 0.4,
         "subject_scale_height_ratio": 0.01,
         "subject_scale_area_ratio": 0.001,
         "composition_center_lock_ratio": 1.0,
         "composition_thirds_distance": 0.24,
         "easing_jerk_ratio": 9.0,
         "depth_detail_bands": 1,
         "depth_background_detail_ratio": 0.001,
         "depth_parallax_ratio": 0.0,
         "title_detail_peak_ratio": 0.0,
         "title_reveal_ratio": 0.0},
        profile="sfx", duration=30.0)
    beauty = {name: status for name, status, _d in legs
              if name in BEAUTY}
    assert beauty == {name: "warn" for name in BEAUTY}
    assert cap is None


def test_beauty_legs_skip_unmeasured_unit():
    legs, cap = evaluate_cap_legs(
        {}, profile="sfx", duration=30.0)
    beauty = {name: status for name, status, _d in legs
              if name in BEAUTY}
    assert set(beauty.values()) == {"skip"}
    assert cap is None
