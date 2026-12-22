"""Loop cycle-119 tests: CI / Action / pre-commit round 5.

Round 4 (loop89) refused a bundle-dir at the workspace root and
gave the lint hook its own entry point. Round 5 attacked the new
surfaces since (the `archive` type, `expect_headers`, the
`showproof-mcp --help` / pre-commit `--help` entry behaviour) and
what round 4 left:

- bundle-dir ".git" (or a symlink to it, or inside a submodule's
  .git) passed the root check, so the upload published
  .git/config -- checkout token included -- as the evidence
  bundle. Refused like the root, only while uploading.
- The action's max-age-seconds description listed every
  file-backed type except the new `archive`; CI never ran an
  archive claim through the smoke claim or the composite action,
  so the type had no end-to-end wiring proof.
- `showproof-precommit-lint --json` with several claims
  concatenated one JSON document per claim into invalid JSON
  (the check hook already refused that shape), and `--json=true`
  reached argparse per claim instead of a named config error.
- The documented `always_run: true` recipe never worked:
  pre-commit runs an always_run hook with an EMPTY filename list
  when no claim file is staged, so the hook exited 2 ("no claim
  files given") and never re-judged the claim on an
  evidence-only commit. With no filenames the hook now discovers
  tracked claims from the git index.
- The SARIF upload recipes named only `security-events: write`;
  a permissions block sets unnamed scopes to none, so on a
  private repository the upload also needs `actions: read` and
  `contents: read`.
- The package job only `test -x`'d the entry points: a broken
  import or renamed main in showproof-mcp / showproof-precommit
  / showproof-precommit-lint would ship. CI now runs each
  --help/--version plus negative smokes (bogus MCP arg, hook
  with no claims outside a repo: exit 2, never a hang or a
  vacuous pass), and a false archive claim in the smoke job.

Static YAML checks + simulated step runs. No network.
"""
import json
import os
import re
import subprocess
import sys
import time
import zipfile

import pytest

ROOT = os.path.join(os.path.dirname(__file__), "..")
sys.path.insert(0, os.path.join(ROOT, "src"))

from showproof.claim import parse_claim  # noqa: E402
from showproof.precommit import main as precommit_main  # noqa: E402
from showproof.precommit import main_lint as precommit_lint  # noqa: E402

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
    outputs = dict(ln.split("=", 1) for ln in
                   output.read_text(encoding="utf-8").splitlines()
                   if "=" in ln)
    # strength/strength-gate outputs (loop193) are asserted
    # there; this round's exact dicts pin verdict/exit-code.
    outputs.pop("strength", None)
    outputs.pop("strength-gate", None)
    return proc, outputs, summary.read_text(encoding="utf-8")


# ------------------------------------------------------- bundle .git --

def test_bundle_dir_git_refused_when_uploading(tmp_path):
    _workspace(tmp_path)
    (tmp_path / ".git").mkdir()
    (tmp_path / ".git" / "config").write_text(
        "token-ish", encoding="utf-8")
    (tmp_path / "sub" / ".git").mkdir(parents=True)
    os.symlink(".git", tmp_path / "git-link")
    for bundle in (".git", ".git/evidence", "git-link",
                   "sub/.git", "sub/.git/evidence",
                   str(tmp_path / ".git")):
        _, out, summary = _run_verify(
            tmp_path, CLAIM="claim.json", BUNDLE_DIR=bundle)
        assert out == {"verdict": "FAIL", "exit-code": "2"}, \
            (bundle, out)
        assert ".git directory" in summary, (bundle, summary)
    # Nothing was written into .git on the way to refusing.
    assert sorted(os.listdir(tmp_path / ".git")) == ["config"]
    # Lookalikes are not .git and stay allowed.
    for bundle in (".github-evidence", ".gitignore-evidence",
                   "ev/.gitkeep-dir"):
        _, out, _ = _run_verify(
            tmp_path, CLAIM="claim.json", BUNDLE_DIR=bundle)
        assert out == {"verdict": "PASS", "exit-code": "0"}, \
            (bundle, out)
    # With the upload off it is the author's local choice again.
    _, out, _ = _run_verify(
        tmp_path, CLAIM="claim.json", BUNDLE_DIR=".git/evidence",
        UPLOAD_BUNDLE="false")
    assert out == {"verdict": "PASS", "exit-code": "0"}, out
    assert (tmp_path / ".git" / "evidence" / "index.html").is_file()


# ------------------------------------------- archive through action --

def test_action_max_age_covers_archive_and_stale_archive_fails(
        tmp_path):
    action = _read("action.yml")
    # The input description names every file-backed type,
    # archive included (it was missing when the type landed).
    desc = action.split("max-age-seconds:")[1].split("no-commands:")[0]
    for ctype in ("file", "image", "screenshot", "video",
                  "video-score", "diff", "audio", "document",
                  "data", "text", "json", "archive"):
        assert ctype in desc, ctype
    # End to end through the verify step: fresh archive PASSes
    # under a freshness ceiling, the same archive backdated
    # FAILs as stale (exit 1, a verdict, not a tool error).
    with zipfile.ZipFile(tmp_path / "pkg.zip", "w") as zf:
        zf.writestr("note.txt", "hello")
    _workspace(tmp_path, [
        {"type": "archive", "path": "pkg.zip", "format": "zip",
         "contains": ["note.txt"]}])
    _, out, _ = _run_verify(
        tmp_path, CLAIM="claim.json", MAX_AGE="86400")
    assert out == {"verdict": "PASS", "exit-code": "0"}, out
    old = time.time() - 7200
    os.utime(tmp_path / "pkg.zip", (old, old))
    _, out, _ = _run_verify(
        tmp_path, CLAIM="claim.json", MAX_AGE="60")
    assert out == {"verdict": "FAIL", "exit-code": "1"}, out


def test_ci_smoke_and_action_run_archive_claims():
    ci = _read(".github/workflows/ci.yml")
    # Smoke claim proves a true archive; the negative step proves
    # a false one is exit 1, not a pass or a crash.
    assert '"type": "archive", "path": "pkg.zip"' in ci
    assert "false archive claim correctly rejected (exit 1)" in ci
    # The composite-action job's passing claim carries an archive
    # check under a max-age ceiling.
    assert ci.count('"type": "archive"') >= 2
    assert 'max-age-seconds: "86400"' in ci


def test_docs_archive_expect_headers_recipe_parses():
    docs = _read("docs/integrations.md")
    assert "expect_headers" in docs
    blocks = re.findall(r"```json\n(.*?)```", docs, re.S)
    recipe = next(b for b in blocks if "expect_headers" in b)
    claim = parse_claim(json.loads(recipe))
    types = [c["type"] for c in claim.checks]
    # Release recipe (dec19): archive + url headers, backed by
    # the test command, version file, and git state.
    assert types == ["archive", "url", "command",
                     "file", "git"], types
    url = claim.checks[1]
    assert url["expect_headers"] == {"x-app-version": "1.2.3"}
    assert url["not_expect_headers"] == ["x-debug"]
    # The recipe keeps the fork-PR safe-mode warning attached.
    tail = docs.split("expect_headers", 1)[1]
    assert "no-commands" in tail.split("## Plain CI")[0]


# ------------------------------------------------------ pre-commit --

def _claim_file(directory, name, checks=PASS_CHECKS):
    (directory / "note.txt").write_text("hello", encoding="utf-8")
    (directory / name).write_text(
        json.dumps({"task": "t", "checks": checks}),
        encoding="utf-8")


def test_precommit_lint_json_many_claims_is_config_error(
        tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    _claim_file(tmp_path, "a.claim.json")
    _claim_file(tmp_path, "b.claim.json")
    # Two JSON documents concatenated are not JSON: named error
    # before anything runs, like the check hook's --json guard.
    assert precommit_lint(
        ["--json", "a.claim.json", "b.claim.json"]) == 2
    err = capsys.readouterr()
    assert "--json writes one report" in err.err
    assert err.out == ""
    # One claim (or the same claim twice, deduped) still works
    # and stdout is exactly one JSON document.
    assert precommit_lint(
        ["--json", "a.claim.json", "a.claim.json"]) in (0, 1)
    json.loads(capsys.readouterr().out)
    # A value on the boolean flag is a named error, not an
    # argparse dump per claim.
    assert precommit_lint(["--json=true", "a.claim.json"]) == 2
    assert "--json takes no value" in capsys.readouterr().err


def _git(directory, *args):
    subprocess.run(
        ["git", "-C", str(directory), "-c", "user.email=t@t",
         "-c", "user.name=t", *args],
        check=True, capture_output=True, text=True)


def test_precommit_always_run_discovers_tracked_claims(
        tmp_path, monkeypatch, capsys):
    if subprocess.run(["git", "--version"],
                      capture_output=True).returncode != 0:
        pytest.skip("git not installed")
    monkeypatch.chdir(tmp_path)
    _git(tmp_path, "init", "-q")
    _claim_file(tmp_path, "claim.json")
    _git(tmp_path, "add", "claim.json", "note.txt")
    _git(tmp_path, "commit", "-qm", "proof")
    # Evidence-only change: pre-commit passes NO filenames to an
    # always_run hook. The tracked claim is discovered and judged.
    assert precommit_main([]) == 0
    capsys.readouterr()
    (tmp_path / "note.txt").write_text("changed", encoding="utf-8")
    assert precommit_main([]) == 1
    capsys.readouterr()
    # Lint discovers the same way (runs nothing, warns only).
    assert precommit_lint([]) in (0, 1)
    capsys.readouterr()
    # Consumer args still validate before discovered claims run:
    # --lint cannot downgrade, --json with the discovered claim
    # is one report and fine.
    assert precommit_main(["--lint"]) == 2
    assert "--lint is unsupported" in capsys.readouterr().err
    # A claim deleted from the index is not discovered (nothing
    # to check), and with no tracked claims left the hook is the
    # old named exit 2, never a vacuous pass.
    _git(tmp_path, "rm", "-q", "--cached", "claim.json")
    assert precommit_main([]) == 2
    assert "no claim files given" in capsys.readouterr().err


def test_precommit_no_claims_outside_repo_still_exit2(
        non_repo_dir, monkeypatch, capsys):
    # non_repo_dir, not tmp_path (loop242): with TMPDIR inside
    # a repo, tmp_path is inside one too. This passed anyway
    # only because discovery's git ls-files is cwd-relative
    # and a fresh basetemp subdir has nothing tracked under
    # it; the outside-repo case should be outside by
    # construction, not by that accident.
    monkeypatch.chdir(non_repo_dir)
    _claim_file(non_repo_dir, "claim.json")  # untracked, no repo
    assert precommit_main([]) == 2
    assert precommit_lint(["--json"]) == 2
    assert "no claim files given" in capsys.readouterr().err
    # Help/version still answer with no claim files.
    assert precommit_main(["--help"]) == 0
    assert "git index" in capsys.readouterr().out


# ------------------------------------------- workflows / recipes --

def test_sarif_recipes_carry_private_repo_permissions():
    docs = _read("docs/integrations.md")
    # Every upload-sarif recipe: the permissions it needs are
    # stated, including the private-repo pair a permissions
    # block would otherwise zero out.
    assert docs.count("upload-sarif") >= 2
    assert docs.count("actions: read") >= 2
    recipe = docs.split("Surface FAILs in the Security tab")[1]
    perms = recipe.split("```yaml")[1].split("steps:")[0]
    for scope in ("actions: read", "contents: read",
                  "security-events: write"):
        assert scope in perms, scope


def test_ci_package_job_runs_every_entry_point():
    ci = _read(".github/workflows/ci.yml")
    for entry in ("showproof-mcp", "showproof-precommit",
                  "showproof-precommit-lint"):
        assert entry in ci
    # Run, not just test -x; negative smokes pin exit 2.
    assert "$entry --help" in ci
    assert "$entry --version" in ci
    assert "showproof-mcp --bogus" in ci
    assert 'test "$mcp_code" -eq 2' in ci
    assert 'test "$hook_code" -eq 2' in ci
    assert 'test "$lint_code" -eq 2' in ci
    assert "completions bash | grep -q showproof-precommit-lint" in ci
    # Entry points in pyproject match what CI runs.
    pyproject = _read("pyproject.toml")
    for entry in ("showproof", "showproof-mcp",
                  "showproof-precommit", "showproof-precommit-lint"):
        assert re.search(rf"(?m)^{entry} = ", pyproject), entry


def test_workflow_permissions_stay_minimal():
    yaml = pytest.importorskip("yaml", reason="PyYAML not installed (optional yaml extra)")
    ci = yaml.safe_load(_read(".github/workflows/ci.yml"))
    release = yaml.safe_load(_read(".github/workflows/release.yml"))
    assert ci["permissions"] == {"contents": "read"}
    assert release["permissions"] == {"contents": "read"}
    for workflow in (ci, release):
        for job in workflow["jobs"].values():
            assert job.get("timeout-minutes"), job.get("name")
            perms = job.get("permissions") or {}
            assert set(perms) <= {"contents", "id-token"}, perms
    assert release["jobs"]["publish-pypi"]["permissions"] == {
        "id-token": "write"}
    assert release["jobs"]["github-release"]["permissions"] == {
        "contents": "write"}
    # Docs recipes never widen beyond the SARIF need.
    docs = _read("docs/integrations.md")
    for block in re.findall(r"```yaml\n(.*?)```", docs, re.S):
        parsed = yaml.safe_load(block)
        text = json.dumps(parsed, default=str)
        if "permissions" in text:
            assert "write-all" not in text
            assert "contents: write" not in block


def test_docs_state_round5_limits():
    docs = _read("docs/integrations.md")
    assert "discovers the tracked claim files from the" in docs
    assert "git index" in docs
    assert "never the workspace root or a `.git`" in docs
    assert "checkout token as the evidence bundle" in docs
    manifest = _read(".pre-commit-hooks.yaml")
    assert "discovers the tracked claim files from the git index" \
        in manifest
