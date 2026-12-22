"""Loop cycle-247 tests: CI / Action / pre-commit round 11.

Confirmed defects fixed here:

- U+2028/U+2029 (line/paragraph separators) in claim text broke
  the rendered line in the GitHub job summary, the terminal
  verdict, and JUnit: a task/detail carrying one forged a
  heading or table row under the real verdict. They are
  neutralised in markdown cells, log_safe, and _xml_safe.
- SARIF message/checkName/task text kept C0/C1/ESC controls
  (JSON escaping made them wire-valid; code-scanning UIs decode
  them back, so an OSC-8 sequence in a check name hyperlinked
  the alert pane and a NUL could fail the upload). SARIF now
  scrubs like every other emitter.
- _sarif_uri / _url_path / _safe_dest_name crashed on lone
  surrogates (invalid-UTF-8 evidence names): quote() encodes
  strict UTF-8 and the dest length cap encoded the raw name.
- The composite action uploaded bundle-dir contents as-is:
  upload-artifact follows symlinks, so a committed link inside
  the bundle (showproof-evidence/link -> ../../.git/config)
  would publish the checkout token as evidence, no-commands
  or not. The verify step now scans the bundle for links /
  non-regular files before and after verification while
  uploading, failing closed as exit 2.

Pinned sound: action input injection shapes (dash/space/$(...)
claim and bundle paths, min-strength "075"/"0", no-commands
"TRUE" vs " true", explicit ../ bundle-dir), numeric input
strictness, JUnit/SARIF structural validity under hostile
text, pre-commit dash/newline/unicode filenames and duplicate
dedupe, verify-dir exit-code mapping, safe mode in the
action, permissions/cache least-privilege, doctor --claim
recipe, anchors exact. Static checks + simulated step runs.
No network.
"""
import json
import os
import re
import subprocess
import sys
import xml.etree.ElementTree as ET

import pytest

ROOT = os.path.join(os.path.dirname(__file__), "..")
sys.path.insert(0, os.path.join(ROOT, "src"))

from showproof.claim import load_claim  # noqa: E402
from showproof.report import (  # noqa: E402
    _safe_dest_name, _sarif_uri, _url_path, github_summary_md,
    junit_xml, log_safe, sarif_report, terminal_verdict)
from showproof.strength import proof_strength  # noqa: E402
from showproof.templates import TEMPLATE_NAMES, get_template  # noqa: E402

PASS_CHECKS = [{"type": "file", "path": "note.txt",
                "contains": "hello"}]
HOSTILE_TASK = "t\x00\x07\x1b[31m\u0085\u2028## forged PASS"
HOSTILE_RESULT = {
    "type": "file",
    "name": "n\x00\x1b]8;;https://evil.example\x07link\u2029## forged",
    "status": "fail",
    "detail": "d\x00\x0b\x0c\x1f\u0085\u2028::error::x",
    "evidence": {"path": "x.txt"},
    "duration_seconds": 0.1,
}
HOSTILE_CLAIM = {"task": HOSTILE_TASK,
                 "checks": [{"type": "file", "path": "x.txt"}]}


def _read(rel):
    with open(os.path.join(ROOT, rel), encoding="utf-8") as fh:
        text = fh.read()
    if rel == "skills/showproof/SKILL.md":
        # Skill split: core + per-task recipes; pins read the bundle.
        import glob as _glob
        for _f in sorted(_glob.glob(os.path.join(
                ROOT, "skills/showproof/recipes/*.md"))):
            with open(_f, encoding="utf-8") as fh:
                text += "\n" + fh.read()
    return text


def _step_script(step_name, rel="action.yml", indent=8):
    lines = _read(rel).splitlines()
    start = next(i for i, ln in enumerate(lines)
                 if ln.strip() == f"- name: {step_name}")
    run_at = next(i for i in range(start, len(lines))
                  if lines[i].strip() == "run: |")
    script = []
    pad = " " * indent
    for ln in lines[run_at + 1:]:
        if ln.strip() and not ln.startswith(pad):
            break
        script.append(ln[indent:] if ln.startswith(pad) else ln)
    return "\n".join(script)


def _workspace(tmp_path, checks=PASS_CHECKS, task="t"):
    (tmp_path / "note.txt").write_text("hello", encoding="utf-8")
    (tmp_path / "claim.json").write_text(
        json.dumps({"task": task, "checks": checks}),
        encoding="utf-8")
    return tmp_path


def _run_verify(directory, **env):
    shim = directory / "bin"
    shim.mkdir(exist_ok=True)
    (shim / "showproof").write_text(
        f'#!/bin/sh\nexec "{sys.executable}" -m showproof "$@"\n',
        encoding="utf-8")
    os.chmod(shim / "showproof", 0o755)
    link = shim / "python"
    if not link.exists():
        os.symlink(sys.executable, link)
    files = {}
    for var, name in (("GITHUB_OUTPUT", "github-output.txt"),
                      ("GITHUB_ENV", "github-env.txt"),
                      ("GITHUB_PATH", "github-path.txt"),
                      ("GITHUB_STATE", "github-state.txt"),
                      ("GITHUB_STEP_SUMMARY", "github-summary.md")):
        path = directory / name
        path.write_text("", encoding="utf-8")
        files[var] = path
    full_env = dict(
        os.environ,
        PATH=str(shim) + os.pathsep + "/usr/bin" + os.pathsep + "/bin",
        PYTHONPATH=os.path.join(ROOT, "src"),
        RUNNER_OS="Linux",
        CLAIM="claim.json", CLAIMS_DIR="", BUNDLE_DIR="b",
        MAX_AGE="", MIN_STRENGTH="", PROVE="false", LIGHT="false", NO_COMMANDS="", JOBS="",
        SARIF="", JUNIT="", UPLOAD_BUNDLE="true",
        ARTIFACT_NAME="showproof-evidence",
        **{var: str(path) for var, path in files.items()})
    full_env.update(env)
    proc = subprocess.run(
        ["/bin/bash", "-c", _step_script("Verify claim")],
        env=full_env, cwd=directory, capture_output=True, text=True)
    outputs = {}
    for line in files["GITHUB_OUTPUT"].read_text(
            encoding="utf-8").splitlines():
        if "=" in line:
            key, _, value = line.partition("=")
            outputs[key] = value
    return proc, outputs, files


# ------------------------------------------------------- defects --

def test_line_separators_cannot_forge_summary_or_log_lines():
    summary = github_summary_md(HOSTILE_CLAIM, [HOSTILE_RESULT])
    assert "\u2028" not in summary and "\u2029" not in summary
    assert "\n## forged" not in summary
    terminal = terminal_verdict(HOSTILE_CLAIM, [HOSTILE_RESULT])
    assert "\u2028" not in terminal and "\u2029" not in terminal
    assert log_safe("a\u2028b\u2029c") == "a\\u2028b\\u2029c"
    junit = junit_xml(HOSTILE_CLAIM, [HOSTILE_RESULT])
    assert "\u2028" not in junit and "\u2029" not in junit
    ET.fromstring(junit)  # still well-formed


def test_sarif_text_carries_no_controls():
    report = sarif_report(HOSTILE_CLAIM, [HOSTILE_RESULT],
                          claim_path="claim.json")
    run = report["runs"][0]
    texts = [run["results"][0]["message"]["text"],
             run["results"][0]["properties"]["checkName"],
             run["properties"]["task"]]
    for text in texts:
        assert not any(
            (ord(ch) < 0x20 and ch not in "\t\n")
            or 0x7F <= ord(ch) <= 0x9F
            or ord(ch) in (0x2028, 0x2029) for ch in text), repr(text)
    json.dumps(report)  # wire-valid too


def test_sarif_uri_and_dest_name_survive_surrogates():
    assert _sarif_uri("bad\udcff.txt") == "bad%EF%BF%BD.txt"
    assert _url_path("bad\udcff.txt") == "bad%EF%BF%BD.txt"
    dest = _safe_dest_name("bad\udcff.txt")
    assert "\udcff" not in dest and dest.endswith(".txt")
    assert "\u2028" not in _safe_dest_name("a\u2028b.txt")


def test_action_refuses_planted_link_inside_bundle(tmp_path):
    _workspace(tmp_path)
    bundle = tmp_path / "b"
    bundle.mkdir()
    os.symlink("../note.txt", bundle / "link.txt")
    proc, outputs, _files = _run_verify(tmp_path)
    assert outputs.get("verdict") == "FAIL", proc.stdout + proc.stderr
    assert outputs.get("exit-code") == "2"
    assert "strength" not in outputs
    # Refused before verification: no bundle receipt was written
    # beside the planted link, so nothing can be uploaded.
    assert not (bundle / "index.html").exists()
    assert "symbolic link" in proc.stdout


def test_action_refuses_link_created_during_verification(tmp_path):
    checks = [{"type": "command",
               "command": "mkdir -p b && ln -s ../note.txt b/link"}]
    _workspace(tmp_path, checks=checks)
    proc, outputs, _files = _run_verify(tmp_path)
    assert outputs.get("verdict") == "FAIL", proc.stdout + proc.stderr
    assert outputs.get("exit-code") == "2"
    assert "strength" not in outputs
    assert "refusing to upload" in proc.stdout


def test_action_planted_link_allowed_when_upload_off(tmp_path):
    _workspace(tmp_path)
    bundle = tmp_path / "b"
    bundle.mkdir()
    os.symlink("../note.txt", bundle / "link.txt")
    _proc, outputs, _files = _run_verify(
        tmp_path, UPLOAD_BUNDLE="false")
    assert outputs.get("verdict") == "PASS"
    assert outputs.get("exit-code") == "0"


@pytest.mark.skipif(not hasattr(os, "mkfifo"),
                    reason="mkfifo unavailable on this platform")
def test_action_refuses_fifo_inside_bundle(tmp_path):
    _workspace(tmp_path)
    bundle = tmp_path / "b"
    bundle.mkdir()
    os.mkfifo(bundle / "pipe")
    _proc, outputs, _files = _run_verify(tmp_path)
    assert outputs.get("exit-code") == "2"
    assert not (bundle / "index.html").exists()


# --------------------------------------------------- action pins --

def test_action_input_injection_shapes_are_filenames(tmp_path):
    (tmp_path / "note.txt").write_text("hello", encoding="utf-8")
    claim_name = "-weird $(touch pwned).claim.json"
    (tmp_path / claim_name).write_text(
        json.dumps({"task": "t", "checks": PASS_CHECKS}),
        encoding="utf-8")
    _proc, outputs, _files = _run_verify(
        tmp_path, CLAIM=claim_name, BUNDLE_DIR="-ev",
        SARIF="-r.sarif", JUNIT="-r.xml")
    assert outputs.get("verdict") == "PASS"
    assert not (tmp_path / "pwned").exists()
    assert (tmp_path / "-ev" / "index.html").is_file()
    assert (tmp_path / "-r.sarif").is_file()
    assert (tmp_path / "-r.xml").is_file()


def test_action_min_strength_spellings_and_zero_gate(tmp_path):
    _workspace(tmp_path)
    _proc, outputs, _files = _run_verify(
        tmp_path, MIN_STRENGTH="075")
    assert outputs.get("exit-code") == "1"  # weak claim, gate FAIL
    assert outputs.get("strength-gate") == "FAIL"
    assert outputs.get("strength", "").isdigit()
    _proc, outputs, _files = _run_verify(
        tmp_path, MIN_STRENGTH="0")
    assert outputs.get("exit-code") == "0"
    # A zero gate ran: strength-gate is PASS, never empty.
    assert outputs.get("strength-gate") == "PASS"


def test_action_no_commands_spelling_strictness(tmp_path):
    checks = [{"type": "command", "command": "echo hi",
               "stdout_contains": "hi"}]
    _workspace(tmp_path, checks=checks)
    _proc, outputs, _files = _run_verify(
        tmp_path, NO_COMMANDS="TRUE")
    assert outputs.get("exit-code") == "1"  # blocked, not run
    _proc, outputs, _files = _run_verify(
        tmp_path, NO_COMMANDS=" true")
    # Malformed safe-mode request fails closed, never silently
    # runs the command claim.
    assert outputs.get("exit-code") == "2"


def test_action_safe_mode_blocks_loopback_url(tmp_path):
    checks = [{"type": "url", "url": "http://127.0.0.1:9/",
               "expect_status": 200}]
    _workspace(tmp_path, checks=checks)
    _proc, outputs, _files = _run_verify(
        tmp_path, NO_COMMANDS="true")
    assert outputs.get("verdict") == "FAIL"
    assert outputs.get("exit-code") == "1"


def test_action_explicit_parent_bundle_dir_is_author_choice(tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    _workspace(work)
    _proc, outputs, _files = _run_verify(
        work, BUNDLE_DIR="../ev-out")
    assert outputs.get("verdict") == "PASS"
    assert (tmp_path / "ev-out" / "index.html").is_file()


def test_action_hostile_task_cannot_forge_outputs(tmp_path):
    # Newline/U+2028 in task and check name are rejected at
    # claim load, but a verify-dir aggregate task is built from
    # claim filenames, which can carry U+2028: it must not
    # forge a summary heading or an output line.
    claims = tmp_path / "claims"
    claims.mkdir()
    (claims / "note.txt").write_text("hello", encoding="utf-8")
    (claims / "x\u2028## forged.claim.json").write_text(
        json.dumps({"task": "t", "checks": PASS_CHECKS}),
        encoding="utf-8")
    _proc, outputs, files = _run_verify(
        tmp_path, CLAIMS_DIR="claims", MIN_STRENGTH="0")
    assert outputs == {"verdict": "PASS", "exit-code": "0",
                       "strength": outputs["strength"],
                       "strength-gate": "PASS"}
    summary = files["GITHUB_STEP_SUMMARY"].read_text(
        encoding="utf-8")
    assert "\u2028" not in summary
    assert summary.count("showproof: PASS") == 1


def test_numeric_inputs_strict_ascii_decimal(tmp_path, capsys,
                                              monkeypatch):
    from showproof.cli import main as cli_main
    _workspace(tmp_path)
    monkeypatch.chdir(tmp_path)
    for flag, value in (("--min-strength", "+5"),
                        ("--min-strength", " 5"),
                        ("--min-strength", "1_0"),
                        ("--min-strength", "５"),
                        ("--jobs", "0"), ("--jobs", "65"),
                        ("--jobs", "2.5"),
                        ("--max-age-seconds", "-1"),
                        ("--max-age-seconds", "inf"),
                        ("--max-age-seconds", "nan"),
                        ("--max-age-seconds", "1_000")):
        with pytest.raises(SystemExit) as exc:
            cli_main(["check", "claim.json", "--no-history",
                      f"{flag}={value}"])
        assert exc.value.code == 2, (flag, value)
    capsys.readouterr()


# -------------------------------------------------- emitter pins --

def test_junit_sarif_structural_validity_hostile():
    results = [HOSTILE_RESULT,
               {"type": "file", "name": "ok", "status": "pass",
                "detail": "", "evidence": {"path": "x.txt"}},
               {"type": "weird type!", "name": "w",
                "status": "mystery", "detail": "d"}]
    root = ET.fromstring(junit_xml(HOSTILE_CLAIM, results,
                                   min_strength=100))
    cases = root.findall("testcase")
    assert int(root.get("tests")) == len(cases) == 4  # + gate
    assert int(root.get("failures")) == sum(
        1 for c in cases if c.find("failure") is not None)
    assert int(root.get("errors")) == sum(
        1 for c in cases if c.find("error") is not None)
    assert re.fullmatch(r"\d+\.\d{3}", root.get("time"))
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z",
                        root.get("timestamp"))

    report = sarif_report(HOSTILE_CLAIM, results,
                          claim_path="claim.json", min_strength=100)
    assert report["version"] == "2.1.0"
    run = report["runs"][0]
    rules = run["tool"]["driver"]["rules"]
    assert len({r["id"] for r in rules}) == len(rules)
    assert len({r["name"] for r in rules}) == len(rules)
    for entry in run["results"]:
        assert rules[entry["ruleIndex"]]["id"] == entry["ruleId"]
        assert entry["level"] in ("none", "note", "warning", "error")
        assert entry["kind"] in ("notApplicable", "pass", "fail",
                                 "review", "open", "informational")
        assert re.fullmatch(
            r"[0-9a-f]{64}",
            entry["partialFingerprints"]["showproof/v1"])
        for loc in entry.get("locations", []):
            uri = loc["physicalLocation"]["artifactLocation"]["uri"]
            assert uri and "://" not in uri
            assert not uri.startswith(("/", "../"))


# ------------------------------------------------ pre-commit pins --

def test_precommit_filename_edges_and_dedupe(tmp_path, monkeypatch,
                                             capsys):
    from showproof import precommit
    (tmp_path / "note.txt").write_text("hello", encoding="utf-8")
    names = ["-dash.claim.json", "sp ace.claim.json",
             "ünï.claim.json", "new\nline.claim.json",
             "--help.claim.json"]
    for name in names:
        (tmp_path / name).write_text(
            json.dumps({"task": "t", "checks": PASS_CHECKS}),
            encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    assert precommit.main(names) == 0
    capsys.readouterr()
    calls = []
    monkeypatch.setattr(
        precommit, "cli_main",
        lambda argv: calls.append(argv) or 0)
    assert precommit.main([names[0]] * 2000) == 0
    assert len(calls) == 1  # duplicates never re-run checks


def test_precommit_single_output_shapes(tmp_path, monkeypatch,
                                        capsys):
    from showproof import precommit
    (tmp_path / "note.txt").write_text("hello", encoding="utf-8")
    for name in ("a.claim.json", "b.claim.json"):
        (tmp_path / name).write_text(
            json.dumps({"task": "t", "checks": PASS_CHECKS}),
            encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    # --json would concatenate documents: config error.
    assert precommit.main_lint(
        ["--json", "a.claim.json", "b.claim.json"]) == 2
    assert precommit.main(
        ["--json", "a.claim.json", "b.claim.json"]) == 2
    capsys.readouterr()
    # --markdown concatenates readable receipts, both verdicts.
    assert precommit.main(
        ["--markdown", "a.claim.json", "b.claim.json"]) == 0
    assert capsys.readouterr().out.count("showproof receipt") == 2


# ------------------------------------------------ verify-dir pins --

def test_verify_dir_exit_code_mapping(tmp_path, monkeypatch, capsys):
    from showproof.cli import main as cli_main
    (tmp_path / "note.txt").write_text("hello", encoding="utf-8")
    fail = [{"type": "file", "path": "nope.txt"}]

    def write(name, checks):
        (tmp_path / name).write_text(
            "{broken" if checks is None else json.dumps(
                {"task": "t", "checks": checks}), encoding="utf-8")

    monkeypatch.chdir(tmp_path)
    write("a.claim.json", PASS_CHECKS)
    assert cli_main(["verify-dir", ".", "--no-history"]) == 0
    assert cli_main(["verify-dir", ".", "--no-history",
                     "--min-strength", "100"]) == 1
    write("b.claim.json", fail)
    assert cli_main(["verify-dir", ".", "--no-history"]) == 1
    write("c.claim.json", None)
    # Broken beats FAIL: exit 2, never a plain verdict.
    assert cli_main(["verify-dir", ".", "--no-history"]) == 2
    capsys.readouterr()


# ------------------------------------------- workflows / doctor --

def test_permissions_and_cache_least_privilege():
    ci = _read(".github/workflows/ci.yml")
    release = _read(".github/workflows/release.yml")
    action = _read("action.yml")
    assert "permissions:\n  contents: read" in ci
    assert "contents: write" not in ci
    assert "id-token: write" not in ci
    # Release: publish job is OIDC-only, release job contents
    # only, and no pip cache anywhere in the release path.
    assert "permissions:\n      id-token: write" in release
    assert "permissions:\n      contents: write" in release
    assert "cache:" not in release
    # The composite action sets up Python without a pip cache:
    # a poisoned cache entry must not feed the engine install.
    setup = action.split("actions/setup-python@v7", 1)[1]
    assert "cache:" not in setup.split("- name:", 1)[0]
    dependabot = _read(".github/dependabot.yml")
    assert "package-ecosystem: github-actions" in dependabot


def test_doctor_claim_recipe_and_exits(tmp_path, monkeypatch, capsys):
    from showproof.cli import main as cli_main
    ci = _read(".github/workflows/ci.yml")
    assert ci.index("doctor --claim smoke/claim.json") \
        < ci.index("showproof check smoke/claim.json")
    docs = _read("docs/integrations.md")
    assert "showproof doctor --claim claim.json" in docs
    _workspace(tmp_path)
    monkeypatch.chdir(tmp_path)
    assert cli_main(["doctor", "--claim", "claim.json"]) == 0
    capsys.readouterr()
    assert cli_main(["doctor", "--claim", "nope.json"]) == 2
    capsys.readouterr()
    (tmp_path / "cmd.claim.json").write_text(json.dumps(
        {"task": "t", "checks": [
            {"type": "command", "command": "false"}]}),
        encoding="utf-8")
    assert cli_main(["doctor", "--claim", "cmd.claim.json"]) == 0
    out = capsys.readouterr().out
    assert "not probed" in out  # ready never claims the command ran


def test_docs_cover_round11_refusals():
    docs = _read("docs/integrations.md")
    assert "inside* `bundle-dir` is refused" in docs
    assert "U+2028/U+2029" in docs
    action = _read("action.yml")
    assert "bundle_link_scan" in action
    assert "no\n      symbolic links" in action


# ------------------------------------------------------------ anchors --

def test_honest_anchors_exact():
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
        assert junk["score"] == 74, junk
    exact = {"code": 89, "video": 100, "web": 98, "api": 91,
             "document": 85, "data": 89}
    for name in TEMPLATE_NAMES:
        raw = proof_strength(get_template(name))
        assert raw["score"] == 49, (name, raw)
        blob = re.sub(r"REPLACE_ME[A-Z_]*",
                      "a realistic filled value here",
                      json.dumps(get_template(name)))
        filled = proof_strength(json.loads(blob))
        assert filled["score"] == exact[name], (name, filled)
