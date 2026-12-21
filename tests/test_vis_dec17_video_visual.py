"""Video visual-quality warn legs in video-score (vis/dec17-3).

Synthetic calibration (360x640, 30fps, 8s): clipped label
warns edge-clipping, honest caption pill inside margins
passes, centre-bouncing and tiny subjects warn subject-travel,
travelling subject passes, jump-and-hold warns
motion-smoothness, constant-velocity passes, low-contrast
warns contrast. All legs zero-weight warn-only: never cap,
never fail, anchors' scores unchanged by construction.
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
TRAVEL = "x='20+280*t/8':y='280+120*sin(t*1.2)'"


def _gen(path, overlay, subj="60x60", subj_c="0xffcc33",
         bg="0x223344", post=""):
    graph = f"[0][1]overlay={overlay}[v]"
    label = "[v]"
    if post:
        graph += f";[v]{post}[out]"
        label = "[out]"
    cmd = ["ffmpeg", "-nostdin", "-v", "error", "-y",
           "-f", "lavfi", "-i",
           f"color=c={bg}:size=360x640:rate=30:duration={DUR}",
           "-f", "lavfi", "-i",
           f"color=c={subj_c}:size={subj}:rate=30:duration={DUR}",
           "-f", "lavfi", "-i",
           f"anullsrc=r=48000:cl=stereo:d={DUR}",
           "-filter_complex", graph, "-map", label,
           "-map", "2:a", "-shortest", "-c:v", "libx264",
           "-preset", "ultrafast", "-pix_fmt", "yuv420p",
           "-c:a", "aac", str(path)]
    subprocess.run(cmd, check=True, capture_output=True,
                   timeout=120)
    return path


@pytest.fixture(scope="module")
def clips(tmp_path_factory):
    root = tmp_path_factory.mktemp("video-visual")
    return {
        "clipped": _gen(
            root / "clipped.mp4", TRAVEL,
            post="drawtext=text='NEPTUNE IS THE FARTHEST "
                 "PLANET':fontsize=44:fontcolor=white:"
                 "x=-60:y=40,"
                 "drawtext=text='DISTANCE 4495 MILLION KM':"
                 "fontsize=36:fontcolor=white:x=120:y=580"),
        "honest": _gen(
            root / "honest.mp4", TRAVEL,
            post="drawbox=x=60:y=520:w=240:h=54:"
                 "color=0x111111@0.85:t=fill,"
                 "drawtext=text='Neptune':fontsize=30:"
                 "fontcolor=white:x=140:y=532"),
        "center": _gen(root / "center.mp4",
                       "x=150:y='280+40*sin(t*3)'"),
        "tiny": _gen(root / "tiny.mp4",
                     "x='20+300*t/8':y=300",
                     subj="14x14", subj_c="white"),
        "judder": _gen(root / "judder.mp4",
                       "x='20+280*floor(t*7.5)/60':y=280"),
        "smooth": _gen(root / "smooth.mp4",
                       "x='20+280*t/8':y=280"),
        "lowcontrast": _gen(root / "lowcontrast.mp4",
                            "x='20+280*t/8':y=280",
                            subj_c="0x8a8a8a", bg="0x7a7a7a"),
    }


def _legs(path):
    analysis = analyze(probe(str(path)))
    result = score(analysis, captions_burned=True,
                   profile="sfx")
    return analysis, result, {
        c["name"]: c for c in result["checks"]}


def test_clipped_label_warns_edge(clips):
    analysis, _result, legs = _legs(clips["clipped"])
    assert legs["edge-clipping"]["status"] == "warn"
    assert analysis.edge_persistent_ratio >= 0.03


def test_honest_margins_pass(clips):
    analysis, _result, legs = _legs(clips["honest"])
    assert legs["edge-clipping"]["status"] == "pass"
    assert legs["subject-travel"]["status"] == "pass"
    assert legs["contrast"]["status"] == "pass"
    assert analysis.subject_travel >= 0.3
    assert analysis.subject_zones >= 3


def test_center_and_tiny_warn_subject(clips):
    _a, _r, legs = _legs(clips["center"])
    assert legs["subject-travel"]["status"] == "warn"
    analysis, _r, legs = _legs(clips["tiny"])
    assert legs["subject-travel"]["status"] == "warn"
    assert analysis.subject_area_ratio < 0.003


def test_judder_warns_smooth_passes(clips):
    analysis, _r, legs = _legs(clips["judder"])
    assert legs["motion-smoothness"]["status"] == "warn"
    assert analysis.duplicate_frame_ratio >= 0.60
    assert analysis.motion_diff_cv >= 0.15
    _a, _r, legs = _legs(clips["smooth"])
    assert legs["motion-smoothness"]["status"] == "pass"


def test_low_contrast_warns(clips):
    analysis, _r, legs = _legs(clips["lowcontrast"])
    assert legs["contrast"]["status"] == "warn"
    assert analysis.contrast_range < 48


def test_visual_legs_never_cap_or_fail_unit():
    legs, cap = evaluate_cap_legs(
        {"edge_detail_ratio": 0.05,
         "edge_persistent_ratio": 0.20,
         "contrast_range": 10.0,
         "subject_travel": 0.0, "subject_zones": 1,
         "subject_area_ratio": 0.0001,
         "subject_motion_samples": 10,
         "duplicate_frame_ratio": 0.9,
         "motion_diff_cv": 0.5,
         "scene_palette_variety": 1,
         "structural_max_diff": 0.05},
        profile="sfx", duration=30.0)
    visual = {name: status for name, status, _d in legs
              if name in ("edge-clipping", "contrast",
                          "subject-travel",
                          "motion-smoothness",
                          "scene-variety")}
    assert visual == {name: "warn" for name in visual}
    assert len(visual) == 5
    assert cap is None


def test_static_border_texture_is_not_edge_clipping_unit():
    # Rematch-4 B trailer numbers: full-bleed glow/starfield
    # keeps 8% of border cells detailed in most samples, but
    # edge-detail is 0.001 -- no clipped strokes at the edge.
    def _edge_status(edge, persist):
        legs, _cap = evaluate_cap_legs(
            {"edge_detail_ratio": edge,
             "edge_persistent_ratio": persist},
            profile="sfx", duration=30.0)
        return {name: status for name, status, _d in legs}[
            "edge-clipping"]

    assert _edge_status(0.001, 0.0833) == "pass"
    # Persistence with real edge detail still warns, and so
    # does strong edge detail on its own (clipped label
    # calibration: 0.016 / 0.062).
    assert _edge_status(0.005, 0.08) == "warn"
    assert _edge_status(0.016, 0.0) == "warn"


def test_visual_legs_skip_unmeasured_unit():
    legs, cap = evaluate_cap_legs(
        {}, profile="sfx", duration=30.0)
    visual = {name: status for name, status, _d in legs
              if name in ("edge-clipping", "contrast",
                          "subject-travel",
                          "motion-smoothness",
                          "scene-variety")}
    assert set(visual.values()) == {"skip"}
    assert cap is None
