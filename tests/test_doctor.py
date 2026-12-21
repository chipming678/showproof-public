"""Tests for `showproof doctor`.

Run: pytest tests/test_doctor.py  OR  python3 tests/test_doctor.py
"""
import json
import os
import subprocess
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.doctor import core_ok, format_doctor, run_doctor  # noqa: E402


class _Proc:
    def __init__(self, stdout="", stderr="", returncode=0):
        self.stdout, self.stderr, self.returncode = stdout, stderr, returncode


_FILTERS = ("Filters:\n" + "".join(
    f" .. {name} A->A fake\n" for name in (
        "loudnorm", "afftfilt", "astats", "volumedetect",
        "silencedetect", "blackdetect", "freezedetect",
        "signalstats", "scdet", "ass")))
_ENCODERS = ("Encoders:\n"
             " V....D libx264 libx264 H.264 (codec h264)\n"
             " A....D aac AAC (Advanced Audio Coding)\n"
             " A....D libopus libopus Opus (codec opus)\n"
             " A....D libvorbis libvorbis (codec vorbis)\n"
             " A....D libmp3lame libmp3lame MP3 (codec mp3)\n"
             " A....D flac FLAC (Free Lossless Audio Codec)\n")
_DEMUXERS = ("Formats:\n"
             " D mov,mp4 QuickTime\n D matroska,webm Matroska\n"
             " D mp3 MP3\n D wav WAV\n D image2 image2\n")


def _fake_run(cmd, **_kw):
    # ffmpeg/ffprobe are capability-probed (-filters/-demuxers,
    # banner on stderr like the real tools); the rest banner only.
    banner = f"{os.path.basename(cmd[0])} version 1.2.3\n"
    if "-filters" in cmd:
        return _Proc(stdout=_FILTERS, stderr=banner)
    if "-encoders" in cmd:
        return _Proc(stdout=_ENCODERS, stderr=banner)
    if "-demuxers" in cmd:
        return _Proc(stdout=_DEMUXERS, stderr=banner)
    return _Proc(stdout=banner)


def _fake_slopgone_spec():
    # A real engine package shape: __init__ plus the analyze/probe/
    # score/fix submodules doctor verifies on disk, outside the cwd
    # (a cwd copy is untrusted and ignored).
    import tempfile
    pkg = tempfile.mkdtemp(prefix="fake-slopgone-")
    for name in ("__init__", "analyze", "probe", "score", "fix"):
        with open(os.path.join(pkg, name + ".py"), "w") as fh:
            fh.write("")
    return type("S", (), {
        "origin": os.path.join(pkg, "__init__.py"),
        "submodule_search_locations": [pkg],
    })()


def _doctor(present, chromium=None, slopgone_module=False,
            version_info=(3, 12, 1)):
    return run_doctor(
        which=lambda name: f"/usr/bin/{name}" if name in present else None,
        run=_fake_run,
        version_info=version_info,
        find_chromium=lambda: chromium,
        find_spec=lambda name: _fake_slopgone_spec()
        if slopgone_module else None)


ALL = {"ffmpeg", "ffprobe", "slopgone", "git", "pdftotext", "pdfinfo"}


def test_all_tools_present():
    results = _doctor(ALL, chromium="/usr/bin/chromium")
    assert [r.name for r in results] == [
        "python", "ffmpeg", "ffprobe", "chromium", "slopgone", "git",
        "pdftotext", "pdfinfo"]
    assert all(r.ok for r in results)
    assert core_ok(results)
    assert "All tools ready." in format_doctor(results)
    ffmpeg = results[1]
    assert "ffmpeg version 1.2.3" in ffmpeg.detail
    assert ffmpeg.path == "/usr/bin/ffmpeg"


def test_missing_optional_still_core_ok_with_hints():
    results = _doctor(set())
    assert core_ok(results)  # python alone is core
    by_name = {r.name: r for r in results}
    for name in ("ffmpeg", "ffprobe", "chromium", "git", "pdftotext", "pdfinfo"):
        assert not by_name[name].ok, name
        assert by_name[name].hint, name
        assert not by_name[name].core, name
    # slopgone engine is vendored: ok even with no real install
    assert by_name["slopgone"].ok
    assert "vendored" in by_name["slopgone"].detail
    assert not by_name["slopgone"].core
    text = format_doctor(results)
    assert "[missing] ffmpeg" in text
    assert "hint:" in text
    assert "Core ready. Optional missing/broken:" in text


def test_old_python_fails_core():
    results = _doctor(ALL, chromium="/usr/bin/chromium",
                      version_info=(3, 9, 0))
    assert not results[0].ok
    assert results[0].core
    assert not core_ok(results)
    assert "Core not ready" in format_doctor(results)


def test_slopgone_importable_counts():
    # cwd elsewhere: a slopgone under the cwd is ignored as
    # untrusted, and the fake package may live under it via TMPDIR.
    import tempfile
    elsewhere = tempfile.mkdtemp(prefix="doctor-cwd-")
    old_cwd = os.getcwd()
    os.chdir(elsewhere)
    try:
        results = _doctor({"ffmpeg", "ffprobe", "git"},
                          slopgone_module=True)
    finally:
        os.chdir(old_cwd)
    slopgone = [r for r in results if r.name == "slopgone"][0]
    assert slopgone.ok
    assert "importable" in slopgone.detail


def test_version_probe_failure_is_broken_not_ok():
    # A binary that cannot even exec (bad shebang, wrong arch) is
    # broken, not "found": doctor must not call it ready. Core
    # stays ok, and slopgone falls back to the vendored engine.
    def boom(cmd, **_kw):
        raise OSError("cannot exec")
    results = run_doctor(which=lambda n: f"/usr/bin/{n}", run=boom,
                         version_info=(3, 12, 0),
                         find_chromium=lambda: "/usr/bin/chromium",
                         find_spec=lambda n: None)
    by_name = {r.name: r for r in results}
    assert by_name["python"].ok and core_ok(results)
    for name in ("ffmpeg", "ffprobe", "chromium", "git", "pdftotext", "pdfinfo"):
        assert not by_name[name].ok, name
        assert "broken" in by_name[name].detail, name
    assert by_name["slopgone"].ok
    assert "vendored" in by_name["slopgone"].detail


def _cli(args):
    env = dict(os.environ)
    env["PYTHONPATH"] = os.path.join(os.path.dirname(__file__), "..", "src")
    return subprocess.run([sys.executable, "-m", "showproof", *args],
                          capture_output=True, text=True, env=env, timeout=60)


def test_cli_doctor_exit_zero_and_json():
    proc = _cli(["doctor"])
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "[ok     ] python (core)" in proc.stdout
    for name in ("ffmpeg", "ffprobe", "chromium", "slopgone", "git",
                 "pdftotext", "pdfinfo"):
        assert name in proc.stdout
    proc = _cli(["doctor", "--json"])
    assert proc.returncode == 0, proc.stdout + proc.stderr
    data = json.loads(proc.stdout)
    assert data["core_ok"] is True
    assert [t["name"] for t in data["tools"]] == [
        "python", "ffmpeg", "ffprobe", "chromium", "slopgone", "git",
        "pdftotext", "pdfinfo"]
    assert data["tools"][0]["core"] is True


def test_cli_doctor_strict_matches_all_ok():
    proc = _cli(["doctor", "--json"])
    all_ok = json.loads(proc.stdout)["all_ok"]
    strict = _cli(["doctor", "--strict"])
    assert strict.returncode == (0 if all_ok else 1), strict.stdout


if __name__ == "__main__":
    tests = [(n, f) for n, f in sorted(globals().items())
             if n.startswith("test_") and callable(f)]
    failed = 0
    for name, fn in tests:
        try:
            fn()
            print(f"PASS {name}")
        except AssertionError as exc:
            failed += 1
            print(f"FAIL {name}: {exc}")
        except Exception as exc:
            failed += 1
            print(f"ERROR {name}: {type(exc).__name__}: {exc}")
    print(f"\n{len(tests) - failed}/{len(tests)} passed")
    sys.exit(1 if failed else 0)
