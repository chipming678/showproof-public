"""Loop 61: fix-loop adversarial round 3.

Original safety under races and collisions (planted symlink at the
fixed-output name, bundle overwriting evidence, concurrent fixed
claim), honesty (claim edited mid-fix, engine success with no
output, fixed-claim/bundle write failures), and claim handling
(hardlink aliases, included path fields, $schema, env secrets).
"""
import hashlib
import json
import os
import shutil
import stat
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

from showproof import fix as fix_mod  # noqa: E402
from showproof.fix import fix_claim  # noqa: E402

needs_ffmpeg = pytest.mark.skipif(
    not shutil.which("ffmpeg") or not shutil.which("ffprobe"),
    reason="ffmpeg/ffprobe required")


def _quiet_video(path):
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y",
         "-f", "lavfi", "-i", "testsrc2=size=270x480:rate=24:duration=4",
         "-f", "lavfi", "-i", "sine=frequency=440:duration=4",
         "-af", "volume=0.02",
         "-c:v", "libx264", "-preset", "ultrafast", "-crf", "28",
         "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(path)],
        check=True, capture_output=True, text=True, timeout=180)
    return str(path)


def _checks(path="clip.mp4"):
    return [
        {"type": "video", "path": path, "width": 270, "height": 480,
         "min_duration": 3, "has_audio": True},
        {"type": "audio", "path": path, "not_silent": True,
         "min_lufs": -16, "max_lufs": -12, "min_duration": 3},
    ]


def _claim(tmp_path, checks, name="claim.json", extra=None):
    path = tmp_path / name
    data = {"task": "quiet clip", "checks": checks}
    data.update(extra or {})
    path.write_text(json.dumps(data))
    return str(path)


def _sha(path):
    return hashlib.sha256(open(path, "rb").read()).hexdigest()


def test_bundle_collision_refused_before_any_check_or_fix(tmp_path):
    # --bundle <claim dir> used to overwrite evidence named
    # index.html after the recheck and report PASS over it (MCP
    # guarded its outdir; CLI/API fix did not).
    (tmp_path / "clip.mp4").write_bytes(b"not a video")
    (tmp_path / "index.html").write_text("NEEDLE evidence")
    marker = tmp_path / "marker"
    claim = _claim(tmp_path, _checks() + [
        {"type": "file", "path": "index.html", "contains": "NEEDLE"},
        {"type": "command",
         "command": [sys.executable, "-c",
                     f"open({str(marker)!r}, 'w').write('ran')"]},
    ])
    with pytest.raises(ValueError, match="evidence bundle"):
        fix_claim(claim, outdir=str(tmp_path))
    assert not marker.exists()  # refused before command side effects
    assert (tmp_path / "index.html").read_text() == "NEEDLE evidence"
    assert not (tmp_path / "clip.fixed.mp4").exists()

    env = {**os.environ, "PYTHONPATH": os.path.join(ROOT, "src")}
    proc = subprocess.run(
        [sys.executable, "-m", "showproof", "fix", claim,
         "--bundle", str(tmp_path), "--no-history"],
        capture_output=True, text=True, timeout=120,
        cwd=str(tmp_path), env=env)
    assert proc.returncode == 2, proc.stdout + proc.stderr
    assert "evidence bundle" in proc.stderr
    assert (tmp_path / "index.html").read_text() == "NEEDLE evidence"


def test_cli_fix_verdict_survives_claim_deleted_mid_fix(tmp_path):
    # A command check deleting its own claim used to crash cmd_fix
    # when it reloaded the claim for the history record, losing
    # the verdict (exit 2 instead of FAIL).
    (tmp_path / "note.txt").write_text("hello")
    claim_path = tmp_path / "claim.json"
    claim = _claim(tmp_path, [
        {"type": "command",
         "command": [sys.executable, "-c",
                     f"import os; os.unlink({str(claim_path)!r})"]},
        {"type": "file", "path": "note.txt", "contains": "NEEDLE"},
    ])
    env = {**os.environ, "PYTHONPATH": os.path.join(ROOT, "src")}
    proc = subprocess.run(
        [sys.executable, "-m", "showproof", "fix", claim],
        capture_output=True, text=True, timeout=120,
        cwd=str(tmp_path), env=env)
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert "After: FAIL" in proc.stdout
    assert "changed while fix was running" in proc.stdout


def test_bundle_outdir_existing_file_refused_up_front(tmp_path):
    # outdir naming the video itself used to crash with
    # FileExistsError after the fix, losing the whole report.
    (tmp_path / "clip.mp4").write_bytes(b"not a video")
    claim = _claim(tmp_path, _checks())
    with pytest.raises(ValueError, match="not a directory"):
        fix_claim(claim, outdir=str(tmp_path / "clip.mp4"))
    assert not (tmp_path / "clip.fixed.mp4").exists()


def test_reserve_fixed_path_skips_symlink_and_keeps_mode(tmp_path):
    clip = tmp_path / "clip.mp4"
    clip.write_bytes(b"x")
    os.chmod(clip, 0o640)
    victim = tmp_path / "victim.txt"
    victim.write_text("VICTIM")
    os.symlink(victim, tmp_path / "clip.fixed.mp4")
    first = fix_mod._reserve_fixed_path(str(clip))
    assert os.path.basename(first) == "clip.fixed-2.mp4"
    assert os.path.getsize(first) == 0
    assert stat.S_IMODE(os.stat(first).st_mode) == 0o640
    second = fix_mod._reserve_fixed_path(str(clip))
    assert os.path.basename(second) == "clip.fixed-3.mp4"
    assert victim.read_text() == "VICTIM"


@needs_ffmpeg
def test_symlink_planted_during_fix_cannot_redirect_output(tmp_path,
                                                            monkeypatch):
    # The output name was picked before scoring/encoding and only
    # created by ffmpeg -y minutes later: a symlink planted at
    # clip.fixed.mp4 in that window was written through.
    video = _quiet_video(tmp_path / "clip.mp4")
    original_sha = _sha(video)
    victim = tmp_path / "victim.txt"
    victim.write_text("VICTIM")
    claim = _claim(tmp_path, _checks())
    real_score = fix_mod._score
    planted = []

    def plant_then_score(path, burned, profile="speech",
                         audio_stream=None):
        if not planted:
            planted.append(True)
            os.symlink(victim, tmp_path / "clip.fixed.mp4")
        return real_score(path, burned, profile,
                          audio_stream=audio_stream)

    monkeypatch.setattr(fix_mod, "_score", plant_then_score)
    report = fix_claim(claim)
    assert victim.read_text() == "VICTIM"
    assert _sha(video) == original_sha
    assert report["fixes"][0]["ok"]
    assert os.path.basename(
        report["fixes"][0]["fixed_path"]) == "clip.fixed-2.mp4"
    assert report["after"]["verdict"] == "PASS"


@needs_ffmpeg
def test_hardlink_aliases_fixed_once_sha_pin_stays_on_original(tmp_path):
    video = _quiet_video(tmp_path / "clip.mp4")
    os.chmod(video, 0o640)
    os.link(video, tmp_path / "alias.mp4")
    claim = _claim(tmp_path, _checks("clip.mp4") + _checks("alias.mp4") + [
        {"type": "file", "path": "clip.mp4", "sha256": _sha(video)}])
    report = fix_claim(claim)
    assert len(report["fixes"]) == 1  # one file, one fix
    assert report["after"]["verdict"] == "PASS"
    fixed = report["fixes"][0]["fixed_path"]
    assert stat.S_IMODE(os.stat(fixed).st_mode) == 0o640
    payload = json.loads(open(report["fixed_claim_file"]).read())
    media_paths = {c["path"] for c in payload["checks"]
                   if c["type"] in ("video", "audio")}
    assert media_paths == {os.path.basename(fixed)}
    file_checks = [c for c in payload["checks"] if c["type"] == "file"]
    assert file_checks[0]["path"] == "clip.mp4"  # pin judges original
    assert any("still judge the original" in note
               for note in report.get("notes", []))


@needs_ffmpeg
def test_fixed_claim_relativizes_included_paths_and_keeps_schema(
        tmp_path):
    _quiet_video(tmp_path / "clip.mp4")
    suite_dir = tmp_path / "suite"
    suite_dir.mkdir()
    for name in ("shot.png", "base.png", "a.png", "b.png"):
        subprocess.run(
            ["ffmpeg", "-v", "error", "-y", "-f", "lavfi",
             "-i", "testsrc2=size=64x64:rate=1:duration=1",
             "-frames:v", "1",
             str(suite_dir / name)],
            check=True, capture_output=True, timeout=60)
    _claim(suite_dir, [
        {"type": "screenshot", "path": "shot.png",
         "baseline": "base.png", "max_mean_diff": 10},
        {"type": "diff", "before": "a.png", "after": "b.png",
         "max_mean_diff": 10},
    ], name="suite.json")
    claim = _claim(tmp_path, _checks() + [
        {"type": "command",
         "command": [sys.executable, "-c", "pass"],
         "env": {"SHOWPROOF_TEST_SECRET": "hunter2"}}],
        extra={"include": ["suite/suite.json"],
               "$schema": "https://example.invalid/schema.json"})
    os.chmod(claim, 0o600)
    report = fix_claim(claim)
    assert report["after"]["verdict"] == "PASS", report
    text = open(report["fixed_claim_file"]).read()
    # baseline/before/after used to leak absolute home paths.
    assert str(tmp_path) not in text
    payload = json.loads(text)
    assert payload["$schema"] == "https://example.invalid/schema.json"
    # Fixed claim carries env secrets: same permissions as the
    # original claim, and the report says it is sensitive.
    assert stat.S_IMODE(
        os.stat(report["fixed_claim_file"]).st_mode) == 0o600
    assert any("env values" in note for note in report.get("notes", []))


@needs_ffmpeg
def test_claim_edited_mid_fix_is_flagged_not_silently_passed(
        tmp_path, monkeypatch):
    _quiet_video(tmp_path / "clip.mp4")
    claim = _claim(tmp_path, _checks())
    real_score = fix_mod._score
    calls = []

    def weaken_then_score(path, burned, profile="speech",
                          audio_stream=None):
        calls.append(True)
        if len(calls) == 2:  # during the fix, after score_before
            data = json.loads(open(claim).read())
            data["checks"][1]["min_lufs"] = -60
            open(claim, "w").write(json.dumps(data))
        return real_score(path, burned, profile,
                          audio_stream=audio_stream)

    monkeypatch.setattr(fix_mod, "_score", weaken_then_score)
    report = fix_claim(claim)
    assert report.get("claim_changed_during_fix") is True
    assert any("changed while fix was running" in note
               for note in report.get("notes", []))
    # The fixed claim keeps the bounds as loaded, never the edit.
    payload = json.loads(open(report["fixed_claim_file"]).read())
    audio = [c for c in payload["checks"] if c["type"] == "audio"][0]
    assert audio["min_lufs"] == -16


@needs_ffmpeg
def test_engine_success_without_output_is_not_fixed(tmp_path,
                                                     monkeypatch):
    _quiet_video(tmp_path / "clip.mp4")
    claim = _claim(tmp_path, _checks())
    monkeypatch.setattr(fix_mod, "_score", lambda *a, **k: None)
    monkeypatch.setattr(fix_mod, "_fix_video_import",
                        lambda *a, **k: {})
    report = fix_claim(claim)
    assert report["fixes"][0]["ok"] is False
    assert "no usable output" in report["fixes"][0]["error"]
    assert report["changed"] is False
    assert report["fixed_claim_file"] is None
    assert report["after"]["verdict"] == "FAIL"
    assert not (tmp_path / "clip.fixed.mp4").exists()  # placeholder gone


@needs_ffmpeg
def test_fixed_claim_write_failure_reports_instead_of_crashing(
        tmp_path, monkeypatch):
    video = _quiet_video(tmp_path / "clip.mp4")
    original_sha = _sha(video)
    claim = _claim(tmp_path, _checks())
    claim_bytes = open(claim, "rb").read()
    real_open = os.open

    def deny_fixed_claim(path, flags, mode=0o777, **kwargs):
        if ".fixed.json" in str(path) and flags & os.O_EXCL:
            raise PermissionError(13, "Permission denied")
        return real_open(path, flags, mode, **kwargs)

    monkeypatch.setattr(os, "open", deny_fixed_claim)
    report = fix_claim(claim)
    assert report["fixed_claim_file"] is None
    assert report["changed"] is True  # fixed media was written
    # No re-proof happened, so after is FAIL, never before/PASS.
    assert report["after"]["verdict"] == "FAIL"
    assert "could not be written" in report["note"]
    assert (tmp_path / "clip.fixed.mp4").exists()
    assert _sha(video) == original_sha
    assert open(claim, "rb").read() == claim_bytes


@needs_ffmpeg
def test_bundle_write_failure_keeps_reproof_verdict(tmp_path,
                                                     monkeypatch):
    _quiet_video(tmp_path / "clip.mp4")
    claim = _claim(tmp_path, _checks())
    from showproof import report as report_mod

    def no_space(*args, **kwargs):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(report_mod, "write_bundle", no_space)
    report = fix_claim(claim, outdir=str(tmp_path / "bundle"))
    assert report["after"]["verdict"] == "PASS"
    assert "evidence_bundle" not in report
    assert "No space left" in report["bundle_error"]
    assert any("bundle could not be written" in note
               for note in report.get("notes", []))
