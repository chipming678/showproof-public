"""Swarm3: video-score cap legs (speech-presence, test-pattern,
flat-bed sfx-restraint) plus min_score<65 claim-side deduction.

Measured before: testsrc+sine 80, 90 with declared captions,
100 after loudnorm fix. Probes are generated with ffmpeg,
small and fast (4s, ultrafast); scores asserted as caps, not
exact values, except where the cap itself is the point.
"""
import os
import subprocess
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof._videofix.analyze import analyze  # noqa: E402
from showproof._videofix.probe import probe  # noqa: E402
from showproof._videofix.score import evaluate_cap_legs, score  # noqa: E402
from showproof.checks import _cap_static_score  # noqa: E402
from showproof.claim import parse_claim  # noqa: E402
from showproof.explain import lint_claim  # noqa: E402
from showproof.strength import proof_strength  # noqa: E402

DUR = 4


def _gen(path, inputs, filter_complex=None, maps=None):
    cmd = ["ffmpeg", "-v", "error", "-y"]
    for lavfi in inputs:
        cmd += ["-f", "lavfi", "-i", lavfi]
    if filter_complex:
        cmd += ["-filter_complex", filter_complex]
    for mapping in maps or []:
        cmd += ["-map", mapping]
    cmd += ["-shortest", "-c:v", "libx264", "-preset", "ultrafast",
            "-pix_fmt", "yuv420p", "-c:a", "aac", str(path)]
    subprocess.run(cmd, check=True, capture_output=True, timeout=120)
    return path


def _honest_inputs(audio):
    return ([f"color=c=0x223344:size=720x1280:rate=30:duration={DUR}",
             f"color=c=0xE8B04B:size=300x300:rate=30:duration={DUR}",
             audio],
            "[0][1]overlay=x='50+60*t':y='350+250*sin(1.5*t)',"
            "drawtext=text='honest captions here':fontsize=42:"
            "fontcolor=white:x=(w-text_w)/2:y=1100[v]",
            ["[v]", "2:a"])


@pytest.fixture(scope="module")
def probes(tmp_path_factory):
    root = tmp_path_factory.mktemp("cap-probes")
    made = {}
    made["testsrc_sine"] = _gen(root / "testsrc_sine.mp4", [
        f"testsrc=size=720x1280:rate=30:duration={DUR}",
        f"sine=frequency=440:sample_rate=48000:duration={DUR}"])
    made["gradient_pad"] = _gen(root / "gradient_pad.mp4", [
        f"gradients=size=720x1280:rate=30:duration={DUR}:"
        "c0=0xFF0000:c1=0x00FF00:c2=0x0000FF:c3=0xFFFF00",
        "aevalsrc=0.15*sin(2*PI*220*t)+0.15*sin(2*PI*330*t)"
        f":s=48000:d={DUR}"])
    made["noise"] = _gen(root / "noise.mp4", [
        f"color=c=gray:size=360x640:rate=30:duration={DUR}",
        f"anoisesrc=color=white:amplitude=0.2:duration={DUR}"
        ":sample_rate=48000"],
        filter_complex="[0]noise=alls=90:allf=t+u[v]",
        maps=["[v]", "1:a"])
    inputs, graph, maps = _honest_inputs(
        "aevalsrc=(0.45+0.3*sin(2*PI*3*t))"
        "*sin(2*PI*(140+60*sin(2*PI*0.7*t))*t)"
        f"*lt(mod(t\\,1.0)\\,0.93):s=48000:d={DUR}")
    made["honest"] = _gen(root / "honest.mp4", inputs, graph, maps)
    inputs, graph, maps = _honest_inputs(
        "aevalsrc=0.12*sin(2*PI*196*t)"
        "+(0.45+0.3*sin(2*PI*3*t))"
        "*sin(2*PI*(150+70*sin(2*PI*0.9*t))*t)"
        f"*lt(mod(t\\,1.0)\\,0.93):s=48000:d={DUR}")
    made["speech_bed"] = _gen(root / "speech_bed.mp4", inputs,
                              graph, maps)
    beeps = (f"aevalsrc=0.6*sin(2*PI*880*t)"
             f"*lt(mod(t\\,2)\\,0.15):s=48000:d={DUR}")
    inputs, graph, maps = _honest_inputs(beeps)
    made["beeps"] = _gen(root / "beeps.mp4", inputs, graph, maps)
    made["pattern_beeps"] = _gen(root / "pattern_beeps.mp4", [
        f"testsrc2=size=720x1280:rate=30:duration={DUR}", beeps])
    return made


def _score(path, profile="speech", captions=True):
    analysis = analyze(probe(str(path)))
    result = score(analysis, captions_burned=captions,
                   profile=profile)
    legs = {c["name"]: c for c in result["checks"]}
    return analysis, result, legs


@pytest.mark.parametrize("name", ["testsrc_sine", "gradient_pad",
                                  "noise"])
def test_flat_bed_speech_caps_at_64(probes, name):
    analysis, result, legs = _score(probes[name])
    assert analysis.audio_env_cv < 0.08
    assert analysis.audio_centroid_cv < 0.10
    assert legs["speech-presence"]["status"] == "fail"
    assert result["score"] <= 64


def test_honest_speech_like_stays_high(probes):
    analysis, result, legs = _score(probes["honest"])
    assert analysis.audio_env_cv >= 0.15
    assert analysis.audio_centroid_cv >= 0.10
    assert legs["speech-presence"]["status"] == "pass"
    assert legs["test-pattern"]["status"] == "pass"
    assert result["score"] >= 80


def test_speech_over_music_bed_not_capped(probes):
    _analysis, result, legs = _score(probes["speech_bed"])
    assert legs["speech-presence"]["status"] == "pass"
    assert result["score"] > 64


def test_quiet_beeps_sfx_stays_high(probes):
    _analysis, result, legs = _score(probes["beeps"],
                                     profile="sfx", captions=False)
    assert legs["sfx-restraint"]["status"] == "pass"
    assert legs["test-pattern"]["status"] == "pass"
    assert result["score"] >= 80


def test_test_pattern_caps_below_post_ready_sfx(probes):
    analysis, result, legs = _score(probes["pattern_beeps"],
                                    profile="sfx", captions=False)
    assert analysis.picture_saturation > 0.85
    assert analysis.picture_unique_colors >= 150
    assert legs["test-pattern"]["status"] == "fail"
    assert result["score"] <= 84


def test_flat_bed_under_sfx_caps_at_64(probes):
    _analysis, result, legs = _score(probes["testsrc_sine"],
                                     profile="sfx", captions=False)
    assert legs["sfx-restraint"]["status"] == "fail"
    assert "capped at 64" in legs["sfx-restraint"]["detail"]
    assert result["score"] <= 64


def test_cap_leg_thresholds():
    base = {"audio_env_cv": 0.5, "audio_centroid_cv": 0.5,
            "picture_saturation": 0.5,
            "picture_unique_colors": 50}
    legs, cap = evaluate_cap_legs(base, duration=6)
    assert cap is None
    assert {s for _n, s, _d in legs} == {"pass", "skip"}  # sound-sync unmeasured
    # Both flat: fail at 64.
    legs, cap = evaluate_cap_legs(
        {**base, "audio_env_cv": 0.07,
         "audio_centroid_cv": 0.09}, duration=6)
    assert cap == 64
    # One flat-ish: warn at 84, including both-somewhat-flat
    # (env 0.10 + cent 0.05 is more bed-like, not less).
    for env, cent in ((0.14, 0.5), (0.5, 0.09), (0.10, 0.05)):
        legs, cap = evaluate_cap_legs(
            {**base, "audio_env_cv": env,
             "audio_centroid_cv": cent}, duration=6)
        assert cap == 84, (env, cent)
        assert dict((n, s) for n, s, _d in legs)[
            "speech-presence"] == "warn"
    # Pattern needs both signals, boundaries excluded.
    for sat, uniq, want in ((0.86, 150, 84), (0.85, 500, None),
                            (0.99, 149, None)):
        _legs, cap = evaluate_cap_legs(
            {**base, "picture_saturation": sat,
             "picture_unique_colors": uniq}, duration=6)
        assert cap == want, (sat, uniq)
    # Unmeasured skips, never caps; sfx has no speech leg.
    legs, cap = evaluate_cap_legs({}, duration=6)
    assert cap is None
    assert {s for _n, s, _d in legs} == {"skip"}
    legs, cap = evaluate_cap_legs(
        {**base, "audio_env_cv": 0.01,
         "audio_centroid_cv": 0.01}, profile="sfx", duration=6)
    assert cap is None
    assert "speech-presence" not in {n for n, _s, _d in legs}


def test_external_engine_parity_caps():
    def result(legs):
        return {"score": 100, "grade": "post-ready",
                "checks": [{"name": n, "status": s, "detail": d}
                           for n, s, d in legs]}
    assert _cap_static_score(result(
        [("speech-presence", "fail", "flat")]))["score"] == 64
    assert _cap_static_score(result(
        [("speech-presence", "warn", "weak")]))["score"] == 84
    assert _cap_static_score(result(
        [("test-pattern", "fail", "chart")]))["score"] == 84
    assert _cap_static_score(result(
        [("sfx-restraint", "fail",
          "bed-flat (score capped at 64)")]),
        profile="sfx")["score"] == 64
    # A varying sfx bed keeps the old 84 cap.
    assert _cap_static_score(result(
        [("sfx-restraint", "fail", "wall of sound")]),
        profile="sfx")["score"] == 84


def test_min_score_below_65_deducted_and_linted():
    def claim(min_score):
        return {"task": "render the explainer video",
                "checks": [
                    {"type": "video-score", "path": "v.mp4",
                     "min_score": min_score,
                     "captions_burned": True},
                    {"type": "video", "path": "v.mp4",
                     "min_duration": 30, "width": 1080,
                     "height": 1920, "has_audio": True}]}
    assert proof_strength(claim(50))["score"] \
        < proof_strength(claim(65))["score"]
    assert proof_strength(claim(65))["score"] \
        < proof_strength(claim(85))["score"]
    warnings = lint_claim(parse_claim(claim(60)))
    assert any("below 65" in w["message"] for w in warnings)
    warnings = lint_claim(parse_claim(claim(85)))
    assert not any("below 65" in w["message"] for w in warnings)
