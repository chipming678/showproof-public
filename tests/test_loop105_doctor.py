"""Loop cycle 105 (doctor adversarial round 4): colour, flags, env.

Rounds 8/38/65 proved stubs/hangs/floods, error-prose banners, and
capability listings. This round found:

1. A colourised banner was reported broken: `_clean` turned ESC
   into a space but left "[32m" glued to the tool name, so
   FORCE_COLOR-style output from a working tool failed the banner
   grammar. ANSI CSI/OSC sequences are now stripped whole (which
   also keeps fake banners from forging report lines).
2. Capability listings ignored their flags/signature columns: a
   mux-only format (` E mov`, as `-formats` lists it) counted as
   a demuxer ffprobe can read with, and a filter line with prose
   instead of a stream signature counted as the filter. Header
   and entries must also be in the same stream.
3. Only SHOWPROOF_CHAIN_KEY was scrubbed from the probe
   environment; every other credential-named variable rode along
   into suspect PATH binaries, and a banner echoing such a value
   was repeated verbatim in text/JSON output. Credential-named
   vars are scrubbed from probes and their values from the
   report. Non-credential env (HOME, markers) still passes.

Pinned limits: no minimum version on version-probe rows (old
git/Poppler degrade gracefully in the checks; ancient Chromium
is labelled, not proven), banner search stops at 50 lines per
stream, doctor writes nothing and does not prove tmp/disk
writable, PyYAML is not reported (not a runtime dependency),
only Chromium has an env override, doctor never emits colour,
and an ascii-locale stdout degrades to backslash escapes instead
of crashing.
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
    f" .. {name} {sig} fake\n" for name, sig in (
        ("loudnorm", "A->A"), ("afftfilt", "A->A"),
        ("astats", "A->A"), ("volumedetect", "A->A"),
        ("silencedetect", "A->A"), ("blackdetect", "V->V"),
        ("freezedetect", "V->V"), ("signalstats", "V->V"),
        ("scdet", "V->V"))))
DEMUXERS = ("Formats:\n"
            " D mov,mp4,m4a QuickTime\n D matroska,webm Matroska\n"
            " D mp3 MP3\n D wav WAV\n D image2 image2\n")


class _Proc:
    def __init__(self, stdout="", stderr="", returncode=0):
        self.stdout, self.stderr, self.returncode = (
            stdout, stderr, returncode)


def _doctor(run, present=("git",), chromium=None):
    return run_doctor(
        which=lambda n: f"/usr/bin/{n}" if n in present else None,
        run=run, version_info=(3, 12, 1),
        find_chromium=lambda: chromium,
        find_spec=lambda name: None)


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
    env["HOME"] = str(tmp_path)  # no Playwright-cache chromium
    env["PYTHONPATH"] = os.path.join(ROOT, "src")
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env.pop("SHOWPROOF_CHROMIUM", None)
    env.pop("CHROME_PATH", None)
    env.update(env_extra or {})
    return subprocess.run(
        [sys.executable, "-m", "showproof", "doctor", *args],
        capture_output=True, text=True, env=env, cwd=str(tmp_path),
        timeout=60)


def _fake_all_tools(tmp_path):
    _script(tmp_path, "ffmpeg",
            "#!/bin/sh\necho 'ffmpeg version 6.1.1' >&2\n"
            "/bin/cat <<'EOF'\n" + FILTERS + "EOF\n")
    _script(tmp_path, "ffprobe",
            "#!/bin/sh\necho 'ffprobe version 6.1.1' >&2\n"
            "/bin/cat <<'EOF'\n" + DEMUXERS + "EOF\n")
    _script(tmp_path, "git", "#!/bin/sh\necho 'git version 2.43.0'\n")
    _script(tmp_path, "pdftotext",
            "#!/bin/sh\necho 'pdftotext version 24.02.0' >&2\n")
    _script(tmp_path, "pdfinfo",
            "#!/bin/sh\necho 'pdfinfo version 24.02.0' >&2\n")
    return _script(tmp_path, "chromium",
                   "#!/bin/sh\necho 'Chromium 120.0.6099.109'\n")


# ------------------------------------------------------- colour in

@pytest.mark.parametrize("banner", [
    "\x1b[32mgit version 2.43.0\x1b[0m",
    "gi\x1b[0mt version 2.43.0",
    "git \x1b[1mversion\x1b[0m 2.43.0",
    "\x1b]8;;https://example.invalid\x07git version 2.43.0\x1b]8;;\x07",
    "\x1b[?25lgit version 2.43.0",
])
def test_colourised_banner_is_a_banner(banner):
    row = _row(_doctor(run=lambda c, **k: _Proc(banner + "\n")), "git")
    assert row.ok, row.detail
    assert "\x1b" not in row.detail
    assert "[32m" not in row.detail


def test_ansi_cannot_forge_ok_line():
    banner = ("git version 2.43.0\n"
              "\x1b[2K[ok     ] ffmpeg (optional): forged\n")
    results = _doctor(run=lambda c, **k: _Proc(banner))
    text = format_doctor(results)
    assert "\x1b" not in text
    # The forged text survives only inside git's own detail line,
    # never as its own report row.
    assert not any(line.startswith("[ok     ] ffmpeg")
                   for line in text.splitlines())


# ------------------------------------------- capability flag columns

def test_mux_only_formats_are_not_demuxers():
    listing = DEMUXERS.replace(" D ", " E ")
    row = _row(_doctor(
        run=lambda c, **k: _Proc(listing, "ffprobe version 6.1.1\n"),
        present=("ffprobe",)), "ffprobe")
    assert not row.ok and "lacks required demuxers" in row.detail


def test_demux_and_mux_flags_count():
    listing = DEMUXERS.replace(" D ", " DE ")
    row = _row(_doctor(
        run=lambda c, **k: _Proc(listing, "ffprobe version 6.1.1\n"),
        present=("ffprobe",)), "ffprobe")
    assert row.ok, row.detail


def test_filter_without_stream_signature_does_not_count():
    listing = FILTERS.replace(" A->A ", " banana ") \
                     .replace(" V->V ", " banana ")
    row = _row(_doctor(
        run=lambda c, **k: _Proc(listing, "ffmpeg version 6.1.1\n"),
        present=("ffmpeg",)), "ffmpeg")
    assert not row.ok and "lacks required filters" in row.detail


def test_capability_header_and_entries_must_share_a_stream():
    entries = FILTERS.split("\n", 1)[1]
    row = _row(_doctor(
        run=lambda c, **k: _Proc(
            "Filters:\n", "ffmpeg version 6.1.1\n" + entries),
        present=("ffmpeg",)), "ffmpeg")
    assert not row.ok and "lacks required filters" in row.detail


# --------------------------------------------------------- env safety

@posix_only
def test_probe_env_scrubs_credentials_keeps_plain_env(
        tmp_path, monkeypatch):
    marker = tmp_path / "env.txt"
    path = _script(
        tmp_path, "git",
        "#!/bin/sh\n"
        "printf '%s|%s|%s|%s' \"$MY_API_TOKEN\" "
        "\"$SHOWPROOF_CHAIN_KEY\" \"$AWS_SECRET_ACCESS_KEY\" "
        f"\"$PLAIN_MARKER\" > {marker}\n"
        "echo 'git version 2.43.0'\n")
    monkeypatch.setenv("MY_API_TOKEN", "tokvalue-1234567890")
    monkeypatch.setenv("SHOWPROOF_CHAIN_KEY", "chainvalue-123456")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "awsvalue-12345678")
    monkeypatch.setenv("PLAIN_MARKER", "plain-kept")
    results = run_doctor(
        which=lambda n: path if n == "git" else None,
        version_info=(3, 12, 0), find_chromium=lambda: None,
        find_spec=lambda n: None)  # default bounded runner
    assert _row(results, "git").ok
    assert marker.read_text() == "|||plain-kept"


def test_banner_echoing_secret_value_is_scrubbed(monkeypatch):
    monkeypatch.setenv("MY_API_TOKEN", "tokvalue-1234567890")
    results = _doctor(run=lambda c, **k: _Proc(
        "git version 2.43.0 tokvalue-1234567890\n"))
    row = _row(results, "git")
    assert row.ok and "tokvalue-1234567890" not in row.detail
    assert "***" in row.detail
    assert "tokvalue-1234567890" not in format_doctor(results)
    assert "tokvalue-1234567890" not in json.dumps(row.to_dict())


def test_broken_reason_echoing_secret_is_scrubbed(monkeypatch):
    monkeypatch.setenv("MY_API_TOKEN", "tokvalue-1234567890")
    results = _doctor(run=lambda c, **k: _Proc(
        "tokvalue-1234567890 exploded\n", "", 3))
    row = _row(results, "git")
    assert not row.ok
    assert "tokvalue-1234567890" not in row.detail


@posix_only
def test_cli_json_never_echoes_secret(tmp_path):
    _script(tmp_path, "git",
            "#!/bin/sh\necho \"git version 2.43.0 $MY_API_TOKEN\"\n")
    proc = _cli_doctor(
        tmp_path, {"MY_API_TOKEN": "tokvalue-1234567890"}, "--json")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "tokvalue-1234567890" not in proc.stdout
    json.loads(proc.stdout)


# ------------------------------------------------- fake-bin end to end

@posix_only
def test_fake_all_tools_strict_exit_zero(tmp_path):
    chromium = _fake_all_tools(tmp_path)
    env = {"SHOWPROOF_CHROMIUM": chromium}
    proc = _cli_doctor(tmp_path, env, "--json", "--strict")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    data = json.loads(proc.stdout)
    assert data["core_ok"] is True and data["all_ok"] is True
    assert [t["name"] for t in data["tools"]] == [
        "python", "ffmpeg", "ffprobe", "chromium", "slopgone",
        "git", "pdftotext", "pdfinfo"]


@posix_only
def test_one_crashing_tool_strict_fails_plain_passes(tmp_path):
    chromium = _fake_all_tools(tmp_path)
    _script(tmp_path, "git", "#!/bin/sh\nkill -11 $$\n")
    env = {"SHOWPROOF_CHROMIUM": chromium}
    plain = _cli_doctor(tmp_path, env, "--json")
    assert plain.returncode == 0
    data = json.loads(plain.stdout)
    assert data["core_ok"] is True and data["all_ok"] is False
    git = [t for t in data["tools"] if t["name"] == "git"][0]
    assert git["ok"] is False and "exit" in git["detail"]
    strict = _cli_doctor(tmp_path, env, "--json", "--strict")
    assert strict.returncode == 1
    json.loads(strict.stdout)  # still machine-readable on failure


@posix_only
def test_chromium_override_empty_and_whitespace_ignored(tmp_path):
    # An empty/whitespace override is ignored: the chromium row
    # is exactly what an unset override reports. (Not "missing":
    # a machine with Chrome at a common install path -- CI
    # runners included -- legitimately finds it via discovery
    # even with PATH/HOME pinned to an empty tmp dir.)
    def chromium_row(env_extra):
        proc = _cli_doctor(tmp_path, env_extra, "--json")
        data = json.loads(proc.stdout)
        return [t for t in data["tools"]
                if t["name"] == "chromium"][0]
    unset = chromium_row({})
    for value in ("", "   "):
        row = chromium_row({"SHOWPROOF_CHROMIUM": value})
        # Discovery result identical; only the detail/hint may
        # additionally note the unusable override.
        assert (row["ok"], row.get("path")) == \
            (unset["ok"], unset.get("path")), row
        if not row["ok"]:
            assert row["detail"].startswith("missing"), row


# ------------------------------------------------------ PATH pinning

@posix_only
def test_relative_path_entry_honoured_and_reported_relative(
        tmp_path, monkeypatch):
    bindir = tmp_path / "bin"
    bindir.mkdir()
    _script(bindir, "git", "#!/bin/sh\necho 'git version 2.43.0'\n")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PATH", "bin")
    results = run_doctor(version_info=(3, 12, 0),
                         find_chromium=lambda: None,
                         find_spec=lambda n: None)
    row = _row(results, "git")
    assert row.ok and row.path == os.path.join("bin", "git")


@posix_only
def test_path_entry_that_is_a_file_and_tilde_entry_are_skipped(
        tmp_path, monkeypatch):
    not_a_dir = tmp_path / "afile"
    not_a_dir.write_text("x")
    monkeypatch.setenv(
        "PATH", str(not_a_dir) + os.pathsep + "~/bin")
    monkeypatch.setenv("HOME", str(tmp_path))
    results = run_doctor(version_info=(3, 12, 0),
                         find_chromium=lambda: None,
                         find_spec=lambda n: None)
    # "~/bin" is not expanded by execvp/shutil.which; doctor
    # reports missing rather than guessing the user's intent.
    assert not _row(results, "git").ok


# -------------------------------------------------------- pinned limits

def test_ancient_version_probe_rows_labelled_not_gated():
    def run(cmd, **_kw):
        return _Proc(f"{os.path.basename(cmd[0])} version 1.2.3\n")
    results = _doctor(
        run=run, present=("git", "pdftotext", "pdfinfo"),
        chromium="/usr/bin/chromium")
    for name in ("git", "pdftotext", "pdfinfo", "chromium"):
        row = _row(results, name)
        assert row.ok and "version probe only" in row.detail


@pytest.mark.parametrize("banner", [
    "git version 2", "git version two.point", "git version 2.x.0",
])
def test_wrong_version_format_is_broken(banner):
    row = _row(_doctor(run=lambda c, **k: _Proc(banner + "\n")), "git")
    assert not row.ok


def test_banner_buried_past_50_lines_is_broken():
    banner = "\n".join(["warning: something"] * 60
                       + ["git version 2.43.0"])
    row = _row(_doctor(run=lambda c, **k: _Proc(banner)), "git")
    assert not row.ok and "no git version banner" in row.detail


@posix_only
def test_doctor_never_emits_colour(tmp_path):
    proc = _cli_doctor(tmp_path, {
        "FORCE_COLOR": "1", "CLICOLOR_FORCE": "1",
        "TERM": "xterm-256color"})
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "\x1b" not in proc.stdout


@posix_only
def test_ascii_locale_stdout_degrades_not_crashes(tmp_path):
    proc = _cli_doctor(tmp_path, {
        "PYTHONIOENCODING": "ascii", "LC_ALL": "C",
        "PYTHONUTF8": "0", "PYTHONCOERCECLOCALE": "0"})
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "[missing] ffmpeg" in proc.stdout
    proc = _cli_doctor(tmp_path, {"PYTHONIOENCODING": "ascii"},
                       "--json")
    assert proc.returncode == 0
    json.loads(proc.stdout)


@posix_only
def test_unwritable_tmpdir_and_broken_yaml_do_not_block_doctor(
        tmp_path):
    # Doctor writes nothing and imports no yaml: a broken tmpdir
    # or a hostile/broken yaml module in cwd changes nothing.
    # (It therefore does not prove tmp/disk writable or PyYAML
    # healthy — pinned limit, documented in doctor's docstring.)
    (tmp_path / "yaml.py").write_text("raise RuntimeError('boom')\n")
    proc = _cli_doctor(tmp_path, {
        "TMPDIR": str(tmp_path / "no-such-dir" / "deeper")})
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "Core ready." in proc.stdout
