"""Tests for `showproof fix`: check -> fix -> recheck.

Real-fix tests need ffmpeg; the fix engine is vendored into showproof
(a real slopgone, if present, is preferred). The missing-engine path
is tested explicitly by patching the finder to None.
"""
import hashlib
import json
import os
import shutil
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))
_SLOPGONE_SRC = os.path.join(os.path.dirname(ROOT), "slopgone", "src")
if os.path.isdir(_SLOPGONE_SRC) and _SLOPGONE_SRC not in sys.path:
    sys.path.insert(0, _SLOPGONE_SRC)

from showproof import fix as fix_mod  # noqa: E402
from showproof.fix import fix_claim  # noqa: E402

pytestmark = pytest.mark.skipif(
    not shutil.which("ffmpeg") or not shutil.which("ffprobe"),
    reason="ffmpeg/ffprobe required")

HAS_SLOPGONE = fix_mod._find_slopgone() is not None
needs_slopgone = pytest.mark.skipif(
    not HAS_SLOPGONE, reason="fix engine required for real fix")


def _bad_video(path):
    """7s vertical clip: quiet tone, 3s dead air in the middle."""
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y",
         "-f", "lavfi", "-i", "testsrc2=size=270x480:rate=24:duration=7",
         "-f", "lavfi", "-i", "sine=frequency=440:duration=7",
         "-af", "volume='if(between(t,2,5),0,0.5)':eval=frame",
         "-c:v", "libx264", "-preset", "ultrafast", "-crf", "28",
         "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(path)],
        check=True, capture_output=True, text=True, timeout=180)
    return str(path)


def _claim(tmp_path, checks, name="claim.json"):
    path = tmp_path / name
    path.write_text(json.dumps(
        {"task": "quiet clip with dead air", "checks": checks}))
    return str(path)


def _video_checks():
    return [
        {"type": "video", "path": "clip.mp4", "width": 270,
         "height": 480, "min_duration": 3, "has_audio": True},
        {"type": "audio", "path": "clip.mp4", "not_silent": True,
         "min_lufs": -16, "max_lufs": -12, "min_duration": 3},
    ]


def _sha(path):
    return hashlib.sha256(open(path, "rb").read()).hexdigest()


@needs_slopgone
def test_fix_repairs_quiet_dead_air_video_and_rechecks(tmp_path):
    video = _bad_video(tmp_path / "clip.mp4")
    original_sha = _sha(video)
    claim = _claim(tmp_path, _video_checks())

    report = fix_claim(claim, outdir=str(tmp_path / "evidence"))

    assert report["before"]["verdict"] == "FAIL", report
    assert report["after"]["verdict"] == "PASS", report
    assert report["changed"] is True
    fixed = tmp_path / "clip.fixed.mp4"
    assert fixed.is_file()
    assert _sha(video) == original_sha  # original never overwritten
    fixed_claim = json.loads(
        (tmp_path / "claim.fixed.json").read_text())
    assert all(c["path"] == "clip.fixed.mp4"
               for c in fixed_claim["checks"])
    # Same bounds, new artifact: checks were not weakened.
    assert fixed_claim["checks"][1]["min_lufs"] == -16
    entry = report["fixes"][0]
    assert entry["ok"] and entry["score_after"] is not None
    assert entry["duration_after"] < entry["duration_before"]
    assert (tmp_path / "evidence" / "index.html").is_file()


def _duration(path):
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "csv=p=0", str(path)],
        check=True, capture_output=True, text=True, timeout=60)
    return float(out.stdout.strip())


@needs_slopgone
def test_fix_cuts_dead_air_even_when_claim_passes(tmp_path):
    # Regression: claim has no dead-air-sensitive check (no
    # video-score, no loudness bounds), so it PASSes over 3s of
    # silence and fix used to no-op at the same duration.
    _bad_video(tmp_path / "clip.mp4")
    claim = _claim(tmp_path, [
        {"type": "video", "path": "clip.mp4", "width": 270,
         "height": 480, "min_duration": 3, "has_audio": True},
        {"type": "audio", "path": "clip.mp4", "not_silent": True,
         "min_duration": 3}])

    report = fix_claim(claim)

    assert report["before"]["verdict"] == "PASS", report
    assert report["changed"] is True, report
    assert any("dead air" in n for n in report.get("notes", [])), report
    fixed = tmp_path / "clip.fixed.mp4"
    assert fixed.is_file()
    assert _duration(fixed) < _duration(tmp_path / "clip.mp4") - 1.5
    assert report["after"]["verdict"] == "PASS", report


@needs_slopgone
def test_fix_leaves_intentional_silence_alone(tmp_path):
    # SFX/taste claim: min_silence_ratio says the gaps are wanted.
    _bad_video(tmp_path / "clip.mp4")
    claim = _claim(tmp_path, [
        {"type": "video", "path": "clip.mp4", "width": 270,
         "height": 480, "min_duration": 3, "has_audio": True},
        {"type": "audio", "path": "clip.mp4", "not_silent": True,
         "min_duration": 3, "min_silence_ratio": 0.3}])

    report = fix_claim(claim)

    assert report["before"]["verdict"] == "PASS", report
    assert report["changed"] is False, report
    assert not (tmp_path / "clip.fixed.mp4").exists()
    assert any("min_silence_ratio" in n
               for n in report.get("notes", [])), report


def test_fix_pass_claim_is_noop(tmp_path):
    (tmp_path / "out.txt").write_text("real output, long enough")
    claim = _claim(tmp_path, [
        {"type": "file", "path": "out.txt", "min_bytes": 5,
         "contains": "real output"}])
    report = fix_claim(claim)
    assert report["before"]["verdict"] == "PASS"
    assert report["after"]["verdict"] == "PASS"
    assert report["changed"] is False
    assert report["fixed_claim_file"] is None
    assert not list(tmp_path.glob("*.fixed.*"))


def test_fix_non_video_failure_is_unfixable_not_faked(tmp_path):
    (tmp_path / "out.txt").write_text("hello")
    claim = _claim(tmp_path, [
        {"type": "file", "path": "out.txt", "contains": "goodbye"}])
    report = fix_claim(claim)
    assert report["before"]["verdict"] == "FAIL"
    assert report["after"]["verdict"] == "FAIL"
    assert report["changed"] is False
    assert report["unfixable"]
    assert "not a measurable" in report["unfixable"][0]["reason"]
    assert not list(tmp_path.glob("*.fixed.*"))


def test_fix_missing_slopgone_is_graceful(tmp_path, monkeypatch):
    _bad_video(tmp_path / "clip.mp4")
    claim = _claim(tmp_path, _video_checks())
    monkeypatch.setattr(fix_mod, "_find_slopgone", lambda: None)
    # Scoring must also see it as missing, not find the sibling copy.
    monkeypatch.setitem(sys.modules, "slopgone", None)
    report = fix_claim(claim)
    assert report["before"]["verdict"] == "FAIL"
    assert report["after"]["verdict"] == "FAIL"
    assert report["changed"] is False
    assert not (tmp_path / "clip.fixed.mp4").exists()
    reasons = json.dumps(report["unfixable"]) + json.dumps(report["fixes"])
    assert "no video fix engine available" in reasons


def _cli(tmp_path, *argv):
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join(
        [os.path.join(ROOT, "src"), _SLOPGONE_SRC,
         env.get("PYTHONPATH", "")])
    env["SHOWPROOF_NO_HISTORY"] = "1"
    return subprocess.run(
        [sys.executable, "-m", "showproof", *argv],
        cwd=tmp_path, env=env, capture_output=True, text=True,
        timeout=600)


@needs_slopgone
def test_cli_fix_json_before_after(tmp_path):
    _bad_video(tmp_path / "clip.mp4")
    claim = _claim(tmp_path, _video_checks())
    proc = _cli(tmp_path, "fix", claim, "--json")
    assert proc.returncode == 0, proc.stderr + proc.stdout
    report = json.loads(proc.stdout)
    assert report["before"]["verdict"] == "FAIL"
    assert report["after"]["verdict"] == "PASS"
    assert (tmp_path / "clip.fixed.mp4").is_file()


def test_cli_fix_pass_noop_exit_zero(tmp_path):
    (tmp_path / "out.txt").write_text("real output, long enough")
    claim = _claim(tmp_path, [
        {"type": "file", "path": "out.txt", "min_bytes": 5,
         "contains": "real output"}])
    proc = _cli(tmp_path, "fix", claim)
    assert proc.returncode == 0, proc.stderr + proc.stdout
    assert "already PASS" in proc.stdout
    assert not list(tmp_path.glob("*.fixed.*"))


def test_fix_never_deletes_preexisting_fixed_file(tmp_path):
    """Adversarial (swarm-fix-1): a user's own <name>.fixed.mp4 must
    survive a failed fix; the old code unlinked it while reporting
    'nothing changed'."""
    (tmp_path / "clip.mp4").write_bytes(b"not a real video" * 100)
    sentinel = tmp_path / "clip.fixed.mp4"
    sentinel.write_text("USER FILE DO NOT DELETE")
    claim = _claim(tmp_path, [
        {"type": "video", "path": "clip.mp4", "has_audio": True}])
    proc = _cli(tmp_path, "fix", claim)
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert sentinel.read_text() == "USER FILE DO NOT DELETE"
    assert "reframed" not in proc.stdout  # no fake partial-success notes
