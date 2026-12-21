"""Windows/macOS path/shell/install simulation (refine Dec 20, w3).

SIMULATION ONLY: win32/darwin shapes are faked with monkeypatch /
platform arguments on this Linux host. Nothing here proves real
Windows or macOS behaviour; it pins that the spellings those
platforms produce (Store-stub sticky Python, cmd/PowerShell forms,
backslash paths, CRLF, case-insensitive twins, /private tmp,
no-glob wheel, PEP 668) classify and resolve like their POSIX
twins instead of evading detection or false-failing.
"""
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from showproof import toolpath  # noqa: E402
from showproof.checks import _parse_test_counts, run_check  # noqa: E402
from showproof.claim import load_claim, nfc_existing_path  # noqa: E402
from showproof.doctor import _install_hints  # noqa: E402
from showproof.draftclaim import _detect_runner  # noqa: E402
from showproof.fingerprint import _os_family  # noqa: E402
from showproof.provenance import classify_test_provenance  # noqa: E402
from showproof.report import _cwd_relative, shell_quote_path  # noqa: E402
from showproof.strength import (_command_family, _is_test_runner_command,
                                _program_name, _segments, _segment_class)
from showproof.toolpath import (apply_sticky_python, safe_env,
                                sticky_python_name)

ROOT = Path(__file__).resolve().parent.parent
WIN_ENV = {"Path": r"C:\Windows\system32;C:\Python312\Scripts"}


def _class(command):
    return [_segment_class(words) for _op, words in _segments(command)]


# ---------------------------------------------------------- sticky python

def test_sticky_python_windows_never_python3_store_stub():
    assert sticky_python_name(
        r"C:\Users\me\AppData\Local\Programs\Python\Python312"
        r"\python.exe", os_name="nt") == "python"
    assert sticky_python_name(
        r"C:\proj\.venv\Scripts\python.exe", os_name="nt") == "python"
    assert sticky_python_name(
        "/opt/homebrew/bin/python3.12", os_name="posix") == "python3"
    assert sticky_python_name(
        "/usr/bin/pythonw3", os_name="posix") == "python3"


def test_apply_sticky_python_versioned_and_spaced_heads():
    claim = {"checks": [
        {"command": " python3.12 -m pytest -q"},
        {"command": ["python3.11", "-m", "pytest"]},
        {"command": "python3 -c \"print('python3')\""},
    ]}
    apply_sticky_python(claim, name="python")
    assert claim["checks"][0]["command"] == " python -m pytest -q"
    assert claim["checks"][1]["command"] == ["python", "-m", "pytest"]
    # Only the head rewrites; the -c content is verbatim.
    assert claim["checks"][2]["command"] == \
        "python -c \"print('python3')\""


# ------------------------------------------------- program-name spellings

def test_program_name_windows_spellings():
    assert _program_name(r".venv\Scripts\python.exe") == "python"
    assert _program_name(r"C:\Python312\PYTHON.EXE") == "python"
    assert _program_name("pytest.exe") == "pytest"
    assert _program_name("npm.cmd") == "npm"
    assert _program_name("gradlew.bat") == "gradlew"
    assert _program_name("python3.12") == "python3"


def test_windows_forms_classify_like_posix_twins():
    # Print-only / collect-only evaded trivial detection in every
    # Windows spelling (unknown = unearned credit).
    for command in (
            'python.exe -c "print(1)"',
            r'.venv\Scripts\python.exe -c "print(1)"',
            '.venv/Scripts/python.exe -c "print(1)"',
            'py -3 -c "print(1)"',
            'py -3.12 -c "print(1)"',
            "pytest.exe --collect-only",
            r".venv\Scripts\pytest.exe --collect-only",
            "echo.exe hi",
            "call echo hi",
    ):
        assert _class(command) == ["trivial"], command
    for command in ("py -3 -m pytest -q", "python.exe -m pytest -q",
                    r".venv\Scripts\python.exe -m pytest -q"):
        assert _class(command) == ["meaningful"], command
        assert _command_family({"command": command}) == \
            ("runner", "pytest", ""), command
        assert _is_test_runner_command({"command": command}) is True
    assert _command_family({"command": "npm.cmd test"}) == \
        ("runner", "npm test", "")


def test_cmd_and_powershell_forms_recurse():
    assert _class("cmd /c echo hi") == ["trivial"]
    assert _class("cmd.exe /c exit 0") == ["trivial"]
    assert _class('powershell -Command "exit 0"') == ["trivial"]
    assert _class('pwsh -c "pytest -q"') == ["meaningful"]
    assert _command_family({"command": "cmd /c pytest -q"}) == \
        ("runner", "pytest", "")
    # PowerShell call operator + backslash head.
    assert _class(r"& .venv\Scripts\pytest.exe --collect-only") == \
        ["trivial"]


def test_posix_escapes_and_quoted_code_untouched_by_path_protection():
    # Quoted python code keeps its backslashes; only unquoted
    # path-shaped tokens are rewritten.
    segments = _segments(r"""python3 -c "print('a\b')" """)
    assert segments[0][1][-1] == r"print('a\b')"
    segments = _segments(r"grep -q 'file\.txt' out.txt")
    assert segments[0][1][2] == r"file\.txt"


# ------------------------------------------------------------- provenance

def test_provenance_windows_forms_verified(tmp_path):
    for command in ("py -3 -m pytest -q",
                    "python.exe -m pytest -q",
                    r".venv\Scripts\python.exe -m pytest -q",
                    ".venv/Scripts/python.exe -m pytest -q",
                    "pytest.exe -q",
                    "cmd /c pytest -q",
                    'powershell -Command "pytest -q"'):
        verdict = classify_test_provenance(
            {"command": command, "min_tests_passed": 1},
            str(tmp_path), dict(WIN_ENV), _parse_test_counts)
        assert verdict["status"] == "verified", (command, verdict)
        assert verdict["identified"] == {"pytest"}, command


def test_provenance_windows_path_not_workspace_local(tmp_path):
    # A Windows PATH split on ":" read as one relative entry, so
    # every bare runner was workspace-local identity.
    verdict = classify_test_provenance(
        {"command": "pytest -q", "min_tests_passed": 1},
        str(tmp_path), dict(WIN_ENV), _parse_test_counts)
    assert verdict["status"] == "verified", verdict
    # A genuinely relative Windows PATH entry still counts local.
    verdict = classify_test_provenance(
        {"command": "pytest -q", "min_tests_passed": 1},
        str(tmp_path), {"Path": r".;C:\Windows\system32"},
        _parse_test_counts)
    assert verdict["status"] != "verified", verdict


# ---------------------------------------------------------------- safe_env

def test_safe_env_collapses_duplicate_path_spellings_on_nt(monkeypatch):
    monkeypatch.setattr(os, "name", "nt")
    monkeypatch.setattr(os, "pathsep", ";")
    env = safe_env({"Path": r"C:\Windows\system32",
                    "PATH": r";;C:\evil"})
    spellings = [k for k in env if k.upper() == "PATH"]
    assert len(spellings) == 1
    assert "" not in env[spellings[0]].split(";")
    env = safe_env({"Path": r"C:\a;;C:\b"})
    assert env == {"Path": r"C:\a;C:\b"}


def test_safe_env_posix_keeps_case_distinct_keys():
    env = safe_env({"PATH": "/usr/bin::/bin", "Path": "x"})
    assert env["PATH"] == "/usr/bin:/bin"
    assert env["Path"] == "x"


# ------------------------------------------------------------- shell quote

def test_shell_quote_path_windows_double_quotes():
    assert shell_quote_path(r"C:\Users\me\claim.json", "nt") == \
        r"C:\Users\me\claim.json"
    assert shell_quote_path(r"C:\Users\me\my proj\claim.json",
                            "nt") == \
        r'"C:\Users\me\my proj\claim.json"'
    assert shell_quote_path("my proj/claim.json", "posix") == \
        "'my proj/claim.json'"


# ------------------------------------------------- case-insensitive twins

def test_case_twin_resolves_unique_match(tmp_path):
    (tmp_path / "README.md").write_text("hello\n")
    (tmp_path / "Src").mkdir()
    (tmp_path / "Src" / "App.py").write_text("x = 1\n")
    assert nfc_existing_path(str(tmp_path / "readme.md")) == \
        str(tmp_path / "README.md")
    assert nfc_existing_path(str(tmp_path / "src/app.py")) == \
        str(tmp_path / "Src" / "App.py")
    assert nfc_existing_path(str(tmp_path / "nope.md")) == \
        str(tmp_path / "nope.md")


def test_case_twin_ambiguous_spelling_stands(tmp_path):
    (tmp_path / "README.md").write_text("a\n")
    (tmp_path / "Readme.md").write_text("b\n")
    assert nfc_existing_path(str(tmp_path / "readme.md")) == \
        str(tmp_path / "readme.md")


def test_case_twin_exists_false_cannot_false_pass(tmp_path):
    (tmp_path / "SECRET.txt").write_text("s\n")
    result = run_check(
        {"type": "file", "path": "secret.txt", "exists": False},
        base_dir=str(tmp_path))
    assert not result.passed, \
        "case twin must not false-PASS exists:false"
    result = run_check(
        {"type": "text", "path": "secret.txt", "contains": "s"},
        base_dir=str(tmp_path))
    assert result.passed, result.failures


# ------------------------------------------------------------ CRLF / BOM

def test_claim_file_crlf_and_bom_loads(tmp_path):
    claim = {"task": "t", "claim": "c", "checks": [
        {"type": "file", "path": "x.txt", "exists": True}]}
    raw = json.dumps(claim).replace("\n", "\r\n")
    path = tmp_path / "claim.json"
    path.write_bytes(b"\xef\xbb\xbf" + raw.replace(
        "},", "},\r\n").encode("utf-8"))
    loaded = load_claim(str(path))
    assert loaded.checks[0]["path"] == "x.txt"


def test_crlf_command_string_masking_still_seen():
    # CRLF line ending is a separator: pytest then exit 0 masks.
    segments = _segments("pytest -q\r\nexit 0")
    assert [op for op, _w in segments] == [None, ";"]
    assert _class("pytest -q\r\nexit 0")[-1] == "trivial"


# ------------------------------------------------------- macOS /private

def test_private_tmp_symlink_cwd_relative(tmp_path):
    # macOS: /tmp -> /private/tmp, so a path spelled through the
    # symlink and a cwd spelled resolved (or vice versa) are the
    # same directory. Simulated with a local symlink pair.
    real = tmp_path / "private" / "work"
    real.mkdir(parents=True)
    link = tmp_path / "work-link"
    link.symlink_to(real, target_is_directory=True)
    assert _cwd_relative(str(link / "claim.json"),
                         str(real)) == "claim.json"
    assert _cwd_relative(str(real / "claim.json"),
                         str(link)) == "claim.json"


def test_doctor_hints_and_fingerprint_per_platform():
    assert "brew" in _install_hints("darwin")["ffmpeg"]
    assert "choco" in _install_hints("win32")["ffmpeg"]
    assert "apt" in _install_hints("linux")["ffmpeg"]
    assert _os_family("win32") == "windows"
    assert _os_family("darwin") == "darwin"


# ------------------------------------------------------------ install sim

def test_install_windows_no_glob_wheel_and_pep668_venv_forms():
    workflow = (ROOT / "skills/showproof/recipes/workflow.md") \
        .read_text(encoding="utf-8")
    assert r".\showproof-<version>-py3-none-any.whl" in workflow
    assert "showproof-*.whl" not in workflow
    assert "externally-managed-environment" in workflow
    assert "python -m venv .venv" in workflow
    install = (ROOT / "docs/install.md").read_text(encoding="utf-8")
    # PowerShell block: ';' separators, no POSIX source/&& forms.
    ps_block = install.split("```powershell")[1].split("```")[0]
    assert "&&" not in ps_block
    assert "source " not in ps_block
    assert r".venv\Scripts\python.exe -m pip install --no-index .\showproof-<version>-py3-none-any.whl" in ps_block


def test_draft_runner_quotes_spaced_test_paths(tmp_path):
    (tmp_path / "pyproject.toml").write_text("[project]\n")
    command, runner = _detect_runner(
        str(tmp_path), ["tests/my test_file.py"])
    assert runner == "pytest"
    assert '"tests/my test_file.py"' in command
    assert command.startswith(sticky_python_name() + " -m pytest")
