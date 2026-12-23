"""Loop cycle-89 tests: CI / GitHub Action / pre-commit round 4.

Rounds 1-3 (loop2/41/45/70/75) env-passed the action inputs,
guarded the bundle upload, and allowlisted pre-commit args.
Round 4 attacked what was left:

- summary-budget interplay: with $GITHUB_STEP_SUMMARY already at
  the 950KB budget, a FAIL verdict appended a false
  "No verdict was produced" ERROR note (the engine had written
  nothing because the summary was full, which the step read as
  "no verdict"), pushing the file further past GitHub's 1MB
  limit; note_error appended with no budget check at all, and
  write_github_summary dropped the table silently.
- artifact-name validation missed "?", which upload-artifact
  rejects -- the exact post-PASS job failure round 3 claimed to
  pre-empt.
- bundle-dir "." / "./" / "ev/.." / a symlink to the workspace
  root uploaded the whole workspace, hidden files included
  (.git/config can carry the checkout token), and a committed
  symlink component redirected the bundle write + upload
  outside the workspace. Docs said "never the workspace root"
  but nothing enforced it.
- pre-commit: consumer `args: [--lint]` on the check hook
  downgraded it to lint, exiting 0 without a verdict on a
  strong-but-failing claim. The lint hook now has its own
  entry point; --lint in args is a named config error.
- verify-dir with a broken claim exits 2 but DOES write an
  aggregate bundle/summary; action/docs claimed exit 2 writes
  no bundle. The upload guard (0/1 only) stands; the words now
  match the behaviour.
- CI smoke never proved verify-dir rejects anything; the
  release workflow had no concurrency group, so same-tag runs
  could race publish/upload.

Static YAML/shell checks + simulated step runs. No network.
"""
import json
import os
import re
import subprocess
import sys

import pytest

ROOT = os.path.join(os.path.dirname(__file__), "..")
sys.path.insert(0, os.path.join(ROOT, "src"))

from showproof.precommit import main as precommit_main  # noqa: E402
from showproof.precommit import main_lint as precommit_lint  # noqa: E402
from showproof.report import write_github_summary  # noqa: E402

PASS_CHECKS = [{"type": "file", "path": "note.txt",
                "contains": "hello"}]
FAIL_CHECKS = [{"type": "file", "path": "nope.txt"}]
# Strong on paper (lint-clean), false in fact.
STRONG_FAIL = {
    "task": "t",
    "claim": "the shipped files, tests, image and video all match",
    "max_age_seconds": 3600, "checks": [
        {"type": "file", "path": "nope.txt",
         "contains": "a very specific long needle string here",
         "min_bytes": 100},
        {"type": "command",
         "command": "python3 -m pytest tests/test_x.py -q",
         "stdout_contains": "42 passed in",
         "min_tests_passed": 42, "max_tests_skipped": 0},
        {"type": "image", "path": "x.png",
         "min_width": 800, "min_height": 600},
        {"type": "video", "path": "v.mp4", "min_duration": 5,
         "width": 720, "height": 1280, "not_static": True},
        {"type": "audio", "path": "v.mp4", "min_duration": 5,
         "min_lufs": -16, "max_lufs": -12},
        # Independent anchor: without a pin the own-checks cap
        # holds this at 79 and lint (rightly) exits 1.
        {"type": "git", "path": ".", "clean": True,
         "branch": "main",
         "contains_commit": "abc1234def5678"}]}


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


def _run_verify(directory, prefill=0, summary_path=None, **env):
    shim = directory / "bin"
    shim.mkdir(exist_ok=True)
    (shim / "showproof").write_text(
        f'#!/bin/sh\nexec "{sys.executable}" -m showproof "$@"\n',
        encoding="utf-8")
    os.chmod(shim / "showproof", 0o755)
    # setup-python guarantees `python` on a real runner; the
    # bundle-dir resolution check uses it.
    link = shim / "python"
    if not link.exists():
        os.symlink(sys.executable, link)
    output = directory / "github-output.txt"
    summary = summary_path or directory / "github-summary.md"
    output.write_text("", encoding="utf-8")
    summary.write_text("x" * prefill, encoding="utf-8")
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
    outputs = dict(ln.split("=", 1) for ln in
                   output.read_text(encoding="utf-8").splitlines()
                   if "=" in ln)
    # strength/strength-gate outputs (loop193) are asserted
    # there; this round's exact dicts pin verdict/exit-code.
    outputs.pop("strength", None)
    outputs.pop("strength-gate", None)
    return proc, outputs, summary.read_text(encoding="utf-8")


# ------------------------------------------------- summary budget --

def test_full_summary_fail_gets_no_false_no_verdict_note(tmp_path):
    _workspace(tmp_path, FAIL_CHECKS)
    proc, out, summary = _run_verify(
        tmp_path, prefill=960_000, CLAIM="claim.json")
    assert out == {"verdict": "FAIL", "exit-code": "1"}, out
    # Nothing appended: no false ERROR note, no growth past 1MB.
    assert len(summary) == 960_000
    assert "No verdict was produced" not in summary
    assert "job summary was already full" in proc.stdout
    assert "verdict table not appended" in proc.stderr


def test_full_summary_pass_and_exit2_warn_instead_of_appending(
        tmp_path):
    _workspace(tmp_path, PASS_CHECKS)
    proc, out, summary = _run_verify(
        tmp_path, prefill=960_000, CLAIM="claim.json")
    assert out == {"verdict": "PASS", "exit-code": "0"}, out
    assert len(summary) == 960_000
    assert "verdict table not appended" in proc.stderr
    # Missing claim (exit 2) with a full summary: warn, don't append.
    proc, out, summary = _run_verify(
        tmp_path, prefill=960_000, CLAIM="missing.json")
    assert out == {"verdict": "FAIL", "exit-code": "2"}, out
    assert len(summary) == 960_000
    assert "job summary was already full" in proc.stdout
    # note_error path (bad input, before verification) likewise.
    proc, out, summary = _run_verify(
        tmp_path, prefill=960_000, CLAIM="claim.json",
        ARTIFACT_NAME="a?b")
    assert out == {"verdict": "FAIL", "exit-code": "2"}, out
    assert len(summary) == 960_000
    assert "::error::" in proc.stdout


def test_write_github_summary_full_warns_not_silent(
        tmp_path, monkeypatch, capsys):
    target = tmp_path / "summary.md"
    target.write_bytes(b"x" * 960_000)
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(target))
    assert write_github_summary({"task": "t"}, []) == ""
    assert target.stat().st_size == 960_000
    assert "not appended" in capsys.readouterr().err


# ------------------------------------------- artifact / bundle dir --

def test_artifact_name_question_mark_refused_only_when_uploading(
        tmp_path):
    _workspace(tmp_path)
    _, out, summary = _run_verify(
        tmp_path, CLAIM="claim.json", ARTIFACT_NAME="a?b")
    assert out == {"verdict": "FAIL", "exit-code": "2"}, out
    assert "artifact-name" in summary
    _, out, _ = _run_verify(
        tmp_path, CLAIM="claim.json", ARTIFACT_NAME="a?b",
        UPLOAD_BUNDLE="false")
    assert out == {"verdict": "PASS", "exit-code": "0"}, out


def test_bundle_dir_workspace_root_refused_when_uploading(tmp_path):
    _workspace(tmp_path)
    (tmp_path / "ev").mkdir()
    os.symlink(".", tmp_path / "root-link")
    for bundle in (".", "./", "ev/..", "root-link", str(tmp_path)):
        _, out, summary = _run_verify(
            tmp_path, CLAIM="claim.json", BUNDLE_DIR=bundle)
        assert out == {"verdict": "FAIL", "exit-code": "2"}, \
            (bundle, out)
        assert "workspace root" in summary, (bundle, summary)
    # With the upload off, writing the bundle into the root is
    # the author's local choice -- but only while no report
    # output sits inside that bundle (loop165 settle: CLI round
    # 5 refuses any non-canonical output inside the bundle
    # pre-check). The default harness summary lives in the
    # workspace root, i.e. inside bundle ".", so that shape is
    # exit 2 naming $GITHUB_STEP_SUMMARY, with no bundle
    # written. On a real runner $GITHUB_STEP_SUMMARY is a
    # runner-temp file outside the workspace, and that shape
    # still works.
    proc, out, _ = _run_verify(
        tmp_path, CLAIM="claim.json", BUNDLE_DIR=".",
        UPLOAD_BUNDLE="false")
    assert out == {"verdict": "FAIL", "exit-code": "2"}, out
    assert "$GITHUB_STEP_SUMMARY" in proc.stderr, proc.stderr
    assert "sit inside it" in proc.stderr, proc.stderr
    assert not (tmp_path / "index.html").exists()
    runner_summary = tmp_path.parent / (
        tmp_path.name + "-runner-summary.md")
    _, out, summary = _run_verify(
        tmp_path, CLAIM="claim.json", BUNDLE_DIR=".",
        UPLOAD_BUNDLE="false", summary_path=runner_summary)
    assert out == {"verdict": "PASS", "exit-code": "0"}, out
    assert (tmp_path / "index.html").is_file()
    assert "PASS" in summary


def test_bundle_dir_symlink_escape_refused_explicit_paths_allowed(
        tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    _workspace(ws)
    outside = tmp_path / "outside"
    outside.mkdir()
    os.symlink(str(outside), ws / "escape")
    os.symlink("real-ev", ws / "inside-link")
    (ws / "real-ev").mkdir()
    # Committed symlink redirecting a relative bundle-dir out of
    # the workspace: refused, nothing written outside.
    _, out, summary = _run_verify(
        ws, CLAIM="claim.json", BUNDLE_DIR="escape")
    assert out == {"verdict": "FAIL", "exit-code": "2"}, out
    assert "outside the workspace" in summary
    assert list(outside.iterdir()) == []
    # Symlink to a sibling inside the workspace is fine.
    _, out, _ = _run_verify(
        ws, CLAIM="claim.json", BUNDLE_DIR="inside-link")
    assert out == {"verdict": "PASS", "exit-code": "0"}, out
    # Explicitly stated outside paths are the author's choice.
    _, out, _ = _run_verify(
        ws, CLAIM="claim.json", BUNDLE_DIR="../explicit-ev")
    assert out == {"verdict": "PASS", "exit-code": "0"}, out
    assert (tmp_path / "explicit-ev" / "index.html").is_file()
    _, out, _ = _run_verify(
        ws, CLAIM="claim.json",
        BUNDLE_DIR=str(tmp_path / "abs-ev"))
    assert out == {"verdict": "PASS", "exit-code": "0"}, out


# ------------------------------------------------------ injection --

def test_input_injection_is_filename_not_code(tmp_path):
    _workspace(tmp_path)
    for name in ("$(touch PWNED).claim.json",
                 "`touch PWNED`.claim.json",
                 'a";touch PWNED;echo ".claim.json',
                 "a'$(touch PWNED)'.claim.json"):
        (tmp_path / name).write_text(
            (tmp_path / "claim.json").read_text(encoding="utf-8"),
            encoding="utf-8")
        _, out, _ = _run_verify(tmp_path, CLAIM=name)
        assert out == {"verdict": "PASS", "exit-code": "0"}, \
            (name, out)
    # Bundle dir with shell metacharacters is a literal directory.
    _, out, _ = _run_verify(
        tmp_path, CLAIM="claim.json",
        BUNDLE_DIR="ev $(touch PWNED) `id`")
    assert out == {"verdict": "PASS", "exit-code": "0"}, out
    assert (tmp_path / "ev $(touch PWNED) `id`" /
            "index.html").is_file()
    # Numeric/boolean inputs carrying shell syntax are exit 2.
    for env in ({"MAX_AGE": "1;touch PWNED"},
                {"JOBS": "$(touch PWNED)"},
                {"NO_COMMANDS": "true;touch PWNED"}):
        _, out, _ = _run_verify(tmp_path, CLAIM="claim.json", **env)
        assert out == {"verdict": "FAIL", "exit-code": "2"}, \
            (env, out)
    assert not (tmp_path / "PWNED").exists()


def test_no_expression_interpolated_into_any_run_block():
    yaml = pytest.importorskip("yaml", reason="PyYAML not installed (optional yaml extra)")
    docs = [yaml.safe_load(_read("action.yml")),
            yaml.safe_load(_read(".github/workflows/ci.yml")),
            yaml.safe_load(_read(".github/workflows/release.yml"))]

    def walk(node):
        if isinstance(node, dict):
            for key, value in node.items():
                if key == "run" and isinstance(value, str):
                    yield value
                yield from walk(value)
        elif isinstance(node, list):
            for item in node:
                yield from walk(item)

    runs = [run for doc in docs for run in walk(doc)]
    assert len(runs) > 20
    for run in runs:
        assert "${{" not in run, run[:120]


# ----------------------------------------------------- verify-dir --

def test_verify_dir_broken_claim_exit2_bundle_is_local_diagnostic(
        tmp_path):
    _workspace(tmp_path)
    claims = tmp_path / "claims"
    claims.mkdir()
    (claims / "a.claim.json").write_text(json.dumps(
        {"task": "a", "checks": [
            {"type": "file", "path": "../note.txt",
             "contains": "hello"}]}), encoding="utf-8")
    (claims / "b.claim.json").write_text("{broken",
                                         encoding="utf-8")
    _, out, summary = _run_verify(tmp_path, CLAIMS_DIR="claims")
    # Exit 2 (broken wins), honest aggregate counts, error row.
    assert out == {"verdict": "FAIL", "exit-code": "2"}, out
    assert "(1/2 checks passed)" in summary
    assert "b.claim.json" in summary
    # The aggregate bundle/reports DO exist locally...
    assert (tmp_path / "b" / "index.html").is_file()
    assert (tmp_path / "b" / "junit.xml").is_file()
    # ...but the upload still runs only on a real verdict, and
    # the docs/action words now say so instead of "no bundle".
    action = _read("action.yml")
    assert ("steps.check.outputs.exit-code == '0' || "
            "steps.check.outputs.exit-code == '1'") in action
    docs = _read("docs/integrations.md")
    assert "no new bundle was written then" not in docs
    assert "aggregate bundle/summary with an error row" in docs


# ------------------------------------------------------ pre-commit --

def test_precommit_lint_arg_cannot_downgrade_check_hook(
        tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "claim.json").write_text(
        json.dumps(STRONG_FAIL), encoding="utf-8")
    # The claim is lint-clean but false: lint passes it, check
    # fails it, and --lint in args must not turn check into lint.
    assert precommit_lint(["claim.json"]) == 0
    assert precommit_main(["claim.json"]) == 1
    capsys.readouterr()
    assert precommit_main(["--lint", "claim.json"]) == 2
    assert precommit_main(["--lin", "claim.json"]) == 2
    assert precommit_lint(["--lint", "claim.json"]) == 2
    err = capsys.readouterr().err
    assert "--lint is unsupported in hook args" in err
    # Separate entry points, in the manifest and in pyproject.
    manifest = _read(".pre-commit-hooks.yaml")
    assert "entry: showproof-precommit\n" in manifest
    assert "entry: showproof-precommit-lint\n" in manifest
    assert "--lint" not in manifest.split("entry:")[1]
    pyproject = _read("pyproject.toml")
    assert ('showproof-precommit-lint = '
            '"showproof.precommit:main_lint"') in pyproject


def test_precommit_manifest_shape_and_claim_pattern():
    yaml = pytest.importorskip("yaml", reason="PyYAML not installed (optional yaml extra)")
    hooks = yaml.safe_load(_read(".pre-commit-hooks.yaml"))
    assert [h["id"] for h in hooks] == ["showproof-check",
                                        "showproof-lint"]
    for hook in hooks:
        assert hook["language"] == "python"
        assert hook["types_or"] == ["file", "symlink"]
        assert hook["stages"] == ["pre-commit", "pre-push",
                                  "manual"]
        # Deliberate: filenames are passed (the gate judges the
        # staged claims) and always_run is the consumer's opt-in
        # for evidence-only commits, documented in integrations.
        assert "pass_filenames" not in hook
        assert "always_run" not in hook
        pattern = re.compile(hook["files"])
        for name in ("claim.json", "claim.yaml", "claim.yml",
                     "x.claim.json", "dir/CLAIM.JSON",
                     "dir/.claim.yaml", "-dash.claim.json",
                     "a b.claim.json"):
            assert pattern.search(name), name
        for name in ("myclaim.json", "proof.json",
                     "claim.json.bak", "claim.toml",
                     "x.claim.json/claim.json.bak",
                     "dirclaim.json"):
            assert not pattern.search(name), name
    assert hooks[0]["require_serial"] is True
    docs = _read("docs/integrations.md")
    assert "always_run: true" in docs
    assert "--lint" in docs and "showproof-precommit-lint" in docs


# -------------------------------------------------------- workflows --

def test_all_workflow_action_manifest_yaml_parses_and_shell_ok(
        tmp_path):
    yaml = pytest.importorskip("yaml", reason="PyYAML not installed (optional yaml extra)")
    parsed = {}
    for rel in ("action.yml", ".pre-commit-hooks.yaml",
                ".github/workflows/ci.yml",
                ".github/workflows/release.yml"):
        parsed[rel] = yaml.safe_load(_read(rel))
        assert parsed[rel], rel
    # Every run: block is syntactically valid in its declared
    # shell (the action's steps all declare shell: bash; workflow
    # steps without one are POSIX one-liners/heredocs even where
    # the runner default differs; the sharded test step declares
    # shell: python, so its block is Python, not bash -- feeding
    # it to bash -n failed CI on a valid workflow).
    def walk(node):
        if isinstance(node, dict):
            run = node.get("run")
            if isinstance(run, str):
                yield node.get("shell"), run
            for value in node.values():
                yield from walk(value)
        elif isinstance(node, list):
            for item in node:
                yield from walk(item)

    runs = [run for doc in parsed.values() for run in walk(doc)]
    assert len(runs) > 20
    for i, (shell, run) in enumerate(runs):
        if shell == "python":
            # GitHub expressions are substituted before the shell
            # runs; stand a plain name in for any so the syntax
            # check judges the Python, not the templating.
            source = re.sub(r"\$\{\{.*?\}\}", "__gha_expr__",
                            run, flags=re.S)
            compile(source, f"run-{i}.py", "exec")
            continue
        assert shell in (None, "bash", "sh"), shell
        script = tmp_path / f"run-{i}.sh"
        script.write_text(run, encoding="utf-8")
        proc = subprocess.run(["/bin/bash", "-n", str(script)],
                              capture_output=True, text=True)
        assert proc.returncode == 0, (run[:200], proc.stderr)
    # Docs recipes: every yaml block parses, every bash block is
    # syntactically valid, every uses: is pinned to something
    # other than a moving branch.
    docs = _read("docs/integrations.md")
    yaml_blocks = re.findall(r"```yaml\n(.*?)```", docs, re.S)
    assert len(yaml_blocks) >= 8
    for block in yaml_blocks:
        yaml.safe_load(block)
    for block in re.findall(r"```bash\n(.*?)```", docs, re.S):
        script = tmp_path / "docs.sh"
        script.write_text(block, encoding="utf-8")
        proc = subprocess.run(["/bin/bash", "-n", str(script)],
                              capture_output=True, text=True)
        assert proc.returncode == 0, (block, proc.stderr)
    for uses in re.findall(r"(?m)^\s*-?\s*uses:\s*(\S+)", docs):
        # Own action @main until a release tag exists; every
        # third-party action must stay version/SHA pinned.
        assert "@" in uses and (uses == "chipming678/showproof-public@main"
            or not uses.endswith(("@main", "@master", "@HEAD"))), uses
    assert "full commit SHA" in docs


def test_workflow_permissions_timeouts_concurrency_matrix():
    yaml = pytest.importorskip("yaml", reason="PyYAML not installed (optional yaml extra)")
    ci = yaml.safe_load(_read(".github/workflows/ci.yml"))
    release = yaml.safe_load(_read(".github/workflows/release.yml"))
    assert ci["permissions"] == {"contents": "read"}
    assert release["permissions"] == {"contents": "read"}
    for workflow in (ci, release):
        for job in workflow["jobs"].values():
            assert job.get("timeout-minutes"), job.get("name")
            # No job widens beyond its stated need.
            perms = job.get("permissions") or {}
            assert set(perms) <= {"contents", "id-token"}, perms
    # Only the PyPI job may mint an OIDC token; only the release
    # job may write contents.
    assert release["jobs"]["publish-pypi"]["permissions"] == {
        "id-token": "write"}
    assert release["jobs"]["github-release"]["permissions"] == {
        "contents": "write"}
    assert "permissions" not in release["jobs"]["build"]
    # Matrix honesty: one leg failing must not cancel the rest.
    strategy = ci["jobs"]["test"]["strategy"]
    assert strategy["fail-fast"] is False
    matrix = strategy["matrix"]
    if isinstance(matrix, str):  # lean push/PR vs full manual JSON
        assert '"python":["3.10","3.13"]' in matrix
        assert ('"python":["3.10","3.11","3.12","3.13","3.14"]'
                in matrix)
    else:
        assert set(matrix["python"]) == {
            "3.10", "3.11", "3.12", "3.13", "3.14"}
    # Concurrency: CI cancels superseded PR runs; release queues
    # same-tag runs instead of racing publish/upload.
    assert ci["concurrency"]["cancel-in-progress"]
    assert release["concurrency"]["cancel-in-progress"] is False
    assert "github.ref" in release["concurrency"]["group"]
    # Every third-party action is pinned to a version tag (SHA
    # pinning is a documented owner decision, not invented here).
    for rel in (".github/workflows/ci.yml",
                ".github/workflows/release.yml", "action.yml"):
        for uses in re.findall(r"uses:\s*(\S+)", _read(rel)):
            if uses == "./":
                continue
            assert re.search(r"@v\d|@release/v\d+$", uses), uses


def test_ci_smoke_proves_verify_dir_rejects_and_lint_binary():
    ci = _read(".github/workflows/ci.yml")
    assert "verify-dir rejects false (exit 1) and broken (exit 2)" in ci
    assert 'false_code" -ne 1' in ci
    assert 'broken_code" -ne 2' in ci
    assert "test -x /tmp/showproof-venv/bin/showproof-precommit-lint" in ci
    assert "pre-commit validate-manifest" in ci


def test_docs_state_round4_limits():
    docs = _read("docs/integrations.md")
    assert "never the workspace root" in docs
    assert "outside the workspace through a committed" in docs
    assert '" * : < > | ? /' in docs
    assert "already filled the job summary" in docs
    assert "never interpolated into the" in docs
