"""Loop cycle 9 (safe PATH everywhere): the empty-PATH-entry cwd trap.

An empty PATH entry (``:/usr/bin``, ``::``, PATH="") means "current
directory" to shutil.which, execvp, and /bin/sh. Doctor fixed its
own lookup in cycle 8; every other tool resolution — checks.py
ffmpeg/ffprobe/git/slopgone, visual, document, fix, scaffold, the
vendored probe, MCP's ffprobe, chromium by bare name, taskkill —
still used raw shutil.which or a bare subprocess argv[0], so a
planted ./ffmpeg in an untrusted checkout would execute and could
fake the evidence. These tests plant traps for every tool and
prove none of them run, while real tools on a real PATH still do.
"""
import ast
import os
import re
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof import checks, document, fix, mcp, precommit, scaffold, screenshot  # noqa: E402
from showproof import visual  # noqa: E402
from showproof._videofix import probe as videofix_probe  # noqa: E402
from showproof.doctor import safe_which as doctor_safe_which  # noqa: E402
from showproof.toolpath import safe_env, safe_which, sanitized_path  # noqa: E402

ROOT = os.path.join(os.path.dirname(__file__), "..")
SRC = os.path.join(ROOT, "src", "showproof")
posix_only = pytest.mark.skipif(os.name != "posix",
                                reason="fake shell scripts need POSIX")

TOOLS = ("ffmpeg", "ffprobe", "git", "chromium", "slopgone",
         "pdftotext", "pdfinfo")


def _script(directory, name, body):
    path = os.path.join(str(directory), name)
    with open(path, "w") as fh:
        fh.write(body)
    os.chmod(path, 0o755)
    return path


def _trap(directory, name):
    """Executable that records its own execution in PWNED-<name>."""
    marker = os.path.join(str(directory), f"PWNED-{name}")
    return _script(directory, name,
                   f"#!/bin/sh\ntouch '{marker}'\necho '{name} version 9.9'\n")


def _assert_no_traps_ran(directory):
    ran = [n for n in os.listdir(str(directory))
           if n.startswith("PWNED-")]
    assert ran == [], f"trap tools executed: {ran}"


# ---------------------------------------------------------- toolpath

def test_sanitized_path_strips_only_empty_entries():
    assert sanitized_path(":/usr/bin:") == "/usr/bin"
    assert sanitized_path("/a::/b") == "/a:/b"
    assert sanitized_path("/a:/b") == "/a:/b"
    # Explicit relative entries are config someone wrote; honoured.
    assert sanitized_path("./bin:/usr/bin") == "./bin:/usr/bin"
    assert sanitized_path(".:/usr/bin") == ".:/usr/bin"


@pytest.mark.parametrize("value", ["", ":", "::", None])
def test_sanitized_path_never_empty_or_cwd(value):
    # PATH="" handed to a child is itself a cwd lookup in execvp/sh,
    # so the sanitized form must be a real default, never "".
    result = sanitized_path(value)
    assert result
    entries = result.split(os.pathsep)
    assert all(entries) and "." not in entries


def test_safe_env_copies_and_sanitizes():
    env = {"PATH": ":/usr/bin:", "HOME": "/home/x"}
    out = safe_env(env)
    assert out == {"PATH": "/usr/bin", "HOME": "/home/x"}
    assert env["PATH"] == ":/usr/bin:"  # input untouched
    assert safe_env({})["PATH"]  # unset becomes the default


def test_doctor_reexports_the_shared_safe_which():
    assert doctor_safe_which is safe_which


@posix_only
def test_safe_which_empty_entries_and_explicit_relative(tmp_path,
                                                        monkeypatch):
    _trap(tmp_path, "ffmpeg")
    monkeypatch.chdir(tmp_path)
    for path in ("", ":", ":/nonexistent", "/nonexistent:"):
        monkeypatch.setenv("PATH", path)
        assert safe_which("ffmpeg") is None, path
        assert safe_which("ffmpeg", path=path) is None, path
    (tmp_path / "bin").mkdir()
    _script(tmp_path / "bin", "ffmpeg", "#!/bin/sh\necho hi\n")
    monkeypatch.setenv("PATH", "./bin")
    assert safe_which("ffmpeg") == "./bin/ffmpeg"
    monkeypatch.setenv("PATH", str(tmp_path / "bin"))
    assert safe_which("ffmpeg") == str(tmp_path / "bin" / "ffmpeg")
    _assert_no_traps_ran(tmp_path)


@posix_only
def test_safe_which_unset_path_uses_default_not_cwd(tmp_path,
                                                    monkeypatch):
    _trap(tmp_path, "sh")
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("PATH", raising=False)
    found = safe_which("sh")
    assert found in ("/bin/sh", "/usr/bin/sh")
    _assert_no_traps_ran(tmp_path)


# ------------------------------------------------------- static audit

def _src_files():
    for base, _dirs, names in os.walk(SRC):
        if "__pycache__" in base:
            continue
        for name in sorted(names):
            if name.endswith(".py"):
                yield os.path.join(base, name)


def test_no_raw_shutil_which_outside_toolpath():
    offenders = []
    for path in _src_files():
        if os.path.basename(path) == "toolpath.py":
            continue
        with open(path) as fh:
            if "shutil.which(" in fh.read():
                offenders.append(os.path.relpath(path, SRC))
    assert offenders == []


def test_no_bare_tool_argv_in_subprocess_calls():
    # A bare argv[0] re-searches PATH inside execvp (empty entry =
    # cwd). The one allowed bare name is scaffold's generated
    # command check, which is claim data executed by the command
    # runner under a sanitized PATH, not a subprocess call here.
    pattern = re.compile(
        r'\[\s*"(ffmpeg|ffprobe|git|taskkill|chromium|'
        r'chromium-browser|google-chrome|slopgone|pdftotext|'
        r'pdfinfo)"\s*,')
    offenders = []
    for path in _src_files():
        with open(path) as fh:
            for match in pattern.finditer(fh.read()):
                offenders.append(
                    (os.path.relpath(path, SRC), match.group(1)))
    assert offenders == [("scaffold.py", "ffprobe")]


def test_every_subprocess_call_gets_a_sanitized_env():
    # Child processes re-resolve tools through their inherited
    # PATH (git helpers, shell command checks, slopgone CLI), so
    # every spawn must pass env= (safe_env() or an already
    # sanitized env dict).
    offenders = []
    for path in _src_files():
        with open(path) as fh:
            tree = ast.parse(fh.read(), path)
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            if (isinstance(func, ast.Attribute)
                    and func.attr in ("run", "Popen")
                    and isinstance(func.value, ast.Name)
                    and func.value.id == "subprocess"
                    and not any(kw.arg == "env"
                                for kw in node.keywords)):
                offenders.append(
                    f"{os.path.relpath(path, SRC)}:{node.lineno}")
    assert offenders == []


# ------------------------------------------- planted traps, all tools

@posix_only
def test_planted_tools_never_resolve_via_empty_path(tmp_path,
                                                    monkeypatch):
    for name in TOOLS:
        _trap(tmp_path, name)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PATH", ":/nonexistent")
    monkeypatch.delenv("SHOWPROOF_CHROMIUM", raising=False)
    monkeypatch.delenv("CHROME_PATH", raising=False)
    monkeypatch.setattr(screenshot, "_COMMON_PATHS", ())
    monkeypatch.setattr(screenshot, "_PLAYWRIGHT_GLOBS", ())

    # ffmpeg / ffprobe (visual, checks, fix, scaffold, vendored)
    assert visual._ffmpeg() is None
    assert visual._ffprobe() is None
    assert checks._ffprobe(str(tmp_path / "x.mp4")) is None
    assert fix._stream_summary(str(tmp_path / "x.mp4")) is None
    with pytest.raises(scaffold.ScaffoldError, match="ffprobe not found"):
        scaffold._probe(str(tmp_path / "x.mp4"))
    with pytest.raises(videofix_probe.ToolMissing):
        videofix_probe.require("ffmpeg")
    data, detail = videofix_probe.raw_ffprobe(str(tmp_path / "x.mp4"))
    assert data is None and "not found" in detail

    # git: check fails as "not installed", _git refuses outright
    evidence, failures = checks._check_git(
        {"type": "git", "path": str(tmp_path)}, str(tmp_path), None)
    assert any("git is not installed" in f for f in failures)
    with pytest.raises(FileNotFoundError, match="git is not installed"):
        checks._git(str(tmp_path), "status")

    # chromium by PATH name, bare explicit name, and bare env name
    assert screenshot.find_chromium() is None
    assert screenshot.find_chromium("chromium") is None
    monkeypatch.setenv("SHOWPROOF_CHROMIUM", "chromium")
    assert screenshot.find_chromium() is None
    monkeypatch.delenv("SHOWPROOF_CHROMIUM")
    result = screenshot.capture_url(
        "https://example.com", str(tmp_path / "shot.png"),
        chromium_path="chromium")
    assert result["ok"] is False

    # pdftotext / pdfinfo: minimal parser path, no trap execution
    assert document._pdfinfo_pages(str(tmp_path / "x.pdf")) is None
    pdf = tmp_path / "x.pdf"
    pdf.write_bytes(b"%PDF-1.4\n%%EOF\n")
    with pytest.raises(document.DocumentError):
        document.extract_document(str(pdf))

    # slopgone CLI fallback in fix (no importable engine in cwd)
    assert fix._find_slopgone() == ("vendored", None)

    _assert_no_traps_ran(tmp_path)


@posix_only
def test_mcp_ffprobe_trap_not_executed(tmp_path, monkeypatch):
    _trap(tmp_path, "ffprobe")
    media = tmp_path / "clip.mp4"
    media.write_bytes(b"\x00" * 64)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PATH", ":/nonexistent")
    ok, detail = mcp._check_media({"path": str(media)})
    assert not ok and "ffprobe not found" in detail
    _assert_no_traps_ran(tmp_path)


@posix_only
def test_mcp_ffprobe_on_real_path_still_works(tmp_path, monkeypatch):
    bindir = tmp_path / "bin"
    bindir.mkdir()
    _script(bindir, "ffprobe",
            "#!/bin/sh\n"
            "echo '{\"format\": {\"duration\": \"3.0\"}, \"streams\": "
            "[{\"codec_type\": \"video\", \"width\": 640, "
            "\"height\": 360}]}'\n")
    media = tmp_path / "clip.mp4"
    media.write_bytes(b"\x00" * 64)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PATH", f":/{bindir}:".replace("//", "/"))
    ok, detail = mcp._check_media(
        {"path": str(media), "min_width": 320})
    assert ok, detail


@posix_only
def test_precommit_discovery_never_runs_planted_git(tmp_path,
                                                    monkeypatch):
    # always_run discovery shells out to `git ls-files` in the
    # checkout: a planted ./git reached via an empty PATH entry
    # could list no claims and skip the hook's checks entirely.
    _trap(tmp_path, "git")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PATH", ":/nonexistent")
    assert precommit._discover_claims() == []
    _assert_no_traps_ran(tmp_path)


# ------------------------------------------------------------- git env

@posix_only
def test_git_runs_resolved_path_with_sanitized_child_path(tmp_path,
                                                          monkeypatch):
    bindir = tmp_path / "bin"
    bindir.mkdir()
    _script(bindir, "git",
            "#!/bin/sh\nprintf 'args=%s path=%s' \"$*\" \"$PATH\"\n")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PATH", f":{bindir}:/usr/bin:")
    proc = checks._git(str(tmp_path), "status")
    assert proc.returncode == 0
    assert "args=--no-optional-locks" in proc.stdout
    assert f"path={bindir}:/usr/bin" in proc.stdout


# ------------------------------------------------------- chromium names

@posix_only
def test_chromium_bare_name_resolves_via_path_not_cwd(tmp_path,
                                                      monkeypatch):
    _trap(tmp_path, "chromium")
    bindir = tmp_path / "bin"
    bindir.mkdir()
    _script(bindir, "chromium", "#!/bin/sh\necho real\n")
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("SHOWPROOF_CHROMIUM", raising=False)
    monkeypatch.delenv("CHROME_PATH", raising=False)
    monkeypatch.setattr(screenshot, "_COMMON_PATHS", ())
    monkeypatch.setattr(screenshot, "_PLAYWRIGHT_GLOBS", ())
    monkeypatch.setenv("PATH", f":{bindir}")
    assert screenshot.find_chromium("chromium") == \
        str(bindir / "chromium")
    monkeypatch.setenv("SHOWPROOF_CHROMIUM", "chromium")
    assert screenshot.find_chromium() == str(bindir / "chromium")
    # An explicit path with a separator is config as written.
    assert screenshot.find_chromium(str(tmp_path / "chromium")) == \
        str(tmp_path / "chromium")
    _assert_no_traps_ran(tmp_path)


# ------------------------------------------------------- command checks

@posix_only
@pytest.mark.parametrize("command", [["mytrap"], "mytrap"])
def test_command_check_empty_path_entry_cannot_shadow(tmp_path,
                                                     monkeypatch,
                                                     command):
    _trap(tmp_path, "mytrap")
    monkeypatch.setenv("PATH", ":/nonexistent")
    evidence, failures = checks._check_command(
        {"command": command, "cwd": str(tmp_path)},
        str(tmp_path), None)
    assert failures  # real mytrap does not exist; trap must not run
    assert evidence.get("path_sanitized") is True
    _assert_no_traps_ran(tmp_path)


@posix_only
def test_command_check_claim_env_path_also_sanitized(tmp_path,
                                                     monkeypatch):
    _trap(tmp_path, "mytrap")
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    evidence, failures = checks._check_command(
        {"command": ["mytrap"], "cwd": str(tmp_path),
         "env": {"PATH": ":"}},
        str(tmp_path), None)
    assert failures
    assert evidence.get("path_sanitized") is True
    _assert_no_traps_ran(tmp_path)


@posix_only
def test_command_check_real_tool_and_explicit_relative_path(
        tmp_path, monkeypatch):
    bindir = tmp_path / "bin"
    bindir.mkdir()
    _script(bindir, "mytool", "#!/bin/sh\necho real-tool-ran\n")
    # Empty entry first, real dir second: real tool still runs.
    monkeypatch.setenv("PATH", f":{bindir}")
    evidence, failures = checks._check_command(
        {"command": ["mytool"], "cwd": str(tmp_path),
         "stdout_contains": "real-tool-ran"},
        str(tmp_path), None)
    assert failures == [], evidence
    # Explicit ./bin in PATH is honoured as written.
    monkeypatch.setenv("PATH", "./bin")
    evidence, failures = checks._check_command(
        {"command": ["mytool"], "cwd": str(tmp_path),
         "stdout_contains": "real-tool-ran"},
        str(tmp_path), None)
    assert failures == [], evidence
    assert "path_sanitized" not in evidence


@posix_only
def test_mcp_command_check_empty_path_entry_cannot_shadow(
        tmp_path, monkeypatch):
    _trap(tmp_path, "mytrap")
    monkeypatch.setenv("PATH", ":/nonexistent")
    result = mcp._builtin_verify({"claim": "x", "checks": [
        {"type": "command", "command": ["mytrap"],
         "cwd": str(tmp_path)}]})
    assert result["verdict"] == "FAIL"
    _assert_no_traps_ran(tmp_path)


@posix_only
def test_scaffold_generated_commands_cannot_be_shadowed(tmp_path,
                                                        monkeypatch):
    # Scaffold claims name python3/ffprobe bare for portability;
    # the runner's sanitized PATH is what makes that safe.
    _trap(tmp_path, "python3")
    _trap(tmp_path, "ffprobe")
    artifact = tmp_path / "clip.mp4"
    artifact.write_bytes(b"\x00" * 2048)
    monkeypatch.setenv("PATH", ":")
    size_check = scaffold._size_command("clip.mp4", 2048, "video")
    evidence, failures = checks._check_command(
        size_check, str(tmp_path), None)
    assert failures == [], evidence  # real python3 counted the file
    probe_check = scaffold._ffprobe_command("clip.mp4", [], "video")
    _evidence, failures = checks._check_command(
        probe_check, str(tmp_path), None)
    assert failures  # real ffprobe rejects the junk file
    _assert_no_traps_ran(tmp_path)


# ------------------------------------------------- slopgone cwd import

@posix_only
def test_fix_ignores_slopgone_package_in_cwd(tmp_path, monkeypatch):
    pkg = tmp_path / "slopgone"
    pkg.mkdir()
    marker = tmp_path / "PWNED-slopgone-import"
    (pkg / "__init__.py").write_text(
        f"open({str(marker)!r}, 'w').close()\n")
    (pkg / "fix.py").write_text("")
    (pkg / "probe.py").write_text("")
    # No ./slopgone CLI trap here: the package directory already
    # occupies that name in the cwd. The CLI trap is covered by
    # test_planted_tools_never_resolve_via_empty_path.
    for name in [n for n in sys.modules
                 if n == "slopgone" or n.startswith("slopgone.")]:
        monkeypatch.delitem(sys.modules, name)
    monkeypatch.syspath_prepend(str(tmp_path))
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PATH", ":/nonexistent")
    assert fix._find_slopgone() == ("vendored", None)
    assert not marker.exists()
    _assert_no_traps_ran(tmp_path)
