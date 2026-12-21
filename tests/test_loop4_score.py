"""Score calibration: speech profile vs opt-in sfx profile.

Calibration measured 2026-12-14 (vendored engine, examples/):
  speech examples:  video-task 100, fix-demo fixed 100, demo real 79,
                    fix-demo bad 50, demo fake 31  (sensible spread)
  restrained SFX:   junk-01 52 (77% silence, -19.8 LUFS),
                    junk-02 61, lemo-test 73       (never post-ready)
The speech checks (hook/dead-air/gap/end-tail/captions, 52/114 pts)
punish exactly the silence the audio-taste rules require, and reward
wall-to-wall sound. profile:"sfx" skips speech timing + captions and
judges loudness on a sparse-SFX window; everything else is identical.
Default stays speech, byte-for-byte.

Run: pytest tests/test_loop4_score.py OR python3 tests/test_loop4_score.py
"""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof._videofix.analyze import Analysis, Segment
from showproof._videofix.probe import MediaInfo
from showproof._videofix.score import score
from showproof.claim import ClaimError, parse_claim
from showproof.explain import lint_claim
from showproof.fix import _cut_plan, _dead_air_scan, _score_profile, \
    _target_lufs

REPO = os.path.join(os.path.dirname(__file__), "..")


def _analysis(**kw):
    """A clean vertical short; override per test. Default = junk-01-like
    restrained SFX: 24s, mostly silence, quiet integrated loudness."""
    info = MediaInfo(path="x.mp4", duration=24.0, width=720, height=1280,
                     fps=30.0, has_audio=True, has_video=True)
    a = Analysis(info=info,
                 silences=[Segment(0.0, 1.2), Segment(5.0, 8.0),
                           Segment(12.0, 15.0), Segment(20.76, 24.0)],
                 motion_active_ratio=0.91,
                 loudness={"input_i": "-19.8"}, peak_db=-3.0)
    for k, v in kw.items():
        setattr(a, k, v)
    return a


def _by_name(result):
    return {c["name"]: c for c in result["checks"]}


def test_default_profile_is_speech_and_unchanged():
    r = score(_analysis())
    assert r["profile"] == "speech"
    c = _by_name(r)
    assert c["dead-air"]["status"] == "fail"      # 50% silence
    assert c["loudness"]["status"] == "fail"      # -19.8 vs -14
    assert c["end-tail"]["status"] == "fail"      # 3.24s rest
    assert r["score"] < 65                        # junk-01 scored 52


def test_sfx_profile_skips_speech_timing_and_captions():
    r = score(_analysis(), profile="sfx", captions_burned=True)
    assert r["profile"] == "sfx"
    c = _by_name(r)
    for name in ("hook-delay", "dead-air", "longest-gap", "end-tail",
                 "captions"):
        assert c[name]["status"] == "skip", name
        assert "sfx profile" in c[name]["detail"], name
    # No free declared-captions credit under sfx.
    assert c["captions"]["status"] != "pass"
    # The same restrained video is now post-ready, not "needs work".
    assert r["score"] >= 85, r


def test_sfx_profile_still_judges_picture_and_peak():
    a = _analysis(motion_active_ratio=0.0, peak_db=0.5,
                  blacks=[Segment(0.0, 3.0)])
    a.info.width, a.info.height = 1920, 1080      # landscape
    r = score(a, profile="sfx")
    c = _by_name(r)
    assert c["visual-change"]["status"] == "fail"
    assert c["true-peak"]["status"] == "fail"
    assert c["black-frames"]["status"] == "fail"
    assert c["format"]["status"] == "fail"
    assert r["score"] < 50


def test_sfx_loudness_window():
    def status(lufs):
        a = _analysis(loudness={"input_i": str(lufs)})
        return _by_name(score(a, profile="sfx"))["loudness"]["status"]
    assert status(-19.8) == "pass"    # junk-01
    assert status(-20.5) == "pass"    # junk-02
    assert status(-15.8) == "pass"    # lemo-test
    assert status(-24) == "pass"
    assert status(-27) == "warn"
    assert status(-6) == "warn"       # blasting sparse events
    assert status(-37) == "fail"      # fix-demo bad-short level
    assert status("-inf") == "fail"   # silent track never passes


def test_sfx_profile_missing_audio_fails_not_skips():
    a = _analysis(loudness={}, peak_db=None)
    a.info.has_audio = False
    c = _by_name(score(a, profile="sfx"))
    assert c["loudness"]["status"] == "fail"
    # Speech profile fails missing audio too (loop-124: skipping
    # the speech legs scored a silent clip 100 post-ready).
    c = _by_name(score(a))
    assert c["loudness"]["status"] == "fail"


def test_unknown_profile_rejected_everywhere():
    try:
        score(_analysis(), profile="music")
    except ValueError:
        pass
    else:
        raise AssertionError("score() must reject unknown profile")
    try:
        parse_claim({"task": "t", "checks": [
            {"type": "video-score", "path": "x.mp4", "min_score": 85,
             "profile": "music"}]})
    except ClaimError:
        pass
    else:
        raise AssertionError("claim must reject unknown profile")


def test_claim_accepts_sfx_and_rejects_captions_combo():
    claim = parse_claim({"task": "t", "checks": [
        {"type": "video-score", "path": "x.mp4", "min_score": 85,
         "profile": "sfx"}]})
    assert claim.checks[0]["profile"] == "sfx"
    try:
        parse_claim({"task": "t", "checks": [
            {"type": "video-score", "path": "x.mp4", "min_score": 85,
             "profile": "sfx", "captions_burned": True}]})
    except ClaimError:
        pass
    else:
        raise AssertionError("sfx + captions_burned must be an error")


def test_lint_warns_sfx_without_audio_bounds():
    def warnings(checks):
        return [w["message"] for w in
                lint_claim(parse_claim({"task": "t", "checks": checks}))]
    lone = warnings([{"type": "video-score", "path": "x.mp4",
                      "min_score": 85, "profile": "sfx"}])
    assert any("sfx profile skips" in m for m in lone), lone
    paired = warnings([
        {"type": "video-score", "path": "x.mp4", "min_score": 85,
         "profile": "sfx"},
        {"type": "audio", "path": "x.mp4", "min_silence_ratio": 0.3,
         "max_events_per_second": 2, "max_end_spike_db": 6}])
    assert not any("sfx profile skips" in m for m in paired), paired


def test_fix_respects_sfx_profile():
    checks = [{"type": "video-score", "path": "x.mp4", "min_score": 85,
               "profile": "sfx"}]
    assert _score_profile(checks) == "sfx"
    assert _score_profile([]) == "speech"
    cut, note = _cut_plan("x.mp4", checks)
    assert cut is False and "sfx" in note
    # Scan needs a real video stream to reach the protected branch.
    real = os.path.join(REPO, "examples", "junks",
                        "junk-01-bouncing-ball", "final.mp4")
    if os.path.isfile(real):
        scan = _dead_air_scan(real, checks)
        assert scan and "sfx" in scan["protected"]
    # No audio window claimed: aim at sparse-SFX loudness, not -14.
    assert _target_lufs(checks) == -20.0
    # A claimed audio window still wins over the profile default.
    assert _target_lufs(checks + [
        {"type": "audio", "path": "x.mp4",
         "min_lufs": -23, "max_lufs": -16}]) == -19.5
    assert _target_lufs([]) == -14.0


def test_schema_declares_profile():
    with open(os.path.join(REPO, "claim.schema.json")) as fh:
        schema = json.load(fh)
    text = json.dumps(schema)
    assert '"profile"' in text and '"sfx"' in text


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
