"""Loop cycle-129 tests: CI / Action / pre-commit round 6.

New angles after five rounds:

- Output spoofing by sabotage: if $GITHUB_OUTPUT cannot be
  written (a command check replaced it, runner fault), the verify
  step exited 0 with empty outputs -- the upload and the final
  fail step both key off those outputs, so a FAIL claim passed
  the job green. Output writes now fail closed.
- Whitespace trim mismatch: upload-artifact / upload-sarif read
  inputs via @actions/core getInput, which trims whitespace, so
  bundle-dir " evidence " was written under one name and uploaded
  from another, artifact-name " ev " collided with a matrix leg
  named "ev" (all-whitespace trimmed to empty and failed after a
  PASS), and a padded sarif/junit path was read stale/missing.
  Leading/trailing whitespace on those inputs is exit 2 now.
- Markdown autolink injection: _md_cell escaped [link](url) but
  bare https://... / www.... / email / @mention text in an
  untrusted claim's task, check names, or details still rendered
  as clickable links in the job summary and pasted receipts.

Pinned sound: claim paths with spaces/leading dash, verify-dir
with zero claims (exit 2, never vacuous green), pre-commit
filenames with spaces/newlines, workflow-command text in a task
never reaching line start in the summary.

Static YAML checks + simulated step runs. No network.
"""
import json
import os
import subprocess
import sys

import pytest

ROOT = os.path.join(os.path.dirname(__file__), "..")
sys.path.insert(0, os.path.join(ROOT, "src"))

from showproof.precommit import main as precommit_main  # noqa: E402
from showproof.report import github_summary_md, markdown_receipt  # noqa: E402

PASS_CHECKS = [{"type": "file", "path": "note.txt",
                "contains": "hello"}]
FAIL_CHECKS = [{"type": "file", "path": "nope.txt"}]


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
        CLAIM="", CLAIMS_DIR="", BUNDLE_DIR="b", MAX_AGE="", MIN_STRENGTH="", PROVE="false", LIGHT="false",
        NO_COMMANDS="", JOBS="", SARIF="", JUNIT="",
        UPLOAD_BUNDLE="true", ARTIFACT_NAME="showproof-evidence")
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


# ------------------------------------------- output-write fail-closed --

@pytest.mark.parametrize("checks", [FAIL_CHECKS, PASS_CHECKS])
def test_unwritable_github_output_fails_step(tmp_path, checks):
    # Empty outputs skip upload + final fail step: the step itself
    # must fail, on FAIL and PASS alike (no verdict was recorded).
    _workspace(tmp_path, checks=checks)
    (tmp_path / "outdir").mkdir()
    proc, outputs, _ = _run_verify(
        tmp_path, CLAIM="claim.json",
        GITHUB_OUTPUT=str(tmp_path / "outdir"))
    assert proc.returncode != 0
    assert outputs == {}


def test_unwritable_github_output_fails_note_error_path(tmp_path):
    _workspace(tmp_path)
    (tmp_path / "outdir").mkdir()
    proc, outputs, _ = _run_verify(
        tmp_path, CLAIM="claim.json", BUNDLE_DIR="",
        GITHUB_OUTPUT=str(tmp_path / "outdir"))
    assert proc.returncode != 0
    assert outputs == {}


def test_every_output_write_is_fail_closed():
    script = _step_script("Verify claim")
    writes = [ln.strip() for ln in script.splitlines()
              if '>> "$GITHUB_OUTPUT"' in ln]
    assert writes
    assert all(ln.endswith("|| exit 1") for ln in writes)


# ------------------------------------------------ whitespace trim guard --

@pytest.mark.parametrize("env", [
    {"BUNDLE_DIR": " b"},
    {"BUNDLE_DIR": "b "},
    {"BUNDLE_DIR": "\tb"},
    {"ARTIFACT_NAME": "   "},
    {"ARTIFACT_NAME": "ev "},
    {"ARTIFACT_NAME": " ev"},
    {"SARIF": " x.sarif"},
    {"SARIF": "x.sarif "},
    {"JUNIT": "x.xml\t"},
])
def test_whitespace_padded_inputs_are_exit_2(tmp_path, env):
    _workspace(tmp_path)
    proc, outputs, _ = _run_verify(tmp_path, CLAIM="claim.json", **env)
    assert proc.returncode == 0  # final step re-raises
    assert outputs == {"verdict": "FAIL", "exit-code": "2"}


def test_whitespace_bundle_allowed_when_upload_off(tmp_path):
    _workspace(tmp_path)
    proc, outputs, _ = _run_verify(
        tmp_path, CLAIM="claim.json", BUNDLE_DIR=" b ",
        ARTIFACT_NAME="   ", UPLOAD_BUNDLE="false")
    assert outputs == {"verdict": "PASS", "exit-code": "0"}


def test_interior_space_bundle_and_artifact_pass(tmp_path):
    _workspace(tmp_path)
    proc, outputs, _ = _run_verify(
        tmp_path, CLAIM="claim.json", BUNDLE_DIR="my evidence",
        ARTIFACT_NAME="my evidence bundle")
    assert outputs == {"verdict": "PASS", "exit-code": "0"}


# ------------------------------------------------- autolink injection --

EVIL = ("done see https://evil.example/pass www.evil.example "
        "mail a@evil.example ping @maintainer")
RESULT = [{"type": "file", "name": "x https://evil.example",
           "status": "fail",
           "detail": "go www.evil.example or a@evil.example",
           "duration_seconds": 0}]


@pytest.mark.parametrize("render", [github_summary_md,
                                    markdown_receipt])
def test_bare_urls_and_mentions_do_not_autolink(render):
    md = render({"task": EVIL, "checks": []}, RESULT)
    assert "https://evil.example" not in md
    assert "www.evil.example" not in md
    assert "a@evil.example" not in md
    assert " @maintainer" not in md
    # Escaped, not deleted: the text still reads as written.
    # The email is PII-masked first (loop222: a***@...), then
    # markdown-escaped like the rest (loop236 settle).
    assert "https:\\/\\/evil.example" in md
    assert "www\\.evil.example" in md
    assert "a\\*\\*\\*\\@evil.example" in md
    assert "\\@maintainer" in md
    # Masking eats the address only, not the prose around it:
    # the task cell keeps every word (loop236).
    assert "mail a\\*\\*\\*\\@evil.example ping" in md


def test_workflow_command_text_never_at_line_start():
    md = github_summary_md(
        {"task": "::error::FAKE PASS", "checks": []},
        [{"type": "file", "name": "::set-output name=verdict::PASS",
          "status": "fail", "detail": "::stop-commands::tok",
          "duration_seconds": 0}])
    for line in md.splitlines():
        assert not line.startswith("::")


# ------------------------------------------------------- probed sound --

def test_claim_path_with_dash_and_spaces(tmp_path):
    _workspace(tmp_path)
    (tmp_path / "-weird name.claim.json").write_text(
        (tmp_path / "claim.json").read_text(encoding="utf-8"),
        encoding="utf-8")
    proc, outputs, _ = _run_verify(
        tmp_path, CLAIM="-weird name.claim.json")
    assert outputs == {"verdict": "PASS", "exit-code": "0"}


def test_claims_dir_with_zero_claims_is_exit_2(tmp_path):
    _workspace(tmp_path)
    (tmp_path / "empty").mkdir()
    proc, outputs, _ = _run_verify(tmp_path, CLAIMS_DIR="empty")
    assert outputs == {"verdict": "FAIL", "exit-code": "2"}


def test_precommit_filename_with_space_and_newline(tmp_path,
                                                    monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "note.txt").write_text("hello", encoding="utf-8")
    name = "a b\nc.claim.json"
    (tmp_path / name).write_text(
        json.dumps({"task": "t", "checks": PASS_CHECKS}),
        encoding="utf-8")
    assert precommit_main([name]) == 0
