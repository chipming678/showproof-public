"""Loop-269 adversarial fix round 8 (r9 cap legs + audio taste).

The r9 video legs (picture-area, decode-errors,
structural-change, stream-coverage) and the audio taste bounds
(finale/charge-up spike, flat-topped clipping) cap/fail scores
a re-encode cannot repair -- but fix printed [FIXED] over all
of them: letterbox 84 -> 84, short-picture coverage 64 -> 64,
corrupt 64 -> 64, a finale spike and clipped ratio unchanged,
each with After: FAIL and no note naming the failure as not
auto-fixable. An encode receipt is not a repair verdict.

Now: failing score legs are recorded before/after, cap legs
and taste bounds get named not-auto-fixable guidance (crop/
re-export, re-export from source, animate the subject, re-mix
the ending; loudnorm still fixes loudness/true-peak level),
each fixed entry records still_failing from the checks judging
that file, and the text report only prints [FIXED] when the
recheck (and strength gate) actually passes -- otherwise
[RE-ENCODED]. One pass always terminates: fixing the fixed
claim numbers a new output and still fails honestly.
"""
import hashlib
import json
import os
import random
import shutil
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

from showproof.fix import (  # noqa: E402
    _NON_AUTOFIXABLE_AUDIO_FIELDS, _NON_AUTOFIXABLE_LEGS,
    _failing_legs, fix_claim, format_fix_report)

pytestmark = pytest.mark.skipif(
    not shutil.which("ffmpeg") or not shutil.which("ffprobe"),
    reason="ffmpeg/ffprobe required")


def _run(cmd):
    subprocess.run(cmd, check=True, capture_output=True, text=True,
                   timeout=300)


@pytest.fixture(scope="module")
def media(tmp_path_factory):
    d = tmp_path_factory.mktemp("loop269")
    f = ["ffmpeg", "-v", "error", "-y"]
    enc = ["-c:v", "libx264", "-preset", "ultrafast", "-crf", "28",
           "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "160k"]
    tone = ["-f", "lavfi", "-i",
            "sine=frequency=440:duration=6:sample_rate=48000"]
    src = "testsrc2=size=720x1280:rate=30:duration=6"

    def make(name, vf, source=src, seconds="6"):
        _run(f + ["-f", "lavfi", "-i", source] + tone
             + ["-vf", vf + ",setsar=1", "-af", "volume=2.5",
                "-map", "0:v", "-map", "1:a"] + enc
             + ["-shortest", str(d / name)])

    make("clean.mp4", "null")
    make("letter.mp4", "scale=720:404,pad=720:1280:0:438:black")
    # Picture ends at 2s under 6s of audio (coverage cap).
    _run(f + ["-f", "lavfi", "-i",
              "testsrc2=size=720x1280:rate=30:duration=2"] + tone
         + ["-vf", "setsar=1", "-af", "volume=2.5"] + enc
         + [str(d / "shortpic.mp4")])
    # Flashing box over one still (structural-change cap).
    _run(f + ["-f", "lavfi", "-i",
              "testsrc2=size=720x1280:rate=1:duration=1",
              "-frames:v", "1", str(d / "still.png")])
    _run(f + ["-loop", "1", "-framerate", "30", "-t", "6",
              "-i", str(d / "still.png")] + tone
         + ["-vf", "drawbox=x=330:y=600:w=60:h=60:color=white:"
                   "t=fill:enable='lt(mod(t,1),0.5)'",
            "-af", "volume=2.5", "-map", "0:v", "-map", "1:a"]
         + enc + ["-shortest", str(d / "flashbox.mp4")])
    # Mid-stream corruption (decode-errors cap).
    data = bytearray((d / "clean.mp4").read_bytes())
    rng = random.Random(1)
    start = len(data) // 3
    for i in range(start, start + len(data) // 5):
        if rng.random() < 0.3:
            data[i] ^= 0xFF
    (d / "corrupt.mp4").write_bytes(data)
    # Finale spike + flat-topped clipping (audio taste bounds).
    _run(f + ["-f", "lavfi", "-i",
              r"aevalsrc=if(lt(t\,5)\,0.05*sin(2*PI*440*t)\,0.9*"
              r"sin(2*PI*880*t)):s=48000:d=6",
              "-c:a", "pcm_s16le", str(d / "finale.wav")])
    _run(f + ["-f", "lavfi", "-i",
              r"aevalsrc=0.99*clip(10*sin(2*PI*440*t)\,-1\,1)"
              ":s=48000:d=6",
              "-c:a", "pcm_s16le", str(d / "clip.wav")])
    return d


def _claim(d, name, checks):
    path = d / f"{name}.json"
    path.write_text(json.dumps({"task": name, "checks": checks}))
    return str(path)


def _score_check(name):
    return {"type": "video-score", "path": name, "min_score": 85,
            "captions_burned": True}


def _hash(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_letterbox_not_claimed_fixed(media, tmp_path):
    work = tmp_path
    shutil.copy(media / "letter.mp4", work / "letter.mp4")
    sentinel = work / "letter.fixed.mp4"
    sentinel.write_bytes(b"user's own file")
    before_hash = _hash(work / "letter.mp4")
    claim = _claim(work, "letter", [
        _score_check("letter.mp4"),
        {"type": "command",
         "command": f"touch {work}/marker && true"}])
    # Safe mode composes: the command never executes, media
    # repair still runs, and the cap still fails the recheck.
    report = fix_claim(claim, no_commands=True)
    assert not (work / "marker").exists()
    assert report["after"]["verdict"] == "FAIL"
    (entry,) = report["fixes"]
    assert entry["ok"] and entry["still_failing"] is True
    assert "picture-area" in entry["failing_legs_before"]
    assert "picture-area" in entry["failing_legs_after"]
    assert entry["score_after"] <= 84
    # Naming collision: the user's fixed file is untouched and
    # the output numbers past it.
    assert sentinel.read_bytes() == b"user's own file"
    assert entry["fixed_path"].endswith("letter.fixed-2.mp4")
    assert _hash(work / "letter.mp4") == before_hash
    text = format_fix_report(report)
    assert "[FIXED]" not in text
    assert "[RE-ENCODED] letter.mp4" in text
    assert "picture-area" in text
    assert "not auto-fixable" in text
    assert "crop or re-export" in text


def test_fixing_fixed_claim_terminates_honestly(media, tmp_path):
    shutil.copy(media / "letter.mp4", tmp_path / "letter.mp4")
    report = fix_claim(_claim(tmp_path, "letter",
                              [_score_check("letter.mp4")]))
    assert report["after"]["verdict"] == "FAIL"
    again = fix_claim(report["fixed_claim_file"])
    # One pass, one new numbered output, still FAIL -- no loop
    # chasing a cap a re-encode cannot lift.
    assert again["after"]["verdict"] == "FAIL"
    (entry,) = again["fixes"]
    assert entry["still_failing"] is True
    assert "[FIXED]" not in format_fix_report(again)
    outputs = sorted(p.name for p in tmp_path.glob("*.mp4"))
    assert outputs == ["letter.fixed.fixed.mp4",
                       "letter.fixed.mp4", "letter.mp4"]


@pytest.mark.parametrize("name,leg,guidance", [
    ("flashbox.mp4", "structural-change", "animate the subject"),
    ("shortpic.mp4", "stream-coverage", "re-export the complete"),
    ("corrupt.mp4", "decode-errors", "re-export from the source"),
])
def test_cap_legs_named_not_fixed(media, tmp_path, name, leg,
                                  guidance):
    shutil.copy(media / name, tmp_path / name)
    before_hash = _hash(tmp_path / name)
    report = fix_claim(_claim(tmp_path, "cap", [_score_check(name)]))
    assert report["after"]["verdict"] == "FAIL"
    (entry,) = report["fixes"]
    assert entry["still_failing"] is True
    assert leg in entry["failing_legs_before"]
    text = format_fix_report(report)
    assert "[FIXED]" not in text
    assert "[RE-ENCODED]" in text
    assert leg in text and "not auto-fixable" in text
    assert guidance in text
    assert _hash(tmp_path / name) == before_hash


@pytest.mark.parametrize("name,check,field", [
    ("finale.wav", {"type": "audio", "path": "finale.wav",
                    "max_end_spike_db": 2}, "max_end_spike_db"),
    ("clip.wav", {"type": "audio", "path": "clip.wav",
                  "max_clipped_ratio": 0.01,
                  "max_true_peak_db": -1}, "max_clipped_ratio"),
])
def test_audio_taste_bounds_named_not_fixed(media, tmp_path, name,
                                            check, field):
    shutil.copy(media / name, tmp_path / name)
    before_hash = _hash(tmp_path / name)
    # min-strength composes: even the gate cannot turn a
    # taste-bound re-encode into a FIXED claim.
    report = fix_claim(_claim(tmp_path, "taste", [check]),
                       min_strength=99)
    assert report["after"]["verdict"] == "FAIL"
    assert report["strength_gate"]["passed"] is False
    (entry,) = report["fixes"]
    assert entry["still_failing"] is True
    text = format_fix_report(report)
    assert "[FIXED]" not in text
    assert "[RE-ENCODED]" in text
    assert field in text and "not auto-fixable" in text
    assert _hash(tmp_path / name) == before_hash


def _hand_report(after_verdict, still_failing=None, gate=None):
    entry = {"path": "/x/v.mp4", "fixed_path": "/x/v.fixed.mp4",
             "ok": True, "notes": [], "error": None,
             "score_before": 50, "score_after": 84}
    if still_failing is not None:
        entry["still_failing"] = still_failing
    report = {
        "claim_file": "/x/claim.json", "task": "t",
        "before": {"verdict": "FAIL", "passed": 0, "total": 1,
                   "checks": []},
        "after": {"verdict": after_verdict,
                  "passed": 1 if after_verdict == "PASS" else 0,
                  "total": 1, "checks": []},
        "fixes": [entry], "unfixable": [], "notes": [],
        "fixed_claim_file": "/x/claim.fixed.json"}
    if gate is not None:
        report["strength_gate"] = gate
        report["after"]["strength_gate"] = gate
    return report


def test_fixed_label_only_on_passing_recheck():
    assert "[FIXED] v.mp4" in format_fix_report(
        _hand_report("PASS", still_failing=False))
    assert "[RE-ENCODED] v.mp4" in format_fix_report(
        _hand_report("FAIL", still_failing=True))
    # Legacy/hand-built report without per-file record: the
    # overall verdict decides, never the encode alone.
    assert "[RE-ENCODED] v.mp4" in format_fix_report(
        _hand_report("FAIL"))
    # Checks pass but the strength gate fails: not FIXED.
    gate = {"passed": False, "score": 40, "min_strength": 80}
    text = format_fix_report(
        _hand_report("FAIL", still_failing=False, gate=gate))
    assert "[FIXED]" not in text
    assert "[RE-ENCODED] v.mp4" in text


def test_guidance_tables_cover_r9_legs_and_taste_fields():
    for leg in ("picture-area", "decode-errors",
                "structural-change", "stream-coverage"):
        assert leg in _NON_AUTOFIXABLE_LEGS
    for field in ("max_end_spike_db",
                  "max_tail_slope_db_per_second",
                  "max_clipped_ratio"):
        assert field in _NON_AUTOFIXABLE_AUDIO_FIELDS
    assert _failing_legs({"checks": [
        {"name": "picture-area", "status": "fail"},
        {"name": "format", "status": "pass"},
        "junk"]}) == ["picture-area"]
    assert _failing_legs(None) == []
    assert _failing_legs({"checks": "junk"}) == []
