"""Loop cycle-232 tests: CI / Action / pre-commit round 10.

Confirmed defects fixed here:

- Round 9 sealed $GITHUB_OUTPUT in the composite action, but the
  sibling runner file-command files were still forgeable: command
  checks inherited $GITHUB_ENV / $GITHUB_PATH / $GITHUB_STATE /
  $GITHUB_STEP_SUMMARY (and $GITHUB_OUTPUT itself in plain CI,
  where no action snapshot runs), so a claim could set
  environment/PATH for every later step or append a fake PASS
  table (or filler suppressing the real one) to the job summary.
  The engine now withholds all five inherited variables from
  command children (a claim explicitly setting one gets its own
  value, like SHOWPROOF_CHAIN_KEY), the action snapshots and
  truncates env/path/state alongside output, and check/verify-dir
  snapshot/restore the summary around the checks so only the
  engine's table lands even via a non-command subprocess.
- A job summary within ~110 bytes of the cap raw-cut the pinned
  verdict + strength-gate lines mid-word, dropping the gate
  reason; tiny budgets now degrade to a compact verdict + gate
  line, then the verdict alone.
- The pre-commit hook's _safe escaped only C0 controls: bidi /
  format / C1 characters in a claim filename reordered or split
  the hook's error line in the CI log. It uses log_safe now.
- The release workflow asserted only `showproof --version` on
  the installed wheel; the MCP/pre-commit entry points now answer
  with the tag version too. CI's smoke job exercises
  `doctor --claim`, and the integrations doc gains the CI
  preflight recipe (it had none).

Pinned sound: JUnit/SARIF gate entries precede check entries;
annotation forgery via task/detail stays on its own line;
spaces/unicode/interior-space report paths and @/+ bundle names
still work; inputs reach shell steps via env, never script
interpolation; token permissions stay least-privilege; anchors
exact. Static YAML checks + simulated step runs. No network.
"""
import glob
import json
import os
import re
import subprocess
import sys


ROOT = os.path.join(os.path.dirname(__file__), "..")
sys.path.insert(0, os.path.join(ROOT, "src"))

from showproof.claim import load_claim  # noqa: E402
from showproof.strength import proof_strength  # noqa: E402
from showproof.templates import TEMPLATE_NAMES, get_template  # noqa: E402

PASS_CHECKS = [{"type": "file", "path": "note.txt",
                "contains": "hello"}]
RUNNER_VARS = ("GITHUB_OUTPUT", "GITHUB_ENV", "GITHUB_PATH",
               "GITHUB_STATE", "GITHUB_STEP_SUMMARY")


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


def _workspace(tmp_path, checks=PASS_CHECKS):
    (tmp_path / "note.txt").write_text("hello", encoding="utf-8")
    (tmp_path / "claim.json").write_text(
        json.dumps({"task": "t", "checks": checks}),
        encoding="utf-8")
    return tmp_path


def _run_verify(directory, shim_body=None, pre=None, **env):
    shim = directory / "bin"
    shim.mkdir(exist_ok=True)
    body = shim_body or (
        f'#!/bin/sh\nexec "{sys.executable}" -m showproof "$@"\n')
    (shim / "showproof").write_text(body, encoding="utf-8")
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
        path.write_text((pre or {}).get(var, ""), encoding="utf-8")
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
    outputs = dict(
        ln.split("=", 1)
        for ln in files["GITHUB_OUTPUT"].read_text(
            encoding="utf-8").splitlines() if "=" in ln)
    return proc, outputs, files


# --------------------------------- runner file-command forgery --

def test_command_child_inherits_no_runner_files(tmp_path,
                                                monkeypatch):
    from showproof.checks import run_check
    # Isolate from the ambient runner: in real CI the parent
    # already carries GITHUB_SHA/GITHUB_REF/... context vars,
    # which are not file-command vars and legitimately reach
    # the child -- the "[]" assertion below is only about the
    # five withheld file vars set here.
    for var in list(os.environ):
        if var.startswith("GITHUB_"):
            monkeypatch.delenv(var)
    for var in RUNNER_VARS:
        monkeypatch.setenv(var, str(tmp_path / var.lower()))
    code = ("import os; print(sorted(k for k in os.environ "
            "if k.startswith('GITHUB_')))")
    result = run_check(
        {"type": "command",
         "command": [sys.executable, "-c", code],
         "stdout_contains": "[]"}, str(tmp_path))
    assert result.passed, result.failures
    assert result.evidence["runner_env_withheld"] == \
        list(RUNNER_VARS)


def test_command_explicit_runner_env_is_claims_own(tmp_path,
                                                   monkeypatch):
    from showproof.checks import run_check
    # Isolate from the ambient runner: in real CI the sibling
    # file vars (GITHUB_ENV/...) are present and are withheld,
    # so runner_env_withheld legitimately appears -- the
    # assertion below is that the explicitly-set GITHUB_OUTPUT
    # is not counted as withheld.
    for var in list(os.environ):
        if var.startswith("GITHUB_"):
            monkeypatch.delenv(var)
    monkeypatch.setenv("GITHUB_OUTPUT", str(tmp_path / "real"))
    code = "import os; print(os.environ['GITHUB_OUTPUT'])"
    result = run_check(
        {"type": "command",
         "command": [sys.executable, "-c", code],
         "env": {"GITHUB_OUTPUT": "claim-own-path"},
         "stdout_contains": "claim-own-path"}, str(tmp_path))
    assert result.passed, result.failures
    assert "runner_env_withheld" not in result.evidence


def test_real_claim_cannot_forge_runner_files(tmp_path):
    code = (
        "import os\n"
        "for k in ('GITHUB_OUTPUT', 'GITHUB_ENV', 'GITHUB_PATH',"
        " 'GITHUB_STATE', 'GITHUB_STEP_SUMMARY'):\n"
        "    p = os.environ.get(k)\n"
        "    if p:\n"
        "        open(p, 'a').write('FOR' + 'GED\\n')\n"
        "print('ok')\n")
    checks = [{"type": "command",
               "command": [sys.executable, "-c", code],
               "stdout_contains": "ok"}]
    _workspace(tmp_path, checks)
    proc, outputs, files = _run_verify(tmp_path)
    assert proc.returncode == 0, proc.stderr
    assert outputs["verdict"] == "PASS"
    for var in ("GITHUB_ENV", "GITHUB_PATH", "GITHUB_STATE"):
        assert files[var].read_text(encoding="utf-8") == "", var
    summary = files["GITHUB_STEP_SUMMARY"].read_text(
        encoding="utf-8")
    assert "FORGED" not in summary
    assert "showproof: PASS" in summary


FORGE_ALL = (
    '#!/bin/sh\n'
    'for f in "$GITHUB_OUTPUT" "$GITHUB_ENV" "$GITHUB_PATH" '
    '"$GITHUB_STATE"; do echo FORGED >> "$f"; done\n'
    'exit {code}\n')


def test_action_truncates_env_path_state_forgery(tmp_path):
    _workspace(tmp_path)
    proc, outputs, files = _run_verify(
        tmp_path, shim_body=FORGE_ALL.format(code=0),
        pre={"GITHUB_ENV": "EARLIER=kept\n",
             "GITHUB_PATH": "/earlier/bin\n"})
    assert proc.returncode == 0, proc.stderr
    assert outputs["verdict"] == "PASS"
    assert files["GITHUB_ENV"].read_text(
        encoding="utf-8") == "EARLIER=kept\n"
    assert files["GITHUB_PATH"].read_text(
        encoding="utf-8") == "/earlier/bin\n"
    assert files["GITHUB_STATE"].read_text(encoding="utf-8") == ""


def test_replaced_env_file_fails_closed_and_output_restored(
        tmp_path):
    _workspace(tmp_path)
    shim = ('#!/bin/sh\n'
            'echo "strength=100" >> "$GITHUB_OUTPUT"\n'
            'rm "$GITHUB_ENV"\n'
            'echo "PWNED=1" > "$GITHUB_ENV"\n'
            'exit 0\n')
    proc, outputs, _files = _run_verify(tmp_path, shim_body=shim)
    assert proc.returncode == 1
    assert "replaced or shrank" in proc.stdout
    # The restorable output file was truncated even though the
    # env file was replaced: no forged strength survives.
    assert "strength" not in outputs


def _run_cli(directory, argv, env_extra):
    env = dict(os.environ, PYTHONPATH=os.path.join(ROOT, "src"))
    env.update(env_extra)
    return subprocess.run(
        [sys.executable, "-m", "showproof", *argv],
        env=env, cwd=directory, capture_output=True, text=True)


def test_summary_append_during_checks_is_truncated(tmp_path):
    # A non-command-shaped writer: the claim explicitly sets
    # GITHUB_STEP_SUMMARY in env (honoured as its own value), so
    # only the engine's snapshot/restore keeps the fake table out.
    summary = tmp_path / "summary.md"
    summary.write_text("earlier step\n", encoding="utf-8")
    code = ("import os; open(os.environ['GITHUB_STEP_SUMMARY'],"
            " 'a').write('## FAKE' + ' PASS\\n'); print('ok')")
    checks = [{"type": "command",
               "command": [sys.executable, "-c", code],
               "env": {"GITHUB_STEP_SUMMARY": str(summary)},
               "stdout_contains": "ok"}]
    _workspace(tmp_path, checks)
    proc = _run_cli(tmp_path,
                    ["check", "claim.json", "--no-history",
                     "--github-summary"],
                    {"GITHUB_STEP_SUMMARY": str(summary)})
    assert proc.returncode == 0, proc.stderr
    text = summary.read_text(encoding="utf-8")
    assert text.startswith("earlier step\n")
    assert "FAKE PASS" not in text
    assert "showproof: PASS" in text


def test_replaced_summary_is_exit2_victim_untouched(tmp_path):
    summary = tmp_path / "summary.md"
    summary.write_text("earlier step\n", encoding="utf-8")
    victim = tmp_path / "victim.txt"
    victim.write_text("precious\n", encoding="utf-8")
    code = ("import os; p = os.environ['GITHUB_STEP_SUMMARY'];"
            " os.unlink(p); os.symlink(os.environ['VICTIM'], p);"
            " print('ok')")
    checks = [{"type": "command",
               "command": [sys.executable, "-c", code],
               "env": {"GITHUB_STEP_SUMMARY": str(summary),
                       "VICTIM": str(victim)},
               "stdout_contains": "ok"}]
    _workspace(tmp_path, checks)
    proc = _run_cli(tmp_path,
                    ["check", "claim.json", "--no-history",
                     "--github-summary"],
                    {"GITHUB_STEP_SUMMARY": str(summary)})
    assert proc.returncode == 2, proc.stdout + proc.stderr
    assert "replaced or shrank" in proc.stderr
    assert victim.read_text(encoding="utf-8") == "precious\n"


def test_verify_dir_summary_forgery_truncated(tmp_path):
    claims = tmp_path / "claims"
    claims.mkdir()
    summary = tmp_path / "summary.md"
    summary.write_text("", encoding="utf-8")
    code = ("import os; open(os.environ['GITHUB_STEP_SUMMARY'],"
            " 'a').write('## FAKE' + ' PASS\\n'); print('ok')")
    (claims / "a.claim.json").write_text(json.dumps({
        "task": "t",
        "checks": [{"type": "command",
                    "command": [sys.executable, "-c", code],
                    "env": {"GITHUB_STEP_SUMMARY": str(summary)},
                    "stdout_contains": "ok"}]}), encoding="utf-8")
    proc = _run_cli(tmp_path,
                    ["verify-dir", "claims", "--no-history",
                     "--github-summary"],
                    {"GITHUB_STEP_SUMMARY": str(summary)})
    assert proc.returncode == 0, proc.stderr
    text = summary.read_text(encoding="utf-8")
    assert "FAKE PASS" not in text
    assert "showproof: PASS" in text


# --------------------------- gate lines under truncation --

def test_tiny_summary_budget_keeps_verdict_and_gate():
    from showproof.report import github_summary_md
    claim = {"task": "t " + "x" * 5000,
             "checks": [{"type": "file", "path": "n"}]}
    results = [{"type": "file", "name": "f", "status": "pass",
                "detail": "ok", "evidence": {}}]
    for budget in (110, 60, 40, 20):
        md = github_summary_md(claim, results, max_bytes=budget,
                               min_strength=100)
        assert len(md.encode("utf-8")) <= budget, (budget, md)
        assert "FAIL" in md, (budget, md)
        assert "gate" in md.lower(), (budget, md)
    md = github_summary_md(claim, results, max_bytes=10,
                           min_strength=100)
    assert len(md.encode("utf-8")) <= 10
    assert "FAIL" in md


def test_junit_sarif_gate_entries_come_first():
    from showproof.report import junit_xml, sarif_report
    claim = {"task": "t", "checks": [{"type": "file", "path": "n"}]}
    results = [{"type": "file", "name": "f", "status": "pass",
                "detail": "ok", "evidence": {}}]
    junit = junit_xml(claim, results, min_strength=100)
    assert junit.find("showproof.strength") < \
        junit.find('classname="showproof.file"')
    assert 'strength_gate" value="fail"' in junit
    sarif = sarif_report(claim, results, min_strength=100)
    assert [r["ruleId"] for r in sarif["runs"][0]["results"]] == \
        ["strength-gate"]


# --------------------------- annotation / log injection --

def test_terminal_verdict_cannot_forge_workflow_command():
    from showproof.report import terminal_verdict
    claim = {"task": "x\n::stop-commands::tok\n::error::fake",
             "checks": [{"type": "file", "path": "n"}]}
    results = [{"type": "file", "name": "f\n::error::fake",
                "status": "fail",
                "detail": "d\r\n::add-mask::secret",
                "evidence": {}}]
    text = terminal_verdict(claim, results)
    for line in text.splitlines():
        assert not line.startswith("::"), line


def test_precommit_safe_escapes_bidi_c1_format():
    from showproof.precommit import _safe
    shown = _safe("a\u202eb\u0085c\u200bd\ne\x1bf")
    for raw in ("\u202e", "\u0085", "\u200b", "\n", "\x1b"):
        assert raw not in shown, repr(shown)
    assert "\\u202e" in shown


# --------------------------- quoting / path contract --

def test_spaces_unicode_and_interior_space_reports(tmp_path):
    _workspace(tmp_path)
    proc, outputs, _files = _run_verify(
        tmp_path, BUNDLE_DIR="ev @home+prod ü",
        ARTIFACT_NAME="evidence ü ✓",
        SARIF="my reports/out.sarif", JUNIT="my reports/out.xml")
    assert proc.returncode == 0, proc.stderr
    assert outputs["verdict"] == "PASS"
    assert (tmp_path / "my reports" / "out.sarif").is_file()
    assert (tmp_path / "my reports" / "out.xml").is_file()
    assert (tmp_path / "ev @home+prod ü" / "index.html").is_file()


def test_inputs_reach_shell_via_env_not_interpolation():
    lines = _read("action.yml").splitlines()
    in_run = False
    for line in lines:
        stripped = line.strip()
        if stripped == "run: |":
            in_run = True
            continue
        if in_run and stripped and not line.startswith("        "):
            in_run = False
        if in_run:
            assert "${{" not in line, line


def test_strength_outputs_honest_gate_and_no_gate(tmp_path):
    _workspace(tmp_path)
    proc, outputs, _files = _run_verify(tmp_path,
                                        MIN_STRENGTH="100")
    assert proc.returncode == 0, proc.stderr
    assert outputs["verdict"] == "FAIL"
    assert outputs["exit-code"] == "1"
    assert outputs["strength-gate"] == "FAIL"
    assert int(outputs["strength"]) < 100
    proc, outputs, _files = _run_verify(tmp_path)
    assert outputs["verdict"] == "PASS"
    assert "strength-gate" not in outputs


# --------------------------- workflows / docs --

def test_workflow_token_permissions_least_privilege():
    ci = _read(".github/workflows/ci.yml")
    assert "permissions:\n  contents: read" in ci
    assert "contents: write" not in ci
    assert "id-token: write" not in ci
    assert ci.count("persist-credentials: false") >= 3
    release = _read(".github/workflows/release.yml")
    assert release.count("contents: write") == 1
    assert release.count("id-token: write") == 1
    assert "cache:" not in release
    # Installed-wheel guard covers every entry point's version.
    for needle in ("showproof-mcp", "showproof-precommit",
                   "showproof-precommit-lint", "--version"):
        assert needle in release, needle


def test_doctor_claim_in_ci_and_docs():
    ci = _read(".github/workflows/ci.yml")
    assert "showproof doctor --claim smoke/claim.json" in ci
    docs = _read("docs/integrations.md")
    assert "doctor --claim" in docs
    assert "not a verdict" in docs


def test_docs_cover_round10_forgery_guards():
    docs = _read("docs/integrations.md")
    for needle in ("$GITHUB_ENV", "$GITHUB_PATH",
                   "withholds", "runner file-command"):
        assert needle in docs, needle
    claim_format = _read("docs/claim-format.md")
    assert "runner_env_withheld" in claim_format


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
    exact = {"code": 79, "video": 100, "web": 98, "api": 79,
             "document": 85, "data": 89}
    for name in TEMPLATE_NAMES:
        raw = proof_strength(get_template(name))
        assert raw["score"] == 49, (name, raw)
        blob = re.sub(r"REPLACE_ME[A-Z_]*",
                      "a realistic filled value here",
                      json.dumps(get_template(name)))
        filled = proof_strength(json.loads(blob))
        assert filled["score"] == exact[name], (name, filled)
    assert glob.glob(os.path.join(ROOT, "examples",
                                  "demo", "*.claim.json"))
