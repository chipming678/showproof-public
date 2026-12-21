"""Loop-174: fix round 6 (help honesty, strength gate, stale
evidence, still-FAIL listing, external-engine notes).

Defects proven before the fix:
- `fix --help` said "already-PASS claims are a no-op" while
  README/FAQ/skill/MCP and fix.py cut uncaught dead air on PASS.
- `fix` had no --min-strength (check/verify-dir/lint/badge all
  did): a gate-failing claim fixed to PASS exited 0, and the
  flag itself was a usage error. MCP showproof_fix likewise.
- Terminal still-FAIL printed "remaining failures are listed
  above" without listing the after-check failures anywhere.
- A check failing only on stale evidence was "repaired" by a
  full re-encode that merely refreshed the mtime into a PASS.
- External slopgone routes dropped claimed pins silently: the
  CLI engine got no note for true-peak/sample-rate/channels,
  and the import engine's option-dropping tiers were invisible.
- Ctrl-C mid-encode left the reserved/partial .fixed file in
  place looking like a finished repair (same for a half-written
  fixed claim).

Probed sound, pinned: non-video FAIL + uncaught dead air cuts
the air and still FAILs honestly on the non-video check; a
--bundle path colliding with the fixed-claim candidate keeps
the re-proof verdict and reports bundle_error.
"""
import json
import os
import shutil
import subprocess
import sys
import time

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

from showproof import fix as fix_mod  # noqa: E402
from showproof.fix import fix_claim, format_fix_report  # noqa: E402

pytestmark = pytest.mark.skipif(
    not shutil.which("ffmpeg") or not shutil.which("ffprobe"),
    reason="ffmpeg/ffprobe required")


def _make(path, af="volume=0.5", duration=3):
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y",
         "-f", "lavfi", "-i",
         f"testsrc2=size=270x480:rate=24:duration={duration}",
         "-f", "lavfi", "-i", f"sine=frequency=440:duration={duration}",
         "-af", af, "-c:v", "libx264", "-preset", "ultrafast",
         "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(path)],
        check=True, capture_output=True, text=True, timeout=180)
    return str(path)


@pytest.fixture(scope="module")
def media(tmp_path_factory):
    d = tmp_path_factory.mktemp("loop174")
    return {
        "tone": _make(d / "tone.mp4"),
        "quiet": _make(d / "quiet.mp4", af="volume=0.02"),
        "dead": _make(
            d / "dead.mp4",
            af="volume='if(between(t,2,5),0,0.5)':eval=frame",
            duration=7),
    }


def _setup(tmp_path, media, kind, checks, name="claim.json"):
    shutil.copy(media[kind], tmp_path / "clip.mp4")
    path = tmp_path / name
    path.write_text(json.dumps({"task": "t", "checks": checks}))
    return str(path)


PIN = {"type": "video", "path": "clip.mp4", "width": 270,
       "height": 480}
LOUD = {"type": "audio", "path": "clip.mp4", "min_lufs": -16,
        "max_lufs": -12}


def test_fix_help_matches_dead_air_on_pass_behaviour():
    from showproof.cli import build_parser
    parser = build_parser()
    sub = parser._subparsers._group_actions[0].choices["fix"]
    text = " ".join(sub.format_help().split())
    top = " ".join(parser.format_help().split())
    assert "no-op unless a claimed video carries dead air" in top
    assert "no-op unless uncaught dead air is cut" in text
    assert "--min-strength" in text


def test_fix_min_strength_gate_fails_passing_claim(tmp_path, media):
    claim = _setup(tmp_path, media, "tone", [PIN])
    report = fix_claim(claim, min_strength=100)
    assert report["changed"] is False
    assert report["before"]["verdict"] == "FAIL"
    assert report["after"]["verdict"] == "FAIL"
    assert report["after"]["passed"] == report["after"]["total"]
    assert report["strength_gate"]["passed"] is False
    assert "fix repairs media, not claim strength" in report["note"]
    assert not (tmp_path / "clip.fixed.mp4").exists()
    text = format_fix_report(report)
    assert "Strength gate: FAIL" in text
    assert "too weak for the gate" in text
    # Gate at 0 is a real gate that passes; no gate unchanged.
    assert fix_claim(claim, min_strength=0)["after"]["verdict"] \
        == "PASS"


def test_fix_min_strength_cli_exit_and_bundle(tmp_path, media):
    from showproof.cli import main
    claim = _setup(tmp_path, media, "quiet", [LOUD])
    bundle = tmp_path / "evidence"
    rc = main(["fix", claim, "--min-strength", "100",
               "--bundle", str(bundle), "--no-history"])
    # Media repaired and checks pass, gate still FAILs the run.
    assert rc == 1
    assert (tmp_path / "clip.fixed.mp4").is_file()
    receipt = json.loads((bundle / "receipt.json").read_text())
    assert receipt["strength_gate"]["min_strength"] == 100
    assert receipt["strength_gate"]["passed"] is False
    assert receipt["verdict"] == "FAIL"


def test_fix_bad_min_strength_rejected_before_checks(tmp_path):
    marker = tmp_path / "ran.txt"
    claim = tmp_path / "claim.json"
    claim.write_text(json.dumps({"task": "t", "checks": [
        {"type": "command",
         "command": f"touch {marker}"}]}))
    with pytest.raises(ValueError):
        fix_claim(str(claim), min_strength=101)
    assert not marker.exists()


def test_fix_stale_only_evidence_not_laundered(tmp_path, media):
    claim = _setup(tmp_path, media, "tone",
                   [dict(PIN, max_age_seconds=3600)])
    old = time.time() - 86400
    os.utime(tmp_path / "clip.mp4", (old, old))
    report = fix_claim(claim)
    assert report["changed"] is False
    assert report["after"]["verdict"] == "FAIL"
    assert not (tmp_path / "clip.fixed.mp4").exists()
    assert any("stale/future-dated" in u["reason"]
               for u in report["unfixable"])
    assert "stale evidence" in format_fix_report(report)


def test_fix_stale_plus_measurable_notes_freshness(tmp_path, media):
    claim = _setup(tmp_path, media, "quiet",
                   [dict(LOUD, max_age_seconds=3600)])
    old = time.time() - 86400
    os.utime(tmp_path / "clip.mp4", (old, old))
    report = fix_claim(claim)
    assert report["after"]["verdict"] == "PASS", report
    assert any("fresh only because fix just wrote it" in n
               for n in report.get("notes", []))


def test_fix_terminal_lists_still_failing_checks(tmp_path, media):
    claim = _setup(tmp_path, media, "tone",
                   [{"type": "audio", "path": "clip.mp4",
                     "min_lufs": -2, "max_lufs": -1}])
    report = fix_claim(claim)
    assert report["after"]["verdict"] == "FAIL"
    text = format_fix_report(report)
    assert "[STILL FAILING]" in text
    assert "too quiet" in text


def test_fix_external_cli_notes_unapplied_pins(tmp_path, media,
                                               monkeypatch):
    fake = tmp_path / "slopgone"
    fake.write_text(
        "#!/bin/sh\n"
        "out=''; prev=''\n"
        "for a in \"$@\"; do [ \"$prev\" = '-o' ] && out=\"$a\"; "
        "prev=\"$a\"; done\n"
        "cp \"$2\" \"$out\"\n"
        "echo '{}'\n")
    fake.chmod(0o755)
    monkeypatch.setattr(fix_mod, "_find_slopgone",
                        lambda: ("cli", str(fake)))
    claim = _setup(tmp_path, media, "quiet", [
        dict(LOUD, sample_rate=22050, channels=1,
             max_true_peak_db=-3)])
    report = fix_claim(claim)
    notes = " ".join(report["fixes"][0]["notes"])
    assert "no true-peak flag" in notes
    assert "no sample-rate flag" in notes
    assert "no channels flag" in notes


def test_fix_external_import_dropped_options_reported(
        tmp_path, media, monkeypatch):
    import types

    class OldOptions:
        def __init__(self, reframe=None, cut_silence=True,
                     target_lufs=-14.0):
            pass

    def old_fix(analysis, output, opts, cues=None):
        shutil.copy(analysis, output)
        return {}

    for name in ("slopgone", "slopgone.analyze", "slopgone.captions",
                 "slopgone.cli", "slopgone.fix", "slopgone.probe"):
        monkeypatch.setitem(sys.modules, name, types.ModuleType(name))
    sys.modules["slopgone.analyze"].analyze = lambda info: info
    sys.modules["slopgone.captions"].cues_to_words = lambda c: c
    sys.modules["slopgone.captions"].load_captions = lambda p: []
    sys.modules["slopgone.cli"]._words_to_cues = lambda w: w
    sys.modules["slopgone.probe"].probe = lambda path: path
    sys.modules["slopgone.fix"].FixOptions = OldOptions
    sys.modules["slopgone.fix"].fix = old_fix
    out = tmp_path / "out.mp4"
    detail = fix_mod._fix_video_import(
        media["tone"], str(out), "none", "none", None,
        target_tp=-3.0, sample_rate=22050, channels=1)
    assert set(detail["_dropped_options"]) == {
        "channels", "sample_rate", "loudnorm_track", "target_tp"}


def test_fix_interrupt_removes_partial_output(tmp_path, monkeypatch):
    clip = tmp_path / "clip.mp4"
    clip.write_bytes(b"not really a video")

    def boom(path, output, *a, **kw):
        with open(output, "wb") as fh:
            fh.write(b"partial encode")
        raise KeyboardInterrupt

    monkeypatch.setattr(fix_mod, "_fix_video_import", boom)
    monkeypatch.setattr(fix_mod, "_score", lambda *a, **kw: None)
    with pytest.raises(KeyboardInterrupt):
        fix_mod._fix_one(str(clip), [PIN], ("vendored", None))
    assert not (tmp_path / "clip.fixed.mp4").exists()


def test_mcp_fix_min_strength_schema_and_gate(tmp_path, media):
    from showproof import mcp
    tool = next(t for t in mcp.TOOLS if t["name"] == "showproof_fix")
    assert "min_strength" in tool["inputSchema"]["properties"]
    claim = _setup(tmp_path, media, "tone", [PIN])
    payload = mcp._engine_fix({"claim_path": claim,
                               "min_strength": 100})
    assert payload["verdict"] == "FAIL"
    assert payload["strength_gate"]["passed"] is False


def test_fix_nonvideo_fail_plus_dead_air_still_honest(tmp_path, media):
    (tmp_path / "note.txt").write_text("hello")
    claim = _setup(tmp_path, media, "dead", [
        PIN, {"type": "text", "path": "note.txt",
              "contains": "goodbye"}])
    report = fix_claim(claim)
    assert report["changed"] is True  # dead air cut
    assert report["after"]["verdict"] == "FAIL"  # text still fails
    assert "dead air" in " ".join(report.get("notes", []))


def test_fix_bundle_colliding_with_fixed_claim_keeps_verdict(
        tmp_path, media):
    claim = _setup(tmp_path, media, "quiet", [LOUD])
    report = fix_claim(claim,
                       outdir=str(tmp_path / "claim.fixed.json"))
    assert report["after"]["verdict"] == "PASS"
    assert report.get("bundle_error")
    assert (tmp_path / "claim.fixed.json").is_file()
