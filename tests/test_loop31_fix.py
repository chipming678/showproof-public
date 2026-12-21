"""Loop31 fix round 3: honesty probes on synthetic bad inputs.

Defects pinned: a quiet recording whose container outlasts its
audio (VFR concat) read as dead air and was cut to a stub; the
fixed claim repointed file checks (sha256/contains/min_bytes)
onto the re-encode, breaking passing pins and letting a bigger
fixed file satisfy a size the original failed; reframe preserved
framing past exact/aspect+cap pins it could have sized to;
audio-only fix preserved sample-rate/channels past claimed pins;
loudnorm overshot a strict true-peak bound on sparse transients.
Plus honest-FAIL reporting (silent/no-audio/low-fps), rotation,
HDR, dead-air with burned captions, and --json/--bundle path
redaction with honest exit codes.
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

from showproof import fix as fix_mod  # noqa: E402
from showproof.fix import fix_claim  # noqa: E402

pytestmark = pytest.mark.skipif(
    not shutil.which("ffmpeg") or not shutil.which("ffprobe"),
    reason="ffmpeg/ffprobe required")


def _run(*argv, **kw):
    return subprocess.run(argv, check=True, capture_output=True,
                          text=True, timeout=300, **kw)


def _video(path, size="270x480", duration=3, af="volume=0.05",
           rate=24, audio=True, extra=()):
    argv = ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i",
            f"testsrc2=size={size}:rate={rate}:duration={duration}"]
    if audio:
        argv += ["-f", "lavfi", "-i",
                 f"sine=frequency=440:duration={duration}",
                 "-af", af]
    argv += ["-c:v", "libx264", "-preset", "ultrafast", "-crf", "28",
             "-pix_fmt", "yuv420p"]
    if audio:
        argv += ["-c:a", "aac"]
    argv += [*extra, "-shortest", str(path)]
    _run(*argv)
    return str(path)


def _claim(tmp_path, checks, name="claim.json"):
    path = tmp_path / name
    path.write_text(json.dumps({"task": "loop31 fix",
                                "checks": checks}))
    return str(path)


def _loud(**kw):
    return {"type": "audio", "path": "clip.mp4", "min_lufs": -16,
            "max_lufs": -12, **kw}


def _pin(**kw):
    return {"type": "video", "path": "clip.mp4", "width": 270,
            "height": 480, **kw}


def _probe(path):
    out = _run("ffprobe", "-v", "error", "-show_streams",
               "-show_format", "-of", "json", str(path))
    return json.loads(out.stdout)


# --- unit: sized reframe plan ---------------------------------------

def test_reframe_plan_sizes_to_claim():
    plan = fix_mod._reframe_plan
    # Aspect inside dimension caps: largest fitting size.
    assert plan([{"type": "video", "aspect_ratio": "9:16",
                  "max_width": 720, "max_height": 1280}],
                source=(640, 360))[2] == (720, 1280)
    # Exact pin.
    assert plan([{"type": "video", "width": 720, "height": 1280}],
                source=(640, 360))[2] == (720, 1280)
    # Source already satisfies: framing preserved.
    assert plan([{"type": "video", "width": 270, "height": 480}],
                source=(270, 480))[0] == "none"
    assert plan([{"type": "video", "aspect_ratio": "9:16",
                  "max_width": 720}],
                source=(270, 480))[0] == "none"
    # Conflicting pins across checks: preserve, never guess.
    assert plan([{"type": "video", "width": 720},
                 {"type": "video", "width": 1080}],
                source=(640, 360))[0] == "none"
    # Odd exact pin cannot blur-pad in yuv420p.
    assert plan([{"type": "video", "width": 271, "height": 481}],
                source=(640, 360))[0] == "none"


# --- integration -----------------------------------------------------

def test_fix_reframes_to_aspect_inside_max_dims(tmp_path):
    _video(tmp_path / "clip.mp4", size="640x360")
    claim = _claim(tmp_path, [
        {"type": "video", "path": "clip.mp4", "aspect_ratio": "9:16",
         "max_width": 720, "max_height": 1280}, _loud()])
    report = fix_claim(claim)
    assert report["after"]["verdict"] == "PASS", report
    stream = _probe(report["fixes"][0]["fixed_path"])["streams"][0]
    assert (stream["width"], stream["height"]) == (720, 1280)


def test_fix_keeps_file_checks_on_original_bytes(tmp_path):
    # sha256 + contains describe the original; only audio fails.
    # Repointing the file check at the re-encode broke the passing
    # pin and reported FAIL for a fix that had worked.
    _video(tmp_path / "clip.mp4",
           extra=("-metadata", "comment=NEEDLE_XYZ"))
    digest = hashlib.sha256(
        (tmp_path / "clip.mp4").read_bytes()).hexdigest()
    checks = [_pin(), _loud(),
              {"type": "file", "path": "clip.mp4", "sha256": digest,
               "contains": "NEEDLE_XYZ"}]
    report = fix_claim(_claim(tmp_path, checks))
    assert report["before"]["verdict"] == "FAIL", report
    assert report["after"]["verdict"] == "PASS", report
    fixed = json.loads(
        (tmp_path / "claim.fixed.json").read_text())["checks"]
    # Diff original vs fixed: bounds identical everywhere; only
    # the fixable checks' paths moved.
    for before, after in zip(checks, fixed):
        for key, value in before.items():
            if key == "path" and before["type"] in (
                    "video", "video-score", "audio"):
                assert after[key] == "clip.fixed.mp4"
            else:
                assert after[key] == value, (before, after)
    assert any("still judge the original" in n
               for n in report.get("notes", [])), report


def test_fix_unsatisfiable_needle_fails_honestly(tmp_path):
    _video(tmp_path / "clip.mp4")
    digest = hashlib.sha256(
        (tmp_path / "clip.mp4").read_bytes()).hexdigest()
    claim = _claim(tmp_path, [
        _pin(), _loud(),
        {"type": "file", "path": "clip.mp4", "sha256": digest,
         "contains": "NEEDLE_NOT_PRESENT"}])
    report = fix_claim(claim)
    assert report["after"]["verdict"] == "FAIL", report
    file_check = report["after"]["checks"][-1]
    # The needle still fails; the sha pin (original bytes) passes.
    assert any("NEEDLE_NOT_PRESENT" in f
               for f in file_check["failures"]), report
    assert not any("sha256" in f for f in file_check["failures"])


def test_fix_quiet_audio_shorter_than_container_not_stubbed(tmp_path):
    # 5s video over 4s of quiet tone (peak below the -35dB silence
    # threshold): silence covered 80% of the container, under the
    # quiet-recording rescue's 90%, so fix cut the file to ~1.1s.
    _run("ffmpeg", "-v", "error", "-y",
         "-f", "lavfi", "-i", "testsrc2=size=270x480:rate=24:duration=5",
         "-f", "lavfi", "-i", "sine=frequency=440:duration=4",
         "-af", "volume=0.05", "-map", "0:v", "-map", "1:a",
         "-c:v", "libx264", "-preset", "ultrafast", "-crf", "28",
         "-pix_fmt", "yuv420p", "-c:a", "aac",
         str(tmp_path / "clip.mp4"))
    report = fix_claim(_claim(tmp_path, [_pin(), _loud()]))
    assert report["after"]["verdict"] == "PASS", report
    duration = float(_probe(
        report["fixes"][0]["fixed_path"])["format"]["duration"])
    assert duration >= 4.5, duration


def test_fix_quiet_with_clipping_peaks_meets_true_peak(tmp_path):
    # Sparse full-scale clicks over a quiet tone: loudnorm's
    # dynamic mode overshot its TP ceiling (-2.69 vs -3 bound).
    _video(tmp_path / "clip.mp4", duration=4,
           af="volume='if(lt(mod(t,1),0.01),1.0,0.02)':eval=frame")
    report = fix_claim(_claim(tmp_path, [
        _pin(), _loud(max_true_peak_db=-3)]))
    assert report["after"]["verdict"] == "PASS", report


def test_fix_audio_only_converts_rate_and_channels(tmp_path):
    _run("ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i",
         "sine=frequency=440:duration=3", "-af", "volume=0.05",
         "-ar", "22050", "-ac", "1", str(tmp_path / "tone.wav"))
    claim = _claim(tmp_path, [
        {"type": "audio", "path": "tone.wav", "min_lufs": -16,
         "max_lufs": -12, "sample_rate": 44100, "channels": 2}])
    report = fix_claim(claim)
    assert report["after"]["verdict"] == "PASS", report


def test_fix_video_converts_channels(tmp_path):
    _video(tmp_path / "clip.mp4", extra=("-ac", "1"))
    report = fix_claim(_claim(tmp_path, [_pin(), _loud(channels=2)]))
    assert report["after"]["verdict"] == "PASS", report


def test_fix_dead_air_with_burned_captions(tmp_path):
    _video(tmp_path / "clip.mp4", duration=6,
           af="volume='if(between(t,2,4.5),0,0.5)':eval=frame")
    claim = _claim(tmp_path, [
        _pin(), _loud(),
        {"type": "video-score", "path": "clip.mp4", "min_score": 10,
         "captions_burned": True}])
    report = fix_claim(claim)
    assert report["after"]["verdict"] == "PASS", report
    assert any("no second layer" in n
               for n in report["fixes"][0]["notes"]), report
    duration = float(_probe(
        report["fixes"][0]["fixed_path"])["format"]["duration"])
    assert duration < 5.0, duration


def test_fix_rotation_display_dims(tmp_path):
    _video(tmp_path / "clip.mp4", size="480x270", af="volume=0.05")
    _run("ffmpeg", "-v", "error", "-y", "-display_rotation:v", "90",
         "-i", str(tmp_path / "clip.mp4"), "-c", "copy",
         str(tmp_path / "rot.mp4"))
    os.replace(tmp_path / "rot.mp4", tmp_path / "clip.mp4")
    claim = _claim(tmp_path, [
        {"type": "video", "path": "clip.mp4", "aspect_ratio": "9:16",
         "max_width": 720, "max_height": 1280}, _loud()])
    report = fix_claim(claim)
    assert report["after"]["verdict"] == "PASS", report
    stream = _probe(report["fixes"][0]["fixed_path"])["streams"][0]
    assert (stream["width"], stream["height"]) == (270, 480)


def test_fix_hdr_tonemapped_or_noted(tmp_path):
    encoders = _run("ffmpeg", "-hide_banner", "-encoders").stdout
    if "libx265" not in encoders:
        pytest.skip("libx265 required for HDR fixture")
    _run("ffmpeg", "-v", "error", "-y",
         "-f", "lavfi", "-i", "testsrc2=size=270x480:rate=24:duration=3",
         "-f", "lavfi", "-i", "sine=frequency=440:duration=3",
         "-af", "volume=0.05", "-vf", "format=yuv420p10le",
         "-c:v", "libx265", "-preset", "ultrafast",
         "-x265-params", "colorprim=bt2020:transfer=smpte2084:"
                         "colormatrix=bt2020nc",
         "-color_primaries", "bt2020", "-color_trc", "smpte2084",
         "-colorspace", "bt2020nc", "-c:a", "aac", "-shortest",
         str(tmp_path / "clip.mp4"))
    report = fix_claim(_claim(tmp_path, [_pin(), _loud()]))
    assert report["after"]["verdict"] == "PASS", report
    assert any("HDR" in n for n in report["fixes"][0]["notes"]), report


def test_fix_no_audio_and_low_fps_fail_honestly(tmp_path):
    _video(tmp_path / "clip.mp4", audio=False)
    report = fix_claim(_claim(tmp_path, [
        _pin(has_audio=True), _loud()]))
    assert report["after"]["verdict"] == "FAIL", report
    assert any("no audio stream" in n
               for n in report["fixes"][0]["notes"]), report

    _video(tmp_path / "slow.mp4", rate=8)
    claim = _claim(tmp_path, [
        {"type": "video", "path": "slow.mp4", "width": 270,
         "height": 480, "min_fps": 24},
        {"type": "audio", "path": "slow.mp4", "min_lufs": -16,
         "max_lufs": -12}], name="slow.json")
    report = fix_claim(claim)
    assert report["after"]["verdict"] == "FAIL", report
    assert any("fps" in n for n in report["fixes"][0]["notes"]), report


def test_fix_cli_json_bundle_redacted_and_exit_codes(tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    _video(work / "clip.mp4")
    claim = _claim(work, [_pin(), _loud()])
    bundle = work / "bundle"
    bundle.mkdir()
    # A symlink where receipt.json lands must not be followed
    # into the claim file.
    os.symlink(claim, bundle / "receipt.json")
    before = (work / "claim.json").read_bytes()
    original = hashlib.sha256((work / "clip.mp4").read_bytes()).hexdigest()
    env = {**os.environ, "PYTHONPATH": os.path.join(ROOT, "src")}
    proc = subprocess.run(
        [sys.executable, "-m", "showproof", "fix", claim, "--json",
         "--bundle", str(bundle)],
        capture_output=True, text=True, timeout=300,
        cwd=str(tmp_path), env=env)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert json.loads(proc.stdout)["after"]["verdict"] == "PASS"
    assert str(tmp_path) not in proc.stdout
    for name in ("index.html", "receipt.json", "receipt.md"):
        assert str(tmp_path) not in (bundle / name).read_text(), name
    assert (work / "claim.json").read_bytes() == before
    assert hashlib.sha256(
        (work / "clip.mp4").read_bytes()).hexdigest() == original

    # Unfixable claim: exit 1, still no absolute paths in --json.
    bad = _claim(work, [_pin(), _loud(),
                        {"type": "file", "path": "clip.mp4",
                         "contains": "NEEDLE_NOT_PRESENT"}],
                 name="bad.json")
    proc = subprocess.run(
        [sys.executable, "-m", "showproof", "fix", bad, "--json"],
        capture_output=True, text=True, timeout=300,
        cwd=str(tmp_path), env=env)
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert json.loads(proc.stdout)["after"]["verdict"] == "FAIL"
    assert str(tmp_path) not in proc.stdout
