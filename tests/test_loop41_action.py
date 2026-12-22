"""Loop cycle-41 tests: GitHub Action + CI workflows, audit round 2.

Round 1 gave the action env-passed inputs, least-privilege
permissions, and a SARIF recipe. Round 2 found the gaps a consumer
actually hits: the action could not pass --no-commands (so CI
verifying untrusted fork-PR claims had no safe mode), --jobs, or
custom --sarif/--junit paths; a missing/invalid claim (exit 2)
produced no bundle, no reports, and a silent job summary; a claim
or bundle path starting with "-" was parsed as a flag; a missing
showproof binary leaked exit 127 through an output documented as
0/1/2; the install step fell back to installing whatever
"showproof" resolves to on PyPI; CI's false-claim smoke accepted
any nonzero exit; and the release workflow could not be re-run
(PyPI duplicate-file rejection, gh release create on an existing
release) and only discovered a missing CHANGELOG section after
publishing.

Static assertions + simulated verify-step runs (same extraction
trick as test_loop2_ci.py). No network, no GitHub.

Plain-assert test_* functions; run with pytest or directly:
    python3 tests/test_loop41_action.py
"""
import json
import os
import re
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


def _ci():
    return _read(os.path.join(".github", "workflows", "ci.yml"))


def _release():
    return _read(os.path.join(".github", "workflows", "release.yml"))


def _section_keys(text, header):
    """Top-level mapping keys under a 0-indent `header:` (inputs:)."""
    lines = text.splitlines()
    start = next(i for i, ln in enumerate(lines) if ln == header + ":")
    keys = []
    for ln in lines[start + 1:]:
        if ln and not ln.startswith(" "):
            break
        m = re.match(r"^  ([\w-]+):$", ln)
        if m:
            keys.append(m.group(1))
    return keys


def _run_blocks(text):
    """Every run: script (block or single-line) in a workflow file."""
    lines = text.splitlines()
    blocks, i = [], 0
    while i < len(lines):
        m = re.match(r"^(\s*)run:\s*(.*)$", lines[i])
        if not m:
            i += 1
            continue
        indent, rest = len(m.group(1)), m.group(2).strip()
        if rest and rest != "|":
            blocks.append(rest)
            i += 1
            continue
        block, i = [], i + 1
        while i < len(lines):
            ln = lines[i]
            if ln.strip() and len(ln) - len(ln.lstrip()) <= indent:
                break
            block.append(ln)
            i += 1
        blocks.append("\n".join(block))
    return blocks


# ------------------------------------------------------- action surface --

def test_action_inputs_outputs_and_docs_agree():
    action = _action()
    inputs = _section_keys(action, "inputs")
    assert inputs == [
        "claim", "claims-dir", "bundle-dir", "max-age-seconds",
        "min-strength", "prove", "light", "no-commands", "jobs",
        "sarif",
        "junit",
        "python-version", "install-ffmpeg", "upload-bundle",
        "pr-comment", "pr-number", "github-token",
        "artifact-name"], inputs
    outputs = _section_keys(action, "outputs")
    assert outputs == ["verdict", "exit-code", "strength",
                       "strength-gate", "mode", "bundle-dir",
                       "sarif", "junit"], outputs
    # Every input reaches the verify step through env:, and the
    # report outputs resolve to the bundle defaults when unset.
    for env_name in ("CLAIM:", "CLAIMS_DIR:", "BUNDLE_DIR:", "MAX_AGE:",
                     "MIN_STRENGTH:", "PROVE:", "LIGHT:",
                     "NO_COMMANDS:",
                     "JOBS:",
                     "SARIF:", "JUNIT:"):
        assert env_name in action, env_name
    assert "inputs.sarif || format('{0}/showproof.sarif'" in action
    assert "inputs.junit || format('{0}/junit.xml'" in action
    # Docs table lists exactly the real inputs; OWNER stays a
    # placeholder until launch.
    docs = _read(os.path.join("docs", "integrations.md"))
    gh_section = docs.split("## GitHub Actions", 1)[1] \
                     .split("## Plain CI", 1)[0]
    documented = re.findall(r"^\| `([\w-]+)` \|", gh_section, re.M)
    assert documented == inputs, (documented, inputs)
    # Pre-launch placeholder or substituted public repo.
    assert ("chipming678/showproof-public" in gh_section
            or "chipming678/showproof-public" in gh_section)
    assert 'no-commands: "true"' in gh_section  # fork-PR recipe
    assert "steps.proof.outputs.sarif" in gh_section  # SARIF recipe


def test_no_expression_interpolated_into_any_shell():
    # ${{ }} spliced into run: is the classic Actions injection
    # hole; values must travel through env:/with:/if: instead.
    for name, text in (("action.yml", _action()), ("ci.yml", _ci()),
                       ("release.yml", _release())):
        for block in _run_blocks(text):
            assert "${{" not in block, (name, block[:200])


def test_action_install_never_falls_back_to_pypi():
    action = _action()
    assert "pip install --quiet showproof" not in action
    assert "ACTION_PATH: ${{ github.action_path }}" in action
    assert 'pip install --quiet "$ACTION_PATH"' in action


def test_action_final_step_distinguishes_tool_error():
    action = _action()
    assert "EXIT_CODE: ${{ steps.check.outputs.exit-code }}" in action
    assert "could not verify the claim (exit 2" in action


# ------------------------------------------------------------ workflows --

def test_pinned_action_versions_consistent():
    refs = {}
    for text in (_action(), _ci(), _release()):
        for ref in re.findall(r"uses:\s*(\S+)", text):
            if ref == "./":
                continue
            name, _, version = ref.partition("@")
            assert version, ref  # never an unpinned action
            assert version not in ("main", "master", "latest"), ref
            refs.setdefault(name, set()).add(version)
    # One version per action everywhere. Upload/download artifact
    # release independently (Dependabot bumped download to v8
    # while upload was still v7), so their majors need not match;
    # what breaks the dist handoff is a download older than the
    # upload that wrote the artifact, never a newer one.
    for name, versions in refs.items():
        assert len(versions) == 1, (name, versions)
    upload = next(iter(refs["actions/upload-artifact"]))
    download = next(iter(refs["actions/download-artifact"]))
    assert re.fullmatch(r"v[0-9]+", upload), upload
    assert re.fullmatch(r"v[0-9]+", download), download
    assert int(download[1:]) >= int(upload[1:]), (upload, download)


def test_every_job_has_a_timeout_and_no_persisted_credentials():
    for name, text in (("ci.yml", _ci()), ("release.yml", _release())):
        jobs = _section_keys(text, "jobs")
        assert text.count("timeout-minutes:") == len(jobs), \
            (name, jobs)
        checkouts = text.count("uses: actions/checkout@")
        assert text.count("persist-credentials: false") == checkouts, \
            name


def test_pip_cache_only_where_pyproject_is_guaranteed():
    # CI checks out pyproject.toml, so caching is safe there. The
    # composite action runs in consumer repos that may have no such
    # file; setup-python cache would hard-fail. The release path
    # deliberately downloads fresh: a poisoned pip-cache entry must
    # not get a say in the published artifacts (see release.yml).
    assert "cache: pip" in _ci()
    assert "cache-dependency-path: pyproject.toml" in _ci()
    assert "cache:" not in _release()
    assert "cache:" not in _action()


def test_python_versions_agree_everywhere():
    pyproject = _read("pyproject.toml")
    floor = re.search(r'requires-python = ">=(\d+\.\d+)"', pyproject)
    classifiers = set(re.findall(
        r"Programming Language :: Python :: (\d+\.\d+)", pyproject))
    # Lean CI: one fromJSON(...) ternary, manual-dispatch branch
    # first (full 3 OS x 3.10-3.14), lean push/PR branch second
    # (ubuntu x [3.10 floor, 3.13]). Agreement is judged on the
    # full matrix; the lean branch must stay inside it.
    ci = _ci()
    assert "github.event_name == 'workflow_dispatch'" in ci
    branches = [json.loads(m) for m in re.findall(
        r"'(\{\"os\":[^']+\})'", ci)]
    assert len(branches) == 2, branches
    full, lean = branches
    assert ci.index('"3.14"') < ci.index("||")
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
    matrix = set(full["python"])
    assert set(lean["python"]) <= matrix
    assert matrix == classifiers  # also guarded in loop14
    assert floor and floor.group(1) == min(
        matrix, key=lambda v: tuple(map(int, v.split("."))))
    # Every pinned python-version (action default, CI smoke/package,
    # release) is a version the matrix actually tests.
    pinned = set(re.findall(r'python-version: "(\d+\.\d+)"',
                            _ci() + _release()))
    pinned |= set(re.findall(
        r'python-version:\n(?:.*\n)*?\s+default: "(\d+\.\d+)"',
        _action()))
    assert pinned and pinned <= matrix, (pinned, matrix)


def test_ci_smoke_and_action_job_assert_exact_codes():
    ci = _ci()
    # False claim must FAIL with exit 1, not merely exit nonzero
    # (exit 2 would mean the smoke fixture itself is broken).
    assert 'if [ "$code" -ne 1 ]' in ci
    # Action job covers pass (spaces/unicode paths), fail, missing
    # claim (exit 2), and claims-dir + no-commands + jobs.
    assert "action smoke/üñï/claim.json" in ci
    assert "steps.missing.outputs.exit-code" in ci
    assert 'no-commands: "true"' in ci
    assert "claims-dir: action-smoke/claims" in ci


def test_release_guards_and_rerun_idempotence():
    release = _release()
    # Tag/version + CHANGELOG section guards run in the build job,
    # before anything is published.
    assert release.index("CHANGELOG has a section") < \
        release.index("publish-pypi:")
    assert 'index($0, "## [" ver "]") == 1 {found=1}' in release
    # Re-running after a partial failure must be able to finish:
    # PyPI skips files it already has, the GitHub release is
    # refreshed instead of re-created.
    assert "skip-existing: true" in release
    assert 'gh release view "$GITHUB_REF_NAME"' in release
    assert "--clobber" in release
    # Least privilege per job (top-level read is in loop14).
    assert "environment: pypi" in release
    assert release.count("id-token: write") == 1
    assert release.count("contents: write") == 1


def test_precommit_manifest_shape():
    manifest = _read(".pre-commit-hooks.yaml")
    ids = re.findall(r"^- id: (\S+)$", manifest, re.M)
    assert ids == ["showproof-check", "showproof-lint"], ids
    assert manifest.count("language: python") == 2
    # YAML claims need no extra dependency: claim loading uses the
    # built-in subset parser, never PyYAML.
    assert "additional_dependencies" not in manifest
    assert ("chipming678/showproof-public" in manifest
            or "chipming678/showproof-public" in manifest)
    # Both hooks are serial: check writes bundles/history, and
    # parallel lint filename batches would interleave output --
    # with --json, one batch per claim concatenates into invalid
    # JSON even though each invocation saw a single claim.
    check_block, lint_block = manifest.split("- id: showproof-lint")
    assert "require_serial: true" in check_block
    assert "require_serial: true" in lint_block


# ------------------------------------------------- simulated verify step --

def _verify_script():
    lines = _action().splitlines()
    start = next(i for i, ln in enumerate(lines) if "id: check" in ln)
    run_at = next(i for i in range(start, len(lines))
                  if lines[i].strip() == "run: |")
    script = []
    for ln in lines[run_at + 1:]:
        if ln.strip() and not ln.startswith("        "):
            break
        script.append(ln[8:] if ln.startswith("        ") else ln)
    return "\n".join(script)


def _tmp():
    return tempfile.mkdtemp(prefix="showproof-loop41-")


def _write(directory, name, data):
    path = os.path.join(directory, name)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(data)
    return path


def _claim(directory, name, checks):
    return _write(directory, name,
                  json.dumps({"task": "t", "checks": checks}))


def _run_step(directory, with_shim=True, **env):
    shim = os.path.join(directory, "bin")
    os.makedirs(shim, exist_ok=True)
    if with_shim:
        _write(shim, "showproof",
               f'#!/bin/sh\nexec "{sys.executable}" -m showproof "$@"\n')
        os.chmod(os.path.join(shim, "showproof"), 0o755)
    output = os.path.join(directory, "github-output.txt")
    summary = os.path.join(directory, "github-summary.md")
    open(output, "w").close()
    open(summary, "w").close()
    # Step-mechanics tests run the plain-check route
    # explicitly; prove/gate-80 defaults are pinned separately.
    full_env = dict(
        os.environ,
        PATH=shim + os.pathsep + "/usr/bin" + os.pathsep + "/bin",
        PYTHONPATH=os.path.join(ROOT, "src"),
        GITHUB_OUTPUT=output, GITHUB_STEP_SUMMARY=summary,
        CLAIM="", CLAIMS_DIR="", BUNDLE_DIR="", MAX_AGE="",
        MIN_STRENGTH="", PROVE="false", LIGHT="false",
        NO_COMMANDS="", JOBS="", SARIF="", JUNIT="")
    full_env.update(env)
    proc = subprocess.run(["/bin/bash", "-c", _verify_script()],
                          env=full_env, cwd=directory,
                          capture_output=True, text=True)
    outputs = dict(ln.split("=", 1) for ln in
                   open(output).read().splitlines() if "=" in ln)
    with open(summary, encoding="utf-8") as fh:
        summary_text = fh.read()
    return proc, outputs, summary_text


def test_step_pass_spaces_unicode_and_default_reports():
    d = _tmp()
    sub = os.path.join(d, "sp ace", "üñï")
    _write(sub, "note.txt", "hello proof\n")
    claim = _claim(sub, "claim.json", [
        {"type": "file", "path": "note.txt", "contains": "hello"}])
    bundle = os.path.join(d, "bundle ü")
    proc, out, summary = _run_step(d, CLAIM=claim, BUNDLE_DIR=bundle,
                                   JOBS="2")
    assert proc.returncode == 0, proc.stderr
    assert out == {"verdict": "PASS", "exit-code": "0",
                   "strength": "15"}, out
    for name in ("index.html", "junit.xml", "showproof.sarif"):
        assert os.path.isfile(os.path.join(bundle, name)), name
    sarif = json.load(open(os.path.join(bundle, "showproof.sarif")))
    assert sarif["runs"][0]["results"] == []  # PASS clears alerts
    assert "PASS" in summary


def test_step_fail_and_custom_report_paths():
    d = _tmp()
    claim = _claim(d, "false.claim.json", [
        {"type": "file", "path": "nope.txt"}])
    sarif = os.path.join(d, "reports dir", "out.sarif")
    junit = os.path.join(d, "reports dir", "out.xml")
    proc, out, summary = _run_step(
        d, CLAIM=claim, BUNDLE_DIR=os.path.join(d, "b"),
        SARIF=sarif, JUNIT=junit)
    assert out == {"verdict": "FAIL", "exit-code": "1",
                   "strength": "9"}, out
    assert os.path.isfile(sarif) and os.path.isfile(junit)
    results = json.load(open(sarif))["runs"][0]["results"]
    assert results and results[0]["level"] == "error"
    assert "FAIL" in summary


def test_step_missing_claim_exit2_still_writes_summary():
    d = _tmp()
    bundle = os.path.join(d, "b-missing")
    proc, out, summary = _run_step(
        d, CLAIM=os.path.join(d, "no-such.claim.json"),
        BUNDLE_DIR=bundle)
    assert proc.returncode == 0, proc.stderr  # upload step must run
    assert out == {"verdict": "FAIL", "exit-code": "2"}, out
    # No bundle/reports exist for a missing claim; the summary must
    # say so instead of staying silent.
    assert not os.path.exists(bundle)
    assert "ERROR" in summary and "exit 2" in summary, summary


def test_step_no_commands_blocks_and_bad_value_is_exit2():
    d = _tmp()
    claim = _claim(d, "cmd.claim.json", [
        {"type": "command", "command": "echo hi",
         "stdout_contains": "hi"}])
    for value in ("true", "TRUE"):
        _, out, _ = _run_step(
            d, CLAIM=claim, BUNDLE_DIR=os.path.join(d, "b-" + value),
            NO_COMMANDS=value)
        assert out == {"verdict": "FAIL", "exit-code": "1",
                       "strength": "15"}, (value, out)
    # A typo must not silently mean "commands allowed".
    _, out, summary = _run_step(
        d, CLAIM=claim, BUNDLE_DIR=os.path.join(d, "b-yes"),
        NO_COMMANDS="yes")
    assert out == {"verdict": "FAIL", "exit-code": "2"}, out
    assert "no-commands" in summary
    # claims-dir mode honours it too.
    claims = os.path.join(d, "claims")
    _claim(claims, "cmd.claim.json", [
        {"type": "command", "command": "echo hi",
         "stdout_contains": "hi"}])
    _, out, _ = _run_step(d, CLAIMS_DIR=claims,
                          BUNDLE_DIR=os.path.join(d, "b-dir"),
                          NO_COMMANDS="true", JOBS="2")
    # claims-dir judges in full at the default gate 80.
    assert out == {"verdict": "FAIL", "exit-code": "1",
                   "strength": "15", "strength-gate": "FAIL"}, out


def test_step_dash_prefixed_claim_and_bundle_paths():
    d = _tmp()
    _write(d, "note.txt", "hello\n")
    _claim(d, "-dash.claim.json", [
        {"type": "file", "path": "note.txt", "contains": "hello"}])
    proc, out, _ = _run_step(d, CLAIM="-dash.claim.json",
                             BUNDLE_DIR="-dashbundle")
    assert out == {"verdict": "PASS", "exit-code": "0",
                   "strength": "15"}, (out, proc.stdout)
    assert os.path.isfile(os.path.join(d, "-dashbundle", "index.html"))


def test_step_bad_jobs_and_missing_binary_normalise_to_exit2():
    d = _tmp()
    claim = _claim(d, "claim.json", [{"type": "file", "path": "x"}])
    _, out, summary = _run_step(d, CLAIM=claim,
                                BUNDLE_DIR=os.path.join(d, "b"),
                                JOBS="abc")
    assert out == {"verdict": "FAIL", "exit-code": "2"}, out
    assert "ERROR" in summary
    if shutil.which("showproof", path="/usr/bin:/bin"):
        return  # cannot simulate a missing binary on this machine
    d2 = _tmp()  # fresh dir: d already has a showproof shim in bin/
    proc, out, summary = _run_step(d2, with_shim=False, CLAIM=claim,
                                   BUNDLE_DIR=os.path.join(d2, "b2"))
    # bash reports 127 for a missing command; the output contract
    # is 0/1/2 only.
    assert out == {"verdict": "FAIL", "exit-code": "2"}, out
    assert "ERROR" in summary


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
