"""Loop-238: fresh-eyes round 8 (new agent, four journeys).

Skill sync first: repo skills/showproof/SKILL.md vs the installed
~/workspace/custom-skills/showproof/SKILL.md were byte-identical
(cmp) at round start, so no resync was needed; pinned below so a
later drift is caught, not silently shipped to agents.

Journeys simulated as a newcomer: init/doctor --claim, write the
claim, FAIL, fix, bundle, compare, badge, log --trend,
watch --min-strength, lint/explain -- code, web, video, data.

Confirmed stumbles fixed here:

- Checking the untouched web template (screenshot path
  REPLACE_ME/screenshot.png, server down) left an empty
  REPLACE_ME/ directory in the work tree: capture_url created the
  destination's parent chain before launching Chromium. It now
  captures into the nearest existing ancestor and creates the
  chain only when publishing bytes that landed; an ancestor that
  is a file is named before launch.
- The code template's `python3 -m pytest` on a python3 with no
  pytest FAILed with the cause but not the fix. A "No module
  named X" cause now names installing the package for the
  interpreter the command calls / pointing at the venv
  interpreter (fresh shell, activation does not carry over).
- Errors that did not name the fix: verify-dir on a missing
  directory, compare on a bundle dir with no receipt.json (and a
  non-file receipt path), init --from a missing artifact, an
  empty checks list, and a report/badge output that is a
  directory. Original prefixes kept; the fix is appended.

Probed sound, pinned below: filled code/data/web/video journeys
FAIL -> fix -> PASS with bundle/compare/badge/log trend,
watch --min-strength reports FAIL and Ctrl-C exits 0, python3-only
PATH command checks, anchors demo 98 / junk 100 / templates
91/100/95/91/80/87 / raw cap 49.
"""
import functools
import http.server
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time

import pytest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SRC = os.path.join(ROOT, "src")
sys.path.insert(0, SRC)

from showproof.claim import load_claim  # noqa: E402
from showproof.screenshot import capture_url  # noqa: E402
from showproof.strength import proof_strength  # noqa: E402
from showproof.templates import TEMPLATE_NAMES, get_template  # noqa: E402


def _run(args, cwd, timeout=120, env_extra=None):
    env = dict(os.environ, PYTHONPATH=SRC)
    if env_extra:
        env.update(env_extra)
    return subprocess.run(
        [sys.executable, "-m", "showproof", *args], cwd=cwd, env=env,
        capture_output=True, text=True, timeout=timeout)


def _claim(tmp_path, checks, task="agent did the work",
           claim="the work is proven by these checks"):
    (tmp_path / "claim.json").write_text(json.dumps(
        {"task": task, "claim": claim, "max_age_seconds": 3600,
         "checks": checks}))


# --------------------------------------------------------- skill sync --

def test_skill_repo_and_installed_byte_identical():
    installed = os.path.expanduser(
        "~/workspace/custom-skills/showproof/SKILL.md")
    if not os.path.isfile(installed):
        pytest.skip("installed skill not present on this machine")
    repo = open(os.path.join(
        ROOT, "skills", "showproof", "SKILL.md"), "rb").read()
    assert repo == open(installed, "rb").read(), (
        "SKILL.md drifted: resync repo -> installed byte-identical "
        "and cmp-verify before shipping")


# ------------------------------------------------------ fixed stumbles --

def test_no_module_named_names_the_fix(tmp_path):
    _claim(tmp_path, [{
        "type": "command",
        "command": "python3 -m showproof_missing_mod_xyz -q",
        "expect_exit": 0}])
    proc = _run(["check", "claim.json"], tmp_path)
    assert proc.returncode == 1
    assert "No module named" in proc.stdout
    assert "install the package providing" in proc.stdout
    assert "python3 -m pip install showproof_missing_mod_xyz" \
        in proc.stdout
    assert "fresh shell" in proc.stdout


def test_failed_capture_leaves_no_empty_parent_dirs(tmp_path):
    out = tmp_path / "REPLACE_ME" / "sub" / "screenshot.png"
    result = capture_url("http://127.0.0.1:9/", str(out),
                         chromium_path="/bin/false", timeout=10)
    assert not result["ok"]
    assert not (tmp_path / "REPLACE_ME").exists()


def test_successful_capture_creates_parent_chain(tmp_path):
    fake = tmp_path / "fake-chromium"
    fake.write_text(
        f"#!{sys.executable}\n"
        "import sys\n"
        "dest = [a.split('=', 1)[1] for a in sys.argv\n"
        "        if a.startswith('--screenshot=')][0]\n"
        "open(dest, 'wb').write(b'\\x89PNG fake pixels')\n")
    fake.chmod(0o755)
    out = tmp_path / "new" / "dir" / "shot.png"
    result = capture_url("http://127.0.0.1:9/", str(out),
                         chromium_path=str(fake), timeout=10)
    assert result["ok"], result
    assert out.read_bytes() == b"\x89PNG fake pixels"


def test_capture_ancestor_is_a_file_names_the_fix(tmp_path):
    (tmp_path / "blocker").write_text("not a dir")
    result = capture_url(
        "http://127.0.0.1:9/",
        str(tmp_path / "blocker" / "shot.png"),
        chromium_path="/bin/false", timeout=10)
    assert not result["ok"]
    assert "is not a directory" in result["error"]
    assert "under a real directory" in result["error"]


def test_errors_name_the_fix(tmp_path):
    proc = _run(["verify-dir", "missing-dir"], tmp_path)
    assert proc.returncode == 2
    assert "no such directory: missing-dir" in proc.stderr
    assert "showproof check" in proc.stderr

    (tmp_path / "empty-bundle").mkdir()
    proc = _run(["compare", "empty-bundle", "empty-bundle"], tmp_path)
    assert proc.returncode == 2
    assert "no receipt.json in bundle directory" in proc.stderr
    assert "check --bundle" in proc.stderr

    proc = _run(["init", "c.json", "--from", "missing.mp4"], tmp_path)
    assert proc.returncode == 2
    assert "artifact not found: missing.mp4" in proc.stderr
    assert "--template" in proc.stderr

    (tmp_path / "empty.json").write_text(
        json.dumps({"task": "x", "checks": []}))
    proc = _run(["check", "empty.json"], tmp_path)
    assert proc.returncode == 2
    assert "'checks' must be a non-empty list" in proc.stderr
    assert "showproof init" in proc.stderr

    (tmp_path / "out.txt").write_text("hello world done\n")
    _claim(tmp_path, [{"type": "file", "path": "out.txt",
                       "contains": "hello world"}])
    (tmp_path / "adir").mkdir()
    proc = _run(["badge", "claim.json", "-o", "adir"], tmp_path)
    assert proc.returncode == 2
    assert "not a regular file" in proc.stderr
    assert "pass a file path, not a directory" in proc.stderr


# --------------------------------------------------------- code journey --

def test_code_journey(tmp_path):
    proc = _run(["init", "claim.json", "--template", "code"], tmp_path)
    assert proc.returncode == 0
    assert "REPLACE_ME" in (tmp_path / "claim.json").read_text()
    assert _run(["doctor", "--claim", "claim.json"],
                tmp_path).returncode == 0
    assert _run(["lint", "claim.json"], tmp_path).returncode == 1

    (tmp_path / "mod.py").write_text(
        "def greet():\n    return 'hello proof world'\n"
        + "# real code padding line\n" * 30)
    (tmp_path / "test_mod.py").write_text(
        "import unittest\nfrom mod import greet\n\n"
        "class T(unittest.TestCase):\n"
        "    def test_greet(self):\n"
        "        self.assertEqual(greet(), 'hello proof world')\n")
    _claim(tmp_path, [
        {"type": "file", "path": "mod.py", "min_bytes": 200,
         "contains": "def greet"},
        {"type": "command",
         "command": "python3 -m unittest test_mod -v",
         "expect_exit": 0, "stderr_contains": "OK",
         "min_tests_passed": 1},
        {"type": "command",
         "command": "python3 -c \"from mod import greet; "
                    "print(greet())\"",
         "expect_exit": 0,
         "stdout_contains": "hello proof world"}],
        task="greet works")
    proc = _run(["explain", "claim.json"], tmp_path)
    assert proc.returncode == 0
    assert "showproof check claim.json" in proc.stdout
    proc = _run(["check", "claim.json", "--bundle", "before/"],
                tmp_path)
    assert proc.returncode == 0, proc.stdout
    assert (tmp_path / "before" / "receipt.json").is_file()

    (tmp_path / "mod.py").write_text(
        "def greet():\n    return 'bye'\n"
        + "# real code padding line\n" * 30)
    proc = _run(["check", "claim.json"], tmp_path)
    assert proc.returncode == 1
    assert "hello proof world" in proc.stdout
    proc = _run(["fix", "claim.json"], tmp_path)
    assert proc.returncode == 1
    assert "UNFIXABLE" in proc.stdout

    (tmp_path / "mod.py").write_text(
        "def greet():\n    return 'hello proof world'\n"
        + "# real code padding line\n" * 30)
    proc = _run(["check", "claim.json", "--bundle", "after/",
                 "--min-strength", "50"], tmp_path)
    assert proc.returncode == 0, proc.stdout
    proc = _run(["compare", "before", "after"], tmp_path)
    assert proc.returncode == 0
    proc = _run(["badge", "claim.json", "-o", "badge.svg",
                 "--min-strength", "50"], tmp_path)
    assert proc.returncode == 0
    assert "PASS" in (tmp_path / "badge.svg").read_text()
    proc = _run(["log", "--trend"], tmp_path)
    assert proc.returncode == 0
    assert "checks passed %:" in proc.stdout


def test_watch_min_strength_reports_fail_and_ctrl_c_exits_0(tmp_path):
    (tmp_path / "out.txt").write_text("hello world done\n")
    _claim(tmp_path, [{"type": "file", "path": "out.txt",
                       "contains": "hello world"}])
    env = dict(os.environ, PYTHONPATH=SRC)
    proc = subprocess.Popen(
        [sys.executable, "-m", "showproof", "watch", "claim.json",
         "--min-strength", "99", "--interval", "0.2",
         "--no-history"],
        cwd=tmp_path, env=env, stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT, text=True)
    try:
        time.sleep(2.0)
        proc.send_signal(signal.SIGINT)
        out, _ = proc.communicate(timeout=15)
    finally:
        if proc.poll() is None:
            proc.kill()
    assert proc.returncode == 0
    assert "Verdict: FAIL" in out
    assert "proof is too weak for the gate" in out
    assert "Stopped watching." in out


def test_python3_only_path_copy_paste(tmp_path):
    bindir = tmp_path / "bin"
    bindir.mkdir()
    (bindir / "python3").symlink_to(sys.executable)
    (bindir / "sh").symlink_to("/bin/sh")
    _claim(tmp_path, [{
        "type": "command",
        "command": "python3 -c \"print('tests passed')\"",
        "expect_exit": 0, "stdout_contains": "tests passed"}])
    proc = _run(["check", "claim.json"], tmp_path,
                env_extra={"PATH": str(bindir)})
    assert proc.returncode == 0, proc.stdout + proc.stderr
    # Every template command is python3/ffprobe spelled, never a
    # bare `python`/`pip` a python3-only box lacks.
    for name in TEMPLATE_NAMES:
        blob = json.dumps(get_template(name))
        assert '"python ' not in blob and "pip install" not in blob


# --------------------------------------------------------- data journey --

def test_data_journey(tmp_path):
    assert _run(["init", "claim.json", "--template", "data"],
                tmp_path).returncode == 0
    assert _run(["doctor", "--claim", "claim.json"],
                tmp_path).returncode == 0
    rows = "shipment_id,destination_city\n" + "\n".join(
        f"{i},city-{i}" for i in range(1, 101)) + "\n"
    (tmp_path / "data.csv").write_text(rows)
    (tmp_path / "summary.json").write_text(json.dumps({"rows": 100}))
    # Data-template-shaped claim (strength 82): shape/types, header
    # at real size, summary agreement, independent recount.
    _claim(tmp_path, [
        {"type": "data", "path": "data.csv", "min_rows": 100,
         "columns": ["shipment_id", "destination_city"],
         "column_types": {"shipment_id": "int",
                          "destination_city": "string"},
         "no_nulls_in": ["shipment_id", "destination_city"]},
        {"type": "file", "path": "data.csv", "min_bytes": 1000,
         "contains": "shipment_id,destination_city"},
        {"type": "json", "path": "summary.json", "key": "rows",
         "equals": 100},
        {"type": "command",
         "command": "python3 -c \"print(sum(1 for _ in "
                    "open('data.csv'))-1, 'rows')\"",
         "expect_exit": 0, "stdout_contains": "100 rows"},
        {"type": "text", "path": "data.csv",
         "contains": "shipment_id,destination_city",
         "not_contains": "TODO", "min_length": 500}],
        task="export",
        claim="export wrote 100 shipments, summary agrees, "
              "recount confirms")
    assert _run(["lint", "claim.json"], tmp_path).returncode == 0
    proc = _run(["check", "claim.json", "--bundle", "before/"],
                tmp_path)
    assert proc.returncode == 0, proc.stdout
    (tmp_path / "data.csv").write_text(
        "shipment_id,destination_city\n1,city-1\n")
    proc = _run(["check", "claim.json"], tmp_path)
    assert proc.returncode == 1
    assert "min_rows 100" in proc.stdout
    (tmp_path / "data.csv").write_text(rows)
    proc = _run(["check", "claim.json", "--bundle", "after/"],
                tmp_path)
    assert proc.returncode == 0, proc.stdout
    assert _run(["compare", "before", "after",
                 "--fail-on-regression"], tmp_path).returncode == 0
    assert _run(["badge", "claim.json", "-o", "badge.svg"],
                tmp_path).returncode == 0
    proc = _run(["log", "--trend"], tmp_path)
    assert "checks passed %:" in proc.stdout
    assert "FLAKY:" in proc.stdout


# ---------------------------------------------------------- web journey --

def test_web_journey(tmp_path):
    assert _run(["init", "claim.json", "--template", "web"],
                tmp_path).returncode == 0
    proc = _run(["doctor", "--claim", "claim.json"], tmp_path)
    # The web template needs Chromium for its screenshot check; on a
    # machine without one doctor correctly reports not-ready (exit 1)
    # naming chromium, which is the honest preflight result. The rest
    # of this journey uses a claim with no screenshot check.
    assert proc.returncode == 0 or (
        proc.returncode == 1 and "chromium" in proc.stdout), proc.stdout
    page = ("<html><head><title>Proof</title></head>"
            "<body><h1>Proof Page Headline</h1>"
            "<p>Real content a visitor reads.</p></body></html>")
    (tmp_path / "index.html").write_text(page)
    handler = functools.partial(
        http.server.SimpleHTTPRequestHandler,
        directory=str(tmp_path))
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0),
                                             handler)
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever,
                     daemon=True).start()
    try:
        _claim(tmp_path, [
            {"type": "url",
             "url": f"http://127.0.0.1:{port}/index.html",
             "expect_status": 200,
             "contains": ["Proof Page Headline"]},
            {"type": "file", "path": "index.html", "min_bytes": 100,
             "contains": "Proof Page Headline"},
            {"type": "command",
             "command": "python3 -c \"import urllib.request; "
                        f"r=urllib.request.urlopen("
                        f"'http://127.0.0.1:{port}/index.html'); "
                        "print(r.status, 'bytes')\"",
             "expect_exit": 0, "stdout_contains": "200"}],
            task="page")
        proc = _run(["check", "claim.json", "--bundle", "before/"],
                    tmp_path)
        assert proc.returncode == 0, proc.stdout
        (tmp_path / "index.html").write_text(
            "<html><body>gone</body></html>")
        proc = _run(["check", "claim.json"], tmp_path)
        assert proc.returncode == 1
        assert "Proof Page Headline" in proc.stdout
        (tmp_path / "index.html").write_text(page)
        proc = _run(["check", "claim.json", "--bundle", "after/"],
                    tmp_path)
        assert proc.returncode == 0, proc.stdout
        assert _run(["compare", "before", "after"],
                    tmp_path).returncode == 0
        assert _run(["badge", "claim.json", "-o", "badge.svg"],
                    tmp_path).returncode == 0
    finally:
        server.shutdown()
        server.server_close()
    # Server down: the FAIL names the fix, not raw urllib.
    proc = _run(["check", "claim.json"], tmp_path)
    assert proc.returncode == 1
    assert "start the server" in proc.stdout


# -------------------------------------------------------- video journey --

@pytest.mark.skipif(not shutil.which("ffmpeg")
                    or not shutil.which("ffprobe"),
                    reason="ffmpeg/ffprobe not installed")
def test_video_journey_fix_loop(tmp_path):
    assert _run(["init", "claim.json", "--template", "video"],
                tmp_path).returncode == 0
    assert _run(["doctor", "--claim", "claim.json"],
                tmp_path).returncode == 0
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error",
         "-f", "lavfi", "-i",
         "testsrc2=size=320x240:rate=15:duration=3",
         "-f", "lavfi", "-i", "sine=frequency=440:duration=3",
         "-filter:a", "volume=0.02",
         "-c:v", "libx264", "-pix_fmt", "yuv420p",
         "-c:a", "aac", "-shortest", "final.mp4"],
        cwd=tmp_path, check=True, timeout=120)
    _claim(tmp_path, [
        {"type": "video", "path": "final.mp4", "width": 320,
         "height": 240, "min_duration": 2, "has_audio": True,
         "not_static": True},
        {"type": "audio", "path": "final.mp4", "min_duration": 2,
         "not_silent": True, "min_lufs": -16, "max_lufs": -12},
        {"type": "file", "path": "final.mp4", "min_bytes": 10000}],
        task="render")
    proc = _run(["check", "claim.json", "--bundle", "before/"],
                tmp_path, timeout=180)
    assert proc.returncode == 1, proc.stdout
    assert "too quiet" in proc.stdout
    proc = _run(["fix", "claim.json"], tmp_path, timeout=300)
    assert proc.returncode == 0, proc.stdout
    assert "FIXED" in proc.stdout
    assert (tmp_path / "claim.fixed.json").is_file()
    proc = _run(["check", "claim.fixed.json", "--bundle", "after/"],
                tmp_path, timeout=180)
    assert proc.returncode == 0, proc.stdout
    assert _run(["compare", "before", "after"],
                tmp_path).returncode == 0
    assert _run(["badge", "claim.fixed.json", "-o", "badge.svg"],
                tmp_path).returncode == 0
    assert _run(["log", "--trend"], tmp_path).returncode == 0


# -------------------------------------------------------------- anchors --

def test_anchors_unchanged():
    demo = proof_strength(load_claim(os.path.join(
        ROOT, "examples", "demo", "real.claim.json")))
    assert demo["score"] == 98, demo
    # examples/junks is a local-only fixture (git-ignored, absent
    # from the public export): pin its score where it exists,
    # never fail a clean checkout for lacking it.
    junk_path = os.path.join(
        ROOT, "examples", "junks", "junk-01-bouncing-ball",
        "claim.json")
    if os.path.exists(junk_path):
        junk = proof_strength(load_claim(junk_path))
        assert junk["score"] == 100, junk
    exact = {"code": 91, "video": 100, "web": 98, "api": 91,
             "document": 80, "data": 87}
    for name in TEMPLATE_NAMES:
        assert proof_strength(get_template(name))["score"] == 49
        blob = re.sub(r"REPLACE_ME[A-Z_]*",
                      "a realistic filled value here",
                      json.dumps(get_template(name)))
        assert proof_strength(json.loads(blob))["score"] \
            == exact[name]
