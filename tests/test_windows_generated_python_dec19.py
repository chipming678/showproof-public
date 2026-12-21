"""Generated-claim Python head + pip hint (bug-hunt round 2).

Round 1 labelled ``python3`` in skill/docs, but the claims
showproof itself generates still hardcoded it: templates,
scaffold recounts, draft-claim's pytest command and the default
``init`` claim all wrote ``python3 ...``, which on Windows is
often a Microsoft Store stub, so a freshly generated claim
failed before proving anything. The missing-module pip hint
likewise always said ``python3 -m pip install`` even when the
command that ran was ``python``/``py -3``/a venv interpreter.
README had no Windows install/claim form at all.
"""
import copy
import json
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
from showproof import draftclaim, scaffold, templates  # noqa: E402
from showproof.checks import _pip_hint_interpreter  # noqa: E402
from showproof.templates import TEMPLATE_NAMES, get_template  # noqa: E402
from showproof.toolpath import (  # noqa: E402
    apply_sticky_python, sticky_python_name)

ROOT = os.path.join(os.path.dirname(__file__), "..")


def _commands(claim):
    return [c["command"] for c in claim["checks"]
            if c.get("type") == "command"]


def _heads(claim):
    heads = []
    for command in _commands(claim):
        heads.append(command[0] if isinstance(command, list)
                     else command.split(None, 1)[0])
    return heads


class TestStickyPythonName:
    def test_windows_is_python_never_python3_or_exe(self):
        for exe in (r"C:\Users\x\.venv\Scripts\python.exe",
                    r"C:\Python312\python3.exe",
                    r"C:\Python312\pythonw.exe",
                    r"C:\tools\showproof.exe", ""):
            assert sticky_python_name(exe, "nt") == "python", exe

    def test_posix_is_python3_never_bare_python_or_versioned(self):
        # A venv's bare `python` may not exist in a command
        # check's fresh shell; python3.12 is not a recognised
        # program name for strength/provenance either.
        for exe in ("/usr/bin/python3.12", "/home/x/.venv/bin/python",
                    "/usr/bin/pythonw", "/opt/pypy/bin/pypy3",
                    "/usr/bin/python2.7", ""):
            assert sticky_python_name(exe, "posix") == "python3", exe

    def test_no_absolute_path_or_home_leak(self):
        for exe, os_name in ((r"C:\Users\secret\python.exe", "nt"),
                             ("/home/secret/bin/python", "posix")):
            name = sticky_python_name(exe, os_name)
            assert "/" not in name and "\\" not in name
            assert "secret" not in name


class TestApplyStickyPython:
    def test_rewrites_only_leading_token(self):
        claim = {"checks": [
            {"type": "command",
             "command": "python3 -m pytest -q"},
            {"type": "command",
             "command": ["python3", "-c", "print('python3')"]},
            {"type": "command", "command": "echo python3"},
            {"type": "command", "command": "python3x -m pytest"},
            {"type": "file", "path": "python3.txt"},
        ]}
        apply_sticky_python(claim, name="python")
        assert claim["checks"][0]["command"] == "python -m pytest -q"
        assert claim["checks"][1]["command"] == [
            "python", "-c", "print('python3')"]
        assert claim["checks"][2]["command"] == "echo python3"
        assert claim["checks"][3]["command"] == "python3x -m pytest"

    def test_posix_name_is_noop(self):
        claim = {"checks": [{"type": "command",
                             "command": "python3 -m pytest"}]}
        before = copy.deepcopy(claim)
        assert apply_sticky_python(claim, name="python3") == before


class TestGeneratorsRouteThroughSticky:
    """Windows cannot be simulated by flipping os.name (shared
    module state), so pin the routing: every generator must pass
    its claim through apply/sticky, and the rewrite itself is
    proven above with name="python"."""

    def test_every_template_rewrites_to_windows_python(self):
        for name in TEMPLATE_NAMES:
            claim = apply_sticky_python(
                copy.deepcopy(templates._TEMPLATES[name]),
                name="python")
            assert "python3" not in _heads(claim), name
            # The handed-out template on this OS uses this OS's
            # sticky head and never leaks an interpreter path.
            for head in _heads(get_template(name)):
                assert "\\" not in head and "/" not in head \
                    or head.startswith("REPLACE_ME"), (name, head)

    def test_generator_sources_route_through_sticky(self):
        for rel in ("src/showproof/templates.py",
                    "src/showproof/scaffold.py",
                    "src/showproof/cli.py"):
            with open(os.path.join(ROOT, rel),
                      encoding="utf-8") as fh:
                assert "apply_sticky_python(" in fh.read(), rel
        with open(os.path.join(ROOT, "src/showproof/draftclaim.py"),
                  encoding="utf-8") as fh:
            assert "sticky_python_name()" in fh.read()

    def test_scaffold_recount_head_rewrites(self, tmp_path,
                                            monkeypatch):
        real = scaffold.apply_sticky_python
        monkeypatch.setattr(
            scaffold, "apply_sticky_python",
            lambda claim: real(claim, name="python"))
        artifact = tmp_path / "data.csv"
        artifact.write_text(
            "name,score\nalpha,1\nbeta,2\ngamma,3\ndelta,4\n",
            encoding="utf-8")
        claim = scaffold.scaffold_from_artifact(
            str(artifact), task="dataset exported")
        assert _heads(claim), "scaffold lost its recount command"
        assert "python3" not in _heads(claim)
        assert "python" in _heads(claim)

    def test_draft_runner_head_is_sticky(self, tmp_path,
                                         monkeypatch):
        monkeypatch.setattr(draftclaim, "sticky_python_name",
                            lambda: "python")
        (tmp_path / "pyproject.toml").write_text(
            "[project]\nname='x'\n", encoding="utf-8")
        command, runner = draftclaim._detect_runner(
            str(tmp_path), ["tests/test_app.py"])
        assert runner == "pytest"
        assert command == "python -m pytest tests/test_app.py -q"


class TestPipHintInterpreter:
    def test_echoes_the_interpreter_the_command_called(self):
        cases = {
            "python -m pytest -q": "python",
            "python3 -m pytest -q": "python3",
            "python3.12 -m pytest": "python3.12",
            "py -3 -m pytest": "py -3",
            "py -3.12 -m pytest": "py -3.12",
            "py -m pytest": "py -3",
            ".venv/Scripts/python.exe -m pytest":
                ".venv/Scripts/python.exe",
            r".venv\Scripts\python.exe -m pytest":
                r".venv\Scripts\python.exe",
            # Absolute/outside paths are redacted in receipts;
            # the hint names the bare basename instead.
            "/home/x/.venv/bin/python -m pytest": "python",
            r"C:\Users\x\.venv\Scripts\python.exe -m pytest":
                "python",
            "../.venv/bin/python -m pytest": "python",
        }
        for command, want in cases.items():
            assert _pip_hint_interpreter(command) == want, command
        assert _pip_hint_interpreter(
            ["python", "-m", "pytest"]) == "python"
        assert _pip_hint_interpreter(
            ["py", "-3", "-m", "pytest"]) == "py -3"

    def test_fallback_is_platform_sticky_not_hardcoded_python3(self):
        for command in ("pytest -q", "uv run pytest", "", None,
                        '"C:\\Program Files\\Python\\python.exe" '
                        "-m pytest"):
            assert _pip_hint_interpreter(
                command, os_name="nt") == "python", command
            assert _pip_hint_interpreter(
                command, os_name="posix") == "python3", command

    def test_hint_names_real_interpreter_end_to_end(self, tmp_path):
        claim = {"task": "t", "claim": "c", "checks": [{
            "type": "command",
            "command": f"{sys.executable} -m "
                       "showproof_missing_mod_xyz -q",
            "expect_exit": 0}]}
        (tmp_path / "claim.json").write_text(
            json.dumps(claim), encoding="utf-8")
        env = dict(os.environ, PYTHONPATH=os.path.join(ROOT, "src"))
        proc = subprocess.run(
            [sys.executable, "-m", "showproof", "check", "claim.json"],
            cwd=tmp_path, env=env, capture_output=True, text=True,
            timeout=60)
        assert proc.returncode == 1
        # sys.executable is an absolute path: receipts redact it,
        # so the hint must name its bare basename, never the
        # redacted placeholder or the home path itself.
        base = os.path.basename(sys.executable)
        assert (f"`{base} -m pip install "
                "showproof_missing_mod_xyz`") in proc.stdout
        assert "<outside working directory> -m pip" \
            not in proc.stdout


class TestReadmeWindows:
    def _readme(self):
        with open(os.path.join(ROOT, "README.md"),
                  encoding="utf-8") as fh:
            return fh.read()

    def test_windows_install_and_claim_forms(self):
        readme = self._readme()
        flat = re.sub(r"\s+", " ", readme)
        assert readme.count("```powershell") >= 2
        assert r".venv\Scripts\python.exe -m pip install ." in readme
        assert r".venv\Scripts\showproof.exe doctor" in readme
        assert "Microsoft Store stub" in flat
        # The old one-line comment could not rescue the POSIX line.
        assert r"# Windows: .venv\Scripts\activate" not in readme
        # Claim example carries its Windows head + forward slashes.
        assert '"command": "python -m unittest' in flat
        assert ".venv/Scripts/python.exe -m unittest" in flat
