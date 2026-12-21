"""Loop cycle 65 (doctor adversarial round 3): capability, not banners.

Rounds 8/38 proved stubs/shims/hangs/floods and error-prose banners
are broken. This round found the remaining fake-OKs:

1. A banner-only fake (or a real old/minimal build) for ffmpeg /
   ffprobe got "[ok]" and all_ok=true: `ffmpeg version 6.1.1`
   printed by a shell script that cannot decode anything, and a
   pre-loudnorm ffmpeg, both passed. Doctor now capability-probes
   in the same single spawn (`-filters` / `-demuxers`, banner on
   stderr) and requires the filters/demuxers the checks use.
2. The vendored slopgone engine was asserted ready without ever
   importing it, and an "importable" slopgone spec was trusted
   without checking the engine submodules exist. Both are verified
   now; a vendored engine that cannot import is broken, not ok.
3. Probes inherited the full environment, so a suspect PATH binary
   received SHOWPROOF_CHAIN_KEY just by being probed. It is
   scrubbed from the probe environment (and never printed).
4. Chromium/git/Poppler/slopgone-CLI rows implied the same proof
   as the capability-probed rows; they now say "version probe
   only".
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
from showproof.doctor import format_doctor, run_doctor  # noqa: E402

ROOT = os.path.join(os.path.dirname(__file__), "..")
posix_only = pytest.mark.skipif(os.name != "posix",
                                reason="fake shell scripts need POSIX")

FILTERS = ("Filters:\n" + "".join(
    f" .. {name} A->A fake\n" for name in (
        "loudnorm", "afftfilt", "astats", "volumedetect",
        "silencedetect", "blackdetect", "freezedetect",
        "signalstats", "scdet")))
DEMUXERS = ("Formats:\n"
            " D mov,mp4,m4a QuickTime\n D matroska,webm Matroska\n"
            " D mp3 MP3\n D wav WAV\n D image2 image2\n")


class _Proc:
    def __init__(self, stdout="", stderr="", returncode=0):
        self.stdout, self.stderr, self.returncode = stdout, stderr, returncode


def _doctor(run, present=("ffmpeg",), chromium=None, find_spec=None):
    return run_doctor(
        which=lambda n: f"/usr/bin/{n}" if n in present else None,
        run=run, version_info=(3, 12, 1),
        find_chromium=lambda: chromium,
        find_spec=find_spec or (lambda name: None))


def _row(results, name):
    return [r for r in results if r.name == name][0]


def _script(directory, name, body):
    path = os.path.join(str(directory), name)
    with open(path, "w") as fh:
        fh.write(body)
    os.chmod(path, 0o755)
    return path


def _cli_doctor(tmp_path, env_extra=None, *args):
    env = dict(os.environ)
    env["PATH"] = str(tmp_path)
    env["PYTHONPATH"] = os.path.join(ROOT, "src")
    env.pop("SHOWPROOF_CHROMIUM", None)
    env.pop("CHROME_PATH", None)
    env.update(env_extra or {})
    return subprocess.run(
        [sys.executable, "-m", "showproof", "doctor", *args],
        capture_output=True, text=True, env=env, cwd=str(tmp_path),
        timeout=60)


# --------------------------------------- capability, not banners

@posix_only
def test_banner_only_ffmpeg_ffprobe_are_broken_not_all_ready(tmp_path):
    # The exact fake-OK: shell scripts printing perfect banners and
    # exiting 0 for every flag. They cannot decode a frame.
    _script(tmp_path, "ffmpeg",
            "#!/bin/sh\necho 'ffmpeg version 6.1.1 Copyright'\n")
    _script(tmp_path, "ffprobe",
            "#!/bin/sh\necho 'ffprobe version 6.1.1 Copyright'\n")
    proc = _cli_doctor(
        tmp_path, {"SHOWPROOF_CHAIN_KEY": "SECRETKEY123"}, "--json")
    assert proc.returncode == 0, proc.stdout + proc.stderr  # core ok
    assert "SECRETKEY123" not in proc.stdout
    data = json.loads(proc.stdout)
    tools = {t["name"]: t for t in data["tools"]}
    assert data["all_ok"] is False
    assert tools["ffmpeg"]["ok"] is False
    assert "lacks required filters" in tools["ffmpeg"]["detail"]
    assert "loudnorm" in tools["ffmpeg"]["detail"]
    assert "afftfilt" in tools["ffmpeg"]["detail"]
    assert tools["ffprobe"]["ok"] is False
    assert "lacks required demuxers" in tools["ffprobe"]["detail"]
    strict = _cli_doctor(tmp_path, None, "--strict")
    assert strict.returncode == 1
    assert "[broken ] ffmpeg" in strict.stdout


def test_old_ffmpeg_missing_filters_named_exactly():
    # A real old/minimal build: banner fine, most filters present,
    # the two the audio check cannot live without absent.
    listing = FILTERS.replace(" .. loudnorm A->A fake\n", "") \
                     .replace(" .. afftfilt A->A fake\n", "")
    row = _row(_doctor(run=lambda c, **k: _Proc(
        stdout=listing, stderr="ffmpeg version 3.4.13 Copyright\n")),
        "ffmpeg")
    assert not row.ok and "broken" in row.detail
    assert "lacks required filters: loudnorm, afftfilt" in row.detail
    assert "astats" not in row.detail.split("lacks required")[1] \
        .split("(")[0]


def test_filter_name_in_description_column_does_not_count():
    # Only the name column is presence; prose mentioning a filter
    # (or a banner-only shim echoing the words) is not the filter.
    listing = ("Filters:\n"
               " .. scale V->V loudnorm afftfilt astats volumedetect\n"
               " .. crop V->V silencedetect blackdetect freezedetect\n"
               " .. fps V->V signalstats scdet\n")
    row = _row(_doctor(run=lambda c, **k: _Proc(
        stdout=listing, stderr="ffmpeg version 6.1.1\n")), "ffmpeg")
    assert not row.ok and "lacks required filters" in row.detail


def test_capability_present_ok_and_labelled_as_such():
    def run(cmd, **_kw):
        banner = f"{os.path.basename(cmd[0])} version 6.1.1\n"
        if "-filters" in cmd:
            return _Proc(stdout=FILTERS, stderr=banner)
        if "-demuxers" in cmd:
            return _Proc(stdout=DEMUXERS, stderr=banner)
        return _Proc(stdout=banner)
    results = _doctor(run=run, present=(
        "ffmpeg", "ffprobe", "git", "pdftotext", "pdfinfo"),
        chromium="/usr/bin/chromium")
    ffmpeg = _row(results, "ffmpeg")
    assert ffmpeg.ok and "required filters present" in ffmpeg.detail
    assert "version probe only" not in ffmpeg.detail
    ffprobe = _row(results, "ffprobe")
    assert ffprobe.ok and "required demuxers present" in ffprobe.detail
    # No cheap capability probe exists for these; the detail must
    # not imply more proof than a banner.
    for name in ("chromium", "git", "pdftotext", "pdfinfo"):
        row = _row(results, name)
        assert row.ok and "version probe only" in row.detail, row.detail


def test_ffprobe_demuxer_aliases_count():
    # Real listing shape: "mov,mp4,m4a,..." and "matroska,webm".
    row = _row(_doctor(
        run=lambda c, **k: _Proc(stdout=DEMUXERS,
                                 stderr="ffprobe version 7.0\n"),
        present=("ffprobe",)), "ffprobe")
    assert row.ok, row.detail


# ------------------------------------------------- slopgone honesty

def test_vendored_engine_import_failure_is_broken(monkeypatch):
    monkeypatch.setattr(doctor_mod, "_vendored_engine",
                        lambda: (False, "ImportError: boom"))
    results = _doctor(run=lambda c, **k: _Proc(""), present=())
    row = _row(results, "slopgone")
    assert not row.ok
    assert row.detail.startswith("broken")
    assert "vendored engine failed to import" in row.detail
    assert "reinstall showproof" in row.hint
    assert "[broken ] slopgone" in format_doctor(results)


def test_vendored_failure_but_working_cli_is_ok(monkeypatch):
    monkeypatch.setattr(doctor_mod, "_vendored_engine",
                        lambda: (False, "ImportError: boom"))
    row = _row(_doctor(
        run=lambda c, **k: _Proc("slopgone 0.3.0\n"),
        present=("slopgone",)), "slopgone")
    assert row.ok and "version probe only" in row.detail


def test_partial_slopgone_module_ignored_for_vendored(
        tmp_path, monkeypatch):
    # __init__ exists, engine submodules do not: checks importing
    # slopgone.analyze would fail, so doctor must not call this
    # the installed engine. (cwd elsewhere: a package under the
    # cwd is ignored as untrusted before this check.)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    pkg = tmp_path / "slopgone"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("")
    spec = types.SimpleNamespace(
        origin=str(pkg / "__init__.py"),
        submodule_search_locations=[str(pkg)])
    row = _row(_doctor(run=lambda c, **k: _Proc(""), present=(),
                       find_spec=lambda n: spec), "slopgone")
    assert row.ok and "vendored" in row.detail
    assert "engine submodules" in row.detail
    assert "importable as a Python module" not in row.detail


def test_complete_slopgone_module_counts(tmp_path, monkeypatch):
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    pkg = tmp_path / "slopgone"
    pkg.mkdir()
    for name in ("__init__", "analyze", "probe", "score", "fix"):
        (pkg / f"{name}.py").write_text("")
    spec = types.SimpleNamespace(
        origin=str(pkg / "__init__.py"),
        submodule_search_locations=[str(pkg)])
    row = _row(_doctor(run=lambda c, **k: _Proc(""), present=(),
                       find_spec=lambda n: spec), "slopgone")
    assert row.ok and "importable as a Python module" in row.detail
    assert row.path == str(pkg / "__init__.py")


# ------------------------------------------------------- env safety

@posix_only
def test_probe_does_not_hand_chain_key_to_suspect_binary(
        tmp_path, monkeypatch):
    marker = tmp_path / "leaked.txt"
    path = _script(
        tmp_path, "ffmpeg",
        "#!/bin/sh\n"
        f"printf '%s' \"$SHOWPROOF_CHAIN_KEY\" > {marker}\n"
        "echo 'ffmpeg version 6.1.1'\n")
    monkeypatch.setenv("SHOWPROOF_CHAIN_KEY", "SECRETKEY123")
    results = run_doctor(
        which=lambda n: path if n == "ffmpeg" else None,
        version_info=(3, 12, 0), find_chromium=lambda: None,
        find_spec=lambda n: None)  # default bounded runner
    assert marker.read_text() == ""
    assert "SECRETKEY123" not in format_doctor(results)


# --------------------------------------------------------- PATH games

@posix_only
def test_path_entry_with_spaces(tmp_path, monkeypatch):
    spaced = tmp_path / "my tools"
    spaced.mkdir()
    _script(spaced, "git", "#!/bin/sh\necho 'git version 2.43.0'\n")
    monkeypatch.setenv("PATH", str(spaced))
    results = run_doctor(version_info=(3, 12, 0),
                         find_chromium=lambda: None,
                         find_spec=lambda n: None)
    row = _row(results, "git")
    assert row.ok and row.path == str(spaced / "git")


@posix_only
def test_symlink_loop_and_directory_do_not_shadow_real_tool(
        tmp_path, monkeypatch):
    first = tmp_path / "first"
    second = tmp_path / "second"
    first.mkdir()
    second.mkdir()
    os.symlink(first / "ffmpeg", first / "ffmpeg")  # loop
    (first / "git").mkdir()                         # directory
    _script(second, "ffmpeg",
            "#!/bin/sh\n"
            "echo 'ffmpeg version 6.1.1' >&2\n"
            "/bin/cat <<'EOF'\n" + FILTERS + "EOF\n")
    _script(second, "git", "#!/bin/sh\necho 'git version 2.43.0'\n")
    monkeypatch.setenv(
        "PATH", str(first) + os.pathsep + str(second))
    results = run_doctor(version_info=(3, 12, 0),
                         find_chromium=lambda: None,
                         find_spec=lambda n: None)
    ffmpeg = _row(results, "ffmpeg")
    assert ffmpeg.ok and ffmpeg.path == str(second / "ffmpeg")
    git = _row(results, "git")
    assert git.ok and git.path == str(second / "git")


@posix_only
def test_all_tools_hanging_probe_in_parallel_not_serial(
        tmp_path, monkeypatch):
    monkeypatch.setattr(doctor_mod, "_PROBE_TIMEOUT", 1)
    paths = {}
    for name in ("ffmpeg", "ffprobe", "git", "pdftotext", "pdfinfo",
                 "chromium"):
        paths[name] = _script(tmp_path, name, "#!/bin/sh\nsleep 30\n")
    started = time.monotonic()
    results = run_doctor(
        which=lambda n: paths.get(n), version_info=(3, 12, 0),
        find_chromium=lambda: paths["chromium"],
        find_spec=lambda n: None)
    elapsed = time.monotonic() - started
    # Six 1s timeouts concurrently, not six in series.
    assert elapsed < 4, elapsed
    for name in paths:
        row = _row(results, name)
        assert not row.ok and "timed out" in row.detail, row.detail


# ---------------------------------------------- output / read-only

@posix_only
def test_doctor_writes_nothing(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    env = dict(os.environ, PATH="/usr/bin:/bin", HOME=str(home),
               PYTHONPATH=os.path.join(ROOT, "src"),
               PYTHONDONTWRITEBYTECODE="1")
    env.pop("SHOWPROOF_CHROMIUM", None)
    env.pop("CHROME_PATH", None)
    proc = subprocess.run(
        [sys.executable, "-m", "showproof", "doctor"],
        capture_output=True, text=True, env=env, cwd=str(tmp_path),
        timeout=60)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    leftovers = [p for p in tmp_path.rglob("*") if p != home]
    assert leftovers == [], leftovers


@posix_only
def test_json_schema_is_exact(tmp_path):
    proc = _cli_doctor(tmp_path, None, "--json")
    data = json.loads(proc.stdout)
    assert set(data) == {"core_ok", "all_ok", "tools"}
    assert isinstance(data["core_ok"], bool)
    assert isinstance(data["all_ok"], bool)
    for tool in data["tools"]:
        assert set(tool) == {"name", "ok", "core", "detail", "hint",
                             "path"}, tool
        assert isinstance(tool["ok"], bool)
        assert isinstance(tool["core"], bool)
        assert isinstance(tool["detail"], str)
        assert tool["hint"] is None or isinstance(tool["hint"], str)
        assert tool["path"] is None or isinstance(tool["path"], str)


def test_partial_poppler_is_named_not_all_ready():
    def run(cmd, **_kw):
        return _Proc(f"{os.path.basename(cmd[0])} version 24.02.0\n")
    results = _doctor(run=run, present=("pdftotext",))
    assert _row(results, "pdftotext").ok
    pdfinfo = _row(results, "pdfinfo")
    assert not pdfinfo.ok and pdfinfo.detail.startswith("missing")
    text = format_doctor(results)
    assert "All tools ready." not in text
    assert "pdfinfo" in text.splitlines()[-1]
