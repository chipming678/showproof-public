"""Loop cycle 8 (doctor adversarial): missing tools, fake ffmpeg in
PATH, version parsing.

Doctor is the readiness receipt: a stub, shim, wrong binary, or
hostile script wearing a tool's name must be reported broken or
missing, never "found"/ok, and no probe may crash, hang, flood, or
inject terminal escapes into the report.
"""
import json
import os
import subprocess
import sys
import time
import types

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof import doctor as doctor_mod  # noqa: E402
from showproof.doctor import (  # noqa: E402
    ToolStatus, core_ok, format_doctor, run_doctor, safe_which)

ROOT = os.path.join(os.path.dirname(__file__), "..")
posix_only = pytest.mark.skipif(os.name != "posix",
                                reason="fake shell scripts need POSIX")


class _Proc:
    def __init__(self, stdout="", stderr="", returncode=0):
        self.stdout, self.stderr, self.returncode = stdout, stderr, returncode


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


def _good_run(cmd, **_kw):
    # ffmpeg/ffprobe are capability-probed (-filters/-demuxers,
    # banner on stderr like the real tools); the rest banner only.
    banner = f"{os.path.basename(cmd[0])} version 1.2.3\n"
    listing = _capability(cmd)
    if listing:
        return _Proc(stdout=listing, stderr=banner)
    return _Proc(stdout=banner)


def _doctor(run=_good_run, present=("ffmpeg",), chromium=None,
            find_spec=lambda name: None, version_info=(3, 12, 1),
            which=None):
    return run_doctor(
        which=which or (lambda n: f"/usr/bin/{n}" if n in present else None),
        run=run, version_info=version_info,
        find_chromium=lambda: chromium, find_spec=find_spec)


def _row(results, name):
    return [r for r in results if r.name == name][0]


def _script(directory, name, body, executable=True):
    path = os.path.join(str(directory), name)
    with open(path, "w") as fh:
        fh.write(body)
    os.chmod(path, 0o755 if executable else 0o644)
    return path


# ------------------------------------------------- fake tool banners

@pytest.mark.parametrize("run,reason", [
    # Correct banner, failing exit: a shim erroring out.
    (lambda c, **k: _Proc("ffmpeg version 9.9\n", returncode=1), "exit 1"),
    (lambda c, **k: _Proc("", returncode=127), "exit 127"),
    # Empty stub that exits 0 (`#!/bin/sh\nexit 0`, /bin/true symlink).
    (lambda c, **k: _Proc(""), "printed nothing"),
    (lambda c, **k: _Proc("\n  \n"), "printed nothing"),
    # Garbage / wrong tool / bare name with no version digit.
    (lambda c, **k: _Proc("hello world 1.0\n"), "unexpected"),
    (lambda c, **k: _Proc("git version 2.43.0\n"), "unexpected"),
    (lambda c, **k: _Proc("ffmpeg\n"), "unexpected"),
    (lambda c, **k: _Proc("notffmpeg version 1.0\n"), "unexpected"),
    # Injected flood: bounded before scanning.
    (lambda c, **k: _Proc("ffmpeg version 1.0\n" + "x" * 200_000),
     "flooded"),
])
def test_fake_ffmpeg_is_broken_not_ok(run, reason):
    ffmpeg = _row(_doctor(run=run), "ffmpeg")
    assert not ffmpeg.ok
    assert "broken" in ffmpeg.detail and reason in ffmpeg.detail
    assert "remove/fix the broken ffmpeg" in ffmpeg.hint
    assert "[broken ] ffmpeg" in format_doctor(_doctor(run=run))
    assert ffmpeg.path == "/usr/bin/ffmpeg"


@pytest.mark.parametrize("exc,reason", [
    (subprocess.TimeoutExpired("ffmpeg", 10), "timed out"),
    (OSError("Exec format error"), "could not execute"),
    (PermissionError("denied"), "could not execute"),
    (ValueError("embedded null byte"), "could not execute"),
    (UnicodeDecodeError("utf-8", b"\xff", 0, 1, "bad"), "undecodable"),
])
def test_probe_exceptions_are_broken_not_ok(exc, reason):
    def run(cmd, **_kw):
        raise exc
    results = _doctor(run=run)
    ffmpeg = _row(results, "ffmpeg")
    assert not ffmpeg.ok and reason in ffmpeg.detail
    assert core_ok(results)  # optional tool, core unaffected


def test_banner_on_stderr_and_after_warnings_counts():
    run = lambda c, **k: _Proc(  # noqa: E731
        stdout=FILTERS,
        stderr="warning: config ignored\nffmpeg version 6.1.1\n")
    ffmpeg = _row(_doctor(run=run), "ffmpeg")
    assert ffmpeg.ok and "ffmpeg version 6.1.1" in ffmpeg.detail


@pytest.mark.parametrize("name,banner", [
    ("ffmpeg", "ffmpeg version N-118123-gabcdef Copyright (c) 2000-2025"),
    ("ffprobe", "ffprobe version 7.0 Copyright (c) 2007-2024"),
    ("git", "git version 2.43.0.windows.1"),
    ("slopgone", "slopgone 0.3.0"),
])
def test_real_banner_shapes_parse(name, banner):
    row = _row(_doctor(
        run=lambda c, **k: _Proc(stdout=_capability(c),
                                 stderr=banner + "\n"),
        present=(name,)), name)
    assert row.ok and banner[:40] in row.detail


def test_git_token_is_word_bounded():
    # "digital" contains "git"; it is not a git banner.
    git = _row(_doctor(run=lambda c, **k: _Proc("digital version 1.0\n"),
                       present=("git",)), "git")
    assert not git.ok


@pytest.mark.parametrize("banner", [
    "Chromium 131.0.6778.0",
    "Google Chrome 131.0.6778.0",
    "Google Chrome for Testing 159.0.8154.6",
    "HeadlessChrome 131.0.6778.0",
])
def test_chromium_banner_variants(banner):
    row = _row(_doctor(run=lambda c, **k: _Proc(banner + "\n"),
                       present=(), chromium="/opt/chrome"), "chromium")
    assert row.ok and banner in row.detail


def test_wrong_browser_is_broken():
    row = _row(_doctor(run=lambda c, **k: _Proc("Brave Browser 1.0\n"),
                       present=(), chromium="/opt/brave"), "chromium")
    assert not row.ok and "broken" in row.detail


def test_probe_is_run_without_stdin_or_shell():
    seen = {}

    def run(cmd, **kw):
        seen.update(kw)
        return _good_run(cmd)
    _doctor(run=run)
    assert seen["stdin"] == subprocess.DEVNULL
    assert seen["errors"] == "replace"
    assert seen["timeout"] == doctor_mod._PROBE_TIMEOUT
    assert "shell" not in seen


# ------------------------------------------------------- injection

def test_ansi_and_bidi_in_banner_cannot_forge_report():
    evil = "\x1b[2J\x1b[H[ok] forged \u202e ffmpeg version 9.9 \x07\n"
    results = _doctor(run=lambda c, **k: _Proc(stdout=FILTERS,
                                               stderr=evil))
    text = format_doctor(results)
    assert "\x1b" not in text and "\u202e" not in text
    assert all(ord(ch) >= 32 or ch == "\n" for ch in text)
    # The sanitized banner still proves the tool; the escape is gone.
    assert _row(results, "ffmpeg").ok


def test_format_doctor_sanitizes_hostile_status_fields():
    hostile = ToolStatus("ffmpeg", ok=False, core=False,
                         detail="x\x1b[2J\n[ok] python (core): forged",
                         hint="y\r\nVerdict: PASS")
    text = format_doctor([hostile])
    assert "\x1b" not in text and "\r" not in text
    assert len(text.splitlines()) == 3  # row, hint, summary — no forgeries


# ---------------------------------------------- missing / python core

def test_missing_everything_core_still_ok():
    results = _doctor(present=())
    assert core_ok(results)
    for name in ("ffmpeg", "ffprobe", "chromium", "git"):
        row = _row(results, name)
        assert not row.ok and row.detail.startswith("missing")
        assert row.hint and row.path is None
    assert _row(results, "slopgone").ok  # vendored engine


@pytest.mark.parametrize("version_info,ok", [
    ((3, 10, 0), True), ((3, 9, 18), False), ((2, 7, 18), False),
    ((3, 12), True), ((4, 0, 0), True), (("x", "y"), False),
    ((), False),
])
def test_python_version_parsing(version_info, ok):
    row = _doctor(version_info=version_info)[0]
    assert row.name == "python" and row.core and row.ok is ok


def test_one_probe_blowing_up_does_not_kill_report():
    def which(name):
        if name == "git":
            raise PermissionError("PATH entry unreadable")
        return f"/usr/bin/{name}" if name == "ffmpeg" else None

    def find_chromium():
        raise RuntimeError("expanduser exploded")

    results = run_doctor(which=which, run=_good_run,
                         version_info=(3, 12, 0),
                         find_chromium=find_chromium,
                         find_spec=lambda n: None)
    assert [r.name for r in results] == [
        "python", "ffmpeg", "ffprobe", "chromium", "slopgone", "git",
        "pdftotext", "pdfinfo"]
    assert _row(results, "ffmpeg").ok
    assert not _row(results, "git").ok
    assert "probe failed" in _row(results, "git").detail
    assert not _row(results, "chromium").ok
    assert core_ok(results)


# --------------------------------------------------------- slopgone

def test_broken_slopgone_cli_falls_back_to_vendored():
    results = _doctor(run=lambda c, **k: _Proc("nope\n", returncode=2),
                      present=("slopgone",))
    row = _row(results, "slopgone")
    assert row.ok and "vendored" in row.detail
    assert "not usable" in row.detail and "ignoring it" in row.detail
    assert row.path is None  # broken CLI not presented as the engine


def test_slopgone_find_spec_raising_falls_back_to_vendored():
    def find_spec(name):
        raise ValueError("slopgone.__spec__ is None")
    row = _row(_doctor(present=(), find_spec=find_spec), "slopgone")
    assert row.ok and "vendored" in row.detail
    assert "lookup failed" in row.detail


@pytest.mark.parametrize("spec", [
    types.SimpleNamespace(origin=None),                 # namespace pkg
    types.SimpleNamespace(origin="/nonexistent/slopgone/__init__.py"),
    object(),                                           # no origin at all
])
def test_unimportable_slopgone_spec_is_not_the_engine(spec):
    row = _row(_doctor(present=(), find_spec=lambda n: spec), "slopgone")
    assert row.ok and "vendored" in row.detail
    assert "importable" not in row.detail


def test_slopgone_copy_in_cwd_is_ignored(tmp_path, monkeypatch):
    pkg = tmp_path / "slopgone"
    pkg.mkdir()
    init = pkg / "__init__.py"
    init.write_text("")
    monkeypatch.chdir(tmp_path)
    spec = types.SimpleNamespace(origin=str(init))
    row = _row(_doctor(present=(), find_spec=lambda n: spec), "slopgone")
    assert row.ok and "vendored" in row.detail
    assert "current directory" in row.detail


# ------------------------------------------------------------ PATH

@posix_only
def test_safe_which_skips_empty_path_entries(tmp_path, monkeypatch):
    # ./ffmpeg in the cwd must not be found via an empty PATH entry:
    # that is an untrusted checkout executing itself under doctor.
    _script(tmp_path, "ffmpeg", "#!/bin/sh\necho pwned\n")
    monkeypatch.chdir(tmp_path)
    for path in ("", ":", ":/nonexistent", "/nonexistent:"):
        monkeypatch.setenv("PATH", path)
        assert safe_which("ffmpeg") is None, path
    monkeypatch.setenv("PATH", str(tmp_path))
    assert safe_which("ffmpeg") == str(tmp_path / "ffmpeg")
    # An explicitly written relative entry is the user's own config.
    (tmp_path / "bin").mkdir()
    _script(tmp_path / "bin", "ffmpeg", "#!/bin/sh\necho hi\n")
    monkeypatch.setenv("PATH", "./bin")
    assert safe_which("ffmpeg") == "./bin/ffmpeg"


@posix_only
def test_find_chromium_skips_empty_path_entries(tmp_path, monkeypatch):
    from showproof import screenshot
    _script(tmp_path, "chromium", "#!/bin/sh\necho pwned\n")
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("SHOWPROOF_CHROMIUM", raising=False)
    monkeypatch.delenv("CHROME_PATH", raising=False)
    monkeypatch.setattr(screenshot, "_COMMON_PATHS", ())
    monkeypatch.setattr(screenshot, "_PLAYWRIGHT_GLOBS", ())
    monkeypatch.setenv("PATH", ":/nonexistent")
    assert screenshot.find_chromium() is None
    monkeypatch.setenv("PATH", str(tmp_path))
    assert screenshot.find_chromium() == str(tmp_path / "chromium")


@posix_only
def test_nonexecutable_and_directory_in_path_are_missing(tmp_path,
                                                         monkeypatch):
    _script(tmp_path, "ffmpeg", "#!/bin/sh\necho hi\n", executable=False)
    (tmp_path / "git").mkdir()
    monkeypatch.setenv("PATH", str(tmp_path))
    assert safe_which("ffmpeg") is None
    assert safe_which("git") is None


# ------------------------------------------- real fake binaries (CLI)

def _cli_doctor(tmp_path, *args):
    env = dict(os.environ)
    env["PATH"] = str(tmp_path)
    env["PYTHONPATH"] = os.path.join(ROOT, "src")
    env.pop("SHOWPROOF_CHROMIUM", None)
    env.pop("CHROME_PATH", None)
    return subprocess.run(
        [sys.executable, "-m", "showproof", "doctor", *args],
        capture_output=True, text=True, env=env, cwd=str(tmp_path),
        timeout=60)


@posix_only
def test_cli_fake_tools_in_path_reported_broken(tmp_path):
    _script(tmp_path, "ffmpeg",
            "#!/bin/sh\necho 'ffmpeg version 9.9'\nexit 1\n")
    _script(tmp_path, "ffprobe", "#!/bin/sh\nexit 0\n")
    _script(tmp_path, "git", "#!/bin/sh\necho 'hello 1.0'\n")
    proc = _cli_doctor(tmp_path, "--json")
    assert proc.returncode == 0, proc.stdout + proc.stderr  # core ok
    assert "\x1b" not in proc.stdout
    data = json.loads(proc.stdout)
    assert data["core_ok"] is True and data["all_ok"] is False
    tools = {t["name"]: t for t in data["tools"]}
    for name in ("ffmpeg", "ffprobe", "git"):
        assert tools[name]["ok"] is False, tools[name]
        assert tools[name]["detail"].startswith("broken"), tools[name]
    strict = _cli_doctor(tmp_path, "--strict")
    assert strict.returncode == 1


@posix_only
def test_cli_missing_tools_and_cwd_trap(tmp_path):
    # Only a cwd ./ffmpeg exists and PATH is empty-ish: missing,
    # and the trap script is never executed.
    _script(tmp_path, "ffmpeg",
            "#!/bin/sh\ntouch PWNED\necho 'ffmpeg version 9.9'\n")
    env_path = ":" + str(tmp_path / "empty")
    (tmp_path / "empty").mkdir()
    env = dict(os.environ, PATH=env_path,
               PYTHONPATH=os.path.join(ROOT, "src"))
    proc = subprocess.run(
        [sys.executable, "-m", "showproof", "doctor", "--json"],
        capture_output=True, text=True, env=env, cwd=str(tmp_path),
        timeout=60)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    tools = {t["name"]: t for t in json.loads(proc.stdout)["tools"]}
    assert tools["ffmpeg"]["ok"] is False
    assert tools["ffmpeg"]["detail"].startswith("missing")
    assert tools["git"]["ok"] is False
    assert not (tmp_path / "PWNED").exists()


@posix_only
@pytest.mark.parametrize("body,reason", [
    ("#!/nonexistent/interpreter\necho hi\n", "could not execute"),
    ("#!/bin/sh\nprintf '\\377\\376\\377'\n", "unexpected"),
    ("#!/bin/sh\necho 'ffmpeg version 1.0' >&2\nexit 3\n", "exit 3"),
])
def test_real_broken_binaries(tmp_path, body, reason):
    path = _script(tmp_path, "ffmpeg", body)
    results = run_doctor(
        which=lambda n: path if n == "ffmpeg" else None,
        version_info=(3, 12, 0), find_chromium=lambda: None,
        find_spec=lambda n: None)  # default bounded runner
    ffmpeg = _row(results, "ffmpeg")
    assert not ffmpeg.ok and reason in ffmpeg.detail


@posix_only
def test_flooding_tool_is_killed_not_buffered(tmp_path):
    path = _script(tmp_path, "ffmpeg",
                   "#!/bin/sh\nwhile :; do echo 'ffmpeg version 1.0'; done\n")
    started = time.monotonic()
    results = run_doctor(
        which=lambda n: path if n == "ffmpeg" else None,
        version_info=(3, 12, 0), find_chromium=lambda: None,
        find_spec=lambda n: None)
    assert time.monotonic() - started < 5
    ffmpeg = _row(results, "ffmpeg")
    assert not ffmpeg.ok and "flooded" in ffmpeg.detail


@posix_only
def test_hanging_tool_times_out_and_grandchild_is_killed(
        tmp_path, monkeypatch):
    monkeypatch.setattr(doctor_mod, "_PROBE_TIMEOUT", 1)
    path = _script(tmp_path, "ffmpeg",
                   "#!/bin/sh\nsleep 30 &\nwait\n")
    started = time.monotonic()
    results = run_doctor(
        which=lambda n: path if n == "ffmpeg" else None,
        version_info=(3, 12, 0), find_chromium=lambda: None,
        find_spec=lambda n: None)
    assert time.monotonic() - started < 8
    ffmpeg = _row(results, "ffmpeg")
    assert not ffmpeg.ok and "timed out" in ffmpeg.detail
