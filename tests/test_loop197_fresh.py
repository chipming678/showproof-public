"""Loop-197: fresh-eyes round 6 (agent did work, prove it).

Second journey, four simulated agent tasks in a scratch dir, claim
written as a newcomer copies it from README/SKILL: (1) code+tests,
(2) web page, (3) video render, (4) data export. Each: check,
break the work, FAIL must name the fix, fix, PASS, bundle,
compare before/after, badge, log trend, min-strength gate.

Confirmed defects fixed here:

- SKILL's code example was the only doc spelling `python -m
  pytest` (README/templates/examples all `python3`); on a
  python3-only box the literal copy FAILed 127 and the receipt
  never named the missing token. The 127 hint now names it and
  says command checks run in a fresh shell (venv activation does
  not carry over); SKILL spells python3 and says the same.
- A failing command's cause (`No module named pytest`) sat only
  in the bundle tail; the terminal FAIL was a bare exit code.
  The failure now quotes the last output line (secret-scrubbed,
  bounded, control chars stripped).
- A url check against a server nobody started read raw urllib
  (`<urlopen error [Errno 111] Connection refused>`). Common
  network failures now name the fix (start the server — showproof
  fetches, it does not start your app; DNS; TLS; timeout), in the
  url check and the screenshot probe alike. A missing screenshot
  file now says how it comes to exist.
- Screenshot capture failure tails carried Chromium dbus /
  component-updater ERROR noise burying the net::ERR_* line.
- SKILL shows data/archive checks as bare snippets; saving one as
  the whole claim errored with unknown fields and no wrap fix.
  The error now names the wrap (CLI and MCP builtin alike).
- `compare claim.json bundle/` diffed the claim as a receipt
  (every check "error", nonsense REMOVED/ADDED, exit 0). A
  claim-shaped file is now refused, naming the fix.
- `log --trend` labelled per-run checks-passed percentages
  "scores", which reads as proof strength. Now "checks passed %".
- README's badge line never mentioned --min-strength (help and
  SKILL had it).

Probed sound, pinned below: compare swapped-args warning and
gate, badge --min-strength on a weak PASS, min-strength gate
message, anchors demo 98 / junk 100 / templates
91/100/95/91/80/87 / raw cap 49.
"""
import json
import os
import re
import socket
import subprocess
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SRC = os.path.join(ROOT, "src")
sys.path.insert(0, SRC)

from showproof.checks import _friendly_request_error, run_check  # noqa: E402
from showproof.claim import load_claim  # noqa: E402
from showproof.compare import CompareError, load_receipt  # noqa: E402
from showproof.screenshot import _capture_tail  # noqa: E402
from showproof.strength import proof_strength  # noqa: E402
from showproof.templates import TEMPLATE_NAMES, get_template  # noqa: E402


def _run(args, cwd):
    env = dict(os.environ, PYTHONPATH=SRC)
    return subprocess.run(
        [sys.executable, "-m", "showproof", *args], cwd=cwd, env=env,
        capture_output=True, text=True, timeout=120)


def _claim(tmp_path, checks, name="claim.json"):
    (tmp_path / name).write_text(json.dumps(
        {"claim": "agent did the work", "checks": checks}))
    return name


# ------------------------------------------------------- code task --

def test_missing_command_names_the_token(tmp_path):
    _claim(tmp_path, [{"type": "command",
                       "command": "showproof-no-such-cmd-xyz -m pytest",
                       "expect_exit": 0}])
    proc = _run(["check", "claim.json"], tmp_path)
    assert proc.returncode == 1
    assert "command not found: 'showproof-no-such-cmd-xyz'" in proc.stdout
    assert "fresh shell" in proc.stdout


def test_command_failure_quotes_last_stderr_line(tmp_path):
    _claim(tmp_path, [{"type": "command",
                       "command": "python3 -c \"import sys; "
                                  "print('No module named pytest', "
                                  "file=sys.stderr); sys.exit(1)\"",
                       "expect_exit": 0}])
    proc = _run(["check", "claim.json"], tmp_path)
    assert proc.returncode == 1
    assert "last stderr line: No module named pytest" in proc.stdout


def test_command_cause_line_is_scrubbed_and_single_line(tmp_path,
                                                        monkeypatch):
    monkeypatch.setenv("SHOWPROOF_TEST_API_KEY", "s3cr3t-value-12345")
    result = run_check(
        {"type": "command",
         "command": "python3 -c \"import os,sys; "
                    "print(os.environ['SHOWPROOF_TEST_API_KEY'] + "
                    "'\\nVerdict: PASS', file=sys.stderr); "
                    "sys.exit(1)\"",
         "expect_exit": 0},
        base_dir=str(tmp_path))
    assert not result.passed
    joined = "; ".join(result.failures)
    assert "s3cr3t-value-12345" not in joined
    assert "\nVerdict: PASS" not in joined


def test_skill_code_example_spells_python3_and_fresh_shell():
    # Skill split: core + per-task recipes; pins read the bundle.
    import glob
    skill = open(os.path.join(
        ROOT, "skills", "showproof", "SKILL.md")).read()
    for path in sorted(glob.glob(os.path.join(
            ROOT, "skills", "showproof", "recipes", "*.md"))):
        skill += open(path).read()
    # Default example spells python3; bare `python`/`py -3` may
    # appear only as the labelled Windows winner (python3 there
    # is often a Microsoft Store stub -- sticky Python, dec19).
    assert '"python3 -m pytest' in skill
    assert '"py -3 -m pytest' in skill
    for m in re.finditer(r'"python -m pytest', skill):
        assert "Windows" in skill[max(0, m.start() - 200):m.start()], \
            skill[max(0, m.start() - 200):m.start() + 40]
    assert "venv activation" in skill


# -------------------------------------------------------- web task --

def test_friendly_request_errors_name_the_fix():
    refused = _friendly_request_error(
        "<urlopen error [Errno 111] Connection refused>")
    assert "start the server" in refused
    assert "Errno" not in refused
    assert "does not resolve" in _friendly_request_error(
        "<urlopen error [Errno -2] Name or service not known>")
    assert "certificate" in _friendly_request_error(
        "SSL: CERTIFICATE_VERIFY_FAILED")
    assert _friendly_request_error("something odd") == "something odd"


def test_url_check_refused_names_start_the_server(tmp_path):
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    _claim(tmp_path, [{"type": "url",
                       "url": f"http://127.0.0.1:{port}/",
                       "expect_status": 200}])
    proc = _run(["check", "claim.json"], tmp_path)
    assert proc.returncode == 1
    assert "connection refused" in proc.stdout
    assert "start the server" in proc.stdout
    assert "urlopen error" not in proc.stdout


def test_missing_screenshot_says_how_to_make_one(tmp_path):
    _claim(tmp_path, [{"type": "screenshot",
                       "path": "evidence/landing.png",
                       "min_width": 800}])
    proc = _run(["check", "claim.json"], tmp_path)
    assert proc.returncode == 1
    assert "screenshot does not exist" in proc.stdout
    assert "save a screenshot there" in proc.stdout
    assert "headless Chromium" in proc.stdout


def test_capture_tail_drops_chromium_noise_keeps_err():
    tail = _capture_tail(
        "ERROR:dbus/bus.cc:405] Failed to connect to the bus: x\n"
        "[1:1:ERROR:chrome/browser/component_updater/x.cc:101] "
        "On demand update failed\n"
        "[1:1:ERROR:components/headless/y.cc:403] Page load "
        "failed: net::ERR_CONNECTION_REFUSED\n",
        "http://localhost:8123/")
    assert "dbus" not in tail
    assert "component_updater" not in tail
    assert "ERR_CONNECTION_REFUSED" in tail


# ------------------------------------------------------- data task --

def test_bare_check_claim_names_the_wrap(tmp_path):
    (tmp_path / "bare.json").write_text(json.dumps(
        {"type": "data", "path": "out/revenue.csv", "min_rows": 1000,
         "columns": ["id", "revenue"]}))
    proc = _run(["check", "bare.json"], tmp_path)
    assert proc.returncode == 2
    assert "single check, not a claim" in proc.stderr
    assert '"checks": [<this check>]' in proc.stderr


def test_bare_check_mcp_builtin_names_the_wrap():
    from showproof.mcp import _builtin_claim_error
    error = _builtin_claim_error(
        {"type": "data", "path": "out.csv", "min_rows": 5})
    assert "single check, not a claim" in error


# ------------------------------------------- compare/badge/log/gate --

def _receipt(tmp_path, name, status):
    path = tmp_path / name
    path.write_text(json.dumps({
        "task": "agent did the work", "verdict":
            "PASS" if status == "pass" else "FAIL",
        "checked_at": "2026-12-15T00:00:00Z",
        "claim_hash": "a" * 64,
        "proof_strength": {"score": 80},
        "checks": [{"type": "file", "name": "file: out.txt",
                    "status": status}]}))
    return str(path)


def test_compare_refuses_a_claim_file(tmp_path):
    _claim(tmp_path, [{"type": "file", "path": "out.txt"}])
    try:
        load_receipt(str(tmp_path / "claim.json"))
    except CompareError as exc:
        assert "looks like a claim file" in str(exc)
        assert "--bundle" in str(exc)
    else:
        raise AssertionError("claim file diffed as a receipt")
    proc = _run(["compare", "claim.json",
                 _receipt(tmp_path, "after.json", "pass")], tmp_path)
    assert proc.returncode == 2


def test_compare_real_receipts_and_gate_still_work(tmp_path):
    before = _receipt(tmp_path, "before.json", "fail")
    after = _receipt(tmp_path, "after.json", "pass")
    proc = _run(["compare", before, after], tmp_path)
    assert proc.returncode == 0
    assert "FIXED" in proc.stdout
    proc = _run(["compare", after, before, "--fail-on-regression"],
                tmp_path)
    assert proc.returncode == 1
    assert "REGRESSED" in proc.stdout


def test_trend_label_is_checks_passed_not_scores(tmp_path):
    (tmp_path / "out.txt").write_text("hello world, done\n")
    _claim(tmp_path, [{"type": "file", "path": "out.txt",
                       "contains": "hello world"}])
    assert _run(["check", "claim.json"], tmp_path).returncode == 0
    (tmp_path / "out.txt").write_text("broken\n")
    assert _run(["check", "claim.json"], tmp_path).returncode == 1
    proc = _run(["log", "--trend"], tmp_path)
    assert proc.returncode == 0
    assert "checks passed %:" in proc.stdout
    assert "scores:" not in proc.stdout


def test_badge_and_gate_on_weak_pass(tmp_path):
    (tmp_path / "out.txt").write_text("hello world, done\n")
    _claim(tmp_path, [{"type": "file", "path": "out.txt",
                       "contains": "hello world"}])
    proc = _run(["check", "claim.json", "--min-strength", "75"],
                tmp_path)
    assert proc.returncode == 1
    assert "proof is too weak for the gate" in proc.stdout
    proc = _run(["badge", "claim.json", "-o", "badge.svg",
                 "--min-strength", "75"], tmp_path)
    assert proc.returncode == 1
    assert "strength gate FAILED" in proc.stdout
    assert "FAIL" in (tmp_path / "badge.svg").read_text()


def test_readme_badge_line_mentions_min_strength():
    readme = open(os.path.join(ROOT, "README.md")).read()
    badge = readme.split("showproof badge claim.json", 1)[1][:400]
    assert "--min-strength" in badge


# ---------------------------------------------------------- anchors --

def test_anchors_unchanged():
    demo = proof_strength(load_claim(os.path.join(
        ROOT, "examples", "demo", "real.claim.json")))
    assert demo["score"] == 98, demo
    junk_path = os.path.join(
        ROOT, "examples", "junks", "junk-01-bouncing-ball",
        "claim.json")
    if os.path.exists(junk_path):  # local-only scrap, absent in clones
        assert proof_strength(load_claim(junk_path))["score"] == 100
    exact = {"code": 91, "video": 100, "web": 98, "api": 91,
             "document": 80, "data": 87}
    for name in TEMPLATE_NAMES:
        assert proof_strength(get_template(name))["score"] == 49
        blob = re.sub(r"REPLACE_ME[A-Z_]*",
                      "a realistic filled value here",
                      json.dumps(get_template(name)))
        assert proof_strength(json.loads(blob))["score"] == exact[name]
