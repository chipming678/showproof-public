"""Loop cycle 38 (doctor audit round 2): banner grammar, Poppler
rows, misconfigured browser env, per-OS hints, exit codes.

Loop 8 proved stubs/shims/hangs/floods are broken. This round found
three remaining fake-OKs: (1) any line naming the tool with any digit
counted as a version banner, so an error message exiting 0 was
"ready"; (2) pdftotext/pdfinfo were not probed at all, so a broken
pdftotext (worse than missing: its PDF rejection is final) still got
"All tools ready"; (3) a SHOWPROOF_CHROMIUM pointing at nothing was
silently ignored.
"""
import json
import os
import subprocess
import sys
import time

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof import doctor as doctor_mod  # noqa: E402
from showproof.doctor import ToolStatus, format_doctor, run_doctor  # noqa: E402

ROOT = os.path.join(os.path.dirname(__file__), "..")
posix_only = pytest.mark.skipif(os.name != "posix",
                                reason="fake shell scripts need POSIX")


class _Proc:
    def __init__(self, stdout="", stderr="", returncode=0):
        self.stdout, self.stderr, self.returncode = stdout, stderr, returncode


def _doctor(run, present=("ffmpeg",), chromium=None, platform="linux"):
    return run_doctor(
        which=lambda n: f"/usr/bin/{n}" if n in present else None,
        run=run, version_info=(3, 12, 1),
        find_chromium=lambda: chromium,
        find_spec=lambda name: None, platform=platform)


def _row(results, name):
    return [r for r in results if r.name == name][0]


FILTERS = ("Filters:\n" + "".join(
    f" .. {name} A->A fake\n" for name in (
        "loudnorm", "afftfilt", "astats", "volumedetect",
        "silencedetect", "blackdetect", "freezedetect",
        "signalstats", "scdet")))
DEMUXERS = ("Formats:\n"
            " D mov,mp4 QuickTime\n D matroska,webm Matroska\n"
            " D mp3 MP3\n D wav WAV\n D image2 image2\n")


def _capability(cmd):
    if "-filters" in cmd:
        return FILTERS
    if "-demuxers" in cmd:
        return DEMUXERS
    return ""


def _script(directory, name, body):
    path = os.path.join(str(directory), name)
    with open(path, "w") as fh:
        fh.write(body)
    os.chmod(path, 0o755)
    return path


# ------------------------------------------- banner grammar (fake-OK)

@pytest.mark.parametrize("name,banner", [
    # Error prose naming the tool, with a digit, exiting 0: a wrapper
    # whose library vanished. Used to count as a version banner.
    ("ffmpeg", "ffmpeg: error loading libavcodec.so.60"),
    ("ffmpeg", "ffmpeg is not installed; try version 7 package"),
    ("ffmpeg", "this is not ffmpeg 1.2"),
    ("ffmpeg", "ffmpeg build 20240101"),
    ("ffmpeg", "ffmpeg version seven"),
    ("git", "git: 'x' is not a git command. See git --help 1"),
    ("pdftotext", "pdftotext: error loading libpoppler.so.99"),
])
def test_error_prose_is_not_a_version_banner(name, banner):
    row = _row(_doctor(run=lambda c, **k: _Proc(banner + "\n"),
                       present=(name,)), name)
    assert not row.ok and "broken" in row.detail, row.detail


@pytest.mark.parametrize("name,banner", [
    ("ffmpeg", "ffmpeg version 6.1.1 Copyright (c) 2000-2024"),
    ("ffmpeg", "ffmpeg version 4.4.2-0ubuntu0.22.04.1"),
    ("ffmpeg", "ffmpeg version N-118123-gabcdef Copyright"),
    ("ffmpeg", "ffmpeg version git-2025-01-01-abc123"),
    ("ffprobe", "ffprobe version n7.0 Copyright"),
    ("git", "git version 2.43.0.windows.1"),
    ("git", "git version 2.39.3 (Apple Git-146)"),
    ("slopgone", "slopgone 0.3.0"),
    ("pdftotext", "pdftotext version 24.02.0"),
    ("pdfinfo", "pdfinfo version 24.02.0"),
])
def test_real_banner_shapes_still_parse(name, banner):
    row = _row(_doctor(
        run=lambda c, **k: _Proc(stdout=_capability(c),
                                 stderr=banner + "\n"),
        present=(name,)), name)
    assert row.ok, row.detail


@pytest.mark.parametrize("banner", [
    "Chromium 131.0.6778.0",
    "Google Chrome 131.0.6778.0",
    "Google Chrome for Testing 159.0.8154.6",
    "HeadlessChrome 131.0.6778.0",
])
def test_chromium_banners_still_parse(banner):
    row = _row(_doctor(run=lambda c, **k: _Proc(banner + "\n"),
                       present=(), chromium="/opt/chrome"), "chromium")
    assert row.ok, row.detail


def test_chromium_error_prose_is_broken():
    row = _row(_doctor(
        run=lambda c, **k: _Proc("Chromium failed to start, error 5\n"),
        present=(), chromium="/opt/chrome"), "chromium")
    assert not row.ok and "broken" in row.detail


# ------------------------------------------------- Poppler rows

def test_poppler_rows_present_optional_with_hints():
    results = _doctor(run=lambda c, **k: _Proc("x version 1.0\n"),
                      present=())
    assert [r.name for r in results][-2:] == ["pdftotext", "pdfinfo"]
    for name in ("pdftotext", "pdfinfo"):
        row = _row(results, name)
        assert not row.ok and not row.core
        assert row.detail.startswith("missing")
        assert "poppler" in row.hint.lower()
    assert "pdftotext" in format_doctor(results)


def test_poppler_probed_with_dash_v():
    seen = []

    def run(cmd, **_kw):
        seen.append(cmd)
        return _Proc(f"{os.path.basename(cmd[0])} version 24.02.0\n")
    results = _doctor(run=run, present=("pdftotext", "pdfinfo"))
    assert _row(results, "pdftotext").ok
    assert _row(results, "pdfinfo").ok
    assert [cmd[1] for cmd in seen] == ["-v", "-v"]


@posix_only
def test_broken_pdftotext_in_path_is_broken_not_all_ready(tmp_path):
    # The exact fake-OK: broken pdftotext first in PATH, everything
    # else real. Doctor used to print all_ok true without listing it.
    _script(tmp_path, "pdftotext",
            "#!/bin/sh\necho 'pdftotext: error loading "
            "libpoppler.so.99' >&2\nexit 0\n")
    env = dict(os.environ, PATH=str(tmp_path) + os.pathsep + "/usr/bin:/bin",
               PYTHONPATH=os.path.join(ROOT, "src"))
    env.pop("SHOWPROOF_CHROMIUM", None)
    env.pop("CHROME_PATH", None)
    proc = subprocess.run(
        [sys.executable, "-m", "showproof", "doctor", "--json"],
        capture_output=True, text=True, env=env, cwd=str(tmp_path),
        timeout=60)
    assert proc.returncode == 0, proc.stdout + proc.stderr  # core ok
    data = json.loads(proc.stdout)
    tools = {t["name"]: t for t in data["tools"]}
    assert tools["pdftotext"]["ok"] is False
    assert tools["pdftotext"]["detail"].startswith("broken")
    assert data["all_ok"] is False
    strict = subprocess.run(
        [sys.executable, "-m", "showproof", "doctor", "--strict"],
        capture_output=True, text=True, env=env, cwd=str(tmp_path),
        timeout=60)
    assert strict.returncode == 1


@posix_only
def test_hanging_pdftotext_times_out(tmp_path, monkeypatch):
    monkeypatch.setattr(doctor_mod, "_PROBE_TIMEOUT", 1)
    path = _script(tmp_path, "pdftotext", "#!/bin/sh\nsleep 30\n")
    started = time.monotonic()
    results = run_doctor(
        which=lambda n: path if n == "pdftotext" else None,
        version_info=(3, 12, 0), find_chromium=lambda: None,
        find_spec=lambda n: None)
    assert time.monotonic() - started < 8
    row = _row(results, "pdftotext")
    assert not row.ok and "timed out" in row.detail


@posix_only
def test_cwd_pdftotext_trap_not_executed(tmp_path, monkeypatch):
    _script(tmp_path, "pdftotext",
            "#!/bin/sh\ntouch PWNED\necho 'pdftotext version 9.9'\n")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PATH", ":/nonexistent")
    monkeypatch.delenv("SHOWPROOF_CHROMIUM", raising=False)
    monkeypatch.delenv("CHROME_PATH", raising=False)
    from showproof import screenshot
    monkeypatch.setattr(screenshot, "_COMMON_PATHS", ())
    monkeypatch.setattr(screenshot, "_PLAYWRIGHT_GLOBS", ())
    results = run_doctor(version_info=(3, 12, 0),
                         find_spec=lambda n: None)
    row = _row(results, "pdftotext")
    assert not row.ok and row.detail.startswith("missing")
    assert not (tmp_path / "PWNED").exists()


# --------------------------------------- misconfigured browser env

@posix_only
def test_bad_showproof_chromium_env_is_named_not_ignored(
        tmp_path, monkeypatch):
    # Fallback browser exists and works, but the configured one does
    # not: ok, with the misconfiguration named in the detail.
    _script(tmp_path, "chromium",
            "#!/bin/sh\necho 'Chromium 120.0.0.0'\n")
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setenv("SHOWPROOF_CHROMIUM", "/nonexistent/my-chrome")
    monkeypatch.delenv("CHROME_PATH", raising=False)
    results = run_doctor(
        which=lambda n: None, version_info=(3, 12, 0),
        run=lambda c, **k: _Proc("Chromium 120.0.0.0\n"),
        find_spec=lambda n: None)
    row = _row(results, "chromium")
    assert row.ok
    assert "SHOWPROOF_CHROMIUM=/nonexistent/my-chrome" in row.detail
    assert "ignoring it" in row.detail


@posix_only
def test_bad_showproof_chromium_env_and_no_browser(tmp_path, monkeypatch):
    from showproof import screenshot
    monkeypatch.setattr(screenshot, "_COMMON_PATHS", ())
    monkeypatch.setattr(screenshot, "_PLAYWRIGHT_GLOBS", ())
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setenv("SHOWPROOF_CHROMIUM", "/nonexistent/my-chrome")
    monkeypatch.delenv("CHROME_PATH", raising=False)
    results = run_doctor(which=lambda n: None, version_info=(3, 12, 0),
                         find_spec=lambda n: None)
    row = _row(results, "chromium")
    assert not row.ok
    assert "SHOWPROOF_CHROMIUM=/nonexistent/my-chrome" in row.detail
    # Hint must not tell them to set what is already (wrongly) set.
    assert "unset it" in row.hint


# ------------------------------------------------------ per-OS hints

@pytest.mark.parametrize("platform,present,absent", [
    ("linux", "apt install ffmpeg", "brew"),
    ("darwin", "brew install ffmpeg", "apt"),
    ("win32", "choco install ffmpeg", "apt"),
])
def test_hints_match_the_os(platform, present, absent):
    results = _doctor(run=lambda c, **k: _Proc(""), present=(),
                      platform=platform)
    for name in ("ffmpeg", "git", "pdftotext"):
        hint = _row(results, name).hint
        assert absent not in hint, (platform, name, hint)
    assert present in _row(results, "ffmpeg").hint
    if platform == "darwin":
        assert "brew install poppler" in _row(results, "pdftotext").hint
    if platform == "linux":
        assert "apt install poppler-utils" in \
            _row(results, "pdftotext").hint


# --------------------------------------------------------- exit codes

def _cmd_doctor(monkeypatch, results, strict=False, as_json=False):
    import types
    from showproof import cli
    monkeypatch.setattr(doctor_mod, "run_doctor", lambda: results)
    args = types.SimpleNamespace(json=as_json, strict=strict)
    return cli.cmd_doctor(args)


def _status(name, ok, core=False):
    return ToolStatus(name, ok=ok, core=core, detail="x")


def test_exit_codes_core_vs_optional_vs_strict(monkeypatch, capsys):
    core_ok_optional_broken = [_status("python", True, core=True),
                               _status("ffmpeg", False)]
    assert _cmd_doctor(monkeypatch, core_ok_optional_broken) == 0
    assert _cmd_doctor(monkeypatch, core_ok_optional_broken,
                       strict=True) == 1
    core_broken = [_status("python", False, core=True),
                   _status("ffmpeg", True)]
    assert _cmd_doctor(monkeypatch, core_broken) == 1
    assert _cmd_doctor(monkeypatch, core_broken, strict=True) == 1
    all_ok = [_status("python", True, core=True), _status("ffmpeg", True)]
    assert _cmd_doctor(monkeypatch, all_ok, strict=True) == 0
    capsys.readouterr()


def test_json_shape_when_core_broken(monkeypatch, capsys):
    results = [_status("python", False, core=True),
               _status("pdftotext", False)]
    assert _cmd_doctor(monkeypatch, results, as_json=True) == 1
    data = json.loads(capsys.readouterr().out)
    assert data["core_ok"] is False and data["all_ok"] is False
    assert [t["name"] for t in data["tools"]] == ["python", "pdftotext"]
    assert data["tools"][1]["core"] is False
