"""Loop cycle-75 tests: GitHub Action adversarial round 3.

Round 2 (test_loop41_action.py) gave the action env-passed inputs,
safe mode, SARIF/JUnit outputs, and exit-code normalisation.
Round 3 attacked what a consumer on a real runner hits next:

- the ffmpeg install step hard-failed the whole job on runners
  without sudo/brew/choco (self-hosted, container), before
  verification, even for claims with no video checks;
- the bundle upload ran on exit 2 / empty outputs, publishing
  whatever stale bundle already sat in bundle-dir as this run's
  receipt, and upload-artifact's hidden-file default silently
  dropped dotfile evidence from the artifact;
- upload-artifact treats its path as glob patterns, so a
  bundle-dir like "evidence[prod]" silently uploaded nothing,
  and an invalid artifact-name failed the job after a PASS;
- the docs recipes gated continue-on-error on exit-code == '1'
  (empty output from a setup failure read as pass) and uploaded
  SARIF on != '2' (empty output uploaded a missing/stale file).

Static assertions + simulated step runs. No network, no GitHub.

Plain-assert test_* functions; run with pytest or directly:
    python3 tests/test_loop75_action.py
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.join(os.path.dirname(__file__), "..")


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


def _action():
    return _read("action.yml")


def _docs():
    return _read(os.path.join("docs", "integrations.md"))


def _step_script(step_name):
    """The run: | block of the named composite step."""
    lines = _action().splitlines()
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


def _tmp():
    return tempfile.mkdtemp(prefix="showproof-loop75-")


def _write(directory, name, data):
    path = os.path.join(directory, name)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(data)
    return path


def _claim(directory, name, checks, task="t"):
    return _write(directory, name,
                  json.dumps({"task": task, "checks": checks}))


def _run_verify(directory, **env):
    shim = os.path.join(directory, "bin")
    os.makedirs(shim, exist_ok=True)
    _write(shim, "showproof",
           f'#!/bin/sh\nexec "{sys.executable}" -m showproof "$@"\n')
    os.chmod(os.path.join(shim, "showproof"), 0o755)
    output = os.path.join(directory, "github-output.txt")
    summary = os.path.join(directory, "github-summary.md")
    open(output, "w").close()
    open(summary, "w").close()
    full_env = dict(
        os.environ,
        PATH=shim + os.pathsep + "/usr/bin" + os.pathsep + "/bin",
        PYTHONPATH=os.path.join(ROOT, "src"),
        GITHUB_OUTPUT=output, GITHUB_STEP_SUMMARY=summary,
        CLAIM="", CLAIMS_DIR="", BUNDLE_DIR="", MAX_AGE="", MIN_STRENGTH="", PROVE="false", LIGHT="false",
        NO_COMMANDS="", JOBS="", SARIF="", JUNIT="",
        # Mirror the action defaults.
        UPLOAD_BUNDLE="true", ARTIFACT_NAME="showproof-evidence")
    full_env.update(env)
    proc = subprocess.run(["/bin/bash", "-c", _step_script("Verify claim")],
                          env=full_env, cwd=directory,
                          capture_output=True, text=True)
    outputs = dict(ln.split("=", 1) for ln in
                   open(output).read().splitlines() if "=" in ln)
    # strength/strength-gate outputs (loop193) are asserted
    # there; this round's exact dicts pin verdict/exit-code.
    outputs.pop("strength", None)
    outputs.pop("strength-gate", None)
    with open(summary, encoding="utf-8") as fh:
        summary_text = fh.read()
    return proc, outputs, summary_text


# ------------------------------------------------------- ffmpeg steps --

def _run_ffmpeg_step(step_name, installers):
    """Run an Install ffmpeg step with no ffmpeg on PATH and the
    named installers present but failing (no sudo rights etc.)."""
    d = _tmp()
    fakebin = os.path.join(d, "fakebin")
    os.makedirs(fakebin)
    for tool in ("head",):
        src = shutil.which(tool)
        if src:
            os.symlink(src, os.path.join(fakebin, tool))
    for name in installers:
        _write(fakebin, name, "#!/bin/sh\necho denied >&2\nexit 1\n")
        os.chmod(os.path.join(fakebin, name), 0o755)
    # Runner invokes bash steps with -eo pipefail; mirror that.
    proc = subprocess.run(
        ["/bin/bash", "--noprofile", "--norc", "-eo", "pipefail", "-c",
         _step_script(step_name)],
        env=dict(os.environ, PATH=fakebin),
        capture_output=True, text=True)
    return proc


def test_ffmpeg_install_failure_warns_instead_of_killing_job():
    for step, installers in (("Install ffmpeg", ["sudo"]),
                             ("Install ffmpeg (macOS)", ["brew"]),
                             ("Install ffmpeg (Windows)", ["choco"])):
        proc = _run_ffmpeg_step(step, installers)
        assert proc.returncode == 0, (step, proc.stdout, proc.stderr)
        assert "::warning::ffmpeg is not available" in proc.stdout, \
            (step, proc.stdout)
    # Structural: every install command is failure-tolerant.
    action = _action()
    assert action.count("::warning::ffmpeg is not available") == 3
    for bare in ("\n          sudo apt-get install",
                 "\n          brew install ffmpeg\n",
                 "\n          choco install ffmpeg -y\n"):
        assert bare not in action, bare


def test_ffmpeg_present_skips_install_and_warning():
    d = _tmp()
    fakebin = os.path.join(d, "fakebin")
    os.makedirs(fakebin)
    _write(fakebin, "ffmpeg",
           "#!/bin/sh\necho 'ffmpeg version 7.0-test'\n")
    os.chmod(os.path.join(fakebin, "ffmpeg"), 0o755)
    head = shutil.which("head")
    if head:
        os.symlink(head, os.path.join(fakebin, "head"))
    proc = subprocess.run(
        ["/bin/bash", "--noprofile", "--norc", "-eo", "pipefail", "-c",
         _step_script("Install ffmpeg")],
        env=dict(os.environ, PATH=fakebin),
        capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr
    assert "ffmpeg version 7.0-test" in proc.stdout
    assert "::warning::" not in proc.stdout


# ------------------------------------------------------ bundle upload --

def test_upload_only_on_real_verdict_and_includes_hidden():
    action = _action()
    assert ("if: always() && inputs.upload-bundle == 'true' && "
            "(steps.check.outputs.exit-code == '0' || "
            "steps.check.outputs.exit-code == '1')") in action
    assert "include-hidden-files: true" in action
    # Outputs admit they can be empty (earlier step failed), so
    # consumers know to gate on != '0'.
    assert "empty if an earlier" in action


def test_dotfile_evidence_lands_in_bundle_so_hidden_upload_matters():
    d = _tmp()
    _write(d, ".hidden.txt", "secret-ish\n")
    claim = _claim(d, "claim.json", [
        {"type": "file", "path": ".hidden.txt", "contains": "secret"}])
    bundle = os.path.join(d, "b")
    _, out, _ = _run_verify(d, CLAIM=claim, BUNDLE_DIR=bundle)
    assert out == {"verdict": "PASS", "exit-code": "0"}, out
    # The bundle copy keeps the dotfile name; without
    # include-hidden-files upload-artifact would drop exactly this.
    assert os.path.isfile(os.path.join(bundle, "evidence",
                                       ".hidden.txt"))


def test_stale_bundle_on_exit2_is_not_this_runs_receipt():
    d = _tmp()
    bundle = os.path.join(d, "stale")
    _write(bundle, "index.html", "OLD PASS")
    _, out, summary = _run_verify(
        d, CLAIM=os.path.join(d, "missing.json"), BUNDLE_DIR=bundle)
    assert out == {"verdict": "FAIL", "exit-code": "2"}, out
    assert "ERROR" in summary
    # The stale file is untouched on disk, which is exactly why the
    # upload step (asserted above) must not run on exit 2.
    with open(os.path.join(bundle, "index.html")) as fh:
        assert fh.read() == "OLD PASS"


def test_glob_bundle_dir_refused_only_when_uploading():
    d = _tmp()
    _write(d, "note.txt", "hello\n")
    claim = _claim(d, "claim.json", [
        {"type": "file", "path": "note.txt", "contains": "hello"}])
    for bundle in ("evidence[prod]", "ev*", "!evidence", "~evidence",
                   "ev\nidence", "evidence{a,b}"):
        _, out, summary = _run_verify(d, CLAIM=claim,
                                      BUNDLE_DIR=bundle)
        assert out == {"verdict": "FAIL", "exit-code": "2"}, \
            (bundle, out)
        assert "glob" in summary, (bundle, summary)
        assert not os.path.exists(os.path.join(d, bundle)), bundle
    # Same name with the upload off is a perfectly good local dir.
    _, out, _ = _run_verify(d, CLAIM=claim,
                            BUNDLE_DIR="evidence[prod]",
                            UPLOAD_BUNDLE="false")
    assert out == {"verdict": "PASS", "exit-code": "0"}, out
    assert os.path.isfile(os.path.join(
        d, "evidence[prod]", "index.html"))


def test_invalid_artifact_name_refused_only_when_uploading():
    d = _tmp()
    _write(d, "note.txt", "hello\n")
    claim = _claim(d, "claim.json", [
        {"type": "file", "path": "note.txt", "contains": "hello"}])
    for name in ("", "a/b", "a:b", "a*b", "a\nb", ".."):
        _, out, summary = _run_verify(
            d, CLAIM=claim, BUNDLE_DIR=os.path.join(d, "b"),
            ARTIFACT_NAME=name)
        assert out == {"verdict": "FAIL", "exit-code": "2"}, (name, out)
        assert "artifact-name" in summary, (name, summary)
    _, out, _ = _run_verify(d, CLAIM=claim,
                            BUNDLE_DIR=os.path.join(d, "b2"),
                            ARTIFACT_NAME="a/b",
                            UPLOAD_BUNDLE="FALSE")
    assert out == {"verdict": "PASS", "exit-code": "0"}, out


# ------------------------------------------------------ input attacks --

def test_newline_claim_path_and_forged_workflow_commands():
    d = _tmp()
    _write(d, "note.txt", "hello\n")
    name = "a\nb.claim.json"
    _claim(d, name, [
        {"type": "file", "path": "note.txt", "contains": "hello"}])
    _, out, _ = _run_verify(d, CLAIM=name,
                            BUNDLE_DIR=os.path.join(d, "b"))
    assert out == {"verdict": "PASS", "exit-code": "0"}, out
    # A missing claim whose name tries to forge workflow commands
    # must reach the log/summary escaped, never at a line start.
    forged = "nope\n::error::forged\n::add-mask::x.claim.json"
    proc, out, summary = _run_verify(
        d, CLAIM=forged, BUNDLE_DIR=os.path.join(d, "b2"))
    assert out == {"verdict": "FAIL", "exit-code": "2"}, out
    blob = proc.stdout + proc.stderr + summary
    assert "\n::error::forged" not in blob
    assert "\n::add-mask::" not in blob


def test_garbage_numeric_and_boolean_inputs_are_exit2():
    d = _tmp()
    _write(d, "note.txt", "hello\n")
    claim = _claim(d, "claim.json", [
        {"type": "file", "path": "note.txt", "contains": "hello"}])
    for env in ({"MAX_AGE": "abc"}, {"MAX_AGE": "-5"},
                {"MAX_AGE": "nan"}, {"JOBS": "0"}, {"JOBS": "65"},
                {"JOBS": "2.5"}, {"NO_COMMANDS": " true"},
                {"NO_COMMANDS": "yes"}):
        _, out, _ = _run_verify(
            d, CLAIM=claim, BUNDLE_DIR=os.path.join(d, "b"), **env)
        assert out == {"verdict": "FAIL", "exit-code": "2"}, (env, out)


# ---------------------------------------------------------------- docs --

def test_docs_recipes_gate_on_nonzero_and_guard_sarif():
    docs = _docs()
    gh = docs.split("## GitHub Actions", 1)[1].split("## Plain CI", 1)[0]
    # continue-on-error gate: empty output (setup failure) and
    # exit 2 must fail too, not just FAIL verdicts.
    assert "steps.proof.outputs.exit-code != '0'" in gh
    assert "if: steps.proof.outputs.exit-code == '1'" not in gh
    # SARIF upload only when a report was actually written.
    assert ("steps.proof.outputs.exit-code == '0' || "
            "steps.proof.outputs.exit-code == '1'") in gh
    assert "exit-code != '2'" not in docs
    assert "hashFiles('reports/showproof.sarif') != ''" in docs
    # Least privilege + timeout in the headline example, and the
    # fork-PR limits are stated where the recipe lives.
    assert "permissions:\n      contents: read" in gh
    assert "timeout-minutes:" in gh
    assert "pull_request_target" in gh
    assert "`url` checks still fetch" in gh
    assert "matrix leg" in gh
    assert "defaults.run.working-directory" in gh
    # OWNER placeholder pre-launch, public repo in the export.
    assert ("chipming678/showproof-public" in gh
            or "chipming678/showproof-public" in gh)


if __name__ == "__main__":
    failures = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print(f"PASS {name}")
            except Exception as exc:  # noqa: BLE001
                failures += 1
                print(f"FAIL {name}: {exc!r}")
    total = sum(1 for n in globals() if n.startswith("test_"))
    print(f"\n{total - failures}/{total} passed")
    raise SystemExit(1 if failures else 0)
