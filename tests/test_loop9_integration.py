"""Loop cycle 9 (integration breakage): cross-worker seams.

Two reported breakages, both one worker's change landing under
another worker's test:

- toolpath (safe PATH) added ``from .toolpath import ...`` to
  visual.py, which test_visual.py loads by file path with no
  package context -- collection died on the relative import.
  visual.py/document.py now fall back to loading the sibling
  toolpath.py by path; mcp.py's older fallback
  (``from toolpath import ...``) only worked run-as-script and
  died the same way when loaded by path. All three standalone
  loads are pinned here, in a subprocess so package state from
  the rest of the suite cannot mask a missing fallback.
- The loop5 image rewrite changed diff failure wording
  ("no readable dimensions" -> "could not read image
  dimensions", "too large to diff" -> "too large to decode
  safely"); test_loop3_git's assertions are synced there.
"""
import os
import subprocess
import sys

SRC = os.path.join(os.path.dirname(__file__), "..", "src", "showproof")

_LOAD = """
import importlib.util, os, sys
name = sys.argv[1]
spec = importlib.util.spec_from_file_location(
    name, os.path.join(sys.argv[2], name + ".py"))
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
# The fallback must be the real safe lookup: empty PATH entry
# means cwd, and cwd holds a planted ./ffmpeg trap.
assert mod.safe_which("ffmpeg") is None, mod.safe_which("ffmpeg")
assert ":/nonexistent" not in mod.safe_env()["PATH"]
print(name, "standalone ok")
"""


def _standalone_load(name, tmp_path):
    trap = tmp_path / "ffmpeg"
    trap.write_text("#!/bin/sh\necho trap\n")
    trap.chmod(0o755)
    env = {**os.environ, "PATH": ":/nonexistent"}
    proc = subprocess.run(
        [sys.executable, "-c", _LOAD, name, os.path.abspath(SRC)],
        capture_output=True, text=True, cwd=str(tmp_path), env=env,
        timeout=60)
    assert proc.returncode == 0, proc.stderr
    assert f"{name} standalone ok" in proc.stdout


def test_visual_standalone_load(tmp_path):
    _standalone_load("visual", tmp_path)


def test_document_standalone_load(tmp_path):
    _standalone_load("document", tmp_path)


def test_mcp_standalone_load(tmp_path):
    _standalone_load("mcp", tmp_path)
