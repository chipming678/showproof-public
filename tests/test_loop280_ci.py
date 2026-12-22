"""Loop cycle-280 tests: CI / Action / pre-commit round 12.

Confirmed defect fixed here:

- pre-commit `args: [--help]` / `[--version]` under
  `always_run: true`: an evidence-only commit hands the hook an
  EMPTY filename list, and the entry point answered help/version
  (exit 0) before discovering the tracked claims -- a FAIL claim
  was never judged and the commit passed. The framework sets
  PRE_COMMIT=1 in the hook environment; under it, empty filenames
  now fall through to discovery + validation (help/version are
  named config errors there, as with staged claims). A manual
  run without PRE_COMMIT still answers help/version.

Docs defects fixed: no badge --check CI recipe in
docs/integrations.md (repeat generation flags incl. --label,
--no-history so the audit does not dirty the tree, untrusted
claims need --no-commands, age judges the SVG date not mtime);
README recipe likewise lacked --no-history; python-version
quoting (unquoted 3.10 is YAML 3.1); custom sarif/junit paths
outside bundle-dir are not in the uploaded artifact.

Pinned sound: Action strength/strength-gate outputs with the
gate on (single + claims-dir weakest), artifact bundle contents
(default reports inside, custom outside), badge --check exit
mapping (0 current PASS / 1 stale or current FAIL / 2 malformed
before any check runs), summary/JUnit/SARIF/markdown masking
parity, workflow permissions/cache least-privilege, anchors.
Static + local simulation only. No network.
"""
import json
import os
import re
import subprocess
import sys

ROOT = os.path.join(os.path.dirname(__file__), "..")
sys.path.insert(0, os.path.join(ROOT, "src"))

from showproof.claim import load_claim  # noqa: E402
from showproof.cli import main as cli_main  # noqa: E402
from showproof.precommit import main as pc_main  # noqa: E402
from showproof.precommit import main_lint as pc_lint  # noqa: E402
from showproof.report import (  # noqa: E402
    github_summary_md, junit_xml, markdown_receipt, sarif_json)
from showproof.strength import proof_strength  # noqa: E402
from showproof.templates import TEMPLATE_NAMES, get_template  # noqa: E402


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


def _git_repo(tmp_path, monkeypatch, claim_checks):
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    (tmp_path / "note.txt").write_text("hello\n", encoding="utf-8")
    (tmp_path / "claim.json").write_text(json.dumps(
        {"task": "t", "checks": claim_checks}), encoding="utf-8")
    subprocess.run(["git", "add", "claim.json", "note.txt"],
                   cwd=tmp_path, check=True)
    monkeypatch.chdir(tmp_path)


FAIL_CHECKS = [{"type": "file", "path": "missing.txt"}]
PASS_CHECKS = [{"type": "file", "path": "note.txt",
                "contains": "hello"}]


# ------------------------------------------------------- defect --

def test_precommit_help_version_rejected_under_always_run(
        tmp_path, monkeypatch, capsys):
    _git_repo(tmp_path, monkeypatch, FAIL_CHECKS)
    monkeypatch.setenv("PRE_COMMIT", "1")
    # Empty filename list = always_run on an evidence-only commit:
    # help/version in consumer args must not exit 0 past the
    # tracked FAIL claim, on either hook, abbreviations included.
    for argv in (["--help"], ["--hel"], ["-h"], ["--version"],
                 ["--vers"]):
        assert pc_main(argv) == 2, argv
    assert pc_lint(["--help"]) == 2
    assert pc_lint(["--version"]) == 2
    err = capsys.readouterr().err
    assert "not allowed in the hook" in err
    # The discovered FAIL claim is still judged with no args.
    assert pc_main([]) == 1


def test_precommit_manual_help_version_still_answer(
        tmp_path, monkeypatch, capsys):
    _git_repo(tmp_path, monkeypatch, FAIL_CHECKS)
    monkeypatch.delenv("PRE_COMMIT", raising=False)
    assert pc_main(["--help"]) == 0
    assert "usage: showproof-precommit" in capsys.readouterr().out
    assert pc_main(["--version"]) == 0
    assert pc_lint(["--help"]) == 0
    # PRE_COMMIT=0 is not the framework marker either.
    monkeypatch.setenv("PRE_COMMIT", "0")
    assert pc_main(["--help"]) == 0


# ------------------------------------------------- badge --check --

def _badge_workspace(tmp_path, monkeypatch, checks=PASS_CHECKS):
    (tmp_path / "note.txt").write_text("hello\n", encoding="utf-8")
    (tmp_path / "claim.json").write_text(json.dumps(
        {"task": "t", "checks": checks}), encoding="utf-8")
    monkeypatch.chdir(tmp_path)


def test_badge_check_ci_shape_and_exit_mapping(
        tmp_path, monkeypatch, capsys):
    _badge_workspace(tmp_path, monkeypatch)
    assert cli_main(["badge", "claim.json", "-o", "badge.svg",
                     "--no-history", "--label", "custom"]) == 0
    capsys.readouterr()
    # CI recipe shape: current PASS, no history dirtied.
    assert cli_main(["badge", "claim.json", "--check", "badge.svg",
                     "--badge-max-age-seconds", "604800",
                     "--no-history"]) == 0
    assert not (tmp_path / ".showproof").exists()
    # Without --label any label passes; repeating a wrong one is
    # a mismatch (exit 1), so a custom label is only enforced
    # when the recipe repeats it.
    assert cli_main(["badge", "claim.json", "--check", "badge.svg",
                     "--no-history", "--label", "other"]) == 1
    # Evidence breaks: the green badge is stale, exit 1.
    (tmp_path / "note.txt").write_text("changed\n", encoding="utf-8")
    assert cli_main(["badge", "claim.json", "--check", "badge.svg",
                     "--no-history"]) == 1
    capsys.readouterr()


def test_badge_check_gate_repeat_and_malformed_before_checks(
        tmp_path, monkeypatch, capsys):
    checks = PASS_CHECKS + [{"type": "command",
                             "command": "touch ran.txt"}]
    _badge_workspace(tmp_path, monkeypatch, checks)
    # Gate-failed badge: red FAIL even though every check passes.
    assert cli_main(["badge", "claim.json", "-o", "badge.svg",
                     "--no-history", "--min-strength", "100"]) == 1
    capsys.readouterr()
    # Repeating the gate: badge is current (honest FAIL), exit 1.
    assert cli_main(["badge", "claim.json", "--check", "badge.svg",
                     "--no-history", "--min-strength", "100",
                     "--json"]) == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload["current"] is True and payload["ok"] is False
    # Dropping the gate: fresh PASS disagrees with the badge.
    assert cli_main(["badge", "claim.json", "--check", "badge.svg",
                     "--no-history", "--json"]) == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload["current"] is False
    # Malformed badge: exit 2 before any check runs.
    (tmp_path / "badge.svg").write_text("not a badge",
                                        encoding="utf-8")
    (tmp_path / "ran.txt").unlink(missing_ok=True)
    assert cli_main(["badge", "claim.json", "--check", "badge.svg",
                     "--no-history"]) == 2
    assert not (tmp_path / "ran.txt").exists()
    capsys.readouterr()


# ------------------------------------------------ Action outputs --

def _step_script(step_name, rel="action.yml", indent=8):
    lines = _read(rel).splitlines()
    start = next(i for i, ln in enumerate(lines)
                 if ln.strip() == f"- name: {step_name}")
    run_at = next(i for i in range(start, len(lines))
                  if lines[i].strip() == "run: |")
    script, pad = [], " " * indent
    for ln in lines[run_at + 1:]:
        if ln.strip() and not ln.startswith(pad):
            break
        script.append(ln[indent:] if ln.startswith(pad) else ln)
    return "\n".join(script)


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
        PYTHONPATH=os.path.join(ROOT, "src"), RUNNER_OS="Linux",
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


def _workspace(tmp_path, checks=PASS_CHECKS):
    (tmp_path / "note.txt").write_text("hello", encoding="utf-8")
    (tmp_path / "claim.json").write_text(json.dumps(
        {"task": "t", "checks": checks}), encoding="utf-8")


def test_action_gate_pass_outputs_and_artifact_contents(tmp_path):
    _workspace(tmp_path)
    proc, outputs, _files = _run_verify(tmp_path, MIN_STRENGTH="1")
    assert outputs.get("verdict") == "PASS", proc.stdout + proc.stderr
    assert outputs.get("exit-code") == "0"
    assert outputs.get("strength-gate") == "PASS"
    assert outputs["strength"].isdigit()
    bundle = tmp_path / "b"
    for name in ("index.html", "receipt.json", "receipt.md",
                 "junit.xml", "showproof.sarif"):
        assert (bundle / name).is_file(), name


def test_action_custom_reports_outside_bundle_not_in_artifact(
        tmp_path):
    _workspace(tmp_path)
    proc, outputs, _files = _run_verify(
        tmp_path, SARIF="reports/out.sarif",
        JUNIT="reports/out.xml")
    assert outputs.get("exit-code") == "0", proc.stdout + proc.stderr
    assert (tmp_path / "reports" / "out.sarif").is_file()
    assert (tmp_path / "reports" / "out.xml").is_file()
    # The artifact is bundle-dir only: custom reports beside it
    # are not inside, and no default copies appear either.
    assert not (tmp_path / "b" / "showproof.sarif").exists()
    assert not (tmp_path / "b" / "junit.xml").exists()


def test_action_claims_dir_gate_weakest_strength(tmp_path):
    _workspace(tmp_path)
    claims = tmp_path / "claims"
    claims.mkdir()
    (claims / "a.claim.json").write_text(json.dumps(
        {"task": "a", "checks": PASS_CHECKS}), encoding="utf-8")
    (claims / "b.claim.json").write_text(json.dumps(
        {"task": "b", "checks": PASS_CHECKS}), encoding="utf-8")
    proc, outputs, _files = _run_verify(
        tmp_path, CLAIMS_DIR="claims", MIN_STRENGTH="100")
    assert outputs.get("verdict") == "FAIL", proc.stdout + proc.stderr
    assert outputs.get("exit-code") == "1"
    assert outputs.get("strength-gate") == "FAIL"
    assert int(outputs["strength"]) < 100
    assert (tmp_path / "b" / "receipt.json").is_file()


# ------------------------------------------- masking parity etc. --

def test_summary_junit_sarif_masking_parity():
    secrets = ["alice@example.com", "ghp_" + "A" * 36,
               "password=hunter2pass", "/home/alice/private/x.txt",
               "4111-1111-1111-1111"]
    for secret in secrets:
        claim = {"task": f"task {secret}",
                 "checks": [{"type": "file", "path": "x.txt"}]}
        res = [{"type": "file", "name": f"check {secret}",
                "status": "fail", "detail": f"detail {secret}",
                "evidence": {"path": "x.txt"},
                "duration_seconds": 0.1}]
        for out in (junit_xml(claim, res),
                    sarif_json(claim, res, claim_path="claim.json"),
                    github_summary_md(claim, res),
                    markdown_receipt(claim, res)):
            assert secret not in out, (secret, out[:200])
    # Autolink shapes are escaped on the markdown surfaces.
    claim = {"task": "see @alice www.evil.example/x",
             "checks": [{"type": "file", "path": "x.txt"}]}
    res = [{"type": "file", "name": "f", "status": "fail",
            "detail": "d", "evidence": {"path": "x.txt"},
            "duration_seconds": 0.1}]
    for out in (github_summary_md(claim, res),
                markdown_receipt(claim, res)):
        assert "\\@alice" in out and "www\\.evil" in out


def test_permissions_and_cache_least_privilege():
    ci = _read(".github/workflows/ci.yml")
    release = _read(".github/workflows/release.yml")
    assert "permissions:\n  contents: read" in ci
    assert "contents: write" not in ci
    assert "id-token: write" not in ci
    assert ci.count("persist-credentials: false") >= 3
    # CI pip cache is keyed on pyproject; the release path (which
    # feeds published artifacts) has no cache at all.
    assert "cache-dependency-path: pyproject.toml" in ci
    assert "cache:" not in release
    assert "permissions:\n  contents: read" in release
    assert release.count("contents: write") == 1  # github-release
    assert release.count("id-token: write") == 1  # publish-pypi


def test_docs_cover_round12_recipes():
    docs = _read("docs/integrations.md")
    for needle in ("badge claim.json --check .showproof/badge.svg",
                   "--badge-max-age-seconds 604800 --no-history",
                   "repeat the options the badge was",
                   "not part of the uploaded artifact",
                   'Quote `python-version` (`"3.10"`',
                   "always_run: true`, where an evidence-only"):
        assert needle in docs, needle
    readme = _read("README.md")
    assert "--check .showproof/badge.svg\n--no-history" in readme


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
