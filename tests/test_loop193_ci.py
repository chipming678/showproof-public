"""Loop cycle-193 tests: CI / Action / pre-commit round 8.

New surface since round 7: badge/fix --min-strength, compare,
receipt_version, claim_hash canonicalisation. Confirmed defects
fixed here:

- The composite action exposed no strength/gate outputs: a
  workflow gating on min-strength could not report the score
  that failed (or trend it) without parsing the bundle receipt
  itself, and a hand-rolled parse would happily read a stale
  receipt on exit 2. `strength` / `strength-gate` outputs now
  come from a strict receipt read-back on verdict runs only
  (exit 0/1); exit 2, setup failure, no gate, and a
  missing/tampered/mismatched receipt all leave them empty --
  empty is unknown, never 0 or PASS. The verdict still comes
  from the exit code, never the receipt.
- The lint pre-commit hook lacked require_serial: pre-commit
  splits filenames into parallel batches, so with --json each
  batch saw one claim (passing the multi-claim guard) and the
  batches' JSON documents concatenated/interleaved on stdout.
- The release workflow never checked .claude-plugin/plugin.json
  against the tag: it is not in the wheel, so neither the
  pyproject comparison nor the installed --version assert can
  see it drift, and a tag can point at a commit CI never ran.
- CI's action job never exercised compare or badge/fix
  --min-strength, the new CI-shaped surfaces; it does now,
  against the bundles the action steps already produced, and
  asserts the new outputs on pass/gate/bad-gate shapes.
- No dependabot config: the workflows/action name tag-pinned
  actions and nothing proposed bumping them. Weekly grouped
  github-actions updates now (SHA pinning stays the owner's
  separate decision).

Pinned sound: claim/bundle paths carrying spaces, quotes and
$(...) are filenames end to end (env-passed, never
interpolated); every check/verify-dir CLI flag is either an
action input or a named exclusion; claims-dir strength is the
weakest claim's; CI python matrix matches classifiers;
permissions stay least-privilege; SARIF category guidance.

Static YAML checks + simulated step runs. No network.
"""
import json
import os
import re
import subprocess
import sys

import pytest

ROOT = os.path.join(os.path.dirname(__file__), "..")
sys.path.insert(0, os.path.join(ROOT, "src"))

PASS_CHECKS = [{"type": "file", "path": "note.txt",
                "contains": "hello"}]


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


def _run_verify(directory, shim_body=None, **env):
    shim = directory / "bin"
    shim.mkdir(exist_ok=True)
    body = shim_body or (
        f'#!/bin/sh\nexec "{sys.executable}" -m showproof "$@"\n')
    (shim / "showproof").write_text(body, encoding="utf-8")
    os.chmod(shim / "showproof", 0o755)
    link = shim / "python"
    if not link.exists():
        os.symlink(sys.executable, link)
    output = directory / "github-output.txt"
    summary = directory / "github-summary.md"
    output.write_text("", encoding="utf-8")
    summary.write_text("", encoding="utf-8")
    full_env = dict(
        os.environ,
        PATH=str(shim) + os.pathsep + "/usr/bin" + os.pathsep + "/bin",
        PYTHONPATH=os.path.join(ROOT, "src"),
        GITHUB_OUTPUT=str(output), GITHUB_STEP_SUMMARY=str(summary),
        CLAIM="claim.json", CLAIMS_DIR="", BUNDLE_DIR="b",
        MAX_AGE="", MIN_STRENGTH="", PROVE="false", LIGHT="false",
        NO_COMMANDS="", JOBS="",
        SARIF="", JUNIT="", UPLOAD_BUNDLE="true",
        ARTIFACT_NAME="showproof-evidence")
    full_env.update(env)
    proc = subprocess.run(
        ["/bin/bash", "-c", _step_script("Verify claim")],
        env=full_env, cwd=directory, capture_output=True, text=True)
    outputs = dict(
        ln.split("=", 1)
        for ln in output.read_text(encoding="utf-8").splitlines()
        if "=" in ln)
    return proc, outputs


# --------------------------------------- strength/gate outputs --

def test_strength_output_on_pass_no_gate(tmp_path):
    _workspace(tmp_path)
    proc, outputs = _run_verify(tmp_path)
    assert proc.returncode == 0, proc.stderr
    assert outputs["verdict"] == "PASS"
    assert outputs["exit-code"] == "0"
    receipt = json.loads(
        (tmp_path / "b" / "receipt.json").read_text("utf-8"))
    assert outputs["strength"] == str(
        receipt["proof_strength"]["score"])
    assert 0 <= int(outputs["strength"]) <= 100
    # No gate ran: empty, never a fabricated PASS.
    assert "strength-gate" not in outputs


def test_strength_gate_output_fail_and_pass(tmp_path):
    _workspace(tmp_path)
    proc, outputs = _run_verify(tmp_path, MIN_STRENGTH="100")
    assert outputs["verdict"] == "FAIL"
    assert outputs["exit-code"] == "1"
    assert outputs["strength-gate"] == "FAIL"
    assert int(outputs["strength"]) < 100
    proc, outputs = _run_verify(tmp_path, MIN_STRENGTH="0")
    assert outputs["verdict"] == "PASS"
    assert outputs["strength-gate"] == "PASS"
    assert outputs["strength"].isdigit()


@pytest.mark.parametrize("env", [
    {"CLAIM": "no-such.claim.json"},          # missing claim
    {"MIN_STRENGTH": "101"},                  # bad gate value
    {"MIN_STRENGTH": " 75"},                  # padded gate value
    {"BUNDLE_DIR": ""},                       # bad input
    {"NO_COMMANDS": "yes"},                   # bad boolean
])
def test_no_strength_outputs_on_exit_2(tmp_path, env):
    _workspace(tmp_path)
    proc, outputs = _run_verify(tmp_path, **env)
    assert outputs["verdict"] == "FAIL"
    assert outputs["exit-code"] == "2"
    assert "strength" not in outputs
    assert "strength-gate" not in outputs


def test_stale_receipt_not_certified_on_exit_2(tmp_path):
    # A receipt from an earlier run sits in bundle-dir; the
    # claim is now broken. Its score must not be re-issued.
    _workspace(tmp_path)
    bundle = tmp_path / "b"
    bundle.mkdir()
    (bundle / "receipt.json").write_text(json.dumps({
        "proof_strength": {"score": 99},
        "strength_gate": {"min_strength": 50, "score": 99,
                          "passed": True}}), encoding="utf-8")
    proc, outputs = _run_verify(
        tmp_path, CLAIM="no-such.claim.json", MIN_STRENGTH="50")
    assert outputs["exit-code"] == "2"
    assert "strength" not in outputs
    assert "strength-gate" not in outputs


@pytest.mark.parametrize("receipt", [
    # Gate recorded but no gate input: not this run's receipt.
    {"proof_strength": {"score": 99},
     "strength_gate": {"min_strength": 50, "score": 99,
                       "passed": True}},
    {"proof_strength": {"score": True}},      # bool is not a score
    {"proof_strength": {"score": "99"}},      # string score
    {"proof_strength": {"score": 101}},       # out of range
    {"proof_strength": {}},                   # missing score
    {"verdict": "PASS"},                      # no strength at all
])
def test_untrustworthy_receipt_leaves_strength_empty(
        tmp_path, receipt):
    _workspace(tmp_path)
    shim = (
        "#!/bin/sh\n"
        "mkdir -p b\n"
        f"cat > b/receipt.json <<'EOF'\n{json.dumps(receipt)}\nEOF\n"
        "exit 0\n")
    proc, outputs = _run_verify(tmp_path, shim_body=shim)
    # Verdict comes from the exit code, untouched; only the
    # reporting outputs refuse the receipt, with a warning.
    assert outputs["verdict"] == "PASS"
    assert outputs["exit-code"] == "0"
    assert "strength" not in outputs
    assert "strength-gate" not in outputs
    assert "::warning::" in proc.stdout


def test_gate_mismatch_with_input_leaves_strength_empty(tmp_path):
    _workspace(tmp_path)
    receipt = {"proof_strength": {"score": 99},
               "strength_gate": {"min_strength": 50, "score": 99,
                                 "passed": True}}
    shim = (
        "#!/bin/sh\nmkdir -p b\n"
        f"cat > b/receipt.json <<'EOF'\n{json.dumps(receipt)}\nEOF\n"
        "exit 0\n")
    proc, outputs = _run_verify(
        tmp_path, shim_body=shim, MIN_STRENGTH="75")
    assert "strength" not in outputs
    assert "strength-gate" not in outputs


def test_claims_dir_strength_is_weakest(tmp_path):
    claims = tmp_path / "claims"
    claims.mkdir()
    (tmp_path / "note.txt").write_text("hello", encoding="utf-8")
    weak = {"task": "weak", "checks": PASS_CHECKS}
    strong = {"task": "strong", "checks": [
        {"type": "file", "path": "../note.txt",
         "contains": "hello", "max_age_seconds": 86400},
        {"type": "text", "path": "../note.txt",
         "regex": "hello", "max_age_seconds": 86400}]}
    (claims / "weak.claim.json").write_text(
        json.dumps(weak), encoding="utf-8")
    (claims / "strong.claim.json").write_text(
        json.dumps(strong), encoding="utf-8")
    proc, outputs = _run_verify(
        tmp_path, CLAIM="", CLAIMS_DIR="claims",
        MIN_STRENGTH="100")
    assert outputs["exit-code"] == "1"
    assert outputs["strength-gate"] == "FAIL"
    receipt = json.loads(
        (tmp_path / "b" / "receipt.json").read_text("utf-8"))
    assert outputs["strength"] == str(
        receipt["proof_strength"]["score"])


def test_injection_shaped_paths_are_filenames(tmp_path):
    # Spaces, quotes and $(...) in claim and bundle paths: env
    # passing + quoted expansion must treat them as names.
    weird = tmp_path / "a b'$(touch pwned)\""
    weird.mkdir()
    (weird / "note.txt").write_text("hello", encoding="utf-8")
    claim = weird / "cl aim$(touch pwned2).json"
    claim.write_text(json.dumps(
        {"task": "t", "checks": PASS_CHECKS}), encoding="utf-8")
    proc, outputs = _run_verify(
        tmp_path,
        CLAIM="a b'$(touch pwned)\"/cl aim$(touch pwned2).json",
        BUNDLE_DIR="ev idence$(touch pwned3)")
    assert outputs["verdict"] == "PASS", proc.stdout + proc.stderr
    assert outputs["strength"].isdigit()
    for name in ("pwned", "pwned2", "pwned3"):
        assert not list(tmp_path.rglob(name)), name


def test_outputs_declared_and_documented():
    action = _read("action.yml")
    for name in ("strength", "strength-gate"):
        assert re.search(rf"(?m)^  {name}:$", action), name
        assert f"steps.check.outputs.{name}" in action
    docs = _read("docs/integrations.md")
    assert "`strength`" in docs and "`strength-gate`" in docs
    assert "empty is unknown" in docs


# ------------------------------------------- pre-commit hooks --

def test_both_hooks_serial_stages_types():
    yaml = pytest.importorskip("yaml", reason="PyYAML not installed (optional yaml extra)")
    hooks = yaml.safe_load(_read(".pre-commit-hooks.yaml"))
    assert [h["id"] for h in hooks] == [
        "showproof-check", "showproof-lint"]
    for hook in hooks:
        # Serial on both: check for verdict integrity, lint so
        # parallel batches cannot interleave --json documents.
        assert hook["require_serial"] is True, hook["id"]
        assert hook["stages"] == [
            "pre-commit", "pre-push", "manual"]
        assert hook["types_or"] == ["file", "symlink"]
        assert hook["language"] == "python"


# ---------------------------------------------- release guard --

def test_release_tag_checks_plugin_version(tmp_path):
    script = _step_script(
        "Tag must match pyproject and plugin versions",
        rel=".github/workflows/release.yml", indent=10)
    assert "plugin.json" in script
    # Simulate: matching tag passes, drifted plugin fails even
    # when pyproject matches the tag.
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nversion = "1.2.3"\n', encoding="utf-8")
    plugin_dir = tmp_path / ".claude-plugin"
    plugin_dir.mkdir()
    shim = tmp_path / "bin"
    shim.mkdir()
    os.symlink(sys.executable, shim / "python")
    env = dict(os.environ, GITHUB_REF_NAME="v1.2.3",
               PATH=str(shim) + os.pathsep + os.environ["PATH"])
    (plugin_dir / "plugin.json").write_text(
        '{"version": "1.2.3"}', encoding="utf-8")
    ok = subprocess.run(["/bin/bash", "-c", script], cwd=tmp_path,
                        env=env, capture_output=True, text=True)
    assert ok.returncode == 0, ok.stdout + ok.stderr
    (plugin_dir / "plugin.json").write_text(
        '{"version": "1.2.2"}', encoding="utf-8")
    bad = subprocess.run(["/bin/bash", "-c", script], cwd=tmp_path,
                         env=env, capture_output=True, text=True)
    assert bad.returncode != 0
    assert "plugin=1.2.2" in bad.stdout


# ------------------------------------------------- dependabot --

def test_dependabot_covers_github_actions():
    yaml = pytest.importorskip("yaml", reason="PyYAML not installed (optional yaml extra)")
    config = yaml.safe_load(_read(".github/dependabot.yml"))
    assert config["version"] == 2
    updates = config["updates"]
    assert [u["package-ecosystem"] for u in updates] == [
        "github-actions"]
    assert updates[0]["schedule"]["interval"] == "weekly"
    assert updates[0]["directory"] == "/"


# ------------------------------------- CI coverage + parity --

def test_ci_action_job_covers_new_surfaces():
    ci = _read(".github/workflows/ci.yml")
    assert "steps.pass.outputs.strength" in ci
    assert "steps.gate.outputs.strength-gate" in ci
    assert "steps.badgate.outputs.strength" in ci
    assert "compare, badge and fix honour the strength gate" in ci
    assert "--fail-on-regression" in ci
    assert "badge" in ci and "--exit-zero" in ci
    assert "showproof fix" in ci


def test_action_inputs_parity_with_cli_flags():
    # Every check/verify-dir flag is an action input or a named
    # exclusion; a new CLI flag must make this decision here
    # instead of silently being unreachable from the action.
    from showproof.cli import build_parser
    parser = build_parser()
    sub = next(a for a in parser._actions
               if getattr(a, "choices", None)
               and "check" in a.choices)
    flags = set()
    for name in ("check", "verify-dir"):
        for action in sub.choices[name]._actions:
            flags.update(action.option_strings)
    action_yml = _read("action.yml")
    inputs = set(re.findall(r"(?m)^  ([a-z][a-z-]*):$",
                            action_yml.split("outputs:")[0]))
    reachable = {
        "--bundle": "bundle-dir",
        "--max-age-seconds": "max-age-seconds",
        "--min-strength": "min-strength",
        "--no-commands": "no-commands",
        "--jobs": "jobs",
        "--sarif": "sarif",
        "--junit": "junit",
        "--light": "light",
    }
    excluded = {
        "-h", "--help",          # argparse, no verdict
        "--json", "--markdown",  # summary is the action's report
        "--compact",  # token receipt; summary is the action report
        "--since",    # needs a prior receipt; no baseline input
        "--github-summary",      # always on in the action
        "--dry-run",             # exits 0 without a verdict
        "--no-history",          # always on in the action
        "--history-file",        # history never recorded in CI
        "--token-saver",  # compact stdout; summary+bundle are
                          # the action report, cache is local
        "--receipt-out",  # bundle already carries receipt.json
    }
    assert flags == set(reachable) | excluded, (
        f"undecided CLI flags: "
        f"{flags ^ (set(reachable) | excluded)}")
    assert set(reachable.values()) <= inputs


def test_matrix_classifiers_and_permissions():
    ci = _read(".github/workflows/ci.yml")
    # Lean CI: push/PR = ubuntu x [3.10 floor, 3.13]; manual
    # workflow_dispatch = full 3 OS x 3.10-3.14 (15 combos).
    # Both fromJSON branches pinned, dispatch first; classifiers
    # are judged against the full matrix, lean stays inside it.
    assert "github.event_name == 'workflow_dispatch'" in ci
    branches = [json.loads(m) for m in re.findall(
        r"'(\{\"os\":[^']+\})'", ci)]
    assert len(branches) == 2, branches
    full, lean = branches
    assert ci.index('"3.14"') < ci.index("||")
    pyproject = _read("pyproject.toml")
    classifiers = re.findall(
        r"Programming Language :: Python :: (\d+\.\d+)",
        pyproject)
    assert full["python"] == classifiers
    assert full["os"] == ["ubuntu-latest", "macos-latest",
                          "windows-latest"]
    assert len(full["os"]) * len(full["python"]) == 15
    # Lean shards 4 ways per Python with a 30-min cap; the
    # manual full matrix stays unsharded at 90 (2026-12-22:
    # unsharded py3.10 hit the old 15-min cap at ~34%).
    assert lean == {"os": ["ubuntu-latest"],
                    "python": ["3.10", "3.13"],
                    "shard": [0, 1, 2, 3], "shards": [4],
                    "timeout": [30]}
    assert full["shard"] == [0] and full["shards"] == [1]
    assert full["timeout"] == [90]
    assert set(lean["python"]) <= set(full["python"])
    assert 'requires-python = ">=3.10"' in pyproject
    # Least privilege: CI read-only at top level; release jobs
    # get exactly the one write each needs.
    assert re.search(r"(?m)^permissions:\n  contents: read$", ci)
    release = _read(".github/workflows/release.yml")
    assert "id-token: write" in release
    assert release.count("contents: write") == 1
    assert "security-events" not in ci
    # SARIF upload recipe keeps a per-leg category.
    docs = _read("docs/integrations.md")
    assert "category: showproof" in docs
    assert "category: showproof-${{ matrix.os }}" in docs
