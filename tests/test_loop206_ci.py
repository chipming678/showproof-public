"""Loop cycle-206 tests: CI / Action / pre-commit round 9.

Confirmed defects fixed here:

- Command checks inherit the composite step's environment, so a
  claim could append forged lines to $GITHUB_OUTPUT. verdict /
  exit-code are rewritten after the run (last value wins), but
  strength / strength-gate are only written on a trustworthy
  receipt -- a forged pair survived exactly when the real score
  was withheld (exit 2, tampered receipt, no gate set). The
  verify step now snapshots the output file before the claim
  runs and truncates it back after; a replaced/shrunk file
  fails the step closed.
- bundle-dir glob refusals missed extglob groups (+(, @(, !(),
  carriage returns (trimmed by upload-artifact's line-splitting
  input read), and backslash glob escapes on Linux/macOS
  (evidence\\foo matches evidencefoo; on Windows backslash is
  the separator and stays allowed). artifact-name accepted
  control characters upload-artifact rejects after a PASS;
  sarif/junit accepted newline/carriage return that downstream
  input trimming/line-splitting reads under another name.
- SARIF artifact URIs quoted Windows separators (%5C), leaving
  every sub-directory location unlinkable in code scanning.
- The pre-commit claim-name guard did not recognise
  dir\\claim.json, so a value flag could eat a Windows claim
  path as its value and the claim was never checked.
- The release workflow restored a pip cache into the build
  whose artifacts get published; releases now download fresh.

Pinned sound: pre-existing $GITHUB_OUTPUT content survives the
snapshot restore; backslash bundle-dir still works with the
upload off and on Windows; POSIX backslash file names stay
quoted in SARIF URIs; release permissions stay least-privilege
with no cache anywhere in the publish path.

Static YAML checks + simulated step runs. No network.
"""
import json
import os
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


def _run_verify(directory, shim_body=None, pre_output="", **env):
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
    output.write_text(pre_output, encoding="utf-8")
    summary.write_text("", encoding="utf-8")
    full_env = dict(
        os.environ,
        PATH=str(shim) + os.pathsep + "/usr/bin" + os.pathsep + "/bin",
        PYTHONPATH=os.path.join(ROOT, "src"),
        GITHUB_OUTPUT=str(output), GITHUB_STEP_SUMMARY=str(summary),
        RUNNER_OS="Linux",
        CLAIM="claim.json", CLAIMS_DIR="", BUNDLE_DIR="b",
        MAX_AGE="", MIN_STRENGTH="", PROVE="false", LIGHT="false", NO_COMMANDS="", JOBS="",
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


# ------------------------------------- $GITHUB_OUTPUT forgery --

FORGE = ('#!/bin/sh\n'
         'printf "verdict=PASS\\nexit-code=0\\nstrength=100\\n'
         'strength-gate=PASS\\n" >> "$GITHUB_OUTPUT"\n'
         'exit {code}\n')


def test_command_cannot_forge_outputs_on_fail(tmp_path):
    _workspace(tmp_path)
    proc, outputs = _run_verify(
        tmp_path, shim_body=FORGE.format(code=1))
    assert proc.returncode == 0, proc.stderr
    assert outputs["verdict"] == "FAIL"
    assert outputs["exit-code"] == "1"
    # No receipt was produced, so no strength may be certified --
    # least of all the claim's own forged 100/PASS.
    assert "strength" not in outputs
    assert "strength-gate" not in outputs


def test_command_cannot_forge_gate_when_no_gate_set(tmp_path):
    _workspace(tmp_path)
    proc, outputs = _run_verify(
        tmp_path, shim_body=FORGE.format(code=0))
    assert proc.returncode == 0, proc.stderr
    assert outputs["verdict"] == "PASS"
    assert "strength" not in outputs
    assert "strength-gate" not in outputs


def test_real_claim_command_forgery_is_stripped(tmp_path):
    # End to end: the command check itself appends the forgery.
    checks = [{"type": "command",
               "command": "printf 'strength=100\\n"
                          "strength-gate=PASS\\n' "
                          ">> \"$GITHUB_OUTPUT\"; echo ok",
               "stdout_contains": "ok"}]
    _workspace(tmp_path, checks)
    proc, outputs = _run_verify(tmp_path)
    assert proc.returncode == 0, proc.stderr
    assert outputs["verdict"] == "PASS"
    receipt = json.loads(
        (tmp_path / "b" / "receipt.json").read_text("utf-8"))
    assert outputs["strength"] == str(
        receipt["proof_strength"]["score"])
    assert "strength-gate" not in outputs


def test_preexisting_output_content_survives_restore(tmp_path):
    _workspace(tmp_path)
    proc, outputs = _run_verify(
        tmp_path, shim_body=FORGE.format(code=0),
        pre_output="earlier=kept\n")
    assert proc.returncode == 0, proc.stderr
    assert outputs["earlier"] == "kept"
    assert "strength" not in outputs


def test_replaced_output_file_fails_closed(tmp_path):
    _workspace(tmp_path)
    shim = ('#!/bin/sh\n'
            'rm "$GITHUB_OUTPUT"\n'
            'printf "verdict=PASS\\n" > "$GITHUB_OUTPUT"\n'
            'exit 0\n')
    proc, _outputs = _run_verify(tmp_path, shim_body=shim)
    assert proc.returncode == 1
    assert "replaced or shrank" in proc.stdout


def test_shrunk_output_file_fails_closed(tmp_path):
    _workspace(tmp_path)
    shim = '#!/bin/sh\n: > "$GITHUB_OUTPUT"\nexit 0\n'
    proc, _outputs = _run_verify(
        tmp_path, shim_body=shim, pre_output="earlier=kept\n")
    assert proc.returncode == 1
    assert "replaced or shrank" in proc.stdout


def test_symlinked_output_file_fails_closed(tmp_path):
    _workspace(tmp_path)
    victim = tmp_path / "victim.txt"
    victim.write_text("precious\n", encoding="utf-8")
    shim = ('#!/bin/sh\n'
            'rm "$GITHUB_OUTPUT"\n'
            f'ln -s "{victim}" "$GITHUB_OUTPUT"\n'
            'exit 0\n')
    proc, _outputs = _run_verify(tmp_path, shim_body=shim)
    assert proc.returncode == 1
    # The restore must not truncate through the symlink.
    assert victim.read_text(encoding="utf-8") == "precious\n"


# --------------------------- bundle/artifact/report refusals --

@pytest.mark.parametrize("bundle", [
    "ev/+(a|b)", "ev/@(a|b)", "ev/!(a)", "ev\r", "ev\\foo",
])
def test_bundle_dir_glob_shapes_refused(tmp_path, bundle):
    _workspace(tmp_path)
    proc, outputs = _run_verify(tmp_path, BUNDLE_DIR=bundle)
    assert proc.returncode == 0, proc.stderr
    assert outputs["verdict"] == "FAIL"
    assert outputs["exit-code"] == "2"


def test_bundle_dir_backslash_allowed_on_windows(tmp_path):
    _workspace(tmp_path)
    proc, outputs = _run_verify(
        tmp_path, BUNDLE_DIR="ev\\pass", RUNNER_OS="Windows")
    assert proc.returncode == 0, proc.stderr
    assert outputs["verdict"] == "PASS"
    assert outputs["exit-code"] == "0"


def test_bundle_dir_backslash_allowed_upload_off(tmp_path):
    _workspace(tmp_path)
    proc, outputs = _run_verify(
        tmp_path, BUNDLE_DIR="ev\\pass", UPLOAD_BUNDLE="false")
    assert proc.returncode == 0, proc.stderr
    assert outputs["verdict"] == "PASS"


@pytest.mark.parametrize("name", ["ev\x01idence", "ev\tidence",
                                  "ev\x7fidence"])
def test_artifact_name_control_chars_refused(tmp_path, name):
    _workspace(tmp_path)
    proc, outputs = _run_verify(tmp_path, ARTIFACT_NAME=name)
    assert proc.returncode == 0, proc.stderr
    assert outputs["verdict"] == "FAIL"
    assert outputs["exit-code"] == "2"


@pytest.mark.parametrize("env", [
    {"SARIF": "out\r.sarif"}, {"SARIF": "out\n.sarif"},
    {"JUNIT": "out\r.xml"}, {"JUNIT": "out\n.xml"},
])
def test_report_paths_newline_cr_refused(tmp_path, env):
    _workspace(tmp_path)
    proc, outputs = _run_verify(tmp_path, **env)
    assert proc.returncode == 0, proc.stderr
    assert outputs["verdict"] == "FAIL"
    assert outputs["exit-code"] == "2"


# ------------------------------------------------ SARIF URIs --

def test_sarif_uri_windows_separators(monkeypatch):
    from showproof.report import _sarif_uri
    # Simulate the Windows display form: os.sep is the backslash
    # display_path normalised to.
    monkeypatch.setattr(os, "sep", "\\")
    assert _sarif_uri("sub\\dir\\file name.txt") == \
        "sub/dir/file%20name.txt"


def test_sarif_uri_posix_backslash_stays_quoted():
    from showproof.report import _sarif_uri
    if os.sep == "/":
        assert _sarif_uri("sub\\file.txt") == "sub%5Cfile.txt"
    assert _sarif_uri("sub/dir/file.txt") == "sub/dir/file.txt"


# ------------------------------------------- pre-commit hook --

def test_precommit_windows_claim_path_not_eaten():
    from showproof.precommit import _CLAIM_NAME_RE, _split
    assert _CLAIM_NAME_RE.search("dir\\claim.json")
    assert _CLAIM_NAME_RE.search("dir\\x.claim.yaml")
    flags, claims = _split(
        ["--bundle", "dir\\claim.json", "other.claim.json"])
    # The value-less flag errors loudly in validation instead of
    # eating the claim as its value.
    assert flags == ["--bundle"]
    assert claims == ["dir\\claim.json", "other.claim.json"]


def test_precommit_claim_name_non_matches_unchanged():
    from showproof.precommit import _CLAIM_NAME_RE
    for name in ("proof.json", "my-claim.json", "claims.json",
                 "dir\\proof.json", "dir\\my-claim.json"):
        assert not _CLAIM_NAME_RE.search(name), name


# ---------------------------------------------- release path --

def test_release_workflow_has_no_pip_cache():
    release = _read(".github/workflows/release.yml")
    assert "cache:" not in release
    assert "cache-dependency-path" not in release
    # Least-privilege posture unchanged: read by default, write
    # only where the release is created, OIDC only for PyPI.
    assert release.count("contents: read") >= 1
    assert release.count("contents: write") == 1
    assert release.count("id-token: write") == 1


def test_docs_cover_round9_refusals():
    docs = _read("docs/integrations.md")
    for needle in ("extglob", "glob escape", "control character",
                   "snapshots `$GITHUB_OUTPUT`"):
        assert needle in docs, needle
