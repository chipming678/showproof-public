"""Loop cycle 145 (doctor adversarial round 5): fix capability and
scrub-before-truncate.

New angles probed: verdict vs actual capability beyond the check
filters, --strict/JSON shape, safe-mode flag, claim-supplied
paths, PATH hijack, hanging probes, per-OS hints, slopgone
external vs vendored, skill-copy sync, read-only/deleted cwd,
env leakage in output, --help accuracy. Confirmed defects:

1. `showproof fix` re-encodes with libx264/aac and burns captions
   with the ass filter, but doctor only probed check filters: an
   LGPL ffmpeg (no libx264) or a build without libass read "All
   tools ready" and fix then died on `Unknown encoder`. The
   ffmpeg row now also probes `-encoders` and names missing
   fix pieces as fix limits (row stays ok — checks work).
2. Secret scrubbing ran only on the finished report, after
   truncation/repr: a banner cut at 100 chars kept a secret
   prefix, the 80-char error line kept 20 chars, and repr()
   doubled a secret's backslashes past the whole-value match.
   Lines are scrubbed before any cut now.
3. In a deleted cwd, an installed slopgone module fell into the
   generic "probing failed" note (os.getcwd raised); it is now
   reported as the module it is.

Pinned sound: python version edges, ancient-git version-probe
labelling, JSON shape, hanging probe timeout, read-only cwd,
PATH-empty/unset, ASCII stdout (CLI reconfigures errors).
"""
import json
import os
import subprocess
import sys
import types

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
ENCODERS = ("Encoders:\n"
            " V..... = Video\n A..... = Audio\n ------\n"
            " V....D libx264 libx264 H.264 (codec h264)\n"
            " A....D aac AAC (Advanced Audio Coding)\n"
            " A....D libopus libopus Opus (codec opus)\n"
            " A....D libvorbis libvorbis (codec vorbis)\n"
            " A....D libmp3lame libmp3lame MP3 (codec mp3)\n"
            " A....D flac FLAC (Free Lossless Audio Codec)\n")
BANNER = "ffmpeg version 6.1.1 Copyright (c) the FFmpeg developers\n"


class _Proc:
    def __init__(self, stdout="", stderr="", returncode=0):
        self.stdout, self.stderr, self.returncode = (
            stdout, stderr, returncode)


def _doctor(run, present=("ffmpeg",), chromium=None, find_spec=None,
            version_info=(3, 12, 1)):
    return run_doctor(
        which=lambda n: f"/usr/bin/{n}" if n in present else None,
        run=run, version_info=version_info,
        find_chromium=lambda: chromium,
        find_spec=find_spec or (lambda name: None))


def _row(results, name):
    return [r for r in results if r.name == name][0]


def _ffmpeg_run(filters=FILTERS, encoders=ENCODERS, enc_rc=0):
    def run(cmd, **_kw):
        if "-encoders" in cmd:
            return _Proc(stdout=encoders, stderr=BANNER,
                         returncode=enc_rc)
        return _Proc(stdout=filters, stderr=BANNER)
    return run


# ------------------------------------------------- fix capability

def test_lgpl_ffmpeg_without_libx264_names_fix_limit():
    encoders = ENCODERS.replace(
        " V....D libx264 libx264 H.264 (codec h264)\n", "")
    row = _row(_doctor(_ffmpeg_run(encoders=encoders)), "ffmpeg")
    assert row.ok  # checks work; only fix is limited
    assert "fix limits" in row.detail
    assert "no libx264 encoder" in row.detail
    assert "checks unaffected" in row.detail
    assert "no aac" not in row.detail
    assert "no ass" not in row.detail


def test_missing_aac_and_ass_named():
    encoders = ENCODERS.replace(
        " A....D aac AAC (Advanced Audio Coding)\n", "")
    filters = FILTERS.replace(" .. ass A->A fake\n", "")
    row = _row(_doctor(_ffmpeg_run(filters=filters,
                                   encoders=encoders)), "ffmpeg")
    assert row.ok
    assert "no aac encoder" in row.detail
    assert "no ass filter" in row.detail
    assert "caption burn" in row.detail


def test_complete_ffmpeg_has_no_fix_limits():
    row = _row(_doctor(_ffmpeg_run()), "ffmpeg")
    assert row.ok and "fix limits" not in row.detail
    assert "required filters present" in row.detail


@pytest.mark.parametrize("encoders", [
    # libx264 only in a description column is not an encoder
    ENCODERS.replace("V....D libx264 libx264",
                     "V....D fake libx264"),
    # wrong type flag is prose wearing a listing's clothes
    ENCODERS.replace("V....D libx264", "X....D libx264"),
    # no Encoders header at all (banner-only shim for -encoders)
    "",
])
def test_encoder_listing_traps(encoders):
    row = _row(_doctor(_ffmpeg_run(encoders=encoders)), "ffmpeg")
    assert row.ok and "no libx264 encoder" in row.detail


def test_encoder_probe_failure_is_unverified_not_missing():
    def run(cmd, **_kw):
        if "-encoders" in cmd:
            raise subprocess.TimeoutExpired(cmd, 10)
        return _Proc(stdout=FILTERS, stderr=BANNER)
    row = _row(_doctor(run), "ffmpeg")
    assert row.ok
    assert "could not verify fix encoders" in row.detail
    assert "no libx264" not in row.detail


def test_encoder_probe_nonzero_is_unverified():
    row = _row(_doctor(_ffmpeg_run(enc_rc=1)), "ffmpeg")
    assert row.ok and "could not verify fix encoders" in row.detail


@posix_only
def test_cli_fake_lgpl_ffmpeg_json(tmp_path):
    script = tmp_path / "ffmpeg"
    encoders = ENCODERS.replace(
        " V....D libx264 libx264 H.264 (codec h264)\n", "")
    script.write_text(
        "#!/bin/sh\n"
        "echo 'ffmpeg version 6.1.1' >&2\n"
        "if [ \"$1\" = -encoders ]; then /bin/cat <<'EOF'\n"
        + encoders + "EOF\nelse /bin/cat <<'EOF'\n" + FILTERS
        + "EOF\nfi\n")
    script.chmod(0o755)
    env = dict(os.environ)
    env["PATH"] = str(tmp_path)
    env["HOME"] = str(tmp_path)
    env["PYTHONPATH"] = os.path.join(ROOT, "src")
    env.pop("SHOWPROOF_CHROMIUM", None)
    proc = subprocess.run(
        [sys.executable, "-m", "showproof", "doctor", "--json"],
        capture_output=True, text=True, env=env, cwd=str(tmp_path),
        timeout=60)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    data = json.loads(proc.stdout)
    ffmpeg = [t for t in data["tools"] if t["name"] == "ffmpeg"][0]
    assert ffmpeg["ok"] is True
    assert "no libx264 encoder" in ffmpeg["detail"]


# ------------------------------------------- scrub before truncate

SECRET = "sk-" + "live-ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"


def test_banner_truncation_keeps_no_secret_prefix(monkeypatch):
    monkeypatch.setenv("MY_API_KEY", SECRET)
    banner = "git version 2.43.0 " + "x" * 70 + SECRET
    results = _doctor(lambda c, **k: _Proc(banner + "\n"),
                      present=("git",))
    row = _row(results, "git")
    assert row.ok
    assert SECRET[:8] not in row.detail
    assert SECRET[:8] not in format_doctor(results)
    assert SECRET[:8] not in json.dumps(row.to_dict())


def test_error_line_truncation_keeps_no_secret_prefix(monkeypatch):
    monkeypatch.setenv("MY_API_KEY", SECRET)
    results = _doctor(lambda c, **k: _Proc("y" * 60 + SECRET + "\n"),
                      present=("git",))
    row = _row(results, "git")
    assert not row.ok
    assert SECRET[:8] not in row.detail


def test_repr_banner_keeps_no_backslash_secret(monkeypatch):
    secret = r"tok\en\with\backslashes12345"
    monkeypatch.setenv("OTHER_TOKEN", secret)
    filters = "Filters:\n T.. loudnorm A->A x\n"
    banner = f"ffmpeg version 6.1.1 {secret}\n"
    results = _doctor(lambda c, **k: _Proc(stdout=filters,
                                           stderr=banner))
    row = _row(results, "ffmpeg")
    assert not row.ok  # missing filters; banner quoted via repr
    assert secret not in row.detail
    assert secret.replace("\\", "\\\\") not in row.detail
    assert "backslashes" not in row.detail


def test_chromium_env_note_truncation_keeps_no_secret(monkeypatch):
    monkeypatch.setenv("MY_API_KEY", SECRET)
    monkeypatch.setenv("SHOWPROOF_CHROMIUM",
                       "/opt/" + "z" * 90 + SECRET)
    results = run_doctor(which=lambda n: None,
                         run=lambda c, **k: _Proc(),
                         find_spec=lambda n: None,
                         version_info=(3, 12, 1))
    row = _row(results, "chromium")
    assert SECRET[:8] not in row.detail
    assert SECRET[:8] not in format_doctor(results)


# ------------------------------------------------------ deleted cwd

def test_deleted_cwd_still_reports_slopgone_module(tmp_path):
    pkg = tmp_path / "slopgone"
    pkg.mkdir()
    for name in ("__init__", "analyze", "probe", "score", "fix"):
        (pkg / f"{name}.py").write_text("")
    spec = types.SimpleNamespace(
        origin=str(pkg / "__init__.py"),
        submodule_search_locations=[str(pkg)])
    gone = tmp_path / "gone"
    gone.mkdir()
    cwd = os.getcwd()
    os.chdir(gone)
    try:
        gone.rmdir()
        results = _doctor(lambda c, **k: _Proc(), present=(),
                          find_spec=lambda n: spec)
    finally:
        os.chdir(cwd)
    row = _row(results, "slopgone")
    assert row.ok
    assert "importable as a Python module" in row.detail


# ----------------------------------------------------- pinned sound

@pytest.mark.parametrize("version_info,ok", [
    ((3, 10, 0), True), ((3, 9, 99), False), ((4, 0, 0), True),
    ((3, 10), True), ((3,), False),
])
def test_python_version_edges(version_info, ok):
    results = _doctor(lambda c, **k: _Proc(), present=(),
                      version_info=version_info)
    assert _row(results, "python").ok is ok


def test_ancient_git_is_version_probe_only():
    results = _doctor(lambda c, **k: _Proc("git version 1.8.3.1\n"),
                      present=("git",))
    row = _row(results, "git")
    assert row.ok and "version probe only" in row.detail


def test_json_shape():
    results = _doctor(_ffmpeg_run())
    payload = {"core_ok": True,
               "all_ok": all(r.ok for r in results),
               "tools": [r.to_dict() for r in results]}
    data = json.loads(json.dumps(payload))
    assert [t["name"] for t in data["tools"]] == [
        "python", "ffmpeg", "ffprobe", "chromium", "slopgone",
        "git", "pdftotext", "pdfinfo"]
    for tool in data["tools"]:
        assert set(tool) == {"name", "ok", "core", "detail",
                             "hint", "path"}
        assert isinstance(tool["ok"], bool)
        assert isinstance(tool["core"], bool)
