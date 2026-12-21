"""Loop-1 perf/packaging guards: lazy package import, parallel doctor
probes, sdist manifest completeness, entry-point declarations.

The lazy-import test runs in a subprocess because this process may
already have showproof.checks loaded by another test module.
"""
import os
import subprocess
import sys
import threading

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

ROOT = os.path.join(os.path.dirname(__file__), "..")


def _py(code):
    env = dict(os.environ)
    env["PYTHONPATH"] = os.path.join(ROOT, "src")
    return subprocess.run([sys.executable, "-c", code], capture_output=True,
                          text=True, env=env, timeout=60)


def test_import_showproof_is_lazy():
    proc = _py(
        "import sys, showproof\n"
        "assert showproof.__version__\n"
        "heavy = [m for m in ('showproof.checks', 'showproof.claim',"
        " 'showproof.explain', 'showproof.fix', 'urllib.request')"
        " if m in sys.modules]\n"
        "assert not heavy, heavy\n")
    assert proc.returncode == 0, proc.stdout + proc.stderr


def test_lazy_public_api_still_resolves_and_caches():
    proc = _py(
        "import showproof\n"
        "from showproof import Claim, run_checks, proof_strength\n"
        "assert showproof.Claim is Claim\n"
        "assert callable(run_checks) and callable(proof_strength)\n"
        "assert set(showproof.__all__) <= set(dir(showproof))\n"
        "try:\n"
        "    showproof.no_such_name\n"
        "except AttributeError:\n"
        "    pass\n"
        "else:\n"
        "    raise AssertionError('missing attr did not raise')\n")
    assert proc.returncode == 0, proc.stdout + proc.stderr


def test_doctor_probes_run_concurrently_in_order():
    from showproof.doctor import run_doctor

    barrier = threading.Barrier(6, timeout=10)

    class _Proc:
        returncode = 0

        def __init__(self, stdout, stderr=""):
            self.stdout = stdout
            self.stderr = stderr

    filters = ("Filters:\n" + "".join(
        f" .. {name} A->A fake\n" for name in (
            "loudnorm", "afftfilt", "astats", "volumedetect",
            "silencedetect", "blackdetect", "freezedetect",
            "signalstats", "scdet", "ass")))
    demuxers = ("Formats:\n"
                " D mov,mp4 QuickTime\n D matroska,webm Matroska\n"
                " D mp3 MP3\n D wav WAV\n D image2 image2\n")
    encoders = ("Encoders:\n"
                " V..... libx264 fake\n A..... aac fake\n")

    def run(cmd, **_kw):
        # ffmpeg, ffprobe, chromium, git, pdftotext, pdfinfo in flight at
        # once; a sequential doctor deadlocks here and times out.
        # ffmpeg/ffprobe capability listings ride the same spawn.
        # The ffmpeg row's second spawn (-encoders, fix-capability
        # note) runs after its -filters spawn in the same thread,
        # so it is not part of the concurrent wave.
        banner = f"{os.path.basename(cmd[0])} version 1.0\n"
        if "-encoders" in cmd:
            return _Proc(encoders, stderr=banner)
        barrier.wait()
        if "-filters" in cmd:
            return _Proc(filters, stderr=banner)
        if "-demuxers" in cmd:
            return _Proc(demuxers, stderr=banner)
        return _Proc(banner)

    results = run_doctor(
        which=lambda n: f"/usr/bin/{n}" if n != "slopgone" else None,
        run=run, version_info=(3, 12, 0),
        find_chromium=lambda: "/usr/bin/chromium",
        find_spec=lambda n: None)
    assert [r.name for r in results] == [
        "python", "ffmpeg", "ffprobe", "chromium", "slopgone", "git",
        "pdftotext", "pdfinfo"]
    assert all(r.ok for r in results)


def test_manifest_ships_action_hooks_workflows_and_example_media():
    with open(os.path.join(ROOT, "MANIFEST.in")) as fh:
        manifest = fh.read()
    for needle in ("action.yml", ".pre-commit-hooks.yaml",
                   "recursive-include .github *.yml",
                   "*.png", "*.jpg", "*.mp4",
                   "prune examples/junks",
                   "exclude examples/demo/demo.mp4"):
        assert needle in manifest, needle


def test_entry_points_declared():
    try:
        import tomllib
    except ModuleNotFoundError:  # Python 3.10
        import pytest
        pytest.skip("tomllib needs 3.11+")
    with open(os.path.join(ROOT, "pyproject.toml"), "rb") as fh:
        project = tomllib.load(fh)["project"]
    assert project["scripts"] == {
        "showproof": "showproof.cli:main",
        "showproof-precommit": "showproof.precommit:main",
        "showproof-precommit-lint": "showproof.precommit:main_lint",
        "showproof-mcp": "showproof.mcp:main",
    }
    # __init__.__version__ and pyproject must not drift apart.
    proc = _py("import showproof; print(showproof.__version__)")
    assert proc.stdout.strip() == project["version"]
