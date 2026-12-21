"""Loop cycle 194 (doctor adversarial round 6): fix-capability
matrix vs actual fix requirements, degraded summary, PATH
shadowing, light-import path.

Confirmed defects:

1. The ffmpeg row probed only libx264/aac/ass as fix limits, but
   the audio-only repair path (fix._fix_audio_only) names
   libopus/libvorbis for .ogg/.opus sources and flac for .flac,
   and an .mp3 repair sets no codec so ffmpeg's default mp3
   encoder (libmp3lame/libshine; there is no native mp3 encoder)
   must exist. A build without those external-lib encoders read
   "All tools ready" and the first opus/mp3/flac fix died on
   `Unknown encoder`. All are now named as fix limits (row stays
   ok — checks work); native opus/vorbis encoders do not satisfy
   the explicit libopus/libvorbis names, libshine does satisfy
   the mp3 default.
2. With fix limits as the only degradation the summary still
   said an unqualified "All tools ready." — the line a skimming
   reader acts on. It now qualifies checks-ready vs fix limits
   (and the could-not-verify-encoders case).

Probed sound, pinned: a broken symlink / non-executable earlier
in PATH does not shadow a working tool later (checks resolve
the same way), while an executable-but-broken tool earlier in
PATH is reported broken rather than silently skipped for the
working copy behind it (checks would run the broken one too);
doctor stays on the light-import path (no mcp/checks/cli
modules — MCP has no doctor row and makes no readiness claim);
fix-limit JSON shape is the stable row shape.
"""
import json
import os
import subprocess
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.doctor import format_doctor, run_doctor  # noqa: E402

ROOT = os.path.join(os.path.dirname(__file__), "..")
posix_only = pytest.mark.skipif(os.name != "posix",
                                reason="fake shell scripts need POSIX")

FILTERS = ("Filters:\n" + "".join(
    f" .. {name} A->A fake\n" for name in (
        "loudnorm", "afftfilt", "astats", "volumedetect",
        "silencedetect", "blackdetect", "freezedetect",
        "signalstats", "scdet", "ass")))
ENCODER_LINES = {
    "libx264": " V....D libx264 libx264 H.264 (codec h264)\n",
    "aac": " A....D aac AAC (Advanced Audio Coding)\n",
    "libopus": " A....D libopus libopus Opus (codec opus)\n",
    "libvorbis": " A....D libvorbis libvorbis (codec vorbis)\n",
    "libmp3lame": " A....D libmp3lame libmp3lame MP3 (codec mp3)\n",
    "flac": " A....D flac FLAC (Free Lossless Audio Codec)\n",
}
ENCODERS = ("Encoders:\n V..... = Video\n A..... = Audio\n ------\n"
            + "".join(ENCODER_LINES.values()))
BANNER = "ffmpeg version 6.1.1 Copyright (c) the FFmpeg developers\n"


class _Proc:
    def __init__(self, stdout="", stderr="", returncode=0):
        self.stdout, self.stderr, self.returncode = (
            stdout, stderr, returncode)


def _doctor(run, present=("ffmpeg",), chromium=None):
    return run_doctor(
        which=lambda n: f"/usr/bin/{n}" if n in present else None,
        run=run, version_info=(3, 12, 1),
        find_chromium=lambda: chromium,
        find_spec=lambda name: None)


def _row(results, name):
    return [r for r in results if r.name == name][0]


def _ffmpeg_run(encoders=ENCODERS, enc_exc=None):
    def run(cmd, **_kw):
        if "-encoders" in cmd:
            if enc_exc is not None:
                raise enc_exc
            return _Proc(stdout=encoders, stderr=BANNER)
        return _Proc(stdout=FILTERS, stderr=BANNER)
    return run


# ------------------------------------------------- fix encoders

@pytest.mark.parametrize("name,purpose", [
    ("libopus", "opus audio (.ogg/.opus)"),
    ("libvorbis", "vorbis audio (.ogg)"),
    ("libmp3lame", "mp3 audio"),
    ("flac", "flac audio"),
])
def test_missing_audio_fix_encoder_named(name, purpose):
    encoders = ENCODERS.replace(ENCODER_LINES[name], "")
    row = _row(_doctor(_ffmpeg_run(encoders)), "ffmpeg")
    assert row.ok  # checks work; only that repair is limited
    assert f"no {name} encoder" in row.detail
    assert f"showproof fix {purpose} repairs will fail" in row.detail
    assert "checks unaffected" in row.detail
    for other in ENCODER_LINES:
        if other != name:
            assert f"no {other} encoder" not in row.detail


def test_all_audio_fix_encoders_missing_all_named():
    encoders = ("Encoders:\n" + ENCODER_LINES["libx264"]
                + ENCODER_LINES["aac"])
    row = _row(_doctor(_ffmpeg_run(encoders)), "ffmpeg")
    assert row.ok and "fix limits:" in row.detail
    for name in ("libopus", "libvorbis", "libmp3lame", "flac"):
        assert f"no {name} encoder" in row.detail
    assert "no libx264" not in row.detail
    assert "no aac" not in row.detail


def test_native_opus_vorbis_do_not_satisfy_lib_names():
    # fix names libopus/libvorbis explicitly; the native encoders
    # being present does not make those repairs work.
    encoders = (ENCODERS
                .replace(ENCODER_LINES["libopus"],
                         " A....D opus Opus (codec opus)\n")
                .replace(ENCODER_LINES["libvorbis"],
                         " A..X.D vorbis Vorbis (codec vorbis)\n"))
    row = _row(_doctor(_ffmpeg_run(encoders)), "ffmpeg")
    assert "no libopus encoder" in row.detail
    assert "no libvorbis encoder" in row.detail


def test_libshine_satisfies_mp3_default():
    encoders = ENCODERS.replace(
        ENCODER_LINES["libmp3lame"],
        " A....D libshine libshine MP3 (codec mp3)\n")
    row = _row(_doctor(_ffmpeg_run(encoders)), "ffmpeg")
    assert row.ok and "fix limits" not in row.detail


def test_complete_encoder_set_has_no_fix_limits():
    row = _row(_doctor(_ffmpeg_run()), "ffmpeg")
    assert row.ok and "fix limits" not in row.detail


def test_encoder_probe_failure_unverified_for_new_encoders_too():
    run = _ffmpeg_run(enc_exc=subprocess.TimeoutExpired("ffmpeg", 10))
    row = _row(_doctor(run), "ffmpeg")
    assert row.ok
    assert "could not verify fix encoders" in row.detail
    for name in ENCODER_LINES:
        assert f"no {name} encoder" not in row.detail


def test_confirmed_limit_plus_unverified_encoders_both_named():
    filters = FILTERS.replace(" .. ass A->A fake\n", "")

    def run(cmd, **_kw):
        if "-encoders" in cmd:
            raise subprocess.TimeoutExpired(cmd, 10)
        return _Proc(stdout=filters, stderr=BANNER)
    row = _row(_doctor(run), "ffmpeg")
    assert "fix limits:" in row.detail
    assert "no ass filter" in row.detail
    assert "could not verify fix encoders" in row.detail


def test_fix_limit_row_json_shape_is_stable():
    encoders = ENCODERS.replace(ENCODER_LINES["libopus"], "")
    row = _row(_doctor(_ffmpeg_run(encoders)), "ffmpeg")
    data = row.to_dict()
    assert set(data) == {"name", "ok", "core", "detail", "hint",
                         "path"}
    assert data["ok"] is True and data["core"] is False
    assert data["hint"] is None
    assert "no libopus encoder" in data["detail"]
    json.dumps(data)  # serialisable as-is


# ------------------------------------------- degraded summary

def _all_present_run(encoders=ENCODERS):
    banners = {
        "ffprobe": ("ffprobe version 6.1.1\n",
                    "Formats:\n D mov x\n D matroska x\n D mp3 x\n"
                    " D wav x\n D image2 x\n"),
        "git": ("git version 2.43.0\n", ""),
        "pdftotext": ("pdftotext version 24.02.0\n", ""),
        "pdfinfo": ("pdfinfo version 24.02.0\n", ""),
        "chromium": ("Chromium 131.0.6778.85\n", ""),
    }

    def run(cmd, **_kw):
        name = os.path.basename(cmd[0])
        if name == "ffmpeg":
            if "-encoders" in cmd:
                return _Proc(stdout=encoders, stderr=BANNER)
            return _Proc(stdout=FILTERS, stderr=BANNER)
        banner, listing = banners[name]
        return _Proc(stdout=listing, stderr=banner)
    return run


def _all_present(encoders=ENCODERS):
    return _doctor(
        _all_present_run(encoders),
        present=("ffmpeg", "ffprobe", "git", "pdftotext",
                 "pdfinfo"),
        chromium="/usr/bin/chromium")


def test_summary_qualifies_fix_limits():
    encoders = ENCODERS.replace(ENCODER_LINES["libmp3lame"], "")
    results = _all_present(encoders)
    assert all(r.ok for r in results)  # degraded, not broken
    text = format_doctor(results)
    assert "All tools ready." not in text
    assert "All tools ready for checks, with fix limits" in text


def test_summary_unqualified_when_nothing_limited():
    text = format_doctor(_all_present())
    assert text.rstrip().endswith("All tools ready.")


def test_summary_qualifies_unverified_fix_encoders():
    def run(cmd, **_kw):
        if "-encoders" in cmd:
            raise subprocess.TimeoutExpired(cmd, 10)
        return _all_present_run()(cmd, **_kw)
    results = _doctor(
        run, present=("ffmpeg", "ffprobe", "git", "pdftotext",
                      "pdfinfo"),
        chromium="/usr/bin/chromium")
    assert all(r.ok for r in results)
    text = format_doctor(results)
    assert "All tools ready." not in text
    assert "fix encoders could not be verified" in text


# ---------------------------------------------- PATH shadowing

def _script(directory, name, body):
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / name
    path.write_text(body)
    path.chmod(0o755)
    return path


@posix_only
def test_broken_symlink_earlier_does_not_shadow_real_tool(
        tmp_path, monkeypatch):
    early, late = tmp_path / "early", tmp_path / "late"
    early.mkdir()
    os.symlink(tmp_path / "gone", early / "git")
    _script(late, "git", "#!/bin/sh\necho 'git version 2.43.0'\n")
    monkeypatch.setenv("PATH", f"{early}:{late}")
    results = run_doctor(version_info=(3, 12, 1),
                         find_chromium=lambda: None,
                         find_spec=lambda name: None)
    git = _row(results, "git")
    assert git.ok and git.path == str(late / "git")


@posix_only
def test_broken_executable_earlier_shadows_working_later(
        tmp_path, monkeypatch):
    # Checks resolve the first executable too, so doctor must
    # report the broken one, not quietly use the working copy.
    early, late = tmp_path / "early", tmp_path / "late"
    _script(early, "git", "#!/bin/sh\necho nope >&2\nexit 1\n")
    _script(late, "git", "#!/bin/sh\necho 'git version 2.43.0'\n")
    monkeypatch.setenv("PATH", f"{early}:{late}")
    results = run_doctor(version_info=(3, 12, 1),
                         find_chromium=lambda: None,
                         find_spec=lambda name: None)
    git = _row(results, "git")
    assert not git.ok and "broken" in git.detail
    assert str(early / "git") in git.detail
    assert "remove/fix the broken git earlier in PATH" in git.hint


# --------------------------------------------- light-import path

def test_doctor_does_not_import_mcp_checks_or_cli(tmp_path):
    # Doctor is a light-import path; MCP has no doctor row and
    # makes no readiness claim, so it must not pay (or break on)
    # the MCP/check-engine imports.
    code = (
        "import sys\n"
        "from showproof.doctor import run_doctor\n"
        "run_doctor(which=lambda n: None, run=lambda c, **k: None,\n"
        "           version_info=(3, 12, 1),\n"
        "           find_chromium=lambda: None,\n"
        "           find_spec=lambda n: None)\n"
        "bad = [m for m in ('showproof.mcp', 'showproof.checks',\n"
        "                   'showproof.cli') if m in sys.modules]\n"
        "print('BAD:' + ','.join(bad) if bad else 'LIGHT')\n")
    env = dict(os.environ)
    env["PYTHONPATH"] = os.path.join(ROOT, "src")
    proc = subprocess.run([sys.executable, "-c", code],
                          capture_output=True, text=True, env=env,
                          cwd=str(tmp_path), timeout=60)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert proc.stdout.strip() == "LIGHT"
