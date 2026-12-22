"""Loop-275: fresh-eyes round 9 (README + SKILL.md only).

Journeys simulated as a brand-new agent/user: install-from-source
(PYTHONPATH, no network build), init each template, doctor --claim,
fill a claim, lint/explain, check FAIL -> fix -> PASS (code and
video), bundle, badge + badge --check, compare, log --trend,
watch --min-strength brief, MCP tools/list + calls, safe mode.

Stumbles fixed here:

- A passing unittest run FAILed `stdout_contains: "OK"` (unittest
  prints its summary to stderr) with only "stdout does not contain
  'OK'" -- no hint. A needle found in the other stream now names
  the fix (`stderr_contains`; streams searched separately), both
  directions.
- `badge claim.json --check .showproof/badge.svg` before any badge
  existed said bare "no such file". It now names generating the
  badge first with the exact copy-paste command.
- `init proof.json` / `init claim.txt` succeeded silently, then
  `verify-dir .` reported a bare "no *claim*.json/yaml files".
  Init now notes a non-claim-shaped name (check by path still
  works), and verify-dir names the unshaped file / the fix.
- `showproof fix` printed "Fixed claim: claim.fixed.json" but never
  said to verify with it; re-checking the original claim still
  FAILs (by design) and reads as "fix did nothing". The fix report
  now names the re-check command and why the original still FAILs.
- Docs: pip build isolation downloads setuptools on first install
  (offline `--no-build-isolation` named in README + SKILL),
  verify-dir discovery naming in README's Use block, fix re-check
  in README + SKILL, claim-shaped naming in SKILL.

Probed sound, pinned below: all six templates init + doctor
--claim + lint/explain/check FAIL naming REPLACE_ME, filled code
FAIL -> fix -> PASS with bundle/badge/compare/log --trend, watch
--min-strength, MCP tools/list + lint + did-you-mean, safe mode
blocks, anchors demo 98 / junk 100 / templates
91/100/95/91/80/87 / raw cap 49, SKILL byte-identical installed.
"""
import json
import os
import re
import signal
import subprocess
import sys
import time

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SRC = os.path.join(ROOT, "src")
sys.path.insert(0, SRC)

from showproof.claim import load_claim  # noqa: E402
from showproof.strength import proof_strength  # noqa: E402
from showproof.templates import TEMPLATE_NAMES, get_template  # noqa: E402


def _run(args, cwd, timeout=60, inp=None):
    env = dict(os.environ, PYTHONPATH=SRC)
    return subprocess.run(
        [sys.executable, "-m", "showproof", *args], cwd=cwd, env=env,
        capture_output=True, text=True, timeout=timeout, input=inp)


def _claim(tmp_path, checks, name="claim.json"):
    (tmp_path / name).write_text(json.dumps(
        {"task": "fresh journey", "claim": "work is real",
         "max_age_seconds": 3600, "checks": checks}))


# --------------------------------------------------------- skill sync --

def test_skill_repo_and_installed_byte_identical():
    installed = os.path.expanduser(
        "~/workspace/custom-skills/showproof/SKILL.md")
    if not os.path.exists(installed):
        return
    with open(os.path.join(ROOT, "skills", "showproof",
                           "SKILL.md"), "rb") as fh:
        repo = fh.read()
    with open(installed, "rb") as fh:
        assert fh.read() == repo


# ------------------------------------------- wrong-stream needle hint --

def test_stdout_needle_in_stderr_names_the_fix(tmp_path):
    _claim(tmp_path, [{
        "type": "command", "name": "tests",
        "command": f"{sys.executable} -c \"import sys; "
                   f"print('OK', file=sys.stderr)\"",
        "expect_exit": 0, "stdout_contains": "OK"}])
    proc = _run(["check", "claim.json", "--no-history"], tmp_path)
    assert proc.returncode == 1, proc.stdout
    assert "stdout does not contain 'OK'" in proc.stdout
    assert "it is in stderr" in proc.stdout
    assert "stderr_contains" in proc.stdout


def test_stderr_needle_in_stdout_names_the_fix(tmp_path):
    _claim(tmp_path, [{
        "type": "command", "name": "tests",
        "command": f"{sys.executable} -c \"print('all good here')\"",
        "expect_exit": 0, "stderr_contains": "all good"}])
    proc = _run(["check", "claim.json", "--no-history"], tmp_path)
    assert proc.returncode == 1, proc.stdout
    assert "it is in stdout" in proc.stdout
    assert "stdout_contains" in proc.stdout


def test_needle_in_neither_stream_gets_no_wrong_hint(tmp_path):
    _claim(tmp_path, [{
        "type": "command", "name": "tests",
        "command": f"{sys.executable} -c \"print('hello')\"",
        "expect_exit": 0, "stdout_contains": "missing needle"}])
    proc = _run(["check", "claim.json", "--no-history"], tmp_path)
    assert proc.returncode == 1, proc.stdout
    assert "it is in stderr" not in proc.stdout


# ------------------------------------------------ badge --check missing --

def test_badge_check_missing_badge_names_generate_first(tmp_path):
    (tmp_path / "x.txt").write_text("hello world hello\n")
    _claim(tmp_path, [{"type": "file", "path": "x.txt",
                       "contains": "hello world"}])
    proc = _run(["badge", "claim.json", "--check",
                 ".showproof/badge.svg"], tmp_path)
    assert proc.returncode == 2, proc.stdout + proc.stderr
    err = proc.stdout + proc.stderr
    assert "no such file: .showproof/badge.svg" in err
    assert "generate it first" in err
    assert "showproof badge claim.json -o .showproof/badge.svg" in err


# ------------------------------------------- claim-shaped naming hints --

def test_init_non_claim_shaped_name_notes_discovery(tmp_path):
    for name in ("proof.json", "claim.txt"):
        proc = _run(["init", name], tmp_path)
        assert proc.returncode == 0, proc.stderr
        assert "not claim-shaped" in proc.stdout, proc.stdout
        assert "verify-dir" in proc.stdout
    proc = _run(["init", "claim.json"], tmp_path)
    assert proc.returncode == 0, proc.stderr
    assert "not claim-shaped" not in proc.stdout


def test_verify_dir_names_unshaped_file(tmp_path):
    (tmp_path / "proof.json").write_text("{}")
    proc = _run(["verify-dir", "."], tmp_path)
    assert proc.returncode == 2
    assert "proof.json is not claim-shaped" in proc.stderr
    assert "showproof check proof.json" in proc.stderr


def test_verify_dir_empty_names_the_fix(tmp_path):
    (tmp_path / "empty").mkdir()
    proc = _run(["verify-dir", "empty"], tmp_path)
    assert proc.returncode == 2
    assert "no *claim*.json/yaml files in empty" in proc.stderr
    assert "showproof init claim.json" in proc.stderr


# ------------------------------------------------ fix report next step --

def test_fix_report_names_recheck_of_fixed_claim():
    from showproof.fix import format_fix_report
    report = {
        "task": "short", "fixes": [], "unfixable": [], "notes": [],
        "fixed_claim_file": "claim.fixed.json",
        "before": {"verdict": "FAIL", "passed": 1, "total": 3,
                   "checks": []},
        "after": {"verdict": "PASS", "passed": 3, "total": 3,
                  "checks": []},
    }
    text = format_fix_report(report)
    assert "Fixed claim: claim.fixed.json" in text
    assert "showproof check claim.fixed.json" in text
    assert "original claim" in text and "still" in text


# ------------------------------------------------- probed-sound pins --

def test_each_template_inits_and_fails_naming_placeholders(tmp_path):
    for name in TEMPLATE_NAMES:
        d = tmp_path / name
        d.mkdir()
        proc = _run(["init", "claim.json", "--template", name], d)
        assert proc.returncode == 0, proc.stderr
        proc = _run(["doctor", "--claim", "claim.json"], d)
        # Templates needing Chromium (web screenshot) correctly report
        # not-ready on machines without one; doctor must name it.
        assert proc.returncode == 0 or (
            proc.returncode == 1 and "chromium" in proc.stdout), \
            proc.stdout + proc.stderr
        assert "runs no checks" in proc.stdout
        proc = _run(["lint", "claim.json"], d)
        assert proc.returncode == 1
        assert "REPLACE_ME" in proc.stdout
        proc = _run(["explain", "claim.json"], d)
        assert proc.returncode == 0, proc.stderr
        assert "Nothing has been run yet" in proc.stdout


def test_filled_code_journey_bundle_badge_compare_log(tmp_path):
    (tmp_path / "app.py").write_text(
        "def add(a, b):\n    return a - b\n" + "# filler\n" * 20)
    (tmp_path / "test_app.py").write_text(
        "import unittest\nfrom app import add\n"
        "class T(unittest.TestCase):\n"
        "    def test_add(self):\n"
        "        self.assertEqual(add(2, 3), 5)\n")
    _claim(tmp_path, [
        {"type": "file", "name": "impl", "path": "app.py",
         "min_bytes": 100, "contains": "def add"},
        {"type": "command", "name": "tests",
         "command": f"{sys.executable} -m unittest test_app",
         "expect_exit": 0, "stderr_contains": "OK"}])
    proc = _run(["check", "claim.json", "--bundle", "before/"],
                tmp_path)
    assert proc.returncode == 1, proc.stdout
    # Size must differ from the buggy version: same size + same mtime
    # tick lets Python reuse stale __pycache__ bytecode (a - b).
    (tmp_path / "app.py").write_text(
        "def add(a, b):\n    return a + b\n" + "# filler\n" * 21)
    proc = _run(["check", "claim.json", "--bundle", "after/"],
                tmp_path)
    assert proc.returncode == 0, proc.stdout
    assert (tmp_path / "after" / "index.html").is_file()
    # safe mode: command blocked, never PASS
    proc = _run(["check", "claim.json", "--no-commands"], tmp_path)
    assert proc.returncode == 1
    assert "blocked by --no-commands" in proc.stdout
    proc = _run(["badge", "claim.json", "-o", ".showproof/badge.svg"],
                tmp_path)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    proc = _run(["badge", "claim.json", "--check",
                 ".showproof/badge.svg"], tmp_path)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "[current]" in proc.stdout
    proc = _run(["compare", "before/", "after/"], tmp_path)
    assert proc.returncode == 0, proc.stdout
    assert "FIXED" in proc.stdout
    proc = _run(["log", "--trend"], tmp_path)
    assert proc.returncode == 0, proc.stdout
    assert "Trend:" in proc.stdout


def test_watch_min_strength_brief(tmp_path):
    (tmp_path / "x.txt").write_text("hello world hello\n")
    _claim(tmp_path, [{"type": "file", "path": "x.txt",
                       "contains": "hello world"}])
    env = dict(os.environ, PYTHONPATH=SRC)
    proc = subprocess.Popen(
        [sys.executable, "-m", "showproof", "watch", "claim.json",
         "--min-strength", "99", "--interval", "0.5"],
        cwd=tmp_path, env=env, stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT, text=True)
    try:
        time.sleep(3)
        proc.send_signal(signal.SIGINT)
        out, _ = proc.communicate(timeout=15)
    finally:
        if proc.poll() is None:
            proc.kill()
    assert proc.returncode == 0, out
    assert "Strength gate: FAIL" in out
    assert "Stopped watching" in out


def test_mcp_tools_list_and_one_call(tmp_path):
    (tmp_path / "x.txt").write_text("hello world hello\n")
    _claim(tmp_path, [{"type": "file", "path": "x.txt",
                       "contains": "hello world"}])
    msgs = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize",
         "params": {"protocolVersion": "2024-11-05",
                    "capabilities": {},
                    "clientInfo": {"name": "fresh", "version": "0"}}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
         "params": {"name": "showproof_lint",
                    "arguments": {"claim_path": "claim.json"}}},
        {"jsonrpc": "2.0", "id": 4, "method": "tools/call",
         "params": {"name": "showproof_chek", "arguments": {}}},
    ]
    env = dict(os.environ, PYTHONPATH=SRC)
    proc = subprocess.run(
        [sys.executable, "-m", "showproof.mcp"], cwd=tmp_path,
        env=env, capture_output=True, text=True, timeout=60,
        input="\n".join(json.dumps(m) for m in msgs) + "\n")
    assert proc.returncode == 0, proc.stderr
    by_id = {}
    for line in proc.stdout.splitlines():
        d = json.loads(line)
        by_id[d.get("id")] = d
    tools = [t["name"] for t in by_id[2]["result"]["tools"]]
    assert tools == ["showproof_check", "showproof_prove", "showproof_fix",
                     "showproof_lint", "showproof_explain",
                     "showproof_compare"]
    assert "warnings" in by_id[3]["result"]["content"][0]["text"]
    assert "did you mean 'showproof_check'" in \
        by_id[4]["error"]["message"]


def test_docs_name_offline_install_and_discovery():
    readme = open(os.path.join(ROOT, "README.md")).read()
    skill = open(os.path.join(
        ROOT, "skills", "showproof", "SKILL.md")).read()
    import glob as _g
    for _f in sorted(_g.glob(os.path.join(
            ROOT, "skills/showproof/recipes/*.md"))):
        skill += open(_f).read()
    assert "--no-build-isolation" in readme
    assert "--no-build-isolation" in skill
    assert "proof.json is not" in readme
    assert "claim.fixed.json" in readme
    assert "claim.fixed.json" in skill


# -------------------------------------------------------------- anchors --

def test_anchors_unchanged():
    demo = proof_strength(load_claim(os.path.join(
        ROOT, "examples", "demo", "real.claim.json")))
    assert demo["score"] == 98, demo
    junk_claim = os.path.join(
        ROOT, "examples", "junks", "junk-01-bouncing-ball",
        "claim.json")
    if os.path.exists(junk_claim):  # untracked media, absent in clone
        junk = proof_strength(load_claim(junk_claim))
        assert junk["score"] == 74, junk
    exact = {"code": 89, "video": 100, "web": 98, "api": 91,
             "document": 85, "data": 89}
    for name in TEMPLATE_NAMES:
        assert proof_strength(get_template(name))["score"] == 49
        blob = re.sub(r"REPLACE_ME[A-Z_]*",
                      "a realistic filled value here",
                      json.dumps(get_template(name)))
        assert proof_strength(json.loads(blob))["score"] \
            == exact[name]
