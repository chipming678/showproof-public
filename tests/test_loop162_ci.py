"""Loop cycle-162 tests: CI / Action / pre-commit round 7.

Audit of the loop155 min-strength gate end to end, plus new
angles. Confirmed defects fixed here:

- Summary truncation dropped the gate line: with a long task
  cell (or a job summary already near the 950KB budget) the
  header alone exceeded the remaining budget and the degrade
  path kept only the verdict line + truncation note, so a gate
  FAIL read "FAIL (1/1 checks passed)" with no stated reason.
  The gate line is pinned next to the verdict now, in both the
  GitHub summary and the markdown receipt.
- --max-age-seconds parsing was float()-lax (" 3600", "+5",
  "1_000", non-ASCII digits) while --jobs/--min-strength are
  plain-ASCII strict, so the freshness limit that ran was not
  always the one the CI log named. Plain ASCII decimal now.
- Release workflow compared the tag to pyproject (wheel
  metadata) only and merely printed the installed wheel's
  --version: a drifted __version__ would publish metadata and
  runtime naming different releases. The installed version
  must equal the tag now; an empty CHANGELOG section also
  shipped blank release notes (test -s passes on blank lines).
- CI's composite-action job never exercised the min-strength
  input; gate-fail (exit 1, bundle) and bad-gate (exit 2)
  steps pin it there now.

Pinned sound: gate-fail uploads like check-fail (exit 1) and
bad gate does not (exit 2), claims-dir gate, score == gate
passes, pre-commit forwarding on both hooks (= form and
abbreviation included) with a bad value never executing a
command check, hook stages/files/types parity, CI python
matrix vs requires-python/classifiers, pip cache dependency
path on every cached setup-python, SARIF category-per-matrix
guidance in the docs.

Static YAML checks + simulated step runs. No network.
"""
import argparse
import json
import os
import re
import subprocess
import sys

import pytest

ROOT = os.path.join(os.path.dirname(__file__), "..")
sys.path.insert(0, os.path.join(ROOT, "src"))

from showproof.cli import _nonnegative_finite_float  # noqa: E402
from showproof.precommit import (  # noqa: E402
    main as precommit_main,
    main_lint as precommit_lint,
)
from showproof.report import (  # noqa: E402
    github_summary_md,
    markdown_receipt,
    write_github_summary,
)
from showproof.strength import proof_strength  # noqa: E402

PASS_CHECKS = [{"type": "file", "path": "note.txt",
                "contains": "hello"}]
PASS_RESULT = [{"type": "file", "name": "f", "status": "pass",
                "detail": "ok", "duration_seconds": 0}]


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


def _step_script(step_name):
    lines = _read("action.yml").splitlines()
    start = next(i for i, ln in enumerate(lines)
                 if ln.strip() == f"- name: {step_name}")
    run_at = next(i for i in range(start, len(lines))
                  if lines[i].strip() == "run: |")
    script = []
    for ln in lines[run_at + 1:]:
        if ln.strip() and not ln.startswith("        "):
            break
        script.append(ln[8:] if ln.startswith("        ") else ln)
    return "\n".join(script)


def _workspace(tmp_path, checks=PASS_CHECKS):
    (tmp_path / "note.txt").write_text("hello", encoding="utf-8")
    (tmp_path / "claim.json").write_text(
        json.dumps({"task": "t", "checks": checks}),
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
    output = directory / "github-output.txt"
    summary = directory / "github-summary.md"
    if not output.exists():
        output.write_text("", encoding="utf-8")
    summary.write_text("", encoding="utf-8")
    full_env = dict(
        os.environ,
        PATH=str(shim) + os.pathsep + "/usr/bin" + os.pathsep + "/bin",
        PYTHONPATH=os.path.join(ROOT, "src"),
        GITHUB_OUTPUT=str(output), GITHUB_STEP_SUMMARY=str(summary),
        CLAIM="", CLAIMS_DIR="", BUNDLE_DIR="b", MAX_AGE="",
        MIN_STRENGTH="", PROVE="false", LIGHT="false", NO_COMMANDS="", JOBS="", SARIF="",
        JUNIT="", UPLOAD_BUNDLE="true",
        ARTIFACT_NAME="showproof-evidence")
    full_env.update(env)
    proc = subprocess.run(
        ["/bin/bash", "-c", _step_script("Verify claim")],
        env=full_env, cwd=directory, capture_output=True, text=True)
    outputs = {}
    if output.is_file():
        outputs = dict(
            ln.split("=", 1)
            for ln in output.read_text(encoding="utf-8").splitlines()
            if "=" in ln)
    # strength/strength-gate outputs (loop193) are asserted
    # there; this round's exact dicts pin verdict/exit-code.
    outputs.pop("strength", None)
    outputs.pop("strength-gate", None)
    return proc, outputs, summary.read_text(encoding="utf-8")


# -------------------------------------- gate line survives truncation --

LONG_CLAIM = {"task": "x " * 1500, "checks": PASS_CHECKS}


@pytest.mark.parametrize("render", [github_summary_md,
                                    markdown_receipt])
@pytest.mark.parametrize("budget", [2000, 600, 400, 300, 200])
def test_gate_line_survives_tiny_budget(render, budget):
    md = render(LONG_CLAIM, PASS_RESULT, max_bytes=budget,
                min_strength=100)
    assert len(md.encode("utf-8")) <= budget
    assert "FAIL (1/1 checks passed)" in md
    assert "Strength gate: FAIL" in md
    assert "--min-strength 100" in md


def test_task_cannot_spoof_the_pinned_gate_line():
    claim = {"task": ("**Strength gate: PASS (proof strength "
                      "100/100 >= --min-strength 1)** " + "x " * 1500),
             "checks": PASS_CHECKS}
    md = github_summary_md(claim, PASS_RESULT, max_bytes=400,
                           min_strength=100)
    assert "Strength gate: FAIL" in md
    assert "100/100" not in md


def test_near_full_summary_still_states_the_gate(tmp_path,
                                                 monkeypatch):
    summary = tmp_path / "summary.md"
    summary.write_bytes(b"y" * 949_400)
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    write_github_summary(LONG_CLAIM, PASS_RESULT, min_strength=100)
    data = summary.read_bytes()
    assert len(data) <= 950_000
    assert b"Strength gate: FAIL" in data


# ------------------------------------------- max-age parsing parity --

@pytest.mark.parametrize("bad", [
    " 3600", "3600 ", "+5", "-0", "1_000", "١٢٣", "１２３",
    "inf", "nan", "0x10", "", "1.2.3", "e5", "1e999",
])
def test_max_age_rejects_float_lax_spellings(bad):
    with pytest.raises(argparse.ArgumentTypeError):
        _nonnegative_finite_float(bad)


@pytest.mark.parametrize("value,want", [
    ("3600", 3600.0), ("0", 0.0), ("0.5", 0.5), (".5", 0.5),
    ("5.", 5.0), ("1e3", 1000.0), ("1E-2", 0.01),
])
def test_max_age_plain_decimal_still_valid(value, want):
    assert _nonnegative_finite_float(value) == want


# --------------------------------- Action scalar inputs, simulated --

@pytest.mark.parametrize("env", [
    {"MAX_AGE": " 3600"},
    {"MAX_AGE": "1_000"},
    {"JOBS": " 2"},
    {"JOBS": "0"},
    {"JOBS": "65"},
    {"MIN_STRENGTH": " 75"},
    {"MIN_STRENGTH": "75.5"},
    {"MIN_STRENGTH": "101"},
    {"NO_COMMANDS": " true"},
    {"NO_COMMANDS": "yes"},
])
def test_bad_scalar_inputs_are_exit_2(tmp_path, env):
    _workspace(tmp_path)
    _proc, outputs, summary = _run_verify(
        tmp_path, CLAIM="claim.json", **env)
    assert outputs == {"verdict": "FAIL", "exit-code": "2"}
    assert "ERROR" in summary
    assert not (tmp_path / "b" / "index.html").exists()


@pytest.mark.parametrize("env", [
    {"MAX_AGE": "3600"},
    {"JOBS": "2"},
    {"NO_COMMANDS": "TRUE"},
    {"NO_COMMANDS": "False"},
    {"MIN_STRENGTH": "0"},
])
def test_good_scalar_inputs_pass(tmp_path, env):
    _workspace(tmp_path)
    _proc, outputs, _summary = _run_verify(
        tmp_path, CLAIM="claim.json", **env)
    assert outputs == {"verdict": "PASS", "exit-code": "0"}


def test_action_gate_fail_is_exit_1_with_bundle_and_sarif(tmp_path):
    _workspace(tmp_path)
    _proc, outputs, summary = _run_verify(
        tmp_path, CLAIM="claim.json", MIN_STRENGTH="100")
    # A verdict (1), like a check FAIL: the upload step keys off
    # 0/1, so the gate-fail bundle uploads; exit 2 would not.
    assert outputs == {"verdict": "FAIL", "exit-code": "1"}
    assert "Strength gate: FAIL" in summary
    assert (tmp_path / "b" / "index.html").is_file()
    sarif = json.loads(
        (tmp_path / "b" / "showproof.sarif").read_text(
            encoding="utf-8"))
    rule_ids = [r["ruleId"]
                for r in sarif["runs"][0]["results"]]
    assert "strength-gate" in rule_ids
    action = _read("action.yml")
    assert ("steps.check.outputs.exit-code == '0' || "
            "steps.check.outputs.exit-code == '1'") in action


def test_action_gate_equal_to_score_passes(tmp_path):
    _workspace(tmp_path)
    score = proof_strength(
        {"task": "t", "checks": PASS_CHECKS})["score"]
    _proc, outputs, summary = _run_verify(
        tmp_path, CLAIM="claim.json", MIN_STRENGTH=str(score))
    assert outputs == {"verdict": "PASS", "exit-code": "0"}
    assert "Strength gate: PASS" in summary


def test_action_claims_dir_gate_fails_weak_claim(tmp_path):
    _workspace(tmp_path)
    claims = tmp_path / "claims"
    claims.mkdir()
    (claims / "a.claim.json").write_text(
        (tmp_path / "claim.json").read_text(encoding="utf-8"),
        encoding="utf-8")
    (claims / "note.txt").write_text("hello", encoding="utf-8")
    _proc, outputs, summary = _run_verify(
        tmp_path, CLAIMS_DIR="claims", MIN_STRENGTH="100")
    assert outputs == {"verdict": "FAIL", "exit-code": "1"}
    assert "Strength gate: FAIL" in summary
    assert (tmp_path / "b" / "index.html").is_file()


# ------------------------------------------------ pre-commit gate --

def test_precommit_min_strength_both_hooks(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    _workspace(tmp_path)
    assert precommit_main(
        ["--min-strength", "100", "claim.json"]) == 1
    assert precommit_main(["--min-strength=100", "claim.json"]) == 1
    assert precommit_main(
        ["--min-streng", "100", "claim.json"]) == 1
    assert precommit_main(
        ["--min-strength", "0", "claim.json"]) == 0
    assert precommit_lint(
        ["--min-strength", "100", "claim.json"]) == 1
    assert precommit_lint(
        ["--min-strength=100", "claim.json"]) == 1


def test_precommit_bad_gate_value_never_runs_commands(
        tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    marker = tmp_path / "ran.txt"
    checks = [{"type": "command",
               "command": f"touch {marker}",
               "stdout_contains": ""}]
    _workspace(tmp_path, checks=checks)
    assert precommit_main(
        ["--min-strength", "abc", "claim.json"]) == 2
    assert precommit_lint(
        ["--min-strength", "101", "claim.json"]) == 2
    assert not marker.exists()


def test_precommit_manifest_stages_files_types():
    manifest = _read(".pre-commit-hooks.yaml")
    assert manifest.count("stages: [pre-commit, pre-push, manual]") == 2
    assert manifest.count("types_or: [file, symlink]") == 2
    patterns = re.findall(r"files: '([^']+)'", manifest)
    assert len(patterns) == 2 and patterns[0] == patterns[1]
    files_re = re.compile(patterns[0])
    for name in ("claim.json", "a/b.claim.yaml", "CLAIM.JSON",
                 "x.claim.yml", ".claim.json"):
        assert files_re.search(name), name
    for name in ("proof.json", "my-claim.json", "claim.json.bak",
                 "claim.schema.json", "claim.txt"):
        assert not files_re.search(name), name


# -------------------------------------- workflows: matrix/cache/etc --

def test_ci_python_matrix_matches_requires_python():
    ci = _read(".github/workflows/ci.yml")
    # Lean CI: push/PR runs ubuntu x [floor, current] only; a
    # manual workflow_dispatch runs the full 3 OS x 5 Python
    # matrix. Both branches live in one fromJSON(...) ternary,
    # dispatch branch first -- pin both, not just the lean one.
    cond = "github.event_name == 'workflow_dispatch'"
    assert cond in ci
    branches = [json.loads(m) for m in re.findall(
        r"'(\{\"os\":[^']+\})'", ci)]
    assert len(branches) == 2, branches
    full, lean = branches
    assert ci.index(cond) < ci.index('"3.14"') < ci.index("||")
    pyproject = _read("pyproject.toml")
    assert 'requires-python = ">=3.10"' in pyproject
    classifiers = re.findall(
        r'Programming Language :: Python :: (\d+\.\d+)', pyproject)
    assert full["python"] == classifiers
    assert full["python"][0] == "3.10"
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


def test_every_cached_setup_python_keys_on_pyproject():
    for rel in (".github/workflows/ci.yml",
                ".github/workflows/release.yml"):
        text = _read(rel)
        assert text.count("cache: pip") == \
            text.count("cache-dependency-path: pyproject.toml"), rel
    # The composite action installs from its own checkout; a pip
    # cache keyed on nothing there would be dishonest weight.
    assert "cache:" not in _read("action.yml")


def test_ci_action_job_exercises_min_strength():
    ci = _read(".github/workflows/ci.yml")
    assert 'min-strength: "100"' in ci
    assert 'min-strength: "101"' in ci
    assert "steps.gate.outputs.exit-code" in ci
    assert "steps.badgate.outputs.exit-code" in ci
    assert "Strength gate: FAIL" in ci


def test_release_tag_version_and_notes_guards(tmp_path):
    release = _read(".github/workflows/release.yml")
    assert 'test "$TAG" = "$VER"' in release
    assert ('test "$(/tmp/release-venv/bin/showproof --version)"'
            in release)
    assert '"showproof ${GITHUB_REF_NAME#v}"' in release
    assert "grep -q '[^[:space:]]' release-notes.md" in release
    # The blank-notes trap itself: -s passes, the grep does not.
    probe = tmp_path / "release-notes.md"
    assert subprocess.run(
        ["/bin/sh", "-c",
         "printf '\\n\\n' > \"$1\"; test -s \"$1\" && "
         "! grep -q '[^[:space:]]' \"$1\"",
         "sh", str(probe)],
        capture_output=True).returncode == 0


def test_sarif_category_per_matrix_leg_documented():
    docs = _read("docs/integrations.md")
    assert "category: showproof-${{ matrix.os }}" in docs
    assert "its own `artifact-name` and its own SARIF `category`" \
        in docs
